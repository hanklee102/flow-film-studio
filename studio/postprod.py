"""FFmpeg, Pillow RGBA Broadcast Graphics & Pure-NumPy Procedural Soundtrack Post-Production."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import wave
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .dramaturgy import pick_cold_open_shot

# ---------------------------------------------------------------------------
# Emerald / Jade / Gold Cinema Palette ("Chưởng Thiên Huyền Lục" Studio Theme)
# ---------------------------------------------------------------------------

COL_BG_DEEP = (5, 14, 11, 255)        # #050E0B
COL_BG_PANEL = (8, 22, 18, 224)       # #081612 translucent
COL_BG_LOWER = (12, 33, 27, 232)      # #0C211B translucent
COL_EMERALD = (16, 185, 129, 255)     # #10B981
COL_JADE = (20, 184, 166, 255)        # #14B8A6
COL_GOLD = (245, 158, 11, 255)        # #F59E0B
COL_GOLD_SOFT = (253, 230, 138, 255)  # #FDE68A
COL_TEXT_MAIN = (244, 250, 247, 255)
COL_TEXT_MUTED = (167, 209, 194, 255)

_CACHED_ENCODER: str | None = None

# Canonical Stage 09 platform loudness presets (integrated LUFS targets)
LOUDNESS_PRESETS: dict[str, float] = {
    "youtube": -14.0,
    "broadcast_ebu": -23.0,
    "cinema": -24.0,
    "podcast_legacy": -16.0,
}

_LOUDNESS_ALIASES: dict[str, str] = {
    "youtube": "youtube",
    "yt": "youtube",
    "tiktok": "youtube",
    "reels": "youtube",
    "shorts": "youtube",
    "streaming": "youtube",
    "broadcast_ebu": "broadcast_ebu",
    "broadcast": "broadcast_ebu",
    "ebu": "broadcast_ebu",
    "ebu_r128": "broadcast_ebu",
    "tv": "broadcast_ebu",
    "cinema": "cinema",
    "theatrical": "cinema",
    "podcast_legacy": "podcast_legacy",
    "podcast": "podcast_legacy",
    "legacy": "podcast_legacy",
}

_LOUDNESS_SPECS: dict[str, tuple[float, float, float]] = {
    # (integrated_lufs, true_peak_db, lra)
    "youtube": (-14.0, -1.0, 11.0),
    "broadcast_ebu": (-23.0, -1.0, 7.0),
    "cinema": (-24.0, -1.5, 15.0),
    "podcast_legacy": (-16.0, -1.5, 11.0),
}

SUPPORTED_TRANSITIONS: frozenset[str] = frozenset(
    {"", "none", "cut", "white_flash", "dip_to_black", "glitch_cut"}
)


class QCGateError(ValueError):
    """Raised when a failed-QC clip attempts to enter master assembly without override approval."""

# Chord progressions in Hz (4 chords per mood, rich 4-note voicings)
MOOD_PROGRESSIONS: dict[str, list[list[float]]] = {
    "warm": [
        [174.61, 220.00, 261.63, 329.63],  # Fmaj7
        [130.81, 196.00, 246.94, 329.63],  # Cmaj7
        [146.83, 220.00, 261.63, 349.23],  # Dm7
        [116.54, 174.61, 220.00, 293.66],  # Bbmaj7
    ],
    "tense": [
        [146.83, 220.00, 293.66, 311.13],  # Dm(b6) cluster
        [116.54, 174.61, 233.08, 329.63],  # Bb(#11)
        [98.00, 146.83, 196.00, 233.08],   # Gm
        [110.00, 164.81, 220.00, 277.18],  # A7 suspense
    ],
    "melancholy": [
        [110.00, 164.81, 220.00, 261.63],  # Am
        [174.61, 220.00, 261.63, 329.63],  # Fmaj7
        [130.81, 196.00, 261.63, 329.63],  # C
        [164.81, 196.00, 246.94, 293.66],  # Em7
    ],
    "uplifting": [
        [130.81, 196.00, 261.63, 329.63],  # C
        [196.00, 246.94, 293.66, 392.00],  # G
        [220.00, 261.63, 329.63, 440.00],  # Am7
        [174.61, 220.00, 261.63, 392.00],  # Fadd9
    ],
}


# ---------------------------------------------------------------------------
# 1. FFmpeg Discovery & Hardware Encoder Probe
# ---------------------------------------------------------------------------


def _unwrap_windows_shim(path_str: str) -> str:
    """If shutil.which returns a .bat/.cmd wrapper, extract the real ffmpeg.exe to avoid cmd.exe quoting issues."""
    p = Path(path_str)
    if os.name == "nt" and p.suffix.lower() in (".bat", ".cmd") and p.is_file():
        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
            for match in re.findall(r'"([^"]+?\.exe)"', content, flags=re.IGNORECASE):
                cand = Path(match)
                if cand.is_file():
                    return str(cand)
            for token in content.split():
                if token.lower().endswith(".exe") and Path(token).is_file():
                    return str(Path(token))
        except OSError:
            pass
    return path_str


def find_ffmpeg() -> str:
    """Locate a working ffmpeg executable via environment, PATH, or imageio_ffmpeg."""
    env_bin = os.environ.get("FFMPEG_BINARY", "").strip()
    if env_bin and Path(env_bin).is_file():
        return _unwrap_windows_shim(env_bin)

    found = shutil.which("ffmpeg")
    if found:
        return _unwrap_windows_shim(found)

    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return str(exe)
    except Exception:
        pass

    raise RuntimeError("Không tìm thấy FFmpeg. Hãy cài đặt ffmpeg hoặc imageio-ffmpeg.")


def find_ffprobe(ffmpeg_bin: str | None = None) -> str:
    """Locate a working ffprobe executable alongside ffmpeg or via PATH."""
    env_bin = os.environ.get("FFPROBE_BINARY", "").strip()
    if env_bin and Path(env_bin).is_file():
        return _unwrap_windows_shim(env_bin)

    ff = ffmpeg_bin
    if not ff:
        try:
            ff = find_ffmpeg()
        except RuntimeError:
            ff = None

    if ff:
        ff_path = Path(ff)
        for name in ("ffprobe.exe", "ffprobe"):
            cand = ff_path.with_name(name)
            if cand.is_file():
                return str(cand)

    found = shutil.which("ffprobe")
    if found:
        return _unwrap_windows_shim(found)

    raise RuntimeError("Không tìm thấy FFprobe bên cạnh FFmpeg hoặc trong PATH.")


def _atomic_write_bytes(target_path: Path | str, payload: bytes) -> Path:
    """Atomically write bytes via same-directory temp file, fsync, and os.replace()."""
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.stem}.",
        suffix=f"{target.suffix}.tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def _atomic_write_text(target_path: Path | str, text: str, encoding: str = "utf-8") -> Path:
    """Atomically write UTF-8 text via temp file + fsync + os.replace()."""
    return _atomic_write_bytes(target_path, text.encode(encoding))


def _atomic_write_json(target_path: Path | str, payload: Any) -> Path:
    """Atomically write formatted JSON via temp file + fsync + os.replace()."""
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return _atomic_write_text(target_path, content, encoding="utf-8")


def _popen_kwargs() -> dict[str, Any]:
    """Return headless subprocess kwargs so Windows never flashes console windows for FFmpeg."""
    kw: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
    }
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            kw["creationflags"] = flags
    return kw


def probe_video_encoder(ffmpeg_bin: str | None = None) -> str:
    """Probe NVIDIA h264_nvenc availability and fall back cleanly to libx264."""
    global _CACHED_ENCODER
    if _CACHED_ENCODER is not None:
        return _CACHED_ENCODER

    ff = ffmpeg_bin or find_ffmpeg()
    try:
        proc = subprocess.run(
            [
                ff,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=256x256:d=0.1:r=24",
                "-frames:v",
                "1",
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            timeout=5,
            check=False,
            **_popen_kwargs(),
        )
        _CACHED_ENCODER = "h264_nvenc" if proc.returncode == 0 else "libx264"
    except Exception:
        _CACHED_ENCODER = "libx264"
    return _CACHED_ENCODER


def resolution_for_ratio(aspect_ratio: str = "16:9", resolution: str = "720p") -> tuple[int, int]:
    """Return HD (720p) or Full HD (1080p) dimensions for 16:9, 9:16, or 1:1."""
    ratio = str(aspect_ratio or "16:9").strip()
    res = str(resolution or "720p").strip().lower()
    is_1080 = res in ("1080p", "1080", "fhd", "fullhd")
    if ratio == "9:16":
        return (1080, 1920) if is_1080 else (720, 1280)
    if ratio == "1:1":
        return (1080, 1080) if is_1080 else (960, 960)
    return (1920, 1080) if is_1080 else (1280, 720)


# ---------------------------------------------------------------------------
# 2. Pillow RGBA Broadcast Overlays (Vietnamese Unicode Safe)
# ---------------------------------------------------------------------------


def load_vi_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a Vietnamese-capable Unicode TrueType font across Windows/macOS/Linux."""
    px = max(12, int(size))
    win_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    candidates = (
        [
            win_fonts / "segoeuib.ttf",
            win_fonts / "arialbd.ttf",
            win_fonts / "tahomabd.ttf",
            win_fonts / "calibrib.ttf",
            win_fonts / "georgiab.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ]
        if bold
        else [
            win_fonts / "segoeui.ttf",
            win_fonts / "arial.ttf",
            win_fonts / "tahoma.ttf",
            win_fonts / "calibri.ttf",
            win_fonts / "georgia.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
            Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        ]
    )
    for fp in candidates:
        if fp.is_file():
            try:
                return ImageFont.truetype(str(fp), px)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=px)
    except TypeError:
        return ImageFont.load_default()


def _create_cinema_card_base(width: int, height: int) -> Image.Image:
    """Create an RGBA cinema card background with subtle emerald/jade radial glow and gold border."""
    yy = np.linspace(-1.0, 1.0, height, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    dist = np.sqrt(xx * xx * 0.8 + yy * yy * 1.1)
    glow = np.clip(1.0 - dist, 0.0, 1.0) ** 1.8

    arr = np.zeros((height, width, 4), dtype=np.uint8)
    arr[..., 0] = np.clip(5 + glow * 14, 0, 255).astype(np.uint8)
    arr[..., 1] = np.clip(14 + glow * 38, 0, 255).astype(np.uint8)
    arr[..., 2] = np.clip(11 + glow * 30, 0, 255).astype(np.uint8)
    arr[..., 3] = 255

    img = Image.fromarray(arr, mode="RGBA")
    draw = ImageDraw.Draw(img)
    pad = max(24, min(width, height) // 22)
    draw.rounded_rectangle(
        [pad, pad, width - pad, height - pad],
        radius=16,
        outline=(20, 184, 166, 110),
        width=2,
    )
    inner = pad + 8
    draw.rounded_rectangle(
        [inner, inner, width - inner, height - inner],
        radius=12,
        outline=(245, 158, 11, 70),
        width=1,
    )
    return img


def _draw_centered_wrapped(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    center_x: int,
    start_y: int,
    max_chars: int,
    fill: tuple[int, int, int, int],
    line_gap: int = 10,
) -> int:
    lines = textwrap.wrap(str(text or "").strip(), width=max(14, max_chars)) or [""]
    y = start_y
    for ln in lines[:4]:
        bbox = draw.textbbox((0, 0), ln, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text((center_x - tw // 2, y), ln, font=font, fill=fill)
        y += th + line_gap
    return y


def _resolve_path_and_text(
    first: Path | str,
    second: Path | str = "",
    *,
    default_filename: str = "card.png",
) -> tuple[Path, str]:
    s1 = str(first or "")
    s2 = str(second or "")
    if isinstance(first, Path) or s1.lower().endswith(".png") or ("/" in s1 or "\\" in s1):
        return (Path(first), s2)
    if isinstance(second, Path) or s2.lower().endswith(".png") or ("/" in s2 or "\\" in s2):
        return (Path(second), s1)
    return (Path(s1 or default_filename), s2)


def render_title_card_png(
    out_path: Path | str,
    title: str = "",
    subtitle: str = "",
    *,
    series_title: str = "",
    episode_num: int | None = None,
    episode_title: str = "",
    aspect_ratio: str = "16:9",
    size: tuple[int, int] | None = None,
) -> Path:
    """Render RGBA broadcast title card for single film or 'Tên bộ — Tập N: Tên tập'."""
    target_path, resolved_title = _resolve_path_and_text(out_path, title, default_filename="title_card.png")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size or resolution_for_ratio(aspect_ratio)

    img = _create_cinema_card_base(w, h)
    draw = ImageDraw.Draw(img)

    cx = w // 2
    is_vertical = h > w
    eyebrow_font = load_vi_font(22 if not is_vertical else 20, bold=True)
    title_font = load_vi_font(50 if not is_vertical else 40, bold=True)
    sub_font = load_vi_font(25 if not is_vertical else 22, bold=False)

    if series_title and episode_num is not None:
        ep_name = episode_title or resolved_title or f"Tập {episode_num}"
        if f"tập {episode_num}" in resolved_title.lower() and series_title.lower() in resolved_title.lower():
            headline = resolved_title
        else:
            headline = f"{series_title} — Tập {episode_num}: {ep_name}"
        eyebrow = f"PHIM BỘ · TẬP {episode_num}"
    else:
        headline = resolved_title or episode_title or "FLOW FILM STUDIO"
        eyebrow = "FLOW FILM STUDIO · CINEMA PRODUCTION"

    y_cursor = int(h * 0.30)
    eb_box = draw.textbbox((0, 0), eyebrow, font=eyebrow_font)
    eb_w = eb_box[2] - eb_box[0]
    draw.rounded_rectangle(
        [cx - eb_w // 2 - 20, y_cursor - 8, cx + eb_w // 2 + 20, y_cursor + 32],
        radius=18,
        fill=(16, 185, 129, 38),
        outline=COL_GOLD,
        width=1,
    )
    draw.text((cx - eb_w // 2, y_cursor - 2), eyebrow, font=eyebrow_font, fill=COL_GOLD_SOFT)

    y_cursor += 64
    y_cursor = _draw_centered_wrapped(
        draw,
        headline,
        title_font,
        cx,
        y_cursor,
        max_chars=28 if not is_vertical else 18,
        fill=COL_TEXT_MAIN,
        line_gap=14,
    )

    # Decorative jade-gold divider bar
    bar_w = min(260, w // 3)
    draw.line([(cx - bar_w // 2, y_cursor + 12), (cx + bar_w // 2, y_cursor + 12)], fill=COL_JADE, width=3)

    if subtitle:
        _draw_centered_wrapped(
            draw,
            subtitle,
            sub_font,
            cx,
            y_cursor + 34,
            max_chars=52 if not is_vertical else 30,
            fill=COL_TEXT_MUTED,
            line_gap=8,
        )

    img.save(target_path, format="PNG")
    return target_path


def render_recap_card_png(
    out_path: Path | str,
    label: str = "Tập trước…",
    subtitle: str = "",
    *,
    transparent_overlay: bool = True,
    aspect_ratio: str = "16:9",
    size: tuple[int, int] | None = None,
) -> Path:
    """Render RGBA 'Tập trước…' recap overlay or title card."""
    target_path, resolved_label = _resolve_path_and_text(out_path, label, default_filename="recap_card.png")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size or resolution_for_ratio(aspect_ratio)
    badge_text = resolved_label or "Tập trước…"

    if transparent_overlay:
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        font_main = load_vi_font(28, bold=True)
        font_sub = load_vi_font(20, bold=False)
        bbox = draw.textbbox((0, 0), badge_text, font=font_main)
        bw = max(210, (bbox[2] - bbox[0]) + 52)
        bh = 56 + (30 if subtitle else 0)
        x0, y0 = 42, 38
        draw.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=12, fill=COL_BG_PANEL, outline=COL_GOLD, width=2)
        draw.rectangle([x0, y0 + 8, x0 + 6, y0 + bh - 8], fill=COL_GOLD)
        draw.text((x0 + 22, y0 + 10), badge_text, font=font_main, fill=COL_GOLD_SOFT)
        if subtitle:
            draw.text((x0 + 22, y0 + 46), subtitle[:60], font=font_sub, fill=COL_TEXT_MAIN)
    else:
        img = _create_cinema_card_base(w, h)
        draw = ImageDraw.Draw(img)
        font_main = load_vi_font(52, bold=True)
        _draw_centered_wrapped(draw, badge_text, font_main, w // 2, int(h * 0.42), 26, COL_GOLD_SOFT)

    img.save(target_path, format="PNG")
    return target_path


def _wrap_text_px(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    max_width: int,
    max_lines: int = 3,
) -> list[str]:
    """Word-wrap text cleanly by rendered pixel width."""
    words = str(text or "").strip().split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for word in words[1:]:
        cand = f"{cur} {word}"
        if draw.textlength(cand, font=font) <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = word
            if len(lines) >= max_lines - 1:
                break
    consumed = len(" ".join(lines).split()) + (len(cur.split()) if cur else 0)
    if consumed < len(words):
        rem = " ".join(words[consumed:])
        cur = f"{cur} {rem}".strip()
        while len(cur) > 3 and draw.textlength(cur + "…", font=font) > max_width:
            cur = cur.rsplit(" ", 1)[0] if " " in cur else cur[:-1]
        cur = cur.rstrip(" ,.;:-") + "…"
    lines.append(cur)
    return lines[:max_lines]


def render_scene_lower_third_png(
    out_path: Path | str,
    location_time: str = "",
    character_name: str = "",
    character_role: str = "",
    *,
    side: str = "left",
    aspect_ratio: str = "16:9",
    size: tuple[int, int] | None = None,
) -> Path:
    """Render transparent RGBA broadcast overlay with top-left location/time and side-aware lower-third character intro."""
    target_path = Path(out_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size or resolution_for_ratio(aspect_ratio)
    sf = max(1.0, min(w, h) / 720.0)

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    loc_font = load_vi_font(int(round(22 * sf)), bold=True)
    name_font = load_vi_font(int(round(30 * sf)), bold=True)
    role_font = load_vi_font(int(round(20 * sf)), bold=False)

    if location_time:
        loc_str = str(location_time).strip()
        lb = draw.textbbox((0, 0), loc_str, font=loc_font)
        pad_x = int(round(44 * sf))
        pw = min(w - int(round(72 * sf)), (lb[2] - lb[0]) + pad_x)
        ph = int(round(46 * sf))
        x0, y0 = int(round(36 * sf)), int(round(32 * sf))
        draw.rounded_rectangle([x0, y0, x0 + pw, y0 + ph], radius=10, fill=COL_BG_PANEL, outline=(20, 184, 166, 160), width=1)
        draw.rectangle([x0, y0 + 8, x0 + 5, y0 + ph - 8], fill=COL_JADE)
        draw.text((x0 + int(round(20 * sf)), y0 + int(round(9 * sf))), loc_str, font=loc_font, fill=COL_TEXT_MAIN)

    if character_name:
        cname = str(character_name).strip()
        crole = str(character_role or "").strip()
        nb = draw.textbbox((0, 0), cname, font=name_font)
        rb = draw.textbbox((0, 0), crole, font=role_font) if crole else (0, 0, 0, 0)
        box_w = min(w - int(round(84 * sf)), max(nb[2] - nb[0], rb[2] - rb[0]) + int(round(56 * sf)))
        box_h = int(round((86 if crole else 58) * sf))
        margin_x = int(round(42 * sf))
        is_right = str(side or "left").strip().lower() == "right"
        x0 = max(margin_x, w - box_w - margin_x) if is_right else margin_x
        y0 = h - box_h - int(round((118 if h > w else 108) * sf))
        draw.rounded_rectangle(
            [x0, y0, x0 + box_w, y0 + box_h],
            radius=12,
            fill=COL_BG_LOWER,
            outline=(16, 185, 129, 180),
            width=1,
        )
        if is_right:
            draw.rectangle([x0 + box_w - 6, y0 + 10, x0 + box_w, y0 + box_h - 10], fill=COL_GOLD)
        else:
            draw.rectangle([x0, y0 + 10, x0 + 6, y0 + box_h - 10], fill=COL_GOLD)
        draw.text((x0 + int(round(24 * sf)), y0 + int(round(10 * sf))), cname, font=name_font, fill=COL_TEXT_MAIN)
        if crole:
            draw.text((x0 + int(round(24 * sf)), y0 + int(round(48 * sf))), crole, font=role_font, fill=COL_GOLD_SOFT)

    img.save(target_path, format="PNG")
    return target_path


def render_subtitle_overlay_png(
    out_path: Path | str,
    text: str,
    *,
    speaker: str = "",
    aspect_ratio: str = "16:9",
    size: tuple[int, int] | None = None,
) -> Path:
    """Render crisp bottom-center RGBA Vietnamese subtitle pill with optional gold speaker tag."""
    target_path = Path(out_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size or resolution_for_ratio(aspect_ratio)
    is_vertical = h > w

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    raw_text = str(text or "").strip()
    spk = str(speaker or "").strip()
    if spk and raw_text.lower().startswith(f"{spk.lower()}:"):
        raw_text = raw_text.split(":", 1)[1].strip()
    if not raw_text:
        img.save(target_path, format="PNG")
        return target_path

    font_px = max(22, int(round(min(w, h) * (0.044 if not is_vertical else 0.046))))
    body_font = load_vi_font(font_px, bold=True)
    spk_font = load_vi_font(max(18, int(round(font_px * 0.88))), bold=True)

    max_text_w = int(w * 0.82)
    full_display = f"{spk}: {raw_text}" if spk else raw_text
    lines = _wrap_text_px(draw, full_display, body_font, max_text_w, max_lines=3)
    if not lines:
        img.save(target_path, format="PNG")
        return target_path

    line_metrics = [draw.textbbox((0, 0), ln, font=body_font) for ln in lines]
    line_heights = [max(font_px, b[3] - b[1]) for b in line_metrics]
    line_widths = [int(math.ceil(draw.textlength(ln, font=body_font))) for ln in lines]
    line_gap = max(6, int(round(font_px * 0.25)))
    pad_x = max(18, int(round(font_px * 0.65)))
    pad_y = max(10, int(round(font_px * 0.38)))

    box_w = min(w - 32, max(line_widths) + pad_x * 2)
    box_h = sum(line_heights) + line_gap * (len(lines) - 1) + pad_y * 2
    x0 = (w - box_w) // 2
    margin_bottom = int(round(h * (0.055 if not is_vertical else 0.085)))
    y0 = max(16, h - box_h - margin_bottom)

    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=14,
        fill=(5, 14, 11, 206),
        outline=(245, 158, 11, 135),
        width=1,
    )

    y_cur = y0 + pad_y
    stroke_w = max(1, int(round(font_px * 0.07)))
    spk_prefix = f"{spk}: " if spk else ""
    for l_idx, ln in enumerate(lines):
        lw = line_widths[l_idx]
        lx = (w - lw) // 2
        if l_idx == 0 and spk_prefix and ln.startswith(spk_prefix):
            rest = ln[len(spk_prefix):]
            draw.text(
                (lx, y_cur),
                spk_prefix,
                font=spk_font,
                fill=COL_GOLD_SOFT,
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 235),
            )
            px_w = int(math.ceil(draw.textlength(spk_prefix, font=spk_font)))
            if rest:
                draw.text(
                    (lx + px_w, y_cur),
                    rest,
                    font=body_font,
                    fill=COL_TEXT_MAIN,
                    stroke_width=stroke_w,
                    stroke_fill=(0, 0, 0, 235),
                )
        else:
            draw.text(
                (lx, y_cur),
                ln,
                font=body_font,
                fill=COL_TEXT_MAIN,
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 235),
            )
        y_cur += line_heights[l_idx] + line_gap

    img.save(target_path, format="PNG")
    return target_path


def render_next_episode_card_png(
    out_path: Path | str,
    next_episode_num: int = 2,
    next_title: str = "",
    hook_text: str = "",
    *,
    series_title: str = "",
    aspect_ratio: str = "16:9",
    size: tuple[int, int] | None = None,
) -> Path:
    """Render RGBA cliffhanger end card: 'Đón xem Tập N+1: ...'."""
    target_path = Path(out_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size or resolution_for_ratio(aspect_ratio)
    is_vertical = h > w

    img = _create_cinema_card_base(w, h)
    draw = ImageDraw.Draw(img)

    cx = w // 2
    badge_font = load_vi_font(22, bold=True)
    main_font = load_vi_font(44 if not is_vertical else 36, bold=True)
    hook_font = load_vi_font(24 if not is_vertical else 21, bold=False)

    badge = (series_title.upper() + " · TIẾP THEO") if series_title else "TẬP TIẾP THEO"
    bb = draw.textbbox((0, 0), badge, font=badge_font)
    bw = bb[2] - bb[0]
    y_cur = int(h * 0.28)
    draw.rounded_rectangle(
        [cx - bw // 2 - 18, y_cur - 6, cx + bw // 2 + 18, y_cur + 32],
        radius=16,
        fill=(245, 158, 11, 38),
        outline=COL_GOLD,
        width=1,
    )
    draw.text((cx - bw // 2, y_cur), badge, font=badge_font, fill=COL_GOLD_SOFT)

    headline = f"Đón xem Tập {next_episode_num}" + (f": {next_title}" if next_title else "")
    y_cur = _draw_centered_wrapped(
        draw,
        headline,
        main_font,
        cx,
        y_cur + 58,
        max_chars=30 if not is_vertical else 18,
        fill=COL_TEXT_MAIN,
        line_gap=12,
    )

    if hook_text:
        _draw_centered_wrapped(
            draw,
            hook_text,
            hook_font,
            cx,
            y_cur + 26,
            max_chars=50 if not is_vertical else 28,
            fill=COL_TEXT_MUTED,
            line_gap=10,
        )

    img.save(target_path, format="PNG")
    return target_path


def render_narrative_card_png(
    out_path: Path | str,
    text: str,
    title: str = "",
    *,
    transparent_overlay: bool = True,
    aspect_ratio: str = "16:9",
    size: tuple[int, int] | None = None,
) -> Path:
    """Render RGBA narrative context banner overlay or full-frame card (only used when explicitly enabled)."""
    target_path = Path(out_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size or resolution_for_ratio(aspect_ratio)
    sf = max(1.0, min(w, h) / 720.0)
    body = str(text or "").strip()
    head = str(title or "").strip()

    if transparent_overlay:
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        font_body = load_vi_font(int(round(22 * sf)), bold=True)
        font_head = load_vi_font(int(round(18 * sf)), bold=True)
        label = f"{head} | {body}" if head and body else (head or body)
        if label:
            lines = _wrap_text_px(draw, label, font_body, int(w * 0.84), max_lines=2)
            lh = int(round(30 * sf))
            box_w = min(w - 48, max(int(math.ceil(draw.textlength(ln, font=font_body))) for ln in lines) + int(round(52 * sf)))
            box_h = len(lines) * lh + int(round(22 * sf))
            x0 = (w - box_w) // 2
            y0 = int(round(28 * sf))
            draw.rounded_rectangle(
                [x0, y0, x0 + box_w, y0 + box_h],
                radius=12,
                fill=COL_BG_PANEL,
                outline=COL_JADE,
                width=2,
            )
            y_cur = y0 + int(round(10 * sf))
            for ln in lines:
                lw = int(math.ceil(draw.textlength(ln, font=font_body)))
                draw.text(((w - lw) // 2, y_cur), ln, font=font_body, fill=COL_TEXT_MAIN)
                y_cur += lh
        else:
            _ = font_head
    else:
        img = _create_cinema_card_base(w, h)
        draw = ImageDraw.Draw(img)
        font_head = load_vi_font(int(round(26 * sf)), bold=True)
        font_body = load_vi_font(int(round(38 * sf)), bold=True)
        cx = w // 2
        y_cur = int(h * 0.34)
        if head:
            y_cur = _draw_centered_wrapped(draw, head, font_head, cx, y_cur, 40, COL_GOLD_SOFT, line_gap=10)
            y_cur += 18
        if body:
            _draw_centered_wrapped(draw, body, font_body, cx, y_cur, 32, COL_TEXT_MAIN, line_gap=12)

    img.save(target_path, format="PNG")
    return target_path


# ---------------------------------------------------------------------------
# 3. Pure-NumPy Procedural Soundtrack (Ambient Pad + Felt Piano + Ducking)
# ---------------------------------------------------------------------------


def _build_ducking_envelope(
    total_samples: int,
    sample_rate: int,
    dialogue_windows: list[tuple[float, float]] | None = None,
    duck_gain: float = 0.22,
    swell_gain: float = 0.58,
) -> np.ndarray:
    """Create a smooth click-free gain envelope that ducks during spoken shots and swells on silent beats."""
    env = np.full(total_samples, swell_gain, dtype=np.float32)
    if not dialogue_windows:
        return env

    ramp = max(1, int(0.32 * sample_rate))
    for start_s, end_s in dialogue_windows:
        s_idx = max(0, int(start_s * sample_rate))
        e_idx = min(total_samples, int(end_s * sample_rate))
        if e_idx <= s_idx:
            continue
        env[s_idx:e_idx] = np.minimum(env[s_idx:e_idx], duck_gain)
        # Smooth cosine attack before speech
        r_start = max(0, s_idx - ramp)
        if s_idx > r_start:
            t_in = np.linspace(0.0, math.pi, s_idx - r_start, dtype=np.float32)
            curve_in = swell_gain - (swell_gain - duck_gain) * 0.5 * (1.0 - np.cos(t_in))
            env[r_start:s_idx] = np.minimum(env[r_start:s_idx], curve_in)
        # Smooth cosine release after speech
        r_end = min(total_samples, e_idx + ramp)
        if r_end > e_idx:
            t_out = np.linspace(0.0, math.pi, r_end - e_idx, dtype=np.float32)
            curve_out = duck_gain + (swell_gain - duck_gain) * 0.5 * (1.0 - np.cos(t_out))
            env[e_idx:r_end] = np.minimum(env[e_idx:r_end], curve_out)

    return env


def _karplus_strong_pluck(
    freq: float,
    duration_sec: float,
    sample_rate: int = 44100,
    seed: int = 0,
    damp: float = 0.994,
) -> np.ndarray:
    """Synthesize a single plucked acoustic/zither string note via Karplus-Strong delay filtering."""
    n_samples = max(64, int(round(duration_sec * sample_rate)))
    period = max(4, min(n_samples // 2, int(round(float(sample_rate) / max(40.0, float(freq))))))
    rng = np.random.default_rng(seed)

    # Warm initial pluck excitation (noise smoothed once for nylon/zither warmth)
    burst = rng.uniform(-1.0, 1.0, size=period).astype(np.float32)
    burst = 0.5 * (burst + np.roll(burst, 1))
    burst -= np.mean(burst)

    # Slight frequency-dependent damping so high notes decay gently like real strings
    freq_damp = np.float32(min(0.9975, max(0.985, damp - max(0.0, (freq - 320.0) / 140000.0))))
    half_damp = np.float32(0.5) * freq_damp

    n_blocks = int(math.ceil(float(n_samples) / float(period)))
    ring = burst.copy()
    blocks: list[np.ndarray] = [ring]
    for _ in range(n_blocks - 1):
        ring = half_damp * (ring + np.roll(ring, 1))
        blocks.append(ring)
    out = np.concatenate(blocks)[:n_samples]

    t = np.arange(n_samples, dtype=np.float32) / float(sample_rate)
    attack = np.minimum(np.float32(1.0), t / np.float32(0.006))
    rel_len = min(int(0.08 * sample_rate), n_samples // 3)
    if rel_len > 0:
        out[-rel_len:] *= np.linspace(1.0, 0.0, rel_len, dtype=np.float32)
    return out * attack


def _synth_fm_rhodes_note(
    freq: float,
    duration_sec: float,
    sample_rate: int = 44100,
) -> np.ndarray:
    """Synthesize a warm FM Rhodes electric-piano harmonic bell tone."""
    n_samples = max(64, int(round(duration_sec * sample_rate)))
    t = np.arange(n_samples, dtype=np.float32) / float(sample_rate)
    attack = np.minimum(1.0, t / 0.012)
    body_env = np.exp(-t * 1.95)
    tine_env = np.exp(-t * 11.5)

    # Classic Rhodes FM: sharp 7x tine transient + warm 1x/2x bark + soft fundamental
    mod_tine = 1.45 * tine_env * np.sin(2.0 * math.pi * (freq * 7.0) * t)
    mod_warm = 0.42 * np.exp(-t * 4.5) * np.sin(2.0 * math.pi * freq * t)
    carrier = np.sin(2.0 * math.pi * freq * t + mod_tine + mod_warm)
    sub = 0.25 * np.sin(math.pi * freq * t) * np.exp(-t * 2.4)
    return (attack * (0.78 * carrier * body_env + sub)).astype(np.float32)


def _build_hall_ir(sample_rate: int = 44100, decay_sec: float = 0.85, seed: int = 42) -> tuple[np.ndarray, np.ndarray]:
    """Generate a compact stereo concert-hall impulse response with early reflections + smooth tail."""
    ir_len = max(1024, int(round(decay_sec * sample_rate)))
    rng = np.random.default_rng(seed)
    t = np.arange(ir_len, dtype=np.float64) / float(sample_rate)
    tail_env = np.exp(-6.9 * t / max(0.2, decay_sec))

    ir_l = rng.normal(0.0, 1.0, size=ir_len) * tail_env
    ir_r = rng.normal(0.0, 1.0, size=ir_len) * tail_env

    # Mild low-pass moving average on reverb tail (air absorbs high frequencies faster)
    k = np.array([0.25, 0.5, 0.25], dtype=np.float64)
    ir_l = np.convolve(ir_l, k, mode="same")
    ir_r = np.convolve(ir_r, k, mode="same")

    # Discrete early stereo reflections
    for delay_ms, gain_l, gain_r in [
        (13.0, 0.55, 0.35),
        (21.0, 0.32, 0.50),
        (34.0, 0.40, 0.28),
        (47.0, 0.24, 0.36),
    ]:
        idx = int(round((delay_ms / 1000.0) * sample_rate))
        if idx < ir_len:
            ir_l[idx] += gain_l
            ir_r[idx] += gain_r

    # Normalize total IR energy cleanly
    scale = 1.0 / max(math.sqrt(float(np.sum(ir_l * ir_l) + np.sum(ir_r * ir_r))), 1e-6)
    return (ir_l * scale).astype(np.float32), (ir_r * scale).astype(np.float32)


def _convolve_stereo_reverb(
    send_l: np.ndarray,
    send_r: np.ndarray,
    sample_rate: int = 44100,
) -> tuple[np.ndarray, np.ndarray]:
    """Apply stereo hall convolution reverb using scipy.signal.fftconvolve (or NumPy FFT fallback)."""
    n = len(send_l)
    if n == 0:
        return send_l, send_r
    ir_l, ir_r = _build_hall_ir(sample_rate=sample_rate, decay_sec=0.82)
    try:
        from scipy import signal as scipy_signal  # type: ignore

        wet_l = scipy_signal.fftconvolve(send_l, ir_l, mode="full")[:n]
        wet_r = scipy_signal.fftconvolve(send_r, ir_r, mode="full")[:n]
    except Exception:
        n_fft = 1 << int(math.ceil(math.log2(max(2, n + len(ir_l) - 1))))
        wet_l = np.fft.irfft(np.fft.rfft(send_l, n_fft) * np.fft.rfft(ir_l, n_fft), n_fft)[:n]
        wet_r = np.fft.irfft(np.fft.rfft(send_r, n_fft) * np.fft.rfft(ir_r, n_fft), n_fft)[:n]
    return wet_l.astype(np.float32), wet_r.astype(np.float32)


def compose_bgm_wav(
    out_path: Path | str,
    duration_sec: float = 16.0,
    mood: str = "warm",
    sample_rate: int = 44100,
    dialogue_windows: list[tuple[float, float]] | None = None,
) -> Path:
    """Synthesize a stereo 44.1 kHz cinematic WAV (strings pad + FM Rhodes + Karplus-Strong pluck + FFT hall reverb)."""
    if isinstance(out_path, (int, float)) and isinstance(duration_sec, (str, Path)):
        out_path, duration_sec = duration_sec, float(out_path)  # defensive arg swap

    target_path = Path(out_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)

    sr = max(8000, int(sample_rate or 44100))
    dur = max(1.0, float(duration_sec or 16.0))
    total_n = int(round(dur * sr))

    mood_key = str(mood or "warm").lower()
    progression = MOOD_PROGRESSIONS.get(mood_key, MOOD_PROGRESSIONS["warm"])
    bar_sec = 4.0
    bar_n = int(bar_sec * sr)
    xfade_n = min(int(0.45 * sr), bar_n // 3)
    num_bars = max(1, int(math.ceil(total_n / max(1, bar_n - xfade_n))) + 1)

    dry_l = np.zeros(total_n, dtype=np.float32)
    dry_r = np.zeros(total_n, dtype=np.float32)
    send_l = np.zeros(total_n, dtype=np.float32)
    send_r = np.zeros(total_n, dtype=np.float32)

    t_bar = np.arange(bar_n, dtype=np.float32) / float(sr)
    bar_env = np.ones(bar_n, dtype=np.float32)
    if xfade_n > 0:
        fade_in = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, xfade_n, dtype=np.float32)))
        fade_out = fade_in[::-1]
        bar_env[:xfade_n] *= fade_in
        bar_env[-xfade_n:] *= fade_out

    lfo = 0.86 + 0.14 * np.sin(2.0 * math.pi * 0.24 * t_bar)

    for b in range(num_bars):
        start = b * (bar_n - xfade_n)
        if start >= total_n:
            break
        end = min(total_n, start + bar_n)
        seg_len = end - start
        tb = t_bar[:seg_len]
        env_b = bar_env[:seg_len] * lfo[:seg_len]
        chord = progression[b % len(progression)]

        # 1) Warm detuned stereo string / ambient pad
        pad_l = np.zeros(seg_len, dtype=np.float32)
        pad_r = np.zeros(seg_len, dtype=np.float32)
        for n_idx, freq in enumerate(chord):
            detune = 1.0030 if n_idx % 2 == 0 else 0.9970
            w1 = 2.0 * math.pi * freq
            w2 = 2.0 * math.pi * (freq * detune)
            weight = 0.26 / (1.0 + 0.25 * n_idx)
            pad_l += weight * (np.sin(w1 * tb) + 0.28 * np.sin(2.0 * w1 * tb) + 0.08 * np.sin(3.0 * w1 * tb))
            pad_r += weight * (np.sin(w2 * tb + 0.35) + 0.28 * np.sin(2.0 * w2 * tb + 0.2) + 0.08 * np.sin(3.0 * w2 * tb))
        pad_l *= env_b
        pad_r *= env_b

        # 2) FM Rhodes electric-piano harmonic bell chords (gentle rhythmic stab + upper color)
        rhodes_l = np.zeros(seg_len, dtype=np.float32)
        rhodes_r = np.zeros(seg_len, dtype=np.float32)
        for r_idx, roff in enumerate((0.05, 1.95)):
            r_start = int(roff * sr)
            if r_start >= seg_len:
                continue
            r_len = min(seg_len - r_start, int(2.1 * sr))
            r_dur = float(r_len) / float(sr)
            f_rhodes = chord[(b + r_idx * 2) % len(chord)] * (2.0 if r_idx == 1 else 1.0)
            tone = 0.16 * _synth_fm_rhodes_note(f_rhodes, r_dur, sample_rate=sr)[:r_len]
            pan = 0.32 if (r_idx % 2 == 0) else 0.68
            rhodes_l[r_start : r_start + r_len] += tone * (1.0 - pan * 0.45)
            rhodes_r[r_start : r_start + r_len] += tone * (0.55 + pan * 0.45)

        # 3) Karplus-Strong plucked acoustic / zither arpeggio notes
        pluck_l = np.zeros(seg_len, dtype=np.float32)
        pluck_r = np.zeros(seg_len, dtype=np.float32)
        arp_offsets = (0.18, 0.72, 1.28, 1.82, 2.38, 2.94, 3.45)
        for k, boff in enumerate(arp_offsets):
            n_start = int(boff * sr)
            if n_start >= seg_len:
                continue
            note_len = min(seg_len - n_start, int(1.65 * sr))
            f_note = chord[(k + b) % len(chord)] * (2.0 if k in (2, 4, 6) else 1.0)
            plucked = 0.19 * _karplus_strong_pluck(
                f_note,
                float(note_len) / float(sr),
                sample_rate=sr,
                seed=101 + b * 17 + k,
            )[:note_len]
            pan = 0.25 + 0.50 * ((k % 4) / 3.0)
            pluck_l[n_start : n_start + note_len] += plucked * (1.15 - 0.55 * pan)
            pluck_r[n_start : n_start + note_len] += plucked * (0.60 + 0.55 * pan)

        dry_l[start:end] += pad_l + rhodes_l + pluck_l
        dry_r[start:end] += pad_r + rhodes_r + pluck_r
        send_l[start:end] += 0.25 * pad_l + 0.45 * rhodes_l + 0.52 * pluck_l
        send_r[start:end] += 0.25 * pad_r + 0.45 * rhodes_r + 0.52 * pluck_r

    # 4) Stereo concert-hall FFT convolution reverb
    wet_l, wet_r = _convolve_stereo_reverb(send_l, send_r, sample_rate=sr)
    left = dry_l + 0.34 * wet_l
    right = dry_r + 0.34 * wet_r

    # Master fade-in & fade-out + dialogue ducking envelope
    master_env = _build_ducking_envelope(total_n, sr, dialogue_windows=dialogue_windows)
    fi = min(int(0.85 * sr), total_n // 4)
    fo = min(int(1.25 * sr), total_n // 4)
    if fi > 0:
        master_env[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
    if fo > 0:
        master_env[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)

    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-5)
    norm_scale = 0.58 / peak
    left = np.clip(left * norm_scale * master_env, -0.98, 0.98)
    right = np.clip(right * norm_scale * master_env, -0.98, 0.98)

    stereo_pcm = np.empty((total_n, 2), dtype=np.int16)
    stereo_pcm[:, 0] = (left * 32767.0).astype(np.int16)
    stereo_pcm[:, 1] = (right * 32767.0).astype(np.int16)

    with wave.open(str(target_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo_pcm.tobytes())

    return target_path


# ---------------------------------------------------------------------------
# 4. Drama Pacing (speed_timeline) & SRT Subtitle Export
# ---------------------------------------------------------------------------


def speed_timeline(
    cues: list[dict[str, Any]],
    speed: float = 1.0,
    offset_sec: float = 0.0,
) -> list[dict[str, Any]]:
    """Remap subtitle/timeline cues accurately for a given playback speed multiplier (e.g. 1.0x - 1.20x)."""
    spd = max(0.5, min(2.0, float(speed or 1.0)))
    remapped: list[dict[str, Any]] = []
    for idx, cue in enumerate(cues or []):
        c = dict(cue)
        s_raw = float(c.get("start") if c.get("start") is not None else c.get("start_sec", 0.0))
        e_raw = float(c.get("end") if c.get("end") is not None else c.get("end_sec", s_raw + 2.0))
        s_new = round((s_raw / spd) + offset_sec, 3)
        e_new = round(max(s_new + 0.25, (e_raw / spd) + offset_sec), 3)
        c["index"] = int(c.get("index") or (idx + 1))
        c["start"] = s_new
        c["end"] = e_new
        c["start_sec"] = s_new
        c["end_sec"] = e_new
        remapped.append(c)
    return remapped


def format_srt_timestamp(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000.0)))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def build_cues_from_shots(
    shots: list[dict[str, Any]],
    *,
    pre_roll_sec: float = 0.0,
    shot_durations: list[float] | None = None,
    speed: float = 1.0,
) -> list[dict[str, Any]]:
    """Extract dialogue cues aligned with exact shot start offsets and remap by drama speed."""
    cursor = max(0.0, float(pre_roll_sec or 0.0))
    raw_cues: list[dict[str, Any]] = []

    for idx, sh in enumerate(shots or []):
        dur = (
            float(shot_durations[idx])
            if shot_durations and idx < len(shot_durations)
            else float(sh.get("duration_sec") or 8.0)
        )
        lines = [ln for ln in (sh.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
        if lines:
            usable = max(0.8, dur - 0.35)
            slot = usable / len(lines)
            for l_idx, ln in enumerate(lines):
                spk = str(ln.get("speaker") or "").strip()
                txt = str(ln.get("text") or "").strip()
                c_start = cursor + 0.15 + l_idx * slot
                c_end = min(cursor + dur - 0.1, c_start + slot - 0.08)
                label = f"{spk}: {txt}" if spk else txt
                raw_cues.append(
                    {
                        "index": len(raw_cues) + 1,
                        "shot_num": int(sh.get("shot_num") or (idx + 1)),
                        "start": round(c_start, 3),
                        "end": round(max(c_start + 0.4, c_end), 3),
                        "speaker": spk,
                        "text": label,
                    }
                )
        cursor += dur

    return speed_timeline(raw_cues, speed=speed)


def export_srt(
    cues_or_shots: Any,
    out_path: Path | str,
    *,
    speed: float = 1.0,
    pre_roll_sec: float = 0.0,
    already_scaled: bool = False,
) -> Path:
    """Export UTF-8 SubRip (.srt) file from either cue dicts or shot dicts."""
    if isinstance(cues_or_shots, (Path, str)) and isinstance(out_path, list):
        cues_or_shots, out_path = out_path, cues_or_shots

    target_path = Path(out_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    items = list(cues_or_shots or [])

    if items and isinstance(items[0], dict) and ("lines" in items[0] or "veo_prompt" in items[0] or "shot_num" in items[0] and "start" not in items[0]):
        cues = build_cues_from_shots(items, pre_roll_sec=pre_roll_sec, speed=speed)
    else:
        cues = items if already_scaled else speed_timeline(items, speed=speed, offset_sec=pre_roll_sec)

    blocks: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        s_ts = format_srt_timestamp(float(cue.get("start", cue.get("start_sec", 0.0))))
        e_ts = format_srt_timestamp(float(cue.get("end", cue.get("end_sec", 2.0))))
        txt = str(cue.get("text") or "").strip()
        if txt:
            blocks.append(f"{idx}\n{s_ts} --> {e_ts}\n{txt}\n")

    content = "\n".join(blocks) if blocks else "1\n00:00:00,200 --> 00:00:02,200\n[Flow Film Studio]\n"
    _atomic_write_text(target_path, content, encoding="utf-8")
    return target_path


# ---------------------------------------------------------------------------
# 5. FFmpeg Media Inspection, Speech Onset Detection & Segment Builders
# ---------------------------------------------------------------------------


def _escape_concat_path(path: Path) -> str:
    """Escape apostrophes so FFmpeg concat demuxer handles any local path safely."""
    return str(path.resolve().as_posix()).replace("'", "'\\''")


def _inspect_media(ffmpeg_bin: str, media_path: Path) -> tuple[float, bool]:
    """Return (duration_sec, has_audio_stream) by parsing ffmpeg -i stderr (zero ffprobe dependency)."""
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-nostdin", "-i", str(media_path)],
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
        **_popen_kwargs(),
    )
    info = (proc.stderr or "") + "\n" + (proc.stdout or "")
    dur = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if m:
        dur = int(m.group(1)) * 3600.0 + int(m.group(2)) * 60.0 + float(m.group(3))
    has_audio = bool(re.search(r"Stream\s+#\d+:\d+.*?Audio:", info))
    return (dur, has_audio)


def _run_ffmpeg(cmd: list[str]) -> None:
    proc = subprocess.run(
        cmd,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
        **_popen_kwargs(),
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-900:]
        raise RuntimeError(f"FFmpeg lỗi (code {proc.returncode}): {tail}")


def detect_speech_window(
    clip_path: Path | str,
    fallback_duration: float = 8.0,
) -> tuple[float, float, float]:
    """Detect active audio/speech `(speech_start, speech_end, total_dur)` via FFmpeg silencedetect."""
    ff = find_ffmpeg()
    p = Path(clip_path)
    if not p.is_file():
        fb = max(0.5, float(fallback_duration or 8.0))
        return (0.0, round(fb, 3), round(fb, 3))

    total_dur, has_audio = _inspect_media(ff, p)
    if total_dur <= 0.05:
        total_dur = max(0.5, float(fallback_duration or 8.0))
    if not has_audio:
        return (0.0, round(total_dur, 3), round(total_dur, 3))

    try:
        proc = subprocess.run(
            [
                ff,
                "-hide_banner",
                "-nostdin",
                "-i",
                str(p),
                "-vn",
                "-af",
                "silencedetect=noise=-34dB:d=0.28",
                "-f",
                "null",
                "-",
            ],
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=60,
            check=False,
            **_popen_kwargs(),
        )
        info = (proc.stderr or "") + "\n" + (proc.stdout or "")
    except Exception:
        return (0.0, round(total_dur, 3), round(total_dur, 3))

    silences: list[tuple[float, float]] = []
    cur_start: float | None = None
    for match in re.finditer(r"silence_(start|end):\s*(-?[\d.]+)", info):
        kind = match.group(1)
        t_val = max(0.0, min(total_dur, float(match.group(2))))
        if kind == "start":
            if cur_start is None:
                cur_start = t_val
        else:
            s0 = cur_start if cur_start is not None else 0.0
            if t_val > s0:
                silences.append((s0, t_val))
            cur_start = None
    if cur_start is not None and total_dur > cur_start:
        silences.append((cur_start, total_dur))

    silences.sort()
    active: list[tuple[float, float]] = []
    cursor = 0.0
    for s_start, s_end in silences:
        if s_start - cursor >= 0.10:
            active.append((cursor, s_start))
        cursor = max(cursor, s_end)
    if total_dur - cursor >= 0.10:
        active.append((cursor, total_dur))

    if not active:
        return (0.0, round(total_dur, 3), round(total_dur, 3))

    return (round(active[0][0], 3), round(active[-1][1], 3), round(total_dur, 3))


def _atempo_filter(speed: float) -> str:
    spd = max(0.5, min(4.0, float(speed)))
    stages: list[str] = []
    rem = spd
    while rem > 2.0:
        stages.append("atempo=2.0")
        rem /= 2.0
    while rem < 0.5:
        stages.append("atempo=0.5")
        rem /= 0.5
    stages.append(f"atempo={rem:.5f}")
    return ",".join(stages)


def _build_overlay_inputs_and_fc(
    v_chain: str,
    width: int,
    height: int,
    target_dur: float,
    inputs: list[str],
    next_idx: int,
    *,
    overlay_png: Path | None = None,
    overlay_end_sec: float = 3.8,
    extra_overlays: list[tuple[float, float, Path]] | None = None,
) -> tuple[str, int]:
    """Append looped RGBA overlay PNG inputs and build FFmpeg filtergraph up to `[vout]`."""
    overlay_idx: int | None = None
    if overlay_png and Path(overlay_png).is_file():
        inputs.extend(["-loop", "1", "-t", f"{target_dur:.3f}", "-i", str(overlay_png)])
        overlay_idx = next_idx
        next_idx += 1

    extra_entries: list[tuple[int, float, float]] = []
    for ov_s, ov_e, ov_p in extra_overlays or []:
        p = Path(ov_p)
        if p.is_file() and float(ov_e) > float(ov_s) and float(ov_s) < target_dur:
            inputs.extend(["-loop", "1", "-t", f"{target_dur:.3f}", "-i", str(p)])
            extra_entries.append((next_idx, float(ov_s), float(ov_e)))
            next_idx += 1

    if overlay_idx is None and not extra_entries:
        return (f"{v_chain}[vout]", next_idx)

    parts: list[str] = [f"{v_chain}[base]"]
    cur_label = "base"
    step = 0

    if overlay_idx is not None:
        ov_end = min(target_dur, max(0.8, float(overlay_end_sec)))
        step += 1
        next_label = f"vov{step}"
        parts.append(f"[{overlay_idx}:v]scale={width}:{height},format=rgba[ov{step}]")
        parts.append(
            f"[{cur_label}][ov{step}]overlay=0:0:enable='between(t,0.10,{ov_end:.3f})':format=auto[{next_label}]"
        )
        cur_label = next_label

    for ov_idx, ov_s, ov_e in extra_entries:
        s_clamped = max(0.0, min(max(0.0, target_dur - 0.05), ov_s))
        e_clamped = min(target_dur, max(s_clamped + 0.10, ov_e))
        step += 1
        next_label = f"vov{step}"
        parts.append(f"[{ov_idx}:v]scale={width}:{height},format=rgba[eov{step}]")
        parts.append(
            f"[{cur_label}][eov{step}]overlay=0:0:enable='between(t,{s_clamped:.3f},{e_clamped:.3f})':format=auto[{next_label}]"
        )
        cur_label = next_label

    parts.append(f"[{cur_label}]format=yuv420p[vout]")
    return (";".join(parts), next_idx)


def _render_still_card_segment(
    ffmpeg_bin: str,
    png_path: Path,
    seg_path: Path,
    duration_sec: float,
    width: int,
    height: int,
) -> float:
    dur = max(1.0, float(duration_sec))
    fade_out_st = max(0.2, dur - 0.35)
    vf = (
        f"setpts=PTS-STARTPTS,"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=24,format=yuv420p,"
        f"fade=t=in:st=0:d=0.30,fade=t=out:st={fade_out_st:.2f}:d=0.30"
    )
    af = f"asetpts=PTS-STARTPTS,aresample=44100:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=stereo,apad=whole_dur={dur:.3f},atrim=0:{dur:.3f}"
    _run_ffmpeg(
        [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-loop",
            "1",
            "-t",
            f"{dur:.3f}",
            "-i",
            str(png_path),
            "-f",
            "lavfi",
            "-t",
            f"{dur:.3f}",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-vf",
            vf,
            "-af",
            af,
            "-t",
            f"{dur:.3f}",
            "-video_track_timescale",
            "90000",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(seg_path),
        ]
    )
    return dur


def render_ken_burns_segment(
    ffmpeg_bin: str,
    image_path: Path,
    seg_path: Path,
    duration_sec: float,
    width: int,
    height: int,
    *,
    overlay_png: Path | None = None,
    overlay_end_sec: float = 3.6,
    extra_overlays: list[tuple[float, float, Path]] | None = None,
) -> float:
    """Render a smooth 24fps Ken Burns zoom MP4 + silent stereo AAC from a still frame image."""
    dur = max(1.0, float(duration_sec or 4.0))
    frames = max(24, int(round(dur * 24.0)))
    sw = max(width, ((int(round(width * 1.25)) + 1) // 2) * 2)
    sh = max(height, ((int(round(height * 1.25)) + 1) // 2) * 2)

    inputs: list[str] = ["-i", str(image_path)]
    v_chain = (
        f"[0:v]scale={sw}:{sh}:force_original_aspect_ratio=increase,"
        f"crop={sw}:{sh},"
        f"zoompan=z='1+0.08*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={width}x{height}:fps=24,"
        f"setsar=1,format=yuv420p"
    )
    v_fc, next_idx = _build_overlay_inputs_and_fc(
        v_chain,
        width,
        height,
        dur,
        inputs,
        next_idx=1,
        overlay_png=overlay_png,
        overlay_end_sec=overlay_end_sec,
        extra_overlays=extra_overlays,
    )
    inputs.extend(["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])
    a_fc = (
        f"[{next_idx}:a]asetpts=PTS-STARTPTS,aresample=44100:async=1:first_pts=0,"
        f"aformat=sample_fmts=fltp:channel_layouts=stereo,apad=whole_dur={dur:.3f},atrim=0:{dur:.3f}[aout]"
    )
    _run_ffmpeg(
        [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *inputs,
            "-filter_complex",
            f"{v_fc};{a_fc}",
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-t",
            f"{dur:.3f}",
            "-video_track_timescale",
            "90000",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(seg_path),
        ]
    )
    actual_dur, _ = _inspect_media(ffmpeg_bin, seg_path)
    return actual_dur if actual_dur > 0.2 else dur


def _normalize_clip_segment(
    ffmpeg_bin: str,
    src_clip: Path,
    seg_path: Path,
    width: int,
    height: int,
    *,
    start_sec: float = 0.0,
    max_duration_sec: float | None = None,
    overlay_png: Path | None = None,
    overlay_end_sec: float = 3.8,
    fade_edges: bool = False,
    crop_fill: bool = False,
    extra_overlays: list[tuple[float, float, Path]] | None = None,
    is_silent_beat: bool = False,
    bury_stray_speech: bool = False,
    level_dialogue: bool = True,
) -> float:
    orig_dur, has_audio = _inspect_media(ffmpeg_bin, src_clip)
    ss = max(0.0, float(start_sec or 0.0))
    if orig_dur > 0.5:
        ss = min(ss, max(0.0, orig_dur - 0.5))
    avail_dur = max(0.2, orig_dur - ss) if orig_dur > 0.1 else float(max_duration_sec or 8.0)
    target_dur = avail_dur
    if max_duration_sec is not None and max_duration_sec > 0:
        target_dur = min(target_dur, float(max_duration_sec))
    target_dur = max(0.5, target_dur)

    inputs: list[str] = ["-ss", f"{ss:.3f}", "-i", str(src_clip)] if ss > 0.02 else ["-i", str(src_clip)]
    next_idx = 1

    if crop_fill:
        scale_part = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    else:
        scale_part = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"

    v_chain = f"[0:v]setpts=PTS-STARTPTS,{scale_part},setsar=1,fps=24,format=yuv420p"
    if fade_edges and target_dur >= 0.8:
        fo = max(0.15, target_dur - 0.28)
        v_chain += f",fade=t=in:st=0:d=0.22,fade=t=out:st={fo:.2f}:d=0.25"

    v_fc, next_idx = _build_overlay_inputs_and_fc(
        v_chain,
        width,
        height,
        target_dur,
        inputs,
        next_idx=next_idx,
        overlay_png=overlay_png,
        overlay_end_sec=overlay_end_sec,
        extra_overlays=extra_overlays,
    )

    silent_idx: int | None = None
    if not has_audio:
        inputs.extend(["-f", "lavfi", "-t", f"{target_dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])
        silent_idx = next_idx
        next_idx += 1

    audio_src = f"{silent_idx}:a" if silent_idx is not None else "0:a"
    a_chain = (
        f"[{audio_src}]asetpts=PTS-STARTPTS,aresample=44100:async=1:first_pts=0,"
        f"aformat=sample_fmts=fltp:channel_layouts=stereo,apad=whole_dur={target_dur:.3f},atrim=0:{target_dur:.3f}"
    )
    if silent_idx is None:
        if bury_stray_speech or is_silent_beat:
            a_chain += ",volume=0.12,lowpass=f=420"
        elif level_dialogue:
            a_chain += ",dynaudnorm=f=150:g=11:p=0.9"
        if target_dur >= 0.25:
            fade_out_st = max(0.05, target_dur - 0.04)
            a_chain += f",afade=t=in:st=0:d=0.03,afade=t=out:st={fade_out_st:.3f}:d=0.04"
    a_fc = f"{a_chain}[aout]"

    _run_ffmpeg(
        [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *inputs,
            "-filter_complex",
            f"{v_fc};{a_fc}",
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-t",
            f"{target_dur:.3f}",
            "-video_track_timescale",
            "90000",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(seg_path),
        ]
    )
    actual_dur, _ = _inspect_media(ffmpeg_bin, seg_path)
    return actual_dur if actual_dur > 0.2 else target_dur


def make_hook(
    clip_path: Path | str,
    out_path: Path | str,
    *,
    duration_sec: float = 3.0,
    aspect_ratio: str = "16:9",
    resolution: str = "720p",
) -> Path:
    """Extract a Cold Open Hook clip starting around active speech onset from a climax shot."""
    ff = find_ffmpeg()
    src = Path(clip_path)
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    w, h = resolution_for_ratio(aspect_ratio, resolution)
    dur_req = max(1.0, float(duration_sec or 3.0))
    sp_start, _sp_end, total_dur = detect_speech_window(src)
    start_sec = max(0.0, min(sp_start - 0.15, max(0.0, total_dur - dur_req))) if sp_start > 0.4 else 0.0
    _normalize_clip_segment(
        ff,
        src,
        dst,
        w,
        h,
        start_sec=start_sec,
        max_duration_sec=dur_req,
        fade_edges=True,
        crop_fill=str(resolution or "720p").strip().lower() in ("1080p", "1080", "fhd", "fullhd"),
    )
    return dst


def extract_recap_clip(
    prev_clips_or_video: list[Path | str] | Path | str,
    out_path: Path | str,
    *,
    max_duration_sec: float = 5.0,
    aspect_ratio: str = "16:9",
    recap_label: str = "Tập trước…",
    resolution: str = "720p",
) -> Path:
    """Build a 'Tập trước…' recap intro clip from Episode N-1 climax clips aligned to speech onset."""
    ff = find_ffmpeg()
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    w, h = resolution_for_ratio(aspect_ratio, resolution)
    is_1080 = str(resolution or "720p").strip().lower() in ("1080p", "1080", "fhd", "fullhd")

    sources: list[Path] = []
    if isinstance(prev_clips_or_video, (list, tuple)):
        valid = [Path(p) for p in prev_clips_or_video if p and Path(p).is_file()]
        sources = valid[-2:] if len(valid) >= 2 else valid
    elif prev_clips_or_video and Path(prev_clips_or_video).is_file():
        sources = [Path(prev_clips_or_video)]

    if not sources:
        raise FileNotFoundError("Không có clip tập trước để trích xuất recap.")

    with tempfile.TemporaryDirectory(prefix="flow_recap_") as tmp:
        tmp_dir = Path(tmp)
        badge_png = render_recap_card_png(
            tmp_dir / "recap_badge.png",
            recap_label,
            transparent_overlay=True,
            aspect_ratio=aspect_ratio,
            size=(w, h),
        )
        per_clip = max(1.5, float(max_duration_sec) / len(sources))
        norm_segs: list[Path] = []
        for idx, sp in enumerate(sources):
            seg = tmp_dir / f"rseg_{idx:02d}.mp4"
            sp_start, _sp_end, sp_total = detect_speech_window(sp)
            start_sec = max(0.0, min(sp_start - 0.15, max(0.0, sp_total - per_clip))) if sp_start > 0.4 else 0.0
            _normalize_clip_segment(
                ff,
                sp,
                seg,
                w,
                h,
                start_sec=start_sec,
                max_duration_sec=per_clip,
                overlay_png=badge_png,
                overlay_end_sec=per_clip,
                fade_edges=True,
                crop_fill=is_1080,
            )
            norm_segs.append(seg)

        if len(norm_segs) == 1:
            shutil.copy2(norm_segs[0], dst)
        else:
            concat_txt = tmp_dir / "concat.txt"
            concat_txt.write_text(
                "\n".join(f"file '{_escape_concat_path(p)}'" for p in norm_segs),
                encoding="utf-8",
            )
            _run_ffmpeg(
                [
                    ff,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_txt),
                    "-c",
                    "copy",
                    str(dst),
                ]
            )
    return dst


# ---------------------------------------------------------------------------
# 6. Master Film Assembly (Hook + Recap + Title + Lower-Thirds + BGM Ducking + Speed + Subs + -16 LUFS)
# ---------------------------------------------------------------------------


def _merge_ducking_windows(
    windows: list[tuple[float, float]],
    gap: float = 0.35,
    max_spans: int = 160,
) -> list[tuple[float, float]]:
    """Sort and merge adjacent dialogue windows so FFmpeg volume ducking expressions stay compact."""
    cleaned = sorted((max(0.0, float(s)), max(0.0, float(e))) for s, e in windows if float(e) > float(s) + 0.02)
    if not cleaned:
        return []
    merged: list[tuple[float, float]] = [cleaned[0]]
    for s, e in cleaned[1:]:
        ps, pe = merged[-1]
        if s <= pe + gap:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged[:max_spans]


def _allocate_line_cues(
    lines: list[dict[str, Any]],
    start_sec: float,
    end_sec: float,
    shot_num: int,
    *,
    cursor_offset: float = 0.0,
) -> list[dict[str, Any]]:
    """Distribute dialogue lines proportionally by character weight across a speech window."""
    if not lines:
        return []
    win_start = float(start_sec)
    win_end = max(win_start + 0.45, float(end_sec))
    usable = max(0.45, win_end - win_start)
    weights = [max(4, len(str(ln.get("text") or "").strip())) for ln in lines]
    total_w = max(1, sum(weights))

    out: list[dict[str, Any]] = []
    pos = win_start
    for idx, (ln, wt) in enumerate(zip(lines, weights)):
        spk = str(ln.get("speaker") or "").strip()
        txt = str(ln.get("text") or "").strip()
        if not txt:
            continue
        frac = wt / total_w
        dur_l = usable * frac
        c_start = pos
        c_end = win_end if idx == len(lines) - 1 else min(win_end, max(c_start + 0.35, c_start + dur_l - 0.04))
        pos = min(win_end, c_end + 0.04)
        label = f"{spk}: {txt}" if spk else txt
        out.append(
            {
                "shot_num": shot_num,
                "start": round(cursor_offset + c_start, 3),
                "end": round(cursor_offset + max(c_start + 0.35, c_end), 3),
                "local_start": round(c_start, 3),
                "local_end": round(max(c_start + 0.35, c_end), 3),
                "speaker": spk,
                "raw_text": txt,
                "text": label,
            }
        )
    return out


def _render_transition_segment(
    ffmpeg_bin: str,
    kind: str,
    out_mp4: Path,
    width: int,
    height: int,
) -> float:
    """Render a short cinematic transition clip (white_flash, dip_to_black, glitch_cut) at 24fps."""
    k = str(kind or "").strip().lower()
    if k == "white_flash":
        dur = 0.25
        vf = f"color=c=white:s={width}x{height}:r=24:d={dur:.3f},fade=t=out:st=0.05:d=0.20,format=yuv420p"
    elif k == "dip_to_black":
        dur = 0.35
        vf = f"color=c=black:s={width}x{height}:r=24:d={dur:.3f},format=yuv420p"
    elif k == "glitch_cut":
        dur = 0.22
        vf = (
            f"color=c=0x081612:s={width}x{height}:r=24:d={dur:.3f},"
            f"noise=alls=65:allf=t+u,eq=contrast=1.6:saturation=2.0,format=yuv420p"
        )
    else:
        return 0.0

    enc = probe_video_encoder(ffmpeg_bin)
    v_args = ["-c:v", "libx264", "-preset", "fast", "-crf", "18"] if enc == "libx264" else ["-c:v", enc, "-b:v", "5M"]
    af = (
        f"asetpts=PTS-STARTPTS,aresample=44100:async=1:first_pts=0,"
        f"aformat=sample_fmts=fltp:channel_layouts=stereo,apad=whole_dur={dur:.3f},atrim=0:{dur:.3f}"
    )
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"{vf},setpts=PTS-STARTPTS,fps=24",
        "-f",
        "lavfi",
        "-t",
        f"{dur:.3f}",
        "-i",
        "anullsrc=r=44100:cl=stereo",
        "-af",
        af,
        "-t",
        f"{dur:.3f}",
        "-video_track_timescale",
        "90000",
        *v_args,
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "192k",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, timeout=30, **_popen_kwargs())
    return dur


def _build_foley_track_wav(
    foley_events: list[tuple[float, str]],
    duration_sec: float,
    out_wav: Path,
    tmp_dir: Path,
) -> Path | None:
    """Mix scheduled Pure-NumPy Foley SFX cues onto a stereo 44.1kHz WAV aligned to the film timeline."""
    if not foley_events:
        return None
    try:
        from . import foley as _foley
    except ImportError:
        return None

    sr = 44100
    total_samples = max(sr, int(round(max(0.5, duration_sec) * sr)))
    mix = np.zeros((total_samples, 2), dtype=np.float32)

    sfx_cache_dir = tmp_dir / "sfx_cache"
    sfx_cache_dir.mkdir(parents=True, exist_ok=True)
    synth_map = {
        "phone_vibrate": ("sfx_phone_vibrate.wav", _foley.synthesize_phone_vibrate),
        "vibrate": ("sfx_phone_vibrate.wav", _foley.synthesize_phone_vibrate),
        "rapid_clicks": ("sfx_rapid_clicks.wav", _foley.synthesize_rapid_mouse_clicks),
        "clicks": ("sfx_rapid_clicks.wav", _foley.synthesize_rapid_mouse_clicks),
        "metal_ting": ("sfx_metal_ting.wav", _foley.synthesize_metal_ting),
        "ting": ("sfx_metal_ting.wav", _foley.synthesize_metal_ting),
        "heartbeat": ("sfx_heartbeat.wav", _foley.synthesize_heartbeat_loop),
        "glitch": ("sfx_glitch_burst.wav", _foley.synthesize_glitch_burst),
        "glitch_burst": ("sfx_glitch_burst.wav", _foley.synthesize_glitch_burst),
        "alarm": ("sfx_margin_alarm.wav", _foley.synthesize_margin_call_alarm),
        "margin_alarm": ("sfx_margin_alarm.wav", _foley.synthesize_margin_call_alarm),
    }

    added_any = False
    for event_t, raw_name in foley_events:
        key = str(raw_name or "").strip().lower().replace(".wav", "").replace("sfx_", "")
        entry = synth_map.get(key)
        if not entry:
            continue
        fname, fn = entry
        wav_p = sfx_cache_dir / fname
        if not wav_p.is_file():
            fn(wav_p)
        s_idx = max(0, int(round(event_t * sr)))
        if s_idx >= total_samples:
            continue
        with wave.open(str(wav_p), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
            ch = wf.getnchannels()
            pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            pcm = pcm.reshape(-1, ch) if ch == 2 else np.repeat(pcm[:, None], 2, axis=1)
        s_len = min(len(pcm), total_samples - s_idx)
        if s_len > 0:
            mix[s_idx : s_idx + s_len] += pcm[:s_len] * 0.85
            added_any = True

    if not added_any:
        return None
    clipped = np.clip(mix * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(clipped.tobytes())
    return out_wav


def _run_ffmpeg_capture(cmd: list[str]) -> tuple[str, str]:
    """Run FFmpeg and return (stdout, stderr), raising RuntimeError on non-zero exit."""
    proc = subprocess.run(
        cmd,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
        **_popen_kwargs(),
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-900:]
        raise RuntimeError(f"FFmpeg lỗi (code {proc.returncode}): {tail}")
    return (proc.stdout or "", proc.stderr or "")


def resolve_loudness_settings(
    loudness_platform: str | None = None,
    loudness_target_lufs: float | None = None,
) -> dict[str, Any]:
    """Resolve platform preset and/or explicit target LUFS without forcing -16 LUFS across platforms."""
    if loudness_target_lufs is not None:
        target = round(max(-36.0, min(-5.0, float(loudness_target_lufs))), 2)
        raw_p = str(loudness_platform or "").strip().lower()
        canonical = _LOUDNESS_ALIASES.get(raw_p, raw_p or "custom")
        if canonical in _LOUDNESS_SPECS:
            _def_i, tp, lra = _LOUDNESS_SPECS[canonical]
        else:
            tp = -1.0 if target >= -15.0 else -1.5
            lra = 11.0
        return {
            "platform": canonical,
            "target_lufs": target,
            "true_peak_db": tp,
            "lra": lra,
            "source": "explicit_target_lufs",
        }

    if loudness_platform is not None and str(loudness_platform).strip():
        raw_p = str(loudness_platform).strip().lower()
        if raw_p in LOUDNESS_PRESETS:
            canonical = raw_p
        elif raw_p in _LOUDNESS_ALIASES:
            canonical = _LOUDNESS_ALIASES[raw_p]
        else:
            raise ValueError(
                f"Unknown loudness_platform '{loudness_platform}'. Supported presets: {sorted(LOUDNESS_PRESETS)}"
            )
        target, tp, lra = _LOUDNESS_SPECS[canonical]
        return {
            "platform": canonical,
            "target_lufs": float(target),
            "true_peak_db": float(tp),
            "lra": float(lra),
            "source": "platform_preset",
        }

    # Legacy default when neither platform nor explicit target is specified
    target, tp, lra = _LOUDNESS_SPECS["podcast_legacy"]
    return {
        "platform": "podcast_legacy",
        "target_lufs": float(target),
        "true_peak_db": float(tp),
        "lra": float(lra),
        "source": "legacy_default",
    }


def validate_shot_qc_gate(
    shots: list[dict[str, Any]],
    *,
    allow_failed_qc_clips: bool = False,
) -> list[dict[str, Any]]:
    """Block FAIL-QC clips from master assembly unless explicitly overridden or allowed."""
    audit: list[dict[str, Any]] = []
    blocked: list[str] = []

    for idx, sh in enumerate(shots):
        shot_num = int(sh.get("shot_num") or (idx + 1))
        qc_dict = sh.get("qc") if isinstance(sh.get("qc"), dict) else {}
        qc_status = str(sh.get("qc_status") or "").strip().upper()
        verdict = str(
            qc_dict.get("verdict")
            or qc_dict.get("qc_status")
            or qc_dict.get("status")
            or ""
        ).strip().upper()
        passed_flag = qc_dict.get("passed")

        override_ok = bool(
            sh.get("qc_override_approved")
            or sh.get("approved_override")
            or qc_dict.get("override_approved")
            or qc_dict.get("qc_override_approved")
        )
        if not override_ok and isinstance(sh.get("approval_records"), list):
            for rec in sh["approval_records"]:
                if isinstance(rec, dict) and str(rec.get("decision") or "").upper() in ("APPROVED", "OVERRIDE_APPROVED"):
                    meta = rec.get("metadata") if isinstance(rec.get("metadata"), dict) else {}
                    if meta.get("override") or "override" in str(rec.get("reason") or "").lower():
                        override_ok = True
                        break

        is_failed = (
            qc_status in ("FAIL", "FAILED")
            or verdict in ("FAIL", "FAILED")
            or (passed_flag is False and verdict not in ("PASS", "WARN", "APPROVED", "OK"))
        )

        reason = str(
            qc_dict.get("reason")
            or sh.get("qc_notes")
            or (", ".join(str(x) for x in (qc_dict.get("failure_reasons") or [])) if qc_dict.get("failure_reasons") else "")
            or qc_status
            or verdict
            or "qc_fail"
        ).strip()

        status_label = qc_status or verdict or ("FAIL" if is_failed else ("PASS" if passed_flag is True else "UNSPECIFIED"))
        entry = {
            "shot_num": shot_num,
            "qc_status": status_label,
            "is_failed": bool(is_failed),
            "override_approved": bool(override_ok),
            "allowed": bool((not is_failed) or override_ok or allow_failed_qc_clips),
            "reason": reason if is_failed else "",
        }
        audit.append(entry)
        if is_failed and not override_ok and not allow_failed_qc_clips:
            blocked.append(f"shot {shot_num} ({reason})")

    if blocked:
        raise QCGateError(
            "[STAGE 09 QC GATE] Không thể đưa clip FAIL QC vào Master khi chưa có phê duyệt ngoại lệ "
            f"(qc_override_approved=True): {', '.join(blocked)}."
        )
    return audit


def validate_transitions(shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate requested transitions across shot cuts and record applied fallbacks."""
    out: list[dict[str, Any]] = []
    for idx, sh in enumerate(shots):
        shot_num = int(sh.get("shot_num") or (idx + 1))
        req = str(sh.get("transition") or "").strip().lower()
        is_supported = req in SUPPORTED_TRANSITIONS
        if idx == 0:
            note = "transition_before_first_shot_skipped" if req and req not in ("", "none", "cut") else "opening_shot"
            out.append(
                {
                    "shot_num": shot_num,
                    "requested": req or "none",
                    "applied": "none",
                    "valid": is_supported,
                    "duration_sec": 0.0,
                    "note": note,
                }
            )
            continue

        if not req or req in ("none", "cut"):
            out.append(
                {
                    "shot_num": shot_num,
                    "requested": req or "cut",
                    "applied": "cut",
                    "valid": True,
                    "duration_sec": 0.0,
                    "note": "straight_cut",
                }
            )
        elif is_supported:
            dur_map = {"white_flash": 0.25, "dip_to_black": 0.35, "glitch_cut": 0.22}
            out.append(
                {
                    "shot_num": shot_num,
                    "requested": req,
                    "applied": req,
                    "valid": True,
                    "duration_sec": dur_map.get(req, 0.0),
                    "note": "ok",
                }
            )
        else:
            out.append(
                {
                    "shot_num": shot_num,
                    "requested": req,
                    "applied": "cut",
                    "valid": False,
                    "duration_sec": 0.0,
                    "note": f"unsupported_transition_fallback_to_cut:{req}",
                }
            )
    return out


def validate_scene_order_and_coverage(
    shots: list[dict[str, Any]],
    expected_plan: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate scene sequence ordering and planned shot coverage."""
    assembled_shot_nums = [int(sh.get("shot_num") or (idx + 1)) for idx, sh in enumerate(shots)]
    raw_scenes = [int(sh.get("scene_num") or 1) for sh in shots]
    scene_sequence: list[int] = []
    for sc in raw_scenes:
        if not scene_sequence or scene_sequence[-1] != sc:
            scene_sequence.append(sc)

    monotonic = all(b >= a for a, b in zip(scene_sequence, scene_sequence[1:]))
    issues: list[str] = []
    if not monotonic:
        issues.append(f"non_monotonic_scene_order:{scene_sequence}")

    expected_scene_order: list[int] | None = None
    planned_shot_nums: list[int] = list(assembled_shot_nums)
    if isinstance(expected_plan, dict):
        if isinstance(expected_plan.get("scene_order"), list):
            expected_scene_order = [int(x) for x in expected_plan["scene_order"]]
        elif isinstance(expected_plan.get("scenes"), list):
            tmp_sc: list[int] = []
            for idx_s, sc_item in enumerate(expected_plan["scenes"]):
                sc_val = int(sc_item.get("scene_num") or (idx_s + 1)) if isinstance(sc_item, dict) else int(sc_item)
                if not tmp_sc or tmp_sc[-1] != sc_val:
                    tmp_sc.append(sc_val)
            if tmp_sc:
                expected_scene_order = tmp_sc

        if isinstance(expected_plan.get("shot_nums"), list):
            planned_shot_nums = [int(x) for x in expected_plan["shot_nums"]]
        elif isinstance(expected_plan.get("expected_shot_nums"), list):
            planned_shot_nums = [int(x) for x in expected_plan["expected_shot_nums"]]
        elif isinstance(expected_plan.get("shots"), list) and expected_plan["shots"]:
            planned_shot_nums = [
                int(s.get("shot_num") or s.get("shot_order") or (i + 1))
                for i, s in enumerate(expected_plan["shots"])
                if isinstance(s, dict)
            ]

    matches_expected = True
    if expected_scene_order is not None:
        matches_expected = scene_sequence == expected_scene_order
        if not matches_expected:
            issues.append(f"scene_order_mismatch:actual={scene_sequence},expected={expected_scene_order}")

    seen_shots: set[int] = set()
    duplicate_shots: list[int] = []
    for num in assembled_shot_nums:
        if num in seen_shots and num not in duplicate_shots:
            duplicate_shots.append(num)
        seen_shots.add(num)

    missing_shots = [n for n in planned_shot_nums if n not in seen_shots]
    planned_count = len(planned_shot_nums)
    covered_count = len([n for n in planned_shot_nums if n in seen_shots])
    coverage_ratio = round(covered_count / planned_count, 4) if planned_count > 0 else 1.0

    scene_order_check = {
        "scene_sequence": scene_sequence,
        "expected_scene_order": expected_scene_order,
        "monotonic_non_decreasing": monotonic,
        "matches_expected": matches_expected,
        "valid": bool(monotonic and matches_expected),
        "issues": issues,
    }
    shot_coverage = {
        "planned_shot_nums": planned_shot_nums,
        "assembled_shot_nums": assembled_shot_nums,
        "missing_shots": missing_shots,
        "duplicate_shots": duplicate_shots,
        "planned_count": planned_count,
        "assembled_count": len(assembled_shot_nums),
        "coverage_ratio": coverage_ratio,
        "complete": bool(not missing_shots and planned_count > 0),
    }
    return scene_order_check, shot_coverage


def _quantize_to_frame(sec: float, fps: float = 24.0) -> tuple[int, float]:
    """Quantize a timestamp in seconds to the nearest frame boundary."""
    safe_fps = max(1.0, float(fps or 24.0))
    frame_idx = max(0, int(round(max(0.0, float(sec)) * safe_fps)))
    return frame_idx, round(frame_idx / safe_fps, 6)


def _extract_loudnorm_json(stderr_text: str) -> dict[str, Any] | None:
    """Extract the last loudnorm JSON telemetry block from FFmpeg stderr."""
    matches = re.findall(r"\{\s*\"input_i\"\s*:[\s\S]*?\}", stderr_text or "")
    if not matches:
        return None
    try:
        data = json.loads(matches[-1])
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _build_color_consistency_summary(
    ffmpeg_bin: str,
    shots: list[dict[str, Any]],
    tmp_dir: Path,
) -> dict[str, Any]:
    """Probe source clip color spaces & mid-frame luma/RGB statistics for color consistency auditing."""
    ffprobe_bin: str | None = None
    try:
        ffprobe_bin = find_ffprobe(ffmpeg_bin)
    except RuntimeError:
        ffprobe_bin = None

    per_shot: list[dict[str, Any]] = []
    color_spaces: set[str] = set()
    luma_vals: list[float] = []
    warnings: list[str] = []

    for idx, sh in enumerate(shots):
        shot_num = int(sh.get("shot_num") or (idx + 1))
        scene_num = int(sh.get("scene_num") or 1)
        src_path = sh.get("clip_path") or sh.get("frame_path")
        entry: dict[str, Any] = {
            "shot_num": shot_num,
            "scene_num": scene_num,
            "source_type": "clip" if sh.get("clip_path") else "frame",
        }
        if src_path and Path(src_path).is_file():
            p = Path(src_path)
            if ffprobe_bin and sh.get("clip_path"):
                try:
                    pr = subprocess.run(
                        [
                            ffprobe_bin,
                            "-v",
                            "error",
                            "-select_streams",
                            "v:0",
                            "-show_entries",
                            "stream=pix_fmt,color_space,color_primaries,color_transfer,color_range",
                            "-of",
                            "json",
                            str(p),
                        ],
                        text=True,
                        encoding="utf-8",
                        errors="ignore",
                        timeout=15,
                        check=False,
                        **_popen_kwargs(),
                    )
                    if pr.returncode == 0 and pr.stdout.strip():
                        streams = json.loads(pr.stdout).get("streams") or []
                        if streams:
                            st = streams[0]
                            cs = str(st.get("color_space") or "unknown")
                            entry["pix_fmt"] = str(st.get("pix_fmt") or "unknown")
                            entry["color_space"] = cs
                            entry["color_range"] = str(st.get("color_range") or "unknown")
                            if cs != "unknown":
                                color_spaces.add(cs)
                except Exception:
                    pass

            sample_img = tmp_dir / f"color_probe_{idx:03d}.jpg"
            try:
                if sh.get("clip_path"):
                    dur_s, _ = _inspect_media(ffmpeg_bin, p)
                    ts = max(0.0, dur_s * 0.5) if dur_s > 0.2 else 0.0
                    subprocess.run(
                        [
                            ffmpeg_bin,
                            "-y",
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-ss",
                            f"{ts:.3f}",
                            "-i",
                            str(p),
                            "-vframes",
                            "1",
                            "-vf",
                            "scale=160:-2",
                            "-q:v",
                            "4",
                            str(sample_img),
                        ],
                        timeout=15,
                        check=False,
                        **_popen_kwargs(),
                    )
                else:
                    sample_img = p
                if sample_img.is_file() and sample_img.stat().st_size > 100:
                    with Image.open(sample_img) as im:
                        arr = np.asarray(im.convert("RGB").resize((160, 90)), dtype=np.float32)
                    mean_rgb = [round(float(x), 2) for x in arr.mean(axis=(0, 1))]
                    luma = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
                    mean_luma = round(float(luma.mean()), 2)
                    contrast_std = round(float(luma.std()), 2)
                    warmth = round(float((mean_rgb[0] + 1.0) / (mean_rgb[2] + 1.0)), 3)
                    entry["mean_rgb"] = mean_rgb
                    entry["mean_luma"] = mean_luma
                    entry["contrast_std"] = contrast_std
                    entry["warmth_rb_ratio"] = warmth
                    luma_vals.append(mean_luma)
            except Exception:
                pass
        per_shot.append(entry)

    luma_min = round(min(luma_vals), 2) if luma_vals else 0.0
    luma_max = round(max(luma_vals), 2) if luma_vals else 0.0
    luma_spread = round(luma_max - luma_min, 2) if luma_vals else 0.0
    if luma_spread > 95.0:
        warnings.append(f"Large inter-shot luma spread detected ({luma_spread:.1f})")
    if len(color_spaces) > 1:
        warnings.append(f"Mixed source color spaces normalized to bt709: {sorted(color_spaces)}")

    return {
        "output_profile": {
            "pix_fmt": "yuv420p",
            "color_range": "tv",
            "colorspace": "bt709",
            "color_primaries": "bt709",
            "color_trc": "bt709",
        },
        "color_spaces_detected": sorted(color_spaces),
        "luma_min": luma_min,
        "luma_max": luma_max,
        "luma_spread": luma_spread,
        "consistent": bool(luma_spread <= 95.0),
        "warnings": warnings,
        "per_shot": per_shot,
    }


def _resolve_shot_dialogue_cues(
    sh: dict[str, Any],
    shot_lines: list[dict[str, Any]],
    shot_num_val: int,
    est_dur: float,
    loc_s: float,
    loc_e: float,
    timeline_cursor: float,
) -> tuple[list[dict[str, Any]], str]:
    """Resolve per-shot dialogue cues honoring explicit dialogue_timing edits or offsets."""
    dt = sh.get("dialogue_timing")
    offset_sec = float(sh.get("dialogue_offset_sec") or 0.0)
    explicit_list: list[dict[str, Any]] | None = None

    if isinstance(dt, dict):
        if dt.get("offset_sec") is not None:
            offset_sec += float(dt["offset_sec"])
        if isinstance(dt.get("cues"), list) and dt["cues"]:
            explicit_list = [c for c in dt["cues"] if isinstance(c, dict)]
        elif dt.get("start_sec") is not None or dt.get("end_sec") is not None:
            loc_s = max(0.0, float(dt.get("start_sec") if dt.get("start_sec") is not None else loc_s))
            loc_e = min(est_dur, float(dt.get("end_sec") if dt.get("end_sec") is not None else loc_e))
    elif isinstance(dt, list) and dt:
        explicit_list = [c for c in dt if isinstance(c, dict)]

    # Check if shot_lines themselves carry explicit local timestamps
    has_line_times = any(
        (ln.get("start_sec") is not None or ln.get("local_start") is not None or ln.get("start") is not None)
        for ln in shot_lines
    )

    source_items = explicit_list if explicit_list is not None else (shot_lines if has_line_times else None)
    if source_items:
        out_cues: list[dict[str, Any]] = []
        for l_idx, item in enumerate(source_items):
            txt = str(item.get("raw_text") or item.get("text") or "").strip()
            spk = str(item.get("speaker") or "").strip()
            if not txt and l_idx < len(shot_lines):
                txt = str(shot_lines[l_idx].get("text") or "").strip()
                spk = spk or str(shot_lines[l_idx].get("speaker") or "").strip()
            if not txt:
                continue
            raw_s = item.get("local_start")
            if raw_s is None:
                raw_s = item.get("start_sec", item.get("start", loc_s))
            raw_e = item.get("local_end")
            if raw_e is None:
                raw_e = item.get("end_sec", item.get("end", loc_e))
            ls = max(0.0, min(max(0.0, est_dur - 0.35), float(raw_s) + offset_sec))
            le = min(est_dur, max(ls + 0.35, float(raw_e) + offset_sec))
            label = f"{spk}: {txt}" if spk and not txt.lower().startswith(f"{spk.lower()}:") else txt
            out_cues.append(
                {
                    "shot_num": shot_num_val,
                    "start": round(timeline_cursor + ls, 3),
                    "end": round(timeline_cursor + le, 3),
                    "local_start": round(ls, 3),
                    "local_end": round(le, 3),
                    "speaker": spk,
                    "raw_text": txt,
                    "text": label,
                }
            )
        return out_cues, "explicit_timing_edit"

    adj_s = max(0.05, min(max(0.05, est_dur - 0.45), loc_s + offset_sec))
    adj_e = min(max(adj_s + 0.35, est_dur - 0.05), max(adj_s + 0.35, loc_e + offset_sec))
    cues = _allocate_line_cues(
        shot_lines,
        adj_s,
        adj_e,
        shot_num_val,
        cursor_offset=timeline_cursor,
    )
    mode = "offset_adjusted" if abs(offset_sec) > 1e-4 else "speech_window_auto"
    return cues, mode


def _clamp_and_align_cues(cues: list[dict[str, Any]], max_duration_sec: float) -> list[dict[str, Any]]:
    """Ensure final scaled SRT cues remain monotonic, non-overlapping, and within [0, max_duration_sec]."""
    if not cues:
        return []
    aligned: list[dict[str, Any]] = []
    prev_end = 0.0
    cap = max(0.3, float(max_duration_sec))
    for idx, cue in enumerate(cues, start=1):
        c = dict(cue)
        s = max(prev_end, min(max(0.0, cap - 0.25), float(c.get("start", c.get("start_sec", 0.0)))))
        e = min(cap, max(s + 0.25, float(c.get("end", c.get("end_sec", s + 0.5)))))
        c["index"] = idx
        c["start"] = round(s, 3)
        c["end"] = round(e, 3)
        c["start_sec"] = round(s, 3)
        c["end_sec"] = round(e, 3)
        aligned.append(c)
        prev_end = e
    return aligned


def assemble_film_mp4(
    shots_or_clips: list[Any],
    out_path: Path | str,
    *,
    title: str = "Flow Film Studio",
    subtitle: str = "",
    series_title: str = "",
    episode_num: int | None = None,
    episode_title: str = "",
    aspect_ratio: str = "16:9",
    resolution: str = "720p",
    make_hook: bool = True,
    cold_open: bool | None = None,
    hook_shot_num: int | None = None,
    recap_clip: Path | str | None = None,
    next_episode: dict[str, Any] | None = None,
    bgm_mood: str = "warm",
    bgm_wav_path: Path | str | None = None,
    music_mode: str = "procedural",
    speed: float = 1.0,
    drama_speed: float | None = None,
    srt_path: Path | str | None = None,
    characters: list[dict[str, Any]] | None = None,
    work_dir: Path | str | None = None,
    burn_subtitles: bool = True,
    tight_cut: bool = False,
    polish_audio: bool = True,
    allow_ken_burns_fallback: bool = False,
    loudness_platform: str | None = None,
    loudness_target_lufs: float | None = None,
    include_title_card: bool = True,
    include_narrative_cards: bool = False,
    allow_failed_qc_clips: bool = False,
    manifest_out_path: Path | str | None = None,
    expected_plan: dict[str, Any] | None = None,
) -> Path:
    """Assemble full cinema MP4 + synchronized SRT with configurable LUFS, QC gate, atomic writes & timeline manifest."""
    global _CACHED_ENCODER
    if isinstance(shots_or_clips, (Path, str)) and isinstance(out_path, list):
        shots_or_clips, out_path = out_path, shots_or_clips

    ff = find_ffmpeg()
    final_mp4 = Path(out_path)
    final_mp4.parent.mkdir(parents=True, exist_ok=True)
    final_srt = Path(srt_path) if srt_path else final_mp4.with_suffix(".srt")
    is_1080 = str(resolution or "720p").strip().lower() in ("1080p", "1080", "fhd", "fullhd")
    w, h = resolution_for_ratio(aspect_ratio, resolution)

    use_hook = bool(cold_open if cold_open is not None else make_hook)
    playback_speed = max(0.75, min(1.5, float(drama_speed if drama_speed is not None else (speed or 1.0))))
    loudness_cfg = resolve_loudness_settings(
        loudness_platform=loudness_platform,
        loudness_target_lufs=loudness_target_lufs,
    )

    # Normalize shot descriptors (supporting video clips OR still-frame Ken Burns fallback)
    shots: list[dict[str, Any]] = []
    for idx, item in enumerate(shots_or_clips or []):
        if isinstance(item, (str, Path)):
            p = Path(item)
            if p.is_file():
                is_img = p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
                shots.append(
                    {
                        "shot_num": idx + 1,
                        "scene_num": 1,
                        "clip_path": None if is_img else p,
                        "frame_path": p if is_img else None,
                        "lines": [],
                    }
                )
        elif isinstance(item, dict):
            cpath = item.get("clip_path") or item.get("video_path") or item.get("path")
            fpath = item.get("frame_path") or item.get("image_path")
            has_clip = bool(cpath and Path(cpath).is_file())
            has_frame = bool(fpath and Path(fpath).is_file())
            if has_clip or has_frame:
                d = dict(item)
                d["clip_path"] = Path(cpath) if has_clip else None
                d["frame_path"] = Path(fpath) if has_frame else None
                shots.append(d)

    if not shots:
        raise ValueError("Không có shot clip hoặc khung hình hợp lệ nào để dựng phim MP4.")

    # STRICT QUALITY GATE 1: forbid silent Ken Burns still-frame fallback unless explicitly allowed
    if not allow_ken_burns_fallback:
        missing_clip_nums = [
            int(s.get("shot_num") or (i + 1))
            for i, s in enumerate(shots)
            if not s.get("clip_path")
        ]
        if missing_clip_nums:
            raise FileNotFoundError(
                f"[STRICT QUALITY GATE] Thiếu clip video động (.mp4) cho các cảnh: {missing_clip_nums}. "
                "Hệ thống đã cấm tự động dùng ảnh tĩnh Ken Burns (zoompan). "
                "Vui lòng tạo đủ clip video động trên Google Flow trước khi xuất Master "
                "(hoặc truyền allow_ken_burns_fallback=True nếu chỉ muốn dựng nháp)."
            )

    # STRICT QUALITY GATE 2: block FAIL-QC clips unless exception override approved or allowed
    qc_gate_audit = validate_shot_qc_gate(shots, allow_failed_qc_clips=allow_failed_qc_clips)
    transition_validations = validate_transitions(shots)
    scene_order_check, shot_coverage = validate_scene_order_and_coverage(shots, expected_plan=expected_plan)

    char_roles: dict[str, str] = {}
    for ch in characters or []:
        if ch.get("name"):
            char_roles[str(ch["name"]).strip().lower()] = str(ch.get("role") or "")

    resolved_work_dir: str | None = None
    if work_dir:
        wd_path = Path(work_dir)
        wd_path.mkdir(parents=True, exist_ok=True)
        resolved_work_dir = str(wd_path)

    with tempfile.TemporaryDirectory(prefix="flow_assemble_", dir=resolved_work_dir) as tmp:
        tmp_dir = Path(tmp)
        segments: list[Path] = []
        dialogue_windows: list[tuple[float, float]] = []
        raw_cues: list[dict[str, Any]] = []
        frame_accurate_trims: list[dict[str, Any]] = []
        dialogue_timing_edits: list[dict[str, Any]] = []
        foley_events_meta: list[dict[str, Any]] = []
        narrative_cards_injected: list[dict[str, Any]] = []
        timeline_cursor = 0.0
        recap_dur_sec = 0.0
        hook_dur_sec = 0.0
        title_card_dur_sec = 0.0
        next_ep_dur_sec = 0.0
        cold_open_used = False

        # 1) Optional "Tập trước…" Recap Intro (already badged & edge-faded by extract_recap_clip)
        if recap_clip and Path(recap_clip).is_file():
            rec_path = Path(recap_clip)
            rec_seg = tmp_dir / "00_recap.mp4"
            dur = _normalize_clip_segment(
                ff,
                rec_path,
                rec_seg,
                w,
                h,
                max_duration_sec=5.0,
                overlay_png=None,
                fade_edges=False,
                crop_fill=is_1080,
                level_dialogue=polish_audio,
            )
            segments.append(rec_seg)
            _rec_dur, rec_has_audio = _inspect_media(ff, rec_seg)
            if rec_has_audio:
                rs, re_t, _rt = detect_speech_window(rec_seg, fallback_duration=dur)
                if re_t > rs + 0.15:
                    dialogue_windows.append((timeline_cursor + rs, timeline_cursor + min(dur, re_t)))
            recap_dur_sec = round(dur, 3)
            timeline_cursor += dur

        # 2) Optional 3s Cold Open Hook before Title Card (sliced at speech onset + synced cues)
        if use_hook and len(shots) >= 2:
            cold_open_used = True
            chosen_shot = None
            if hook_shot_num is not None:
                chosen_shot = next((s for s in shots if int(s.get("shot_num") or 0) == int(hook_shot_num)), None)
            if chosen_shot is None:
                picked = pick_cold_open_shot(shots)
                chosen_shot = picked["shot"] if picked else shots[-1]
            hook_seg = tmp_dir / "01_cold_open_hook.mp4"
            hook_dur_req = 3.0
            hook_lines = [
                ln for ln in (chosen_shot.get("lines") or [])
                if isinstance(ln, dict) and str(ln.get("text") or "").strip()
            ]
            hook_start_sec = 0.0
            hook_est_dur = hook_dur_req
            if chosen_shot.get("clip_path"):
                sp_s, _sp_e, sp_tot = detect_speech_window(
                    Path(chosen_shot["clip_path"]),
                    fallback_duration=float(chosen_shot.get("duration_sec") or 8.0),
                )
                hook_start_sec = max(0.0, min(sp_s - 0.15, max(0.0, sp_tot - hook_dur_req))) if sp_s > 0.4 else 0.0
                hook_est_dur = min(hook_dur_req, max(1.0, sp_tot - hook_start_sec))

            hook_cue_items = _allocate_line_cues(
                hook_lines[:1] if len(hook_lines) > 1 and hook_est_dur <= 3.2 else hook_lines,
                0.12,
                max(0.6, hook_est_dur - 0.12),
                int(chosen_shot.get("shot_num") or 1),
                cursor_offset=timeline_cursor,
            )
            hook_sub_overlays: list[tuple[float, float, Path]] = []
            if burn_subtitles and hook_cue_items:
                for h_idx, hc in enumerate(hook_cue_items):
                    sp_png = render_subtitle_overlay_png(
                        tmp_dir / f"hook_sub_{h_idx:02d}.png",
                        hc["raw_text"],
                        speaker=hc["speaker"],
                        aspect_ratio=aspect_ratio,
                        size=(w, h),
                    )
                    hook_sub_overlays.append((hc["local_start"], hc["local_end"], sp_png))

            if chosen_shot.get("clip_path"):
                dur = _normalize_clip_segment(
                    ff,
                    Path(chosen_shot["clip_path"]),
                    hook_seg,
                    w,
                    h,
                    start_sec=hook_start_sec,
                    max_duration_sec=hook_dur_req,
                    fade_edges=True,
                    crop_fill=is_1080,
                    extra_overlays=hook_sub_overlays or None,
                    level_dialogue=polish_audio,
                )
            else:
                dur = render_ken_burns_segment(
                    ff,
                    Path(chosen_shot["frame_path"]),
                    hook_seg,
                    hook_dur_req,
                    w,
                    h,
                    extra_overlays=hook_sub_overlays or None,
                )
            segments.append(hook_seg)
            if hook_cue_items:
                raw_cues.extend(hook_cue_items)
                dialogue_windows.append((timeline_cursor, timeline_cursor + dur))
            hook_dur_sec = round(dur, 3)
            timeline_cursor += dur

        # 3) Optional Broadcast Title Card (2.4s) — NEVER forced if include_title_card=False
        if include_title_card:
            title_png = render_title_card_png(
                tmp_dir / "title_card.png",
                title=title,
                subtitle=subtitle,
                series_title=series_title,
                episode_num=episode_num,
                episode_title=episode_title,
                aspect_ratio=aspect_ratio,
                size=(w, h),
            )
            title_seg = tmp_dir / "02_title_card.mp4"
            t_dur = _render_still_card_segment(ff, title_png, title_seg, 2.4, w, h)
            segments.append(title_seg)
            title_card_dur_sec = round(t_dur, 3)
            timeline_cursor += t_dur

        # 4) Main Storyboard Shots (Transitions + Screen Inserts + Narrative Cards (if enabled) + Lower-Thirds + Subs + Foley)
        seen_scenes: set[int] = set()
        introduced_chars: set[str] = set()
        foley_events: list[tuple[float, str]] = []

        for idx, sh in enumerate(shots):
            shot_num_val = int(sh.get("shot_num") or (idx + 1))
            sc_num = int(sh.get("scene_num") or 1)

            # 4a) Optional cinematic transition before shot (validated)
            tr_kind = str(sh.get("transition") or "").strip().lower()
            if idx > 0 and tr_kind in ("white_flash", "dip_to_black", "glitch_cut"):
                tr_seg = tmp_dir / f"09_tr_{idx:03d}.mp4"
                tr_dur = _render_transition_segment(ff, tr_kind, tr_seg, w, h)
                if tr_dur > 0.0:
                    segments.append(tr_seg)
                    if tr_kind == "glitch_cut":
                        foley_events.append((timeline_cursor, "glitch"))
                        foley_events_meta.append(
                            {
                                "shot_num": shot_num_val,
                                "sfx_name": "glitch",
                                "local_offset_sec": 0.0,
                                "timeline_offset_sec": round(timeline_cursor, 3),
                                "source": "transition",
                            }
                        )
                    timeline_cursor += tr_dur

            # 4b) Optional crisp Vietnamese Screen Insert (Insert <-> Reaction rhythm)
            ins_spec = sh.get("screen_insert")
            if isinstance(ins_spec, dict) and (ins_spec.get("title") or ins_spec.get("body") or ins_spec.get("text")):
                ins_kind = str(ins_spec.get("kind") or "phone_notification").lower()
                if ins_kind != "narrative_card" or include_narrative_cards:
                    try:
                        from .screen_inserts import render_screen_insert_clip

                        ins_seg = tmp_dir / f"09_ins_{idx:03d}.mp4"
                        render_screen_insert_clip(ins_seg, ins_spec, width=w, height=h, ffmpeg_bin=ff)
                        ins_dur, _ = _inspect_media(ff, ins_seg)
                        if ins_dur > 0.2:
                            segments.append(ins_seg)
                            if ins_kind in ("phone_notification", "sms", "call"):
                                foley_events.append((timeline_cursor + 0.15, "phone_vibrate"))
                                foley_events_meta.append(
                                    {
                                        "shot_num": shot_num_val,
                                        "sfx_name": "phone_vibrate",
                                        "local_offset_sec": 0.15,
                                        "timeline_offset_sec": round(timeline_cursor + 0.15, 3),
                                        "source": "screen_insert",
                                    }
                                )
                            elif ins_kind == "alert":
                                foley_events.append((timeline_cursor + 0.1, "alarm"))
                                foley_events_meta.append(
                                    {
                                        "shot_num": shot_num_val,
                                        "sfx_name": "alarm",
                                        "local_offset_sec": 0.1,
                                        "timeline_offset_sec": round(timeline_cursor + 0.1, 3),
                                        "source": "screen_insert",
                                    }
                                )
                            timeline_cursor += ins_dur
                    except Exception:
                        pass

            # 4b2) Optional Narrative Context Card (ONLY injected when include_narrative_cards=True!)
            nar_overlay_spec: dict[str, Any] | None = None
            raw_nar = sh.get("narrative_card") or sh.get("context_card") or sh.get("narrative_text")
            if include_narrative_cards and raw_nar:
                if isinstance(raw_nar, dict):
                    nar_title = str(raw_nar.get("title") or "").strip()
                    nar_text = str(raw_nar.get("text") or raw_nar.get("body") or "").strip()
                    nar_mode = str(raw_nar.get("mode") or ("segment" if raw_nar.get("duration_sec") else "overlay")).strip().lower()
                    nar_dur = max(1.0, float(raw_nar.get("duration_sec") or 2.0))
                else:
                    nar_title = ""
                    nar_text = str(raw_nar).strip()
                    nar_mode = "overlay"
                    nar_dur = 2.0

                if nar_title or nar_text:
                    if nar_mode == "segment":
                        nar_png = render_narrative_card_png(
                            tmp_dir / f"nar_seg_{idx:03d}.png",
                            nar_text,
                            title=nar_title,
                            transparent_overlay=False,
                            aspect_ratio=aspect_ratio,
                            size=(w, h),
                        )
                        nar_seg = tmp_dir / f"09_nar_{idx:03d}.mp4"
                        nd = _render_still_card_segment(ff, nar_png, nar_seg, nar_dur, w, h)
                        segments.append(nar_seg)
                        narrative_cards_injected.append(
                            {
                                "shot_num": shot_num_val,
                                "mode": "segment",
                                "duration_sec": round(nd, 3),
                                "title": nar_title,
                                "text": nar_text,
                                "timeline_start_sec": round(timeline_cursor, 3),
                            }
                        )
                        timeline_cursor += nd
                    else:
                        nar_overlay_spec = {"title": nar_title, "text": nar_text}

            # 4c) Schedule per-shot Foley SFX cues
            for cue in (sh.get("sfx_cues") or []):
                if isinstance(cue, dict) and cue.get("name"):
                    loc_off = float(cue.get("offset_sec") or 0.0)
                    sname = str(cue["name"])
                    foley_events.append((timeline_cursor + loc_off, sname))
                    foley_events_meta.append(
                        {
                            "shot_num": shot_num_val,
                            "sfx_name": sname,
                            "local_offset_sec": round(loc_off, 3),
                            "timeline_offset_sec": round(timeline_cursor + loc_off, 3),
                            "source": "shot_cue",
                        }
                    )
                elif isinstance(cue, (list, tuple)) and len(cue) >= 2:
                    loc_off = float(cue[1] or 0.0)
                    sname = str(cue[0])
                    foley_events.append((timeline_cursor + loc_off, sname))
                    foley_events_meta.append(
                        {
                            "shot_num": shot_num_val,
                            "sfx_name": sname,
                            "local_offset_sec": round(loc_off, 3),
                            "timeline_offset_sec": round(timeline_cursor + loc_off, 3),
                            "source": "shot_cue",
                        }
                    )
                elif isinstance(cue, str) and cue.strip():
                    foley_events.append((timeline_cursor + 0.2, cue.strip()))
                    foley_events_meta.append(
                        {
                            "shot_num": shot_num_val,
                            "sfx_name": cue.strip(),
                            "local_offset_sec": 0.2,
                            "timeline_offset_sec": round(timeline_cursor + 0.2, 3),
                            "source": "shot_cue",
                        }
                    )

            loc_label = ""
            if sc_num not in seen_scenes:
                seen_scenes.add(sc_num)
                loc_name = str(sh.get("location_name") or sh.get("location") or f"Cảnh {sc_num}").strip()
                tod = str(sh.get("time_of_day") or "").strip()
                loc_label = f"{loc_name} · {tod}" if tod else loc_name

            new_chars: list[str] = []
            for cname in sh.get("characters") or []:
                ck = str(cname).strip().lower()
                if ck and ck not in introduced_chars:
                    introduced_chars.add(ck)
                    new_chars.append(str(cname).strip())
            intro_name = " & ".join(new_chars)
            intro_role = ""
            intro_side = "left"
            if new_chars:
                if len(new_chars) == 1:
                    intro_role = char_roles.get(new_chars[0].lower(), "")
                else:
                    roles = [char_roles.get(n.lower(), "") for n in new_chars if char_roles.get(n.lower(), "")]
                    intro_role = " · ".join(dict.fromkeys(roles))[:64]
                sides_map = sh.get("sides") if isinstance(sh.get("sides"), dict) else {}
                first_spk = next(
                    (
                        str(ln.get("speaker") or "").strip()
                        for ln in (sh.get("lines") or [])
                        if isinstance(ln, dict) and ln.get("speaker")
                    ),
                    "",
                )
                side_key = first_spk if first_spk in new_chars else new_chars[0]
                for k_s, v_s in sides_map.items():
                    if str(k_s).strip().lower() == side_key.lower():
                        intro_side = str(v_s).strip().lower()
                        break

            ov_png: Path | None = None
            if loc_label or intro_name:
                ov_png = render_scene_lower_third_png(
                    tmp_dir / f"lt_{idx:03d}.png",
                    location_time=loc_label,
                    character_name=intro_name,
                    character_role=intro_role,
                    side=intro_side,
                    aspect_ratio=aspect_ratio,
                    size=(w, h),
                )

            shot_lines = [
                ln for ln in (sh.get("lines") or [])
                if isinstance(ln, dict) and str(ln.get("text") or "").strip()
            ]
            has_lines = bool(shot_lines)

            # Frame-accurate trim calculation (24fps grid)
            start_sec = 0.0
            max_dur: float | None = None
            trim_mode = "full_clip"
            orig_dur = float(sh.get("duration_sec") or 8.0)
            sp_start = 0.0
            sp_end = orig_dur
            has_audio = False

            exp_in = sh.get("trim_start_sec")
            if exp_in is None:
                exp_in = sh.get("trim_in_sec", sh.get("in_sec"))
            exp_out = sh.get("trim_end_sec")
            if exp_out is None:
                exp_out = sh.get("trim_out_sec", sh.get("out_sec"))
            exp_dur = sh.get("trim_duration_sec")
            if exp_dur is None:
                exp_dur = sh.get("target_duration_sec")

            if sh.get("clip_path"):
                clip_p = Path(sh["clip_path"])
                orig_dur, has_audio = _inspect_media(ff, clip_p)
                if orig_dur <= 0.1:
                    orig_dur = float(sh.get("duration_sec") or 8.0)
                if has_audio:
                    sp_start, sp_end, sp_tot = detect_speech_window(clip_p, fallback_duration=orig_dur)
                else:
                    sp_tot = orig_dur
                    sp_start, sp_end = 0.15, max(0.55, orig_dur - 0.10)

                if exp_in is not None or exp_out is not None or exp_dur is not None:
                    trim_mode = "explicit"
                    req_in = max(0.0, float(exp_in or 0.0))
                    _, q_in = _quantize_to_frame(req_in, 24.0)
                    q_in = min(q_in, max(0.0, orig_dur - 0.5))
                    start_sec = q_in
                    avail = max(0.5, orig_dur - start_sec)
                    if exp_out is not None:
                        raw_len = max(0.5, float(exp_out) - start_sec)
                    elif exp_dur is not None:
                        raw_len = max(0.5, float(exp_dur))
                    else:
                        raw_len = avail
                    _, q_len = _quantize_to_frame(min(avail, raw_len), 24.0)
                    max_dur = max(0.5, q_len)
                elif has_audio and tight_cut and has_lines and sp_tot > 2.6 and sp_end > sp_start + 0.25:
                    trim_mode = "tight_cut"
                    cut_in = max(0.0, sp_start - 0.20)
                    cut_out = min(sp_tot, sp_end + 0.45)
                    if cut_out - cut_in < 2.4:
                        cut_out = min(sp_tot, cut_in + 2.4)
                        if cut_out - cut_in < 2.4:
                            cut_in = max(0.0, cut_out - 2.4)
                    _, start_sec = _quantize_to_frame(cut_in, 24.0)
                    _, max_dur = _quantize_to_frame(max(2.4, cut_out - start_sec), 24.0)
                    max_dur = max(2.4, max_dur)

                est_dur = min(orig_dur - start_sec, max_dur) if max_dur else max(0.5, orig_dur - start_sec)
            else:
                trim_mode = "ken_burns"
                est_dur = max(2.0, float(exp_dur if exp_dur is not None else (sh.get("duration_sec") or 5.0)))
                orig_dur = est_dur
                sp_start, sp_end = 0.15, max(0.55, est_dur - 0.10)

            if has_audio and sp_end > sp_start + 0.15:
                loc_s = max(0.05, sp_start - start_sec)
                loc_e = min(max(0.55, est_dur - 0.05), sp_end - start_sec)
                if loc_e <= loc_s + 0.25:
                    loc_s, loc_e = 0.15, max(0.55, est_dur - 0.10)
            else:
                loc_s, loc_e = 0.15, max(0.55, est_dur - 0.10)

            shot_cues, timing_mode = _resolve_shot_dialogue_cues(
                sh,
                shot_lines,
                shot_num_val,
                est_dur,
                loc_s,
                loc_e,
                timeline_cursor,
            )

            shot_sub_overlays: list[tuple[float, float, Path]] = []
            if nar_overlay_spec is not None:
                nar_ov_png = render_narrative_card_png(
                    tmp_dir / f"nar_ov_{idx:03d}.png",
                    nar_overlay_spec["text"],
                    title=nar_overlay_spec["title"],
                    transparent_overlay=True,
                    aspect_ratio=aspect_ratio,
                    size=(w, h),
                )
                nar_ov_end = min(est_dur - 0.05, max(1.2, min(4.2, est_dur * 0.85)))
                shot_sub_overlays.append((0.15, nar_ov_end, nar_ov_png))
                narrative_cards_injected.append(
                    {
                        "shot_num": shot_num_val,
                        "mode": "overlay",
                        "duration_sec": 0.0,
                        "title": nar_overlay_spec["title"],
                        "text": nar_overlay_spec["text"],
                        "timeline_start_sec": round(timeline_cursor + 0.15, 3),
                    }
                )

            if burn_subtitles and shot_cues:
                for l_idx, sc_cue in enumerate(shot_cues):
                    sub_png = render_subtitle_overlay_png(
                        tmp_dir / f"sub_{idx:03d}_{l_idx:02d}.png",
                        sc_cue["raw_text"],
                        speaker=sc_cue["speaker"],
                        aspect_ratio=aspect_ratio,
                        size=(w, h),
                    )
                    shot_sub_overlays.append((sc_cue["local_start"], sc_cue["local_end"], sub_png))

            seg_file = tmp_dir / f"10_shot_{idx:03d}.mp4"
            if sh.get("clip_path"):
                shot_qc = sh.get("qc") if isinstance(sh.get("qc"), dict) else {}
                bury_stray = bool(polish_audio and (not has_lines or bool(shot_qc.get("stray_speech"))))
                s_dur = _normalize_clip_segment(
                    ff,
                    Path(sh["clip_path"]),
                    seg_file,
                    w,
                    h,
                    start_sec=start_sec,
                    max_duration_sec=max_dur,
                    overlay_png=ov_png,
                    overlay_end_sec=3.6,
                    fade_edges=False,
                    crop_fill=is_1080,
                    extra_overlays=shot_sub_overlays or None,
                    is_silent_beat=bool(polish_audio and not has_lines),
                    bury_stray_speech=bury_stray,
                    level_dialogue=bool(polish_audio and has_lines),
                )
            else:
                s_dur = render_ken_burns_segment(
                    ff,
                    Path(sh["frame_path"]),
                    seg_file,
                    est_dur,
                    w,
                    h,
                    overlay_png=ov_png,
                    overlay_end_sec=3.6,
                    extra_overlays=shot_sub_overlays or None,
                )

            in_frame, _ = _quantize_to_frame(start_sec, 24.0)
            out_frame, _ = _quantize_to_frame(start_sec + s_dur, 24.0)
            frame_accurate_trims.append(
                {
                    "shot_num": shot_num_val,
                    "scene_num": sc_num,
                    "source_duration_sec": round(orig_dur, 3),
                    "trim_in_sec": round(start_sec, 6),
                    "trim_out_sec": round(start_sec + s_dur, 6),
                    "trim_in_frame": in_frame,
                    "trim_out_frame": out_frame,
                    "output_duration_sec": round(s_dur, 3),
                    "timeline_start_sec": round(timeline_cursor, 3),
                    "timeline_end_sec": round(timeline_cursor + s_dur, 3),
                    "fps": 24,
                    "trim_mode": trim_mode,
                }
            )
            for sc_cue in shot_cues:
                dialogue_timing_edits.append(
                    {
                        "shot_num": shot_num_val,
                        "speaker": sc_cue["speaker"],
                        "text": sc_cue["raw_text"],
                        "local_start_sec": sc_cue["local_start"],
                        "local_end_sec": sc_cue["local_end"],
                        "timeline_start_sec": sc_cue["start"],
                        "timeline_end_sec": sc_cue["end"],
                        "post_speed_start_sec": round(sc_cue["start"] / playback_speed, 3),
                        "post_speed_end_sec": round(sc_cue["end"] / playback_speed, 3),
                        "source_mode": timing_mode,
                    }
                )

            segments.append(seg_file)
            if shot_cues:
                raw_cues.extend(shot_cues)
            if has_lines:
                dialogue_windows.append((timeline_cursor + loc_s, timeline_cursor + min(s_dur, loc_e)))
            timeline_cursor += s_dur

        # 5) Optional "Đón xem Tập N+1" Cliffhanger End Card
        if next_episode and isinstance(next_episode, dict):
            next_png = render_next_episode_card_png(
                tmp_dir / "next_ep_card.png",
                next_episode_num=int(next_episode.get("episode_num") or ((episode_num or 1) + 1)),
                next_title=str(next_episode.get("title") or ""),
                hook_text=str(next_episode.get("hook") or next_episode.get("synopsis") or ""),
                series_title=series_title,
                aspect_ratio=aspect_ratio,
                size=(w, h),
            )
            next_seg = tmp_dir / "99_next_episode.mp4"
            n_dur = _render_still_card_segment(ff, next_png, next_seg, 2.8, w, h)
            segments.append(next_seg)
            next_ep_dur_sec = round(n_dur, 3)
            timeline_cursor += n_dur

        # Concatenate all normalized segments
        concat_list = tmp_dir / "concat_list.txt"
        concat_list.write_text(
            "\n".join(f"file '{_escape_concat_path(p)}'" for p in segments),
            encoding="utf-8",
        )
        stitched_mp4 = tmp_dir / "stitched_master.mp4"
        _run_ffmpeg(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                str(stitched_mp4),
            ]
        )

        total_dur, _ = _inspect_media(ff, stitched_mp4)
        total_dur = max(total_dur, timeline_cursor, 1.0)
        speed_changed = abs(playback_speed - 1.0) > 1e-3
        final_dur = max(0.5, total_dur / playback_speed)
        remapped_windows = [
            (round(s / playback_speed, 3), round(e / playback_speed, 3))
            for s, e in dialogue_windows
            if e > s
        ]
        merged_ducking_spans = _merge_ducking_windows(remapped_windows)

        # Prepare BGM (ducked around dialogue in post-speed timeline) unless music_mode == "none"
        use_bgm = str(music_mode or "procedural").lower() not in ("none", "off", "mute")
        bgm_file: Path | None = None
        is_custom_bgm = False
        if use_bgm:
            if bgm_wav_path and Path(bgm_wav_path).is_file():
                bgm_file = Path(bgm_wav_path)
                is_custom_bgm = True
            else:
                bgm_file = compose_bgm_wav(
                    tmp_dir / "procedural_bgm.wav",
                    duration_sec=final_dur + 0.5,
                    mood=bgm_mood,
                    dialogue_windows=remapped_windows,
                )

        # Optional Foley SFX layer (remapped to post-speed timeline)
        remapped_foley = [(max(0.0, t / playback_speed), name) for t, name in foley_events]
        foley_wav = _build_foley_track_wav(remapped_foley, final_dur + 0.5, tmp_dir / "foley_mix.wav", tmp_dir)
        for fmeta in foley_events_meta:
            fmeta["post_speed_offset_sec"] = round(max(0.0, fmeta["timeline_offset_sec"] / playback_speed), 3)
            fmeta["applied"] = bool(foley_wav is not None)

        # Build pre-loudnorm mixed stereo WAV so true two-pass EBU R128 loudnorm runs cleanly
        atempo_prefix = f"{_atempo_filter(playback_speed)}," if speed_changed else ""
        ff_audio_inputs = ["-i", str(stitched_mp4)]
        audio_branches: list[str] = []
        mix_labels: list[str] = []

        if bgm_file is not None or foley_wav is not None:
            audio_branches.append(f"[0:a]{atempo_prefix}aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[fg]")
            mix_labels.append("[fg]")
            next_in_idx = 1

            if bgm_file is not None:
                if is_custom_bgm:
                    ff_audio_inputs.extend(["-stream_loop", "-1", "-i", str(bgm_file)])
                    if merged_ducking_spans:
                        cond = "+".join(f"between(t,{s:.2f},{e:.2f})" for s, e in merged_ducking_spans)
                        duck_flt = f",volume='if({cond},0.20,0.52)':eval=frame"
                    else:
                        duck_flt = ",volume=0.52"
                    audio_branches.append(
                        f"[{next_in_idx}:a]atrim=0:{final_dur:.3f},asetpts=PTS-STARTPTS,"
                        f"aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo{duck_flt}[bg]"
                    )
                else:
                    ff_audio_inputs.extend(["-i", str(bgm_file)])
                    audio_branches.append(
                        f"[{next_in_idx}:a]atrim=0:{final_dur:.3f},asetpts=PTS-STARTPTS,"
                        f"aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.85[bg]"
                    )
                mix_labels.append("[bg]")
                next_in_idx += 1

            if foley_wav is not None:
                ff_audio_inputs.extend(["-i", str(foley_wav)])
                audio_branches.append(
                    f"[{next_in_idx}:a]atrim=0:{final_dur:.3f},asetpts=PTS-STARTPTS,"
                    f"aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.90[fx]"
                )
                mix_labels.append("[fx]")

            amix_in = "".join(mix_labels)
            pre_a_filter = (
                ";".join(audio_branches)
                + f";{amix_in}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,"
                "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[apre]"
            )
        else:
            pre_a_filter = f"[0:a]{atempo_prefix}aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[apre]"

        pre_master_wav = tmp_dir / "pre_master_audio.wav"
        _run_ffmpeg(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                *ff_audio_inputs,
                "-vn",
                "-filter_complex",
                pre_a_filter,
                "-map",
                "[apre]",
                "-t",
                f"{final_dur:.3f}",
                "-c:a",
                "pcm_s24le",
                "-ar",
                "44100",
                "-ac",
                "2",
                str(pre_master_wav),
            ]
        )

        # Loudnorm Pass 1: measure real program integrated loudness / true peak / LRA
        tgt_i = float(loudness_cfg["target_lufs"])
        tgt_tp = float(loudness_cfg["true_peak_db"])
        tgt_lra = float(loudness_cfg["lra"])
        _, pass1_stderr = _run_ffmpeg_capture(
            [
                ff,
                "-y",
                "-hide_banner",
                "-i",
                str(pre_master_wav),
                "-af",
                f"loudnorm=I={tgt_i:.2f}:TP={tgt_tp:.2f}:LRA={tgt_lra:.2f}:print_format=json",
                "-f",
                "null",
                "-",
            ]
        )
        pass1_stats = _extract_loudnorm_json(pass1_stderr)

        two_pass_used = False
        if pass1_stats:
            try:
                in_i = float(pass1_stats.get("input_i", "-inf"))
                in_tp = float(pass1_stats.get("input_tp", "-inf"))
                in_lra = float(pass1_stats.get("input_lra", "0"))
                in_thresh = float(pass1_stats.get("input_thresh", "-70"))
                in_off = float(pass1_stats.get("target_offset", "0"))
                if all(math.isfinite(x) for x in (in_i, in_tp, in_lra, in_thresh, in_off)) and in_i > -68.0:
                    loud_chain = (
                        f"loudnorm=I={tgt_i:.2f}:TP={tgt_tp:.2f}:LRA={tgt_lra:.2f}"
                        f":measured_I={pass1_stats['input_i']}:measured_LRA={pass1_stats['input_lra']}"
                        f":measured_TP={pass1_stats['input_tp']}:measured_thresh={pass1_stats['input_thresh']}"
                        f":offset={pass1_stats['target_offset']}:linear=true:print_format=json"
                    )
                    two_pass_used = True
                else:
                    loud_chain = f"loudnorm=I={tgt_i:.2f}:TP={tgt_tp:.2f}:LRA={tgt_lra:.2f}:print_format=json"
            except (TypeError, ValueError):
                loud_chain = f"loudnorm=I={tgt_i:.2f}:TP={tgt_tp:.2f}:LRA={tgt_lra:.2f}:print_format=json"
        else:
            loud_chain = f"loudnorm=I={tgt_i:.2f}:TP={tgt_tp:.2f}:LRA={tgt_lra:.2f}:print_format=json"

        loud_tail = f"{loud_chain},aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,alimiter=limit=0.891:attack=5:release=50"
        v_filter = f"[0:v]setpts=PTS/{playback_speed:.5f},fps=24[vout]" if speed_changed else "[0:v]fps=24[vout]"
        full_fc = f"{v_filter};[1:a]{loud_tail}[aout]"
        encoder = probe_video_encoder(ff)

        fd_mp4, tmp_mp4_name = tempfile.mkstemp(
            dir=str(final_mp4.parent),
            prefix=f".{final_mp4.stem}.",
            suffix=".tmp.mp4",
        )
        os.close(fd_mp4)
        tmp_final_mp4 = Path(tmp_mp4_name)
        pass2_stats: dict[str, Any] | None = None

        def _encode_with(v_codec: str) -> dict[str, Any] | None:
            codec_flags = (
                [
                    "-c:v",
                    "h264_nvenc",
                    "-preset",
                    "p4",
                    "-rc",
                    "vbr",
                    "-cq",
                    "22",
                    "-b:v",
                    "0",
                    "-maxrate",
                    "12M",
                    "-bufsize",
                    "24M",
                    "-profile:v",
                    "high",
                ]
                if v_codec == "h264_nvenc"
                else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-profile:v", "high"]
            )
            _, enc_stderr = _run_ffmpeg_capture(
                [
                    ff,
                    "-y",
                    "-hide_banner",
                    "-i",
                    str(stitched_mp4),
                    "-i",
                    str(pre_master_wav),
                    "-filter_complex",
                    full_fc,
                    "-map",
                    "[vout]",
                    "-map",
                    "[aout]",
                    "-video_track_timescale",
                    "90000",
                    *codec_flags,
                    "-pix_fmt",
                    "yuv420p",
                    "-color_range",
                    "tv",
                    "-colorspace",
                    "bt709",
                    "-color_primaries",
                    "bt709",
                    "-color_trc",
                    "bt709",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    "-movflags",
                    "+faststart",
                    str(tmp_final_mp4),
                ]
            )
            return _extract_loudnorm_json(enc_stderr)

        try:
            try:
                pass2_stats = _encode_with(encoder)
            except Exception:
                if encoder != "libx264":
                    _CACHED_ENCODER = "libx264"
                    pass2_stats = _encode_with("libx264")
                else:
                    raise

            if not tmp_final_mp4.is_file() or tmp_final_mp4.stat().st_size == 0:
                raise RuntimeError("FFmpeg tạo file Master MP4 rỗng.")
            os.replace(tmp_final_mp4, final_mp4)
        except Exception:
            tmp_final_mp4.unlink(missing_ok=True)
            raise

        actual_master_dur, _ = _inspect_media(ff, final_mp4)
        master_dur_for_subs = actual_master_dur if actual_master_dur > 0.2 else final_dur

        # Export synchronized & aligned .srt cues atomically
        scaled_cues = _clamp_and_align_cues(speed_timeline(raw_cues, speed=playback_speed), master_dur_for_subs)
        export_srt(scaled_cues, final_srt, already_scaled=True)

        # Optional Stage 09 Timeline Manifest JSON export (atomic write)
        if manifest_out_path is not None:
            color_summary = _build_color_consistency_summary(ff, shots, tmp_dir)
            manifest_payload = {
                "version": "3.0",
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "master_path": str(final_mp4),
                "srt_path": str(final_srt),
                "settings": {
                    "aspect_ratio": aspect_ratio,
                    "resolution": resolution,
                    "width": w,
                    "height": h,
                    "fps": 24,
                    "playback_speed": playback_speed,
                    "include_title_card": bool(include_title_card),
                    "include_narrative_cards": bool(include_narrative_cards),
                    "burn_subtitles": bool(burn_subtitles),
                    "tight_cut": bool(tight_cut),
                    "polish_audio": bool(polish_audio),
                    "allow_failed_qc_clips": bool(allow_failed_qc_clips),
                },
                "loudness": {
                    **loudness_cfg,
                    "two_pass_used": two_pass_used,
                    "pass1_measured": pass1_stats,
                    "pass2_measured": pass2_stats,
                },
                "frame_accurate_trims": frame_accurate_trims,
                "dialogue_timing_edits": dialogue_timing_edits,
                "foley_sync_offsets": foley_events_meta,
                "bgm_ducking_windows": {
                    "music_mode": music_mode,
                    "bgm_mood": bgm_mood,
                    "bgm_path": str(bgm_file) if bgm_file else "",
                    "raw_windows": [{"start_sec": round(s, 3), "end_sec": round(e, 3)} for s, e in remapped_windows],
                    "merged_windows": [
                        {
                            "start_sec": round(s, 3),
                            "end_sec": round(e, 3),
                            "duck_gain": 0.20 if is_custom_bgm else 0.22,
                            "swell_gain": 0.52 if is_custom_bgm else 0.58,
                        }
                        for s, e in merged_ducking_spans
                    ],
                },
                "transition_validations": transition_validations,
                "scene_order_check": scene_order_check,
                "shot_coverage": shot_coverage,
                "color_consistency_summary": color_summary,
                "subtitle_alignment": {
                    "srt_path": str(final_srt),
                    "cue_count": len(scaled_cues),
                    "burn_subtitles": bool(burn_subtitles),
                    "max_cue_end_sec": max((c["end"] for c in scaled_cues), default=0.0),
                    "within_duration": all(c["end"] <= master_dur_for_subs + 0.05 for c in scaled_cues),
                },
                "narrative_pacing": {
                    "playback_speed": playback_speed,
                    "cold_open_used": cold_open_used,
                    "recap_duration_sec": recap_dur_sec,
                    "hook_duration_sec": hook_dur_sec,
                    "include_title_card": bool(include_title_card),
                    "title_card_duration_sec": title_card_dur_sec,
                    "include_narrative_cards": bool(include_narrative_cards),
                    "narrative_cards_injected": narrative_cards_injected,
                    "next_episode_card_duration_sec": next_ep_dur_sec,
                    "total_pre_speed_sec": round(total_dur, 3),
                    "total_post_speed_sec": round(master_dur_for_subs, 3),
                },
                "qc_gate": qc_gate_audit,
            }
            _atomic_write_json(manifest_out_path, manifest_payload)

    return final_mp4


# ---------------------------------------------------------------------------
# SPRINT 2: Documentary & Travel Post-Production Helpers
# ---------------------------------------------------------------------------


def render_large_destination_title_png(
    destination: str,
    width: int = 1920,
    height: int = 1080,
    out_path: Path | str | None = None,
    subtitle: str = "",
    country: str = "",
    **kwargs: Any,
) -> Path:
    """Render a bold, elegant centered destination title card for Travel & Documentary videos."""
    if out_path:
        target_path = Path(out_path)
    else:
        target_path = Path(tempfile.gettempdir()) / f"dest_title_{int(datetime.now(timezone.utc).timestamp()*1000)}.png"
    target_path.parent.mkdir(parents=True, exist_ok=True)

    img = _create_cinema_card_base(width, height)
    draw = ImageDraw.Draw(img)

    cx = width // 2
    top_badge = f"{country.upper()} // DISCOVERY ARCHIVE" if country else "TRAVEL DIMENSION // EXPEDITION"
    font_badge = load_vi_font(max(18, int(height * 0.024)), bold=True)
    font_dest = load_vi_font(max(48, int(height * 0.075)), bold=True)
    font_sub = load_vi_font(max(24, int(height * 0.03)), bold=False)

    # Top Pill Badge
    bb = draw.textbbox((0, 0), top_badge, font=font_badge)
    bw = bb[2] - bb[0]
    bh = bb[3] - bb[1]
    y_badge = int(height * 0.30)
    draw.rounded_rectangle(
        [cx - bw // 2 - 22, y_badge - 8, cx + bw // 2 + 22, y_badge + bh + 10],
        radius=14,
        fill=(16, 185, 129, 45),
        outline=COL_GOLD,
        width=1,
    )
    draw.text((cx - bw // 2, y_badge), top_badge, font=font_badge, fill=COL_GOLD_SOFT)

    # Big Bold Destination Title
    dest_str = str(destination or "HÀNH TRÌNH BẢN ĐỊA").strip().upper()
    y_dest = y_badge + bh + 36
    y_after_dest = _draw_centered_wrapped(
        draw,
        dest_str,
        font_dest,
        cx,
        y_dest,
        max_chars=22,
        fill=COL_TEXT_MAIN,
        line_gap=16,
    )

    # Decorative Line with Jade & Gold
    line_w = min(420, width // 3)
    draw.line([(cx - line_w // 2, y_after_dest + 16), (cx + line_w // 2, y_after_dest + 16)], fill=COL_JADE, width=3)
    draw.ellipse([cx - 6, y_after_dest + 10, cx + 6, y_after_dest + 22], fill=COL_GOLD)

    # Subtitle
    sub_str = str(subtitle or "Khám Phá Chiều Không Gian Bản Nguyên & Kỳ Quan Thế Giới").strip()
    _draw_centered_wrapped(
        draw,
        sub_str,
        font_sub,
        cx,
        y_after_dest + 40,
        max_chars=54,
        fill=COL_TEXT_MUTED,
        line_gap=10,
    )

    img.save(target_path, format="PNG")
    return target_path


def render_chapter_header_png(
    chapter_title: str,
    width: int = 1920,
    height: int = 1080,
    out_path: Path | str | None = None,
    chapter_num: int | None = None,
    **kwargs: Any,
) -> Path:
    """Render a clean documentary chapter title card (transparent RGBA overlay in top-left)."""
    if out_path:
        target_path = Path(out_path)
    else:
        target_path = Path(tempfile.gettempdir()) / f"chapter_{int(datetime.now(timezone.utc).timestamp()*1000)}.png"
    target_path.parent.mkdir(parents=True, exist_ok=True)

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    badge_txt = f"CHƯƠNG {chapter_num:02d}" if chapter_num is not None else "CHƯƠNG MỤC"
    title_txt = str(chapter_title or "").strip()

    font_badge = load_vi_font(max(16, int(height * 0.02)), bold=True)
    font_title = load_vi_font(max(26, int(height * 0.035)), bold=True)

    bb = draw.textbbox((0, 0), badge_txt, font=font_badge)
    tb = draw.textbbox((0, 0), title_txt, font=font_title)

    panel_w = max(bb[2] - bb[0], tb[2] - tb[0]) + 64
    panel_h = 92
    x0, y0 = 48, 48

    # Frosted glass panel with gold/emerald left border
    draw.rounded_rectangle([x0, y0, x0 + panel_w, y0 + panel_h], radius=12, fill=COL_BG_PANEL, outline=(20, 184, 166, 180), width=1)
    draw.rectangle([x0, y0 + 10, x0 + 6, y0 + panel_h - 10], fill=COL_GOLD)

    draw.text((x0 + 24, y0 + 14), badge_txt, font=font_badge, fill=COL_GOLD_SOFT)
    draw.text((x0 + 24, y0 + 44), title_txt, font=font_title, fill=COL_TEXT_MAIN)

    img.save(target_path, format="PNG")
    return target_path


def render_subscribe_callout_png(
    out_path: Path | str | None = None,
    channel_name: str = "Hành Trình Studio",
    callout_text: str = "Đăng ký kênh để đón xem tập mới",
    width: int = 1920,
    height: int = 1080,
    **kwargs: Any,
) -> Path:
    """Render a subtle, professional bottom-center YouTube subscribe badge overlay."""
    if out_path:
        target_path = Path(out_path)
    else:
        target_path = Path(tempfile.gettempdir()) / f"subscribe_{int(datetime.now(timezone.utc).timestamp()*1000)}.png"
    target_path.parent.mkdir(parents=True, exist_ok=True)

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_channel = load_vi_font(max(18, int(height * 0.024)), bold=True)
    font_sub = load_vi_font(max(15, int(height * 0.018)), bold=False)
    font_btn = load_vi_font(max(16, int(height * 0.02)), bold=True)

    ch_txt = str(channel_name).strip()
    co_txt = str(callout_text).strip()
    btn_txt = "ĐĂNG KÝ"

    cb = draw.textbbox((0, 0), ch_txt, font=font_channel)
    sb = draw.textbbox((0, 0), co_txt, font=font_sub)
    bb = draw.textbbox((0, 0), btn_txt, font=font_btn)

    left_w = max(cb[2] - cb[0], sb[2] - sb[0])
    btn_w = (bb[2] - bb[0]) + 36
    panel_w = left_w + btn_w + 110
    panel_h = 76

    cx = width // 2
    x0 = cx - panel_w // 2
    y0 = height - panel_h - int(height * 0.06)

    # Sleek pill container
    draw.rounded_rectangle([x0, y0, x0 + panel_w, y0 + panel_h], radius=panel_h // 2, fill=COL_BG_LOWER, outline=COL_EMERALD, width=2)

    # Bell / Video emblem
    emblem_x = x0 + 20
    emblem_y = y0 + 16
    draw.ellipse([emblem_x, emblem_y, emblem_x + 44, emblem_y + 44], fill=(16, 185, 129, 60), outline=COL_JADE, width=1)
    draw.polygon([(emblem_x + 18, emblem_y + 14), (emblem_x + 18, emblem_y + 30), (emblem_x + 32, emblem_y + 22)], fill=COL_GOLD)

    # Text block
    text_x = emblem_x + 56
    draw.text((text_x, y0 + 14), ch_txt, font=font_channel, fill=COL_TEXT_MAIN)
    draw.text((text_x, y0 + 42), co_txt, font=font_sub, fill=COL_TEXT_MUTED)

    # Red/Gold Subscribe Pill Button
    btn_x0 = x0 + panel_w - btn_w - 18
    btn_y0 = y0 + 16
    btn_y1 = y0 + panel_h - 16
    draw.rounded_rectangle([btn_x0, btn_y0, btn_x0 + btn_w, btn_y1], radius=18, fill=(239, 68, 68, 230), outline=COL_GOLD, width=1)
    draw.text((btn_x0 + 18, btn_y0 + 8), btn_txt, font=font_btn, fill=(255, 255, 255, 255))

    img.save(target_path, format="PNG")
    return target_path


def render_globe_spin_mp4(
    destination: str,
    lat: float,
    lon: float,
    duration_sec: float = 4.0,
    fps: int = 24,
    resolution: str | tuple[int, int] = "720p",
    out_path: Path | str | None = None,
    **kwargs: Any,
) -> Path:
    """Pure-Pillow + FFmpeg procedural 3D wireframe / latitude-longitude globe rotation with glowing pinpoint & coordinate HUD."""
    ff = find_ffmpeg()
    if out_path:
        target_path = Path(out_path)
    else:
        target_path = Path(tempfile.gettempdir()) / f"globe_{int(datetime.now(timezone.utc).timestamp()*1000)}.mp4"
    target_path.parent.mkdir(parents=True, exist_ok=True)

    if isinstance(resolution, (tuple, list)) and len(resolution) == 2:
        w, h = int(resolution[0]), int(resolution[1])
    elif str(resolution).lower() in ("1080p", "1080", "fhd"):
        w, h = 1920, 1080
    elif str(resolution).lower() in ("4k", "2160", "uhd"):
        w, h = 3840, 2160
    else:
        w, h = 1280, 720

    try:
        from .globe import render_globe
        return render_globe(
            dst=target_path,
            lat=lat,
            lon=lon,
            countries=kwargs.get("countries") or [destination],
            label=destination,
            W=w,
            H=h,
            fps=fps,
            duration=duration_sec,
        )
    except Exception:
        pass

    num_frames = max(12, int(duration_sec * fps))
    R = int(h * 0.35)
    cx, cy = int(w * 0.40), int(h * 0.50)
    alpha = math.radians(23.5)
    cos_a, sin_a = math.cos(alpha), math.sin(alpha)

    font_hud = load_vi_font(max(14, int(h * 0.024)), bold=True)
    font_dest = load_vi_font(max(24, int(h * 0.04)), bold=True)
    font_sub = load_vi_font(max(13, int(h * 0.02)), bold=False)

    with tempfile.TemporaryDirectory(prefix="flow_globe_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        frames_dir = tmp_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)

        for f_idx in range(num_frames):
            t = f_idx / max(1, num_frames - 1)
            # Smooth ease-in-out rotation settling on destination
            rot_deg = (lon - 70.0) + 85.0 * (1.0 - (1.0 - t) ** 2)
            rot_rad = math.radians(rot_deg)

            img = Image.new("RGBA", (w, h), COL_BG_DEEP)
            draw = ImageDraw.Draw(img)

            # Subtle tactical grid background
            grid_step = max(60, int(h * 0.12))
            for gx in range(0, w, grid_step):
                draw.line([(gx, 0), (gx, h)], fill=(8, 22, 18, 90), width=1)
            for gy in range(0, h, grid_step):
                draw.line([(0, gy), (w, gy)], fill=(8, 22, 18, 90), width=1)

            # Atmosphere rim glow
            draw.ellipse([cx - R - 8, cy - R - 8, cx + R + 8, cy + R + 8], outline=(16, 185, 129, 50), width=4)
            draw.ellipse([cx - R - 2, cy - R - 2, cx + R + 2, cy + R + 2], outline=(20, 184, 166, 120), width=2)
            draw.ellipse([cx - R, cy - R, cx + R, cy + R], outline=(20, 184, 166, 220), width=2)

            # Latitude circles (-60, -40, -20, 0, 20, 40, 60)
            for p_deg in (-60, -40, -20, 0, 20, 40, 60):
                p_rad = math.radians(p_deg)
                is_eq = (p_deg == 0)
                col = (245, 158, 11, 160) if is_eq else (16, 185, 129, 85)
                lw = 2 if is_eq else 1
                pts = []
                for l_deg in range(0, 361, 8):
                    l_rad = math.radians(l_deg)
                    x0 = math.cos(p_rad) * math.sin(l_rad - rot_rad)
                    y0 = math.sin(p_rad)
                    z0 = math.cos(p_rad) * math.cos(l_rad - rot_rad)
                    x1 = x0
                    y1 = y0 * cos_a - z0 * sin_a
                    z1 = y0 * sin_a + z0 * cos_a
                    if z1 >= -0.06:
                        pts.append((cx + x1 * R, cy - y1 * R))
                    else:
                        if len(pts) > 1:
                            draw.line(pts, fill=col, width=lw)
                        pts = []
                if len(pts) > 1:
                    draw.line(pts, fill=col, width=lw)

            # Longitude meridians (every 30 degrees)
            for l_deg in range(0, 360, 30):
                l_rad = math.radians(l_deg)
                pts = []
                for p_deg in range(-90, 91, 8):
                    p_rad = math.radians(p_deg)
                    x0 = math.cos(p_rad) * math.sin(l_rad - rot_rad)
                    y0 = math.sin(p_rad)
                    z0 = math.cos(p_rad) * math.cos(l_rad - rot_rad)
                    x1 = x0
                    y1 = y0 * cos_a - z0 * sin_a
                    z1 = y0 * sin_a + z0 * cos_a
                    if z1 >= -0.06:
                        pts.append((cx + x1 * R, cy - y1 * R))
                    else:
                        if len(pts) > 1:
                            draw.line(pts, fill=(16, 185, 129, 65), width=1)
                        pts = []
                if len(pts) > 1:
                    draw.line(pts, fill=(16, 185, 129, 65), width=1)

            # Destination pinpoint & telemetry HUD
            t_lat_rad = math.radians(lat)
            t_lon_rad = math.radians(lon)
            tx0 = math.cos(t_lat_rad) * math.sin(t_lon_rad - rot_rad)
            ty0 = math.sin(t_lat_rad)
            tz0 = math.cos(t_lat_rad) * math.cos(t_lon_rad - rot_rad)
            tx1 = tx0
            ty1 = ty0 * cos_a - tz0 * sin_a
            tz1 = ty0 * sin_a + tz0 * cos_a

            if tz1 > -0.05:
                pin_x = cx + tx1 * R
                pin_y = cy - ty1 * R
                draw.ellipse([pin_x - 5, pin_y - 5, pin_x + 5, pin_y + 5], fill=COL_GOLD)
                pulse_r = 10 + 6 * math.sin(f_idx * 0.45)
                draw.ellipse([pin_x - pulse_r, pin_y - pulse_r, pin_x + pulse_r, pin_y + pulse_r], outline=(0, 245, 212, 230), width=2)
                draw.ellipse([pin_x - pulse_r * 1.5, pin_y - pulse_r * 1.5, pin_x + pulse_r * 1.5, pin_y + pulse_r * 1.5], outline=(16, 185, 129, 120), width=1)

                # Tactical HUD callout box
                hud_x = min(w - int(w * 0.38), int(w * 0.62))
                hud_y = max(40, cy - int(h * 0.16))
                hud_w = min(460, int(w * 0.35))
                hud_h = int(h * 0.28)

                draw.line([(pin_x, pin_y), (pin_x + 35, pin_y - 25), (hud_x - 10, pin_y - 25), (hud_x, hud_y + 35)], fill=(0, 245, 212, 190), width=2)
                draw.rounded_rectangle([hud_x, hud_y, hud_x + hud_w, hud_y + hud_h], radius=10, fill=COL_BG_PANEL, outline=COL_EMERALD, width=1)
                draw.rectangle([hud_x, hud_y + 8, hud_x + 5, hud_y + hud_h - 8], fill=COL_GOLD)

                draw.text((hud_x + 18, hud_y + 12), "GPS SATELLITE LOCK // DESTINATION", font=font_hud, fill=COL_GOLD_SOFT)
                draw.text((hud_x + 18, hud_y + 40), str(destination).upper()[:24], font=font_dest, fill=COL_TEXT_MAIN)
                lat_card = "N" if lat >= 0 else "S"
                lon_card = "E" if lon >= 0 else "W"
                coord_txt = f"LAT: {abs(lat):.4f}° {lat_card}  |  LON: {abs(lon):.4f}° {lon_card}"
                draw.text((hud_x + 18, hud_y + 88), coord_txt, font=font_sub, fill=COL_JADE)
                draw.text((hud_x + 18, hud_y + 118), "TELEMETRY: TRAVEL DIMENSION EXPEDITION", font=font_sub, fill=COL_TEXT_MUTED)

            img.save(frames_dir / f"frame_{f_idx:04d}.png")

        # Synthesize ambient high-tech telemetry audio
        sr = 44100
        n_samples = int(duration_sec * sr)
        t_arr = np.linspace(0, duration_sec, n_samples, endpoint=False)
        drone = 0.22 * np.sin(2 * np.pi * 65.4 * t_arr) + 0.12 * np.sin(2 * np.pi * 130.8 * t_arr)

        # Sonar telemetry sweep
        ping = np.zeros(n_samples)
        p_start = int(0.4 * sr)
        p_len = min(n_samples - p_start, int(0.7 * sr))
        t_ping = np.linspace(0, 0.7, p_len, endpoint=False)
        ping[p_start : p_start + p_len] = 0.28 * np.sin(2 * np.pi * 932.0 * t_ping) * np.exp(-t_ping * 7.5)

        audio = np.clip(drone + ping, -0.92, 0.92)
        audio_pcm = (audio * 32767).astype(np.int16)

        audio_wav = tmp_dir / "audio.wav"
        with wave.open(str(audio_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(audio_pcm.tobytes())

        encoder = probe_video_encoder(ff)
        cmd = [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-framerate",
            str(fps),
            "-i",
            str(frames_dir / "frame_%04d.png"),
            "-i",
            str(audio_wav),
            "-c:v",
            "libx264" if encoder == "libx264" else "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(target_path),
        ]
        _run_ffmpeg(cmd)

    return target_path


FORBIDDEN_MASTER_AUDIO_FILTERS: tuple[str, ...] = ("dynaudnorm",)


def assert_clean_master_audio_filtergraph(filtergraph: str) -> None:
    """Block destructive dynamic-gain filters (e.g., `dynaudnorm`) on full-program masters.

    `dynaudnorm` pumps silent/room-tone spans by up to +10 dB and slams dialogue drops,
    causing audible noise pumping across cuts. Use single-stage sidechain BGM ducking,
    cut-edge fades, and measured two-pass EBU R128 / ITU-R BS.1770-4 mastering instead.
    """
    fg = str(filtergraph or "")
    for bad in FORBIDDEN_MASTER_AUDIO_FILTERS:
        if re.search(rf"(?:^|[,;\[\]\s=]){re.escape(bad)}(?:$|[=,:;\[\]\s])", fg, flags=re.IGNORECASE):
            raise QCGateError(
                f"Forbidden audio mastering filter '{bad}' detected in filtergraph. "
                "Use cut-edge fades + continuous room-tone bed + two-pass EBU R128 / pedalboard mastering instead."
            )


def _generate_continuous_room_tone_wav(
    out_wav: Path,
    duration_sec: float,
    *,
    sample_rate: int = 48000,
    channels: int = 2,
    level_dbfs: float = -48.0,
) -> Path:
    """Synthesize a gentle, continuous low-pass warm room-tone bed (zero silence dropouts)."""
    n_samples = max(1, int(round(max(0.1, duration_sec) * sample_rate)))
    rng = np.random.default_rng(365001)
    white = rng.normal(0.0, 1.0, size=(n_samples, channels)).astype(np.float64)
    buf = np.empty_like(white)
    for ch_i in range(channels):
        col = white[:, ch_i]
        # Vectorized exponential moving average approximation via FFT low-pass
        freqs = np.fft.rfftfreq(n_samples, d=1.0 / float(sample_rate))
        spec = np.fft.rfft(col)
        tilt = 1.0 / np.sqrt(1.0 + (freqs / 420.0) ** 2)
        tilt *= np.clip(freqs / 65.0, 0.0, 1.0)
        buf[:, ch_i] = np.fft.irfft(spec * tilt, n=n_samples)
    rms = float(np.sqrt(np.mean(buf * buf))) if buf.size else 1.0
    target_rms = 10.0 ** (float(level_dbfs) / 20.0)
    scaled = np.clip(buf * (target_rms / max(rms, 1e-12)), -0.95, 0.95)
    pcm = (scaled * 32767.0).astype("<i2")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return out_wav


def _media_has_audio_stream(src_path: Path, ff: str | None = None) -> bool:
    """Return True if `src_path` contains at least one decodable audio stream."""
    p = Path(src_path)
    if not p.is_file():
        return False
    if p.suffix.lower() in {".wav", ".flac", ".mp3", ".aac", ".m4a", ".ogg", ".opus"}:
        return True
    try:
        ffp = find_ffprobe()
        res = subprocess.run(
            [
                ffp,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "csv=p=0",
                str(p),
            ],
            text=True,
            timeout=15,
            check=False,
            **_popen_kwargs(),
        )
        if res.returncode == 0:
            out_s = res.stdout.decode("utf-8", errors="ignore") if isinstance(res.stdout, bytes) else str(res.stdout or "")
            return "audio" in out_s.lower()
    except Exception:
        pass
    try:
        from .artifact_registry import inspect_media_file

        info = inspect_media_file(p, ffmpeg_bin=ff or find_ffmpeg())
        return bool(info.get("has_audio"))
    except Exception:
        return True


def _probe_audio_duration_sec(src_path: Path) -> float:
    """Return duration in seconds for an audio file (fast soundfile header probe, ffprobe fallback)."""
    p = Path(src_path)
    if not p.is_file():
        return 0.0
    try:
        import soundfile as sf

        info = sf.info(str(p))
        if info.samplerate > 0:
            return float(info.frames) / float(info.samplerate)
    except Exception:
        pass
    try:
        ffp = find_ffprobe()
        res = subprocess.run(
            [
                ffp,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(p),
            ],
            text=True,
            timeout=15,
            check=False,
            **_popen_kwargs(),
        )
        out_s = res.stdout.decode("utf-8", errors="ignore") if isinstance(res.stdout, bytes) else str(res.stdout or "")
        if res.returncode == 0 and out_s.strip():
            return float(out_s.strip().splitlines()[0])
    except Exception:
        pass
    return 0.0


def _resolve_repaired_clip_override(
    shot_id: str,
    raw_src: Path,
    *,
    repaired_clips_dir: Path | str | None,
    out_mp4: Path,
) -> Path | None:
    """Locate a valid `03_repaired_clips/<shot_id>.mp4` override taking precedence over raw clips."""
    candidates: list[Path] = []
    if repaired_clips_dir:
        candidates.append(Path(repaired_clips_dir))
    # Infer project root from out_mp4 (`<proj>/05_master/master.mp4`) and from raw_src (`<proj>/03_raw_clips/...`)
    for parent in (out_mp4.parent.parent, raw_src.parent.parent, raw_src.parent.parent.parent):
        cand_dir = parent / "03_repaired_clips"
        if cand_dir not in candidates:
            candidates.append(cand_dir)

    raw_resolved = raw_src.resolve() if raw_src.exists() else raw_src
    for rdir in candidates:
        if not rdir.is_dir():
            continue
        direct = rdir / f"{shot_id}.mp4"
        if direct.is_file() and direct.stat().st_size > 0 and direct.resolve() != raw_resolved:
            return direct.resolve()
        # Also match `<shot_id>_repaired.mp4` or scene subfolder `<shot_id>.mp4`
        for pat in (f"{shot_id}_repaired.mp4", f"*/{shot_id}.mp4"):
            hits = sorted(rdir.glob(pat))
            for h_p in hits:
                if h_p.is_file() and h_p.stat().st_size > 0 and h_p.resolve() != raw_resolved:
                    return h_p.resolve()
    return None


def _decode_audio_to_float_array(
    ff: str,
    src_path: Path,
    *,
    start_sec: float,
    dur_sec: float,
    sample_rate: int,
    channels: int,
    tmp_wav: Path,
) -> Any:
    """Decode an exact audio slice from any media file into a 2D float32 numpy array `(N, channels)`.

    Gracefully returns clean digital silence when `src_path` carries no audio stream (e.g. silent AI clip
    or programmatic graphic insert) instead of crashing master assembly.
    """
    import numpy as np
    import soundfile as sf

    if not _media_has_audio_stream(src_path, ff):
        n_silent = max(1, int(round(max(0.005, float(dur_sec)) * int(sample_rate))))
        return np.zeros((n_silent, int(channels)), dtype=np.float32)

    end_sec = max(start_sec + 0.005, start_sec + dur_sec)
    ch_layout = "stereo" if channels == 2 else "mono"
    try:
        _run_ffmpeg(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src_path),
                "-vn",
                "-af",
                (
                    f"atrim=start={max(0.0, start_sec):.6f}:end={end_sec:.6f},"
                    f"asetpts=PTS-STARTPTS,aresample={sample_rate},"
                    f"aformat=sample_rates={sample_rate}:channel_layouts={ch_layout}"
                ),
                "-c:a",
                "pcm_s16le",
                "-ar",
                str(sample_rate),
                "-ac",
                str(channels),
                str(tmp_wav),
            ]
        )
    except Exception:
        n_silent = max(1, int(round(max(0.005, float(dur_sec)) * int(sample_rate))))
        return np.zeros((n_silent, int(channels)), dtype=np.float32)
    arr, _ = sf.read(str(tmp_wav), dtype="float32", always_2d=True)
    if arr.shape[1] != channels:
        if channels == 2 and arr.shape[1] == 1:
            arr = np.repeat(arr, 2, axis=1)
        else:
            arr = arr[:, :channels]
    return arr


def _synthesize_forward_room_tail(
    src_audio: Any,
    need_samples: int,
    sample_rate: int,
    *,
    cutoff_hz: float = 550.0,
) -> Any:
    """Synthesize a clean, forward-only warm acoustic room-resonance decay tail (ZERO reversed audio).

    Extracts the trailing forward window of `src_audio`, applies a steep 4th-order Butterworth
    low-pass filter (`<= 550 Hz`) to strip intelligible speech consonants/sibilants while
    retaining natural room/chest resonance, tiles strictly forward with raised-cosine crossfades
    if needed, and applies smooth exponential room decay.
    """
    import numpy as np

    channels = int(src_audio.shape[1]) if getattr(src_audio, "ndim", 1) == 2 else 1
    if need_samples <= 0:
        return np.zeros((0, channels), dtype=np.float32)
    if len(src_audio) == 0:
        return np.zeros((need_samples, channels), dtype=np.float32)

    take_src = min(len(src_audio), max(need_samples, int(0.24 * sample_rate)))
    # Strictly forward time slice — NEVER time-reversed!
    fwd_seed = np.asarray(src_audio[-take_src:], dtype=np.float64).copy()
    if fwd_seed.ndim == 1:
        fwd_seed = fwd_seed[:, None]

    # Steep 4th-order Butterworth low-pass (causal SOS when scipy present, exact FFT Butterworth fallback)
    lp_seed = np.empty_like(fwd_seed)
    nyq = 0.5 * float(sample_rate)
    eff_fc = max(80.0, min(float(cutoff_hz), nyq * 0.90))
    try:
        from scipy.signal import butter, sosfilt  # type: ignore

        sos = butter(4, eff_fc / nyq, btype="low", output="sos")
        for ch_i in range(channels):
            lp_seed[:, ch_i] = sosfilt(sos, fwd_seed[:, ch_i])
    except Exception:
        n_fft = len(fwd_seed)
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sample_rate))
        mag = 1.0 / np.sqrt(1.0 + (freqs / eff_fc) ** 8)
        for ch_i in range(channels):
            spec = np.fft.rfft(fwd_seed[:, ch_i])
            lp_seed[:, ch_i] = np.fft.irfft(spec * mag, n=n_fft)

    # Build forward-only buffer of length `need_samples` using raised-cosine overlap-add if tiling needed
    seed_len = len(lp_seed)
    if seed_len >= need_samples:
        tail_buf = lp_seed[:need_samples].copy()
    else:
        xfade_n = min(seed_len // 3, max(16, int(0.020 * sample_rate)))
        step = max(1, seed_len - xfade_n)
        out_len = need_samples + seed_len
        acc = np.zeros((out_len, channels), dtype=np.float64)
        win = np.ones(seed_len, dtype=np.float64)
        if xfade_n > 1:
            fade_in = 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, xfade_n)))
            fade_out = 0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, xfade_n)))
            win[:xfade_n] = fade_in
            win[-xfade_n:] = fade_out
        pos = 0
        first_tile = True
        while pos < need_samples:
            tile = lp_seed.copy()
            if first_tile:
                w = np.ones(seed_len, dtype=np.float64)
                if xfade_n > 1:
                    w[-xfade_n:] = fade_out
                first_tile = False
            else:
                w = win
            acc[pos : pos + seed_len] += tile * w[:, None]
            pos += step
        tail_buf = acc[:need_samples]

    t_norm = np.linspace(0.0, 1.0, need_samples, dtype=np.float64)
    decay = (0.84 * np.exp(-0.88 * t_norm))[:, None]
    out_tail = tail_buf * decay

    # Smooth micro-seam blend at sample 0 from final source sample to prevent any step click
    seam_n = min(need_samples, max(8, int(0.006 * sample_rate)))
    if seam_n > 1:
        end_val = np.asarray(src_audio[-1], dtype=np.float64)
        alpha = np.linspace(0.0, 1.0, seam_n, dtype=np.float64)[:, None]
        out_tail[:seam_n] = end_val[None, :] * (1.0 - alpha) + out_tail[:seam_n] * alpha

    return out_tail.astype(np.float32)


def _is_oncamera_lipsync_timeline_item(item: Any) -> bool:
    """Return True if `item` represents on-camera lip-synced dialogue (not offscreen/VO/silent)."""
    meta = getattr(item, "metadata", None) or {}
    if meta.get("is_voiceover") is True or meta.get("offscreen") is True:
        return False
    own = meta.get("speaker_ownership")
    if isinstance(own, dict):
        if own.get("speaker_lip_sync_required") is False:
            return False
        st = str(own.get("shot_type") or "").upper()
        if st in {"OFFSCREEN_DIALOGUE", "VOICEOVER", "VO", "SILENT_REACTION", "ESTABLISHING_SILENT"}:
            return False
        if str(own.get("active_speaker_id") or "").upper().endswith("_VO"):
            return False
    if str(meta.get("active_speaker_id") or "").upper().endswith("_VO"):
        return False
    return bool(getattr(item, "dialogue_line_ids", None) or meta.get("lip_sync_locked"))


def _build_jl_cut_dialogue_bus(
    pic_items: list[Any],
    seg_records: list[tuple[Path, Path, Path | None]],
    out_wav: Path,
    *,
    fps_num: int,
    fps_den: int,
    sample_rate: int,
    channels: int,
    total_frames: int,
    cut_fade_ms: float,
    ffmpeg_bin: str,
    tmp_root: Path,
    strict_lipsync_jcut: bool = False,
) -> dict[str, Any]:
    """Wave 5 Lever 2 & Wave 6A — Sample-accurate stereo overlap-add dialogue bus honoring J-cut & L-cut offsets.

    - Picture track stays 100% frame-exact (`total_frames` unchanged).
    - J-cut (`transition_in.kind == 'j_cut'`, `audio_offset_frames < 0`): pre-laps incoming audio before
      the picture cut using real source head handle when available. When `strict_lipsync_jcut=True` (or
      `item.metadata['lip_sync_locked']`), on-camera lip-synced shots clamp pre-lap strictly to available
      real head handle (`lip_sync_drift_ms == 0.0`), while off-screen/VO shots pre-lap freely.
    - L-cut (`transition_out.kind == 'l_cut'`, `audio_offset_frames > 0`): extends outgoing audio past
      the picture cut using real source tail handle when available, or a forward-only low-passed warm
      acoustic room-resonance tail (NEVER reversed speech!).
    """
    import numpy as np
    import soundfile as sf
    from .production_contract import frames_to_seconds

    total_sec = frames_to_seconds(total_frames, fps_num, fps_den)
    total_n = max(1, int(round(total_sec * sample_rate)))
    bus = np.zeros((total_n, channels), dtype=np.float64)

    edge_n = max(16, int(round((max(5.0, float(cut_fade_ms)) / 1000.0) * sample_rate)))
    j_applied = 0
    l_applied = 0
    clamped_j_count = 0
    max_oncamera_drift_ms = 0.0
    bridges_detail: list[dict[str, Any]] = []

    for idx, (item, (seg_path, raw_src, ext_audio)) in enumerate(zip(pic_items, seg_records)):
        tl_start_n = int(round(frames_to_seconds(item.timeline_start_frame, fps_num, fps_den) * sample_rate))
        tl_dur_s = frames_to_seconds(item.timeline_duration_frames, fps_num, fps_den)
        tl_dur_n = max(1, int(round(tl_dur_s * sample_rate)))
        in_sec = frames_to_seconds(item.source_in_frame, fps_num, fps_den)

        req_j_pre_f = (
            abs(int(item.transition_in.audio_offset_frames))
            if (item.transition_in.kind == "j_cut" and int(item.transition_in.audio_offset_frames) < 0)
            else 0
        )
        l_post_f = (
            abs(int(item.transition_out.audio_offset_frames))
            if (item.transition_out.kind == "l_cut" and int(item.transition_out.audio_offset_frames) > 0)
            else 0
        )

        oncam_lipsync = _is_oncamera_lipsync_timeline_item(item)
        enforce_guard = bool(
            strict_lipsync_jcut
            or item.metadata.get("lip_sync_locked")
            or item.metadata.get("strict_lipsync_jcut")
        )
        # External audio from 04_audio/ (Demucs / Seed-VC) spans the full raw clip -> honors source_in_frame head handle!
        ext_aligned_to_raw = False
        if ext_audio is not None and int(item.source_in_frame) > 0:
            ext_dur = _probe_audio_duration_sec(ext_audio)
            if ext_dur >= (in_sec + tl_dur_s - 0.12):
                ext_aligned_to_raw = True
        avail_head_f = max(0, int(item.source_in_frame)) if (ext_audio is None or ext_aligned_to_raw) else 0
        clamped_to_handle = bool(item.metadata.get("j_cut_clamped_to_handle", False))

        j_pre_f = req_j_pre_f
        if req_j_pre_f > 0 and enforce_guard and oncam_lipsync:
            if avail_head_f < req_j_pre_f:
                j_pre_f = avail_head_f
                clamped_to_handle = True
                clamped_j_count += 1
        elif clamped_to_handle:
            clamped_j_count += 1

        pre_n = min(int(round(frames_to_seconds(j_pre_f, fps_num, fps_den) * sample_rate)), tl_start_n) if j_pre_f > 0 else 0
        post_n = (
            min(
                int(round(frames_to_seconds(l_post_f, fps_num, fps_den) * sample_rate)),
                max(0, total_n - (tl_start_n + tl_dur_n)),
            )
            if l_post_f > 0
            else 0
        )

        tmp_clip_wav = tmp_root / f"jl_bus_seg_{idx:03d}.wav"
        used_head_handle = False
        used_tail_handle = False
        item_drift_ms = 0.0

        if pre_n > 0 or post_n > 0:
            src_media = ext_audio if ext_audio is not None else raw_src
            has_raw_alignment = (ext_audio is None) or ext_aligned_to_raw
            if has_raw_alignment and pre_n > 0 and int(item.source_in_frame) >= j_pre_f:
                # Real head handle exists in source media -> exact zero lip-sync drift!
                read_start_s = frames_to_seconds(int(item.source_in_frame) - j_pre_f, fps_num, fps_den)
                read_dur_s = frames_to_seconds(item.timeline_duration_frames + j_pre_f + l_post_f, fps_num, fps_den)
                arr = _decode_audio_to_float_array(
                    ffmpeg_bin,
                    src_media,
                    start_sec=read_start_s,
                    dur_sec=read_dur_s,
                    sample_rate=sample_rate,
                    channels=channels,
                    tmp_wav=tmp_clip_wav,
                )
                place_start = tl_start_n - pre_n
                used_head_handle = True
                item_drift_ms = 0.0
                if post_n > 0 and len(arr) >= (pre_n + tl_dur_n + max(64, post_n // 2)):
                    used_tail_handle = True
            else:
                # Use any partial head handle available when reading from raw_src or raw-aligned ext_audio
                partial_head_f = min(j_pre_f, avail_head_f) if (has_raw_alignment and pre_n > 0) else 0
                base_start_s = (
                    0.0
                    if not has_raw_alignment
                    else frames_to_seconds(max(0, int(item.source_in_frame) - partial_head_f), fps_num, fps_den)
                )
                extra_head_s = frames_to_seconds(partial_head_f, fps_num, fps_den)
                extra_s = frames_to_seconds(l_post_f, fps_num, fps_den) if post_n > 0 else 0.0
                arr = _decode_audio_to_float_array(
                    ffmpeg_bin,
                    src_media,
                    start_sec=base_start_s,
                    dur_sec=tl_dur_s + extra_head_s + extra_s,
                    sample_rate=sample_rate,
                    channels=channels,
                    tmp_wav=tmp_clip_wav,
                )
                partial_head_n = int(round(extra_head_s * sample_rate))
                if post_n > 0 and len(arr) >= (partial_head_n + tl_dur_n + max(64, post_n // 2)):
                    used_tail_handle = True
                place_start = tl_start_n - pre_n
                if oncam_lipsync and pre_n > partial_head_n:
                    item_drift_ms = ((pre_n - partial_head_n) / float(sample_rate)) * 1000.0
                    max_oncamera_drift_ms = max(max_oncamera_drift_ms, item_drift_ms)

            # Ensure clip has at least its core timeline duration
            if len(arr) == 0:
                arr = np.zeros((tl_dur_n, channels), dtype=np.float32)

            # If L-cut requested and audio doesn't yet reach (tl_start_n + tl_dur_n + post_n),
            # synthesize forward-only warm room-resonance decay (ZERO reversed speech!)
            desired_end = tl_start_n + tl_dur_n + post_n
            target_len = max(tl_dur_n, desired_end - place_start)
            if post_n > 0 and len(arr) < target_len:
                need = target_len - len(arr)
                fwd_tail = _synthesize_forward_room_tail(arr, need, sample_rate, cutoff_hz=550.0)
                arr = np.vstack([arr, fwd_tail])

            # Raised-cosine fade-in / fade-out across overlap edges
            fade_in_n = min(len(arr) // 3, max(edge_n, min(pre_n, int(0.18 * sample_rate)) if pre_n > 0 else edge_n))
            fade_out_n = min(len(arr) // 3, max(edge_n, post_n if post_n > 0 else edge_n))
            arr64 = arr.astype(np.float64, copy=True)
            if fade_in_n > 1:
                ramp_in = 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, fade_in_n)))
                arr64[:fade_in_n] *= ramp_in[:, None]
            if fade_out_n > 1:
                ramp_out = 0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, fade_out_n)))
                arr64[-fade_out_n:] *= ramp_out[:, None]

            if pre_n > 0:
                j_applied += 1
                bridges_detail.append(
                    {
                        "shot_id": item.shot_id,
                        "kind": "j_cut",
                        "requested_overlap_frames": req_j_pre_f,
                        "overlap_frames": j_pre_f,
                        "used_head_handle": used_head_handle,
                        "j_cut_clamped_to_handle": clamped_to_handle,
                        "lip_sync_drift_ms": round(item_drift_ms, 3),
                    }
                )
            elif req_j_pre_f > 0 and clamped_to_handle:
                bridges_detail.append(
                    {
                        "shot_id": item.shot_id,
                        "kind": "j_cut_clamped",
                        "requested_overlap_frames": req_j_pre_f,
                        "overlap_frames": 0,
                        "used_head_handle": False,
                        "j_cut_clamped_to_handle": True,
                        "lip_sync_drift_ms": 0.0,
                    }
                )
            if post_n > 0:
                l_applied += 1
                bridges_detail.append(
                    {
                        "shot_id": item.shot_id,
                        "kind": "l_cut",
                        "overlap_frames": l_post_f,
                        "used_tail_handle": used_tail_handle,
                        "forward_room_tail": not used_tail_handle,
                    }
                )
        else:
            if req_j_pre_f > 0 and clamped_to_handle:
                bridges_detail.append(
                    {
                        "shot_id": item.shot_id,
                        "kind": "j_cut_clamped",
                        "requested_overlap_frames": req_j_pre_f,
                        "overlap_frames": 0,
                        "used_head_handle": False,
                        "j_cut_clamped_to_handle": True,
                        "lip_sync_drift_ms": 0.0,
                    }
                )
            # No active J/L overlap on this item: decode already-faded segment audio cleanly
            arr = _decode_audio_to_float_array(
                ffmpeg_bin,
                seg_path,
                start_sec=0.0,
                dur_sec=tl_dur_s,
                sample_rate=sample_rate,
                channels=channels,
                tmp_wav=tmp_clip_wav,
            )
            arr64 = arr.astype(np.float64, copy=False)
            place_start = tl_start_n

        place_start = max(0, min(place_start, total_n))
        take = min(len(arr64), total_n - place_start)
        if take > 0:
            bus[place_start : place_start + take] += arr64[:take]

    peak = float(np.max(np.abs(bus))) if bus.size else 0.0
    if peak > 0.98:
        bus *= 0.98 / peak

    sf.write(str(out_wav), bus.astype(np.float32), sample_rate, subtype="PCM_16")
    return {
        "j_cut_bridges": j_applied,
        "l_cut_bridges": l_applied,
        "total_jl_bridges": j_applied + l_applied,
        "total_samples": total_n,
        "strict_lipsync_jcut": bool(strict_lipsync_jcut),
        "j_cut_clamped_to_handle": clamped_j_count > 0,
        "clamped_j_cut_count": clamped_j_count,
        "lip_sync_drift_ms": round(max_oncamera_drift_ms, 3),
        "reversed_audio_used": False,
        "bridges": bridges_detail,
    }


# ---------------------------------------------------------------------------
# Wave 5.5 — 35mm Cinema Look Finishing Engine (Optical Halation, Kodak 2383 Curves,
# Split-Tone Shadow/Highlight Depth, Organic 35mm Grain, Vignette & 2.39:1 Scope Matte)
# ---------------------------------------------------------------------------

CINEMA_LOOK_PROFILES: dict[str, dict[str, Any]] = {
    "none": {
        "description": "Bypass 35mm film finishing (stream-copy raw picture).",
        "enabled": False,
    },
    "kodak_2383_prestige": {
        "description": "Kodak 2383 theatrical print look: deep teal-emerald shadow roll-off, warm tungsten-gold highlights, subtle red-orange optical halation, fine 35mm grain, lens vignette.",
        "enabled": True,
        "halation_threshold": 212,
        "halation_sigma": 12.0,
        "halation_opacity": 0.20,
        "curves": "master='0/0.02 0.22/0.18 0.50/0.50 0.78/0.82 1/0.97'",
        "colorbalance": "rs=-0.03:gs=0.01:bs=0.04:rm=0.02:gm=0.00:bm=-0.02:rh=0.05:gh=0.02:bh=-0.05",
        "eq": "contrast=1.06:saturation=1.05:gamma=0.98",
        "grain_strength": 4,
        "vignette_angle": "PI/7",
    },
    "fincher_amber_slate": {
        "description": "Prestige thriller look: cool obsidian-slate shadows, disciplined amber practical highlights, crisp micro-contrast, fine 35mm grain, deeper optical vignette.",
        "enabled": True,
        "halation_threshold": 216,
        "halation_sigma": 10.0,
        "halation_opacity": 0.15,
        "curves": "master='0/0.01 0.20/0.15 0.50/0.49 0.80/0.83 1/0.96'",
        "colorbalance": "rs=-0.05:gs=0.01:bs=0.06:rm=0.01:gm=0.01:bm=-0.03:rh=0.06:gh=0.03:bh=-0.06",
        "eq": "contrast=1.10:saturation=0.94:gamma=0.96",
        "grain_strength": 4,
        "vignette_angle": "PI/6.5",
    },
    "a24_natural_35mm": {
        "description": "Organic A24 celluloid look: gently lifted warm film blacks, creamy natural skin highlights, soft halation, authentic 35mm organic grain.",
        "enabled": True,
        "halation_threshold": 208,
        "halation_sigma": 14.0,
        "halation_opacity": 0.18,
        "curves": "master='0/0.04 0.25/0.23 0.52/0.53 0.80/0.82 1/0.96'",
        "colorbalance": "rs=0.01:gs=0.00:bs=0.02:rm=0.03:gm=0.01:bm=-0.02:rh=0.04:gh=0.02:bh=-0.03",
        "eq": "contrast=1.03:saturation=1.04:gamma=1.00",
        "grain_strength": 5,
        "vignette_angle": "PI/8",
    },
    "noir_cool_gold": {
        "description": "Nocturnal high-contrast prestige drama: ink-navy shadows, burnished gold practical highlights, pronounced optical halation, theatrical vignette.",
        "enabled": True,
        "halation_threshold": 205,
        "halation_sigma": 14.0,
        "halation_opacity": 0.24,
        "curves": "master='0/0.01 0.22/0.16 0.50/0.48 0.78/0.83 1/0.97'",
        "colorbalance": "rs=-0.06:gs=-0.01:bs=0.07:rm=0.00:gm=-0.01:bm=-0.01:rh=0.07:gh=0.03:bh=-0.07",
        "eq": "contrast=1.12:saturation=1.02:gamma=0.95",
        "grain_strength": 4,
        "vignette_angle": "PI/6",
    },
}


def build_cinema_look_filtercomplex(
    profile_name: str,
    *,
    input_label: str = "0:v:0",
    output_label: str = "vlook",
    width: int = 1920,
    height: int = 1080,
    anamorphic_scope_bars: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Wave 5.5 — Build a deterministic FFmpeg filter_complex graph for 35mm cinema finishing.

    Produces:
    1. Optical Halation pass (bright highlight isolation -> warm red-orange celluloid scatter -> soft Gaussian blur -> screen blend)
    2. Filmic S-curve + shadow/highlight split-tone (`curves` + `colorbalance` + `eq`)
    3. Subtle micro-acutance (`unsharp`), fine organic 35mm grain (`noise`), optical lens vignette (`vignette`)
    4. Optional razor-sharp `2.39:1` anamorphic scope letterbox matting (preserves container `width x height` 100%)
    """
    key = str(profile_name or "none").strip().lower()
    if key not in CINEMA_LOOK_PROFILES:
        raise ValueError(f"Unknown cinema_look_profile '{profile_name}'. Allowed: {sorted(CINEMA_LOOK_PROFILES)}")
    spec = CINEMA_LOOK_PROFILES[key]
    if not spec.get("enabled") and not anamorphic_scope_bars:
        return "", {"profile": key, "enabled": False, "anamorphic_scope_bars": False, "scope_bar_px": 0}

    scope_bar_px = 0
    if anamorphic_scope_bars and width > 0 and height > 0:
        active_h = float(width) / 2.39
        if active_h < float(height) - 8.0:
            scope_bar_px = max(2, int(round((float(height) - active_h) / 2.0)))

    if not spec.get("enabled"):
        # Scope bars only without color grade
        fc = (
            f"[{input_label}]"
            f"drawbox=x=0:y=0:w=iw:h={scope_bar_px}:color=black:t=fill,"
            f"drawbox=x=0:y=ih-{scope_bar_px}:w=iw:h={scope_bar_px}:color=black:t=fill,"
            f"format=yuv420p,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709[{output_label}]"
        )
        return fc, {"profile": key, "enabled": False, "anamorphic_scope_bars": True, "scope_bar_px": scope_bar_px}

    thr = int(spec["halation_threshold"])
    sigma = float(spec["halation_sigma"])
    opac = float(spec["halation_opacity"])
    gain = round(255.0 / max(10.0, float(255 - thr)), 2)

    grade_chain = [
        f"curves={spec['curves']}",
        f"colorbalance={spec['colorbalance']}",
        f"eq={spec['eq']}",
        "unsharp=3:3:0.35:3:3:0.0",
        f"noise=alls={int(spec['grain_strength'])}:allf=t+u",
        f"vignette=angle={spec['vignette_angle']}",
    ]
    if scope_bar_px > 0:
        grade_chain.append(f"drawbox=x=0:y=0:w=iw:h={scope_bar_px}:color=black:t=fill")
        grade_chain.append(f"drawbox=x=0:y=ih-{scope_bar_px}:w=iw:h={scope_bar_px}:color=black:t=fill")
    grade_chain.append("format=yuv420p")
    grade_chain.append("setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709")

    # True RGB-space optical halation (highlight isolation -> red-orange celluloid scatter -> Gaussian blur -> RGB screen blend)
    # + 35mm filmic print curve, split-tone, micro-acutance, organic grain, lens vignette, and optional 2.39:1 matte
    fc = (
        f"[{input_label}]format=gbrp,split=2[_cl_base][_cl_hi];"
        f"[_cl_hi]lutrgb=r='if(gt(val,{thr}),min(255,(val-{thr})*{gain}),0)':"
        f"g='if(gt(val,{thr}),min(255,(val-{thr})*{gain}*0.38),0)':"
        f"b='if(gt(val,{thr}),min(255,(val-{thr})*{gain}*0.08),0)',"
        f"gblur=sigma={sigma:.1f}[_cl_halo];"
        f"[_cl_base][_cl_halo]blend=all_mode=screen:all_opacity={opac:.2f},"
        f"{','.join(grade_chain)}[{output_label}]"
    )
    return fc, {
        "profile": key,
        "enabled": True,
        "halation_opacity": opac,
        "halation_sigma": sigma,
        "grain_strength": int(spec["grain_strength"]),
        "anamorphic_scope_bars": bool(scope_bar_px > 0),
        "scope_bar_px": scope_bar_px,
    }


BT709_VUI_ARGS: tuple[str, ...] = (
    "-color_range",
    "tv",
    "-colorspace",
    "bt709",
    "-color_primaries",
    "bt709",
    "-color_trc",
    "bt709",
)


def _compute_media_lab_stats(media_path: Path | str, *, max_frames: int = 5) -> dict[str, float]:
    """Sample representative frame(s) from an image or video clip and return CIE L*a*b* mean/std stats."""
    import cv2

    p = Path(media_path)
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found for L*a*b* analysis: {p}")

    frames_bgr: list[np.ndarray] = []
    if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
        buf = np.fromfile(str(p), dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if img is not None:
            frames_bgr.append(img)
    else:
        cap = cv2.VideoCapture(str(p))
        try:
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if total > 1:
                sample_idxs = sorted(
                    {
                        max(0, min(total - 1, int(round(total * frac))))
                        for frac in np.linspace(0.10, 0.90, max(1, int(max_frames)))
                    }
                )
                for fi in sample_idxs:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
                    ok, fr = cap.read()
                    if ok and fr is not None:
                        frames_bgr.append(fr)
            if not frames_bgr:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, fr = cap.read()
                if ok and fr is not None:
                    frames_bgr.append(fr)
        finally:
            cap.release()

    if not frames_bgr:
        raise ValueError(f"Unable to decode representative visual frames from: {p}")

    lab_pixels: list[np.ndarray] = []
    for fr in frames_bgr:
        h, w = fr.shape[:2]
        if w > 320 or h > 180:
            fr_small = cv2.resize(fr, (min(320, w), min(180, h)), interpolation=cv2.INTER_AREA)
        else:
            fr_small = fr
        bgr_f32 = fr_small.astype(np.float32) / 255.0
        lab = cv2.cvtColor(bgr_f32, cv2.COLOR_BGR2Lab)
        lab_pixels.append(lab.reshape(-1, 3))

    stacked = np.vstack(lab_pixels)
    return {
        "mean_l": float(np.mean(stacked[:, 0])),
        "std_l": float(np.std(stacked[:, 0])),
        "mean_a": float(np.mean(stacked[:, 1])),
        "std_a": float(np.std(stacked[:, 1])),
        "mean_b": float(np.mean(stacked[:, 2])),
        "std_b": float(np.std(stacked[:, 2])),
    }


def match_shot_color_and_exposure_to_reference(
    clip_path: Path | str,
    ref_image_or_clip: Path | str,
    out_clip: Path | str,
    *,
    max_luma_shift_pct: float = 0.15,
    max_chroma_shift_pct: float = 0.08,
    crf: int = 18,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Wave 6A — Normalize per-shot exposure & white balance against a scene anchor in CIE L*a*b* space.

    - Computes representative float32 CIE L*a*b* (`L*` in `[0, 100]`, `a*`/`b*` in `[-127, 127]`)
      mean and standard deviation for `clip_path` and `ref_image_or_clip`.
    - Strictly clamps corrections to `±max_luma_shift_pct` (`±15%` luma) and
      `±max_chroma_shift_pct` (`±8%` chroma) to prevent over-correction or skin-tone inversion.
    - Synthesizes an exact 64x64 (`16x16x16`) Hald CLUT in OpenCV CIE L*a*b* and applies it
      via FFmpeg `haldclut` with broadcast BT.709 VUI metadata.
    """
    import cv2
    from .artifact_registry import inspect_media_file

    src = Path(clip_path)
    ref = Path(ref_image_or_clip)
    dst = Path(out_clip)
    if not src.is_file():
        raise FileNotFoundError(f"Source clip not found: {src}")
    if not ref.is_file():
        raise FileNotFoundError(f"Reference image/clip not found: {ref}")
    dst.parent.mkdir(parents=True, exist_ok=True)

    ff = ffmpeg_bin or find_ffmpeg()
    src_lab = _compute_media_lab_stats(src)
    ref_lab = _compute_media_lab_stats(ref)

    luma_cap = max(0.0, float(max_luma_shift_pct))
    chroma_cap = max(0.0, float(max_chroma_shift_pct))
    max_dl = luma_cap * 100.0
    max_dab = chroma_cap * 128.0

    raw_dl = ref_lab["mean_l"] - src_lab["mean_l"]
    raw_da = ref_lab["mean_a"] - src_lab["mean_a"]
    raw_db = ref_lab["mean_b"] - src_lab["mean_b"]

    dl = float(np.clip(raw_dl, -max_dl, max_dl))
    da = float(np.clip(raw_da, -max_dab, max_dab))
    db = float(np.clip(raw_db, -max_dab, max_dab))

    gain_l = (
        float(np.clip(ref_lab["std_l"] / max(src_lab["std_l"], 4.0), 1.0 - luma_cap, 1.0 + luma_cap))
        if (src_lab["std_l"] > 2.0 and ref_lab["std_l"] > 2.0)
        else 1.0
    )
    gain_a = (
        float(np.clip(ref_lab["std_a"] / max(src_lab["std_a"], 3.0), 1.0 - chroma_cap, 1.0 + chroma_cap))
        if (src_lab["std_a"] > 1.5 and ref_lab["std_a"] > 1.5)
        else 1.0
    )
    gain_b = (
        float(np.clip(ref_lab["std_b"] / max(src_lab["std_b"], 3.0), 1.0 - chroma_cap, 1.0 + chroma_cap))
        if (src_lab["std_b"] > 1.5 and ref_lab["std_b"] > 1.5)
        else 1.0
    )

    # Build exact FFmpeg level-4 Hald CLUT (64x64 = 16^3 RGB lattice) in float32 CIE L*a*b*
    grid_idx = np.arange(64 * 64, dtype=np.float32)
    r_ch = (grid_idx % 16) / 15.0
    g_ch = ((grid_idx // 16) % 16) / 15.0
    b_ch = (grid_idx // 256) / 15.0
    lut_bgr_f32 = np.stack([b_ch, g_ch, r_ch], axis=-1).reshape(64, 64, 3).astype(np.float32)
    lut_lab = cv2.cvtColor(lut_bgr_f32, cv2.COLOR_BGR2Lab)

    lut_lab[..., 0] = np.clip((lut_lab[..., 0] - src_lab["mean_l"]) * gain_l + src_lab["mean_l"] + dl, 0.0, 100.0)
    lut_lab[..., 1] = np.clip((lut_lab[..., 1] - src_lab["mean_a"]) * gain_a + src_lab["mean_a"] + da, -127.0, 127.0)
    lut_lab[..., 2] = np.clip((lut_lab[..., 2] - src_lab["mean_b"]) * gain_b + src_lab["mean_b"] + db, -127.0, 127.0)

    lut_out_bgr = np.clip(cv2.cvtColor(lut_lab, cv2.COLOR_Lab2BGR) * 255.0, 0.0, 255.0).round().astype(np.uint8)

    with tempfile.TemporaryDirectory(dir=str(dst.parent)) as td:
        hald_png = Path(td) / "lab_match_hald4.png"
        ok_enc, png_buf = cv2.imencode(".png", lut_out_bgr)
        if not ok_enc:
            raise RuntimeError("Failed to encode Hald CLUT PNG for L*a*b* color match.")
        hald_png.write_bytes(png_buf.tobytes())

        cmd = [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-i",
            str(hald_png),
            "-filter_complex",
            "[0:v:0]format=rgb24[v0];[v0][1:v:0]haldclut,format=yuv420p,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709[vmatch]",
            "-map",
            "[vmatch]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            str(int(crf)),
            "-pix_fmt",
            "yuv420p",
            *BT709_VUI_ARGS,
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(dst),
        ]
        _run_ffmpeg(cmd)

    out_lab = _compute_media_lab_stats(dst)
    out_info = inspect_media_file(dst, ffmpeg_bin=ff)
    luma_before = abs(src_lab["mean_l"] - ref_lab["mean_l"])
    luma_after = abs(out_lab["mean_l"] - ref_lab["mean_l"])
    chroma_before = float(math.hypot(src_lab["mean_a"] - ref_lab["mean_a"], src_lab["mean_b"] - ref_lab["mean_b"]))
    chroma_after = float(math.hypot(out_lab["mean_a"] - ref_lab["mean_a"], out_lab["mean_b"] - ref_lab["mean_b"]))

    return {
        "out_clip": str(dst.resolve()),
        "src_lab": src_lab,
        "ref_lab": ref_lab,
        "out_lab": out_lab,
        "applied_shifts": {
            "delta_l": round(dl, 4),
            "delta_a": round(da, 4),
            "delta_b": round(db, 4),
            "gain_l": round(gain_l, 4),
            "gain_a": round(gain_a, 4),
            "gain_b": round(gain_b, 4),
            "clamped_luma": abs(raw_dl) > max_dl + 1e-6,
            "clamped_chroma": (abs(raw_da) > max_dab + 1e-6) or (abs(raw_db) > max_dab + 1e-6),
        },
        "luma_delta_before": round(luma_before, 4),
        "luma_delta_after": round(luma_after, 4),
        "chroma_delta_before": round(chroma_before, 4),
        "chroma_delta_after": round(chroma_after, 4),
        "duration_sec": float(out_info.get("duration_sec") or 0.0),
    }


def apply_35mm_cinema_look(
    in_video: Path | str,
    out_video: Path | str,
    *,
    profile: str = "kodak_2383_prestige",
    anamorphic_scope_bars: bool = False,
    crf: int = 18,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Wave 5.5 & 6A — Apply standalone 35mm cinema finishing with BT.709 broadcast VUI flags."""
    from .artifact_registry import inspect_media_file

    ff = ffmpeg_bin or find_ffmpeg()
    src = Path(in_video)
    dst = Path(out_video)
    if not src.is_file():
        raise FileNotFoundError(f"Input video not found: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)

    info = inspect_media_file(src, ffmpeg_bin=ff)
    w = int(info.get("width") or 1920)
    h = int(info.get("height") or 1080)
    fc, meta = build_cinema_look_filtercomplex(
        profile,
        input_label="0:v:0",
        output_label="vlook",
        width=w,
        height=h,
        anamorphic_scope_bars=anamorphic_scope_bars,
    )
    if not fc:
        _run_ffmpeg(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src),
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-c:v",
                "copy",
                *BT709_VUI_ARGS,
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(dst),
            ]
        )
        return {"out_video": str(dst.resolve()), **meta, "width": w, "height": h}

    cmd = [
        ff,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-filter_complex",
        fc,
        "-map",
        "[vlook]",
        "-map",
        "0:a?",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        str(int(crf)),
        "-pix_fmt",
        "yuv420p",
        *BT709_VUI_ARGS,
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        str(dst),
    ]
    _run_ffmpeg(cmd)
    out_info = inspect_media_file(dst, ffmpeg_bin=ff)
    return {
        "out_video": str(dst.resolve()),
        **meta,
        "width": int(out_info.get("width") or w),
        "height": int(out_info.get("height") or h),
        "duration_sec": float(out_info.get("duration_sec") or 0.0),
    }


def assemble_from_edl(
    edl: Any,
    contract: Any,
    out_path: Path | str,
    *,
    srt_path: Path | str | None = None,
    bgm_mood: str = "dramatic",
    work_dir: Path | str | None = None,
    manifest_out_path: Path | str | None = None,
    allow_review_override: bool = False,
    cut_fade_ms: float = 25.0,
    bgm_mix_gain: float | None = None,
    bgm_duck_db: float = -5.5,
    bgm_base_gain_db: float | None = None,
    duck_smooth_sec: float = 0.85,
    spectral_ducking: bool = False,
    room_tone_wav: Path | str | None = None,
    room_tone_target_dbfs: float | None = None,
    foley_tracks: list[Any] | tuple[Any, ...] | None = None,
    silence_pockets: list[Any] | tuple[Any, ...] | None = None,
    cinema_look_profile: str = "none",
    anamorphic_scope_bars: bool = False,
    use_cinema_audio_bus: bool = False,
    netflix_subtitles: bool = True,
    strict_lipsync_jcut: bool = False,
    auto_color_match_shots: bool = False,
    max_luma_shift_pct: float = 0.15,
    max_chroma_shift_pct: float = 0.08,
    prefer_repaired_clips: bool = True,
    repaired_clips_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Phase 5 & 8: Render master video strictly from a validated, signed EditDecisionList.

    - Never uses a global FFmpeg `-t` cutoff to hide planning defects.
    - Never permits destructive `dynaudnorm` pumping on full-program masters.
    - Trims each clip strictly to its EDL `[source_in_frame, source_out_frame)`.
    - Applies gentle cut-edge audio fades (`cut_fade_ms`) to prevent hard noise jumps at cuts.
    - Derives music track duration strictly from `edl.total_duration_frames`.
    - Mixes ducked music under dialogue (single-stage FFmpeg or Hollywood pedalboard bus),
      applies measured two-pass EBU R128 / ITU-R BS.1770-4 loudness normalization,
      and generates Netflix-compliant aligned subtitles from the EDL subtitle track.
    """
    from .artifact_registry import compute_sha256, inspect_media_file
    from .edl_engine import generate_subtitles_from_edl, validate_subtitles_against_edl
    from .production_contract import frames_to_seconds

    if not edl.verify_signature():
        raise QCGateError("Cannot render from unsigned or tampered EDL (invalid edl_signature).")
    if edl.feasibility is None or (edl.feasibility.status != "PASS" and not allow_review_override):
        st = edl.feasibility.status if edl.feasibility else "UNKNOWN"
        raise QCGateError(
            f"EDL feasibility status is '{st}'; rendering blocked until timeline fits contract or receives director review."
        )

    pic_track = edl.tracks.get("picture")
    if not pic_track or not pic_track.items:
        raise QCGateError("EDL picture track is empty.")

    ff = find_ffmpeg()
    out_mp4 = Path(out_path)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_root = Path(work_dir) if work_dir else (out_mp4.parent / f"._edl_work_{out_mp4.stem}")
    tmp_root.mkdir(parents=True, exist_ok=True)

    w = int(contract.resolution.width)
    h = int(contract.resolution.height)
    fps_num = int(edl.fps_num)
    fps_den = int(edl.fps_den)
    fps_str = f"{fps_num}/{fps_den}"
    sr = int(contract.audio_delivery_spec.sample_rate)
    ch = int(contract.audio_delivery_spec.channels)

    seg_paths: list[Path] = []
    seg_records: list[tuple[Path, Path, Path | None]] = []
    dialogue_windows_sec: list[tuple[float, float]] = []
    repaired_clips_applied: list[dict[str, str]] = []
    silent_audio_synthesized_shots: list[str] = []

    dlg_track = edl.tracks.get("dialogue")
    dlg_by_shot = {it.shot_id: it for it in (dlg_track.items if dlg_track else [])}

    for idx, item in enumerate(pic_track.items):
        raw_src = Path(item.source_path)
        src = raw_src
        if prefer_repaired_clips:
            rep_cand = _resolve_repaired_clip_override(
                item.shot_id,
                raw_src,
                repaired_clips_dir=repaired_clips_dir,
                out_mp4=out_mp4,
            )
            if rep_cand is not None:
                src = rep_cand
                repaired_clips_applied.append(
                    {"shot_id": item.shot_id, "raw_path": str(raw_src), "repaired_path": str(rep_cand)}
                )
        if not src.is_file():
            raise QCGateError(f"EDL source asset missing on disk for shot '{item.shot_id}': {src}")

        dlg_item = dlg_by_shot.get(item.shot_id)
        ext_audio_path: Path | None = None
        if dlg_item and dlg_item.metadata.get("external_audio_overlay") and dlg_item.source_path:
            cand_ext = Path(dlg_item.source_path)
            if cand_ext.is_file():
                ext_audio_path = cand_ext

        seg_out = tmp_root / f"edl_seg_{idx:03d}_{item.shot_id}.mp4"
        in_sec = frames_to_seconds(item.source_in_frame, fps_num, fps_den)
        dur_sec = frames_to_seconds(item.timeline_duration_frames, fps_num, fps_den)
        out_sec = in_sec + dur_sec

        # Normalize to exact CFR target FPS BEFORE frame-index trim so 25/30fps or VFR clips never drift A/V!
        vf_parts = [
            f"fps={fps_str}",
            f"trim=start_frame={item.source_in_frame}:end_frame={item.source_out_frame}",
            "setpts=PTS-STARTPTS",
            f"scale={w}:{h}:force_original_aspect_ratio=increase",
            f"crop={w}:{h}",
            "format=yuv420p",
            "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
        ]
        # P5.5 F-C7: Honor all 7 P5 Katz editorial transitions cleanly in FFmpeg segment rendering
        if item.transition_in.kind == "dip_to_black" and item.transition_in.duration_frames > 0:
            fade_in_dur = min(dur_sec * 0.45, frames_to_seconds(item.transition_in.duration_frames, fps_num, fps_den))
            vf_parts.append(f"fade=t=in:st=0:d={fade_in_dur:.6f}")
        elif item.transition_in.kind in {"dissolve", "match_dissolve", "soft_cut", "action_wipe"} and item.transition_in.duration_frames > 0:
            cap_in = 0.25 if item.transition_in.kind == "action_wipe" else (0.35 if item.transition_in.kind == "soft_cut" else 0.55)
            fade_in_dur = min(cap_in, dur_sec * 0.25, frames_to_seconds(item.transition_in.duration_frames, fps_num, fps_den))
            if fade_in_dur > 0.01:
                vf_parts.append(f"fade=t=in:st=0:d={fade_in_dur:.6f}")
        if item.transition_out.kind in {"fade_out", "dip_to_black"} and item.transition_out.duration_frames > 0:
            fade_dur = min(dur_sec * 0.45, frames_to_seconds(item.transition_out.duration_frames, fps_num, fps_den))
            fade_st = max(0.0, dur_sec - fade_dur)
            vf_parts.append(f"fade=t=out:st={fade_st:.6f}:d={fade_dur:.6f}")
        elif item.transition_out.kind in {"soft_cut", "dissolve", "match_dissolve", "action_wipe"} and item.transition_out.duration_frames > 0:
            cap_out = 0.25 if item.transition_out.kind == "action_wipe" else (0.42 if item.transition_out.kind == "soft_cut" else 0.60)
            soft_dur = min(cap_out, dur_sec * 0.25, frames_to_seconds(item.transition_out.duration_frames, fps_num, fps_den))
            fade_st = max(0.0, dur_sec - soft_dur)
            if soft_dur > 0.01:
                vf_parts.append(f"fade=t=out:st={fade_st:.6f}:d={soft_dur:.6f}")
        # Note: overlap_action, graphic_match, and spatial_match are frame-accurate cut-on-action / visual-match
        # transitions preserved cleanly at exact EDL trim boundaries without darkening fade artifacts.

        ch_layout = "stereo" if ch == 2 else "mono"
        src_has_audio = True if ext_audio_path is not None else _media_has_audio_stream(src, ff)
        if ext_audio_path is not None:
            # Auto-align full-clip external dialogue WAVs (e.g., 04_audio/ Demucs/Seed-VC) to [in_sec, out_sec]
            # while still supporting pre-trimmed VO/TTS WAVs starting at 0.0s!
            ext_dur_s = _probe_audio_duration_sec(ext_audio_path)
            if item.source_in_frame > 0 and ext_dur_s >= (out_sec - 0.12):
                a_start_s, a_end_s = in_sec, out_sec
            else:
                a_start_s, a_end_s = 0.0, dur_sec
            af_parts = [
                f"atrim=start={a_start_s:.6f}:end={a_end_s:.6f}",
                "asetpts=PTS-STARTPTS",
                f"aresample={sr}",
                f"aformat=sample_rates={sr}:channel_layouts={ch_layout}",
                f"apad=whole_dur={dur_sec:.6f}",
            ]
        elif not src_has_audio:
            silent_audio_synthesized_shots.append(item.shot_id)
            af_parts = [
                f"atrim=start=0:end={dur_sec:.6f}",
                "asetpts=PTS-STARTPTS",
                f"aresample={sr}",
                f"aformat=sample_rates={sr}:channel_layouts={ch_layout}",
            ]
        else:
            af_parts = [
                f"atrim=start={in_sec:.6f}:end={out_sec:.6f}",
                "asetpts=PTS-STARTPTS",
                f"aresample={sr}",
                f"aformat=sample_rates={sr}:channel_layouts={ch_layout}",
                f"apad=whole_dur={dur_sec:.6f}",
            ]
        if item.transition_out.kind == "fade_out" and item.transition_out.duration_frames > 0:
            fade_dur = frames_to_seconds(item.transition_out.duration_frames, fps_num, fps_den)
            fade_st = max(0.0, dur_sec - fade_dur)
            af_parts.append(f"afade=t=out:st={fade_st:.6f}:d={fade_dur:.6f}")
        elif cut_fade_ms and float(cut_fade_ms) > 0.0 and dur_sec > 0.12:
            edge_s = min(float(cut_fade_ms) / 1000.0, dur_sec * 0.25)
            af_parts.append(f"afade=t=in:st=0:d={edge_s:.6f}")
            af_parts.append(f"afade=t=out:st={max(0.0, dur_sec - edge_s):.6f}:d={edge_s:.6f}")

        seg_af = ",".join(af_parts)
        assert_clean_master_audio_filtergraph(seg_af)

        if ext_audio_path is not None:
            cmd_seg = [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src),
                "-i",
                str(ext_audio_path),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-vf",
                ",".join(vf_parts),
                "-af",
                seg_af,
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "12",
                "-pix_fmt",
                "yuv420p",
                *BT709_VUI_ARGS,
                "-r",
                fps_str,
                "-c:a",
                "pcm_s16le",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                str(seg_out),
            ]
        elif not src_has_audio:
            cmd_seg = [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src),
                "-f",
                "lavfi",
                "-t",
                f"{dur_sec + 0.25:.6f}",
                "-i",
                f"anullsrc=r={sr}:cl={ch_layout}",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-vf",
                ",".join(vf_parts),
                "-af",
                seg_af,
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "12",
                "-pix_fmt",
                "yuv420p",
                *BT709_VUI_ARGS,
                "-r",
                fps_str,
                "-c:a",
                "pcm_s16le",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                str(seg_out),
            ]
        else:
            cmd_seg = [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src),
                "-vf",
                ",".join(vf_parts),
                "-af",
                seg_af,
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "12",
                "-pix_fmt",
                "yuv420p",
                *BT709_VUI_ARGS,
                "-r",
                fps_str,
                "-c:a",
                "pcm_s16le",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                str(seg_out),
            ]
        _run_ffmpeg(cmd_seg)
        seg_paths.append(seg_out)
        seg_records.append((seg_out, src, ext_audio_path))

        if item.dialogue_line_ids:
            tl_s = frames_to_seconds(item.timeline_start_frame, fps_num, fps_den)
            tl_e = frames_to_seconds(item.timeline_end_frame, fps_num, fps_den)
            dialogue_windows_sec.append((tl_s, tl_e))

    # Optional Wave 6A per-shot CIE L*a*b* exposure & white-balance normalization per scene anchor
    color_match_report: dict[str, Any] = {
        "enabled": bool(auto_color_match_shots),
        "shots_matched": 0,
        "shots": [],
    }
    if auto_color_match_shots and len(seg_paths) >= 1:
        shot_scene_lookup = {
            str(getattr(sh, "shot_id", "")): str(getattr(sh, "scene_id", ""))
            for sh in (getattr(contract, "shots", []) or [])
        }
        # Choose non-insert scene color anchor (avoid locking whole scene onto a dark/insert opening shot!)
        scene_groups: dict[str, list[int]] = {}
        for idx, item in enumerate(pic_track.items):
            sc_id = str(
                item.visual_continuity_constraints.get("scene_id")
                or item.metadata.get("scene_id")
                or shot_scene_lookup.get(item.shot_id)
                or (item.shot_id.split("_")[0] if "_" in item.shot_id else "SC01")
            )
            scene_groups.setdefault(sc_id, []).append(idx)

        scene_anchors: dict[str, Path] = {}
        scene_anchor_idx: dict[str, int] = {}
        for sc_id, idxs in scene_groups.items():
            best_idx = idxs[0]
            for cand_i in idxs:
                it_c = pic_track.items[cand_i]
                fr_c = str(it_c.visual_continuity_constraints.get("framing") or it_c.metadata.get("shot_size") or "").lower()
                if fr_c not in {"insert", "extreme_close_up"}:
                    best_idx = cand_i
                    break
            scene_anchors[sc_id] = seg_paths[best_idx]
            scene_anchor_idx[sc_id] = best_idx

        for idx, item in enumerate(pic_track.items):
            sc_id = str(
                item.visual_continuity_constraints.get("scene_id")
                or item.metadata.get("scene_id")
                or shot_scene_lookup.get(item.shot_id)
                or (item.shot_id.split("_")[0] if "_" in item.shot_id else "SC01")
            )
            explicit_ref_str = str(item.metadata.get("color_reference_path") or "").strip()
            explicit_ref = Path(explicit_ref_str) if explicit_ref_str else None
            if explicit_ref is not None and explicit_ref.is_file():
                ref_anchor = explicit_ref
            elif idx == scene_anchor_idx.get(sc_id):
                continue
            else:
                ref_anchor = scene_anchors[sc_id]

            matched_seg = tmp_root / f"edl_seg_{idx:03d}_{item.shot_id}_colormatched.mp4"
            cm_res = match_shot_color_and_exposure_to_reference(
                seg_paths[idx],
                ref_anchor,
                matched_seg,
                max_luma_shift_pct=float(max_luma_shift_pct),
                max_chroma_shift_pct=float(max_chroma_shift_pct),
                crf=12,
                ffmpeg_bin=ff,
            )
            seg_paths[idx] = matched_seg
            seg_records[idx] = (matched_seg, seg_records[idx][1], seg_records[idx][2])
            color_match_report["shots_matched"] = int(color_match_report["shots_matched"]) + 1
            color_match_report["shots"].append(
                {
                    "shot_id": item.shot_id,
                    "scene_id": sc_id,
                    "reference": str(ref_anchor),
                    "luma_delta_before": cm_res["luma_delta_before"],
                    "luma_delta_after": cm_res["luma_delta_after"],
                    "chroma_delta_before": cm_res["chroma_delta_before"],
                    "chroma_delta_after": cm_res["chroma_delta_after"],
                    "applied_shifts": cm_res["applied_shifts"],
                }
            )

    # Concatenate video & dialogue audio cleanly using concat filter (frame-exact, zero drift)
    concat_video = tmp_root / "edl_video_concat.mp4"
    concat_dlg_wav = tmp_root / "edl_dialogue_concat.wav"

    has_jl_cuts = any(
        (it.transition_in.kind == "j_cut" and int(it.transition_in.audio_offset_frames) < 0)
        or (it.transition_out.kind == "l_cut" and int(it.transition_out.audio_offset_frames) > 0)
        for it in pic_track.items
    )

    inputs_args: list[str] = []
    v_labels = []
    a_labels = []
    for idx, sp in enumerate(seg_paths):
        inputs_args.extend(["-i", str(sp)])
        v_labels.append(f"[{idx}:v:0]")
        a_labels.append(f"[{idx}:a:0]")

    n_seg = len(seg_paths)
    edl_clamped_cnt = sum(1 for it in pic_track.items if it.metadata.get("j_cut_clamped_to_handle"))
    jl_cut_report: dict[str, Any] = {
        "j_cut_bridges": 0,
        "l_cut_bridges": 0,
        "total_jl_bridges": 0,
        "strict_lipsync_jcut": bool(strict_lipsync_jcut or edl_clamped_cnt > 0),
        "j_cut_clamped_to_handle": edl_clamped_cnt > 0,
        "clamped_j_cut_count": edl_clamped_cnt,
        "lip_sync_drift_ms": 0.0,
        "reversed_audio_used": False,
        "bridges": [],
    }
    _CHUNK_MAX = 36

    def _concat_video_only_safe(paths: list[Path], dst_mp4: Path) -> None:
        if len(paths) <= _CHUNK_MAX:
            in_a: list[str] = []
            v_l: list[str] = []
            for idx_c, sp_c in enumerate(paths):
                in_a.extend(["-i", str(sp_c)])
                v_l.append(f"[{idx_c}:v:0]")
            fc_v = (
                f"{''.join(v_l)}concat=n={len(paths)}:v=1:a=0,"
                "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709[vout]"
            )
            _run_ffmpeg(
                [
                    ff, "-y", "-hide_banner", "-loglevel", "error",
                    *in_a, "-filter_complex", fc_v, "-map", "[vout]",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p",
                    *BT709_VUI_ARGS, "-r", fps_str, str(dst_mp4),
                ]
            )
            return

        # Long-form chunked concat (>36 segments) prevents Windows 32KB argv overflow & decoder OOM
        chunk_mp4s: list[Path] = []
        for ci, start_i in enumerate(range(0, len(paths), _CHUNK_MAX)):
            sub = paths[start_i : start_i + _CHUNK_MAX]
            ch_mp4 = tmp_root / f"edl_vchunk_{ci:03d}.mp4"
            in_a = []
            v_l = []
            for idx_c, sp_c in enumerate(sub):
                in_a.extend(["-i", str(sp_c)])
                v_l.append(f"[{idx_c}:v:0]")
            fc_v = (
                f"{''.join(v_l)}concat=n={len(sub)}:v=1:a=0,"
                "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709[vout]"
            )
            _run_ffmpeg(
                [
                    ff, "-y", "-hide_banner", "-loglevel", "error",
                    *in_a, "-filter_complex", fc_v, "-map", "[vout]",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p",
                    *BT709_VUI_ARGS, "-r", fps_str, "-video_track_timescale", "24000", str(ch_mp4),
                ]
            )
            chunk_mp4s.append(ch_mp4)
        lst_file = tmp_root / "edl_vchunks_concat.txt"
        lst_file.write_text(
            "\n".join(f"file '{str(p.resolve()).replace(chr(92), '/')}'" for p in chunk_mp4s) + "\n",
            encoding="utf-8",
        )
        _run_ffmpeg(
            [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(lst_file),
                "-c:v", "copy", str(dst_mp4),
            ]
        )

    if has_jl_cuts:
        # Picture track stays 100% frame-exact; dialogue audio honors J-cut/L-cut overlaps via sample-accurate overlap-add
        _concat_video_only_safe(seg_paths, concat_video)
        jl_cut_report = _build_jl_cut_dialogue_bus(
            list(pic_track.items),
            seg_records,
            concat_dlg_wav,
            fps_num=fps_num,
            fps_den=fps_den,
            sample_rate=sr,
            channels=ch,
            total_frames=edl.total_duration_frames,
            cut_fade_ms=float(cut_fade_ms),
            ffmpeg_bin=ff,
            tmp_root=tmp_root,
            strict_lipsync_jcut=bool(strict_lipsync_jcut),
        )
    elif n_seg > _CHUNK_MAX:
        _concat_video_only_safe(seg_paths, concat_video)
        chunk_wavs: list[Path] = []
        for ci, start_i in enumerate(range(0, n_seg, _CHUNK_MAX)):
            sub = seg_paths[start_i : start_i + _CHUNK_MAX]
            ch_wav = tmp_root / f"edl_achunk_{ci:03d}.wav"
            in_a = []
            a_l = []
            for idx_c, sp_c in enumerate(sub):
                in_a.extend(["-i", str(sp_c)])
                a_l.append(f"[{idx_c}:a:0]")
            _run_ffmpeg(
                [
                    ff, "-y", "-hide_banner", "-loglevel", "error",
                    *in_a, "-filter_complex", f"{''.join(a_l)}concat=n={len(sub)}:v=0:a=1[aout]",
                    "-map", "[aout]", "-c:a", "pcm_s16le", "-ar", str(sr), "-ac", str(ch), str(ch_wav),
                ]
            )
            chunk_wavs.append(ch_wav)
        in_a = []
        a_l = []
        for idx_c, cw in enumerate(chunk_wavs):
            in_a.extend(["-i", str(cw)])
            a_l.append(f"[{idx_c}:a:0]")
        _run_ffmpeg(
            [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                *in_a, "-filter_complex", f"{''.join(a_l)}concat=n={len(chunk_wavs)}:v=0:a=1[aout]",
                "-map", "[aout]", "-c:a", "pcm_s16le", "-ar", str(sr), "-ac", str(ch), str(concat_dlg_wav),
            ]
        )
    else:
        fc_cat = (
            f"{''.join(v_labels)}concat=n={n_seg}:v=1:a=0,"
            "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709[vout];"
            f"{''.join(a_labels)}concat=n={n_seg}:v=0:a=1[aout]"
        )
        _run_ffmpeg(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                *inputs_args,
                "-filter_complex",
                fc_cat,
                "-map",
                "[vout]",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "12",
                "-pix_fmt",
                "yuv420p",
                *BT709_VUI_ARGS,
                "-r",
                fps_str,
                str(concat_video),
                "-map",
                "[aout]",
                "-c:a",
                "pcm_s16le",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                str(concat_dlg_wav),
            ]
        )

    # Phase 8 Audio Pipeline: Music duration strictly follows final approved EDL!
    edl_dur_sec = edl.total_duration_sec
    mus_track = edl.tracks.get("music")
    bgm_wav_path: Path | None = None
    soundtrack_mixed = False

    resolved_silence_pockets: list[Any] = list(silence_pockets or [])
    if not resolved_silence_pockets and mus_track and mus_track.items:
        edl_pockets = mus_track.items[0].metadata.get("intentional_silence_pockets")
        if isinstance(edl_pockets, list):
            resolved_silence_pockets = list(edl_pockets)

    if mus_track and mus_track.items:
        explicit_mus = Path(mus_track.items[0].source_path) if mus_track.items[0].source_path else None
        if explicit_mus and explicit_mus.is_file():
            bgm_wav_path = explicit_mus
        else:
            bgm_wav_path = tmp_root / "edl_aligned_bgm.wav"
            compose_bgm_wav(
                bgm_wav_path,
                duration_sec=edl_dur_sec,
                mood=bgm_mood,
                sample_rate=sr,
                dialogue_windows=dialogue_windows_sec or None,
            )

    # Mix dialogue (primary) + ducked music bed (secondary) + living foley + continuous room tone
    target_i = float(contract.audio_delivery_spec.target_lufs)
    target_tp = float(contract.audio_delivery_spec.max_true_peak_dbtp)
    target_lra = float(min(11.0, contract.audio_delivery_spec.max_lra_lu))
    norm_wav = tmp_root / "edl_loudnorm.wav"
    cinema_audio_report: dict[str, Any] | None = None

    if use_cinema_audio_bus:
        from .hollywood_audio import mix_cinema_audio_pedalboard

        rt_path: Path | None = Path(room_tone_wav) if room_tone_wav else None
        auto_rt_generated = False
        if rt_path is None or not rt_path.is_file():
            rt_path = _generate_continuous_room_tone_wav(
                tmp_root / "continuous_room_tone.wav",
                edl_dur_sec,
                sample_rate=sr,
                channels=ch,
                level_dbfs=-48.0,
            )
            auto_rt_generated = True
        soundtrack_mixed = bool(bgm_wav_path and bgm_wav_path.is_file())
        resolved_bgm_base_db = (
            float(bgm_base_gain_db)
            if bgm_base_gain_db is not None
            else float(contract.audio_delivery_spec.music_base_db)
        )
        # Prevent double-attenuation of -48 dBFS room tone (was -48 + -10 = -58 dBFS); auto-calibrate raw external beds!
        resolved_rt_target = (
            room_tone_target_dbfs
            if room_tone_target_dbfs is not None
            else (None if auto_rt_generated else -48.0)
        )
        resolved_rt_gain_db = 0.0 if (auto_rt_generated or resolved_rt_target is not None) else -10.0
        cinema_audio_report = mix_cinema_audio_pedalboard(
            dialogue_wav=concat_dlg_wav,
            out_wav=norm_wav,
            bgm_wav=bgm_wav_path if soundtrack_mixed else None,
            foley_tracks=foley_tracks or None,
            room_tone_wav=rt_path,
            dialogue_windows=dialogue_windows_sec or None,
            silence_pockets=resolved_silence_pockets or None,
            target_lufs=target_i,
            max_true_peak_dbtp=target_tp,
            duck_db=float(bgm_duck_db),
            duck_smooth_sec=float(duck_smooth_sec),
            spectral_ducking=bool(spectral_ducking),
            bgm_base_gain_db=resolved_bgm_base_db,
            room_tone_gain_db=resolved_rt_gain_db,
            room_tone_target_dbfs=resolved_rt_target,
            sample_rate=sr,
        )
    else:
        mixed_wav = tmp_root / "edl_mixed.wav"
        eff_bgm_gain = 0.14 if bgm_mix_gain is None else max(0.0, float(bgm_mix_gain))
        if bgm_wav_path and bgm_wav_path.is_file():
            soundtrack_mixed = True
            mix_fc = (
                f"[1:a]aresample={sr},aformat=sample_rates={sr}:channel_layouts={'stereo' if ch == 2 else 'mono'},"
                f"atrim=start=0:end={edl_dur_sec:.6f},asetpts=PTS-STARTPTS,volume={eff_bgm_gain:.4f}[mus];"
                f"[0:a][mus]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]"
            )
            assert_clean_master_audio_filtergraph(mix_fc)
            _run_ffmpeg(
                [
                    ff,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(concat_dlg_wav),
                    "-i",
                    str(bgm_wav_path),
                    "-filter_complex",
                    mix_fc,
                    "-map",
                    "[mix]",
                    "-c:a",
                    "pcm_s16le",
                    "-ar",
                    str(sr),
                    "-ac",
                    str(ch),
                    str(mixed_wav),
                ]
            )
        else:
            mixed_wav = concat_dlg_wav

        # Measured Two-Pass EBU R128 Loudnorm targeting contract.audio_delivery_spec
        # Leave 0.55 dB pre-AAC true-peak headroom so lossy AAC muxing stays <= target_tp (-1.50 dBTP)!
        pre_aac_tp = min(target_tp, target_tp - 0.55)
        _, ln_stderr = _run_ffmpeg_capture(
            [
                ff,
                "-hide_banner",
                "-i",
                str(mixed_wav),
                "-af",
                f"loudnorm=I={target_i:.1f}:TP={pre_aac_tp:.2f}:LRA={target_lra:.1f}:print_format=json",
                "-f",
                "null",
                "-",
            ]
        )
        def _valid_ln_stats(m: dict[str, Any] | None) -> bool:
            if not m or not all(k in m for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")):
                return False
            try:
                ii = float(m["input_i"])
                itp = float(m["input_tp"])
                ith = float(m["input_thresh"])
                tof = float(m["target_offset"])
                return (
                    math.isfinite(ii)
                    and -95.0 <= ii <= 0.0
                    and math.isfinite(itp)
                    and math.isfinite(ith)
                    and math.isfinite(tof)
                )
            except (TypeError, ValueError):
                return False

        measured = _extract_loudnorm_json(ln_stderr)
        if _valid_ln_stats(measured):
            ln_filter = (
                f"loudnorm=I={target_i:.1f}:TP={pre_aac_tp:.2f}:LRA={target_lra:.1f}:"
                f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
                f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
                f"offset={measured['target_offset']}:linear=true:print_format=summary,"
                f"atrim=start=0:end={edl_dur_sec:.6f},asetpts=PTS-STARTPTS"
            )
        else:
            ln_filter = f"atrim=start=0:end={edl_dur_sec:.6f},asetpts=PTS-STARTPTS"
        assert_clean_master_audio_filtergraph(ln_filter)

        _run_ffmpeg(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(mixed_wav),
                "-af",
                ln_filter,
                "-c:a",
                "pcm_s16le",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                str(norm_wav),
            ]
        )

    # Final Mux: Video (frame-exact, with optional 35mm Cinema Look Finishing) + Normalized Audio (AAC 48kHz stereo 256k)
    look_fc, look_meta = build_cinema_look_filtercomplex(
        cinema_look_profile,
        input_label="0:v:0",
        output_label="vlook",
        width=w,
        height=h,
        anamorphic_scope_bars=bool(anamorphic_scope_bars),
    )
    if look_fc:
        _run_ffmpeg(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(concat_video),
                "-i",
                str(norm_wav),
                "-filter_complex",
                look_fc,
                "-map",
                "[vlook]",
                "-map",
                "1:a:0",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "16",
                "-pix_fmt",
                "yuv420p",
                *BT709_VUI_ARGS,
                "-r",
                fps_str,
                "-c:a",
                "aac",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                "-b:a",
                "256k",
                "-movflags",
                "+faststart",
                str(out_mp4),
            ]
        )
    else:
        _run_ffmpeg(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(concat_video),
                "-i",
                str(norm_wav),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                *BT709_VUI_ARGS,
                "-c:a",
                "aac",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                "-b:a",
                "256k",
                "-movflags",
                "+faststart",
                str(out_mp4),
            ]
        )

    # Generate & validate aligned subtitles directly from EDL (Netflix timed-text by default)
    resolved_srt: Path | None = None
    sub_val: dict[str, Any] = {}
    if srt_path is not None:
        resolved_srt = generate_subtitles_from_edl(
            edl,
            contract,
            srt_path,
            netflix_mode=bool(netflix_subtitles),
        )
        sub_val = validate_subtitles_against_edl(
            resolved_srt,
            edl,
            contract,
            strict_netflix=bool(netflix_subtitles),
            min_cue_duration_sec=float(getattr(contract.qa_policy, "min_subtitle_duration_sec", 1.2)),
            max_cps_limit=float(getattr(contract.qa_policy, "max_subtitle_cps", 20.0)),
        )

    probe = inspect_media_file(out_mp4, fps_num=fps_num, fps_den=fps_den, ffmpeg_bin=ff)
    master_sha = compute_sha256(out_mp4)
    result = {
        "master_path": str(out_mp4),
        "master_sha256": master_sha,
        "srt_path": str(resolved_srt) if resolved_srt else "",
        "subtitle_validation": sub_val,
        "edl_signature": edl.edl_signature,
        "contract_hash": contract.contract_hash(),
        "edl_total_frames": edl.total_duration_frames,
        "edl_total_sec": round(edl_dur_sec, 6),
        "soundtrack_mixed": soundtrack_mixed,
        "bgm_path": str(bgm_wav_path) if bgm_wav_path else "",
        "use_cinema_audio_bus": bool(use_cinema_audio_bus),
        "cinema_audio_report": cinema_audio_report,
        "jl_cut_report": jl_cut_report,
        "jl_cut_bridges_applied": int(jl_cut_report.get("total_jl_bridges", 0)),
        "foley_tracks_count": int(cinema_audio_report.get("foley_count", 0)) if cinema_audio_report else 0,
        "intentional_silence_pockets": [
            (
                {"start_sec": float(p[0]), "end_sec": float(p[1])}
                if isinstance(p, (tuple, list)) and len(p) >= 2
                else dict(p)
            )
            for p in resolved_silence_pockets
            if (isinstance(p, (tuple, list)) and len(p) >= 2) or isinstance(p, dict)
        ],
        "cut_fade_ms": float(cut_fade_ms),
        "netflix_subtitles": bool(netflix_subtitles),
        "cinema_look_profile": str(look_meta.get("profile", "none")),
        "cinema_look_report": look_meta,
        "anamorphic_scope_bars": bool(look_meta.get("anamorphic_scope_bars", False)),
        "auto_color_match_shots": bool(auto_color_match_shots),
        "color_match_report": color_match_report,
        "repaired_clips_applied": repaired_clips_applied,
        "repaired_clips_count": len(repaired_clips_applied),
        "silent_audio_synthesized_shots": silent_audio_synthesized_shots,
        "bt709_tagged": True,
        "probe": probe,
    }
    if manifest_out_path:
        _atomic_write_json(manifest_out_path, result)
    return result


def assemble_unified_cinema_master(
    edl: Any,
    contract: Any,
    out_path: Path | str,
    *,
    srt_path: Path | str | None = None,
    bgm_mood: str = "dramatic",
    bgm_duck_db: float = -5.5,
    bgm_base_gain_db: float | None = None,
    duck_smooth_sec: float = 0.85,
    spectral_ducking: bool = True,
    room_tone_wav: Path | str | None = None,
    room_tone_target_dbfs: float | None = None,
    foley_tracks: list[Any] | tuple[Any, ...] | None = None,
    silence_pockets: list[Any] | tuple[Any, ...] | None = None,
    cinema_look_profile: str = "none",
    anamorphic_scope_bars: bool = False,
    work_dir: Path | str | None = None,
    manifest_out_path: Path | str | None = None,
    allow_review_override: bool = False,
    strict_lipsync_jcut: bool = False,
    auto_color_match_shots: bool = False,
    prefer_repaired_clips: bool = True,
    repaired_clips_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Canonical single-entry cinema master renderer (replaces ad-hoc per-film master scripts).

    Enforces:
    - 30ms cut-edge audio fades across every EDL shot boundary + real J-cut/L-cut overlap-add when declared
    - Continuous room-tone bed + living foley bus + intentional dramatic silence pockets + single-stage BGM spectral ducking
    - Automatic `03_repaired_clips/<shot_id>.mp4` override (`prefer_repaired_clips=True`) without breaking EDL signatures
    - CFR FPS normalization before frame trim + automatic silent audio synthesis for audio-less clips
    - Optional per-shot CIE L*a*b* auto color/exposure normalization (`auto_color_match_shots`)
    - Optional 35mm Cinema Look Finishing (`kodak_2383_prestige`, `fincher_amber_slate`, `a24_natural_35mm`, `noir_cool_gold`) + `2.39:1` scope matte
    - Broadcast BT.709 VUI metadata (`-color_range tv -colorspace bt709 -color_primaries bt709 -color_trc bt709`)
    - Zero `dynaudnorm` pumping
    - ITU-R BS.1770-4 loudness (-16 LUFS, <= -1.5 dBTP)
    - Netflix-compliant timed-text `.srt` (no redundant speaker prefixes, <=42 chars/line, <=20 CPS)
    """
    return assemble_from_edl(
        edl=edl,
        contract=contract,
        out_path=out_path,
        srt_path=srt_path,
        bgm_mood=bgm_mood,
        bgm_duck_db=bgm_duck_db,
        bgm_base_gain_db=bgm_base_gain_db,
        duck_smooth_sec=duck_smooth_sec,
        spectral_ducking=spectral_ducking,
        work_dir=work_dir,
        manifest_out_path=manifest_out_path,
        allow_review_override=allow_review_override,
        cut_fade_ms=30.0,
        room_tone_wav=room_tone_wav,
        room_tone_target_dbfs=room_tone_target_dbfs,
        foley_tracks=foley_tracks,
        silence_pockets=silence_pockets,
        cinema_look_profile=cinema_look_profile,
        anamorphic_scope_bars=anamorphic_scope_bars,
        use_cinema_audio_bus=True,
        netflix_subtitles=True,
        strict_lipsync_jcut=strict_lipsync_jcut,
        auto_color_match_shots=auto_color_match_shots,
        prefer_repaired_clips=prefer_repaired_clips,
        repaired_clips_dir=repaired_clips_dir,
    )


