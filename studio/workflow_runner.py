"""Unified Zero-Omission End-to-End Workflow Runner for Flow Film Studio.

Connects all proven production modules into ONE deterministic pipeline so no new film project
can ever omit Cinematography Director knowledge (P5 Steven Katz A/I/L + Pos 1-10, 74 camera
movements, <=65% camera-level diversity, Optical Coupling, Anti-Zoom <=20%, Hero Visual Hooks),
Selective Blender Previz (4-Step Locked-Frame flow), 3-Wave Step 2A Reference Chains,
Hollywood Audio DSP (Demucs 48kHz -> Seed-VC Speech -> Room IR -> Living Foley -> BGM Fatigue),
Kodak 2383 Prestige Master Rendering, or Strict Independent Release Evaluation (QA_01..QA_12).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Mapping

from .artifact_registry import ArtifactRegistry
from .blackbox_audit import (
    create_inspection_proof_receipt,
    run_blackbox_postmaster_audit,
    verify_inspection_proof_receipt,
)
from .blender_previz import (
    audit_previz_geometry_safety,
    build_contained_blender_env,
    build_locked_frame_qc_checklist,
    build_muse_pa3_storyboard_prompt,
    classify_selective_blender_routes,
    compile_plan_to_3d_specs,
    evaluate_blender_video_ref_adherence,
    render_blender_previz_batch,
)
from .cinematography import (
    CinematographyDirector,
    CinematicShotPlan,
    SpatialContinuityEngine,
    audit_cinematography_variety,
    audit_fm18_multi_char_safety,
    compile_cinematic_muse_prompt,
    compile_storyboard_magnetism_prompt,
    plan_katz_shot_staging,
    resolve_three_char_eyelines,
    suggest_hero_visual_hooks,
)
from .cinematography.muse_preflight import (
    build_pairwise_raccord_strip,
    evaluate_first_frame_camera_fit,
    evaluate_provider_batch_readiness,
)
from .cinematography.prompt_compiler import audit_reverse_shot_location_refs
from .cinematography.qa import evaluate_clip_camera_motion, evaluate_strict_audio_policy
from .dept_handoff import (
    build_sound_blueprint,
    load_sound_blueprint,
    save_sound_blueprint,
    sign_department_handoff,
    sound_blueprint_to_mix_kwargs,
    verify_department_handoff,
)
from .dialogue_timing import audit_dramaturgy_and_subtext, audit_pacing_and_dead_air
from .edl_engine import (
    EditDecisionList,
    ShotMediaTimingInput,
    apply_cinematic_rhythm_and_jl_cuts,
    build_edl_from_contract,
)
from .hollywood_arsenal import probe_hollywood_arsenal
from .hollywood_audio import (
    apply_scene_room_reverb,
    audit_bgm_loop_fatigue,
    build_living_foley_tracks_from_edl,
    build_scene_room_ir,
    build_thematic_score_blueprint,
    extract_character_voice_reference,
    isolate_clean_dialogue_48k,
    unify_voice_timbre,
)
from .hollywood_finishing import (
    build_resolve_35mm_grade_plan,
    export_edl_to_fcpxml,
    export_edl_to_otio,
)
from .hollywood_qa import (
    audit_cast_voice_consistency,
    evaluate_atomic_clip_qc,
    extract_visual_scores_from_atomic_reports,
    resolve_contract_character_ref_map,
)
from .hollywood_repair import build_surgical_repair_plan
from .lipsync_qa import evaluate_lipsync_qa
from .master_validator import validate_final_master
from .muse_pool import validate_step2a_reference_spec_chains
from .postprod import assemble_from_edl
from .production_contract import ProductionContract, import_legacy_story_bible, validate_contract
from .release_manager import ReleaseManager
from .screen_inserts import render_screen_insert_clip
from .speaker_isolation import (
    SpeakerOwnershipSpec,
    compute_multi_face_risk,
    validate_consecutive_dialogue_uniqueness,
    validate_speaker_ownership,
)
from .speech_qc import evaluate_clip_speech_qc
from .visual_qc import evaluate_clip_motion_qc

__all__ = [
    "compile_preprod_from_contract",
    "run_selective_previz",
    "run_dept2_preflight",
    "prepare_gate2_storyboard_pack",
    "run_vfx_triage_from_gate4",
    "run_audio_master_pipeline",
    "render_cinema_master",
    "run_gate4_clip_qc",
    "evaluate_project_release",
    "sign_human_inspection_receipt",
    "sign_project_handoff",
]

PROTECTED_MASTER_FILENAMES: frozenset[str] = frozenset(
    {
        "THE_DATE_THAT_CHANGED_EVERYTHING_MASTER.mp4",
    }
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def _load_contract_from_project(project_dir: Path, contract_path: Path | str | None = None) -> tuple[ProductionContract, Path]:
    cpath = Path(contract_path) if contract_path else (project_dir / "production_contract.json")
    if not cpath.is_file():
        raise FileNotFoundError(f"Missing production_contract.json at {cpath}")
    raw = json.loads(cpath.read_text(encoding="utf-8"))
    if "production_id" in raw and "target_duration_frames" in raw:
        return ProductionContract.from_dict(raw), cpath
    return import_legacy_story_bible(cpath), cpath


def _infer_emotion_from_shot(
    shot: Any,
    scene_meta: Any,
    idx: int,
    total: int,
    shot_lines: list[Any] | None = None,
) -> tuple[str, float]:
    meta = dict(getattr(shot, "metadata", None) or {})
    line_emo = ""
    for ln in (shot_lines or []):
        em = str(getattr(ln, "emotion", "") or "").strip()
        if em:
            line_emo = em
            break
    raw_emo = str(meta.get("emotion") or meta.get("emotional_beat") or line_emo or "").strip().lower().replace("-", "_").replace(" ", "_")
    raw_int = meta.get("emotion_intensity")
    action_blob = " ".join(
        [
            raw_emo,
            str(getattr(shot, "action", "") or ""),
            str(getattr(scene_meta, "setting", "") or "") if scene_meta else "",
            str(getattr(scene_meta, "title", "") or "") if scene_meta else "",
        ]
    ).lower()

    if raw_emo in {
        "suspicion",
        "rising_tension",
        "confrontation",
        "shock",
        "discovery_betrayal",
        "power_shift",
        "emotional_vulnerability",
        "emotional_resolution",
        "panic",
        "grief",
        "tender_intimacy",
        "cold_authority",
        "triumph",
    }:
        emo = raw_emo
    elif any(k in action_blob for k in ("shock", "stunned", "gasp", "freeze", "sốc")):
        emo = "shock"
    elif any(k in action_blob for k in ("betray", "secret", "reveal", "deed", "notice", "phản bội", "hé lộ")):
        emo = "discovery_betrayal"
    elif any(k in action_blob for k in ("confront", "boardroom", "standoff", "accuse", "đối chất")):
        emo = "confrontation"
    elif any(k in action_blob for k in ("power", "command", "chairman", "stride", "quyền lực")):
        emo = "power_shift"
    elif any(k in action_blob for k in ("tear", "cry", "weep", "trembl", "heartbreak", "khóc", "tổn thương")):
        emo = "emotional_vulnerability"
    elif any(k in action_blob for k in ("spring", "smile", "embrace", "hug", "blossom", "peace", "warm", "hòa giải")):
        emo = "emotional_resolution"
    elif idx == total and total >= 3:
        emo = "emotional_resolution"
    else:
        emo = "rising_tension" if idx > max(1, total // 3) else "suspicion"

    if raw_int is not None and str(raw_int).strip() != "":
        try:
            intensity = max(0.2, min(1.0, float(raw_int)))
        except (TypeError, ValueError):
            intensity = 0.65
    else:
        intensity = 0.82 if emo in ("shock", "confrontation", "power_shift") else 0.62
    return emo, intensity


def _infer_is_interior(scene_spec: Any, scene_context: str) -> bool:
    blob = " ".join(
        [
            str(getattr(scene_spec, "setting", "") or "") if scene_spec else "",
            str(getattr(scene_spec, "location_id", "") or "") if scene_spec else "",
            str(scene_context or ""),
        ]
    ).upper()
    if "EXT." in blob or "_EXT" in blob or "EXTERIOR" in blob or "STREET" in blob or "BRIDGE" in blob or "AVENUE" in blob:
        if "INT." not in blob and "_INT" not in blob:
            return False
    return True


def _normalize_loc_ref_stem(location_id: str) -> str:
    """Avoid duplicate REF_LOC_LOC_* stems when location_id already begins with LOC_."""
    clean = str(location_id or "").strip().upper()
    if clean.startswith("LOC_"):
        clean = clean[4:]
    return clean or "MAIN_SET"


_SEASON_SUFFIX_RE = re.compile(
    r"_(SPRING|SUMMER|AUTUMN|FALL|WINTER|NIGHT|DUSK|DAWN|DAY|MORNING|SUNSET)$",
    flags=re.IGNORECASE,
)


_NON_NAME_PREFIX_TOKENS: frozenset[str] = frozenset(
    {
        "old",
        "young",
        "little",
        "big",
        "elder",
        "senior",
        "junior",
        "royal",
        "master",
        "madam",
        "madame",
        "lady",
        "lord",
        "duke",
        "duchess",
        "prince",
        "princess",
        "king",
        "queen",
        "captain",
        "major",
        "general",
        "colonel",
        "sir",
        "dr",
        "mr",
        "mrs",
        "ms",
        "miss",
        "professor",
        "father",
        "mother",
        "brother",
        "sister",
        "uncle",
        "aunt",
        "chief",
        "head",
        "grand",
        "saint",
        "junk",
        "stag",
        "guard",
        "the",
    }
)


_PLACE_NOUN_RE_PART = (
    r"(?:ATELIER|WORKSHOP|STUDY|OFFICE|SHOP|BAKERY|HOUSE|ESTATE|PALACE|CHAMBER|ROOM|ALLEY|SHED|MANOR|DOORSTEP|THRESHOLD|WINDOW|COTTAGE|STOREFRONT)"
)
_DELIVERS_LINE_ACTION_RE = re.compile(
    r"^\s*(?P<speaker>.+?)\s+delivers\s+line\s*\((?P<mood>[^)]+)\)\s*(?:in\s+.+?)?:\s*(?P<rest>.*)$",
    flags=re.IGNORECASE | re.DOTALL,
)
_SILENT_TEMPLATE_ACTION_RE = re.compile(
    r"^\s*Silent\s+cinematic\s+(?P<size>[a-z0-9_ -]+?)\s+beat\s*\((?P<tag>[^)]+)\)\s+featuring\s+(?P<who>.+?)\s+in\s+(?:EXT|INT)\..*$",
    flags=re.IGNORECASE | re.DOTALL,
)


def _format_name_list(names: list[str]) -> str:
    clean = [n.strip() for n in names if n and n.strip()]
    if not clean:
        return ""
    if len(clean) == 1:
        return clean[0]
    if len(clean) == 2:
        return f"{clean[0]} and {clean[1]}"
    return ", ".join(clean[:-1]) + f", and {clean[-1]}"


def _sanitize_text_for_visible_cast(
    text: str,
    *,
    visible_chars: list[str],
    all_char_ids: list[str],
    char_reg: Mapping[str, Mapping[str, Any]],
    possessive_place_fallback: str = "the master's",
    person_fallback: str = "an off-screen figure",
) -> str:
    """Prevent OFFSCREEN_CHARACTER_LEAK cleanly without robotic phrasing or mangling place titles."""
    out = str(text or "")
    if not out:
        return out
    vis_set = {str(c).strip().upper() for c in visible_chars}
    for cid in all_char_ids:
        cu = str(cid).strip().upper()
        if not cu or cu in vis_set:
            continue
        tokens: list[str] = [cu]
        cname = str((char_reg.get(cu) or {}).get("name") or "").strip()
        if cname and len(cname) >= 3:
            tokens.append(cname)
            first_tok = cname.split()[0].strip().strip(".,;:")
            if (
                len(first_tok) >= 3
                and first_tok.upper() not in vis_set
                and first_tok.lower() not in _NON_NAME_PREFIX_TOKENS
            ):
                tokens.append(first_tok)
        for tok in sorted(set(tokens), key=len, reverse=True):
            if len(tok) < 3:
                continue
            # 1. Natural possessive place names (e.g. OTTO'S ATELIER -> THE TAILOR'S ATELIER)
            def _place_repl(m: re.Match[str]) -> str:
                noun = m.group(1)
                prefix = "the tailor's" if noun.lower() in {"atelier", "workshop", "threshold", "doorstep"} else possessive_place_fallback
                if noun.isupper():
                    return f"{prefix.upper()} {noun}"
                return f"{prefix} {noun}"

            out = re.sub(
                rf"\b{re.escape(tok)}(?:'s|’s)\s+({_PLACE_NOUN_RE_PART})\b",
                _place_repl,
                out,
                flags=re.IGNORECASE,
            )
            # 2. Possessive references to borrowed items/garments (e.g. "wearing Clara's white lambskin gloves")
            out = re.sub(rf"\b{re.escape(tok)}(?:'s|’s)\s+", "the gifted ", out, flags=re.IGNORECASE)
            # 3. Direct person mentions (preserve clean English prose)
            out = re.sub(rf"\bto\s+{re.escape(tok)}\b", "away", out, flags=re.IGNORECASE)
            out = re.sub(rf"\b{re.escape(tok)}\b", person_fallback, out, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", out).strip()


def _sanitize_acting_for_visible_cast(
    text: str,
    *,
    visible_chars: list[str],
    all_char_ids: list[str],
    char_reg: Mapping[str, Mapping[str, Any]],
    active_speaker_id: str | None = None,
    has_dialogue: bool = False,
) -> str:
    """Produce natural, leak-free acting direction without corrupting scene headings, dialogue quotes, or indirection speakers."""
    raw = str(text or "").strip()
    if not raw:
        return raw

    vis_upper = [str(c).strip().upper() for c in visible_chars if str(c).strip()]
    vis_names = [str((char_reg.get(c) or {}).get("name") or c) for c in vis_upper]
    spk_u = str(active_speaker_id or "").strip().upper()

    # 1. Dialogue template beats: avoid redundant dialogue echoing & offscreen speaker prefix corruption
    m_dlg = _DELIVERS_LINE_ACTION_RE.match(raw)
    if m_dlg:
        mood = m_dlg.group("mood").strip()
        if has_dialogue and spk_u and spk_u in vis_upper:
            spk_name = str((char_reg.get(spk_u) or {}).get("name") or spk_u)
            silent_names = [str((char_reg.get(c) or {}).get("name") or c) for c in vis_upper if c != spk_u]
            if silent_names:
                listen_verb = "listens" if len(silent_names) == 1 else "listen"
                return (
                    f"{spk_name} delivers the line ({mood}) with grounded physical restraint "
                    f"while {_format_name_list(silent_names)} {listen_verb} silently with lips closed."
                )
            return f"{spk_name} delivers the line ({mood}) with restrained micro-expressions and focused eyeline."
        # Indirection / off-screen dialogue: visible characters listen silently with sealed lips
        if vis_names:
            react_verb = "reacts" if len(vis_names) == 1 else "react"
            return (
                f"{_format_name_list(vis_names)} {react_verb} silently with lips completely sealed "
                f"while listening to the off-screen {mood} voice."
            )
        return f"Framing holds in quiet tension as the off-screen {mood} voice is heard."

    # 2. Silent template beats: lock cleanly to visible characters without trailing scene slug
    m_sil = _SILENT_TEMPLATE_ACTION_RE.match(raw)
    if m_sil:
        tag = m_sil.group("tag").strip()
        if vis_names:
            return (
                f"Silent dramatic beat ({tag}) featuring {_format_name_list(vis_names)} "
                f"holding natural pre-action stillness with lips closed."
            )
        return f"Silent atmospheric establishing beat ({tag}) with subtle natural environmental motion."

    # 3. Bespoke physical action prose: preserve full richness while cleanly preventing offscreen ID leaks
    # First collapse "and <excluded>" / "<excluded> and <excluded>" patterns gracefully when needed
    cleaned = _sanitize_text_for_visible_cast(
        raw,
        visible_chars=vis_upper,
        all_char_ids=all_char_ids,
        char_reg=char_reg,
        person_fallback="a shadowed figure outside",
    )
    cleaned = re.sub(
        r"\ba shadowed figure outside\s+and\s+a shadowed figure outside\b",
        "two shadowed figures outside",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def _sanitize_wardrobe_prose_for_cross_char_leaks(
    prose: str,
    *,
    owner_char_id: str,
    all_char_ids: list[str],
    char_reg: Mapping[str, Mapping[str, Any]],
) -> str:
    """Keep wardrobe descriptions crisp & consistent across shots without leaking another character's ID into solo shots."""
    return _sanitize_text_for_visible_cast(
        prose,
        visible_chars=[owner_char_id],
        all_char_ids=all_char_ids,
        char_reg=char_reg,
    )


def _load_reference_specs_index(ref_spec_path: Path) -> dict[str, Any]:
    """Read-only index of reference_specs.json (wave 0/1/2 char states, props, night/season locations, katz_floor_plans)."""
    empty: dict[str, Any] = {
        "raw": None,
        "char_state_ref_map": {},
        "prop_base_ref_map": {},
        "prop_variant_refs": {},
        "scene_axis_loc_ref_map": {},
        "scene_axis_bg_lock_map": {},
        "allowed_costume_transitions": None,
    }
    if not ref_spec_path.is_file():
        return empty
    try:
        raw = json.loads(ref_spec_path.read_text(encoding="utf-8"))
    except Exception:
        return empty
    if not isinstance(raw, dict):
        return empty

    char_state_ref_map: dict[tuple[str, str], str] = {}
    for item in raw.get("character_references") or []:
        if not isinstance(item, Mapping):
            continue
        cid = str(item.get("character_id") or "").strip().upper()
        rp = str(item.get("relative_path") or "").strip()
        if not rp and item.get("filename"):
            rp = f"00_references/{item['filename']}"
        if not cid or not rp:
            continue
        skeys = list(item.get("state_keys") or [])
        for sk_field in ("state_key", "wardrobe_state", "state"):
            sv = str(item.get(sk_field) or "").strip()
            if sv:
                skeys.append(sv)
        for sk in skeys:
            sku = str(sk).strip().upper()
            if sku:
                char_state_ref_map[(cid, sku)] = rp

    # Also index transitions from allowed_costume_transitions when present
    allowed_trans = raw.get("allowed_costume_transitions")
    if isinstance(allowed_trans, Mapping):
        for cid_k, spec in allowed_trans.items():
            if not isinstance(spec, Mapping):
                continue
            for tr in spec.get("transitions") or []:
                if isinstance(tr, Mapping) and tr.get("state_key") and tr.get("ref_path"):
                    char_state_ref_map.setdefault(
                        (str(cid_k).strip().upper(), str(tr["state_key"]).strip().upper()),
                        str(tr["ref_path"]).strip(),
                    )

    prop_base_ref_map: dict[str, str] = {}
    prop_variant_refs: dict[str, list[dict[str, Any]]] = {}
    for item in raw.get("prop_references") or []:
        if not isinstance(item, Mapping):
            continue
        pid = str(item.get("prop_id") or "").strip().upper()
        rp = str(item.get("relative_path") or "").strip()
        if not rp and item.get("filename"):
            rp = f"00_references/{item['filename']}"
        if not pid or not rp:
            continue
        wave = int(item.get("step2a_wave", item.get("wave", 0)) or 0)
        state_lbl = str(item.get("state_label") or item.get("state_key") or "").strip().upper()
        if wave == 0 or "STATE_A" in state_lbl or pid not in prop_base_ref_map:
            if wave == 0 or "STATE_A" in state_lbl:
                prop_base_ref_map[pid] = rp
            else:
                prop_base_ref_map.setdefault(pid, rp)
        if wave >= 1 or (state_lbl and "STATE_B" in state_lbl):
            prop_variant_refs.setdefault(pid, []).append(
                {
                    "relative_path": rp,
                    "state_label": state_lbl,
                    "description": str(item.get("description") or ""),
                }
            )

    scene_axis_loc_ref_map: dict[tuple[str, str], str] = {}
    scene_axis_bg_lock_map: dict[tuple[str, str], str] = {}
    for item in raw.get("location_references") or []:
        if not isinstance(item, Mapping):
            continue
        axis = str(item.get("axis") or "AXIS_A").strip().upper()
        rp = str(item.get("relative_path") or "").strip()
        if not rp and item.get("filename"):
            rp = f"00_references/{item['filename']}"
        if not rp:
            continue
        for sc in item.get("scene_ids") or []:
            scu = str(sc).strip().upper()
            if scu:
                scene_axis_loc_ref_map[(scu, axis)] = rp

    for fp in raw.get("katz_floor_plans") or []:
        if not isinstance(fp, Mapping):
            continue
        scu = str(fp.get("scene_id") or "").strip().upper()
        if not scu:
            continue
        if fp.get("axis_a_ref"):
            scene_axis_loc_ref_map[(scu, "AXIS_A")] = str(fp["axis_a_ref"]).strip()
        if fp.get("axis_b_ref"):
            scene_axis_loc_ref_map[(scu, "AXIS_B")] = str(fp["axis_b_ref"]).strip()
        if fp.get("axis_a_background_lock"):
            scene_axis_bg_lock_map[(scu, "AXIS_A")] = str(fp["axis_a_background_lock"]).strip()
        if fp.get("axis_b_background_lock"):
            scene_axis_bg_lock_map[(scu, "AXIS_B")] = str(fp["axis_b_background_lock"]).strip()

    return {
        "raw": raw,
        "char_state_ref_map": char_state_ref_map,
        "prop_base_ref_map": prop_base_ref_map,
        "prop_variant_refs": prop_variant_refs,
        "scene_axis_loc_ref_map": scene_axis_loc_ref_map,
        "scene_axis_bg_lock_map": scene_axis_bg_lock_map,
        "allowed_costume_transitions": allowed_trans,
    }


def _resolve_prop_ref_path(
    prop_id: str,
    *,
    scene_id: str,
    shot_action: str,
    dialogue_text: str,
    active_wardrobe_keys: set[str],
    prop_base_ref_map: Mapping[str, str],
    prop_variant_refs: Mapping[str, list[dict[str, Any]]],
    contract_prop_map: Mapping[str, Any],
) -> str:
    """Resolve exact Wave-0 (State A) or Wave-1 (State B) prop ref path for a shot."""
    pid = str(prop_id or "").strip().upper()
    if not pid:
        return ""
    variants = prop_variant_refs.get(pid) or []
    cue_blob = " ".join(
        [
            str(scene_id or ""),
            str(shot_action or ""),
            str(dialogue_text or ""),
            " ".join(sorted(active_wardrobe_keys)),
        ]
    ).lower()
    if variants:
        for var in variants:
            lbl = str(var.get("state_label") or "").upper()
            vpath = str(var.get("relative_path") or "").strip()
            if not vpath:
                continue
            if "STAIN" in lbl and ("greta_stained" in cue_blob or "nitrate" in cue_blob or "stain" in cue_blob):
                return vpath
            if "MIDNIGHT" in lbl and ("midnight" in cue_blob or "chime" in cue_blob or "00:00" in cue_blob or scene_id.upper() == "SC18"):
                return vpath
            if "TORN" in lbl and any(k in cue_blob for k in ("torn", "tear", "rip", "splatter", "shred", "sc18")):
                return vpath
            if "UNROLLED" in lbl and any(k in cue_blob for k in ("unroll", "cracked", "reads", "sc19")):
                return vpath
            if ("BLACK" in lbl or "TARNISH" in lbl) and any(
                k in cue_blob for k in ("black", "tarnish", "poison", "moth", "cork", "sc11", "sc13", "sc17")
            ):
                return vpath
            if ("HEMLINE" in lbl or "SLASH" in lbl) and any(
                k in cue_blob for k in ("hemline", "slash", "lining", "inside-out", "inside out", "sc16")
            ):
                return vpath
            if ("GOLD_THREAD" in lbl or "RESTITCH" in lbl) and any(
                k in cue_blob for k in ("gold", "stitch", "unravel", "needle", "basting", "sc16", "sc18", "sc20")
            ):
                return vpath
    if pid in prop_base_ref_map:
        return str(prop_base_ref_map[pid])
    cprop = contract_prop_map.get(pid)
    if cprop is not None:
        rp = str(getattr(cprop, "reference_asset_path", "") or "").strip()
        if rp:
            return rp
    return f"00_references/REF_{pid}.png" if pid.startswith("PROP_") else f"00_references/REF_PROP_{pid}.png"


def _infer_room_preset(scene_spec: Any) -> str:
    blob = " ".join(
        [
            str(getattr(scene_spec, "setting", "") or "") if scene_spec else "",
            str(getattr(scene_spec, "title", "") or "") if scene_spec else "",
            str(getattr(scene_spec, "location_id", "") or "") if scene_spec else "",
        ]
    ).lower()
    if any(k in blob for k in ("ext", "street", "bridge", "avenue", "sidewalk", "outdoor", "plaza")):
        return "ext_night"
    if any(k in blob for k in ("lobby", "hall", "corridor", "stair", "cathedral", "marble", "atrium")):
        return "int_hallway"
    if any(k in blob for k in ("boardroom", "office", "legal", "penthouse", "car", "sedan")):
        return "int_office"
    return "int_dining"


def compile_preprod_from_contract(
    project_dir: Path | str,
    *,
    contract_path: Path | str | None = None,
    provider: str = "muse_video_default",
    cinematography_style: str = "prestige_drama",
    allow_experimental: bool = False,
    strict: bool = False,
    max_single_camera_level_ratio: float = 0.65,
    strict_voice_accent_lock: bool = True,
    compact_muse_mode: bool = False,
) -> dict[str, Any]:
    """Compile production_contract.json -> cinematography_plan + storyboard_specs + compiled_prompts.

    Guarantees 100% wiring of:
      1. Wave 5 dramaturgy & subtext audit (`audit_dramaturgy_and_subtext`)
      2. P5 Steven Katz Staging (`plan_katz_shot_staging`, `resolve_three_char_eyelines`, `enforce_katz_optical_coupling`)
      3. 74-Movement `CinematographyDirector.direct_film()` + Anti-Zoom (<=20%) + Power Angles (<=65% single level)
      4. 3 Hero Visual Hooks/scene (`suggest_hero_visual_hooks`)
      5. Mandatory audits (`audit_cinematography_variety`, `audit_fm18_multi_char_safety`, `SpatialContinuityEngine.validate_plan`)
      6. Selective Blender Previz route classification (`classify_selective_blender_routes`)
      7. Storyboard t=0 prompt compilation (`compile_storyboard_magnetism_prompt` with `camera_level` & `katz_staging`)
      8. Locked-Frame Step-3 Video I2V prompt compilation (`compile_cinematic_muse_prompt` with `enforce_locked_frame_step3=True`,
         `1920x1080`, `strictly`, `0%/50%/100%` screen-space timeline, `strict_voice_accent_lock=True`, `enable_visual_magnetism=True`)
      9. Step 2A Reference chain validation (`validate_step2a_reference_spec_chains`) when `reference_specs.json` exists.
    """
    proj = Path(project_dir).resolve()
    proj.mkdir(parents=True, exist_ok=True)
    contract, cpath = _load_contract_from_project(proj, contract_path=contract_path)

    fps = max(1, int(round(float(contract.fps_num) / float(max(1, contract.fps_den)))))
    width = int(contract.resolution.width)
    height = int(contract.resolution.height)
    aspect_ratio = str(contract.resolution.aspect_ratio or "16:9")

    # 1. Wave 5 Contract, Pacing & Dramaturgy Audit (1.1 screenwriter)
    contract_val = validate_contract(contract, strict_dramaturgy=strict)
    dram_rep = audit_dramaturgy_and_subtext(contract, strict=strict)
    pacing_rep = audit_pacing_and_dead_air(contract, strict=strict)

    # Build lookup maps from contract + read-only reference_specs.json index (if present)
    contract_meta = dict(getattr(contract, "metadata", None) or {})
    raw_wardrobe_states: dict[str, str] = {
        str(k).strip().upper(): str(v).strip()
        for k, v in (contract_meta.get("wardrobe_states") or {}).items()
        if str(k).strip() and str(v).strip()
    }
    shot_wardrobe_state_map: dict[str, dict[str, str]] = {}
    for sid_k, cmap in (contract_meta.get("shot_wardrobe_state") or {}).items():
        if isinstance(cmap, Mapping):
            shot_wardrobe_state_map[str(sid_k).strip()] = {
                str(ck).strip().upper(): str(sv).strip().upper()
                for ck, sv in cmap.items()
                if str(ck).strip() and str(sv).strip()
            }
    diegetic_text_shots: set[str] = {
        str(s).strip() for s in (contract_meta.get("diegetic_text_shots") or []) if str(s).strip()
    }
    contract_prop_objs = (
        list(contract.prop_registry.values())
        if isinstance(contract.prop_registry, Mapping)
        else list(contract.prop_registry)
    )
    contract_prop_map = {str(p.prop_id).strip().upper(): p for p in contract_prop_objs}

    ref_idx = _load_reference_specs_index(proj / "reference_specs.json")
    char_state_ref_map: dict[tuple[str, str], str] = ref_idx["char_state_ref_map"]
    prop_base_ref_map: dict[str, str] = ref_idx["prop_base_ref_map"]
    prop_variant_refs: dict[str, list[dict[str, Any]]] = ref_idx["prop_variant_refs"]
    scene_axis_loc_ref_map: dict[tuple[str, str], str] = ref_idx["scene_axis_loc_ref_map"]
    scene_axis_bg_lock_map: dict[tuple[str, str], str] = ref_idx["scene_axis_bg_lock_map"]

    scene_objs = list(contract.scene_registry.values()) if isinstance(contract.scene_registry, Mapping) else list(contract.scene_registry)
    scene_map = {sc.scene_id: sc for sc in scene_objs}
    char_objs = list(contract.character_registry.values()) if isinstance(contract.character_registry, Mapping) else list(contract.character_registry)
    char_reg: dict[str, dict[str, Any]] = {}
    all_char_ids: list[str] = []
    for ch in char_objs:
        cid = str(ch.character_id).strip().upper()
        all_char_ids.append(cid)
        cname = str(getattr(ch, "display_name", None) or getattr(ch, "name", None) or cid)
        vdesc = str(getattr(ch, "visual_description", "") or "")
        wardrobe = str(getattr(ch, "wardrobe", "") or "")
        vprof = str(getattr(ch, "voice_profile", "") or "")
        ref_path = str(getattr(ch, "reference_asset_path", None) or getattr(ch, "reference_image_path", "") or "")
        char_reg[cid] = {
            "character_id": cid,
            "name": cname,
            "visual_description": vdesc,
            "wardrobe": wardrobe,
            "voice_profile": vprof,
            "voice_accent": vprof,
            "reference_image_path": ref_path,
        }

    # Pre-compute cross-character-leak-safe wardrobe prose per (char_id, state_key) + default fallback state per character
    default_state_by_char: dict[str, str] = {}
    scene_char_wardrobe_state: dict[tuple[str, str], str] = {}
    for sh in contract.shots:
        sw = shot_wardrobe_state_map.get(sh.shot_id) or {}
        for cid, sk in sw.items():
            default_state_by_char.setdefault(cid, sk)
            scene_char_wardrobe_state.setdefault((sh.scene_id, cid), sk)
    for sk in raw_wardrobe_states:
        for cid in sorted(all_char_ids, key=len, reverse=True):
            if sk == cid or sk.startswith(f"{cid}_"):
                default_state_by_char.setdefault(cid, sk)
                break

    clean_wardrobe_prose_by_char_state: dict[tuple[str, str], str] = {}
    for cid in all_char_ids:
        for sk, prose in raw_wardrobe_states.items():
            if sk == cid or sk.startswith(f"{cid}_"):
                clean_wardrobe_prose_by_char_state[(cid, sk)] = _sanitize_wardrobe_prose_for_cross_char_leaks(
                    prose, owner_char_id=cid, all_char_ids=all_char_ids, char_reg=char_reg
                )
        if not char_reg[cid]["wardrobe"]:
            def_sk = default_state_by_char.get(cid, "")
            if def_sk and (cid, def_sk) in clean_wardrobe_prose_by_char_state:
                char_reg[cid]["wardrobe"] = clean_wardrobe_prose_by_char_state[(cid, def_sk)]
            elif def_sk and def_sk in raw_wardrobe_states:
                char_reg[cid]["wardrobe"] = _sanitize_wardrobe_prose_for_cross_char_leaks(
                    raw_wardrobe_states[def_sk], owner_char_id=cid, all_char_ids=all_char_ids, char_reg=char_reg
                )

    # Build continuity-safe allowed_costume_transitions covering both raw & sanitized wardrobe prose
    allowed_costume_transitions: dict[str, Any] | None = None
    raw_allowed = ref_idx["allowed_costume_transitions"]
    if isinstance(raw_allowed, Mapping):
        allowed_costume_transitions = {}
        for cid_k, spec in raw_allowed.items():
            cid_u = str(cid_k).strip().upper()
            if isinstance(spec, Mapping):
                new_spec = dict(spec)
                pairs = list(spec.get("costume_transition_pairs") or [])
                extra_pairs: list[list[str]] = []
                for pair in pairs:
                    if isinstance(pair, (list, tuple)) and len(pair) == 2:
                        c0 = _sanitize_wardrobe_prose_for_cross_char_leaks(
                            str(pair[0]), owner_char_id=cid_u, all_char_ids=all_char_ids, char_reg=char_reg
                        )
                        c1 = _sanitize_wardrobe_prose_for_cross_char_leaks(
                            str(pair[1]), owner_char_id=cid_u, all_char_ids=all_char_ids, char_reg=char_reg
                        )
                        extra_pairs.append([c0, c1])
                new_spec["costume_transition_pairs"] = pairs + extra_pairs
                allowed_costume_transitions[cid_u] = new_spec
            else:
                allowed_costume_transitions[cid_u] = spec

    # Dialogue lines indexed by line_id and shot_id
    lines_by_id = {ln.line_id: ln for ln in contract.approved_dialogue_manifest}
    lines_by_shot: dict[str, list[Any]] = {}
    for ln in contract.approved_dialogue_manifest:
        if getattr(ln, "shot_id", ""):
            lines_by_shot.setdefault(ln.shot_id, []).append(ln)

    # Pre-compute full scene character pool so Katz multi-char framing always knows co-present cast
    scene_char_pools: dict[str, list[str]] = {}
    for sh in contract.shots:
        pool = scene_char_pools.setdefault(sh.scene_id, [])
        for c in (getattr(sh, "character_ids", None) or getattr(sh, "characters", None) or []):
            cu = str(c).strip().upper()
            if cu and cu not in pool:
                pool.append(cu)
        sc_spec = scene_map.get(sh.scene_id)
        if sc_spec:
            for c in getattr(sc_spec, "characters", None) or []:
                cu = str(c).strip().upper()
                if cu and cu not in pool:
                    pool.append(cu)

    # 2. Build P5 Steven Katz shot inputs -> CinematographyDirector.direct_film()
    shot_inputs: list[dict[str, Any]] = []
    shot_backdrop_axis: dict[str, str] = {}
    shot_resolved_wardrobe_keys: dict[str, dict[str, str]] = {}
    shot_raw_action_map: dict[str, str] = {}
    shot_prop_ids_map: dict[str, list[str]] = {}
    last_known_wardrobe_key: dict[str, str] = {}
    last_known_wardrobe_key_in_scene: dict[tuple[str, str], str] = {}
    scene_shot_idx: dict[str, int] = {}
    scene_dlg_turn: dict[str, int] = {}
    scene_primary_speaker: dict[str, str] = {}
    scene_primary_subject: dict[str, str] = {}
    total_shots = len(contract.shots)

    for idx, sh in enumerate(contract.shots, start=1):
        sc_id = sh.scene_id
        sc_spec = scene_map.get(sc_id)
        sc_idx = scene_shot_idx.get(sc_id, 0)
        scene_shot_idx[sc_id] = sc_idx + 1
        shot_raw_action_map[sh.shot_id] = str(sh.action or "")
        shot_prop_ids_map[sh.shot_id] = [str(p).strip().upper() for p in (sh.prop_ids or []) if str(p).strip()]

        # Update running character wardrobe state tracker from contract metadata
        sh_ws = shot_wardrobe_state_map.get(sh.shot_id) or {}
        for cid_w, sk_w in sh_ws.items():
            last_known_wardrobe_key[cid_w] = sk_w
            last_known_wardrobe_key_in_scene[(sc_id, cid_w)] = sk_w

        sh_lines = [lines_by_id[lid] for lid in (sh.dialogue_line_ids or []) if lid in lines_by_id]
        if not sh_lines:
            sh_lines = list(lines_by_shot.get(sh.shot_id) or [])
        dialogue_text = " ".join(
            str(getattr(ln, "approved_text", None) or getattr(ln, "text", "") or "").strip()
            for ln in sh_lines
            if str(getattr(ln, "approved_text", None) or getattr(ln, "text", "") or "").strip()
        ).strip()
        speaker = str(sh_lines[0].speaker_id).strip().upper() if sh_lines and sh_lines[0].speaker_id else None
        has_dlg = bool(speaker and dialogue_text)
        dlg_turn = scene_dlg_turn.get(sc_id, 0)
        if has_dlg:
            scene_dlg_turn[sc_id] = dlg_turn + 1
            if sc_id not in scene_primary_speaker and speaker:
                scene_primary_speaker[sc_id] = speaker

        raw_char_list = getattr(sh, "character_ids", None) or getattr(sh, "characters", None) or []
        raw_chars = [str(c).strip().upper() for c in raw_char_list if str(c).strip()]
        scene_pool = list(scene_char_pools.get(sc_id) or raw_chars)
        if sc_id not in scene_primary_subject and raw_chars:
            scene_primary_subject[sc_id] = raw_chars[0]
        listener = next((c for c in scene_pool if c != speaker), "") if speaker else ""

        # Keep camera on the SAME side of the 180-degree line of action (`left_of_axis`) to prevent
        # illegal 180-degree axis crosses, while independently selecting reverse-angle backdrop plates
        # (`AXIS_A` vs `AXIS_B`) for alternating dialogue speakers AND silent POV reverse cuts (e.g. SC14).
        sh_meta = dict(getattr(sh, "metadata", None) or {})
        sh_meta_axis = str(sh_meta.get("axis_side") or "").strip()
        axis_side_val = sh_meta_axis or "left_of_axis"
        explicit_backdrop = str(sh_meta.get("backdrop_axis") or "").strip().upper()
        if explicit_backdrop in {"AXIS_A", "AXIS_B"}:
            backdrop_axis_val = explicit_backdrop
        elif sh_meta_axis.lower() == "right_of_axis":
            backdrop_axis_val = "AXIS_B"
        elif has_dlg and speaker and sc_id in scene_primary_speaker and speaker != scene_primary_speaker[sc_id]:
            backdrop_axis_val = "AXIS_B"
        elif (
            not has_dlg
            and len(scene_pool) >= 2
            and sc_id in scene_primary_subject
            and raw_chars
            and scene_primary_subject[sc_id] not in raw_chars
        ):
            backdrop_axis_val = "AXIS_B"
        else:
            backdrop_axis_val = "AXIS_A"
        shot_backdrop_axis[sh.shot_id] = backdrop_axis_val

        emo, emo_int = _infer_emotion_from_shot(sh, sc_spec, idx, total_shots, shot_lines=sh_lines)
        sides = dict(sh_meta.get("sides") or {})
        setting_txt = str(getattr(sc_spec, "setting", None) or getattr(sc_spec, "title", "") or "") if sc_spec else ""
        scene_ctx = "; ".join(p for p in [setting_txt, str(sh_meta.get("scene_context") or "")] if p)

        katz_dec = plan_katz_shot_staging(
            scene_characters=scene_pool,
            shot_characters=raw_chars or scene_pool[:1],
            active_speaker_id=speaker if has_dlg else None,
            has_dialogue=has_dlg,
            dialogue_turn_index=dlg_turn,
            shot_index_in_scene=sc_idx,
            beat_type=str(sh_meta.get("beat_type") or ""),
            emotion=emo,
            action=str(sh.action or ""),
            story_beat=str(getattr(sc_spec, "title", "") or sc_id) if sc_spec else sc_id,
            scene_context=scene_ctx,
            sides=sides,
            aspect_ratio=aspect_ratio,
        )
        visible = list(katz_dec.visible_characters)
        if listener and katz_dec.mode != "indirection":
            eye_info = resolve_three_char_eyelines(
                scene_pool[:3],
                sides,
                speaker=speaker or (visible[0] if visible else None),
                listener=listener,
                staging_pattern=katz_dec.staging_pattern,
            )
            eyeline = eye_info["eyeline_direction"]
            frame_third = eye_info["frame_third"]
            look_room_side = eye_info["look_room_side"]
        else:
            eyeline = katz_dec.eyeline_direction
            frame_third = katz_dec.frame_third
            look_room_side = katz_dec.look_room_side

        # Resolve per-shot character wardrobe state keys & clean wardrobe prose for every visible character
        costumes: dict[str, str] = {}
        resolved_sk_for_shot: dict[str, str] = {}
        for cid in visible:
            if cid not in char_reg:
                continue
            sk = (
                sh_ws.get(cid)
                or last_known_wardrobe_key_in_scene.get((sc_id, cid))
                or scene_char_wardrobe_state.get((sc_id, cid))
                or last_known_wardrobe_key.get(cid)
                or default_state_by_char.get(cid)
                or ""
            )
            if sk:
                resolved_sk_for_shot[cid] = sk
                w_prose = (
                    clean_wardrobe_prose_by_char_state.get((cid, sk))
                    or (
                        _sanitize_wardrobe_prose_for_cross_char_leaks(
                            raw_wardrobe_states[sk], owner_char_id=cid, all_char_ids=all_char_ids, char_reg=char_reg
                        )
                        if sk in raw_wardrobe_states
                        else ""
                    )
                    or str(char_reg[cid].get("wardrobe") or "")
                )
            else:
                w_prose = str(char_reg[cid].get("wardrobe") or "")
            costumes[cid] = w_prose
        shot_resolved_wardrobe_keys[sh.shot_id] = resolved_sk_for_shot

        safe_story_beat = _sanitize_text_for_visible_cast(
            str(getattr(sc_spec, "title", "") or sc_id) if sc_spec else sc_id,
            visible_chars=visible,
            all_char_ids=all_char_ids,
            char_reg=char_reg,
        )
        safe_acting = _sanitize_acting_for_visible_cast(
            str(sh.action or ""),
            visible_chars=visible,
            all_char_ids=all_char_ids,
            char_reg=char_reg,
            active_speaker_id=speaker if has_dlg else None,
            has_dialogue=has_dlg,
        )
        safe_scene_ctx = _sanitize_text_for_visible_cast(
            scene_ctx or f"35mm prestige cinema setting for {sc_id}",
            visible_chars=visible,
            all_char_ids=all_char_ids,
            char_reg=char_reg,
        )
        shot_inputs.append(
            {
                "shot_id": sh.shot_id,
                "scene_id": sc_id,
                "story_beat": safe_story_beat,
                "emotion": emo,
                "emotion_intensity": emo_int,
                "duration_frames": int(sh.planned_duration_frames),
                "active_speaker_id": speaker if has_dlg else None,
                "visible_characters": visible,
                "dialogue_line_ids": [ln.line_id for ln in sh_lines],
                "dialogue_text": dialogue_text,
                "scene_context": safe_scene_ctx,
                "acting_direction": safe_acting,
                "axis_side": axis_side_val,
                "eyeline_direction": eyeline,
                "lighting_direction": f"{sc_id}_key_consistent",
                "background_landmark": str(getattr(sc_spec, "location_id", "") or sc_id) if sc_spec else sc_id,
                "costume_state": costumes,
                "prop_state": list(sh.prop_ids or []),
                "shot_size_hint": katz_dec.shot_size,
                "katz_staging": katz_dec.to_dict(),
                "staging_pattern": katz_dec.staging_pattern,
                "staging_position": katz_dec.staging_position,
                "mobile_staging": katz_dec.mobile_staging,
                "indirection_mode": katz_dec.indirection_mode,
                "withheld_eyeline": katz_dec.withheld_eyeline,
                "frame_third": frame_third,
                "look_room_side": look_room_side,
                "target_listener_id": listener,
            }
        )

    director = CinematographyDirector(
        provider=provider,
        cinematography_style=cinematography_style,
        allow_experimental=allow_experimental,
    )
    plan = director.direct_film(
        production_id=contract.production_id,
        fps=fps,
        target_duration_frames=int(contract.target_duration_frames),
        shot_inputs=shot_inputs,
    )

    # 3. Hero Visual Hooks per scene + Cinematography Variety (<=65%) + FM-18 + Spatial Continuity + Selective Blender Routes
    hero_hooks_by_scene: dict[str, list[dict[str, Any]]] = {}
    seen_scenes: set[str] = set()
    for sh_spec in plan.shots:
        if sh_spec.scene_id in seen_scenes:
            continue
        seen_scenes.add(sh_spec.scene_id)
        sc_obj = scene_map.get(sh_spec.scene_id)
        is_ext = not _infer_is_interior(sc_obj, sh_spec.scene_context)
        hero_hooks_by_scene[sh_spec.scene_id] = suggest_hero_visual_hooks(
            sh_spec.scene_id,
            sh_spec.story_beat or sh_spec.scene_id,
            emotion=sh_spec.emotion,
            is_exterior=is_ext,
            scene_context=sh_spec.scene_context,
        )

    variety_audit = audit_cinematography_variety(
        plan,
        fps=float(fps),
        max_single_camera_level_ratio=max_single_camera_level_ratio,
        strict=strict,
    )
    fm18_audit = audit_fm18_multi_char_safety(plan.shots)
    continuity_audit = SpatialContinuityEngine(
        allowed_costume_transitions=allowed_costume_transitions
    ).validate_plan(plan.shots).to_dict()

    plan_dict = plan.to_dict()
    blender_report = classify_selective_blender_routes(plan_dict.get("shots") or [], skip_static_cameras=True)
    blender_route_by_shot = {d.shot_id: d.to_dict() for d in blender_report.decisions}

    plan_dict["generated_at"] = _utc_now()
    plan_dict["compiled_by"] = "studio.workflow_runner.compile_preprod_from_contract"
    plan_dict["hero_visual_hooks"] = hero_hooks_by_scene
    plan_dict["variety_audit"] = variety_audit
    plan_dict["fm18_audit"] = fm18_audit
    plan_dict["continuity_audit"] = continuity_audit
    plan_dict["blender_previz_routing"] = blender_report.to_dict()

    plan_path = _write_json(proj / "cinematography_plan.json", plan_dict)
    _write_json(proj / "cinematography_plan_v4.json", plan_dict)

    # 4. Compile Storyboard t=0 Specs (`storyboard_specs.json`) via compile_storyboard_magnetism_prompt + Katz + CAMERA_LEVEL_OPTICS_CUES
    previz_manifest_path = proj / "00_previz" / "previz_manifest.json"
    previz_by_shot: dict[str, dict[str, Any]] = {}
    if previz_manifest_path.is_file():
        try:
            pv_raw = json.loads(previz_manifest_path.read_text(encoding="utf-8"))
            for item in pv_raw.get("shots") or []:
                if isinstance(item, Mapping) and item.get("shot_id"):
                    previz_by_shot[str(item["shot_id"])] = dict(item)
        except Exception:
            previz_by_shot = {}

    # Compile lightweight 3D specs for all shots (powers locked-frame QC checklist + PA3 storyboard prompt on Blender shots)
    all_3d_by_shot: dict[str, Any] = {
        sp3d.shot_id: sp3d for sp3d in compile_plan_to_3d_specs(plan_dict.get("shots") or [], fps=fps)
    }
    blender_shot_dicts = [
        s for s in (plan_dict.get("shots") or []) if blender_route_by_shot.get(str(s.get("shot_id")), {}).get("uses_blender")
    ]
    blender_3d_by_shot: dict[str, Any] = {
        str(s.get("shot_id")): all_3d_by_shot[str(s.get("shot_id"))]
        for s in blender_shot_dicts
        if str(s.get("shot_id")) in all_3d_by_shot
    }

    storyboard_items: list[dict[str, Any]] = []
    compiled_video_items: list[dict[str, Any]] = []
    prompt_contradictions_total = 0

    for sh_spec in plan.shots:
        sc_obj = scene_map.get(sh_spec.scene_id)
        sc_id_u = str(sh_spec.scene_id).strip().upper()
        is_int = _infer_is_interior(sc_obj, sh_spec.scene_context)
        crowd_st = str(getattr(sc_obj, "crowd_state", None) or "unspecified") if sc_obj else "unspecified"
        visible = list(sh_spec.visible_characters or [])
        has_faces = bool(visible) and sh_spec.shot_size != "insert"
        resolved_sk = shot_resolved_wardrobe_keys.get(sh_spec.shot_id) or {}
        shot_costumes = dict(getattr(sh_spec.camera_continuity, "costume_state", None) or {})

        pose_bits: list[str] = []
        for cid in visible:
            cinfo = char_reg.get(cid, {})
            cname = cinfo.get("name") or cid
            cdesc = str(cinfo.get("visual_description") or "").strip()
            cward = str(shot_costumes.get(cid) or cinfo.get("wardrobe") or "").strip()
            detail_parts = [p for p in (cdesc, cward) if p]
            if detail_parts:
                pose_bits.append(f"{cname} ({'; '.join(detail_parts)})")
            else:
                pose_bits.append(cname)
        if pose_bits:
            pre_pose = "; ".join(pose_bits) + f". Pre-action stillness at t=0.0s with sealed closed lips; {sh_spec.acting_direction or 'quiet anticipation'}."
        else:
            pre_pose = f"Pure tactile still-life / establishing frame at t=0.0s stillness: {sh_spec.acting_direction or sh_spec.scene_context}."

        axis_tag = shot_backdrop_axis.get(sh_spec.shot_id) or (
            "AXIS_B" if str(sh_spec.camera_continuity.axis_side or "").strip().lower() == "right_of_axis" else "AXIS_A"
        )
        loc_id_for_ref = _normalize_loc_ref_stem(str(getattr(sc_obj, "location_id", "") or sh_spec.scene_id) if sc_obj else sh_spec.scene_id)
        loc_ref_resolved = (
            scene_axis_loc_ref_map.get((sc_id_u, axis_tag))
            or f"00_references/REF_LOC_{loc_id_for_ref}_{axis_tag}.png"
        )
        raw_bg_lock = (
            scene_axis_bg_lock_map.get((sc_id_u, axis_tag))
            or str(
                getattr(sh_spec, "reverse_shot_background_lock", None)
                or getattr(sh_spec.camera_continuity, "reverse_shot_background_lock", "")
                or ""
            )
            or f"{axis_tag} architectural background of {loc_id_for_ref} ({sh_spec.scene_context})"
        )
        # Sanitize background lock globally (empty visible set) so every shot on the same (scene_id, axis_tag)
        # shares the EXACT canonical background lock string (preventing false reverse-shot mismatch on same-axis pairs)
        # and never leaks any off-screen character ID into empty-plate architectural descriptions.
        rev_bg_lock = _sanitize_text_for_visible_cast(
            raw_bg_lock,
            visible_chars=[],
            all_char_ids=all_char_ids,
            char_reg=char_reg,
        )

        sb_scene_ctx_with_lock = f"{sh_spec.scene_context}. Reverse-Shot Background Lock: {rev_bg_lock}"
        sb_comp = compile_storyboard_magnetism_prompt(
            shot_id=sh_spec.shot_id,
            subject_and_pre_action_pose=pre_pose,
            scene_context=sb_scene_ctx_with_lock,
            emotion=sh_spec.emotion,
            shot_size=sh_spec.shot_size,
            camera_level=sh_spec.camera_level,
            aspect_ratio=aspect_ratio,
            crowd_state=crowd_st,
            is_interior=is_int,
            movement_id=sh_spec.camera_movement.movement_id,
            allow_diegetic_prop_text=(sh_spec.shot_id in diegetic_text_shots),
            has_visible_faces=has_faces,
            katz_staging=dict(sh_spec.katz_staging or {}),
        )
        route_info = blender_route_by_shot.get(sh_spec.shot_id, {})
        visible_ref_paths: list[str] = []
        resolved_char_ref_map: dict[str, str] = {}
        for cid in visible:
            if cid in char_reg:
                sk = resolved_sk.get(cid, "")
                rp = (
                    (char_state_ref_map.get((cid, sk)) if sk else None)
                    or str(char_reg[cid].get("reference_image_path") or f"00_references/REF_CHAR_{cid}.png")
                )
                resolved_char_ref_map[cid] = rp
                if rp not in visible_ref_paths:
                    visible_ref_paths.append(rp)
        # Attach shot prop references (State A base or narrative State B variants from reference_specs.json)
        active_w_keys = set(resolved_sk.values())
        for pid in shot_prop_ids_map.get(sh_spec.shot_id) or []:
            prp = _resolve_prop_ref_path(
                pid,
                scene_id=sh_spec.scene_id,
                shot_action=shot_raw_action_map.get(sh_spec.shot_id, ""),
                dialogue_text=sh_spec.audio.dialogue_text,
                active_wardrobe_keys=active_w_keys,
                prop_base_ref_map=prop_base_ref_map,
                prop_variant_refs=prop_variant_refs,
                contract_prop_map=contract_prop_map,
            )
            if prp and prp not in visible_ref_paths:
                visible_ref_paths.append(prp)
        if loc_ref_resolved not in visible_ref_paths:
            visible_ref_paths.append(loc_ref_resolved)

        sp3d_for_qc = all_3d_by_shot.get(sh_spec.shot_id)
        qc_checklist = (
            build_locked_frame_qc_checklist(
                sp3d_for_qc,
                locked_frame_path=(proj / "01_storyboard" / "frames" / f"{sh_spec.shot_id}.png"),
            )
            if sp3d_for_qc is not None
            else {}
        )
        sb_entry: dict[str, Any] = {
            "shot_id": sh_spec.shot_id,
            "scene_id": sh_spec.scene_id,
            "shot_size": sh_spec.shot_size,
            "camera_level": sh_spec.camera_level,
            "movement_id": sh_spec.camera_movement.movement_id,
            "visible_characters": visible,
            "visible_reference_paths": visible_ref_paths,
            "wardrobe_state_keys": dict(resolved_sk),
            "prop_ids": list(shot_prop_ids_map.get(sh_spec.shot_id) or []),
            "allow_diegetic_prop_text": bool(sh_spec.shot_id in diegetic_text_shots),
            "reverse_shot_background_lock": rev_bg_lock,
            "katz_staging": dict(sh_spec.katz_staging or {}),
            "uses_blender_previz": bool(route_info.get("uses_blender", False)),
            "previz_route": str(route_info.get("route") or "muse_pure_direct"),
            "storyboard_frame_path": f"01_storyboard/frames/{sh_spec.shot_id}.png",
            "prompt": sb_comp["prompt"],
            "pre_action_lint_ok": bool(sb_comp.get("ok")),
            "pre_action_issues": list(sb_comp.get("pre_action_issues") or []),
            "locked_frame_qc_checklist": qc_checklist,
        }
        if sh_spec.shot_id in blender_3d_by_shot:
            pv_still = str((previz_by_shot.get(sh_spec.shot_id) or {}).get("clean_t0") or f"00_previz/stills/{sh_spec.shot_id}_clean_t0.png")
            sb_entry["blender_t0_path"] = pv_still
            sb_entry["pa3_storyboard_prompt"] = build_muse_pa3_storyboard_prompt(
                blender_3d_by_shot[sh_spec.shot_id],
                blender_still_filename=Path(pv_still).name,
                location_ref_filename=Path(loc_ref_resolved).name,
                character_ref_map={k: Path(v).name for k, v in resolved_char_ref_map.items()},
                scene_action_description=sh_spec.acting_direction or sh_spec.scene_context,
                is_silent_or_t0_closed_mouth=True,
                eyeline_note=sh_spec.camera_continuity.eyeline_direction,
            )
        storyboard_items.append(sb_entry)

        # 5. Compile Locked-Frame Step-3 Video I2V Prompt (`compiled_prompts.json`)
        voice_lock = ""
        if sh_spec.active_speaker_id and sh_spec.active_speaker_id in char_reg:
            voice_lock = str(char_reg[sh_spec.active_speaker_id].get("voice_accent") or "").strip()
        if not voice_lock and sh_spec.audio.dialogue_text.strip():
            voice_lock = "en-US General American natural cinema voice"

        vid_comp = compile_cinematic_muse_prompt(
            sh_spec,
            fps=fps,
            character_registry=char_reg,
            all_film_character_ids=all_char_ids,
            audio_delivery_spec=contract.audio_delivery_spec,
            crowd_state=crowd_st,
            scene_spec=sc_obj,
            strict_aspect_ratio_lock=aspect_ratio,
            voice_accent_lock=voice_lock or None,
            strict_voice_accent_lock=bool(strict_voice_accent_lock and bool(sh_spec.audio.dialogue_text.strip())),
            reverse_shot_background_lock=rev_bg_lock,
            enable_visual_magnetism=True,
            compact_muse_mode=compact_muse_mode,
            enforce_locked_frame_step3=True,
            output_width=width,
            output_height=height,
        )
        prompt_contradictions_total += len(vid_comp.contradictions)
        dur_sec = max(4, int(round(sh_spec.camera_movement.duration_frames / max(1, fps))))
        compiled_video_items.append(
            {
                "shot_id": sh_spec.shot_id,
                "scene_id": sh_spec.scene_id,
                "aspect_ratio": aspect_ratio,
                "output_resolution": f"{width}x{height}",
                "duration_sec": dur_sec,
                "planned_duration_frames": int(sh_spec.camera_movement.duration_frames),
                "movement_id": sh_spec.camera_movement.movement_id,
                "camera_level": sh_spec.camera_level,
                "shot_size": sh_spec.shot_size,
                "active_speaker_id": sh_spec.active_speaker_id,
                "visible_characters": visible,
                "wardrobe_state_keys": dict(resolved_sk),
                "costume_state": shot_costumes,
                "reverse_shot_background_lock": rev_bg_lock,
                "first_frame": f"01_storyboard/frames/{sh_spec.shot_id}.png",
                "video_ref_mode": "i2v_first_frame",
                "ref_images": [],  # Step 3 Locked-Frame invariant: strictly 1 locked frame ONLY, 0 extra refs!
                "video_prompt": vid_comp.video_prompt,
                "prompt": vid_comp.video_prompt or vid_comp.full_prompt,
                "full_prompt": vid_comp.full_prompt,
                "negative_prompt": vid_comp.negative_prompt,
                "execution_route": vid_comp.execution_route,
                "contradictions": list(vid_comp.contradictions),
                "warnings": list(vid_comp.warnings),
                "prompt_sha256": vid_comp.prompt_sha256,
            }
        )

    sb_path = _write_json(
        proj / "storyboard_specs.json",
        {
            "production_id": contract.production_id,
            "title": contract.title,
            "generated_at": _utc_now(),
            "aspect_ratio": aspect_ratio,
            "shot_count": len(storyboard_items),
            "shots": storyboard_items,
            "items": storyboard_items,
        },
    )
    cp_path = _write_json(
        proj / "compiled_prompts.json",
        {
            "production_id": contract.production_id,
            "title": contract.title,
            "generated_at": _utc_now(),
            "aspect_ratio": aspect_ratio,
            "output_resolution": f"{width}x{height}",
            "locked_frame_step3_enforced": True,
            "shot_count": len(compiled_video_items),
            "total_contradictions": prompt_contradictions_total,
            "shots": compiled_video_items,
            "items": compiled_video_items,
        },
    )

    # 6. Speaker Isolation Plan (1.2 director-dp) + Crowd & 180-deg Reverse Ref Audits (1.3 art-designer)
    speaker_specs: list[SpeakerOwnershipSpec] = []
    speaker_rows: list[dict[str, Any]] = []
    speaker_valid_all = True
    for sh_spec in plan.shots:
        visible = list(sh_spec.visible_characters or [])
        spk = sh_spec.active_speaker_id
        has_dlg = bool(spk and sh_spec.audio.dialogue_text.strip())
        k_meta = dict(sh_spec.katz_staging or {})
        k_mode = str(k_meta.get("mode") or "")
        is_indirection = k_mode == "indirection" or (has_dlg and spk not in visible)
        silent_chars = [c for c in visible if (not has_dlg or c != spk)]
        if not has_dlg:
            st_type = "ESTABLISHING_SILENT" if not visible else "SILENT_REACTION"
        elif is_indirection:
            st_type = "OFFSCREEN_DIALOGUE"
        else:
            # Canonical FM-18 safe shot_type for single-speaker, Katz dirty_ots (`over_the_shoulder_occluded=True`),
            # and Katz depth two/three-shots (`katz_depth_staged=True`)
            st_type = "SINGLE_SPEAKER"
        sp_spec = SpeakerOwnershipSpec(
            shot_id=sh_spec.shot_id,
            shot_type=st_type,
            active_speaker_id=spk if has_dlg else None,
            visible_character_ids=tuple(visible),
            silent_character_ids=tuple(silent_chars),
            dialogue_line_ids=tuple(sh_spec.dialogue_line_ids or ()),
            camera_target=spk if (has_dlg and not is_indirection and spk) else (visible[0] if visible else ""),
            speaker_lip_sync_required=bool(has_dlg and not is_indirection),
            silent_character_mouth_motion="NONE",
            speaker_audio_source="OFFSCREEN" if is_indirection else ("ONSCREEN" if has_dlg else None),
            reaction_character=silent_chars[0] if silent_chars else None,
            framing=sh_spec.shot_size,
            over_the_shoulder_occluded=bool(
                k_mode == "dirty_ots"
                or sh_spec.shot_size in ("dirty_ots", "over_the_shoulder")
                or k_meta.get("over_the_shoulder_occluded")
            ),
            explicitly_approved_two_shot=bool(k_mode in ("depth_two_shot", "depth_three_shot") and len(visible) >= 2),
            katz_depth_staged=bool(k_mode in ("depth_two_shot", "depth_three_shot") or k_meta.get("katz_depth_staged")),
            staging_pattern=str(k_meta.get("staging_pattern") or ""),
            staging_position=k_meta.get("staging_position"),
            indirection_mode=str(k_meta.get("indirection_mode") or ("OFFSCREEN_DIALOGUE" if is_indirection else "")),
        )
        speaker_specs.append(sp_spec)
        s_val = validate_speaker_ownership(
            sp_spec,
            character_registry=contract.character_registry if isinstance(contract.character_registry, Mapping) else {c.character_id: c for c in contract.character_registry},
            dialogue_lines_by_id=lines_by_id,
        )
        m_risk = compute_multi_face_risk(sp_spec, speaker_count_in_lines=1 if has_dlg else 0)
        if not s_val.valid:
            speaker_valid_all = False
        speaker_rows.append(
            {
                "shot_id": sh_spec.shot_id,
                "spec": sp_spec.to_dict() if hasattr(sp_spec, "to_dict") else vars(sp_spec),
                "valid": bool(s_val.valid),
                "errors": list(getattr(s_val, "errors", None) or []),
                "warnings": list(getattr(s_val, "warnings", None) or []),
                "multi_face_risk": m_risk.to_dict() if hasattr(m_risk, "to_dict") else vars(m_risk),
            }
        )
    consecutive_dlg_audit = validate_consecutive_dialogue_uniqueness(speaker_specs)
    speaker_plan_path = _write_json(
        proj / "speaker_isolation_plan.json",
        {
            "production_id": contract.production_id,
            "generated_at": _utc_now(),
            "ok": bool(speaker_valid_all and consecutive_dlg_audit.get("ok", True)),
            "consecutive_dialogue_audit": consecutive_dlg_audit,
            "shots": speaker_rows,
        },
    )

    crowd_continuity_audit = SpatialContinuityEngine().validate_scene_crowd_continuity(
        plan.shots,
        prompts_by_shot={item["shot_id"]: item["prompt"] for item in compiled_video_items},
        scene_specs=scene_objs,
    ).to_dict()
    reverse_loc_ref_audit = audit_reverse_shot_location_refs(storyboard_items)

    # 7. Seal SoundBlueprint (`sound_blueprint.json` — 1.4 sound-architect) with pre-computed dramatic silence pockets
    sb_bp_path = proj / "sound_blueprint.json"
    sound_bp_preserved = False
    if sb_bp_path.is_file():
        try:
            load_sound_blueprint(proj, expected_contract_hash=contract.contract_hash(), verify_digest=True)
            sound_bp_preserved = True
        except Exception:
            sound_bp_preserved = False
    if not sound_bp_preserved:
        default_room = _infer_room_preset(scene_objs[0] if scene_objs else None)
        pre_score_bp = build_thematic_score_blueprint(contract)
        pre_pockets = list(pre_score_bp.get("recommended_silence_pockets") or [])
        sbp = build_sound_blueprint(contract, room_preset=default_room, silence_pockets=pre_pockets)
        sb_bp_path = save_sound_blueprint(proj, sbp)

    # 8. Bootstrap 3-Wave `reference_specs.json` (if missing) & Validate Step 2A Anchor Chains
    ref_chain_report: dict[str, Any] | None = None
    ref_spec_path = proj / "reference_specs.json"
    ref_specs_auto_bootstrapped = False
    if not ref_spec_path.is_file():
        auto_char_refs: list[dict[str, Any]] = []
        for ch in char_objs:
            cid = str(ch.character_id).strip().upper()
            cname = str(getattr(ch, "display_name", None) or getattr(ch, "name", None) or cid)
            vdesc = str(getattr(ch, "visual_description", "") or cname)
            rel_p = str(getattr(ch, "reference_asset_path", None) or f"00_references/REF_CHAR_{cid}.png")
            auto_char_refs.append(
                {
                    "character_id": cid,
                    "filename": Path(rel_p).name,
                    "relative_path": rel_p,
                    "wave": 0,
                    "prompt": (
                        f"35mm photorealistic neutral closed-mouth character portrait reference of {cname} ({vdesc}), "
                        f"clean natural studio lighting, sharp focus on facial features, single portrait frame (no split-screen), {aspect_ratio}."
                    ),
                }
            )
        prop_objs = (
            list(contract.prop_registry.values())
            if isinstance(contract.prop_registry, Mapping)
            else list(contract.prop_registry)
        )
        auto_prop_refs: list[dict[str, Any]] = []
        for pr in prop_objs:
            pid = str(pr.prop_id).strip().upper()
            rel_p = str(getattr(pr, "reference_asset_path", None) or f"00_references/REF_PROP_{pid}.png")
            auto_prop_refs.append(
                {
                    "prop_id": pid,
                    "filename": Path(rel_p).name,
                    "relative_path": rel_p,
                    "wave": 0,
                    "prompt": f"35mm photorealistic hero prop studio reference of {pr.name}: {pr.description}, clean tactile texture, {aspect_ratio}.",
                }
            )
        auto_loc_refs: list[dict[str, Any]] = []
        seen_locs: set[str] = set()
        # First pass: collect normalized unique locations so season variants can auto-anchor to base architectural plates
        ordered_locs: list[tuple[str, str, bool]] = []
        for sc in scene_objs:
            raw_loc = str(getattr(sc, "location_id", "") or sc.scene_id).strip().upper()
            loc_stem = _normalize_loc_ref_stem(raw_loc)
            if loc_stem in seen_locs:
                continue
            seen_locs.add(loc_stem)
            sc_desc = str(getattr(sc, "setting", None) or getattr(sc, "title", "") or loc_stem)
            needs_reverse = len(scene_char_pools.get(sc.scene_id) or []) >= 2
            ordered_locs.append((loc_stem, sc_desc, needs_reverse))

        loc_stems_present = {ls for ls, _, _ in ordered_locs}
        for loc_stem, sc_desc, needs_reverse in ordered_locs:
            axis_a_rel = f"00_references/REF_LOC_{loc_stem}_AXIS_A.png"
            base_stem = _SEASON_SUFFIX_RE.sub("", loc_stem)
            has_base_season = bool(base_stem and base_stem != loc_stem and base_stem in loc_stems_present)
            base_a_rel = f"00_references/REF_LOC_{base_stem}_AXIS_A.png" if has_base_season else ""
            base_b_rel = f"00_references/REF_LOC_{base_stem}_AXIS_B.png" if has_base_season else ""

            loc_a_entry: dict[str, Any] = {
                "location_id": loc_stem,
                "axis": "AXIS_A",
                "filename": Path(axis_a_rel).name,
                "relative_path": axis_a_rel,
                "wave": 1 if has_base_season else 0,
                "prompt": (
                    f"35mm prestige cinema season/time architectural variant (Axis A) of the exact same physical building in {Path(base_a_rel).name}: "
                    f"{sc_desc}, identical geometry and layout, no characters, {aspect_ratio}."
                    if has_base_season
                    else f"35mm prestige cinema empty architectural set plate (Axis A primary view) of {sc_desc}, no characters, realistic lighting and materials, {aspect_ratio}."
                ),
            }
            if has_base_season:
                loc_a_entry["anchor_ref"] = base_a_rel
                loc_a_entry["ref_images"] = [base_a_rel]
            auto_loc_refs.append(loc_a_entry)

            if needs_reverse:
                axis_b_rel = f"00_references/REF_LOC_{loc_stem}_AXIS_B.png"
                b_refs = [axis_a_rel, base_b_rel] if (has_base_season and any(ls == base_stem and nr for ls, _, nr in ordered_locs)) else [axis_a_rel]
                auto_loc_refs.append(
                    {
                        "location_id": loc_stem,
                        "axis": "AXIS_B",
                        "filename": Path(axis_b_rel).name,
                        "relative_path": axis_b_rel,
                        "anchor_ref": axis_a_rel,
                        "ref_images": b_refs,
                        "wave": 2 if has_base_season else 1,
                        "prompt": (
                            f"180-degree reverse angle (Axis B) of the exact same physical location anchored in {Path(axis_a_rel).name}: "
                            f"{sc_desc}, identical wall materials, architecture, fixtures, and time-of-day, no characters, {aspect_ratio}."
                        ),
                    }
                )
        _write_json(
            ref_spec_path,
            {
                "production_id": contract.production_id,
                "generated_at": _utc_now(),
                "aspect_ratio": aspect_ratio,
                "auto_bootstrapped": True,
                "character_references": auto_char_refs,
                "prop_references": auto_prop_refs,
                "location_references": auto_loc_refs,
            },
        )
        ref_specs_auto_bootstrapped = True

    if ref_spec_path.is_file():
        try:
            ref_raw = json.loads(ref_spec_path.read_text(encoding="utf-8"))
            if isinstance(ref_raw, dict):
                ref_chain_report = validate_step2a_reference_spec_chains(ref_raw, contract=contract)
        except Exception as exc:
            ref_chain_report = {"ok": False, "error": str(exc)}

    overall_ok = (
        bool(contract_val.valid)
        and (not strict or dram_rep.status != "FAIL")
        and (not strict or pacing_rep.status != "FAIL")
        and (not strict or variety_audit.get("status") != "FAIL")
        and bool(fm18_audit.get("ok", True))
        and (ref_chain_report is None or bool(ref_chain_report.get("ok", True)))
    )
    return {
        "ok": overall_ok,
        "production_id": contract.production_id,
        "contract_path": str(cpath),
        "cinematography_plan_path": str(plan_path),
        "storyboard_specs_path": str(sb_path),
        "compiled_prompts_path": str(cp_path),
        "speaker_isolation_plan_path": str(speaker_plan_path),
        "sound_blueprint_path": str(sb_bp_path),
        "reference_specs_path": str(ref_spec_path),
        "reference_specs_auto_bootstrapped": ref_specs_auto_bootstrapped,
        "shot_count": len(plan.shots),
        "blender_required_count": len(blender_shot_dicts),
        "muse_pure_direct_count": len(plan.shots) - len(blender_shot_dicts),
        "dramaturgy_status": dram_rep.status,
        "dramaturgy_issue_codes": list(dram_rep.issue_codes),
        "pacing_status": pacing_rep.status,
        "pacing_issue_codes": list(getattr(pacing_rep, "issue_codes", None) or []),
        "variety_status": variety_audit.get("status"),
        "variety_issue_codes": list(variety_audit.get("issue_codes") or []),
        "fm18_ok": bool(fm18_audit.get("ok", True)),
        "continuity_ok": bool(
            continuity_audit.get("status") != "FAIL" and int(continuity_audit.get("error_count", 0)) == 0
        ),
        "crowd_continuity_ok": bool(
            crowd_continuity_audit.get("status") != "FAIL" and int(crowd_continuity_audit.get("error_count", 0)) == 0
        ),
        "reverse_loc_ref_ok": bool(reverse_loc_ref_audit.get("ok", True)),
        "speaker_isolation_ok": bool(speaker_valid_all and consecutive_dlg_audit.get("ok", True)),
        "hero_hooks_scenes": len(hero_hooks_by_scene),
        "prompt_contradictions_total": prompt_contradictions_total,
        "step2a_ref_chain_report": ref_chain_report,
    }


def run_selective_previz(
    project_dir: Path | str,
    *,
    dry_run: bool = False,
    skip_static_cameras: bool = True,
) -> dict[str, Any]:
    """Wave 1C Selective Blender Previz: render ONLY shots that require 3D perspective/blocking lock."""
    proj = Path(project_dir).resolve()
    plan_path = proj / "cinematography_plan.json"
    if not plan_path.is_file():
        plan_path = proj / "cinematography_plan_v4.json"
    if not plan_path.is_file():
        raise FileNotFoundError(f"Missing cinematography_plan.json in {proj}. Run --compile-preprod first.")

    plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
    all_shots = list(plan_data.get("shots") or [])
    fps = int(plan_data.get("fps") or 24)
    route_rep = classify_selective_blender_routes(all_shots, skip_static_cameras=skip_static_cameras)
    selected_ids = {d.shot_id for d in route_rep.decisions if d.uses_blender}
    selected_shots = [s for s in all_shots if str(s.get("shot_id")) in selected_ids]

    previz_dir = proj / "00_previz"
    if not selected_shots:
        manifest = {
            "schema_version": "1.0.0",
            "generated_at": _utc_now(),
            "mode": "muse_pure_direct_all_skipped",
            "total_shots": len(all_shots),
            "blender_shot_count": 0,
            "shots": [],
        }
        mpath = _write_json(previz_dir / "previz_manifest.json", manifest)
        return {
            "ok": True,
            "skipped_all": True,
            "blender_shot_count": 0,
            "manifest_path": str(mpath),
        }

    specs = compile_plan_to_3d_specs(selected_shots, fps=fps)
    safety_reports = {sp.shot_id: audit_previz_geometry_safety(sp) for sp in specs}
    unsafe_shots = [sid for sid, rep in safety_reports.items() if not rep.get("ok", True)]
    env_preview = build_contained_blender_env()

    if dry_run:
        return {
            "ok": len(unsafe_shots) == 0,
            "dry_run": True,
            "total_shots": len(all_shots),
            "blender_shot_count": len(specs),
            "selected_shot_ids": [sp.shot_id for sp in specs],
            "unsafe_shots": unsafe_shots,
            "geometry_safety": safety_reports,
            "contained_env_root": env_preview.get("TEMP") or env_preview.get("TMP"),
        }

    batch_res = render_blender_previz_batch(specs, previz_dir)
    return {
        "ok": bool(batch_res.get("ok", True)) and len(unsafe_shots) == 0,
        "dry_run": False,
        "total_shots": len(all_shots),
        "blender_shot_count": len(specs),
        "unsafe_shots": unsafe_shots,
        "geometry_safety": safety_reports,
        "render_result": batch_res,
    }


def _discover_raw_clip_for_shot(project_dir: Path, shot_id: str) -> Path | None:
    raw_dir = project_dir / "03_raw_clips"
    candidates = [
        project_dir / "03_repaired_clips" / f"{shot_id}.mp4",
        raw_dir / f"{shot_id}.mp4",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    if raw_dir.is_dir():
        for found in raw_dir.rglob(f"{shot_id}*.mp4"):
            if found.is_file():
                return found
    return None


def _resolve_processed_dialogue_audio(project_dir: Path, shot_id: str) -> Path | None:
    """Resolve the highest-fidelity processed dialogue stem from Dept 3.1 (Room IR > Seed-VC > Demucs 48k)."""
    audio_dir = project_dir / "04_audio"
    for cand in (
        audio_dir / "dialogue_room_ir" / f"{shot_id}_room.wav",
        audio_dir / "dialogue_seedvc" / f"{shot_id}_vc.wav",
        audio_dir / "dialogue_clean_48k" / f"{shot_id}_clean.wav",
    ):
        if cand.is_file():
            return cand.resolve()
    return None


def _resolve_approved_bgm_wav(project_dir: Path, explicit_bgm: Path | str | None = None) -> Path | None:
    """Locate approved BGM WAV under 04_audio/ so render_cinema_master uses real score instead of synth fallback."""
    if explicit_bgm:
        p = Path(explicit_bgm)
        if p.is_file():
            return p.resolve()
    audio_dir = project_dir / "04_audio"
    for cand in (audio_dir / "bgm_master.wav", audio_dir / "bgm.wav", audio_dir / "score.wav"):
        if cand.is_file():
            return cand.resolve()
    return None


def _sync_processed_audio_into_edl(
    project_dir: Path,
    edl: EditDecisionList,
    edl_path: Path,
    *,
    bgm_path: Path | str | None = None,
    silence_pockets: list[Any] | None = None,
) -> dict[str, Any]:
    """Bind Dept 3.1 processed dialogue WAVs (Room IR / Seed-VC / Demucs), approved BGM, and intentional silence pockets into EDL tracks."""
    dlg_updated = 0
    dlg_track = edl.tracks.get("dialogue")
    if dlg_track is not None:
        for it in dlg_track.items:
            proc_w = _resolve_processed_dialogue_audio(project_dir, it.shot_id)
            if proc_w is not None:
                it.source_path = str(proc_w)
                it.metadata["external_audio_overlay"] = True
                it.metadata["processed_audio_stage"] = proc_w.parent.name
                dlg_updated += 1

    bgm_p = _resolve_approved_bgm_wav(project_dir, explicit_bgm=bgm_path)
    bgm_bound = False
    pockets_bound = 0
    mus_track = edl.tracks.get("music")
    if mus_track is not None and mus_track.items:
        if bgm_p is not None:
            mus_track.items[0].source_path = str(bgm_p)
            mus_track.items[0].metadata["approved_bgm_bound"] = True
            bgm_bound = True
        if silence_pockets:
            # Persist intentional_silence_pockets into EDL music metadata so blackbox_audit auto-whitelists them!
            norm_pockets: list[dict[str, Any]] = []
            for pk in silence_pockets:
                if isinstance(pk, Mapping):
                    norm_pockets.append(dict(pk))
                elif isinstance(pk, (list, tuple)) and len(pk) >= 2:
                    norm_pockets.append({"start_sec": float(pk[0]), "end_sec": float(pk[1])})
            if norm_pockets:
                mus_track.items[0].metadata["intentional_silence_pockets"] = norm_pockets
                pockets_bound = len(norm_pockets)

    if dlg_updated > 0 or bgm_bound or pockets_bound > 0:
        edl.sign()
        edl.save(edl_path)
    return {
        "external_dialogue_tracks_used": dlg_updated,
        "explicit_bgm_bound": bgm_bound,
        "explicit_bgm_path": str(bgm_p) if bgm_p else None,
        "intentional_silence_pockets_bound": pockets_bound,
    }


def _ensure_screen_insert_clips(project_dir: Path, contract: ProductionContract) -> list[str]:
    """Auto-render deterministic Pillow/FFmpeg clips for `screen_insert`/`programmatic_insert` shots skipped by Muse AI."""
    rendered: list[str] = []
    route_specs: dict[str, dict[str, Any]] = {}
    for cand in (project_dir / "compiled_prompts.json", project_dir / "storyboard_specs.json"):
        if not cand.is_file():
            continue
        try:
            raw = json.loads(cand.read_text(encoding="utf-8"))
        except Exception:
            continue
        for item in raw.get("shots") or raw.get("items") or []:
            if not isinstance(item, Mapping):
                continue
            sid = str(item.get("shot_id") or "").strip()
            er = str(item.get("execution_route") or "").strip().lower()
            if sid and er in ("screen_insert", "programmatic_insert", "ffmpeg_insert", "local_graphic"):
                route_specs.setdefault(sid, dict(item))
    if not route_specs:
        return rendered

    fps = max(1.0, float(contract.fps_num) / float(max(1, contract.fps_den)))
    w = int(contract.resolution.width)
    h = int(contract.resolution.height)
    shot_map = {sh.shot_id: sh for sh in contract.shots}
    raw_dir = project_dir / "03_raw_clips"
    raw_dir.mkdir(parents=True, exist_ok=True)

    for sid, item in route_specs.items():
        if _discover_raw_clip_for_shot(project_dir, sid) is not None:
            continue
        sh = shot_map.get(sid)
        dur_sec = (
            float(sh.planned_duration_frames) / fps
            if sh is not None and sh.planned_duration_frames > 0
            else float(item.get("duration_sec") or 2.6)
        )
        ins_meta = dict(item.get("screen_insert") or {}) if isinstance(item.get("screen_insert"), Mapping) else {}
        spec = {
            "kind": str(ins_meta.get("kind") or "phone_notification"),
            "title": str(ins_meta.get("title") or (sh.action[:80] if sh and sh.action else sid)),
            "body": str(ins_meta.get("body") or (sh.action if sh else item.get("prompt") or sid)),
            "time_label": str(ins_meta.get("time_label") or "02:00"),
            "accent": str(ins_meta.get("accent") or "emerald"),
            "duration_sec": max(1.5, min(6.0, dur_sec)),
        }
        out_mp4 = raw_dir / f"{sid}.mp4"
        render_screen_insert_clip(out_mp4, spec, width=w, height=h)
        rendered.append(sid)
    return rendered


def _load_or_build_edl(
    project_dir: Path,
    contract: ProductionContract,
    *,
    refresh_audio_sources: bool = False,
    bgm_path: Path | str | None = None,
) -> tuple[EditDecisionList, Path]:
    _ensure_screen_insert_clips(project_dir, contract)
    for cand in (
        project_dir / "05_master" / "edl.json",
        project_dir / "05_master" / "edit_decision_list.json",
        project_dir / "approved_timeline.edl.json",
    ):
        if cand.is_file():
            edl = EditDecisionList.load(cand)
            if refresh_audio_sources:
                _sync_processed_audio_into_edl(project_dir, edl, cand, bgm_path=bgm_path)
            return edl, cand

    reg_path = project_dir / "06_qa_reports" / "artifact_registry.json"
    if not reg_path.is_file():
        reg_path = project_dir / "artifact_registry.json"
    registry = ArtifactRegistry(reg_path)
    timing_inputs: dict[str, ShotMediaTimingInput] = {}
    for sh in contract.shots:
        rec = registry.get_approved_for_shot(contract.production_id, sh.shot_id, "video_clip")
        if rec is None:
            clip_p = _discover_raw_clip_for_shot(project_dir, sh.shot_id)
            if clip_p is not None:
                ing = registry.ingest_and_verify_media(
                    production_id=contract.production_id,
                    artifact_type="video_clip",
                    local_path=clip_p,
                    shot_id=sh.shot_id,
                    expected_duration_frames=sh.planned_duration_frames,
                    fps_num=contract.fps_num,
                    fps_den=contract.fps_den,
                )
                rec = registry.promote_artifact(ing.artifact_id) if ing.validation_status == "VERIFIED" else ing
        if rec is not None:
            ext_wav = _resolve_processed_dialogue_audio(project_dir, sh.shot_id)
            timing_inputs[sh.shot_id] = ShotMediaTimingInput(
                shot_id=sh.shot_id,
                asset=rec,
                external_dialogue_audio_path=str(ext_wav) if ext_wav else "",
            )

    resolved_bgm = _resolve_approved_bgm_wav(project_dir, explicit_bgm=bgm_path)
    edl = build_edl_from_contract(
        contract,
        timing_inputs,
        music_path=str(resolved_bgm) if resolved_bgm else "",
    )
    edl_out = project_dir / "05_master" / "edl.json"
    edl_out.parent.mkdir(parents=True, exist_ok=True)
    edl.save(edl_out)
    return edl, edl_out


def run_audio_master_pipeline(
    project_dir: Path | str,
    *,
    bgm_wav: Path | str | None = None,
    prefer_demucs: bool = True,
    enable_seed_vc: bool = True,
    enable_room_ir: bool = True,
    enable_living_foley: bool = True,
    strict_bgm: bool = True,
) -> dict[str, Any]:
    """Dept 3.1 Full Audio Pipeline: Demucs 48kHz -> Seed-VC Speech -> Room IR -> Living Foley -> BGM Fatigue Audit."""
    proj = Path(project_dir).resolve()
    contract, _ = _load_contract_from_project(proj)
    edl, edl_path = _load_or_build_edl(proj, contract)

    audio_dir = proj / "04_audio"
    stems_dir = audio_dir / "dialogue_clean_48k"
    vc_dir = audio_dir / "dialogue_seedvc"
    reverb_dir = audio_dir / "dialogue_room_ir"
    foley_dir = audio_dir / "living_foley"
    for d in (audio_dir, stems_dir, vc_dir, reverb_dir, foley_dir):
        d.mkdir(parents=True, exist_ok=True)

    scene_map = {sc.scene_id: sc for sc in contract.scene_registry}
    lines_by_id = {ln.line_id: ln for ln in contract.approved_dialogue_manifest}

    isolated_results: dict[str, Any] = {}
    speaker_clips: dict[str, list[Path]] = {}
    shot_clean_wavs: dict[str, Path] = {}

    # Step 1: Demucs htdemucs 48kHz clean dialogue isolation (zero aggressive noise gate)
    for sh in contract.shots:
        clip_p = _discover_raw_clip_for_shot(proj, sh.shot_id)
        if clip_p is None:
            continue
        out_wav = stems_dir / f"{sh.shot_id}_clean.wav"
        res = isolate_clean_dialogue_48k(
            clip_p,
            out_wav,
            sample_rate=48000,
            prefer_demucs=prefer_demucs,
            apply_cut_fades=True,
            fade_ms=30.0,
        )
        isolated_results[sh.shot_id] = res
        if out_wav.is_file():
            shot_clean_wavs[sh.shot_id] = out_wav
            sh_lines = [lines_by_id[lid] for lid in (sh.dialogue_line_ids or []) if lid in lines_by_id]
            if sh_lines and sh_lines[0].speaker_id:
                spk = str(sh_lines[0].speaker_id).strip().upper()
                speaker_clips.setdefault(spk, []).append(out_wav)

    # Step 2: Seed-VC Speech character voice reference extraction + timbre unification (f0_condition=False)
    voice_refs: dict[str, str] = {}
    seedvc_outputs: dict[str, str] = {}
    post_vc_speaker_clips: dict[str, list[Path]] = {}
    if enable_seed_vc and speaker_clips:
        for spk, wavs in sorted(speaker_clips.items()):
            ref_wav = audio_dir / f"voice_ref_{spk}.wav"
            try:
                if not ref_wav.is_file() or ref_wav.stat().st_size < 4096:
                    extract_character_voice_reference(wavs, ref_wav, target_sec=10.0, sample_rate=48000)
                voice_refs[spk] = str(ref_wav)
                for src_w in wavs:
                    sid = src_w.stem.replace("_clean", "")
                    dst_w = vc_dir / f"{sid}_vc.wav"
                    unify_voice_timbre(
                        src_w,
                        ref_wav,
                        dst_w,
                        backend="auto",
                        sample_rate=48000,
                        f0_condition=False,
                        preserve_exact_length=True,
                        apply_source_silence_mask=True,
                    )
                    if dst_w.is_file():
                        seedvc_outputs[sid] = str(dst_w)
                        shot_clean_wavs[sid] = dst_w
                        post_vc_speaker_clips.setdefault(spk, []).append(dst_w)
                    else:
                        post_vc_speaker_clips.setdefault(spk, []).append(src_w)
            except Exception as exc:
                voice_refs[spk] = f"error:{exc}"
                post_vc_speaker_clips.setdefault(spk, []).extend(wavs)

    # Step 3: Scene Room IR Convolution Reverb (matched per scene location)
    reverb_results: dict[str, Any] = {}
    if enable_room_ir and shot_clean_wavs:
        ir_presets_built: set[str] = set()
        for sh in contract.shots:
            src_w = shot_clean_wavs.get(sh.shot_id)
            if src_w is None or not src_w.is_file():
                continue
            preset = _infer_room_preset(scene_map.get(sh.scene_id))
            if preset not in ir_presets_built:
                build_scene_room_ir(room_preset=preset, sample_rate=48000)
                ir_presets_built.add(preset)
            out_rev = reverb_dir / f"{sh.shot_id}_room.wav"
            reverb_results[sh.shot_id] = apply_scene_room_reverb(
                src_w,
                out_rev,
                room_preset=preset,
                wet_mix=0.14,
                sample_rate=48000,
            )

    # Step 4: Load sealed SoundBlueprint (`1.4 sound-architect`) or build Thematic Score Blueprint + Living Foley
    sound_bp = None
    if (proj / "sound_blueprint.json").is_file():
        try:
            sound_bp = load_sound_blueprint(proj, expected_contract_hash=contract.contract_hash(), verify_digest=True)
        except Exception:
            sound_bp = None

    bp_pockets = list(sound_bp.silence_pockets) if sound_bp is not None else None
    score_blueprint = build_thematic_score_blueprint(contract, edl, silence_pockets=bp_pockets)
    foley_tracks: list[dict[str, Any]] = []
    if enable_living_foley:
        foley_tracks = build_living_foley_tracks_from_edl(edl, contract, foley_dir, sample_rate=48000)

    # Step 5: Cast Voice Consistency Audit (`QA_06G` — blocks timbre drift / pitch-bucket collapse)
    cast_voice_report: dict[str, Any] | None = None
    cast_voice_path: Path | None = None
    audit_clips = post_vc_speaker_clips if post_vc_speaker_clips else speaker_clips
    if audit_clips:
        cast_voice_report = audit_cast_voice_consistency(audit_clips)
        cast_voice_path = _write_json(audio_dir / "cast_voice_report.json", cast_voice_report)

    # Step 6: BGM Loop-Fatigue Audit (blocks 4-8s repetitive loops)
    bgm_candidate: Path | None = Path(bgm_wav) if bgm_wav else None
    if bgm_candidate is None:
        for cand in (audio_dir / "bgm_master.wav", audio_dir / "bgm.wav", audio_dir / "score.wav"):
            if cand.is_file():
                bgm_candidate = cand
                break
    bgm_audit: dict[str, Any] | None = None
    if bgm_candidate is not None and bgm_candidate.is_file():
        bgm_audit = audit_bgm_loop_fatigue(bgm_candidate, strict=strict_bgm)

    # Step 7: Sync processed Dept 3.1 audio stems + approved BGM directly into EDL so Master uses them!
    edl_audio_sync = _sync_processed_audio_into_edl(proj, edl, edl_path, bgm_path=bgm_candidate)

    receipt = {
        "schema_version": "1.2.0",
        "generated_at": _utc_now(),
        "production_id": contract.production_id,
        "edl_path": str(edl_path),
        "edl_audio_sync": edl_audio_sync,
        "sound_blueprint_loaded": sound_bp is not None,
        "isolated_dialogue_count": len(isolated_results),
        "voice_references": voice_refs,
        "seedvc_unified_count": len(seedvc_outputs),
        "room_reverb_count": len(reverb_results),
        "living_foley_count": len(foley_tracks),
        "living_foley_tracks": foley_tracks,
        "thematic_score_blueprint": score_blueprint,
        "recommended_silence_pockets": list(
            (sound_bp.silence_pockets if sound_bp is not None and sound_bp.silence_pockets else None)
            or score_blueprint.get("recommended_silence_pockets")
            or []
        ),
        "cast_voice_report_path": str(cast_voice_path) if cast_voice_path else None,
        "cast_voice_report": cast_voice_report,
        "bgm_path": str(bgm_candidate) if bgm_candidate else None,
        "bgm_fatigue_audit": bgm_audit,
        "ok": (
            (bgm_audit is None or bgm_audit.get("status") != "FAIL")
            and (cast_voice_report is None or cast_voice_report.get("status") != "FAIL")
        ),
    }
    receipt_path = _write_json(audio_dir / "audio_pipeline_receipt.json", receipt)
    receipt["receipt_path"] = str(receipt_path)
    return receipt


def run_dept2_preflight(
    project_dir: Path | str,
    *,
    provider_id: str = "muse_video_default",
    require_ascii_filenames: bool = True,
    strict_aspect_ratio_lock: bool = True,
    strict_cast_separation: bool = True,
) -> dict[str, Any]:
    """Dept 2.1 5-Pillar Preflight (`evaluate_provider_batch_readiness`) + Step 2A Reference Chain Lock."""
    proj = Path(project_dir).resolve()
    contract, _ = _load_contract_from_project(proj)
    reg_path = proj / "06_qa_reports" / "artifact_registry.json"
    registry = ArtifactRegistry(reg_path)

    ref_specs: dict[str, Any] | None = None
    ref_spec_p = proj / "reference_specs.json"
    if ref_spec_p.is_file():
        try:
            raw_rs = json.loads(ref_spec_p.read_text(encoding="utf-8"))
            if isinstance(raw_rs, dict):
                ref_specs = raw_rs
        except Exception:
            ref_specs = None

    # Resolve any existing 00_references location images keyed by scene_id
    scene_refs: dict[str, Path] = {}
    ref_dir = proj / "00_references"
    if ref_dir.is_dir():
        for sc in contract.scene_registry:
            loc_id = str(getattr(sc, "location_id", "") or sc.scene_id).strip()
            for cand in (
                ref_dir / f"REF_LOC_{loc_id}_AXIS_A.png",
                ref_dir / f"REF_LOC_{loc_id}.png",
                ref_dir / f"REF_LOC_{sc.scene_id}_AXIS_A.png",
            ):
                if cand.is_file():
                    scene_refs[sc.scene_id] = cand
                    break

    decision = evaluate_provider_batch_readiness(
        contract,
        work_dir=proj / "06_qa_reports" / "preflight_work",
        registry=registry,
        provider_id=provider_id,
        base_dir=proj,
        scene_reference_paths=scene_refs or None,
        allow_paid_calls=False,
        live_mode=False,
        require_ascii_filenames=require_ascii_filenames,
        strict_aspect_ratio_lock=strict_aspect_ratio_lock,
        strict_cast_separation=strict_cast_separation,
        reference_specs=ref_specs,
    )
    payload = decision.to_dict() if hasattr(decision, "to_dict") else vars(decision)
    out_p = _write_json(proj / "06_qa_reports" / "batch_readiness_decision.json", payload)
    payload["decision_path"] = str(out_p)
    payload["ok"] = str(payload.get("decision") or "").upper() == "APPROVED_FOR_BATCH"
    return payload


def prepare_gate2_storyboard_pack(project_dir: Path | str) -> dict[str, Any]:
    """Dept 2.1 -> Dept 4.1 Gate-2 Prep: First-Frame Camera Fit + Pairwise Raccord Strips."""
    proj = Path(project_dir).resolve()
    plan_p = proj / "cinematography_plan.json"
    if not plan_p.is_file():
        plan_p = proj / "cinematography_plan_v4.json"
    if not plan_p.is_file():
        raise FileNotFoundError(f"Missing cinematography_plan.json in {proj}. Run --compile-preprod first.")
    plan = CinematicShotPlan.from_dict(json.loads(plan_p.read_text(encoding="utf-8")))

    sb_prompts: dict[str, str] = {}
    sb_spec_p = proj / "storyboard_specs.json"
    if sb_spec_p.is_file():
        raw_sb = json.loads(sb_spec_p.read_text(encoding="utf-8"))
        for it in raw_sb.get("shots") or raw_sb.get("items") or []:
            if isinstance(it, Mapping) and it.get("shot_id"):
                sb_prompts[str(it["shot_id"])] = str(it.get("prompt") or "")

    frames_dir = proj / "01_storyboard" / "frames"
    ordered_frames: list[tuple[str, Path]] = []
    camera_fit_reports: dict[str, Any] = {}
    missing_frames: list[str] = []

    for sh_spec in plan.shots:
        fp = frames_dir / f"{sh_spec.shot_id}.png"
        if not fp.is_file():
            missing_frames.append(sh_spec.shot_id)
            continue
        ordered_frames.append((sh_spec.shot_id, fp))
        fit = evaluate_first_frame_camera_fit(
            sh_spec,
            start_frame_path=fp,
            start_frame_prompt=sb_prompts.get(sh_spec.shot_id, ""),
        )
        camera_fit_reports[sh_spec.shot_id] = fit.to_dict() if hasattr(fit, "to_dict") else vars(fit)

    strips_dir = proj / "01_storyboard" / "raccord_strips"
    raccord_entries = (
        build_pairwise_raccord_strip(ordered_frames, strips_dir)
        if len(ordered_frames) >= 2
        else []
    )
    raccord_dicts = [e.to_dict() if hasattr(e, "to_dict") else vars(e) for e in raccord_entries]
    fit_failures = [sid for sid, rep in camera_fit_reports.items() if str(rep.get("status") or "").upper() == "FAIL"]

    manifest = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "production_id": plan.production_id,
        "frames_found": len(ordered_frames),
        "missing_frames": missing_frames,
        "camera_fit_checked": len(camera_fit_reports),
        "camera_fit_failures": fit_failures,
        "camera_fit_reports": camera_fit_reports,
        "pairwise_raccord_count": len(raccord_dicts),
        "pairwise_raccord_strips": raccord_dicts,
        "ok": len(missing_frames) == 0 and len(fit_failures) == 0,
    }
    out_p = _write_json(proj / "01_storyboard" / "raccord_manifest.json", manifest)
    manifest["manifest_path"] = str(out_p)
    return manifest


def run_vfx_triage_from_gate4(project_dir: Path | str) -> dict[str, Any]:
    """Dept 3.3 VFX Repair Triage: probe RTX 3050 vs Colab offload & consume Gate-4 atomic reports BEFORE Master render."""
    proj = Path(project_dir).resolve()
    contract, _ = _load_contract_from_project(proj)
    arsenal = probe_hollywood_arsenal()

    repaired_dir = proj / "03_repaired_clips"
    repaired_dir.mkdir(parents=True, exist_ok=True)

    # Read Gate-4 atomic findings (`06_qa_reports/atomic_clip_reports.json`) and expand each defect into canonical `defect_code` records
    atomic_path = proj / "06_qa_reports" / "atomic_clip_reports.json"
    stage2_findings: list[dict[str, Any]] = []
    clips_checked = 0
    seen_finding_keys: set[tuple[str, str]] = set()

    def _add_finding(sid: str, code: str, metrics: Mapping[str, Any] | None = None) -> None:
        norm_code = str(code or "").strip().upper()
        if not norm_code:
            return
        fk = (str(sid), norm_code)
        if fk in seen_finding_keys:
            return
        seen_finding_keys.add(fk)
        stage2_findings.append(
            {
                "shot_id": str(sid),
                "scene_id": str(sid).split("_")[0] if "_" in str(sid) else "",
                "defect_code": norm_code,
                "code": norm_code,
                "status": "FAIL",
                "metrics": dict(metrics or {}),
                "clip_path": str(_discover_raw_clip_for_shot(proj, str(sid)) or ""),
            }
        )

    if atomic_path.is_file():
        raw_ar = json.loads(atomic_path.read_text(encoding="utf-8"))
        ar_map = raw_ar.get("atomic_clip_reports") if isinstance(raw_ar.get("atomic_clip_reports"), dict) else raw_ar
        if isinstance(ar_map, dict):
            clips_checked = len(ar_map)
            for sid, rep in ar_map.items():
                if not isinstance(rep, Mapping):
                    continue
                codes: list[str] = [str(c) for c in (rep.get("issue_codes") or []) if str(c).strip()]
                motion_sub = rep.get("motion") if isinstance(rep.get("motion"), Mapping) else {}
                codes.extend(str(c) for c in (motion_sub.get("issue_codes") or []) if str(c).strip())
                if not codes and not rep.get("ok", True):
                    codes.append(str(rep.get("defect_code") or "ATOMIC_CLIP_FAIL"))
                for c in codes:
                    _add_finding(str(sid), c, metrics=rep)

        # Also inspect sibling Gate-4 motion, cinematography & lipsync findings in the same file
        for sid, mrep in (raw_ar.get("motion_qc_reports") or {}).items():
            if isinstance(mrep, Mapping):
                for c in (mrep.get("issue_codes") or []):
                    _add_finding(str(sid), str(c), metrics=mrep)
        for sid, lrep in (raw_ar.get("lipsync_reports") or {}).items():
            if isinstance(lrep, Mapping) and str(lrep.get("status") or "").upper() == "FAIL":
                _add_finding(str(sid), "LIPSYNC_MISMATCH", metrics=lrep)
        for sid, crep in (raw_ar.get("cinematography_reports") or {}).items():
            if isinstance(crep, Mapping):
                for c in (crep.get("issue_codes") or []):
                    _add_finding(str(sid), str(c), metrics=crep)

    repair_plan = build_surgical_repair_plan(
        {"findings": stage2_findings},
        out_plan_json=repaired_dir / "vfx_repair_plan.json",
    )
    repairs_required = len(repair_plan.get("actions") or repair_plan.get("local_repair_jobs") or repair_plan.get("colab_offload_jobs") or stage2_findings)
    receipt = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "production_id": contract.production_id,
        "gate4_report_present": atomic_path.is_file(),
        "clips_checked": clips_checked,
        "repairs_required": repairs_required,
        "status": "CLEAN" if repairs_required == 0 else "REPAIRS_PLANNED",
        "cuda_available": bool((arsenal.get("gpu") or {}).get("cuda_available", False)),
        "repair_plan_path": str(repaired_dir / "vfx_repair_plan.json"),
        "repair_plan": repair_plan,
        "ok": True,
    }
    receipt_p = _write_json(repaired_dir / "vfx_triage_receipt.json", receipt)
    receipt["receipt_path"] = str(receipt_p)
    return receipt


def render_cinema_master(
    project_dir: Path | str,
    *,
    out_path: Path | str | None = None,
    cinema_look_profile: str = "kodak_2383_prestige",
    bgm_mood: str = "dramatic",
    bgm_wav: Path | str | None = None,
    use_cinema_audio_bus: bool = True,
    spectral_ducking: bool = True,
    strict_lipsync_jcut: bool = True,
    auto_color_match_shots: bool = True,
    export_nle_timelines: bool = True,
) -> dict[str, Any]:
    """Dept 3.2 + 3.4 Master Render: SoundBlueprint -> Processed Audio Sync -> J/L-Cuts -> OTIO/FCPXML/DCTL -> Kodak 2383 Prestige."""
    proj = Path(project_dir).resolve()
    contract, _ = _load_contract_from_project(proj)
    edl, edl_path = _load_or_build_edl(proj, contract, refresh_audio_sources=True, bgm_path=bgm_wav)

    # Apply Wave 5 adaptive rhythm & J/L-cut overlaps
    edl = apply_cinematic_rhythm_and_jl_cuts(edl, contract)

    # Load sealed SoundBlueprint (`1.4 sound-architect`) first, then audio_pipeline_receipt, else synthesize
    sound_bp = None
    mix_kwargs: dict[str, Any] = {}
    if (proj / "sound_blueprint.json").is_file():
        try:
            sound_bp = load_sound_blueprint(proj, expected_contract_hash=contract.contract_hash(), verify_digest=True)
            mix_kwargs = sound_blueprint_to_mix_kwargs(sound_bp)
        except Exception:
            sound_bp = None

    audio_receipt_p = proj / "04_audio" / "audio_pipeline_receipt.json"
    silence_pockets: list[Any] = list(mix_kwargs.get("silence_pockets") or [])
    foley_tracks: list[Any] = []
    if audio_receipt_p.is_file():
        ar = json.loads(audio_receipt_p.read_text(encoding="utf-8"))
        if not silence_pockets:
            silence_pockets = list(ar.get("recommended_silence_pockets") or [])
        foley_tracks = list(ar.get("living_foley_tracks") or [])
    else:
        bp = build_thematic_score_blueprint(contract, edl, silence_pockets=silence_pockets or None)
        if not silence_pockets:
            silence_pockets = list(bp.get("recommended_silence_pockets") or [])
        foley_tracks = build_living_foley_tracks_from_edl(edl, contract, proj / "04_audio" / "living_foley")

    # Sync Dept 3.1 processed audio + approved BGM + intentional_silence_pockets into signed EDL (whitelists blackbox_audit!)
    edl_audio_sync = _sync_processed_audio_into_edl(
        proj,
        edl,
        edl_path,
        bgm_path=bgm_wav,
        silence_pockets=silence_pockets or None,
    )
    edl.save(edl_path)

    master_dir = proj / "05_master"
    master_dir.mkdir(parents=True, exist_ok=True)
    default_name = f"{contract.production_id.upper()}_MASTER.mp4"
    target_master = Path(out_path) if out_path else (master_dir / default_name)

    # Hard immutability guard against overwriting protected approved master
    if target_master.name in PROTECTED_MASTER_FILENAMES and target_master.is_file():
        raise PermissionError(
            f"Refusing to overwrite protected approved master: {target_master}. Pass an explicit --out-dir / --out-path."
        )

    srt_out = target_master.with_suffix(".srt")
    manifest_out = target_master.with_name(f"{target_master.stem}_RENDER_MANIFEST.json")
    repaired_dir = proj / "03_repaired_clips"

    # Dept 3.2 NLE Interchange & DaVinci Resolve 35mm DCTL Grade Plan
    otio_out: Path | None = None
    fcpxml_out: Path | None = None
    grade_plan_out: Path | None = None
    if export_nle_timelines:
        otio_out = export_edl_to_otio(edl, contract, target_master.with_suffix(".otio"))
        fcpxml_out = export_edl_to_fcpxml(edl, contract, target_master.with_suffix(".fcpxml"))
        grade_plan = build_resolve_35mm_grade_plan(otio_out)
        grade_plan_out = _write_json(master_dir / "resolve_35mm_grade_plan.json", grade_plan)

    # Keep heavy intermediate FFmpeg render temp files on D:\ when available (protects low-space C:\ drive)
    _d_work_root = Path(r"D:\AI_Cinema_Arsenal\cache\postprod_tmp")
    if Path("D:/").exists():
        try:
            _render_work = _d_work_root / f"render_{contract.production_id}"
            _render_work.mkdir(parents=True, exist_ok=True)
        except OSError:
            _render_work = proj / "_render_work"
    else:
        _render_work = proj / "_render_work"

    render_res = assemble_from_edl(
        edl,
        contract,
        target_master,
        srt_path=srt_out,
        bgm_mood=bgm_mood,
        work_dir=_render_work,
        manifest_out_path=manifest_out,
        bgm_duck_db=float(mix_kwargs.get("bgm_duck_db", -5.5)),
        spectral_ducking=spectral_ducking,
        room_tone_target_dbfs=mix_kwargs.get("room_tone_target_dbfs"),
        foley_tracks=foley_tracks or None,
        silence_pockets=silence_pockets or None,
        cinema_look_profile=cinema_look_profile,
        use_cinema_audio_bus=use_cinema_audio_bus,
        netflix_subtitles=True,
        strict_lipsync_jcut=strict_lipsync_jcut,
        auto_color_match_shots=auto_color_match_shots,
        prefer_repaired_clips=True,
        repaired_clips_dir=repaired_dir if repaired_dir.is_dir() else None,
    )
    return {
        "ok": True,
        "production_id": contract.production_id,
        "master_path": str(target_master),
        "srt_path": str(srt_out),
        "edl_path": str(edl_path),
        "otio_path": str(otio_out) if otio_out else None,
        "fcpxml_path": str(fcpxml_out) if fcpxml_out else None,
        "resolve_grade_plan_path": str(grade_plan_out) if grade_plan_out else None,
        "sound_blueprint_applied": sound_bp is not None,
        "edl_audio_sync": edl_audio_sync,
        "external_dialogue_tracks_used": int(edl_audio_sync.get("external_dialogue_tracks_used", 0)),
        "explicit_bgm_bound": bool(edl_audio_sync.get("explicit_bgm_bound", False)),
        "spectral_ducking": spectral_ducking,
        "cinema_look_profile": cinema_look_profile,
        "silence_pockets_count": len(silence_pockets),
        "foley_tracks_count": len(foley_tracks),
        "render_result": render_res,
    }


def run_gate4_clip_qc(
    project_dir: Path | str,
    *,
    asr_mode: str = "acoustic",
    is_mock: bool = False,
) -> dict[str, Any]:
    """Dept 4 (`4.1 visual-qa` + `4.2 audio-blackbox-qa`, 100% READ-ONLY on 00..05): full Gate-4 Clip QC."""
    proj = Path(project_dir).resolve()
    contract, _ = _load_contract_from_project(proj)

    plan_by_shot: dict[str, dict[str, Any]] = {}
    for pcand in (proj / "cinematography_plan.json", proj / "cinematography_plan_v4.json"):
        if pcand.is_file():
            raw_p = json.loads(pcand.read_text(encoding="utf-8"))
            for s in raw_p.get("shots") or []:
                if isinstance(s, Mapping) and s.get("shot_id"):
                    plan_by_shot[str(s["shot_id"])] = dict(s)
            break

    speaker_spec_by_shot: dict[str, SpeakerOwnershipSpec] = {}
    sp_plan_p = proj / "speaker_isolation_plan.json"
    if sp_plan_p.is_file():
        try:
            from dataclasses import fields as _dc_fields
            _valid_sp_keys = {f.name for f in _dc_fields(SpeakerOwnershipSpec)}
            raw_sp = json.loads(sp_plan_p.read_text(encoding="utf-8"))
            for row in raw_sp.get("shots") or []:
                sd = None
                if isinstance(row, Mapping):
                    sd = row.get("ownership") or row.get("spec")
                    if sd is None and row.get("shot_id") and row.get("shot_type"):
                        sd = row
                if isinstance(sd, Mapping) and sd.get("shot_id"):
                    s_copy = {k: v for k, v in sd.items() if k in _valid_sp_keys}
                    for tk in ("visible_character_ids", "silent_character_ids", "dialogue_line_ids"):
                        if isinstance(s_copy.get(tk), list):
                            s_copy[tk] = tuple(s_copy[tk])
                    speaker_spec_by_shot[str(s_copy["shot_id"])] = SpeakerOwnershipSpec(**s_copy)
        except Exception:
            speaker_spec_by_shot = {}

    char_ref_map = resolve_contract_character_ref_map(contract, base_dir=proj, strict=False)
    lines_by_id = {ln.line_id: ln for ln in contract.approved_dialogue_manifest}
    char_reg_dict = (
        contract.character_registry
        if isinstance(contract.character_registry, Mapping)
        else {c.character_id: c for c in contract.character_registry}
    )

    atomic_reports: dict[str, dict[str, Any]] = {}
    motion_reports: dict[str, dict[str, Any]] = {}
    cine_reports: dict[str, dict[str, Any]] = {}
    lipsync_reports: dict[str, dict[str, Any]] = {}
    blender_adherence: dict[str, dict[str, Any]] = {}
    strict_audio_reports: dict[str, dict[str, Any]] = {}
    speech_qc_reports: dict[str, dict[str, Any]] = {}
    clips_by_speaker: dict[str, list[Path]] = {}
    missing_clips: list[str] = []

    for sh in contract.shots:
        clip_p = _discover_raw_clip_for_shot(proj, sh.shot_id)
        if clip_p is None:
            missing_clips.append(sh.shot_id)
            continue

        pshot = plan_by_shot.get(sh.shot_id) or {}
        raw_cm = pshot.get("camera_movement") or {}
        move_id = str(raw_cm.get("movement_id") if isinstance(raw_cm, Mapping) else raw_cm or "locked_off_static")
        planned_static = move_id in ("locked_off_static", "static_locked_off", "static")
        k_meta = pshot.get("katz_staging") if isinstance(pshot.get("katz_staging"), Mapping) else {}
        mobile_staging = bool(pshot.get("mobile_staging") or k_meta.get("mobile_staging"))

        # Collect contract character reference files for visible characters in this shot
        ref_paths: list[str] = []
        for cid in (getattr(sh, "character_ids", None) or ()):
            for rp in char_ref_map.get(str(cid).upper(), []):
                if Path(rp).is_file() and rp not in ref_paths:
                    ref_paths.append(rp)

        # 4.1 Visual QA checks
        atomic_reports[sh.shot_id] = evaluate_atomic_clip_qc(
            sh.shot_id,
            clip_p,
            reference_paths=ref_paths or None,
            check_motion=True,
            expected_movement_id=move_id,
            planned_static=planned_static,
            mobile_staging=mobile_staging,
        )
        motion_reports[sh.shot_id] = evaluate_clip_motion_qc(
            clip_p,
            movement_id=move_id,
            planned_static=planned_static,
            mobile_staging=mobile_staging,
        )
        cam_res = evaluate_clip_camera_motion(clip_p, expected_movement_id=move_id, shot_id=sh.shot_id)
        cine_reports[sh.shot_id] = cam_res.to_dict() if hasattr(cam_res, "to_dict") else vars(cam_res)

        guide_mp4 = proj / "00_previz" / "clean" / f"{sh.shot_id}_clean.mp4"
        if guide_mp4.is_file():
            blender_adherence[sh.shot_id] = evaluate_blender_video_ref_adherence(clip_p, guide_mp4)

        sh_lines = [lines_by_id[lid] for lid in (sh.dialogue_line_ids or ()) if lid in lines_by_id]
        sp_spec = speaker_spec_by_shot.get(sh.shot_id)
        if sp_spec is None:
            spk = str(sh_lines[0].speaker_id).upper() if sh_lines else None
            vis = tuple(str(c).upper() for c in (getattr(sh, "character_ids", None) or ()))
            if not spk:
                st_type = "SILENT_REACTION"
            elif spk in vis:
                st_type = "SINGLE_SPEAKER"
            else:
                st_type = "OFFSCREEN_DIALOGUE"
            sp_spec = SpeakerOwnershipSpec(
                shot_id=sh.shot_id,
                shot_type=st_type,
                active_speaker_id=spk,
                visible_character_ids=vis,
                silent_character_ids=tuple(c for c in vis if c != spk),
                dialogue_line_ids=tuple(sh.dialogue_line_ids or ()),
                speaker_lip_sync_required=bool(spk and spk in vis),
            )
        ls_res = evaluate_lipsync_qa(
            sp_spec,
            clip_p,
            character_registry=char_reg_dict,
            dialogue_lines_by_id=lines_by_id,
            policy=contract.qa_policy,
        )
        lipsync_reports[sh.shot_id] = ls_res.to_dict() if hasattr(ls_res, "to_dict") else vars(ls_res)

        # 4.2 Audio QA checks
        sa_res = evaluate_strict_audio_policy(
            clip_p,
            shot_id=sh.shot_id,
            forbid_in_model_bgm=contract.audio_delivery_spec.forbid_in_model_bgm,
            forbid_in_model_narration=contract.audio_delivery_spec.forbid_in_model_narration,
            forbid_secondary_voices=contract.audio_delivery_spec.forbid_secondary_voices,
            forbid_burned_in_subtitles=contract.audio_delivery_spec.forbid_burned_in_subtitles,
        )
        strict_audio_reports[sh.shot_id] = sa_res.to_dict() if hasattr(sa_res, "to_dict") else vars(sa_res)

        exp_lines = [
            {"speaker": ln.speaker_id, "text": ln.approved_text}
            for ln in sh_lines
        ]
        speech_qc_reports[sh.shot_id] = evaluate_clip_speech_qc(
            clip_p,
            expected_lines=exp_lines or None,
            speaker_name=sh_lines[0].speaker_id if sh_lines else "",
            asr_mode=asr_mode,
            is_mock=is_mock,
        )
        if sh_lines and sh_lines[0].speaker_id:
            clips_by_speaker.setdefault(str(sh_lines[0].speaker_id).upper(), []).append(clip_p)

    cast_voice_rep = audit_cast_voice_consistency(clips_by_speaker) if clips_by_speaker else None
    visual_scores, missing_vis_scores = extract_visual_scores_from_atomic_reports(atomic_reports, contract=contract)

    # Persist 0-overlap reports for 4.1 visual-qa & 4.2 audio-blackbox-qa
    qa_dir = proj / "06_qa_reports"
    visual_payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "production_id": contract.production_id,
        "authored_by": "visual-qa",
        "clips_checked": len(atomic_reports),
        "missing_clips": missing_clips,
        "visual_scores": visual_scores,
        "missing_visual_score_shots": missing_vis_scores,
        "atomic_clip_reports": atomic_reports,
        "motion_qc_reports": motion_reports,
        "cinematography_reports": cine_reports,
        "lipsync_reports": lipsync_reports,
        "blender_adherence_reports": blender_adherence,
    }
    audio_payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "production_id": contract.production_id,
        "authored_by": "audio-blackbox-qa",
        "clips_checked": len(strict_audio_reports),
        "strict_audio_reports": strict_audio_reports,
        "speech_qc_reports": speech_qc_reports,
        "cast_voice_report": cast_voice_rep,
    }
    vis_path = _write_json(qa_dir / "atomic_clip_reports.json", visual_payload)
    aud_path = _write_json(qa_dir / "audio_qa_clip_reports.json", audio_payload)

    return {
        "ok": len(missing_clips) == 0,
        "production_id": contract.production_id,
        "clips_checked": len(atomic_reports),
        "missing_clips": missing_clips,
        "visual_scores_extracted": len(visual_scores),
        "missing_visual_score_shots": missing_vis_scores,
        "blender_adherence_checked": len(blender_adherence),
        "cast_voice_status": (cast_voice_rep or {}).get("status"),
        "visual_report_path": str(vis_path),
        "audio_report_path": str(aud_path),
    }


def sign_human_inspection_receipt(
    project_dir: Path | str,
    *,
    inspected_by: str,
    audio_files: list[str | Path],
    visual_files: list[str | Path],
    master_path: Path | str | None = None,
    verdict: str = "APPROVED",
    summary_notes: str = "",
) -> dict[str, Any]:
    """EP Gate 3 Human-Only InspectionProofReceipt (AI/automated actors rejected by is_automated_actor)."""
    proj = Path(project_dir).resolve()
    contract, _ = _load_contract_from_project(proj)
    m_path = Path(master_path) if master_path else None
    if m_path is None:
        m_cands = sorted((proj / "05_master").glob("*_MASTER*.mp4")) if (proj / "05_master").is_dir() else []
        if not m_cands:
            raise FileNotFoundError(f"No master MP4 found in {proj / '05_master'}")
        m_path = m_cands[-1]

    out_p = proj / "06_qa_reports" / "blackbox_inspection_receipt.json"
    receipt = create_inspection_proof_receipt(
        production_id=contract.production_id,
        master_path=m_path,
        inspected_by=inspected_by,
        audio_inspections=[{"path": str(Path(p).resolve()), "notes": "human direct listen"} for p in audio_files],
        visual_inspections=[{"path": str(Path(p).resolve()), "notes": "human direct visual inspection"} for p in visual_files],
        verdict=verdict,
        summary_notes=summary_notes or f"Human EP {inspected_by} inspected audio & visual evidence directly.",
        out_path=out_p,
    )
    payload = receipt.to_dict() if hasattr(receipt, "to_dict") else vars(receipt)
    payload["receipt_path"] = str(out_p)
    payload["ok"] = True
    return payload


def sign_project_handoff(
    project_dir: Path | str,
    dept_id: str,
    *,
    signed_by: str,
    notes: str = "",
    require_previous: bool = True,
    require_ep_gate: bool = True,
) -> dict[str, Any]:
    """Sign SHA-256 inter-department handoff (`d1|d2|d3|d4`) and verify target readiness."""
    proj = Path(project_dir).resolve()
    dept = str(dept_id).strip().lower()
    deliverables: list[Path] = []
    if dept == "d1":
        for rel in (
            "production_contract.json",
            "cinematography_plan.json",
            "storyboard_specs.json",
            "compiled_prompts.json",
            "speaker_isolation_plan.json",
            "sound_blueprint.json",
            "reference_specs.json",
            "00_previz/previz_manifest.json",
        ):
            p = proj / rel
            if p.is_file():
                deliverables.append(p)
    elif dept == "d2":
        for folder, pat in (("00_references", "*.png"), ("01_storyboard/frames", "*.png"), ("03_raw_clips", "*.mp4")):
            d = proj / folder
            if d.is_dir():
                deliverables.extend(sorted(d.glob(pat)))
        for rel in ("06_qa_reports/batch_readiness_decision.json", "01_storyboard/raccord_manifest.json"):
            if (proj / rel).is_file():
                deliverables.append(proj / rel)
    elif dept == "d3":
        for rel in ("04_audio/audio_pipeline_receipt.json", "05_master/edl.json"):
            if (proj / rel).is_file():
                deliverables.append(proj / rel)
        if (proj / "05_master").is_dir():
            deliverables.extend(sorted((proj / "05_master").glob("*_MASTER*.mp4")))
    elif dept == "d4":
        for rel in (
            "06_qa_reports/atomic_clip_reports.json",
            "06_qa_reports/audio_qa_clip_reports.json",
            "06_qa_reports/blackbox_audit_report.json",
            "06_qa_reports/release_decision.json",
        ):
            if (proj / rel).is_file():
                deliverables.append(proj / rel)

    signed = sign_department_handoff(
        proj,
        dept,
        deliverables,
        signed_by=signed_by,
        notes=notes,
        require_previous=require_previous,
        require_ep_gate=require_ep_gate,
    )
    next_map = {"d1": "d2", "d2": "d3", "d3": "d4"}
    next_verify = None
    if dept in next_map:
        next_verify = verify_department_handoff(proj, target_dept=next_map[dept], require_ep_gate=False)
    return {
        "ok": True,
        "dept_id": dept,
        "deliverable_count": len(deliverables),
        "handoff": signed,
        "next_dept_verify": next_verify,
    }


def evaluate_project_release(
    project_dir: Path | str,
    *,
    contract_path: Path | str | None = None,
    master_path: Path | str | None = None,
    inspection_receipt_path: Path | str | None = None,
    run_gate4_if_missing: bool = False,
    run_blackbox_if_missing: bool = False,
    run_rea_video: bool = False,
    require_extended_gates: bool = True,
    require_blackbox_audit: bool = True,
    require_inspection_proof: bool = True,
) -> dict[str, Any]:
    """Dept 4 Strict Independent Release Evaluation (QA_01..QA_12 + Gate 4 Reports + Master Validator + Black-Box + InspectionProof)."""
    proj = Path(project_dir).resolve()
    contract, cpath = _load_contract_from_project(proj, contract_path=contract_path)

    # Discover master MP4 & SRT
    m_path: Path | None = Path(master_path) if master_path else None
    if m_path is None:
        m_cands = sorted((proj / "05_master").glob("*_MASTER*.mp4")) if (proj / "05_master").is_dir() else []
        m_path = m_cands[-1] if m_cands else None
    s_path: Path | None = None
    if m_path is not None and m_path.with_suffix(".srt").is_file():
        s_path = m_path.with_suffix(".srt")
    elif (proj / "05_master").is_dir():
        s_cands = sorted((proj / "05_master").glob("*.srt"))
        s_path = s_cands[-1] if s_cands else None

    # Load EDL
    edl: EditDecisionList | None = None
    for cand in (
        proj / "05_master" / "edl.json",
        proj / "05_master" / "edit_decision_list.json",
        proj / "approved_timeline.edl.json",
    ):
        if cand.is_file():
            edl = EditDecisionList.load(cand)
            break

    # Load existing ArtifactRegistry (never use an empty throwaway tempdir!)
    reg_path = proj / "06_qa_reports" / "artifact_registry.json"
    if not reg_path.is_file() and (proj / "artifact_registry.json").is_file():
        reg_path = proj / "artifact_registry.json"
    registry = ArtifactRegistry(reg_path)

    # Optionally run Gate 4 Clip QC if missing
    if run_gate4_if_missing and not (proj / "06_qa_reports" / "atomic_clip_reports.json").is_file():
        run_gate4_clip_qc(proj)

    # Extract REAL visual scores + extended Gate-4 reports (NEVER fabricate 0.85!)
    atomic_reports: dict[str, dict[str, Any]] | None = None
    lipsync_reports: dict[str, Any] | None = None
    cinematography_reports: dict[str, Any] | None = None
    strict_audio_reports: dict[str, Any] | None = None
    cast_voice_report: dict[str, Any] | None = None
    visual_scores: dict[str, float] | None = None
    atomic_issues: list[str] = []

    for cand in (
        proj / "06_qa_reports" / "atomic_clip_reports.json",
        proj / "07_hollywood_audit" / "atomic_clip_reports.json",
        proj / "07_hollywood_audit" / "stage_2_findings.json",
    ):
        if cand.is_file():
            raw_ar = json.loads(cand.read_text(encoding="utf-8"))
            if isinstance(raw_ar, dict) and isinstance(raw_ar.get("atomic_clip_reports"), dict):
                atomic_reports = raw_ar["atomic_clip_reports"]
                if isinstance(raw_ar.get("lipsync_reports"), dict):
                    lipsync_reports = raw_ar["lipsync_reports"]
                if isinstance(raw_ar.get("cinematography_reports"), dict):
                    cinematography_reports = raw_ar["cinematography_reports"]
                break
            if isinstance(raw_ar, dict) and all(
                isinstance(v, dict) and ("ok" in v or "visual_multiframe" in v or "face_similarity" in v or "frames" in v)
                for v in raw_ar.values()
            ) and raw_ar:
                atomic_reports = raw_ar
                break
    if atomic_reports:
        visual_scores, atomic_issues = extract_visual_scores_from_atomic_reports(atomic_reports, contract=contract)

    aud_qa_p = proj / "06_qa_reports" / "audio_qa_clip_reports.json"
    if aud_qa_p.is_file():
        raw_aq = json.loads(aud_qa_p.read_text(encoding="utf-8"))
        if isinstance(raw_aq.get("strict_audio_reports"), dict):
            strict_audio_reports = raw_aq["strict_audio_reports"]
        if isinstance(raw_aq.get("cast_voice_report"), dict):
            cast_voice_report = raw_aq["cast_voice_report"]
    if cast_voice_report is None and (proj / "04_audio" / "cast_voice_report.json").is_file():
        cast_voice_report = json.loads((proj / "04_audio" / "cast_voice_report.json").read_text(encoding="utf-8"))

    # Independent Master Technical Conformance (`master_validator.py`)
    master_conformance: dict[str, Any] | None = None
    if m_path is not None and m_path.is_file():
        fps_val = float(contract.fps_num) / float(max(1, contract.fps_den))
        master_conformance = validate_final_master(
            m_path,
            srt_path=s_path,
            expected_width=int(contract.resolution.width),
            expected_height=int(contract.resolution.height),
            expected_fps=fps_val,
            expected_aspect_ratio=str(contract.resolution.aspect_ratio or "16:9"),
            target_lufs=float(contract.audio_delivery_spec.target_lufs),
        )

    # Load or run Black-Box Post-Master Audit (QA_12)
    bb_report: dict[str, Any] | None = None
    for cand in (
        proj / "06_qa_reports" / "blackbox_audit_report.json",
        proj / "06_qa_reports" / "blackbox_audit" / "blackbox_audit_report.json",
        proj / "07_hollywood_audit" / "blackbox_audit_report.json",
    ):
        if cand.is_file():
            bb_report = json.loads(cand.read_text(encoding="utf-8"))
            break
    if bb_report is None and run_blackbox_if_missing and m_path is not None and m_path.is_file():
        bb_report = run_blackbox_postmaster_audit(
            m_path,
            contract=contract,
            edl=edl,
            run_rea_video=run_rea_video,
            out_dir=proj / "06_qa_reports" / "blackbox_audit",
            extract_review_pack=True,
        )

    # Load Anti-Blind-Approval InspectionProofReceipt
    insp_path: Path | None = Path(inspection_receipt_path) if inspection_receipt_path else None
    if insp_path is None:
        for cand in (
            proj / "06_qa_reports" / "blackbox_inspection_receipt.json",
            proj / "06_qa_reports" / "inspection_proof_receipt.json",
            proj / "07_hollywood_audit" / "blackbox_inspection_receipt.json",
        ):
            if cand.is_file():
                insp_path = cand
                break
    insp_receipt: Any = json.loads(insp_path.read_text(encoding="utf-8")) if (insp_path and insp_path.is_file()) else None
    insp_verification = (
        verify_inspection_proof_receipt(insp_receipt, expected_master_sha256=(bb_report or {}).get("master_sha256"))
        if insp_receipt is not None
        else None
    )

    rm = ReleaseManager()
    decision = rm.evaluate_release(
        contract=contract,
        registry=registry,
        edl=edl,
        master_path=m_path,
        srt_path=s_path,
        visual_scores=visual_scores,
        lipsync_reports=lipsync_reports,
        cinematography_reports=cinematography_reports,
        strict_audio_reports=strict_audio_reports,
        cast_voice_report=cast_voice_report,
        atomic_clip_reports=atomic_reports,
        blackbox_audit_report=bb_report,
        inspection_receipt=insp_receipt,
        require_extended_gates=require_extended_gates,
        require_blackbox_audit=require_blackbox_audit,
        require_inspection_proof=require_inspection_proof,
        reject_automated_actor=True,
    )

    out_payload = decision.to_dict()
    out_payload["contract_path"] = str(cpath)
    out_payload["atomic_visual_score_issues"] = atomic_issues
    out_payload["master_conformance"] = master_conformance
    out_payload["inspection_proof_verification"] = insp_verification
    dec_out = _write_json(proj / "06_qa_reports" / "release_decision.json", out_payload)
    out_payload["decision_path"] = str(dec_out)
    return out_payload
