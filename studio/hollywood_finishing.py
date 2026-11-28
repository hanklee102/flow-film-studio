"""Stage 1 — Hollywood Finishing: OTIO Export, Transparent Title Cards, Seamless End Card & 35mm Grade.

Provides:
- `export_edl_to_otio`: converts EditDecisionList + ProductionContract into an
  OpenTimelineIO `.otio` timeline with picture, audio tracks, transitions, and scene markers.
- `render_opening_title_card`: transparent RGBA cinema serif typography overlay with
  subtle edge vignette so opening footage shines through the interior.
- `compute_seamless_end_card_timings`: overlaps fade-to-black with End Card alpha fade-in
  (`card_st < fade_black_st + fade_black_dur`) to eliminate dead black gaps.
- `build_resolve_35mm_grade_plan`: DaVinci Resolve node graph spec wired to
  `Kodak2383_Emulation` and `lamphouse` DCTLs.
- `build_ffmpeg_35mm_look_vf`: FFmpeg-native 35mm Kodak 2383 print emulation filtergraph.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import textwrap
from typing import Any
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .hollywood_arsenal import (
    DEFAULT_DCTLS_DIR,
    RESOLVE_DEFAULT_EXE,
    ensure_vendor_paths,
)

ensure_vendor_paths()

import opentimelineio as otio  # noqa: E402

__all__ = [
    "export_edl_to_otio",
    "export_edl_to_fcpxml",
    "render_opening_title_card",
    "compute_seamless_end_card_timings",
    "build_resolve_35mm_grade_plan",
    "build_ffmpeg_35mm_look_vf",
]


def _load_cinema_serif_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = (
        [
            win_fonts / "georgiab.ttf",
            win_fonts / "cambriab.ttf",
            win_fonts / "constanb.ttf",
            win_fonts / "timesbd.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
        ]
        if bold
        else [
            win_fonts / "georgia.ttf",
            win_fonts / "cambria.ttc",
            win_fonts / "constan.ttf",
            win_fonts / "times.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
        ]
    )
    for fp in candidates:
        if fp.is_file():
            try:
                return ImageFont.truetype(str(fp), size)
            except Exception:
                continue
    from .postprod import load_vi_font

    return load_vi_font(size, bold=bold)


def _media_ref_for_item(source_path: str, duration_frames: int, rate: float) -> otio.schema.MediaReference:
    if not source_path:
        return otio.schema.MissingReference()
    p = Path(source_path)
    try:
        uri = p.resolve().as_uri()
    except Exception:
        uri = str(p)
    avail_range = otio.opentime.TimeRange(
        start_time=otio.opentime.RationalTime(0, rate),
        duration=otio.opentime.RationalTime(max(1, duration_frames), rate),
    )
    return otio.schema.ExternalReference(target_url=uri, available_range=avail_range)


def _clip_from_timeline_item(it: Any, rate: float) -> otio.schema.Clip:
    in_f = int(it.source_in_frame)
    dur_f = max(1, int(it.timeline_duration_frames))
    raw_f = int(it.metadata.get("raw_source_frames") or max(int(it.source_out_frame), in_f + dur_f))
    clip = otio.schema.Clip(
        name=str(it.shot_id or it.item_id),
        media_reference=_media_ref_for_item(str(it.source_path or ""), raw_f, rate),
        source_range=otio.opentime.TimeRange(
            start_time=otio.opentime.RationalTime(in_f, rate),
            duration=otio.opentime.RationalTime(dur_f, rate),
        ),
        metadata={
            "item_id": it.item_id,
            "shot_id": it.shot_id,
            "track_id": it.track_id,
            "dialogue_line_ids": list(it.dialogue_line_ids),
            "transition_in": it.transition_in.to_dict(),
            "transition_out": it.transition_out.to_dict(),
            "camera_movement": it.metadata.get("camera_movement"),
            "lens": it.metadata.get("lens"),
            "scene_id": it.visual_continuity_constraints.get("scene_id"),
        },
    )
    return clip


def _available_handles_frames(clip: otio.schema.Clip) -> tuple[int, int]:
    """Return `(head_handle_frames, tail_handle_frames)` by comparing `available_range` vs `source_range`."""
    sr = clip.source_range
    if sr is None:
        return 0, 0
    try:
        ar = clip.available_range()
    except Exception:
        return 0, 0
    if ar is None:
        return 0, 0
    head_f = max(0, int(round((sr.start_time - ar.start_time).value)))
    tail_f = max(0, int(round((ar.end_time_exclusive() - sr.end_time_exclusive()).value)))
    return head_f, tail_f


def export_edl_to_otio(
    edl: Any,
    contract: Any | None,
    out_otio_path: Path | str,
) -> Path:
    """Export an EditDecisionList + ProductionContract into a handle-safe loadable .otio project."""
    from .edl_engine import EditDecisionList
    from .production_contract import ProductionContract

    edl_obj = EditDecisionList.load(edl) if isinstance(edl, (str, Path)) else edl
    contract_obj = (
        ProductionContract.load(contract)
        if isinstance(contract, (str, Path))
        else contract
    )

    rate = float(edl_obj.fps_num) / float(edl_obj.fps_den)
    timeline_name = contract_obj.title if contract_obj is not None else edl_obj.production_id
    timeline = otio.schema.Timeline(
        name=str(timeline_name or "FlowFilmStudioTimeline"),
        global_start_time=otio.opentime.RationalTime(0, rate),
        metadata={
            "production_id": edl_obj.production_id,
            "edl_version": edl_obj.edl_version,
            "edl_signature": edl_obj.edl_signature,
            "contract_hash": edl_obj.contract_hash,
            "fps_num": int(edl_obj.fps_num),
            "fps_den": int(edl_obj.fps_den),
        },
    )

    scene_titles: dict[str, str] = {}
    shot_scene_map: dict[str, str] = {}
    if contract_obj is not None:
        scene_titles = {sc.scene_id: sc.title for sc in contract_obj.scene_registry}
        shot_scene_map = {sh.shot_id: sh.scene_id for sh in contract_obj.shots}

    # V1 Picture Track + handle-clamped transitions + scene markers
    v1 = otio.schema.Track(name="V1_Picture", kind=otio.schema.TrackKind.Video)
    pic_items = edl_obj.tracks["picture"].items if "picture" in edl_obj.tracks else []
    otio_pic_clips = [_clip_from_timeline_item(it, rate) for it in pic_items]
    seen_scenes: set[str] = set()
    skipped_zero_handle: list[str] = []

    for idx, it in enumerate(pic_items):
        sc_id = str(
            it.visual_continuity_constraints.get("scene_id")
            or shot_scene_map.get(it.shot_id)
            or (it.shot_id.split("_")[0] if "_" in it.shot_id else "")
        )
        if sc_id and sc_id not in seen_scenes:
            seen_scenes.add(sc_id)
            sc_title = scene_titles.get(sc_id, sc_id)
            v1.markers.append(
                otio.schema.Marker(
                    name=f"{sc_id}: {sc_title}" if sc_title != sc_id else sc_id,
                    marked_range=otio.opentime.TimeRange(
                        start_time=otio.opentime.RationalTime(int(it.timeline_start_frame), rate),
                        duration=otio.opentime.RationalTime(1, rate),
                    ),
                    color=otio.schema.MarkerColor.CYAN,
                    metadata={"scene_id": sc_id, "shot_id": it.shot_id},
                )
            )

        cur_clip = otio_pic_clips[idx]
        if idx == 0 and it.transition_in.kind in {"crossfade", "dip_to_black", "fade_in"}:
            open_dur = int(it.transition_in.duration_frames or 0)
            if open_dur > 0:
                fade_in_f = min(open_dur, max(1, int(it.timeline_duration_frames) // 2))
                v1.append(
                    otio.schema.Transition(
                        name=f"{it.transition_in.kind}_{it.shot_id}",
                        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
                        in_offset=otio.opentime.RationalTime(0, rate),
                        out_offset=otio.opentime.RationalTime(fade_in_f, rate),
                        metadata={"kind": it.transition_in.kind, "opening_fade_in": True},
                    )
                )

        v1.append(cur_clip)

        # Place OTIO Transition strictly within real available media handles (zero Resolve handle errors)
        # P5.5 F-C7: Support all 7 P5 Katz transitions (blend dissolves + cut-point markers for overlap_action/graphic_match/spatial_match)
        _OTIO_BLEND_TRANSITIONS = {"crossfade", "dip_to_black", "fade_out", "dissolve", "match_dissolve", "soft_cut", "action_wipe"}
        _OTIO_KATZ_CUT_TRANSITIONS = {"overlap_action", "graphic_match", "spatial_match"}
        if idx + 1 < len(pic_items):
            nxt = pic_items[idx + 1]
            nxt_clip = otio_pic_clips[idx + 1]
            tr_kind = it.transition_out.kind if it.transition_out.kind != "cut" else nxt.transition_in.kind
            tr_dur = int(it.transition_out.duration_frames or nxt.transition_in.duration_frames or 0)
            ed_meta = dict(it.metadata.get("editorial_transition_meta") or {})
            if tr_kind in _OTIO_KATZ_CUT_TRANSITIONS:
                cut_frame = int(it.timeline_start_frame) + int(it.timeline_duration_frames)
                v1.markers.append(
                    otio.schema.Marker(
                        name=f"katz_{tr_kind}_{it.shot_id}",
                        marked_range=otio.opentime.TimeRange(
                            start_time=otio.opentime.RationalTime(cut_frame, rate),
                            duration=otio.opentime.RationalTime(max(1, int(ed_meta.get("overlap_action_frames") or 1)), rate),
                        ),
                        color=otio.schema.MarkerColor.YELLOW,
                        metadata={"kind": tr_kind, "shot_id": it.shot_id, "katz_transition": True, **ed_meta},
                    )
                )
            elif tr_kind in _OTIO_BLEND_TRANSITIONS and tr_dur > 0:
                _cur_head, cur_tail_h = _available_handles_frames(cur_clip)
                nxt_head_h, _nxt_tail = _available_handles_frames(nxt_clip)
                req_half = max(1, tr_dur // 2)
                safe_in = min(req_half, int(it.timeline_duration_frames) // 3, nxt_head_h)
                safe_out = min(req_half, int(nxt.timeline_duration_frames) // 3, cur_tail_h)
                if safe_in <= 0 and safe_out <= 0:
                    skipped_zero_handle.append(str(it.shot_id))
                else:
                    v1.append(
                        otio.schema.Transition(
                            name=f"{tr_kind}_{it.shot_id}",
                            transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
                            in_offset=otio.opentime.RationalTime(safe_in, rate),
                            out_offset=otio.opentime.RationalTime(safe_out, rate),
                            metadata={
                                "kind": tr_kind,
                                "fade_color": it.metadata.get("fade_color"),
                                "clamped_to_handles": (safe_in < req_half or safe_out < req_half),
                                **({"editorial_transition_meta": ed_meta} if ed_meta else {}),
                            },
                        )
                    )
        else:
            # Terminal clip fade-out to black dissolves inside final clip's source_range (out_offset=0 -> 0 handle needed)
            tr_kind_end = it.transition_out.kind
            tr_dur_end = int(it.transition_out.duration_frames or 0)
            if tr_kind_end in {"fade_out", "dip_to_black"} and tr_dur_end > 0:
                fade_out_f = min(tr_dur_end, max(1, int(it.timeline_duration_frames) // 2))
                v1.append(
                    otio.schema.Transition(
                        name=f"{tr_kind_end}_{it.shot_id}",
                        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
                        in_offset=otio.opentime.RationalTime(fade_out_f, rate),
                        out_offset=otio.opentime.RationalTime(0, rate),
                        metadata={
                            "kind": tr_kind_end,
                            "fade_color": it.metadata.get("fade_color"),
                            "terminal_fade_out": True,
                        },
                    )
                )

    v1.metadata["skipped_zero_handle_transitions"] = len(skipped_zero_handle)
    v1.metadata["skipped_transition_shots"] = skipped_zero_handle
    timeline.metadata["skipped_zero_handle_transitions"] = len(skipped_zero_handle)
    timeline.tracks.append(v1)

    # Audio Tracks (A1 Dialogue, A2 Room Tone, A3 SFX, A4 Music)
    audio_track_defs = (
        ("dialogue", "A1_Dialogue"),
        ("room_tone", "A2_RoomTone"),
        ("sfx", "A3_SFX"),
        ("music", "A4_Music"),
    )
    for edl_key, otio_name in audio_track_defs:
        a_track = otio.schema.Track(name=otio_name, kind=otio.schema.TrackKind.Audio)
        edl_tr = edl_obj.tracks.get(edl_key)
        if edl_tr and edl_tr.items:
            sorted_items = sorted(edl_tr.items, key=lambda x: (x.timeline_start_frame, x.item_id))
            cursor = 0
            for it in sorted_items:
                st_f = int(it.timeline_start_frame)
                if st_f > cursor:
                    a_track.append(
                        otio.schema.Gap(
                            source_range=otio.opentime.TimeRange(
                                start_time=otio.opentime.RationalTime(0, rate),
                                duration=otio.opentime.RationalTime(st_f - cursor, rate),
                            )
                        )
                    )
                    cursor = st_f
                clip = _clip_from_timeline_item(it, rate)
                a_track.append(clip)
                cursor = max(cursor, st_f + max(1, int(it.timeline_duration_frames)))
        timeline.tracks.append(a_track)

    out_path = Path(out_otio_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    otio.adapters.write_to_file(timeline, str(out_path))
    return out_path


def _fcpxml_time_str(frames: int, fps_num: int, fps_den: int) -> str:
    f = int(frames)
    if f == 0:
        return "0s"
    return f"{f * int(fps_den)}/{int(fps_num)}s"


def _file_uri_safe(source_path: str) -> str:
    if not source_path:
        return "file:///missing_media"
    if source_path.startswith("file://"):
        return source_path
    p = Path(source_path)
    try:
        return p.resolve().as_uri()
    except Exception:
        posix = str(p).replace("\\", "/").lstrip("/")
        return f"file:///{posix}"


def export_edl_to_fcpxml(
    edl: Any,
    contract: Any | None,
    out_fcpxml_path: Path | str,
) -> Path:
    """Export an EditDecisionList + ProductionContract into Final Cut Pro XML v1.10 (`.fcpxml`).

    Compatible with CapCut Desktop, DaVinci Resolve, and Final Cut Pro. Uses exact rational
    frame timing (`{frames * fps_den}/{fps_num}s`), Rec. 709 color space metadata, scene
    markers, multi-lane audio roles (`dialogue`, `music`, `effects`), and handle-safe dissolves.
    """
    from .edl_engine import EditDecisionList
    from .production_contract import ProductionContract

    edl_obj = EditDecisionList.load(edl) if isinstance(edl, (str, Path)) else edl
    contract_obj = (
        ProductionContract.load(contract)
        if isinstance(contract, (str, Path))
        else contract
    )

    fps_num = max(1, int(edl_obj.fps_num))
    fps_den = max(1, int(edl_obj.fps_den))
    w = int(contract_obj.resolution.width) if contract_obj is not None else 1920
    h = int(contract_obj.resolution.height) if contract_obj is not None else 1080
    sr = int(contract_obj.audio_delivery_spec.sample_rate) if contract_obj is not None else 48000
    ch = int(contract_obj.audio_delivery_spec.channels) if contract_obj is not None else 2
    project_title = str(
        (contract_obj.title if contract_obj is not None else edl_obj.production_id)
        or "FlowFilmStudioTimeline"
    )

    scene_titles: dict[str, str] = {}
    shot_scene_map: dict[str, str] = {}
    if contract_obj is not None:
        scene_titles = {sc.scene_id: sc.title for sc in contract_obj.scene_registry}
        shot_scene_map = {sh.shot_id: sh.scene_id for sh in contract_obj.shots}

    root = ET.Element("fcpxml", {"version": "1.10"})
    resources = ET.SubElement(root, "resources")

    fps_int = int(round(float(fps_num) / float(fps_den)))
    ET.SubElement(
        resources,
        "format",
        {
            "id": "r1",
            "name": f"FFVideoFormat{h}p{fps_int}",
            "frameDuration": f"{fps_den}/{fps_num}s",
            "width": str(w),
            "height": str(h),
            "colorSpace": "1-1-1 (Rec. 709)",
        },
    )

    asset_id_by_key: dict[tuple[str, bool], str] = {}
    asset_max_frames: dict[str, int] = {}
    next_res_idx = 2

    def _register_asset(src_path: str, name_hint: str, raw_frames: int, has_video: bool) -> str:
        nonlocal next_res_idx
        uri = _file_uri_safe(src_path)
        key = (uri, bool(has_video))
        req_f = max(1, int(raw_frames))
        if key in asset_id_by_key:
            rid = asset_id_by_key[key]
            if req_f > asset_max_frames.get(rid, 0):
                asset_max_frames[rid] = req_f
            return rid
        rid = f"r{next_res_idx}"
        next_res_idx += 1
        asset_id_by_key[key] = rid
        asset_max_frames[rid] = req_f
        uid = hashlib.md5(f"{edl_obj.production_id}:{rid}:{uri}".encode("utf-8")).hexdigest().upper()
        attrs = {
            "id": rid,
            "name": str(name_hint or rid),
            "uid": uid,
            "start": "0s",
            "duration": _fcpxml_time_str(req_f, fps_num, fps_den),
            "hasVideo": "1" if has_video else "0",
            "hasAudio": "1",
            "audioSources": "1",
            "audioChannels": str(ch),
            "audioRate": str(sr),
        }
        if has_video:
            attrs["format"] = "r1"
        asset_el = ET.SubElement(resources, "asset", attrs)
        ET.SubElement(
            asset_el,
            "media-rep",
            {"kind": "original-media", "src": uri},
        )
        return rid

    pic_items = list(edl_obj.tracks["picture"].items) if "picture" in edl_obj.tracks else []
    pic_res_ids: list[str] = []
    pic_raw_frames: list[int] = []
    for it in pic_items:
        in_f = int(it.source_in_frame)
        dur_f = max(1, int(it.timeline_duration_frames))
        raw_f = int(it.metadata.get("raw_source_frames") or max(int(it.source_out_frame), in_f + dur_f))
        pic_raw_frames.append(raw_f)
        rid = _register_asset(str(it.source_path or ""), str(it.shot_id or it.item_id), raw_f, has_video=True)
        pic_res_ids.append(rid)

    # Pre-register secondary audio tracks (external dialogue stems, music, room_tone, sfx)
    secondary_audio_specs: list[tuple[str, str, int, list[Any]]] = []
    audio_lane_defs = (
        ("dialogue", "dialogue", -1),
        ("music", "music", -2),
        ("room_tone", "dialogue.roomtone", -3),
        ("sfx", "effects", -4),
    )
    for tr_key, role_name, lane_idx in audio_lane_defs:
        tr = edl_obj.tracks.get(tr_key)
        if not tr or not tr.items:
            continue
        lane_entries: list[tuple[Any, str]] = []
        for ait in sorted(tr.items, key=lambda x: (x.timeline_start_frame, x.item_id)):
            if tr_key == "dialogue" and not ait.metadata.get("external_audio_overlay"):
                # Embedded clip audio is already carried on the primary picture asset-clip
                continue
            if not ait.source_path:
                continue
            a_in = int(ait.source_in_frame)
            a_dur = max(1, int(ait.timeline_duration_frames))
            a_raw = int(ait.metadata.get("raw_source_frames") or max(int(ait.source_out_frame), a_in + a_dur))
            arid = _register_asset(str(ait.source_path), str(ait.item_id), a_raw, has_video=False)
            lane_entries.append((ait, arid))
        if lane_entries:
            secondary_audio_specs.append((tr_key, role_name, lane_idx, lane_entries))

    # Refresh resource durations in case shared media had a longer span registered later
    for asset_el in resources.findall("asset"):
        aid = asset_el.get("id", "")
        if aid in asset_max_frames:
            asset_el.set("duration", _fcpxml_time_str(asset_max_frames[aid], fps_num, fps_den))

    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", {"name": "FlowFilmStudio"})
    project = ET.SubElement(event, "project", {"name": project_title})
    total_f = max(0, int(edl_obj.total_duration_frames))
    sequence = ET.SubElement(
        project,
        "sequence",
        {
            "format": "r1",
            "duration": _fcpxml_time_str(total_f, fps_num, fps_den),
            "tcStart": "0s",
            "tcFormat": "NDF",
            "audioLayout": "stereo" if ch == 2 else "mono",
            "audioRate": "48k" if sr == 48000 else f"{sr // 1000}k",
        },
    )
    spine = ET.SubElement(sequence, "spine")

    seen_scenes: set[str] = set()
    first_clip_el: ET.Element | None = None
    first_clip_in_f = 0
    first_clip_tl_f = 0

    for idx, it in enumerate(pic_items):
        in_f = int(it.source_in_frame)
        dur_f = max(1, int(it.timeline_duration_frames))
        tl_f = int(it.timeline_start_frame)
        clip_el = ET.SubElement(
            spine,
            "asset-clip",
            {
                "name": str(it.shot_id or it.item_id),
                "ref": pic_res_ids[idx],
                "offset": _fcpxml_time_str(tl_f, fps_num, fps_den),
                "duration": _fcpxml_time_str(dur_f, fps_num, fps_den),
                "start": _fcpxml_time_str(in_f, fps_num, fps_den),
                "tcFormat": "NDF",
                "audioRole": "dialogue",
            },
        )
        if first_clip_el is None:
            first_clip_el = clip_el
            first_clip_in_f = in_f
            first_clip_tl_f = tl_f

        sc_id = str(
            it.visual_continuity_constraints.get("scene_id")
            or shot_scene_map.get(it.shot_id)
            or (it.shot_id.split("_")[0] if "_" in it.shot_id else "")
        )
        if sc_id and sc_id not in seen_scenes:
            seen_scenes.add(sc_id)
            sc_title = scene_titles.get(sc_id, sc_id)
            ET.SubElement(
                clip_el,
                "marker",
                {
                    "start": _fcpxml_time_str(in_f, fps_num, fps_den),
                    "duration": _fcpxml_time_str(1, fps_num, fps_den),
                    "value": f"{sc_id}: {sc_title}" if sc_title != sc_id else sc_id,
                },
            )

        # Handle-safe spine <transition> only when BOTH outgoing tail handle & incoming head handle exist
        # P5.5 F-C7: Support all 7 P5 Katz transitions cleanly in FCPXML
        _FCPXML_BLEND_TRANSITIONS = {
            "crossfade": "Cross Dissolve",
            "dip_to_black": "Fade to Color",
            "fade_out": "Cross Dissolve",
            "dissolve": "Cross Dissolve",
            "match_dissolve": "Match Dissolve",
            "soft_cut": "Soft Cut Dissolve",
            "action_wipe": "Action Wipe",
        }
        _FCPXML_KATZ_CUT_TRANSITIONS = {"overlap_action", "graphic_match", "spatial_match"}
        if idx + 1 < len(pic_items):
            nxt = pic_items[idx + 1]
            tr_kind = it.transition_out.kind if it.transition_out.kind != "cut" else nxt.transition_in.kind
            tr_dur = int(it.transition_out.duration_frames or nxt.transition_in.duration_frames or 0)
            if tr_kind in _FCPXML_KATZ_CUT_TRANSITIONS:
                ed_meta = dict(it.metadata.get("editorial_transition_meta") or {})
                ov_f = int(ed_meta.get("overlap_action_frames") or 0)
                anchor = str(ed_meta.get("graphic_match_anchor") or ed_meta.get("spatial_match_vector") or "").strip()
                m_val = f"KATZ_{tr_kind.upper()}" + (f" ({ov_f}f)" if ov_f else "") + (f": {anchor}" if anchor else "")
                ET.SubElement(
                    clip_el,
                    "marker",
                    {
                        "start": _fcpxml_time_str(in_f + max(0, dur_f - 1), fps_num, fps_den),
                        "duration": _fcpxml_time_str(max(1, ov_f or 1), fps_num, fps_den),
                        "value": m_val,
                    },
                )
            elif tr_kind in _FCPXML_BLEND_TRANSITIONS and tr_dur >= 2:
                cur_tail_h = max(0, pic_raw_frames[idx] - (in_f + dur_f))
                nxt_head_h = max(0, int(nxt.source_in_frame))
                half_f = min(
                    tr_dur // 2,
                    dur_f // 3,
                    max(1, int(nxt.timeline_duration_frames)) // 3,
                    cur_tail_h,
                    nxt_head_h,
                )
                if half_f >= 1:
                    eff_dur = half_f * 2
                    cut_f = tl_f + dur_f
                    ET.SubElement(
                        spine,
                        "transition",
                        {
                            "name": _FCPXML_BLEND_TRANSITIONS[tr_kind],
                            "offset": _fcpxml_time_str(cut_f - half_f, fps_num, fps_den),
                            "duration": _fcpxml_time_str(eff_dur, fps_num, fps_den),
                        },
                    )

    # Attach secondary audio lanes to the anchor spine clip using FCPXML parent-local offset coordinates
    if first_clip_el is not None:
        for _tr_key, role_name, lane_idx, lane_entries in secondary_audio_specs:
            for ait, arid in lane_entries:
                a_tl = int(ait.timeline_start_frame)
                a_in = int(ait.source_in_frame)
                a_dur = max(1, int(ait.timeline_duration_frames))
                parent_local_offset = first_clip_in_f + (a_tl - first_clip_tl_f)
                ET.SubElement(
                    first_clip_el,
                    "asset-clip",
                    {
                        "name": str(ait.shot_id if ait.shot_id != "ALL" else ait.item_id),
                        "lane": str(lane_idx),
                        "offset": _fcpxml_time_str(parent_local_offset, fps_num, fps_den),
                        "ref": arid,
                        "duration": _fcpxml_time_str(a_dur, fps_num, fps_den),
                        "start": _fcpxml_time_str(a_in, fps_num, fps_den),
                        "audioRole": role_name,
                    },
                )

    ET.indent(root, space="  ")
    body_xml = ET.tostring(root, encoding="unicode")
    full_xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n{body_xml}\n'
    # Verify XML parses cleanly before writing
    ET.fromstring(body_xml)

    out_path = Path(out_fcpxml_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(full_xml, encoding="utf-8")
    return out_path


def render_opening_title_card(
    title: str,
    subtitle: str,
    out_png: Path | str,
    width: int = 1920,
    height: int = 1080,
) -> Path:
    """Render a transparent RGBA opening title overlay with subtle edge vignette & serif type."""
    w = max(320, int(width))
    h = max(180, int(height))
    out_path = Path(out_png)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Radial edge vignette: fully transparent interior (r <= 0.55) so opening footage shows clearly
    yy = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r = np.sqrt((xx * 0.85) ** 2 + (yy * 0.95) ** 2)
    vignette_alpha = np.clip((r - 0.55) / 0.65, 0.0, 1.0) ** 1.6
    alpha_ch = (vignette_alpha * 155.0).astype(np.uint8)

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[..., 0] = 6
    rgba[..., 1] = 10
    rgba[..., 2] = 9
    rgba[..., 3] = alpha_ch

    img = Image.fromarray(rgba, mode="RGBA")
    shadow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    text_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow_layer)
    t_draw = ImageDraw.Draw(text_layer)

    scale = h / 1080.0
    title_font = _load_cinema_serif_font(max(22, int(round(60 * scale))), bold=True)
    sub_font = _load_cinema_serif_font(max(14, int(round(28 * scale))), bold=False)

    title_str = (title or "FLOW FILM STUDIO").strip()
    title_lines = textwrap.wrap(title_str, width=32)[:2] or [title_str]

    cx = w // 2
    # Place title in upper-mid third (leaving dead-center pixel (w//2, h//2) transparent)
    line_heights: list[int] = []
    line_widths: list[int] = []
    for ln in title_lines:
        bb = t_draw.textbbox((0, 0), ln, font=title_font)
        line_widths.append(bb[2] - bb[0])
        line_heights.append(bb[3] - bb[1])

    gap = max(8, int(round(14 * scale)))
    total_title_h = sum(line_heights) + gap * max(0, len(title_lines) - 1)
    y_cur = max(int(h * 0.14), int(h * 0.44) - total_title_h)

    for ln, lw, lh in zip(title_lines, line_widths, line_heights):
        tx = cx - lw // 2
        s_draw.text((tx + 2, y_cur + 3), ln, font=title_font, fill=(0, 0, 0, 210))
        t_draw.text((tx, y_cur), ln, font=title_font, fill=(250, 245, 235, 255))
        y_cur += lh + gap

    # Subtle gold hairline rule below center-line
    rule_y = max(y_cur + int(round(18 * scale)), int(h * 0.54))
    rule_w = max(120, int(round(260 * scale)))
    t_draw.line([(cx - rule_w // 2, rule_y), (cx + rule_w // 2, rule_y)], fill=(235, 185, 105, 215), width=max(1, int(round(2 * scale))))

    if subtitle and subtitle.strip():
        sub_lines = textwrap.wrap(subtitle.strip(), width=54)[:2]
        sy = rule_y + int(round(22 * scale))
        for sln in sub_lines:
            bb = t_draw.textbbox((0, 0), sln, font=sub_font)
            sw = bb[2] - bb[0]
            sh = bb[3] - bb[1]
            sx = cx - sw // 2
            s_draw.text((sx + 1, sy + 2), sln, font=sub_font, fill=(0, 0, 0, 195))
            t_draw.text((sx, sy), sln, font=sub_font, fill=(235, 228, 214, 240))
            sy += sh + max(6, int(round(8 * scale)))

    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=max(2, int(round(6 * scale)))))
    img = Image.alpha_composite(img, shadow_layer)
    img = Image.alpha_composite(img, text_layer)
    img.save(out_path, format="PNG")
    return out_path


def compute_seamless_end_card_timings(
    final_start_sec: float,
    total_dur_sec: float,
    *,
    fade_black_dur: float = 0.45,
    card_fade_in: float = 0.40,
    card_fade_out: float = 0.38,
    overlap_sec: float = 0.22,
) -> dict[str, float]:
    """Compute overlapping fade-to-black & End Card alpha fade-in timings (zero black gap)."""
    total = float(total_dur_sec)
    final_st = max(0.0, min(float(final_start_sec), max(0.0, total - 1.5)))
    tail_avail = max(1.2, total - final_st)

    fb_dur = min(float(fade_black_dur), tail_avail * 0.22)
    fb_dur = max(0.20, fb_dur)

    if tail_avail >= 3.2:
        fb_st = max(final_st + 0.85, min(final_st + 1.35, total - 2.6))
    else:
        fb_st = final_st + tail_avail * 0.30

    ov = max(0.08, min(float(overlap_sec), fb_dur * 0.65))
    card_st = fb_st + fb_dur - ov
    card_len = max(0.6, total - card_st)
    c_in = min(float(card_fade_in), card_len * 0.42)
    c_out = min(float(card_fade_out), card_len * 0.35)
    c_out_st = max(c_in, card_len - c_out)

    return {
        "fade_black_st": round(fb_st, 4),
        "fade_black_dur": round(fb_dur, 4),
        "fade_black_end": round(fb_st + fb_dur, 4),
        "card_st": round(card_st, 4),
        "card_len": round(card_len, 4),
        "card_fade_in": round(c_in, 4),
        "card_fade_out": round(c_out, 4),
        "card_out_st": round(c_out_st, 4),
        "overlap_sec": round((fb_st + fb_dur) - card_st, 4),
        "black_gap_sec": 0.0,
    }


def build_ffmpeg_35mm_look_vf(
    *,
    intensity: float = 0.65,
    grain_strength: float = 5.0,
    warm_highlights: float = 0.04,
    cool_shadows: float = 0.035,
) -> str:
    """Build a valid FFmpeg 35mm Kodak 2383 print-inspired color & grain filterchain."""
    k = max(0.0, min(1.0, float(intensity)))
    g = max(0.0, min(20.0, float(grain_strength)))
    wh = round(float(warm_highlights) * k, 4)
    cs = round(float(cool_shadows) * k, 4)
    contrast = round(1.0 + 0.06 * k, 3)
    sat = round(1.0 + 0.04 * k, 3)

    # Filmic toe/shoulder curve + subtle Kodak 2383 cyan/teal shadow & amber highlight separation
    parts = [
        "curves=m='0/0.02 0.25/0.23 0.50/0.50 0.78/0.81 1/0.97'",
        f"colorbalance=rs={-cs:.4f}:gs={-cs * 0.25:.4f}:bs={cs:.4f}:rh={wh:.4f}:gh={wh * 0.35:.4f}:bh={-wh:.4f}",
        f"eq=contrast={contrast}:saturation={sat}:gamma=0.99",
    ]
    if g > 0.1:
        parts.append(f"noise=c0s={g:.1f}:c0f=t+u")
    return ",".join(parts)


def build_resolve_35mm_grade_plan(
    otio_path: Path | str,
    dctl_dir: Path | str = DEFAULT_DCTLS_DIR,
) -> dict[str, Any]:
    """Build DaVinci Resolve 35mm node graph spec using Kodak2383_Emulation & lamphouse DCTLs."""
    dctl_root = Path(dctl_dir)
    lamphouse_dir = dctl_root / "lamphouse"
    kodak_dir = dctl_root / "Kodak2383_Emulation"

    lamphouse_dctl = lamphouse_dir / "dctl" / "Lamphouse.dctl"
    answer_print_dctl = lamphouse_dir / "dctl" / "AnswerPrint.dctl"
    kodak_readme = kodak_dir / "README.md"
    discovered_dctls = (
        sorted(
            str(p)
            for p in dctl_root.rglob("*.dctl")
            if "templates" not in p.parts and "build" not in p.parts
        )
        if dctl_root.is_dir()
        else []
    )

    resolve_lut_dir = Path(r"C:\ProgramData\Blackmagic Design\DaVinci Resolve\Support\LUT")

    return {
        "otio_path": str(Path(otio_path)),
        "dctl_dir": str(dctl_root),
        "resolve_executable": str(RESOLVE_DEFAULT_EXE),
        "resolve_installed": RESOLVE_DEFAULT_EXE.is_file(),
        "resolve_lut_install_dir": str(resolve_lut_dir),
        "color_science": "DaVinci YRGB Color Managed / DaVinci Wide Gamut Intermediate",
        "discovered_dctls": discovered_dctls,
        "assets": {
            "kodak2383_emulation_dir": str(kodak_dir),
            "kodak2383_spec_present": kodak_readme.is_file(),
            "lamphouse_dctl": str(lamphouse_dctl),
            "lamphouse_dctl_present": lamphouse_dctl.is_file(),
            "answer_print_dctl": str(answer_print_dctl),
            "answer_print_dctl_present": answer_print_dctl.is_file(),
        },
        "node_graph": [
            {
                "node_index": 1,
                "label": "CST_Rec709_to_DWG",
                "plugin": "ResolveFX Color Space Transform",
                "params": {
                    "input_color_space": "Rec.709",
                    "input_gamma": "Gamma 2.4",
                    "output_color_space": "DaVinci Wide Gamut",
                    "output_gamma": "DaVinci Intermediate",
                },
            },
            {
                "node_index": 2,
                "label": "Exposure_Printer_Lights",
                "plugin": "Primaries Log Wheels",
                "params": {"purpose": "Shot-to-shot exposure & Kelvin balance matching"},
            },
            {
                "node_index": 3,
                "label": "Skin_Midtone_Protection",
                "plugin": "Qualifier + Parallel Node",
                "params": {"purpose": "Protect natural skin chroma under print contrast"},
            },
            {
                "node_index": 4,
                "label": "Kodak2383_Print_Chemistry",
                "plugin": "ResolveFX Color -> DCTL",
                "dctl_source": str(answer_print_dctl),
                "reference_spec": str(kodak_readme),
                "params": {
                    "negative": "VISION3 250D 5207",
                    "print_stock": "2383",
                    "subtractive_saturation": "Standard",
                    "split_toning": "Cyan/Teal shadows, Warm Amber midtones/highlights",
                },
            },
            {
                "node_index": 5,
                "label": "Lamphouse_35mm_Halation_Grain_DRT",
                "plugin": "ResolveFX Color -> DCTL (Final Output Node)",
                "dctl_source": str(lamphouse_dctl),
                "params": {
                    "input": "DaVinci WG / Intermediate",
                    "display": "Rec.709 2.4",
                    "look": "Classic",
                    "format": "35mm",
                    "halation": True,
                    "grain": True,
                },
            },
        ],
        "ffmpeg_fallback_vf": build_ffmpeg_35mm_look_vf(),
    }
