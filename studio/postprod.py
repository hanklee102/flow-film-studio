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
