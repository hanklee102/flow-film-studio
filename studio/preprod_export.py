"""Pre-Production Document Export Suite (Tech Breakdown .xlsx & Literary Script .html).

Generates studio-ready offline pre-production deliverables directly from
`ProductionContract` and optional `CinematicShotPlan`:
1. `export_tech_breakdown_xlsx`: 4-sheet Excel workbook (`Overview`, `Tech_Breakdown`,
   `Characters_Props`, `Scene_Schedule`) with live emotion HEX color swatches,
   visual cause cues, frame-accurate timecodes, and ASCII reference filename audit.
2. `export_literary_script_html`: Self-contained offline HTML5 screenplay formatted in
   Courier monospace with Chưởng Thiên Huyền Lục dark-emerald UI, print-friendly
   `@media print` black-on-white stylesheet, and optional technical/color badges.
3. `export_preprod_package`: Unified multi-format package exporter.
"""

from __future__ import annotations

from pathlib import Path
import html
import re
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .artifact_registry import compute_sha256
from .cinematography.director import get_emotion_visual_palette
from .cinematography.muse_preflight import _is_ascii_basename, sanitize_ascii_filename
from .cinematography.shot_planner import CinematicShotPlan, CinematicShotSpec
from .production_contract import (
    DialogueLineSpec,
    ProductionContract,
    SceneSpec,
    frames_to_seconds,
)

__all__ = [
    "export_tech_breakdown_xlsx",
    "export_literary_script_html",
    "export_preprod_package",
]

_HEX_COLOR_RE = re.compile(r"^#?([0-9A-Fa-f]{6})$")

# Chưởng Thiên Huyền Lục styling tokens for Excel
_XLSX_HEADER_FILL = PatternFill("solid", fgColor="0C211B")
_XLSX_SUBHEADER_FILL = PatternFill("solid", fgColor="112E25")
_XLSX_ZEBRA_FILL = PatternFill("solid", fgColor="F4FAF7")
_XLSX_TOTAL_FILL = PatternFill("solid", fgColor="E2F3EC")
_XLSX_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="6EE7B7")
_XLSX_SECTION_FONT = Font(name="Calibri", size=11, bold=True, color="FBBF24")
_XLSX_BODY_FONT = Font(name="Calibri", size=10, color="0F1F1A")
_XLSX_BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="0F1F1A")
_XLSX_BORDER = Border(
    left=Side(style="thin", color="C5DDD4"),
    right=Side(style="thin", color="C5DDD4"),
    top=Side(style="thin", color="C5DDD4"),
    bottom=Side(style="thin", color="C5DDD4"),
)


def _frames_to_timecode(frames: int, fps_num: int = 24, fps_den: int = 1) -> str:
    """Convert integer frame offset to HH:MM:SS:FF timecode."""
    fps_int = max(1, int(round(fps_num / max(1, fps_den))))
    total_frames = max(0, int(frames))
    ff = total_frames % fps_int
    total_secs = total_frames // fps_int
    ss = total_secs % 60
    mm = (total_secs // 60) % 60
    hh = total_secs // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def _valid_openpyxl_hex(raw_hex: str) -> str | None:
    m = _HEX_COLOR_RE.match(str(raw_hex or "").strip())
    return m.group(1).upper() if m else None


def _build_shot_rows(
    contract: ProductionContract,
    cinematography_plan: CinematicShotPlan | None = None,
) -> list[dict[str, Any]]:
    """Merge ProductionContract shots with optional CinematicShotPlan & emotion color palettes."""
    scenes_by_id: dict[str, SceneSpec] = {sc.scene_id: sc for sc in contract.scene_registry}
    lines_by_id: dict[str, DialogueLineSpec] = {ln.line_id: ln for ln in contract.approved_dialogue_manifest}
    lines_by_shot: dict[str, list[DialogueLineSpec]] = {}
    for ln in contract.approved_dialogue_manifest:
        lines_by_shot.setdefault(ln.shot_id, []).append(ln)

    c_shots_by_id: dict[str, CinematicShotSpec] = (
        {s.shot_id: s for s in cinematography_plan.shots} if cinematography_plan is not None else {}
    )

    rows: list[dict[str, Any]] = []
    cursor_frames = 0

    if contract.shots:
        for idx, sh in enumerate(contract.shots, start=1):
            c_shot = c_shots_by_id.get(sh.shot_id)
            frames = int(c_shot.planned_duration_frames if c_shot is not None else sh.planned_duration_frames)
            dur_s = round(frames_to_seconds(frames, contract.fps_num, contract.fps_den), 2)
            start_tc = _frames_to_timecode(cursor_frames, contract.fps_num, contract.fps_den)
            cursor_frames += frames

            sc = scenes_by_id.get(sh.scene_id)
            matched_lines = [lines_by_id[lid] for lid in sh.dialogue_line_ids if lid in lines_by_id]
            if not matched_lines:
                matched_lines = list(lines_by_shot.get(sh.shot_id, []))

            dialogue_items: list[dict[str, str]] = [
                {"speaker": ln.speaker_id, "text": ln.approved_text.strip()}
                for ln in matched_lines
                if ln.approved_text.strip()
            ]
            if not dialogue_items and c_shot is not None and c_shot.audio.dialogue_text.strip():
                dialogue_items.append(
                    {
                        "speaker": c_shot.active_speaker_id or "SPEAKER",
                        "text": c_shot.audio.dialogue_text.strip(),
                    }
                )

            raw_emotion = (
                c_shot.emotion
                if c_shot is not None
                else (matched_lines[0].emotion if matched_lines else "rising_tension")
            )
            emo_key = str(raw_emotion or "rising_tension").strip()
            palette_info = get_emotion_visual_palette(emo_key)

            visible_cast = (
                list(c_shot.visible_characters) if c_shot is not None else list(sh.character_ids)
            )
            silent_cast = list(c_shot.silent_characters) if c_shot is not None else []
            active_speaker = (
                c_shot.active_speaker_id
                if c_shot is not None
                else (matched_lines[0].speaker_id if matched_lines else "")
            ) or ""

            cast_parts: list[str] = []
            if visible_cast:
                cast_parts.append("Visible: " + ", ".join(visible_cast))
            if silent_cast:
                cast_parts.append("Silent: " + ", ".join(silent_cast))

            dialogue_summary = " | ".join(
                f"{d['speaker']}: \"{d['text']}\"" for d in dialogue_items
            )
            props = (
                list(c_shot.camera_continuity.prop_state)
                if (c_shot is not None and c_shot.camera_continuity.prop_state)
                else list(sh.prop_ids)
            )
            ks = dict(getattr(c_shot, "katz_staging", None) or {}) if c_shot is not None else {}
            k_pat = (
                (c_shot.camera_continuity.staging_pattern if c_shot is not None else "")
                or str(ks.get("staging_pattern") or "")
            )
            k_pos = (
                c_shot.camera_continuity.staging_position
                if (c_shot is not None and c_shot.camera_continuity.staging_position is not None)
                else ks.get("staging_position")
            )
            k_pat_pos = " / ".join(
                p for p in (f"Pattern {k_pat}" if k_pat else "", f"Pos {k_pos}" if k_pos is not None else "") if p
            )
            k_flags: list[str] = []
            if c_shot is not None and c_shot.camera_continuity.mobile_staging or ks.get("mobile_staging"):
                k_flags.append("Mobile Staging")
            k_ind = (
                (c_shot.camera_continuity.indirection_mode if c_shot is not None else "")
                or str(ks.get("indirection_mode") or "")
            )
            if k_ind and k_ind != "none":
                k_flags.append(f"Indirection ({k_ind})")
            rows.append(
                {
                    "shot_num": sh.shot_num or idx,
                    "shot_id": sh.shot_id,
                    "scene_id": sh.scene_id,
                    "scene_title": sc.title if sc else sh.scene_id,
                    "location_id": sc.location_id if sc else "",
                    "crowd_state": sc.crowd_state if sc else "unspecified",
                    "start_tc": start_tc,
                    "duration_s": dur_s,
                    "frames": frames,
                    "shot_size": (c_shot.shot_size if c_shot else sh.framing) or "medium",
                    "camera_level": c_shot.camera_level if c_shot else "eye_level",
                    "camera_movement": (
                        f"{c_shot.camera_movement.movement_id} ({c_shot.camera_movement.direction})"
                        if c_shot is not None
                        else (sh.camera or "locked_off_static")
                    ),
                    "lens_dof": (
                        f"{c_shot.lens.focal_length_feel} / {c_shot.lens.depth_of_field}"
                        if c_shot is not None
                        else f"{palette_info['lens_feel']} / {palette_info['dof']}"
                    ),
                    "lighting": c_shot.camera_continuity.lighting_direction if c_shot else "key_consistent",
                    "emotion": emo_key,
                    "color_palette_hex": list(palette_info["color_palette_hex"]),
                    "visual_cause": str(palette_info["visual_cause"]),
                    "active_speaker": active_speaker,
                    "cast_summary": " | ".join(cast_parts),
                    "dialogue_items": dialogue_items,
                    "dialogue_summary": dialogue_summary,
                    "action_beat": (
                        (c_shot.acting_direction.strip() if c_shot is not None else "")
                        or sh.action
                        or (c_shot.story_beat if c_shot is not None else "")
                    ),
                    "props": ", ".join(props),
                    "audio_bridge": (
                        f"{c_shot.audio.audio_mode} | {c_shot.audio.sound_bridge}"
                        if c_shot is not None
                        else "single_speaker_dialogue | none"
                    ),
                    "vfx_provider": (
                        f"{c_shot.generation_policy.provider} ({'post_edit' if c_shot.generation_policy.prefer_in_editing else 'in_gen'})"
                        if c_shot is not None
                        else "muse_video_default (in_gen)"
                    ),
                    "transition_in": c_shot.transition_in if c_shot is not None else "cut",
                    "transition_out": c_shot.transition_out if c_shot is not None else "cut",
                    "katz_mode": str(ks.get("mode") or ""),
                    "katz_pattern_pos": k_pat_pos,
                    "katz_mobile_indirection": "; ".join(k_flags),
                }
            )
    elif cinematography_plan is not None:
        for idx, c_shot in enumerate(cinematography_plan.shots, start=1):
            frames = int(c_shot.planned_duration_frames)
            dur_s = round(frames_to_seconds(frames, contract.fps_num, contract.fps_den), 2)
            start_tc = _frames_to_timecode(cursor_frames, contract.fps_num, contract.fps_den)
            cursor_frames += frames
            sc = scenes_by_id.get(c_shot.scene_id)
            palette_info = get_emotion_visual_palette(c_shot.emotion)
            d_txt = c_shot.audio.dialogue_text.strip()
            d_items = (
                [{"speaker": c_shot.active_speaker_id or "SPEAKER", "text": d_txt}] if d_txt else []
            )
            ks = dict(getattr(c_shot, "katz_staging", None) or {})
            k_pat = c_shot.camera_continuity.staging_pattern or str(ks.get("staging_pattern") or "")
            k_pos = (
                c_shot.camera_continuity.staging_position
                if c_shot.camera_continuity.staging_position is not None
                else ks.get("staging_position")
            )
            k_pat_pos = " / ".join(
                p for p in (f"Pattern {k_pat}" if k_pat else "", f"Pos {k_pos}" if k_pos is not None else "") if p
            )
            k_flags = []
            if c_shot.camera_continuity.mobile_staging or ks.get("mobile_staging"):
                k_flags.append("Mobile Staging")
            k_ind = c_shot.camera_continuity.indirection_mode or str(ks.get("indirection_mode") or "")
            if k_ind and k_ind != "none":
                k_flags.append(f"Indirection ({k_ind})")
            rows.append(
                {
                    "shot_num": idx,
                    "shot_id": c_shot.shot_id,
                    "scene_id": c_shot.scene_id,
                    "scene_title": sc.title if sc else c_shot.story_beat or c_shot.scene_id,
                    "location_id": sc.location_id if sc else c_shot.camera_continuity.background_landmark,
                    "crowd_state": sc.crowd_state if sc else "unspecified",
                    "start_tc": start_tc,
                    "duration_s": dur_s,
                    "frames": frames,
                    "shot_size": c_shot.shot_size,
                    "camera_level": c_shot.camera_level,
                    "camera_movement": f"{c_shot.camera_movement.movement_id} ({c_shot.camera_movement.direction})",
                    "lens_dof": f"{c_shot.lens.focal_length_feel} / {c_shot.lens.depth_of_field}",
                    "lighting": c_shot.camera_continuity.lighting_direction,
                    "emotion": c_shot.emotion,
                    "color_palette_hex": list(palette_info["color_palette_hex"]),
                    "visual_cause": str(palette_info["visual_cause"]),
                    "active_speaker": c_shot.active_speaker_id or "",
                    "cast_summary": "Visible: " + ", ".join(c_shot.visible_characters),
                    "dialogue_items": d_items,
                    "dialogue_summary": (
                        f"{d_items[0]['speaker']}: \"{d_items[0]['text']}\"" if d_items else ""
                    ),
                    "action_beat": c_shot.acting_direction or c_shot.story_beat,
                    "props": ", ".join(c_shot.camera_continuity.prop_state),
                    "audio_bridge": f"{c_shot.audio.audio_mode} | {c_shot.audio.sound_bridge}",
                    "vfx_provider": (
                        f"{c_shot.generation_policy.provider} ({'post_edit' if c_shot.generation_policy.prefer_in_editing else 'in_gen'})"
                    ),
                    "transition_in": c_shot.transition_in,
                    "transition_out": c_shot.transition_out,
                    "katz_mode": str(ks.get("mode") or ""),
                    "katz_pattern_pos": k_pat_pos,
                    "katz_mobile_indirection": "; ".join(k_flags),
                }
            )

    return rows


def _style_header_row(ws: Any, row_idx: int, col_count: int) -> None:
    ws.row_dimensions[row_idx].height = 24
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = _XLSX_HEADER_FILL
        cell.font = _XLSX_HEADER_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        cell.border = _XLSX_BORDER


def _autofit_columns(ws: Any, max_width: int = 44, min_width: int = 11) -> None:
    for col_cells in ws.columns:
        max_len = 0
        col_idx = col_cells[0].column
        for cell in col_cells:
            val = "" if cell.value is None else str(cell.value)
            longest_line = max((len(line) for line in val.splitlines()), default=0)
            max_len = max(max_len, longest_line)
        ws.column_dimensions[get_column_letter(col_idx)].width = max(min_width, min(max_len + 4, max_width))


def export_tech_breakdown_xlsx(
    contract: ProductionContract,
    out_path: Path | str,
    *,
    cinematography_plan: CinematicShotPlan | None = None,
) -> dict[str, Any]:
    """Export a 4-sheet Tech Breakdown Excel workbook (.xlsx) from ProductionContract."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = _build_shot_rows(contract, cinematography_plan)

    wb = Workbook()

    # 1. Overview
    ws_ov = wb.active
    ws_ov.title = "Overview"
    ws_ov.views.sheetView[0].showGridLines = True
    ov_headers = ["Field", "Value"]
    ws_ov.append(ov_headers)
    _style_header_row(ws_ov, 1, 2)
    fps_disp = (
        f"{contract.fps_num}"
        if contract.fps_den == 1
        else f"{contract.fps_num}/{contract.fps_den} ({contract.fps_num / contract.fps_den:.3f})"
    )
    ov_pairs = [
        ("Production ID", contract.production_id),
        ("Title", contract.title),
        ("Contract Version", contract.contract_version),
        ("Screenplay Version", contract.screenplay_version),
        ("Screenplay Hash", contract.screenplay_hash),
        ("Contract Hash", contract.contract_hash()),
        ("Resolution", f"{contract.resolution.width}x{contract.resolution.height}"),
        ("Aspect Ratio", contract.resolution.aspect_ratio),
        ("FPS", fps_disp),
        ("Target Duration", f"{contract.target_duration_sec:.2f}s ({contract.target_duration_frames} frames)"),
        (
            "Planned Shot Total",
            f"{frames_to_seconds(sum(r['frames'] for r in rows), contract.fps_num, contract.fps_den):.2f}s "
            f"({sum(r['frames'] for r in rows)} frames)",
        ),
        ("Scenes", len(contract.scene_registry)),
        ("Shots", len(rows)),
        ("Dialogue Lines", len(contract.approved_dialogue_manifest)),
        ("Characters", len(contract.character_registry)),
        ("Props", len(contract.prop_registry)),
    ]
    for r_i, (k, v) in enumerate(ov_pairs, start=2):
        ws_ov.append([k, v])
        c1 = ws_ov.cell(row=r_i, column=1)
        c2 = ws_ov.cell(row=r_i, column=2)
        c1.font = _XLSX_BOLD_FONT
        c2.font = _XLSX_BODY_FONT
        for c in (c1, c2):
            c.border = _XLSX_BORDER
            c.alignment = Alignment(vertical="center", wrap_text=True)
            if r_i % 2 == 1:
                c.fill = _XLSX_ZEBRA_FILL
    ws_ov.freeze_panes = "A2"
    _autofit_columns(ws_ov, max_width=72)

    # 2. Tech_Breakdown
    ws_tb = wb.create_sheet("Tech_Breakdown")
    tb_headers = [
        "Shot #",
        "Shot ID",
        "Scene ID",
        "Scene Title",
        "Crowd State",
        "Start TC",
        "Duration (s)",
        "Frames",
        "Shot Size",
        "Camera Level",
        "Camera Movement",
        "Lens & DoF",
        "Lighting",
        "Emotion",
        "Primary Swatch",
        "Color Palette (HEX)",
        "Visual Cause",
        "Active Speaker",
        "Visible / Silent Cast",
        "Dialogue",
        "Action / Story Beat",
        "Props",
        "Audio / Bridge",
        "VFX / Post / Provider",
        "Katz Mode",
        "Katz Pattern / Pos",
        "Katz Mobile / Indirection",
    ]
    ws_tb.append(tb_headers)
    _style_header_row(ws_tb, 1, len(tb_headers))

    for r_idx, row in enumerate(rows, start=2):
        palette_hex = row["color_palette_hex"]
        primary_hex = palette_hex[0] if palette_hex else ""
        ws_tb.append(
            [
                row["shot_num"],
                row["shot_id"],
                row["scene_id"],
                row["scene_title"],
                row["crowd_state"],
                row["start_tc"],
                row["duration_s"],
                row["frames"],
                row["shot_size"],
                row["camera_level"],
                row["camera_movement"],
                row["lens_dof"],
                row["lighting"],
                row["emotion"],
                primary_hex,
                ", ".join(palette_hex),
                row["visual_cause"],
                row["active_speaker"],
                row["cast_summary"],
                row["dialogue_summary"],
                row["action_beat"],
                row["props"],
                row["audio_bridge"],
                row["vfx_provider"],
                row.get("katz_mode", ""),
                row.get("katz_pattern_pos", ""),
                row.get("katz_mobile_indirection", ""),
            ]
        )
        for col_i in range(1, len(tb_headers) + 1):
            cell = ws_tb.cell(row=r_idx, column=col_i)
            cell.font = _XLSX_BODY_FONT
            cell.border = _XLSX_BORDER
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            if r_idx % 2 == 1:
                cell.fill = _XLSX_ZEBRA_FILL

        swatch_cell = ws_tb.cell(row=r_idx, column=15)
        hex_rgb = _valid_openpyxl_hex(primary_hex)
        if hex_rgb:
            swatch_cell.fill = PatternFill("solid", fgColor=hex_rgb)
            swatch_cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
            swatch_cell.alignment = Alignment(horizontal="center", vertical="center")

    total_frames = sum(int(r["frames"]) for r in rows)
    total_dur = round(sum(float(r["duration_s"]) for r in rows), 2)
    total_row_idx = len(rows) + 2
    total_vals = ["TOTAL", f"{len(rows)} shots", "", "", "", "", total_dur, total_frames] + [""] * (len(tb_headers) - 8)
    ws_tb.append(total_vals)
    for col_i in range(1, len(tb_headers) + 1):
        cell = ws_tb.cell(row=total_row_idx, column=col_i)
        cell.fill = _XLSX_TOTAL_FILL
        cell.font = _XLSX_BOLD_FONT
        cell.border = _XLSX_BORDER
        cell.alignment = Alignment(horizontal="left", vertical="center")

    ws_tb.freeze_panes = "A2"
    ws_tb.auto_filter.ref = f"A1:{get_column_letter(len(tb_headers))}{max(1, len(rows) + 1)}"
    _autofit_columns(ws_tb, max_width=40)

    # 3. Characters_Props
    ws_cp = wb.create_sheet("Characters_Props")
    cp_headers = [
        "Type",
        "ID",
        "Name",
        "Role / Description",
        "Voice / Required",
        "Reference Path",
        "ASCII Filename OK",
        "Suggested ASCII Name",
    ]
    ws_cp.append(cp_headers)
    _style_header_row(ws_cp, 1, len(cp_headers))

    cp_row = 2
    ws_cp.append(["CHARACTER REGISTRY", "", "", "", "", "", "", ""])
    for col_i in range(1, len(cp_headers) + 1):
        cell = ws_cp.cell(row=cp_row, column=col_i)
        cell.fill = _XLSX_SUBHEADER_FILL
        cell.font = _XLSX_SECTION_FONT
        cell.border = _XLSX_BORDER
    cp_row += 1

    def _ascii_status(ref_path: str) -> tuple[str, str]:
        rp = str(ref_path or "").strip()
        if not rp:
            return "N/A", ""
        if _is_ascii_basename(rp):
            return "YES", Path(rp).name
        return "NO", sanitize_ascii_filename(rp)

    for cid, cspec in contract.character_registry.items():
        ascii_ok, suggested = _ascii_status(cspec.reference_asset_path)
        ws_cp.append(
            [
                "CHARACTER",
                cid,
                cspec.display_name,
                cspec.role or cspec.visual_description,
                cspec.voice_profile,
                cspec.reference_asset_path,
                ascii_ok,
                suggested,
            ]
        )
        for col_i in range(1, len(cp_headers) + 1):
            c = ws_cp.cell(row=cp_row, column=col_i)
            c.font = _XLSX_BODY_FONT
            c.border = _XLSX_BORDER
            c.alignment = Alignment(vertical="top", wrap_text=True)
        cp_row += 1

    ws_cp.append(["PROP REGISTRY", "", "", "", "", "", "", ""])
    for col_i in range(1, len(cp_headers) + 1):
        cell = ws_cp.cell(row=cp_row, column=col_i)
        cell.fill = _XLSX_SUBHEADER_FILL
        cell.font = _XLSX_SECTION_FONT
        cell.border = _XLSX_BORDER
    cp_row += 1

    for pid, pspec in contract.prop_registry.items():
        ascii_ok, suggested = _ascii_status(pspec.reference_asset_path)
        ws_cp.append(
            [
                "PROP",
                pid,
                pspec.name,
                pspec.description,
                "required" if pspec.required else "optional",
                pspec.reference_asset_path,
                ascii_ok,
                suggested,
            ]
        )
        for col_i in range(1, len(cp_headers) + 1):
            c = ws_cp.cell(row=cp_row, column=col_i)
            c.font = _XLSX_BODY_FONT
            c.border = _XLSX_BORDER
            c.alignment = Alignment(vertical="top", wrap_text=True)
        cp_row += 1

    ws_cp.freeze_panes = "A2"
    _autofit_columns(ws_cp, max_width=48)

    # 4. Scene_Schedule
    ws_sc = wb.create_sheet("Scene_Schedule")
    sc_headers = [
        "Scene #",
        "Scene ID",
        "Title",
        "Location",
        "Crowd State",
        "Bg People Range",
        "Shots",
        "Planned Frames",
        "Planned (s)",
        "Dialogue Lines",
    ]
    ws_sc.append(sc_headers)
    _style_header_row(ws_sc, 1, len(sc_headers))

    rows_by_scene: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_scene.setdefault(row["scene_id"], []).append(row)
    dl_count_by_scene: dict[str, int] = {}
    for ln in contract.approved_dialogue_manifest:
        dl_count_by_scene[ln.scene_id] = dl_count_by_scene.get(ln.scene_id, 0) + 1

    for s_idx, sc in enumerate(contract.scene_registry, start=2):
        sc_rows = rows_by_scene.get(sc.scene_id, [])
        sc_frames = sum(int(r["frames"]) for r in sc_rows)
        sc_dur = round(frames_to_seconds(sc_frames, contract.fps_num, contract.fps_den), 2)
        bg_rng = (
            f"{sc.expected_background_people_range[0]}-{sc.expected_background_people_range[1]}"
            if sc.expected_background_people_range
            else ""
        )
        ws_sc.append(
            [
                sc.scene_num,
                sc.scene_id,
                sc.title,
                sc.location_id,
                sc.crowd_state,
                bg_rng,
                len(sc_rows),
                sc_frames,
                sc_dur,
                dl_count_by_scene.get(sc.scene_id, 0),
            ]
        )
        for col_i in range(1, len(sc_headers) + 1):
            c = ws_sc.cell(row=s_idx, column=col_i)
            c.font = _XLSX_BODY_FONT
            c.border = _XLSX_BORDER
            c.alignment = Alignment(vertical="center", wrap_text=True)
            if s_idx % 2 == 1:
                c.fill = _XLSX_ZEBRA_FILL

    ws_sc.freeze_panes = "A2"
    _autofit_columns(ws_sc, max_width=40)

    tmp_out = out.with_suffix(out.suffix + ".tmp")
    wb.save(str(tmp_out))
    tmp_out.replace(out)

    sha = compute_sha256(out)
    return {
        "ok": True,
        "format": "xlsx",
        "path": str(out),
        "sha256": sha,
        "sheets": list(wb.sheetnames),
        "shot_count": len(rows),
        "scene_count": len(contract.scene_registry),
    }


def export_literary_script_html(
    contract: ProductionContract,
    out_path: Path | str,
    *,
    cinematography_plan: CinematicShotPlan | None = None,
    include_tech_badges: bool = True,
) -> dict[str, Any]:
    """Export a self-contained offline UTF-8 Literary Screenplay (.html) with Chưởng Thiên Huyền Lục UI & @media print."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = _build_shot_rows(contract, cinematography_plan)

    scenes_by_id: dict[str, SceneSpec] = {sc.scene_id: sc for sc in contract.scene_registry}
    rows_by_scene: dict[str, list[dict[str, Any]]] = {}
    ordered_scene_ids: list[str] = [sc.scene_id for sc in contract.scene_registry]
    for r in rows:
        rows_by_scene.setdefault(r["scene_id"], []).append(r)
        if r["scene_id"] not in ordered_scene_ids:
            ordered_scene_ids.append(r["scene_id"])

    esc = lambda v: html.escape(str(v or ""), quote=True)
    fps_val = contract.fps_num if contract.fps_den == 1 else round(contract.fps_num / contract.fps_den, 3)

    cast_chips = "".join(
        f"<span class='cast-chip'><strong>{esc(cid)}</strong> · {esc(cs.display_name)}"
        f"{' — ' + esc(cs.role) if cs.role else ''}</span>"
        for cid, cs in contract.character_registry.items()
    )

    scene_blocks: list[str] = []
    for idx, sc_id in enumerate(ordered_scene_ids, start=1):
        sc = scenes_by_id.get(sc_id)
        sc_num = sc.scene_num if sc else idx
        sc_title = sc.title if sc else sc_id
        sc_loc = sc.location_id if sc else ""
        sc_crowd = sc.crowd_state if sc else "unspecified"
        slug_parts = [f"SCENE {sc_num:02d}", sc_title.upper()]
        meta_parts = [p for p in (sc_loc.upper() if sc_loc else "", f"CROWD: {sc_crowd.upper()}") if p]
        slugline = " — ".join(slug_parts) + (f" [{' | '.join(meta_parts)}]" if meta_parts else "")

        shot_html_parts: list[str] = []
        for r in rows_by_scene.get(sc_id, []):
            badge_html = ""
            if include_tech_badges:
                swatches = "".join(
                    f"<span class='swatch' style='background:{esc(hx)}' title='{esc(hx)}'></span>"
                    for hx in r["color_palette_hex"]
                    if _valid_openpyxl_hex(hx)
                )
                badge_html = (
                    "<div class='tech-bar'>"
                    f"<span class='badge badge-shot'>{esc(r['shot_id'])}</span>"
                    f"<span class='badge badge-tc'>{esc(r['start_tc'])} · {r['duration_s']:.2f}s ({r['frames']}f)</span>"
                    f"<span class='badge badge-cam'>{esc(r['shot_size'])} · {esc(r['camera_movement'])}</span>"
                    f"<span class='badge badge-lens'>{esc(r['lens_dof'])}</span>"
                    f"<span class='palette-group' title='{esc(r['visual_cause'])}'>{swatches} "
                    f"<span class='hex-list'>{esc(', '.join(r['color_palette_hex']))}</span></span>"
                    "</div>"
                    f"<div class='visual-cause'>Visual Cause ({esc(r['emotion'])}): {esc(r['visual_cause'])}</div>"
                )

            action_html = (
                f"<p class='action'>{esc(r['action_beat'])}</p>" if r["action_beat"] else ""
            )

            dlg_blocks = []
            for d in r["dialogue_items"]:
                dlg_blocks.append(
                    "<div class='dialogue-block'>"
                    f"<div class='character-cue'>{esc(d['speaker'].upper())}</div>"
                    f"<div class='dialogue-line'>{esc(d['text'])}</div>"
                    "</div>"
                )
            t_out = str(r.get("transition_out") or "cut").upper().replace("_", " ")
            trans_html = f"<div class='transition'>{esc(t_out)} TO:</div>" if t_out and t_out != "CUT" else ""

            shot_html_parts.append(
                "<article class='shot-block'>"
                f"{badge_html}"
                f"{action_html}"
                f"{''.join(dlg_blocks)}"
                f"{trans_html}"
                "</article>"
            )

        scene_blocks.append(
            "<section class='scene-section'>"
            f"<h2 class='scene-slug'>{esc(slugline)}</h2>"
            f"{''.join(shot_html_parts) if shot_html_parts else '<p class=\"action muted\">No shots scheduled.</p>'}"
            "</section>"
        )

    doc_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{esc(contract.title)} — Literary Script</title>
<style>
  :root {{
    --bg-void: #050E0B;
    --bg-page: #081612;
    --bg-bar: #0C211B;
    --bg-card: #112E25;
    --emerald: #10B981;
    --emerald-bright: #34D399;
    --jade: #2DD4BF;
    --gold: #FBBF24;
    --ink: #E6F4EF;
    --muted: #8EB8AA;
    --border: rgba(16, 185, 129, 0.28);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 32px 16px;
    background: var(--bg-void);
    color: var(--ink);
    font-family: 'Courier Prime', 'Courier New', Courier, monospace;
    line-height: 1.55;
  }}
  .page {{
    max-width: 920px;
    margin: 0 auto;
    background: var(--bg-page);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 40px 56px;
    box-shadow: 0 20px 60px rgba(0, 0, 0, 0.55);
  }}
  .cover {{
    border-bottom: 2px solid var(--emerald);
    padding-bottom: 20px;
    margin-bottom: 28px;
  }}
  .cover h1 {{
    margin: 0 0 8px 0;
    color: var(--emerald-bright);
    font-size: 1.75rem;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }}
  .meta-grid {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px 18px;
    font-family: system-ui, -apple-system, sans-serif;
    font-size: 0.85rem;
    color: var(--muted);
    margin-bottom: 12px;
  }}
  .cast-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    font-family: system-ui, -apple-system, sans-serif;
    font-size: 0.8rem;
  }}
  .cast-chip {{
    background: var(--bg-bar);
    border: 1px solid var(--border);
    color: var(--ink);
    padding: 3px 10px;
    border-radius: 999px;
  }}
  .scene-section {{
    margin-bottom: 30px;
  }}
  .scene-slug {{
    background: var(--bg-bar);
    border-left: 4px solid var(--emerald);
    color: var(--emerald-bright);
    padding: 8px 14px;
    font-size: 1rem;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    margin: 22px 0 14px 0;
  }}
  .shot-block {{
    padding: 10px 14px;
    margin-bottom: 14px;
    border-radius: 6px;
    background: rgba(12, 33, 27, 0.45);
    border: 1px solid rgba(45, 212, 191, 0.14);
  }}
  .tech-bar {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    font-family: system-ui, -apple-system, sans-serif;
    font-size: 0.76rem;
    margin-bottom: 6px;
  }}
  .badge {{
    padding: 2px 8px;
    border-radius: 4px;
    background: var(--bg-card);
    border: 1px solid var(--border);
    color: var(--jade);
  }}
  .badge-shot {{
    color: var(--gold);
    font-weight: 700;
  }}
  .palette-group {{
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border-radius: 4px;
    background: var(--bg-bar);
    border: 1px solid var(--border);
  }}
  .swatch {{
    display: inline-block;
    width: 11px;
    height: 11px;
    border-radius: 2px;
    border: 1px solid rgba(255, 255, 255, 0.35);
  }}
  .hex-list {{
    color: var(--muted);
    font-family: monospace;
  }}
  .visual-cause {{
    font-family: system-ui, -apple-system, sans-serif;
    font-size: 0.76rem;
    color: var(--muted);
    margin-bottom: 8px;
  }}
  .action {{
    margin: 8px 0 12px 0;
    color: var(--ink);
  }}
  .dialogue-block {{
    margin: 10px auto 14px auto;
    max-width: 72%;
    page-break-inside: avoid;
  }}
  .character-cue {{
    text-align: center;
    font-weight: 700;
    color: var(--gold);
    letter-spacing: 0.06em;
    margin-bottom: 2px;
  }}
  .dialogue-line {{
    padding: 0 18px;
    color: var(--ink);
  }}
  .transition {{
    text-align: right;
    font-weight: 700;
    color: var(--jade);
    margin-top: 8px;
  }}
  .muted {{ color: var(--muted); }}
  @media print {{
    body {{
      background: #FFFFFF !important;
      color: #111111 !important;
      padding: 0;
    }}
    .page {{
      max-width: 100%;
      background: #FFFFFF !important;
      border: none;
      box-shadow: none;
      padding: 12mm 16mm;
    }}
    .cover {{ border-bottom-color: #111111; }}
    .cover h1, .scene-slug, .character-cue, .transition, .action, .dialogue-line {{
      color: #111111 !important;
      background: transparent !important;
    }}
    .scene-slug {{
      border-left: 3px solid #111111;
      border-bottom: 1px solid #CCCCCC;
    }}
    .shot-block {{
      background: #FFFFFF !important;
      border: none;
      border-bottom: 1px dotted #DDDDDD;
      padding: 6px 0;
    }}
    .badge, .palette-group, .cast-chip {{
      background: #F5F5F5 !important;
      color: #222222 !important;
      border-color: #CCCCCC !important;
    }}
    .meta-grid, .visual-cause, .hex-list {{ color: #444444 !important; }}
  }}
</style>
</head>
<body>
  <main class="page">
    <header class="cover">
      <h1>{esc(contract.title)}</h1>
      <div class="meta-grid">
        <span><strong>Production ID:</strong> {esc(contract.production_id)}</span>
        <span><strong>Resolution:</strong> {contract.resolution.width}x{contract.resolution.height} ({esc(contract.resolution.aspect_ratio)})</span>
        <span><strong>FPS:</strong> {esc(fps_val)}</span>
        <span><strong>Runtime:</strong> {contract.target_duration_sec:.2f}s ({contract.target_duration_frames}f)</span>
        <span><strong>Contract Hash:</strong> <code>{esc(contract.contract_hash()[:16])}</code></span>
      </div>
      <div class="cast-row">{cast_chips}</div>
    </header>
    {''.join(scene_blocks)}
  </main>
</body>
</html>
"""

    tmp_out = out.with_suffix(out.suffix + ".tmp")
    tmp_out.write_text(doc_html, encoding="utf-8")
    tmp_out.replace(out)

    sha = compute_sha256(out)
    return {
        "ok": True,
        "format": "html",
        "path": str(out),
        "sha256": sha,
        "shot_count": len(rows),
        "scene_count": len(contract.scene_registry),
        "dialogue_line_count": len(contract.approved_dialogue_manifest),
    }


def export_preprod_package(
    contract: ProductionContract,
    out_dir: Path | str,
    *,
    cinematography_plan: CinematicShotPlan | None = None,
    prefix: str | None = None,
    formats: list[str] | None = None,
    include_tech_badges: bool = True,
) -> dict[str, Any]:
    """Export pre-production deliverables (.xlsx tech breakdown and/or .html literary script)."""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    raw_slug = prefix or contract.production_id or "production"
    safe_slug = sanitize_ascii_filename(raw_slug)
    if "." in safe_slug:
        safe_slug = Path(safe_slug).stem or "production"

    req_formats = [str(f).strip().lower() for f in (formats if formats is not None else ["xlsx", "html"])]
    allowed = {"xlsx", "html"}
    invalid = [f for f in req_formats if f not in allowed]
    if invalid or not req_formats:
        raise ValueError(f"Unsupported preprod export format(s): {invalid or req_formats}. Allowed: {sorted(allowed)}")

    exports: dict[str, dict[str, Any]] = {}
    if "xlsx" in req_formats:
        exports["xlsx"] = export_tech_breakdown_xlsx(
            contract,
            target_dir / f"{safe_slug}_tech_breakdown.xlsx",
            cinematography_plan=cinematography_plan,
        )
    if "html" in req_formats:
        exports["html"] = export_literary_script_html(
            contract,
            target_dir / f"{safe_slug}_literary_script.html",
            cinematography_plan=cinematography_plan,
            include_tech_badges=include_tech_badges,
        )

    return {
        "ok": True,
        "production_id": contract.production_id,
        "output_dir": str(target_dir),
        "exports": exports,
    }
