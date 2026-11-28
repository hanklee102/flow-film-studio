"""Procedural 3D Earth Globe Engine (Natural Earth 50m Vector Boundaries & NumPy Orthographic Projection).

Renders broadcast-quality 3D globe camera animations with zero external network dependencies
and zero AI credit consumption.
"""

from __future__ import annotations

import functools
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import BASE_DIR, DATA_DIR, OUTPUT_DIR
from .postprod import find_ffmpeg

GEO_DATA_PATH = DATA_DIR / "geo" / "countries-50m.json"

PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "hanh_trinh": {
        "space": (5, 14, 11),
        "ocean": (8, 22, 18),
        "graticule": (16, 46, 36),
        "land": (16, 45, 36),
        "land_edge": (20, 80, 60),
        "highlight": (0, 245, 212),
        "highlight_edge": (16, 185, 129),
        "pin": (255, 255, 255),
        "pin_ring": (0, 245, 212),
        "hud": (0, 245, 212),
        "hud_sub": (140, 210, 195),
        "atmosphere": (0, 245, 212),
    },
    "cyber": {
        "space": (4, 10, 24),
        "ocean": (8, 18, 40),
        "graticule": (20, 48, 90),
        "land": (18, 38, 75),
        "land_edge": (30, 80, 140),
        "highlight": (0, 229, 255),
        "highlight_edge": (0, 180, 240),
        "pin": (255, 255, 255),
        "pin_ring": (0, 229, 255),
        "hud": (0, 229, 255),
        "hud_sub": (130, 195, 230),
        "atmosphere": (0, 229, 255),
    },
    "gold": {
        "space": (10, 8, 4),
        "ocean": (20, 16, 8),
        "graticule": (45, 36, 18),
        "land": (42, 32, 16),
        "land_edge": (90, 70, 35),
        "highlight": (245, 158, 11),
        "highlight_edge": (251, 191, 36),
        "pin": (255, 255, 255),
        "pin_ring": (245, 158, 11),
        "hud": (245, 158, 11),
        "hud_sub": (220, 190, 140),
        "atmosphere": (245, 158, 11),
    },
    "classic": {
        "space": (8, 18, 32),
        "ocean": (12, 28, 50),
        "graticule": (24, 52, 90),
        "land": (26, 64, 48),
        "land_edge": (38, 100, 75),
        "highlight": (74, 222, 128),
        "highlight_edge": (34, 197, 94),
        "pin": (255, 255, 255),
        "pin_ring": (74, 222, 128),
        "hud": (74, 222, 128),
        "hud_sub": (160, 215, 185),
        "atmosphere": (96, 165, 250),
    },
}


def _dms(lat: float, lon: float) -> str:
    """Format decimal latitude and longitude into DMS string."""
    lat_dir = "N" if lat >= 0 else "S"
    lon_dir = "E" if lon >= 0 else "W"
    alat = abs(float(lat))
    alon = abs(float(lon))

    lat_deg = int(alat)
    lat_min = int((alat - lat_deg) * 60)
    lat_sec = int(round(((alat - lat_deg) * 60 - lat_min) * 60))
    if lat_sec >= 60:
        lat_sec = 0
        lat_min += 1
    if lat_min >= 60:
        lat_min = 0
        lat_deg += 1

    lon_deg = int(alon)
    lon_min = int((alon - lon_deg) * 60)
    lon_sec = int(round(((alon - lon_deg) * 60 - lon_min) * 60))
    if lon_sec >= 60:
        lon_sec = 0
        lon_min += 1
    if lon_min >= 60:
        lon_min = 0
        lon_deg += 1

    return f"{lat_deg:02d}°{lat_min:02d}'{lat_sec:02d}\"{lat_dir} · {lon_deg:03d}°{lon_min:02d}'{lon_sec:02d}\"{lon_dir}"


def _slerp(p0: np.ndarray, p1: np.ndarray, t: float) -> np.ndarray:
    """Spherical linear interpolation on unit sphere."""
    dot = float(np.clip(np.dot(p0, p1), -1.0, 1.0))
    if dot > 0.99995:
        res = p0 + t * (p1 - p0)
        norm = np.linalg.norm(res)
        return res / (norm if norm > 1e-9 else 1.0)

    omega = math.acos(dot)
    sin_omega = math.sin(omega)
    if abs(sin_omega) < 1e-9:
        return p0

    w0 = math.sin((1.0 - t) * omega) / sin_omega
    w1 = math.sin(t * omega) / sin_omega
    res = w0 * p0 + w1 * p1
    norm = np.linalg.norm(res)
    return res / (norm if norm > 1e-9 else 1.0)


@functools.lru_cache(maxsize=1)
def _load_topojson() -> tuple[list[tuple[str, list[list[tuple[float, float]]]]], list[list[tuple[float, float]]]]:
    """Parse countries-50m TopoJSON and cache decoded polygon rings."""
    if not GEO_DATA_PATH.is_file():
        # Generate minimal land geometry fallback if geojson missing
        return [], []

    try:
        with open(GEO_DATA_PATH, "r", encoding="utf-8") as f:
            topo = json.load(f)

        scale = topo["transform"]["scale"]
        trans = topo["transform"]["translate"]
        raw_arcs = topo["arcs"]

        def decode_arc(idx: int) -> list[tuple[float, float]]:
            if idx < 0:
                return decode_arc(~idx)[::-1]
            raw = raw_arcs[idx]
            pts = []
            x, y = 0, 0
            for dx, dy in raw:
                x += dx
                y += dy
                pts.append((x * scale[0] + trans[0], y * scale[1] + trans[1]))
            return pts

        countries_data: list[tuple[str, list[list[tuple[float, float]]]]] = []
        geoms = topo.get("objects", {}).get("countries", {}).get("geometries", [])

        all_land_rings: list[list[tuple[float, float]]] = []

        for g in geoms:
            cname = str(g.get("properties", {}).get("name") or "").strip()
            gtype = g.get("type")
            garcs = g.get("arcs") or []
            if gtype == "Polygon":
                garcs = [garcs]

            c_rings: list[list[tuple[float, float]]] = []
            for poly in garcs:
                for ring in poly:
                    pts: list[tuple[float, float]] = []
                    for a in ring:
                        pts.extend(decode_arc(a))
                    if len(pts) >= 3:
                        c_rings.append(pts)
                        all_land_rings.append(pts)

            if cname and c_rings:
                countries_data.append((cname, c_rings))

        return countries_data, all_land_rings
    except Exception:
        return [], []


def _resolve_country_rings(
    target_names: list[str],
    countries_data: list[tuple[str, list[list[tuple[float, float]]]]],
) -> list[list[tuple[float, float]]]:
    """Find country polygon rings matching target query names."""
    if not target_names:
        return []

    low_targets = [str(n).strip().lower() for n in target_names if str(n).strip()]
    matched_rings: list[list[tuple[float, float]]] = []

    # Alias translations for common documentary destinations
    aliases: dict[str, list[str]] = {
        "vietnam": ["viet nam", "việt nam", "vietnam"],
        "japan": ["nhật bản", "nhat ban", "japan"],
        "korea": ["hàn quốc", "han quoc", "south korea", "korea"],
        "thailand": ["thái lan", "thai lan", "thailand"],
        "france": ["pháp", "phap", "france"],
        "italy": ["ý", "italia", "italy"],
        "united states": ["mỹ", "hoa kỳ", "united states", "usa"],
        "indonesia": ["indonesia"],
        "iceland": ["iceland"],
    }

    for cname, rings in countries_data:
        clow = cname.lower()
        matched = False
        for t in low_targets:
            if t in clow or clow in t:
                matched = True
                break
            for canon, syns in aliases.items():
                if any(s in t for s in syns) and canon in clow:
                    matched = True
                    break
            if matched:
                break
        if matched:
            matched_rings.extend(rings)

    return matched_rings


def _render_equirectangular_map(
    W_map: int,
    H_map: int,
    countries_data: list[tuple[str, list[list[tuple[float, float]]]]],
    all_land_rings: list[list[tuple[float, float]]],
    highlight_rings: list[list[tuple[float, float]]],
    pal: dict[str, tuple[int, int, int]],
) -> tuple[np.ndarray, np.ndarray]:
    """Render full 360x180 equirectangular base map and highlight mask."""
    base_img = Image.new("RGB", (W_map, H_map), pal["ocean"])
    draw = ImageDraw.Draw(base_img)

    def to_xy(lon: float, lat: float) -> tuple[float, float]:
        x = (lon + 180.0) / 360.0 * (W_map - 1)
        y = (90.0 - lat) / 180.0 * (H_map - 1)
        return (x, y)

    # 1. Graticule lines
    grat_color = pal["graticule"]
    for lat_deg in (-60, -30, 0, 30, 60):
        y = (90.0 - lat_deg) / 180.0 * (H_map - 1)
        draw.line([(0, y), (W_map, y)], fill=grat_color, width=1)
    for lon_deg in range(-180, 180, 30):
        x = (lon_deg + 180.0) / 360.0 * (W_map - 1)
        draw.line([(x, 0), (x, H_map)], fill=grat_color, width=1)

    # 2. Land polygons
    land_color = pal["land"]
    edge_color = pal["land_edge"]
    for ring in all_land_rings:
        poly_xy = [to_xy(lon, lat) for lon, lat in ring]
        if len(poly_xy) >= 3:
            draw.polygon(poly_xy, fill=land_color, outline=edge_color)

    # 3. Highlight mask
    hl_img = Image.new("L", (W_map, H_map), 0)
    hl_draw = ImageDraw.Draw(hl_img)
    if highlight_rings:
        for ring in highlight_rings:
            poly_xy = [to_xy(lon, lat) for lon, lat in ring]
            if len(poly_xy) >= 3:
                hl_draw.polygon(poly_xy, fill=255)
                draw.polygon(poly_xy, fill=pal["highlight"], outline=pal["highlight_edge"])

    return np.asarray(base_img, dtype=np.uint8), np.asarray(hl_img, dtype=np.uint8)


def render_globe_frame(
    W: int,
    H: int,
    cam_lat: float,
    cam_lon: float,
    dest_lat: float,
    dest_lon: float,
    radius: float,
    cx: float,
    cy: float,
    base_map: np.ndarray,
    hl_map: np.ndarray,
    pal: dict[str, tuple[int, int, int]],
    label: str = "",
    t: float = 0.0,
) -> Image.Image:
    """Render a single high-definition 3D orthographic globe frame with telemetry HUD."""
    W_map = base_map.shape[1]
    H_map = base_map.shape[0]

    # Pre-generate frame canvas
    frame_arr = np.zeros((H, W, 3), dtype=np.uint8)
    frame_arr[:, :] = pal["space"]

    # Bounding box of the sphere
    r_int = int(math.ceil(radius))
    x0 = max(0, int(cx - r_int - 2))
    x1 = min(W, int(cx + r_int + 2))
    y0 = max(0, int(cy - r_int - 2))
    y1 = min(H, int(cy + r_int + 2))

    if x1 > x0 and y1 > y0:
        # Create coordinate grid relative to sphere center
        sub_y, sub_x = np.mgrid[y0:y1, x0:x1]
        dx = sub_x - cx
        dy = -(sub_y - cy)  # Negate so image top is North
        r2 = dx * dx + dy * dy
        mask = r2 <= (radius * radius)

        if np.any(mask):
            rho = np.sqrt(np.maximum(1e-9, r2))
            sin_c = np.clip(rho / radius, 0.0, 1.0)
            cos_c = np.sqrt(np.maximum(0.0, 1.0 - sin_c * sin_c))

            lat0 = math.radians(cam_lat)
            lon0 = math.radians(cam_lon)

            # Snyder Inverse Orthographic Formulas
            sin_lat = cos_c * math.sin(lat0) + (dy * sin_c * math.cos(lat0)) / rho
            lat_grid = np.arcsin(np.clip(sin_lat, -1.0, 1.0))

            numer = dx * sin_c
            denom = rho * math.cos(lat0) * cos_c - dy * math.sin(lat0) * sin_c
            lon_grid = lon0 + np.arctan2(numer, denom)
            lon_grid = (lon_grid + np.pi) % (2.0 * np.pi) - np.pi

            # Map lat/lon coordinates into equirectangular texture indices
            u_idx = np.clip(((lon_grid + np.pi) / (2.0 * np.pi) * (W_map - 1)).astype(np.int32), 0, W_map - 1)
            v_idx = np.clip(((np.pi * 0.5 - lat_grid) / np.pi * (H_map - 1)).astype(np.int32), 0, H_map - 1)

            # Sample texture
            sphere_rgb = base_map[v_idx, u_idx].astype(np.float32)

            # 3D Lighting & Shading
            # Normal vector: (dx/R, dy/R, cos_c)
            nx = dx / radius
            ny = dy / radius
            nz = cos_c

            # Light vector from upper-left
            lx, ly, lz = -0.38, 0.42, 0.82
            diffuse = np.clip(nx * lx + ny * ly + nz * lz, 0.15, 1.0)
            sphere_rgb *= diffuse[:, :, None]

            # Rim atmosphere glow (strongest near sphere horizon nz -> 0)
            rim = np.clip((1.0 - nz) ** 2.2 * 0.75, 0.0, 1.0)[:, :, None]
            atmo_color = np.array(pal["atmosphere"], dtype=np.float32)
            sphere_rgb = sphere_rgb * (1.0 - rim) + atmo_color * rim

            # Composite sphere into frame
            sub_frame = frame_arr[y0:y1, x0:x1]
            sub_frame[mask] = np.clip(sphere_rgb[mask], 0, 255).astype(np.uint8)

            # Outer atmosphere halo
            outer_mask = (r2 > radius * radius) & (r2 <= (radius + 16.0) ** 2)
            if np.any(outer_mask):
                halo_dist = np.sqrt(r2[outer_mask]) - radius
                halo_alpha = np.clip(1.0 - halo_dist / 16.0, 0.0, 1.0) ** 2.0 * 0.45
                halo_rgb = sub_frame[outer_mask].astype(np.float32) * (1.0 - halo_alpha[:, None]) + atmo_color * (
                    halo_alpha[:, None]
                )
                sub_frame[outer_mask] = np.clip(halo_rgb, 0, 255).astype(np.uint8)

    # Convert to PIL Image for crisp vector overlays, telemetry & typography
    img = Image.fromarray(frame_arr, "RGB")
    draw = ImageDraw.Draw(img)

    # Pinpoint Calculation
    d_lat, d_lon = math.radians(dest_lat), math.radians(dest_lon)
    c_lat, c_lon = math.radians(cam_lat), math.radians(cam_lon)

    p_dest = np.array([math.cos(d_lat) * math.cos(d_lon), math.cos(d_lat) * math.sin(d_lon), math.sin(d_lat)])
    u_cam = np.array([-math.sin(c_lon), math.cos(c_lon), 0.0])
    v_cam = np.array([-math.sin(c_lat) * math.cos(c_lon), -math.sin(c_lat) * math.sin(c_lon), math.cos(c_lat)])
    w_cam = np.array([math.cos(c_lat) * math.cos(c_lon), math.cos(c_lat) * math.sin(c_lon), math.sin(c_lat)])

    x_pin = radius * float(np.dot(p_dest, u_cam))
    y_pin = radius * float(np.dot(p_dest, v_cam))
    z_pin = float(np.dot(p_dest, w_cam))

    pin_px = cx + x_pin
    pin_py = cy - y_pin

    is_visible = z_pin > 0.05

    if is_visible:
        # Sonar radar pulse animation
        pulse_phase = (t * 3.5) % 1.0
        ring_r1 = 6.0 + 16.0 * pulse_phase
        ring_r2 = 12.0 + 22.0 * ((pulse_phase + 0.5) % 1.0)

        ring_col1 = (*pal["pin_ring"], int(255 * (1.0 - pulse_phase)))
        draw.ellipse(
            [(pin_px - ring_r1, pin_py - ring_r1), (pin_px + ring_r1, pin_py + ring_r1)],
            outline=pal["pin_ring"],
            width=2,
        )
        draw.ellipse(
            [(pin_px - ring_r2, pin_py - ring_r2), (pin_px + ring_r2, pin_py + ring_r2)],
            outline=pal["pin_ring"],
            width=1,
        )

        # Core glowing pinpoint
        draw.ellipse([(pin_px - 5, pin_py - 5), (pin_px + 5, pin_py + 5)], fill=pal["pin"], outline=pal["pin_ring"])

        # Target leader line and floating label card
        leader_end_x = pin_px + 45
        leader_end_y = pin_py - 45
        draw.line([(pin_px, pin_py), (leader_end_x, leader_end_y)], fill=pal["hud"], width=2)
        draw.line([(leader_end_x, leader_end_y), (leader_end_x + 90, leader_end_y)], fill=pal["hud"], width=2)

        # Destination Pill Box
        clean_lbl = (label or "MỤC TIÊU").strip().upper()
        draw.rectangle([(leader_end_x, leader_end_y - 32), (leader_end_x + 180, leader_end_y - 4)], fill=(12, 33, 27), outline=pal["hud"], width=1)
        draw.text((leader_end_x + 10, leader_end_y - 28), clean_lbl, fill=pal["pin"])
        draw.text((leader_end_x + 10, leader_end_y - 14), f"LOCK: {_dms(dest_lat, dest_lon)}", fill=pal["hud_sub"])

    # HUD Telemetry Overlays
    # Top-Left Telemetry Box
    draw.rectangle([(30, 30), (380, 130)], fill=(8, 22, 18), outline=pal["hud"], width=1)
    draw.line([(30, 30), (50, 30)], fill=pal["pin"], width=3)
    draw.line([(30, 30), (30, 50)], fill=pal["pin"], width=3)

    draw.text((45, 40), "🌍 ORBITAL TELEMETRY // SYSTEM 3.0", fill=pal["hud"])
    draw.text((45, 62), f"TỌA ĐỘ: {_dms(dest_lat, dest_lon)}", fill=pal["pin"])
    draw.text((45, 82), f"ALT: {420.0 - t * 130.0:.1f} KM · VEL: 7.68 KM/S", fill=pal["hud_sub"])
    draw.text((45, 102), f"CAMERA: {cam_lat:+.2f}° LAT · {cam_lon:+.2f}° LON", fill=pal["hud_sub"])

    # Bottom-Right Coordinates Telemetry
    draw.text((W - 380, H - 55), f"DESTINATION: {(label or 'TỌA ĐỘ').upper()}", fill=pal["hud"])
    draw.text((W - 380, H - 35), "PROCEDURAL 3D WIREFRAME · 100% OFFLINE", fill=pal["hud_sub"])

    # Crosshair in center-right
    draw.line([(cx - 15, cy), (cx + 15, cy)], fill=(*pal["graticule"], 128), width=1)
    draw.line([(cx, cy - 15), (cx, cy + 15)], fill=(*pal["graticule"], 128), width=1)

    return img


def render_globe_png(
    dst: str | Path,
    lat: float,
    lon: float,
    countries: list[str] | str | None = None,
    label: str = "",
    palette: str = "hanh_trinh",
    W: int = 1280,
    H: int = 720,
) -> Path:
    """Render a single high-resolution static PNG of the 3D globe centered on destination."""
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)

    pal = PALETTES.get(palette, PALETTES["hanh_trinh"])
    countries_data, all_land_rings = _load_topojson()

    c_targets = [countries] if isinstance(countries, str) else list(countries or [])
    if not c_targets and label:
        c_targets = [label]

    hl_rings = _resolve_country_rings(c_targets, countries_data)
    base_map, hl_map = _render_equirectangular_map(1440, 720, countries_data, all_land_rings, hl_rings, pal)

    radius = min(W, H) * 0.38
    cx = W * 0.52
    cy = H * 0.50

    img = render_globe_frame(
        W=W,
        H=H,
        cam_lat=lat,
        cam_lon=lon,
        dest_lat=lat,
        dest_lon=lon,
        radius=radius,
        cx=cx,
        cy=cy,
        base_map=base_map,
        hl_map=hl_map,
        pal=pal,
        label=label,
        t=1.0,
    )
    img.save(dst_p)
    return dst_p


def render_globe(
    dst: str | Path,
    lat: float,
    lon: float,
    countries: list[str] | str | None = None,
    label: str = "",
    palette: str = "hanh_trinh",
    W: int = 1280,
    H: int = 720,
    fps: int = 24,
    duration: float = 4.0,
) -> Path:
    """Render 3D globe animation orbiting from space down into target destination as H.264 MP4."""
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)

    pal = PALETTES.get(palette, PALETTES["hanh_trinh"])
    countries_data, all_land_rings = _load_topojson()

    c_targets = [countries] if isinstance(countries, str) else list(countries or [])
    if not c_targets and label:
        c_targets = [label]

    hl_rings = _resolve_country_rings(c_targets, countries_data)
    base_map, hl_map = _render_equirectangular_map(1440, 720, countries_data, all_land_rings, hl_rings, pal)

    total_frames = max(12, int(fps * duration))

    # Calculate slerp trajectory from orbit overview down to target destination
    d_lat, d_lon = math.radians(lat), math.radians(lon)
    p_dest = np.array([math.cos(d_lat) * math.cos(d_lon), math.cos(d_lat) * math.sin(d_lon), math.sin(d_lat)])

    start_lat_rad = math.radians(lat + 12.0)
    start_lon_rad = math.radians(lon - 50.0)
    p_start = np.array(
        [
            math.cos(start_lat_rad) * math.cos(start_lon_rad),
            math.cos(start_lat_rad) * math.sin(start_lon_rad),
            math.sin(start_lat_rad),
        ]
    )

    r_start = min(W, H) * 0.33
    r_end = min(W, H) * 0.39
    cx = W * 0.52
    cy = H * 0.50

    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=stereo",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(dst_p),
    ]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert proc.stdin is not None

    try:
        for idx in range(total_frames):
            norm_t = idx / max(1, total_frames - 1)
            # Smooth cubic ease-in-out
            eased_t = 3.0 * (norm_t**2) - 2.0 * (norm_t**3)

            p_cur = _slerp(p_start, p_dest, eased_t)
            c_lat = math.degrees(math.asin(float(np.clip(p_cur[2], -1.0, 1.0))))
            c_lon = math.degrees(math.atan2(float(p_cur[1]), float(p_cur[0])))

            cur_r = r_start + (r_end - r_start) * eased_t

            frame_img = render_globe_frame(
                W=W,
                H=H,
                cam_lat=c_lat,
                cam_lon=c_lon,
                dest_lat=lat,
                dest_lon=lon,
                radius=cur_r,
                cx=cx,
                cy=cy,
                base_map=base_map,
                hl_map=hl_map,
                pal=pal,
                label=label,
                t=norm_t,
            )
            raw_bytes = frame_img.tobytes()
            proc.stdin.write(raw_bytes)

        proc.stdin.close()
        proc.wait(timeout=60.0)
    except Exception:
        proc.kill()
        raise

    return dst_p
