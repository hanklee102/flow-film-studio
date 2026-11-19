"""Generic Cinema Screen-Insert Renderer (Phone Notifications, SMS, System Alerts & Time Cards).

Renders crisp, 100%-accurate Vietnamese UI insert clips (.mp4, 24fps) via Pillow + FFmpeg
so AI video generators are never forced to hallucinate legible text/numbers on screens.
Designed to be cut cleanly before/between AI actor shots (Insert <-> Reaction rhythm).
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import textwrap
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .postprod import _popen_kwargs, find_ffmpeg, probe_video_encoder


def _load_vi_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Locate a Unicode Vietnamese-capable TrueType font on Windows/Linux/macOS."""
    candidates = (
        [
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/tahomabd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/tahoma.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _draw_rounded_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    radius: int,
    fill: tuple[int, int, int, int] | None = None,
    outline: tuple[int, int, int, int] | None = None,
    width: int = 2,
) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def render_screen_insert_png(
    out_png: Path | str,
    *,
    kind: str = "phone_notification",
    title: str = "",
    body: str = "",
    time_label: str = "02:00",
    accent: str = "emerald",
    size: tuple[int, int] = (1920, 1080),
) -> Path:
    """Render a cinematic dark-room smartphone/HUD insert frame with crisp Vietnamese text."""
    w, h = size
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    # Palette selection
    acc_key = str(accent or "emerald").strip().lower()
    if acc_key in ("red", "crimson", "danger", "alert"):
        accent_rgb = (239, 68, 68)
        glow_rgba = (239, 68, 68, 55)
        bg_top = (18, 6, 8)
    elif acc_key in ("gold", "amber", "warning"):
        accent_rgb = (245, 158, 11)
        glow_rgba = (245, 158, 11, 50)
        bg_top = (16, 12, 6)
    else:
        accent_rgb = (20, 184, 166)  # Thanh Trúc Kiếm Quang #14B8A6
        glow_rgba = (16, 185, 129, 50)
        bg_top = (5, 14, 11)  # Huyền Lục #050E0B

    # Dark moody ambient room background with subtle radial glow
    img = Image.new("RGBA", (w, h), (*bg_top, 255))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy = w // 2, h // 2
    rad = int(min(w, h) * 0.42)
    gd.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=glow_rgba)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=int(min(w, h) * 0.08)))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)

    k = str(kind or "phone_notification").strip().lower()

    if k == "title_card":
        f_title = _load_vi_font(max(34, int(h * 0.052)), bold=True)
        f_body = _load_vi_font(max(24, int(h * 0.032)), bold=False)
        t_lines = textwrap.wrap(str(title or "").strip(), width=34)
        b_lines = textwrap.wrap(str(body or "").strip(), width=48)
        y = int(h * 0.40)
        for ln in t_lines:
            bbox = draw.textbbox((0, 0), ln, font=f_title)
            tw = bbox[2] - bbox[0]
            draw.text(((w - tw) // 2, y), ln, font=f_title, fill=(244, 250, 247, 255))
            y += int(h * 0.07)
        if b_lines:
            y += int(h * 0.02)
            draw.line((cx - 120, y - 12, cx + 120, y - 12), fill=(*accent_rgb, 200), width=3)
            for ln in b_lines:
                bbox = draw.textbbox((0, 0), ln, font=f_body)
                tw = bbox[2] - bbox[0]
                draw.text(((w - tw) // 2, y), ln, font=f_body, fill=(180, 215, 202, 255))
                y += int(h * 0.048)
        img.convert("RGB").save(out_p, format="PNG")
        return out_p

    # Phone bezel centered on screen
    phone_h = int(h * 0.82)
    phone_w = min(int(w * 0.84), int(phone_h * 0.50))
    px1 = (w - phone_w) // 2
    py1 = (h - phone_h) // 2
    px2 = px1 + phone_w
    py2 = py1 + phone_h
    pad = int(phone_w * 0.045)

    # Outer metallic bezel + OLED inner screen
    _draw_rounded_rect(draw, (px1, py1, px2, py2), radius=42, fill=(18, 22, 24, 255), outline=(65, 80, 82, 255), width=4)
    _draw_rounded_rect(
        draw,
        (px1 + pad, py1 + pad, px2 - pad, py2 - pad),
        radius=32,
        fill=(6, 10, 12, 255),
        outline=(*accent_rgb, 90),
        width=2,
    )

    # Dynamic Island / top notch
    notch_w = int(phone_w * 0.28)
    notch_h = max(14, int(phone_h * 0.024))
    _draw_rounded_rect(
        draw,
        (cx - notch_w // 2, py1 + pad + 14, cx + notch_w // 2, py1 + pad + 14 + notch_h),
        radius=notch_h // 2,
        fill=(0, 0, 0, 255),
    )

    # Large lock-screen clock
    f_clock = _load_vi_font(max(44, int(phone_w * 0.19)), bold=True)
    clk_str = str(time_label or "02:00").strip()
    cb = draw.textbbox((0, 0), clk_str, font=f_clock)
    cw = cb[2] - cb[0]
    draw.text((cx - cw // 2, py1 + int(phone_h * 0.11)), clk_str, font=f_clock, fill=(235, 248, 244, 255))

    # Notification / SMS / Alert card inside OLED
    card_x1 = px1 + int(phone_w * 0.09)
    card_x2 = px2 - int(phone_w * 0.09)
    card_y1 = py1 + int(phone_h * 0.34)
    card_y2 = py1 + int(phone_h * 0.74)

    card_fill = (28, 10, 14, 240) if k == "alert" else (12, 28, 24, 238)
    _draw_rounded_rect(
        draw,
        (card_x1, card_y1, card_x2, card_y2),
        radius=22,
        fill=card_fill,
        outline=(*accent_rgb, 220),
        width=3,
    )

    # Header badge inside card
    f_badge = _load_vi_font(max(16, int(phone_w * 0.042)), bold=True)
    f_title = _load_vi_font(max(22, int(phone_w * 0.064)), bold=True)
    f_body = _load_vi_font(max(18, int(phone_w * 0.050)), bold=False)

    badge_map = {
        "phone_notification": "THÔNG BÁO MỚI",
        "sms": "TIN NHẮN ĐẾN",
        "alert": "CẢNH BÁO HỆ THỐNG",
        "call": "CUỘC GỌI ĐẾN",
    }
    badge_txt = badge_map.get(k, "THÔNG BÁO")
    draw.text((card_x1 + 24, card_y1 + 22), badge_txt, font=f_badge, fill=(*accent_rgb, 255))

    # Title text (wrapped)
    ty = card_y1 + int((card_y2 - card_y1) * 0.22)
    for ln in textwrap.wrap(str(title or "").strip(), width=20)[:3]:
        draw.text((card_x1 + 24, ty), ln, font=f_title, fill=(250, 252, 251, 255))
        ty += int(phone_w * 0.085)

    # Body text (wrapped)
    if body:
        ty += 10
        for ln in textwrap.wrap(str(body or "").strip(), width=26)[:4]:
            draw.text((card_x1 + 24, ty), ln, font=f_body, fill=(195, 220, 212, 255))
            ty += int(phone_w * 0.068)

    # Action pill at bottom of card for alert/notification
    if k in ("alert", "phone_notification", "call"):
        btn_h = max(36, int(phone_h * 0.062))
        btn_y2 = card_y2 - 22
        btn_y1 = btn_y2 - btn_h
        _draw_rounded_rect(
            draw,
            (card_x1 + 24, btn_y1, card_x2 - 24, btn_y2),
            radius=btn_h // 2,
            fill=(*accent_rgb, 230),
        )
        btn_label = "XÁC NHẬN" if k == "alert" else ("TRẢ LỜI" if k == "call" else "MỞ NGAY")
        bb = draw.textbbox((0, 0), btn_label, font=f_badge)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        draw.text(
            (cx - bw // 2, btn_y1 + (btn_h - bh) // 2 - 2),
            btn_label,
            font=f_badge,
            fill=(5, 14, 11, 255),
        )

    img.convert("RGB").save(out_p, format="PNG")
    return out_p


def render_screen_insert_clip(
    out_mp4: Path | str,
    spec: dict[str, Any],
    *,
    width: int = 1920,
    height: int = 1080,
    ffmpeg_bin: str | None = None,
) -> Path:
    """Render a crisp 24fps animated screen-insert MP4 (subtle dynamic push-in + clean audio stream)."""
    ff = ffmpeg_bin or find_ffmpeg()
    out_p = Path(out_mp4)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    dur = max(1.5, min(6.0, float(spec.get("duration_sec") or 2.6)))
    frames = max(24, int(round(dur * 24)))

    png_path = out_p.with_suffix(".png")
    render_screen_insert_png(
        png_path,
        kind=str(spec.get("kind") or "phone_notification"),
        title=str(spec.get("title") or spec.get("text") or ""),
        body=str(spec.get("body") or ""),
        time_label=str(spec.get("time_label") or "02:00"),
        accent=str(spec.get("accent") or "emerald"),
        size=(width, height),
    )

    # Subtle cinematic 5% push-in so the insert feels optically alive in the cut
    vf = (
        f"zoompan=z='1+0.05*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={width}x{height}:fps=24,format=yuv420p"
    )
    enc = probe_video_encoder(ff)
    v_args = ["-c:v", "libx264", "-preset", "fast", "-crf", "18"] if enc == "libx264" else ["-c:v", enc, "-b:v", "5M"]

    cmd = [
        ff,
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
        "-i",
        "anullsrc=r=44100:cl=stereo",
        "-t",
        f"{dur:.3f}",
        "-vf",
        vf,
        *v_args,
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "192k",
        "-shortest",
        str(out_p),
    ]
    subprocess.run(cmd, check=True, timeout=60, **_popen_kwargs())
    return out_p
