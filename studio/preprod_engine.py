"""Flow Film Studio 3.0 Visual Pre-Production Engine (Stages 04, 05, 06).

Implements:
- Stage 04: Character & World Bible (`CharacterWorldManager`) with identity locks,
  costume/face/hairstyle/voice references, prop identity, location lighting variants,
  scene continuity, dynamic per-scene/per-shot `character_states`, and selective
  downstream dirty marking via `dependency_graph.mark_dirty_downstream`.
- Stage 05: Storyboard & Shot Design (`StoryboardPlanner`, `evaluate_storyboard_qc`)
  with all 13 mandatory shot design fields, strict single-image/aspect-ratio/no-text/
  no-border/video-convertible prompt rules, 8-criteria Storyboard QC persisted to
  `qc_reports`, and isolated single-shot editing & human artistic approval.
- Stage 06: Reference & Frame Registry (`ReferenceFrameRegistry`, `needs_regeneration`,
  `probe_image_health`) managing `reference_assets` + `artifact_manifest`, prompt &
  asset versioning, SHA-256 hashes, Pillow image health checks (format-agnostic to
  WebP/JPEG bytes inside `.png` filenames), start/end frame planning, lighting
  consistency validation, shot-to-reference mapping, and skip-if-approved-unchanged.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
import re
from typing import Any

from PIL import Image, UnidentifiedImageError

from .db import DB, slugify
from .dependency_graph import (
    ArtifactManifest,
    add_dependency,
    clear_dirty,
    compute_bytes_sha256,
    compute_file_sha256,
    detect_file_mime,
    get_dependents,
    mark_dirty_downstream,
    verify_artifact_integrity,
)
from .dramaturgy import (
    build_ref_prompt,
    contrast_voice,
    detect_scene_lighting_variants,
    framing_for_shot,
    normalize_accent,
    scene_sides,
    slugify_vi,
)
from .state_machine import (
    InvalidTransitionError,
    evaluate_stage_outcome,
    normalize_status,
)

__all__ = [
    "STORYBOARD_MANDATORY_FIELDS",
    "STORYBOARD_QC_CRITERIA",
    "SUPPORTED_ASPECT_RATIOS",
    "REFERENCE_ENTITY_TYPES",
    "VISUAL_REFERENCE_ENTITY_TYPES",
    "PreprodError",
    "ImageHealthError",
    "CharacterWorldManager",
    "StoryboardPlanner",
    "ReferenceFrameRegistry",
    "build_storyboard_prompt",
    "check_storyboard_prompt_rules",
    "evaluate_storyboard_qc",
    "probe_image_health",
    "validate_image_health",
    "needs_regeneration",
]

STORYBOARD_MANDATORY_FIELDS: tuple[str, ...] = (
    "shot_description",
    "shot_type",
    "camera_level",
    "camera_angle",
    "composition",
    "subject_position",
    "movement_direction",
    "lighting",
    "color_tone",
    "start_frame_description",
    "end_frame_description",
    "dialogue_timing",
    "sound_cues",
)

STORYBOARD_QC_CRITERIA: tuple[str, ...] = (
    "character_match",
    "location_match",
    "camera_angle",
    "composition",
    "props",
    "movement_direction",
    "continuity",
    "script_alignment",
)

SUPPORTED_ASPECT_RATIOS: tuple[str, ...] = ("16:9", "9:16")

REFERENCE_ENTITY_TYPES: tuple[str, ...] = (
    "character",
    "face",
    "costume",
    "hairstyle",
    "voice",
    "location",
    "lighting_variant",
    "prop",
    "start_frame",
    "end_frame",
    "frame",
)

VISUAL_REFERENCE_ENTITY_TYPES: frozenset[str] = frozenset(
    {
        "character",
        "face",
        "costume",
        "hairstyle",
        "location",
        "lighting_variant",
        "prop",
        "start_frame",
        "end_frame",
        "frame",
    }
)

_CHARACTER_REF_TYPES: frozenset[str] = frozenset(
    {"character", "face", "costume", "hairstyle", "voice"}
)
_LOCATION_REF_TYPES: frozenset[str] = frozenset({"location", "lighting_variant"})
_AUTOMATED_ACTORS: frozenset[str] = frozenset({"system", "pipeline", "auto", "worker", "bot"})
_VALID_IMAGE_FORMATS: frozenset[str] = frozenset(
    {"PNG", "WEBP", "JPEG", "JPG", "BMP", "TIFF", "GIF"}
)

_FORBIDDEN_BAKED_PATTERN = re.compile(
    r"(?P<term>"
    r"panel\s+grid(?:lines?)?|grid\s*lines?|comic\s+panel(?:s)?|multi[-\s]?panel|multiple\s+panels|"
    r"split[-\s]?screen|2x2(?:\s+grid)?|3x3(?:\s+grid)?|4[-\s]?panel|storyboard\s+sheet|collage(?:\s+grid)?|"
    r"text\s+label(?:s)?|shot\s+label(?:s)?|baked[-\s]?in\s+text|baked\s+text|burned[-\s]?in\s+text|"
    r"on[-\s]?screen\s+text|text\s+overlay|caption\s+overlay|subtitle\s+banner|burned\s+subtitles?|"
    r"speech\s+bubble(?:s)?|title\s+overlay|watermark(?:s)?|"
    r"(?:add|include|with|render|draw|put|show|display)\s+(?:text|captions?|subtitles?|labels?|borders?)|"
    r"black\s+bars?|white\s+border(?:s)?|frame\s+border(?:s)?|thick\s+border(?:s)?|decorative\s+border(?:s)?|border\s+around"
    r")",
    flags=re.IGNORECASE,
)
_CLAUSE_NEGATION = re.compile(
    r"\b(?:strictly\s+no|no|without|never|avoid|forbid|forbidden|zero|do\s+not\s+(?:add|include|use|put|draw|render)|don't\s+(?:add|include|use|put|draw|render)|kh[oô]ng)\b",
    flags=re.IGNORECASE | re.UNICODE,
)
_CLAUSE_POSITIVE_VERB = re.compile(
    r"\b(?:add|include|with|render|draw|put|show|display|insert|overlay|using|use)\b",
    flags=re.IGNORECASE,
)
_VALID_CAMERA_ANGLE_TOKENS: tuple[str, ...] = (
    "eye-level",
    "eye level",
    "straight-on",
    "straight on",
    "low-angle",
    "low angle",
    "high-angle",
    "high angle",
    "over-the-shoulder",
    "over the shoulder",
    "ots",
    "dutch",
    "canted",
    "bird",
    "worm",
    "overhead",
    "aerial",
    "profile",
    "three-quarter",
    "three quarter",
    "3/4",
    "front",
    "rear",
    "pov",
    "point-of-view",
    "point of view",
    "subjective-pov",
    "subjective pov",
    "top-down",
    "top down",
    "triangular-depth",
    "triangular depth",
    "triangular_depth",
    "dynamic-three-quarter",
    "dynamic three-quarter",
    "dynamic three quarter",
)


class PreprodError(ValueError):
    """Raised when pre-production stage inputs or validation rules fail."""


class ImageHealthError(PreprodError):
    """Raised when an image asset is missing, empty, or corrupted/truncated."""


def _canon(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower().replace("_", "-"))


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _canonical_hash(value: Any) -> str:
    return compute_bytes_sha256(_canonical_json(value).encode("utf-8"))


def _is_automated_actor(actor: str) -> bool:
    return str(actor or "").strip().lower() in _AUTOMATED_ACTORS


def _require_human_actor(actor: str, action: str) -> str:
    clean = str(actor or "").strip()
    if not clean or _is_automated_actor(clean):
        raise InvalidTransitionError(
            f"Automated actor '{actor}' cannot grant artistic approval for {action}; human review is required."
        )
    return clean


def _safe_add_edge(
    db: DB,
    film_id: int,
    source_type: str,
    source_id: int | str,
    target_type: str,
    target_id: int | str,
    *,
    relation: str = "depends_on",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return add_dependency(
        db,
        film_id,
        source_type,
        str(source_id),
        target_type,
        str(target_id),
        relation=relation,
        metadata=metadata,
    )


def _film_aspect_ratio(film: dict[str, Any] | None) -> str:
    if not film:
        return "16:9"
    settings = film.get("settings") if isinstance(film.get("settings"), dict) else {}
    bible = film.get("bible") if isinstance(film.get("bible"), dict) else {}
    raw = str(
        settings.get("aspect_ratio")
        or bible.get("aspect_ratio")
        or settings.get("default_ratio")
        or "16:9"
    ).strip()
    return raw if raw in SUPPORTED_ASPECT_RATIOS else "16:9"


def _film_visual_style(film: dict[str, Any] | None) -> str:
    if not film:
        return "Cinematic realistic 35mm film"
    settings = film.get("settings") if isinstance(film.get("settings"), dict) else {}
    bible = film.get("bible") if isinstance(film.get("bible"), dict) else {}
    return str(
        settings.get("visual_style")
        or settings.get("style")
        or bible.get("visual_style")
        or bible.get("style")
        or "Cinematic realistic Vietnamese drama, 35mm film lens"
    ).strip()


def _film_accent(film: dict[str, Any] | None) -> str:
    if not film:
        return "Nam"
    settings = film.get("settings") if isinstance(film.get("settings"), dict) else {}
    bible = film.get("bible") if isinstance(film.get("bible"), dict) else {}
    return normalize_accent(
        bible.get("accent") or settings.get("accent") or settings.get("default_accent") or "Nam"
    )


def _build_entity_lookup(items: list[dict[str, Any]], key_field: str) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        candidates = [
            item.get("id"),
            item.get(key_field),
            item.get("name"),
            item.get("legacy_id"),
        ]
        for cand in candidates:
            if cand is None:
                continue
            s = str(cand).strip()
            if not s:
                continue
            lookup[s] = item
            lookup[s.lower()] = item
            sv = slugify_vi(s, "")
            if sv:
                lookup[sv] = item
    return lookup


def _resolve_entity(ref: Any, lookup: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if isinstance(ref, dict):
        for k in ("id", "character_id", "location_id", "prop_id", "char_key", "location_key", "prop_key", "name"):
            if ref.get(k) is not None:
                found = _resolve_entity(ref[k], lookup)
                if found is not None:
                    return found
        return None
    if ref is None:
        return None
    s = str(ref).strip()
    if not s:
        return None
    return lookup.get(s) or lookup.get(s.lower()) or lookup.get(slugify_vi(s, ""))


def _shot_number(shot: dict[str, Any], fallback_idx: int = 0) -> int:
    for key in ("shot_order", "shot_num"):
        if shot.get(key) is not None:
            try:
                val = int(shot[key])
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
    try:
        return int(shot.get("idx", fallback_idx)) + 1
    except (TypeError, ValueError):
        return fallback_idx + 1


def _shot_duration(shot: dict[str, Any]) -> float:
    for key in ("intended_duration", "duration_sec"):
        if shot.get(key) is not None:
            try:
                val = float(shot[key])
                if val > 0:
                    return round(val, 2)
            except (TypeError, ValueError):
                pass
    return 8.0


def _shot_lines(shot: dict[str, Any]) -> list[dict[str, Any]]:
    raw = shot.get("lines")
    if not isinstance(raw, list) or not raw:
        raw = shot.get("dialogue")
    out: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for ln in raw:
            if isinstance(ln, dict) and str(ln.get("text") or ln.get("line") or "").strip():
                out.append(
                    {
                        "speaker": str(ln.get("speaker") or ln.get("character") or "").strip(),
                        "to": str(ln.get("to") or ln.get("listener") or "").strip(),
                        "text": str(ln.get("text") or ln.get("line") or "").strip(),
                    }
                )
    elif isinstance(raw, str) and raw.strip():
        out.append({"speaker": "", "to": "", "text": raw.strip()})
    return out


def _shot_prop_refs(shot: dict[str, Any]) -> list[Any]:
    refs: list[Any] = []
    for key in ("prop_ids", "props", "required_props"):
        val = shot.get(key)
        if isinstance(val, list):
            refs.extend(val)
    cont = shot.get("continuity_requirements")
    if isinstance(cont, dict) and isinstance(cont.get("prop_ids"), list):
        refs.extend(cont["prop_ids"])
    return refs


def _shot_character_refs(shot: dict[str, Any], scene: dict[str, Any] | None = None) -> list[Any]:
    refs: list[Any] = []
    for key in ("character_ids", "characters"):
        val = shot.get(key)
        if isinstance(val, list):
            refs.extend(val)
    if refs:
        # When shot explicitly lists participating characters, only add active speakers
        # (avoid pulling off-screen letter/phone addressees from lines['to']).
        for ln in _shot_lines(shot):
            if ln.get("speaker"):
                refs.append(ln["speaker"])
        return refs
    for ln in _shot_lines(shot):
        if ln.get("speaker"):
            refs.append(ln["speaker"])
        if ln.get("to"):
            refs.append(ln["to"])
    if not refs and isinstance(shot.get("sides"), dict):
        refs.extend(list(shot["sides"].keys()))
    if not refs and scene and isinstance(scene.get("characters"), list):
        refs.extend(scene["characters"])
    return refs


def _find_scene_for_shot(db: DB, film_id: int, shot: dict[str, Any]) -> dict[str, Any] | None:
    if shot.get("scene_id") is not None:
        try:
            sc = db.get_scene(int(shot["scene_id"]))
            if sc and int(sc["film_id"]) == int(film_id):
                return sc
        except (TypeError, ValueError):
            pass
    scene_num = shot.get("scene_num")
    if scene_num is not None:
        try:
            snum = int(scene_num)
            for sc in db.list_scenes(film_id):
                if int(sc.get("scene_num") or 0) == snum:
                    return sc
        except (TypeError, ValueError):
            pass
    return None


def _compute_dialogue_timing(lines: list[dict[str, Any]], duration_sec: float) -> list[dict[str, Any]]:
    if not lines:
        return []
    dur = max(1.0, float(duration_sec or 8.0))
    usable_start = min(0.3, dur * 0.1)
    usable_end = max(usable_start + 0.5, dur - min(0.3, dur * 0.1))
    window = max(0.5, usable_end - usable_start)

    counts = [max(1, len(str(ln.get("text") or "").split())) for ln in lines]
    total_words = max(1, sum(counts))
    est_total = min(window, max(0.6, total_words / 2.5))
    scale = est_total / max(0.1, sum(c / 2.5 for c in counts))

    timings: list[dict[str, Any]] = []
    cursor = usable_start
    for idx, (ln, wc) in enumerate(zip(lines, counts)):
        seg = max(0.4, (wc / 2.5) * scale)
        if idx == len(lines) - 1:
            end = min(usable_end, round(cursor + seg, 2))
        else:
            end = min(usable_end - 0.15 * (len(lines) - 1 - idx), round(cursor + seg, 2))
        end = max(round(cursor + 0.2, 2), end)
        timings.append(
            {
                "speaker": ln.get("speaker", ""),
                "to": ln.get("to", ""),
                "text": ln.get("text", ""),
                "start_sec": round(cursor, 2),
                "end_sec": round(min(dur, end), 2),
                "word_count": wc,
            }
        )
        cursor = min(usable_end, round(end + 0.1, 2))
    return timings


def _normalize_sound_cues(shot: dict[str, Any], duration_sec: float) -> list[dict[str, Any]]:
    raw = shot.get("sound_requirements")
    if not isinstance(raw, list) or not raw:
        raw = shot.get("sfx_cues")
    cues: list[dict[str, Any]] = []
    for item in raw or []:
        if isinstance(item, dict):
            name = str(item.get("cue") or item.get("name") or item.get("sfx") or "").strip()
            if name:
                cues.append(
                    {
                        "cue": name,
                        "type": str(item.get("type") or "foley"),
                        "start_sec": float(item.get("start_sec") or 0.0),
                        "end_sec": float(item.get("end_sec") or duration_sec),
                    }
                )
        elif str(item or "").strip():
            cues.append(
                {
                    "cue": str(item).strip(),
                    "type": "foley",
                    "start_sec": 0.0,
                    "end_sec": round(float(duration_sec), 2),
                }
            )
    if not cues:
        cues.append(
            {
                "cue": "natural room tone ambience",
                "type": "ambience",
                "start_sec": 0.0,
                "end_sec": round(float(duration_sec), 2),
            }
        )
    return cues


def _find_forbidden_baked_terms(text: str) -> list[str]:
    if not text:
        return []
    hits: list[str] = []
    for match in _FORBIDDEN_BAKED_PATTERN.finditer(text):
        clause_start = max(
            text.rfind(".", 0, match.start()),
            text.rfind(";", 0, match.start()),
            text.rfind("\n", 0, match.start()),
        )
        prefix = text[clause_start + 1 : match.start()]
        neg_matches = list(_CLAUSE_NEGATION.finditer(prefix))
        if neg_matches:
            after_last_neg = prefix[neg_matches[-1].end() :]
            if not _CLAUSE_POSITIVE_VERB.search(after_last_neg):
                continue
        term = match.group("term").strip()
        if term and term not in hits:
            hits.append(term)
    return hits


_INDOOR_FIXTURE_LIGHTING_BUCKETS: frozenset[str] = frozenset({"warm_interior", "cool_interior"})
_AMBIENT_TOD_LIGHTING_BUCKETS: frozenset[str] = frozenset({"night", "golden_dusk", "dawn", "daylight"})


def _norm_lighting_bucket(text: str) -> str:
    low = _canon(text)
    if any(k in low for k in ("crimson", "red alert", "báo động", "cảnh báo")):
        return "crimson_alert"
    if any(k in low for k in ("night", "đêm", "khuya", "nocturnal", "moon", "02:00", "2 giờ")):
        return "night"
    if any(k in low for k in ("sunset", "dusk", "golden", "hoàng hôn", "chiều")):
        return "golden_dusk"
    if any(k in low for k in ("dawn", "bình minh", "sáng sớm", "rạng sáng")):
        return "dawn"
    if any(k in low for k in ("noon", "daylight", "bright sun", "ban ngày", "trưa", "sunny")):
        return "daylight"
    if any(k in low for k in ("neon", "cyber", "fluorescent", "huỳnh quang", "lạnh", "cool blue")):
        return "cool_interior"
    if any(k in low for k in ("warm", "amber", "lamp", "tungsten", "ấm")):
        return "warm_interior"
    return ""


def _resolve_lighting_conflict(
    scene: dict[str, Any],
    shot_lighting: str,
) -> tuple[bool, str, str]:
    """Compare scene time/mood against shot or storyboard lighting.

    Allows indoor artificial fixtures (warm_interior / cool_interior) inside ambient
    time-of-day scenes (night / golden_dusk / daylight / dawn) when scene lighting_mood
    matches or has no contradictory mood, while flagging explicit time-of-day or alert
    conflicts (e.g. daylight in a night scene, crimson_alert vs daylight).
    """
    tod_text = str(scene.get("time_of_day") or "")
    mood_text = str(scene.get("lighting_mood") or "")
    scene_bucket = _norm_lighting_bucket(f"{tod_text} {mood_text}")
    scene_tod_only = _norm_lighting_bucket(tod_text)
    scene_mood_only = _norm_lighting_bucket(mood_text)
    shot_bucket = _norm_lighting_bucket(shot_lighting)

    if not scene_bucket or not shot_bucket:
        return False, scene_bucket, shot_bucket
    if scene_bucket == shot_bucket:
        return False, scene_bucket, shot_bucket

    if scene_mood_only and shot_bucket == scene_mood_only:
        if (
            shot_bucket in _INDOOR_FIXTURE_LIGHTING_BUCKETS
            or not scene_tod_only
            or scene_tod_only == scene_mood_only
        ):
            return False, scene_bucket, shot_bucket

    if (
        scene_bucket in _AMBIENT_TOD_LIGHTING_BUCKETS
        and shot_bucket in _INDOOR_FIXTURE_LIGHTING_BUCKETS
        and (not scene_mood_only or scene_mood_only == scene_bucket or scene_mood_only == shot_bucket)
    ):
        return False, scene_bucket, shot_bucket

    return True, scene_bucket, shot_bucket


# ---------------------------------------------------------------------------
# Stage 04 — Character & World Bible Manager
# ---------------------------------------------------------------------------


class CharacterWorldManager:
    """Manages Stage 04 Character & World Bible, dynamic character_states, and dirty cascades."""

    def __init__(self, db: DB) -> None:
        self.db = db

    @staticmethod
    def _character_digest(char: dict[str, Any]) -> str:
        payload = {
            "name": char.get("name", ""),
            "char_key": char.get("char_key", ""),
            "role": char.get("role", ""),
            "physical_appearance": char.get("physical_appearance", ""),
            "costume_default": char.get("costume_default", ""),
            "hairstyle_default": char.get("hairstyle_default", ""),
            "voice_profile": char.get("voice_profile", {}),
            "face_reference": char.get("face_reference", ""),
            "hairstyle_reference": char.get("hairstyle_reference", ""),
            "voice_reference": char.get("voice_reference", ""),
            "identity_locked": bool(char.get("identity_locked", False)),
            "costume_locked": bool(char.get("costume_locked", False)),
        }
        return _canonical_hash(payload)

    @staticmethod
    def _location_digest(loc: dict[str, Any]) -> str:
        payload = {
            "name": loc.get("name", ""),
            "location_key": loc.get("location_key", ""),
            "description": loc.get("description", ""),
            "architecture_style": loc.get("architecture_style", ""),
            "lighting_variants": loc.get("lighting_variants", []),
            "color_palette": loc.get("color_palette", ""),
            "time_of_day_default": loc.get("time_of_day_default", ""),
        }
        return _canonical_hash(payload)

    @staticmethod
    def _prop_digest(prop: dict[str, Any]) -> str:
        payload = {
            "name": prop.get("name", ""),
            "prop_key": prop.get("prop_key", ""),
            "description": prop.get("description", ""),
            "material_details": prop.get("material_details", ""),
            "owner_character_id": prop.get("owner_character_id"),
            "continuity_rules": prop.get("continuity_rules", ""),
        }
        return _canonical_hash(payload)

    def register_character(
        self,
        film_id: int,
        *,
        name: str,
        char_key: str = "",
        role: str = "",
        archetype: str = "",
        gender: str = "",
        age: int | None = None,
        physical_appearance: str = "",
        costume_default: str = "",
        hairstyle_default: str = "",
        face_reference: dict[str, Any] | str | None = None,
        hairstyle_reference: dict[str, Any] | str | None = None,
        voice_reference: dict[str, Any] | str | None = None,
        voice_profile: dict[str, Any] | None = None,
        personality: str = "",
        ghost: str = "",
        lie: str = "",
        want: str = "",
        need: str = "",
        character_arc: str = "",
        relationships: list[Any] | None = None,
        identity_locked: bool = True,
        costume_locked: bool = True,
        series_id: int | None = None,
        accent: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """Create a Stage 04 character with identity/costume locks and face/hairstyle/voice references."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        resolved_accent = accent or _film_accent(film)
        existing_chars = self.db.list_characters(film_id=fid)
        existing_voices = [
            c.get("voice_profile") or {}
            for c in existing_chars
            if isinstance(c.get("voice_profile"), dict)
        ]

        vp_seed = dict(voice_profile or {})
        vp_seed.setdefault("name", name)
        vp_seed.setdefault("role", role)
        if gender:
            vp_seed.setdefault("gender", gender)
        if age is not None:
            vp_seed.setdefault("age", age)
        contrasted = contrast_voice(
            vp_seed,
            used_profiles=existing_voices,
            accent=resolved_accent,
            slot_index=len(existing_chars),
        )
        final_voice_profile = {
            "accent": contrasted.get("accent", resolved_accent),
            "gender": contrasted.get("gender", gender or "male"),
            "age_bracket": contrasted.get("age_bracket", "adult"),
            "pitch_timbre": contrasted.get("pitch_timbre", ""),
            "pace": contrasted.get("pace", ""),
            "voice_brief": contrasted.get("voice_brief", ""),
            **{k: v for k, v in (voice_profile or {}).items() if v is not None},
        }
        final_voice_ref = (
            voice_reference
            if voice_reference is not None
            else {"voice_brief": final_voice_profile["voice_brief"], "accent": final_voice_profile["accent"]}
        )
        final_face_ref = (
            face_reference
            if face_reference is not None
            else {"description": physical_appearance or f"Consistent facial features of {name}"}
        )
        final_hair_ref = (
            hairstyle_reference
            if hairstyle_reference is not None
            else {"description": hairstyle_default or "Consistent signature hairstyle"}
        )

        clean_key = str(char_key or "").strip() or slugify_vi(name, fallback="char")
        draft = {
            "name": name,
            "char_key": clean_key,
            "role": role,
            "physical_appearance": physical_appearance,
            "costume_default": costume_default,
            "hairstyle_default": hairstyle_default,
            "voice_profile": final_voice_profile,
            "face_reference": final_face_ref,
            "hairstyle_reference": final_hair_ref,
            "voice_reference": final_voice_ref,
            "identity_locked": bool(identity_locked),
            "costume_locked": bool(costume_locked),
        }
        digest = self._character_digest(draft)

        return self.db.create_character(
            name,
            film_id=fid,
            series_id=series_id if series_id is not None else (film.get("series_id") if film else None),
            char_key=clean_key,
            role=role,
            archetype=archetype,
            gender=final_voice_profile["gender"],
            age=age,
            physical_appearance=physical_appearance,
            costume_default=costume_default,
            hairstyle_default=hairstyle_default,
            personality=personality,
            ghost=ghost,
            lie=lie,
            want=want,
            need=need,
            character_arc=character_arc,
            relationships=relationships or [],
            voice_profile=final_voice_profile,
            identity_locked=bool(identity_locked),
            costume_locked=bool(costume_locked),
            face_reference=final_face_ref,
            hairstyle_reference=final_hair_ref,
            voice_reference=final_voice_ref,
            version=1,
            content_hash=digest,
            **extra,
        )

    def lock_character_identity(
        self,
        film_id: int,
        character_id: int,
        *,
        identity_locked: bool = True,
        costume_locked: bool | None = None,
        face_reference: Any = None,
        hairstyle_reference: Any = None,
        voice_reference: Any = None,
    ) -> dict[str, Any]:
        """Lock/update base character identity, costume lock, and face/hairstyle/voice references."""
        char = self.db.get_character(int(character_id))
        if char is None or int(char.get("film_id") or 0) != int(film_id):
            raise KeyError(f"Character #{character_id} not found in film #{film_id}")
        updates: dict[str, Any] = {"identity_locked": bool(identity_locked)}
        if costume_locked is not None:
            updates["costume_locked"] = bool(costume_locked)
        if face_reference is not None:
            updates["face_reference"] = face_reference
        if hairstyle_reference is not None:
            updates["hairstyle_reference"] = hairstyle_reference
        if voice_reference is not None:
            updates["voice_reference"] = voice_reference
        merged = {**char, **updates}
        updates["content_hash"] = self._character_digest(merged)
        return self.db.update_character(int(character_id), **updates)

    def _wire_state_downstream_edges(
        self,
        film_id: int,
        state: dict[str, Any],
    ) -> None:
        fid = int(film_id)
        cs_id = int(state["id"])
        cid = int(state["character_id"])
        shot_id = state.get("shot_id")
        scene_id = state.get("scene_id")

        if shot_id is not None:
            shid = int(shot_id)
            _safe_add_edge(self.db, fid, "character_state", cs_id, "shot", shid, relation="state_for_shot")
            for sb in self.db.list_storyboard_assets(fid, shot_id=shid):
                _safe_add_edge(
                    self.db,
                    fid,
                    "character_state",
                    cs_id,
                    "storyboard_asset",
                    int(sb["id"]),
                    relation="state_for_storyboard",
                )
            return

        if scene_id is not None:
            scid = int(scene_id)
            chars = self.db.list_characters(film_id=fid)
            char_lookup = _build_entity_lookup(chars, "char_key")
            target_char = next((c for c in chars if int(c["id"]) == cid), None)
            if target_char is None:
                return
            for sb in self.db.list_storyboard_assets(fid, scene_id=scid):
                sb_id = int(sb["id"])
                cont = sb.get("continuity_reqs") if isinstance(sb.get("continuity_reqs"), dict) else {}
                cids = {int(x) for x in (cont.get("character_ids") or []) if str(x).isdigit()}
                matched = cid in cids
                if not matched and sb.get("shot_id") is not None:
                    sh = self.db.get_shot(int(sb["shot_id"]))
                    if sh:
                        for cref in _shot_character_refs(sh):
                            resolved = _resolve_entity(cref, char_lookup)
                            if resolved and int(resolved["id"]) == cid:
                                matched = True
                                break
                if matched:
                    _safe_add_edge(
                        self.db,
                        fid,
                        "character_state",
                        cs_id,
                        "storyboard_asset",
                        sb_id,
                        relation="state_for_storyboard",
                    )

    def set_character_state(
        self,
        film_id: int,
        character_id: int,
        *,
        scene_id: int | None = None,
        shot_id: int | None = None,
        costume: str = "",
        hairstyle: str = "",
        physical_state: str = "",
        emotional_state: str = "",
        injury_state: str = "",
        expression: str = "",
        lighting_condition: str = "",
        props_carried: list[str] | None = None,
        continuity_notes: str = "",
        mark_downstream_dirty: bool = True,
        **extra: Any,
    ) -> dict[str, Any]:
        """Create or update a dynamic per-scene or per-shot character state override.

        Characters are never locked to a single static outfit or expression; each scene or shot
        can shift wardrobe, hairstyle, injuries, emotion, expression, lighting, or carried props.
        """
        fid = int(film_id)
        cid = int(character_id)
        char = self.db.get_character(cid)
        if char is None or int(char.get("film_id") or 0) != fid:
            raise KeyError(f"Character #{cid} not found in film #{fid}")
        if scene_id is None and shot_id is None:
            raise PreprodError("character_states entry requires at least scene_id or shot_id.")

        if shot_id is not None and scene_id is None:
            shot = self.db.get_shot(int(shot_id))
            if shot is not None and int(shot["film_id"]) == fid:
                sc = _find_scene_for_shot(self.db, fid, shot)
                if sc is not None:
                    scene_id = int(sc["id"])

        existing_list = self.db.list_character_states(fid, character_id=cid)
        existing = next(
            (
                st
                for st in existing_list
                if (st.get("scene_id") == scene_id) and (st.get("shot_id") == shot_id)
            ),
            None,
        )

        payload: dict[str, Any] = {
            "scene_id": scene_id,
            "shot_id": shot_id,
            "costume": costume,
            "hairstyle": hairstyle,
            "physical_state": physical_state,
            "emotional_state": emotional_state,
            "injury_state": injury_state,
            "expression": expression,
            "lighting_condition": lighting_condition,
            "props_carried": list(props_carried or []),
            "continuity_notes": continuity_notes,
            **extra,
        }

        if existing is not None:
            payload["version"] = int(existing.get("version") or 1) + 1
            payload["dirty"] = False
            payload["dirty_reason"] = ""
            saved = self.db.update_character_state(int(existing["id"]), **payload)
            self._wire_state_downstream_edges(fid, saved)
            if mark_downstream_dirty:
                mark_dirty_downstream(
                    self.db,
                    fid,
                    "character_state",
                    int(saved["id"]),
                    reason="character_state_updated",
                )
            return saved

        payload["version"] = 1
        saved = self.db.create_character_state(fid, cid, **payload)
        self._wire_state_downstream_edges(fid, saved)
        if mark_downstream_dirty:
            mark_dirty_downstream(
                self.db,
                fid,
                "character_state",
                int(saved["id"]),
                reason="character_state_created",
            )
        return saved

    def list_character_states(
        self,
        film_id: int,
        *,
        character_id: int | None = None,
        scene_id: int | None = None,
        shot_id: int | None = None,
    ) -> list[dict[str, Any]]:
        return self.db.list_character_states(
            int(film_id),
            character_id=character_id,
            scene_id=scene_id,
            shot_id=shot_id,
        )

    def resolve_character_state(
        self,
        film_id: int,
        character_id: int,
        *,
        scene_id: int | None = None,
        shot_id: int | None = None,
    ) -> dict[str, Any]:
        """Resolve effective character appearance & dynamic state for a scene/shot.

        Layering order:
        1. Base locked identity (`characters` row)
        2. Scene-level override (`character_states` where scene_id matches and shot_id is None)
        3. Shot-level override (`character_states` where shot_id matches)
        """
        fid = int(film_id)
        cid = int(character_id)
        char = self.db.get_character(cid)
        if char is None or int(char.get("film_id") or 0) != fid:
            raise KeyError(f"Character #{cid} not found in film #{fid}")

        resolved_scene_id = scene_id
        if resolved_scene_id is None and shot_id is not None:
            shot = self.db.get_shot(int(shot_id))
            if shot is not None and int(shot["film_id"]) == fid:
                sc = _find_scene_for_shot(self.db, fid, shot)
                if sc is not None:
                    resolved_scene_id = int(sc["id"])

        all_states = self.db.list_character_states(fid, character_id=cid)
        scene_state = (
            next(
                (
                    st
                    for st in all_states
                    if st.get("scene_id") is not None
                    and int(st["scene_id"]) == int(resolved_scene_id)
                    and st.get("shot_id") is None
                ),
                None,
            )
            if resolved_scene_id is not None
            else None
        )
        shot_state = (
            next(
                (
                    st
                    for st in all_states
                    if st.get("shot_id") is not None and int(st["shot_id"]) == int(shot_id)
                ),
                None,
            )
            if shot_id is not None
            else None
        )

        resolved: dict[str, Any] = {
            "character_id": cid,
            "char_key": char.get("char_key", ""),
            "name": char.get("name", ""),
            "role": char.get("role", ""),
            "identity_locked": bool(char.get("identity_locked", False)),
            "costume_locked": bool(char.get("costume_locked", False)),
            "physical_appearance": char.get("physical_appearance", ""),
            "voice_profile": copy.deepcopy(char.get("voice_profile") or {}),
            "face_reference": copy.deepcopy(char.get("face_reference") or ""),
            "hairstyle_reference": copy.deepcopy(char.get("hairstyle_reference") or ""),
            "voice_reference": copy.deepcopy(char.get("voice_reference") or ""),
            "costume": char.get("costume_default", ""),
            "hairstyle": char.get("hairstyle_default", ""),
            "physical_state": "healthy",
            "injury_state": "",
            "emotional_state": "",
            "expression": "",
            "lighting_condition": "",
            "props_carried": [],
            "continuity_notes": "",
            "scene_id": resolved_scene_id,
            "shot_id": shot_id,
            "source_state_ids": [],
            "state_version": int(char.get("version") or 1),
        }

        for layer in (scene_state, shot_state):
            if not layer:
                continue
            resolved["source_state_ids"].append(int(layer["id"]))
            resolved["state_version"] = max(resolved["state_version"], int(layer.get("version") or 1))
            for field_name in (
                "costume",
                "hairstyle",
                "physical_state",
                "injury_state",
                "emotional_state",
                "expression",
                "lighting_condition",
                "continuity_notes",
            ):
                val = str(layer.get(field_name) or "").strip()
                if val:
                    resolved[field_name] = val
            if isinstance(layer.get("props_carried"), list) and layer["props_carried"]:
                merged_props = list(resolved["props_carried"])
                for pr in layer["props_carried"]:
                    if pr not in merged_props:
                        merged_props.append(pr)
                resolved["props_carried"] = merged_props

        return resolved

    def register_location(
        self,
        film_id: int,
        *,
        name: str,
        location_key: str = "",
        description: str = "",
        architecture_style: str = "",
        lighting_variants: list[dict[str, Any] | str] | None = None,
        color_palette: str = "",
        time_of_day_default: str = "",
        series_id: int | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        fid = int(film_id)
        film = self.db.get_film(fid)
        clean_key = str(location_key or "").strip() or slugify_vi(name, fallback="loc")
        norm_variants: list[dict[str, Any]] = []
        for idx, lv in enumerate(lighting_variants or []):
            if isinstance(lv, dict):
                vkey = str(lv.get("variant_key") or lv.get("id") or f"variant_{idx + 1}").strip()
                norm_variants.append(
                    {
                        "variant_key": vkey,
                        "label": str(lv.get("label") or lv.get("name") or vkey),
                        "time_of_day": str(lv.get("time_of_day") or time_of_day_default),
                        "color_temperature": str(lv.get("color_temperature") or ""),
                        "mood": str(lv.get("mood") or lv.get("lighting_variant") or ""),
                        "description": str(lv.get("description") or ""),
                    }
                )
            elif str(lv or "").strip():
                v_str = str(lv).strip()
                norm_variants.append(
                    {
                        "variant_key": slugify_vi(v_str, fallback=f"variant_{idx + 1}"),
                        "label": v_str,
                        "time_of_day": time_of_day_default,
                        "color_temperature": "",
                        "mood": v_str,
                        "description": v_str,
                    }
                )

        draft = {
            "name": name,
            "location_key": clean_key,
            "description": description,
            "architecture_style": architecture_style,
            "lighting_variants": norm_variants,
            "color_palette": color_palette,
            "time_of_day_default": time_of_day_default,
        }
        return self.db.create_location(
            name,
            film_id=fid,
            series_id=series_id if series_id is not None else (film.get("series_id") if film else None),
            location_key=clean_key,
            description=description,
            architecture_style=architecture_style,
            lighting_variants=norm_variants,
            color_palette=color_palette,
            time_of_day_default=time_of_day_default,
            version=1,
            content_hash=self._location_digest(draft),
            **extra,
        )

    def add_lighting_variant(
        self,
        film_id: int,
        location_id: int,
        *,
        variant_key: str,
        label: str = "",
        time_of_day: str = "",
        color_temperature: str = "",
        mood: str = "",
        description: str = "",
        mark_downstream_dirty: bool = False,
    ) -> dict[str, Any]:
        loc = self.db.get_location(int(location_id))
        if loc is None or int(loc.get("film_id") or 0) != int(film_id):
            raise KeyError(f"Location #{location_id} not found in film #{film_id}")
        variants = copy.deepcopy(list(loc.get("lighting_variants") or []))
        vkey = str(variant_key).strip() or slugify_vi(label or mood or "variant", fallback="variant")
        new_entry = {
            "variant_key": vkey,
            "label": label or vkey,
            "time_of_day": time_of_day or loc.get("time_of_day_default", ""),
            "color_temperature": color_temperature,
            "mood": mood or label or vkey,
            "description": description or mood,
        }
        replaced = False
        for i, existing in enumerate(variants):
            if isinstance(existing, dict) and str(existing.get("variant_key") or existing.get("id")) == vkey:
                variants[i] = new_entry
                replaced = True
                break
        if not replaced:
            variants.append(new_entry)

        if mark_downstream_dirty:
            res = self.update_character_or_world(
                film_id,
                "location",
                location_id,
                reason=f"lighting_variant:{vkey}",
                lighting_variants=variants,
            )
            return res["record"]

        merged = {**loc, "lighting_variants": variants}
        return self.db.update_location(
            int(location_id),
            lighting_variants=variants,
            version=int(loc.get("version") or 1) + 1,
            content_hash=self._location_digest(merged),
        )

    def register_prop(
        self,
        film_id: int,
        *,
        name: str,
        prop_key: str = "",
        description: str = "",
        material_details: str = "",
        owner_character_id: int | None = None,
        continuity_rules: str = "",
        series_id: int | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        fid = int(film_id)
        film = self.db.get_film(fid)
        clean_key = str(prop_key or "").strip() or slugify_vi(name, fallback="prop")
        draft = {
            "name": name,
            "prop_key": clean_key,
            "description": description,
            "material_details": material_details,
            "owner_character_id": owner_character_id,
            "continuity_rules": continuity_rules,
        }
        return self.db.create_prop(
            name,
            film_id=fid,
            series_id=series_id if series_id is not None else (film.get("series_id") if film else None),
            prop_key=clean_key,
            description=description,
            material_details=material_details,
            owner_character_id=owner_character_id,
            continuity_rules=continuity_rules,
            version=1,
            content_hash=self._prop_digest(draft),
            **extra,
        )

    def set_scene_continuity(
        self,
        film_id: int,
        scene_id: int,
        *,
        location_id: int | None = None,
        time_of_day: str | None = None,
        lighting_mood: str | None = None,
        color_palette: str | None = None,
        continuity_notes: str | None = None,
        active_props: list[int | str] | None = None,
        mark_downstream_dirty: bool = False,
        **extra: Any,
    ) -> dict[str, Any]:
        sc = self.db.get_scene(int(scene_id))
        if sc is None or int(sc["film_id"]) != int(film_id):
            raise KeyError(f"Scene #{scene_id} not found in film #{film_id}")
        updates: dict[str, Any] = dict(extra)
        if location_id is not None:
            loc = self.db.get_location(int(location_id))
            if loc is None or int(loc.get("film_id") or 0) != int(film_id):
                raise KeyError(f"Location #{location_id} not found in film #{film_id}")
            updates["location_id"] = int(location_id)
            updates["location_name"] = loc["name"]
        if time_of_day is not None:
            updates["time_of_day"] = time_of_day
        if lighting_mood is not None:
            updates["lighting_mood"] = lighting_mood
        if color_palette is not None:
            updates["color_palette"] = color_palette
        if continuity_notes is not None:
            updates["continuity_notes"] = continuity_notes
        if active_props is not None:
            updates["active_props"] = list(active_props)

        if mark_downstream_dirty:
            res = self.update_character_or_world(
                film_id,
                "scene",
                scene_id,
                reason="scene_continuity_updated",
                **updates,
            )
            return res["record"]
        return self.db.update_scene(int(scene_id), **updates)

    def update_character_or_world(
        self,
        film_id: int,
        entity_type: str,
        entity_id: int,
        *,
        reason: str = "",
        **updates: Any,
    ) -> dict[str, Any]:
        """Update character/state/location/prop/scene and selectively mark ONLY downstream dependents dirty."""
        fid = int(film_id)
        eid = int(entity_id)
        etype = str(entity_type or "").strip().lower()

        if etype in ("character", "char"):
            existing = self.db.get_character(eid)
            if existing is None or int(existing.get("film_id") or 0) != fid:
                raise KeyError(f"Character #{eid} not found in film #{fid}")
            payload = dict(updates)
            if "version" not in payload:
                payload["version"] = int(existing.get("version") or 1) + 1
            merged = {**existing, **payload}
            payload["content_hash"] = self._character_digest(merged)
            updated = self.db.update_character(eid, **payload)
            invalidation = mark_dirty_downstream(
                self.db,
                fid,
                "character",
                eid,
                reason=reason or "character_updated",
            )
            return {
                "ok": True,
                "entity_type": "character",
                "entity_id": eid,
                "record": updated,
                "invalidation": invalidation,
            }

        if etype in ("character_state", "char_state", "state"):
            existing = self.db.get_character_state(eid)
            if existing is None or int(existing["film_id"]) != fid:
                raise KeyError(f"CharacterState #{eid} not found in film #{fid}")
            payload = dict(updates)
            if "version" not in payload:
                payload["version"] = int(existing.get("version") or 1) + 1
            payload["dirty"] = False
            payload["dirty_reason"] = ""
            updated = self.db.update_character_state(eid, **payload)
            self._wire_state_downstream_edges(fid, updated)
            invalidation = mark_dirty_downstream(
                self.db,
                fid,
                "character_state",
                eid,
                reason=reason or "character_state_updated",
            )
            return {
                "ok": True,
                "entity_type": "character_state",
                "entity_id": eid,
                "record": updated,
                "invalidation": invalidation,
            }

        if etype in ("location", "loc"):
            existing = self.db.get_location(eid)
            if existing is None or int(existing.get("film_id") or 0) != fid:
                raise KeyError(f"Location #{eid} not found in film #{fid}")
            payload = dict(updates)
            if "version" not in payload:
                payload["version"] = int(existing.get("version") or 1) + 1
            merged = {**existing, **payload}
            payload["content_hash"] = self._location_digest(merged)
            updated = self.db.update_location(eid, **payload)
            invalidation = mark_dirty_downstream(
                self.db,
                fid,
                "location",
                eid,
                reason=reason or "location_updated",
            )
            return {
                "ok": True,
                "entity_type": "location",
                "entity_id": eid,
                "record": updated,
                "invalidation": invalidation,
            }

        if etype == "prop":
            existing = self.db.get_prop(eid)
            if existing is None or int(existing.get("film_id") or 0) != fid:
                raise KeyError(f"Prop #{eid} not found in film #{fid}")
            payload = dict(updates)
            if "version" not in payload:
                payload["version"] = int(existing.get("version") or 1) + 1
            merged = {**existing, **payload}
            payload["content_hash"] = self._prop_digest(merged)
            updated = self.db.update_prop(eid, **payload)
            invalidation = mark_dirty_downstream(
                self.db,
                fid,
                "prop",
                eid,
                reason=reason or "prop_updated",
            )
            return {
                "ok": True,
                "entity_type": "prop",
                "entity_id": eid,
                "record": updated,
                "invalidation": invalidation,
            }

        if etype == "scene":
            existing = self.db.get_scene(eid)
            if existing is None or int(existing["film_id"]) != fid:
                raise KeyError(f"Scene #{eid} not found in film #{fid}")
            payload = dict(updates)
            payload["dirty"] = False
            payload["dirty_reason"] = ""
            updated = self.db.update_scene(eid, **payload)
            invalidation = mark_dirty_downstream(
                self.db,
                fid,
                "scene",
                eid,
                reason=reason or "scene_updated",
            )
            return {
                "ok": True,
                "entity_type": "scene",
                "entity_id": eid,
                "record": updated,
                "invalidation": invalidation,
            }

        raise PreprodError(
            f"Unsupported entity_type '{entity_type}'. Expected character, character_state, location, prop, or scene."
        )

    def bootstrap_from_film_bible(
        self,
        film_id: int,
        bible: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Populate Stage 04 relational tables from a film's JSON bible if not already present."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Film #{fid} not found")
        src_bible = copy.deepcopy(bible if bible is not None else (film.get("bible") or {}))
        accent = normalize_accent(src_bible.get("accent") or _film_accent(film))

        existing_chars = self.db.list_characters(film_id=fid)
        char_lookup = _build_entity_lookup(existing_chars, "char_key")
        for ch in src_bible.get("characters") or []:
            if not isinstance(ch, dict):
                continue
            key = str(ch.get("id") or ch.get("char_key") or ch.get("name") or "").strip()
            if key and _resolve_entity(key, char_lookup) is None:
                created = self.register_character(
                    fid,
                    name=str(ch.get("name") or key),
                    char_key=slugify_vi(key, fallback="char"),
                    role=str(ch.get("role") or ""),
                    archetype=str(ch.get("archetype") or ""),
                    gender=str(ch.get("gender") or ""),
                    age=ch.get("age"),
                    physical_appearance=str(ch.get("physical_appearance") or ch.get("appearance") or ""),
                    costume_default=str(ch.get("costume_default") or ch.get("wardrobe") or ""),
                    hairstyle_default=str(ch.get("hairstyle_default") or ""),
                    personality=str(ch.get("personality") or ""),
                    voice_profile=ch.get("voice_profile") if isinstance(ch.get("voice_profile"), dict) else None,
                    identity_locked=True,
                    costume_locked=True,
                    accent=accent,
                    legacy_id=str(ch.get("id") or ""),
                )
                existing_chars.append(created)
                char_lookup = _build_entity_lookup(existing_chars, "char_key")

        existing_locs = self.db.list_locations(film_id=fid)
        loc_lookup = _build_entity_lookup(existing_locs, "location_key")
        variants_by_base: dict[str, list[dict[str, Any]]] = {}
        for lv in detect_scene_lighting_variants(src_bible):
            base_id = str(lv.get("base_location_id") or "")
            if base_id:
                variants_by_base.setdefault(base_id, []).append(
                    {
                        "variant_key": str(lv.get("id") or ""),
                        "label": str(lv.get("name") or ""),
                        "time_of_day": str(lv.get("time_of_day") or ""),
                        "mood": str(lv.get("lighting_variant") or ""),
                        "description": str(lv.get("description") or ""),
                    }
                )
        for loc in src_bible.get("locations") or []:
            if not isinstance(loc, dict):
                continue
            lid_raw = str(loc.get("id") or loc.get("location_key") or loc.get("name") or "").strip()
            if lid_raw and _resolve_entity(lid_raw, loc_lookup) is None:
                created_loc = self.register_location(
                    fid,
                    name=str(loc.get("name") or lid_raw),
                    location_key=slugify_vi(lid_raw, fallback="loc"),
                    description=str(loc.get("description") or ""),
                    lighting_variants=variants_by_base.get(lid_raw, []),
                    legacy_id=lid_raw,
                )
                existing_locs.append(created_loc)
                loc_lookup = _build_entity_lookup(existing_locs, "location_key")

        existing_props = self.db.list_props(film_id=fid)
        prop_lookup = _build_entity_lookup(existing_props, "prop_key")
        for pr in src_bible.get("props") or []:
            if not isinstance(pr, dict):
                continue
            pid_raw = str(pr.get("id") or pr.get("prop_key") or pr.get("name") or "").strip()
            if pid_raw and _resolve_entity(pid_raw, prop_lookup) is None:
                created_prop = self.register_prop(
                    fid,
                    name=str(pr.get("name") or pid_raw),
                    prop_key=slugify_vi(pid_raw, fallback="prop"),
                    description=str(pr.get("description") or ""),
                    legacy_id=pid_raw,
                )
                existing_props.append(created_prop)
                prop_lookup = _build_entity_lookup(existing_props, "prop_key")

        existing_scenes = {int(s["scene_num"]): s for s in self.db.list_scenes(fid)}
        for sc in src_bible.get("scenes") or []:
            if not isinstance(sc, dict):
                continue
            sc_num = int(sc.get("scene_num") or 1)
            if sc_num not in existing_scenes:
                loc_match = _resolve_entity(sc.get("location_id") or sc.get("location_name"), loc_lookup)
                self.db.upsert_scene(
                    fid,
                    sc_num,
                    title=str(sc.get("title") or f"Scene {sc_num}"),
                    location_id=int(loc_match["id"]) if loc_match else None,
                    location_name=str(sc.get("location_name") or (loc_match["name"] if loc_match else "")),
                    time_of_day=str(sc.get("time_of_day") or ""),
                    lighting_mood=str(sc.get("lighting_variant") or sc.get("time_of_day") or ""),
                    summary=str(sc.get("summary") or ""),
                    characters=list(sc.get("characters") or []),
                )

        return self.get_world_bible(fid)

    def get_world_bible(self, film_id: int) -> dict[str, Any]:
        fid = int(film_id)
        return {
            "film_id": fid,
            "characters": self.db.list_characters(film_id=fid),
            "character_states": self.db.list_character_states(fid),
            "locations": self.db.list_locations(film_id=fid),
            "props": self.db.list_props(film_id=fid),
            "scenes": self.db.list_scenes(fid),
            "reference_assets": self.db.list_reference_assets(film_id=fid),
        }

    def complete_stage(self, film_id: int, *, actor: str = "system") -> dict[str, Any]:
        fid = int(film_id)
        bible = self.get_world_bible(fid)
        ok = bool(bible["characters"]) and bool(bible["locations"])
        cur = self.db.get_stage_state(fid, "stage_04_world_bible")
        if cur and cur["status"] == "NOT_STARTED":
            self.db.transition_stage_state(fid, "stage_04_world_bible", "IN_PROGRESS", actor=actor)
        target = evaluate_stage_outcome(technical_passed=ok, requires_human_approval=False)
        return self.db.transition_stage_state(
            fid,
            "stage_04_world_bible",
            target,
            actor=actor,
            reason="Stage 04 Character & World Bible validation",
        )

    def approve_stage(self, film_id: int, *, actor: str = "director", reason: str = "") -> dict[str, Any]:
        human = _require_human_actor(actor, "stage_04_world_bible")
        return self.db.transition_stage_state(
            int(film_id),
            "stage_04_world_bible",
            "APPROVED",
            actor=human,
            reason=reason or "World Bible approved",
        )


# ---------------------------------------------------------------------------
# Stage 05 — Storyboard & Shot Design + Storyboard QC
# ---------------------------------------------------------------------------


def build_storyboard_prompt(
    storyboard: dict[str, Any],
    *,
    project_aspect_ratio: str = "16:9",
    visual_style: str = "Cinematic realistic Vietnamese drama, 35mm film lens",
    character_states: list[dict[str, Any]] | None = None,
    location: dict[str, Any] | None = None,
    props: list[dict[str, Any]] | None = None,
) -> str:
    """Build a Storyboard image prompt enforcing all Stage 05 visual, framing, and negative rules."""
    ratio = str(storyboard.get("aspect_ratio") or project_aspect_ratio or "16:9").strip()
    if ratio not in SUPPORTED_ASPECT_RATIOS:
        raise PreprodError(
            f"Unsupported storyboard aspect_ratio '{ratio}'. Project must use 16:9 or 9:16."
        )

    char_clauses: list[str] = []
    for cs in character_states or []:
        parts = [
            cs.get("name", "Character"),
            cs.get("physical_appearance", ""),
            f"wearing {cs['costume']}" if cs.get("costume") else "",
            f"hairstyle: {cs['hairstyle']}" if cs.get("hairstyle") else "",
            f"state: {cs['physical_state']}" if cs.get("physical_state") else "",
            f"expression: {cs.get('expression') or cs.get('emotional_state')}"
            if (cs.get("expression") or cs.get("emotional_state"))
            else "",
        ]
        char_clauses.append(", ".join(p for p in parts if p))

    loc_clause = ""
    if location:
        loc_clause = f"Location '{location.get('name', '')}': {location.get('description', '')}".strip()

    prop_clause = ""
    if props:
        prop_items = [
            f"{p.get('name', '')} ({p.get('description', '')})"
            for p in props
            if isinstance(p, dict) and p.get("name")
        ]
        if prop_items:
            prop_clause = "Featured props: " + "; ".join(prop_items)

    segments = [
        f"Single clean cinematic frame (1 image for 1 shot), exact {ratio} aspect ratio.",
        f"{visual_style}, photorealistic live-action cinema still, natural optical depth of field.",
        f"Framing & camera: {storyboard.get('shot_type', '')}, {storyboard.get('camera_level', '')}, {storyboard.get('camera_angle', '')}, {storyboard.get('composition', '')}.",
        f"Subject blocking: {storyboard.get('subject_position', '')}.",
        f"Action & video-convertible motion arc: {storyboard.get('shot_description', '')}. Movement direction: {storyboard.get('movement_direction', '')}.",
        f"Start-to-end keyframe continuity: Start [{storyboard.get('start_frame_description') or storyboard.get('start_frame_desc', '')}] -> End [{storyboard.get('end_frame_description') or storyboard.get('end_frame_desc', '')}].",
        f"Lighting & color: {storyboard.get('lighting', '')}; Color tone: {storyboard.get('color_tone', '')}.",
        f"Characters: {'; '.join(char_clauses)}." if char_clauses else "",
        f"{loc_clause}." if loc_clause else "",
        f"{prop_clause}." if prop_clause else "",
        "STRICTLY NO borders, NO black bars, NO frame outlines, NO panel gridlines, NO multi-panel split-screen, NO text labels, NO captions, NO speech bubbles, NO watermarks.",
    ]
    return " ".join(s for s in segments if s).strip()


def check_storyboard_prompt_rules(
    storyboard: dict[str, Any],
    *,
    expected_aspect_ratio: str = "16:9",
) -> dict[str, Any]:
    """Validate storyboard prompt & descriptions against Stage 05 framing/no-text/no-border rules."""
    issues: list[str] = []
    sb_ratio = str(storyboard.get("aspect_ratio") or expected_aspect_ratio).strip()
    if sb_ratio not in SUPPORTED_ASPECT_RATIOS:
        issues.append(f"Invalid aspect_ratio '{sb_ratio}' (must be 16:9 or 9:16)")
    elif sb_ratio != expected_aspect_ratio:
        issues.append(
            f"Aspect ratio mismatch: project expects '{expected_aspect_ratio}', got '{sb_ratio}'"
        )

    texts_to_scan = [
        ("storyboard_prompt", str(storyboard.get("storyboard_prompt") or "")),
        ("shot_description", str(storyboard.get("shot_description") or "")),
        ("composition", str(storyboard.get("composition") or "")),
        ("start_frame_desc", str(storyboard.get("start_frame_desc") or storyboard.get("start_frame_description") or "")),
        ("end_frame_desc", str(storyboard.get("end_frame_desc") or storyboard.get("end_frame_description") or "")),
    ]
    for field_name, content in texts_to_scan:
        hits = _find_forbidden_baked_terms(content)
        if hits:
            issues.append(
                f"Baked text/border/panel-grid violation in {field_name}: {', '.join(hits)}"
            )

    prompt_txt = str(storyboard.get("storyboard_prompt") or "").strip()
    if prompt_txt:
        low = prompt_txt.lower()
        if expected_aspect_ratio not in prompt_txt:
            issues.append(f"storyboard_prompt missing exact project aspect ratio '{expected_aspect_ratio}'")
        has_no_text = any(
            tok in low for tok in ("no text", "no label", "no baked text", "no watermark", "no caption")
        )
        has_no_border_grid = any(
            tok in low for tok in ("no border", "no panel grid", "no gridline", "no split")
        )
        if not has_no_text or not has_no_border_grid:
            issues.append(
                "storyboard_prompt missing explicit negative instructions forbidding borders, panel gridlines, and text labels"
            )

    return {
        "passed": len(issues) == 0,
        "issues": issues,
    }


def _evaluate_single_storyboard_shot(
    db: DB,
    film: dict[str, Any],
    sb: dict[str, Any],
    *,
    chars_by_id: dict[int, dict[str, Any]],
    char_lookup: dict[str, dict[str, Any]],
    locs_by_id: dict[int, dict[str, Any]],
    loc_lookup: dict[str, dict[str, Any]],
    props_by_id: dict[int, dict[str, Any]],
    prop_lookup: dict[str, dict[str, Any]],
    world_mgr: CharacterWorldManager,
    prev_sb_in_scene: dict[str, Any] | None = None,
    persist_report: bool = True,
) -> dict[str, Any]:
    fid = int(film["id"])
    expected_ratio = _film_aspect_ratio(film)
    shot = db.get_shot(int(sb["shot_id"])) if sb.get("shot_id") is not None else None
    scene = _find_scene_for_shot(db, fid, shot or {"scene_id": sb.get("scene_id")})
    if scene is None and sb.get("scene_id") is not None:
        scene = db.get_scene(int(sb["scene_id"]))

    cont = sb.get("continuity_reqs") if isinstance(sb.get("continuity_reqs"), dict) else {}
    start_desc = str(sb.get("start_frame_desc") or sb.get("start_frame_description") or "").strip()
    end_desc = str(sb.get("end_frame_desc") or sb.get("end_frame_description") or "").strip()
    visual_blob = " ".join(
        [
            str(sb.get("shot_description") or ""),
            str(sb.get("subject_position") or ""),
            start_desc,
            end_desc,
            str(sb.get("storyboard_prompt") or ""),
        ]
    )
    visual_low = _canon(visual_blob)

    # 1. character_match
    char_issues: list[str] = []
    expected_chars: list[dict[str, Any]] = []
    seen_cids: set[int] = set()
    raw_char_refs: list[Any] = []
    if shot:
        raw_char_refs.extend(_shot_character_refs(shot, scene))
    elif cont.get("character_ids") or cont.get("character_names"):
        raw_char_refs.extend(cont.get("character_ids") or [])
        raw_char_refs.extend(cont.get("character_names") or [])

    for cref in raw_char_refs:
        resolved = _resolve_entity(cref, char_lookup)
        if resolved is None and str(cref).strip():
            char_issues.append(f"Unregistered character '{cref}' missing from Stage 04 Character Bible")
        elif resolved is not None and int(resolved["id"]) not in seen_cids:
            seen_cids.add(int(resolved["id"]))
            expected_chars.append(resolved)

    resolved_states: dict[int, dict[str, Any]] = {}
    for ch in expected_chars:
        cid = int(ch["id"])
        st = world_mgr.resolve_character_state(
            fid,
            cid,
            scene_id=int(scene["id"]) if scene else sb.get("scene_id"),
            shot_id=int(shot["id"]) if shot else sb.get("shot_id"),
        )
        resolved_states[cid] = st
        cname_low = _canon(ch["name"])
        ckey_low = _canon(ch.get("char_key") or "")
        in_cont = cid in {int(x) for x in (cont.get("character_ids") or []) if str(x).isdigit()}
        in_visual = (cname_low in visual_low) or (ckey_low and ckey_low in visual_low)
        if not in_visual:
            char_issues.append(f"Expected character '{ch['name']}' missing from storyboard visual description")
        elif not in_cont and cont.get("character_ids"):
            char_issues.append(f"Character '{ch['name']}' missing from storyboard continuity_reqs")

        # Check dynamic costume state when overridden away from costume_default
        active_costume = _canon(st.get("costume"))
        default_costume = _canon(ch.get("costume_default"))
        if active_costume and active_costume != default_costume and st.get("source_state_ids"):
            if active_costume not in visual_low:
                char_issues.append(
                    f"Character '{ch['name']}' active scene/shot costume '{st['costume']}' not reflected in storyboard"
                )

    # 2. location_match
    loc_issues: list[str] = []
    expected_loc: dict[str, Any] | None = None
    if scene and scene.get("location_id") is not None:
        expected_loc = locs_by_id.get(int(scene["location_id"]))
    if expected_loc is None and shot:
        expected_loc = _resolve_entity(shot.get("location_id") or shot.get("location"), loc_lookup)
    if expected_loc is None and cont.get("location_id") is not None:
        expected_loc = locs_by_id.get(int(cont["location_id"]))

    if expected_loc is None:
        if scene and str(scene.get("location_name") or "").strip():
            loc_name_low = _canon(scene["location_name"])
            if loc_name_low not in visual_low and loc_name_low not in _canon(sb.get("lighting")):
                loc_issues.append(f"Location '{scene['location_name']}' missing from storyboard")
        else:
            loc_issues.append("No registered Stage 04 location linked to shot/scene")
    else:
        loc_name_low = _canon(expected_loc["name"])
        loc_key_low = _canon(expected_loc.get("location_key") or "")
        sb_loc_id = cont.get("location_id")
        if sb_loc_id is not None and int(sb_loc_id) != int(expected_loc["id"]):
            loc_issues.append(
                f"Location mismatch: scene expects '{expected_loc['name']}' (#{expected_loc['id']}), storyboard has #{sb_loc_id}"
            )
        elif loc_name_low not in visual_low and (not loc_key_low or loc_key_low not in visual_low):
            loc_issues.append(
                f"Expected location '{expected_loc['name']}' not reflected in storyboard description"
            )
        if scene:
            has_conflict, scene_tod_bucket, sb_light_bucket = _resolve_lighting_conflict(
                scene, str(sb.get("lighting") or "")
            )
            if has_conflict:
                loc_issues.append(
                    f"Lighting mood conflict: scene is '{scene_tod_bucket}', storyboard lighting is '{sb_light_bucket}'"
                )

    # 3. camera_angle
    angle_issues: list[str] = []
    cam_angle = str(sb.get("camera_angle") or "").strip()
    cam_level = str(sb.get("camera_level") or "").strip()
    shot_type = str(sb.get("shot_type") or "").strip()
    if not cam_angle:
        angle_issues.append("camera_angle is empty")
    else:
        angle_canon = _canon(cam_angle)
        angle_spaced = angle_canon.replace("-", " ")
        if not any(tok in angle_canon or tok in angle_spaced for tok in _VALID_CAMERA_ANGLE_TOKENS):
            angle_issues.append(f"camera_angle '{cam_angle}' is not a recognized cinematic camera angle")
    if not cam_level:
        angle_issues.append("camera_level is empty")
    if not shot_type:
        angle_issues.append("shot_type is empty")
    if shot:
        exp_angle = str(shot.get("camera_angle") or "").strip()
        if exp_angle and _canon(exp_angle) != _canon(cam_angle):
            angle_issues.append(
                f"camera_angle mismatch: expected '{exp_angle}', got '{cam_angle}'"
            )
        exp_level = str(shot.get("camera_level") or "").strip()
        if exp_level and _canon(exp_level) != _canon(cam_level):
            angle_issues.append(
                f"camera_level mismatch: expected '{exp_level}', got '{cam_level}'"
            )
        exp_type = str(shot.get("shot_type") or "").strip()
        if exp_type and _canon(exp_type) != _canon(shot_type):
            angle_issues.append(
                f"shot_type mismatch: expected '{exp_type}', got '{shot_type}'"
            )
    elif cont.get("expected_camera_angle"):
        exp_angle = str(cont["expected_camera_angle"]).strip()
        if _canon(exp_angle) != _canon(cam_angle):
            angle_issues.append(
                f"camera_angle mismatch: expected '{exp_angle}', got '{cam_angle}'"
            )

    # 4. composition (includes Storyboard Prompt Rules & 180-deg placement)
    comp_issues: list[str] = []
    composition = str(sb.get("composition") or "").strip()
    subject_pos = str(sb.get("subject_position") or "").strip()
    if not composition:
        comp_issues.append("composition is empty")
    if not subject_pos:
        comp_issues.append("subject_position is empty")
    rules_chk = check_storyboard_prompt_rules(sb, expected_aspect_ratio=expected_ratio)
    comp_issues.extend(rules_chk["issues"])

    expected_sides = (shot or {}).get("sides") or cont.get("sides") or {}
    if isinstance(expected_sides, dict):
        subj_clauses = [c.strip() for c in re.split(r"[;\n]+", _canon(subject_pos)) if c.strip()]
        for cname, side in expected_sides.items():
            c_low = _canon(cname)
            side_low = _canon(side)
            if side_low not in ("left", "right"):
                continue
            opposite = "right" if side_low == "left" else "left"
            for clause in subj_clauses:
                if not re.search(rf"\b{re.escape(c_low)}\b", clause):
                    continue
                placement_part = re.sub(r"\bscreen[-\s]+(?:left|right)\b", "", clause)
                if re.search(rf"\b{re.escape(c_low)}\b[^.;]*\b{opposite}\b", placement_part) and not re.search(
                    rf"\b{re.escape(c_low)}\b[^.;]*\b{side_low}\b", placement_part
                ):
                    comp_issues.append(
                        f"180-degree axis flip for '{cname}': expected '{side_low}', found '{opposite}' in subject_position"
                    )

    # 5. props
    prop_issues: list[str] = []
    required_props: list[dict[str, Any]] = []
    seen_pids: set[int] = set()
    raw_prop_refs = _shot_prop_refs(shot) if shot else list(cont.get("prop_ids") or [])
    for st in resolved_states.values():
        raw_prop_refs.extend(st.get("props_carried") or [])
    for pref in raw_prop_refs:
        resolved_p = _resolve_entity(pref, prop_lookup)
        if resolved_p is None and str(pref).strip():
            prop_issues.append(f"Unregistered required prop '{pref}' missing from Stage 04 Prop Bible")
        elif resolved_p is not None and int(resolved_p["id"]) not in seen_pids:
            seen_pids.add(int(resolved_p["id"]))
            required_props.append(resolved_p)

    for pr in required_props:
        pname_low = _canon(pr["name"])
        pkey_low = _canon(pr.get("prop_key") or "")
        desc_text = _canon(" ".join([str(sb.get("shot_description") or ""), start_desc, end_desc]))
        if pname_low not in desc_text and (not pkey_low or pkey_low not in desc_text):
            prop_issues.append(
                f"Required prop '{pr['name']}' missing from storyboard shot/frame descriptions"
            )

    # 6. movement_direction (video-convertibility check)
    move_issues: list[str] = []
    move_dir = str(sb.get("movement_direction") or "").strip()
    if not move_dir:
        move_issues.append("movement_direction is empty")
    if not start_desc or not end_desc:
        move_issues.append("Both start_frame_description and end_frame_description are required for video convertibility")
    elif _canon(start_desc) == _canon(end_desc):
        move_issues.append("Start and end frame descriptions are identical; shot lacks filmable motion delta")
    if shot:
        exp_move = _canon(shot.get("movement_direction") or "")
        got_move = _canon(move_dir)
        opposing_pairs = (
            ("left-to-right", "right-to-left"),
            ("screen-left to screen-right", "screen-right to screen-left"),
            ("pan left", "pan right"),
            ("push-in", "pull-back"),
            ("tilt up", "tilt down"),
            ("crane up", "crane down"),
            ("forward-left", "forward-right"),
        )
        for a, b in opposing_pairs:
            if (a in exp_move and b in got_move) or (b in exp_move and a in got_move):
                move_issues.append(
                    f"movement_direction reverses planned direction ('{exp_move}' vs '{got_move}')"
                )

    # 7. continuity
    cont_issues: list[str] = []
    if bool(sb.get("dirty")):
        cont_issues.append(f"Storyboard marked dirty ({sb.get('dirty_reason') or 'upstream_changed'})")
    if not str(sb.get("lighting") or "").strip():
        cont_issues.append("lighting is empty")
    if not str(sb.get("color_tone") or "").strip():
        cont_issues.append("color_tone is empty")
    if prev_sb_in_scene is not None:
        prev_cont = prev_sb_in_scene.get("continuity_reqs") if isinstance(prev_sb_in_scene.get("continuity_reqs"), dict) else {}
        prev_sides = prev_cont.get("sides") if isinstance(prev_cont.get("sides"), dict) else {}
        cur_sides = cont.get("sides") if isinstance(cont.get("sides"), dict) else {}
        for ch_name, prev_side in prev_sides.items():
            if ch_name in cur_sides and _canon(cur_sides[ch_name]) != _canon(prev_side):
                cont_issues.append(
                    f"180-degree scene continuity break for '{ch_name}': previous shot '{prev_side}' vs '{cur_sides[ch_name]}'"
                )
        prev_bucket = _norm_lighting_bucket(prev_sb_in_scene.get("lighting", ""))
        cur_bucket = _norm_lighting_bucket(sb.get("lighting", ""))
        if prev_bucket and cur_bucket and prev_bucket != cur_bucket:
            cont_issues.append(
                f"Same-scene lighting continuity shift: '{prev_bucket}' -> '{cur_bucket}' without scene break"
            )
    # Include axis flip in continuity as well
    for ci in comp_issues:
        if "180-degree axis flip" in ci:
            cont_issues.append(ci)

    # 8. script_alignment (all 13 mandatory fields + dialogue timing + action alignment)
    script_issues: list[str] = []
    sb_view = {
        **sb,
        "start_frame_description": start_desc,
        "end_frame_description": end_desc,
    }
    for fname in STORYBOARD_MANDATORY_FIELDS:
        val = sb_view.get(fname)
        if fname in ("dialogue_timing", "sound_cues"):
            if not isinstance(val, list):
                script_issues.append(f"Mandatory field '{fname}' must be a list")
        elif not str(val or "").strip():
            script_issues.append(f"Mandatory storyboard field '{fname}' is missing or empty")

    if isinstance(sb.get("sound_cues"), list) and len(sb["sound_cues"]) == 0:
        script_issues.append("sound_cues must contain at least one foley/ambience cue")

    if shot:
        lines = _shot_lines(shot)
        dur = _shot_duration(shot)
        d_timings = sb.get("dialogue_timing") if isinstance(sb.get("dialogue_timing"), list) else []
        if lines and not d_timings:
            script_issues.append("Shot has spoken dialogue but dialogue_timing is empty")
        elif d_timings:
            for dt in d_timings:
                if isinstance(dt, dict):
                    end_sec = float(dt.get("end_sec") or 0.0)
                    start_sec = float(dt.get("start_sec") or 0.0)
                    if end_sec > dur + 0.05 or start_sec < 0 or end_sec < start_sec:
                        script_issues.append(
                            f"dialogue_timing [{start_sec}..{end_sec}s] exceeds shot duration {dur}s"
                        )
            timed_texts = " ".join(_canon(dt.get("text")) for dt in d_timings if isinstance(dt, dict))
            for ln in lines:
                if _canon(ln["text"]) not in timed_texts:
                    script_issues.append(
                        f"Dialogue line '{ln['text']}' missing from storyboard dialogue_timing"
                    )

    checks: dict[str, dict[str, Any]] = {}
    criteria_map = {
        "character_match": char_issues,
        "location_match": loc_issues,
        "camera_angle": angle_issues,
        "composition": comp_issues,
        "props": prop_issues,
        "movement_direction": move_issues,
        "continuity": cont_issues,
        "script_alignment": script_issues,
    }
    failure_reasons: list[str] = []
    passed_criteria = 0
    for cname in STORYBOARD_QC_CRITERIA:
        c_issues = criteria_map[cname]
        c_ok = len(c_issues) == 0
        if c_ok:
            passed_criteria += 1
        else:
            for iss in c_issues:
                failure_reasons.append(f"[{cname}] {iss}")
        checks[cname] = {
            "passed": c_ok,
            "status": "PASS" if c_ok else "FAIL",
            "issues": c_issues,
            "details": "ok" if c_ok else "; ".join(c_issues),
        }

    technical_passed = passed_criteria == len(STORYBOARD_QC_CRITERIA)
    verdict = "PASS" if technical_passed else "FAIL"
    score = round((passed_criteria / float(len(STORYBOARD_QC_CRITERIA))) * 100.0, 1)
    summary = (
        f"Storyboard QC {verdict}: {passed_criteria}/{len(STORYBOARD_QC_CRITERIA)} criteria passed"
        + ("" if technical_passed else f" ({len(failure_reasons)} issue(s))")
    )

    # Update storyboard_assets technical QC status WITHOUT ever auto-approving!
    qc_updates: dict[str, Any] = {
        "qc_status": verdict,
        "qc_notes": "; ".join(failure_reasons) if failure_reasons else "All 8 Storyboard QC criteria passed.",
    }
    if not technical_passed:
        qc_updates["approved"] = False
    db.update_storyboard_asset(int(sb["id"]), **qc_updates)

    report_row: dict[str, Any] | None = None
    if persist_report:
        report_row = db.create_qc_report(
            fid,
            shot_id=int(sb["shot_id"]) if sb.get("shot_id") is not None else None,
            stage_name="stage_05_storyboard",
            qc_domain="storyboard",
            verdict=verdict,
            technical_passed=technical_passed,
            score=score,
            checks=checks,
            failure_reasons=failure_reasons,
            unverified_checks=[],
            summary=summary,
        )

    return {
        "storyboard_id": int(sb["id"]),
        "shot_id": sb.get("shot_id"),
        "shot_order": int(sb.get("shot_order") or 0),
        "passed": technical_passed,
        "technical_passed": technical_passed,
        "verdict": verdict,
        "score": score,
        "checks": checks,
        "failure_reasons": failure_reasons,
        "summary": summary,
        "needs_user_approval": True,
        "report": report_row,
    }


def evaluate_storyboard_qc(
    db: DB,
    film_id: int,
    *,
    storyboard_id: int | None = None,
    shot_id: int | None = None,
    persist_report: bool = True,
) -> dict[str, Any]:
    """Run 8-criteria Storyboard QC on one shot or the entire film and log qc_reports."""
    fid = int(film_id)
    film = db.get_film(fid)
    if film is None:
        raise KeyError(f"Film #{fid} not found")

    all_sbs = db.list_storyboard_assets(fid)
    if not all_sbs:
        raise PreprodError(f"Film #{fid} has no storyboard_assets to evaluate.")

    chars = db.list_characters(film_id=fid)
    locs = db.list_locations(film_id=fid)
    props = db.list_props(film_id=fid)
    chars_by_id = {int(c["id"]): c for c in chars}
    locs_by_id = {int(l["id"]): l for l in locs}
    props_by_id = {int(p["id"]): p for p in props}
    char_lookup = _build_entity_lookup(chars, "char_key")
    loc_lookup = _build_entity_lookup(locs, "location_key")
    prop_lookup = _build_entity_lookup(props, "prop_key")
    world_mgr = CharacterWorldManager(db)

    prev_by_scene: dict[Any, dict[str, Any]] = {}
    preceding_map: dict[int, dict[str, Any] | None] = {}
    for sb in all_sbs:
        sc_key = sb.get("scene_id")
        preceding_map[int(sb["id"])] = prev_by_scene.get(sc_key) if sc_key is not None else None
        if sc_key is not None:
            prev_by_scene[sc_key] = sb

    if storyboard_id is not None:
        targets = [s for s in all_sbs if int(s["id"]) == int(storyboard_id)]
        if not targets:
            raise KeyError(f"Storyboard #{storyboard_id} not found in film #{fid}")
    elif shot_id is not None:
        targets = [s for s in all_sbs if s.get("shot_id") is not None and int(s["shot_id"]) == int(shot_id)]
        if not targets:
            raise KeyError(f"Storyboard for shot #{shot_id} not found in film #{fid}")
    else:
        targets = all_sbs

    results: list[dict[str, Any]] = []
    for sb in targets:
        res = _evaluate_single_storyboard_shot(
            db,
            film,
            sb,
            chars_by_id=chars_by_id,
            char_lookup=char_lookup,
            locs_by_id=locs_by_id,
            loc_lookup=loc_lookup,
            props_by_id=props_by_id,
            prop_lookup=prop_lookup,
            world_mgr=world_mgr,
            prev_sb_in_scene=preceding_map.get(int(sb["id"])),
            persist_report=persist_report,
        )
        results.append(res)

    if (storyboard_id is not None or shot_id is not None) and len(results) == 1:
        return results[0]

    passed_cnt = sum(1 for r in results if r["passed"])
    failed_cnt = len(results) - passed_cnt
    all_ok = failed_cnt == 0 and len(results) > 0
    return {
        "film_id": fid,
        "passed": all_ok,
        "technical_passed": all_ok,
        "verdict": "PASS" if all_ok else "FAIL",
        "total_shots": len(results),
        "passed_count": passed_cnt,
        "failed_count": failed_cnt,
        "shot_reports": results,
        "needs_user_approval": True,
    }


class StoryboardPlanner:
    """Manages Stage 05 Storyboard & Shot Design, single-shot edits, and artistic approvals."""

    def __init__(self, db: DB, world_manager: CharacterWorldManager | None = None) -> None:
        self.db = db
        self.world = world_manager or CharacterWorldManager(db)

    def _resolve_target_storyboard(
        self,
        film_id: int,
        target_id: int | None = None,
        *,
        storyboard_id: int | None = None,
        shot_id: int | None = None,
    ) -> dict[str, Any]:
        fid = int(film_id)
        if storyboard_id is not None:
            sb = self.db.get_storyboard_asset(int(storyboard_id))
            if sb is None or int(sb["film_id"]) != fid:
                raise KeyError(f"Storyboard #{storyboard_id} not found in film #{fid}")
            return sb
        if shot_id is not None:
            rows = self.db.list_storyboard_assets(fid, shot_id=int(shot_id))
            if not rows:
                raise KeyError(f"Storyboard for shot #{shot_id} not found in film #{fid}")
            return rows[0]
        if target_id is not None:
            sb = self.db.get_storyboard_asset(int(target_id))
            if sb is not None and int(sb["film_id"]) == fid:
                return sb
            rows = self.db.list_storyboard_assets(fid, shot_id=int(target_id))
            if rows:
                return rows[0]
            raise KeyError(f"Storyboard or shot #{target_id} not found in film #{fid}")
        raise PreprodError("Must supply target_id, storyboard_id, or shot_id.")

    def _build_shot_storyboard_payload(
        self,
        film: dict[str, Any],
        shot: dict[str, Any],
        *,
        shot_idx: int,
        total_in_scene: int,
        idx_in_scene: int,
        scene: dict[str, Any] | None,
        chars_by_key: dict[str, dict[str, Any]],
        locs_by_key: dict[str, dict[str, Any]],
        props_by_key: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        fid = int(film["id"])
        ratio = _film_aspect_ratio(film)
        style = _film_visual_style(film)
        duration = _shot_duration(shot)
        shot_order = _shot_number(shot, fallback_idx=shot_idx)

        char_objs: list[dict[str, Any]] = []
        seen_cids: set[int] = set()
        for cref in _shot_character_refs(shot, scene):
            cobj = _resolve_entity(cref, chars_by_key)
            if cobj and int(cobj["id"]) not in seen_cids:
                seen_cids.add(int(cobj["id"]))
                char_objs.append(cobj)

        char_states: list[dict[str, Any]] = []
        for cobj in char_objs:
            char_states.append(
                self.world.resolve_character_state(
                    fid,
                    int(cobj["id"]),
                    scene_id=int(scene["id"]) if scene else None,
                    shot_id=int(shot["id"]),
                )
            )

        loc_obj: dict[str, Any] | None = None
        if scene and scene.get("location_id") is not None:
            loc_obj = _resolve_entity(scene["location_id"], locs_by_key)
        if loc_obj is None:
            loc_obj = _resolve_entity(shot.get("location_id") or shot.get("location"), locs_by_key)

        prop_objs: list[dict[str, Any]] = []
        seen_pids: set[int] = set()
        raw_prop_refs = _shot_prop_refs(shot)
        for st in char_states:
            raw_prop_refs.extend(st.get("props_carried") or [])
        for pref in raw_prop_refs:
            pobj = _resolve_entity(pref, props_by_key)
            if pobj and int(pobj["id"]) not in seen_pids:
                seen_pids.add(int(pobj["id"]))
                prop_objs.append(pobj)

        sides = shot.get("sides") if isinstance(shot.get("sides"), dict) and shot["sides"] else (
            scene_sides(
                {"characters": [c["name"] for c in char_objs]},
                [{"id": c.get("char_key"), "name": c["name"]} for c in char_objs],
            )
            if char_objs
            else {}
        )
        frame_meta = framing_for_shot(
            shot,
            shot_index_in_scene=idx_in_scene,
            total_shots_in_scene=max(1, total_in_scene),
            sides=sides,
        )

        shot_type = str(
            shot.get("shot_type") or shot.get("framing") or frame_meta.get("shot_size") or "medium shot"
        ).strip()
        camera_angle = str(shot.get("camera_angle") or "eye-level straight-on").strip()
        camera_level = str(
            shot.get("camera_level")
            or ("low-level" if "low" in _canon(camera_angle) else ("high-level" if "high" in _canon(camera_angle) else "eye-level"))
        ).strip()
        camera_movement = str(
            shot.get("camera_movement") or shot.get("camera") or "locked-off static"
        ).strip()
        lens = str(shot.get("lens") or "35mm").strip()

        side_notes = [f"{nm} on {pos.upper()}" for nm, pos in sides.items()] if sides else []
        subject_position = str(
            shot.get("subject_position")
            or (
                f"{'; '.join(side_notes)} ({frame_meta.get('look_direction', 'natural eyeline')})"
                if side_notes
                else "Primary subject centered in balanced rule-of-thirds position"
            )
        ).strip()
        composition = str(
            shot.get("composition")
            or (
                f"Single {ratio} cinematic frame, {shot_type}, rule-of-thirds depth, "
                f"{frame_meta.get('axis_note', 'balanced staging')}"
            )
        ).strip()

        action_txt = str(shot.get("action") or "Subtle dramatic interaction").strip()
        movement_direction = str(
            shot.get("movement_direction")
            or f"Subject performs {action_txt}; camera executes {camera_movement}"
        ).strip()

        lighting = str(
            shot.get("lighting")
            or next((st["lighting_condition"] for st in char_states if st.get("lighting_condition")), "")
            or (scene.get("lighting_mood") if scene else "")
            or (scene.get("time_of_day") if scene else "")
            or (loc_obj.get("time_of_day_default") if loc_obj else "")
            or "natural cinematic key and ambient fill lighting"
        ).strip()
        color_tone = str(
            shot.get("color_tone")
            or shot.get("color_palette")
            or (scene.get("color_palette") if scene else "")
            or (loc_obj.get("color_palette") if loc_obj else "")
            or "balanced natural film color grade"
        ).strip()

        loc_label = (loc_obj["name"] if loc_obj else "") or str(
            (scene or {}).get("location_name") or shot.get("location") or "cinematic set"
        )
        tod_label = str((scene or {}).get("time_of_day") or shot.get("time_of_day") or "").strip()
        prop_names = [p["name"] for p in prop_objs]
        prop_phrase = f" with props {', '.join(prop_names)}" if prop_names else ""
        char_state_phrase = "; ".join(
            f"{st['name']} ({st.get('costume') or 'default wardrobe'}, {st.get('emotional_state') or 'focused'})"
            for st in char_states
        )
        lines = _shot_lines(shot)
        mouth_note = "lips closed prior to speech" if lines else "lips closed in silent reaction"

        shot_description = (
            f"At {loc_label}"
            + (f" ({tod_label})" if tod_label else "")
            + f": {action_txt}."
            + (f" Characters: {char_state_phrase}." if char_state_phrase else "")
            + (f" Props: {', '.join(prop_names)}." if prop_names else "")
        ).strip()

        start_frame_desc = str(
            shot.get("start_frame_description")
            or shot.get("start_frame_desc")
            or (
                f"Opening frame in {loc_label}: {char_state_phrase or 'subject'} positioned as "
                f"{subject_position}{prop_phrase}, {mouth_note}, {lighting}."
            )
        ).strip()
        end_frame_desc = str(
            shot.get("end_frame_description")
            or shot.get("end_frame_desc")
            or (
                f"Closing frame after {movement_direction}: {char_state_phrase or 'subject'} "
                f"completes '{action_txt}'{prop_phrase}, {lighting}."
            )
        ).strip()

        dialogue_timing = _compute_dialogue_timing(lines, duration)
        sound_cues = _normalize_sound_cues(shot, duration)
        continuity_reqs = {
            "character_ids": [int(c["id"]) for c in char_objs],
            "character_names": [c["name"] for c in char_objs],
            "character_state_ids": [
                sid for st in char_states for sid in st.get("source_state_ids", [])
            ],
            "location_id": int(loc_obj["id"]) if loc_obj else None,
            "location_name": loc_label,
            "prop_ids": [int(p["id"]) for p in prop_objs],
            "prop_names": prop_names,
            "sides": sides,
            "aspect_ratio": ratio,
            "expected_camera_angle": str(shot.get("camera_angle") or "").strip(),
            "expected_camera_level": str(shot.get("camera_level") or "").strip(),
            "lighting_mood": lighting,
            "time_of_day": tod_label,
        }

        sb_payload: dict[str, Any] = {
            "scene_id": int(scene["id"]) if scene else None,
            "shot_id": int(shot["id"]),
            "shot_order": shot_order,
            "shot_description": shot_description,
            "shot_type": shot_type,
            "camera_level": camera_level,
            "camera_angle": camera_angle,
            "lens": lens,
            "camera_movement": camera_movement,
            "composition": composition,
            "subject_position": subject_position,
            "movement_direction": movement_direction,
            "lighting": lighting,
            "color_tone": color_tone,
            "start_frame_desc": start_frame_desc,
            "end_frame_desc": end_frame_desc,
            "start_frame_description": start_frame_desc,
            "end_frame_description": end_frame_desc,
            "dialogue_timing": dialogue_timing,
            "sound_cues": sound_cues,
            "continuity_reqs": continuity_reqs,
            "aspect_ratio": ratio,
        }
        sb_payload["storyboard_prompt"] = build_storyboard_prompt(
            sb_payload,
            project_aspect_ratio=ratio,
            visual_style=style,
            character_states=char_states,
            location=loc_obj,
            props=prop_objs,
        )
        links = {
            "character_ids": [int(c["id"]) for c in char_objs],
            "character_state_ids": continuity_reqs["character_state_ids"],
            "location_id": int(loc_obj["id"]) if loc_obj else None,
            "prop_ids": [int(p["id"]) for p in prop_objs],
        }
        return sb_payload, links

    def _wire_storyboard_dependencies(
        self,
        film_id: int,
        sb_id: int,
        shot_id: int | None,
        links: dict[str, Any],
    ) -> None:
        fid = int(film_id)
        if shot_id is not None:
            _safe_add_edge(self.db, fid, "storyboard_asset", sb_id, "shot", int(shot_id), relation="designs_shot")
        for cid in links.get("character_ids") or []:
            _safe_add_edge(self.db, fid, "character", int(cid), "storyboard_asset", sb_id, relation="appears_in")
        for cs_id in links.get("character_state_ids") or []:
            _safe_add_edge(
                self.db, fid, "character_state", int(cs_id), "storyboard_asset", sb_id, relation="state_for_storyboard"
            )
        if links.get("location_id") is not None:
            _safe_add_edge(
                self.db,
                fid,
                "location",
                int(links["location_id"]),
                "storyboard_asset",
                sb_id,
                relation="setting_for",
            )
        for pid in links.get("prop_ids") or []:
            _safe_add_edge(self.db, fid, "prop", int(pid), "storyboard_asset", sb_id, relation="prop_in")

        # Also wire active reference assets belonging to those entities
        all_refs = self.db.list_reference_assets(film_id=fid)
        for ref in all_refs:
            etype = str(ref.get("entity_type") or "")
            eid = ref.get("entity_id")
            if eid is None:
                continue
            eid_int = int(eid)
            if (
                (etype in _CHARACTER_REF_TYPES and eid_int in set(links.get("character_ids") or []))
                or (etype in _LOCATION_REF_TYPES and eid_int == links.get("location_id"))
                or (etype == "prop" and eid_int in set(links.get("prop_ids") or []))
            ):
                _safe_add_edge(
                    self.db,
                    fid,
                    "reference_asset",
                    int(ref["id"]),
                    "storyboard_asset",
                    sb_id,
                    relation="reference_for_storyboard",
                )

    def design_shot_storyboard(
        self,
        film_id: int,
        shot_id: int,
        *,
        overwrite: bool = True,
        run_qc: bool = False,
    ) -> dict[str, Any]:
        """Create or update a single shot's Stage 05 storyboard record."""
        res = self.design_storyboard(
            film_id,
            shot_ids=[int(shot_id)],
            overwrite=overwrite,
            run_qc=run_qc,
        )
        return res["storyboards"][0]

    def design_storyboard(
        self,
        film_id: int,
        *,
        shot_ids: list[int] | None = None,
        overwrite: bool = True,
        run_qc: bool = True,
    ) -> dict[str, Any]:
        """Generate Stage 05 storyboard_assets with all 13 mandatory fields and DAG wiring."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Film #{fid} not found")

        shots = self.db.get_shots(fid)
        if not shots:
            raise PreprodError(f"Film #{fid} has no shots for storyboard design.")

        chars = self.db.list_characters(film_id=fid)
        locs = self.db.list_locations(film_id=fid)
        props = self.db.list_props(film_id=fid)
        if not chars and (film.get("bible") or {}).get("characters"):
            self.world.bootstrap_from_film_bible(fid)
            chars = self.db.list_characters(film_id=fid)
            locs = self.db.list_locations(film_id=fid)
            props = self.db.list_props(film_id=fid)

        chars_by_key = _build_entity_lookup(chars, "char_key")
        locs_by_key = _build_entity_lookup(locs, "location_key")
        props_by_key = _build_entity_lookup(props, "prop_key")

        target_set = {int(x) for x in shot_ids} if shot_ids is not None else None
        existing_by_shot = {
            int(sb["shot_id"]): sb
            for sb in self.db.list_storyboard_assets(fid)
            if sb.get("shot_id") is not None
        }

        scene_groups: dict[Any, list[dict[str, Any]]] = {}
        for sh in shots:
            sc = _find_scene_for_shot(self.db, fid, sh)
            sc_key = int(sc["id"]) if sc else int(sh.get("scene_num") or 1)
            scene_groups.setdefault(sc_key, []).append(sh)

        saved_storyboards: list[dict[str, Any]] = []
        for s_idx, shot in enumerate(shots):
            sh_id = int(shot["id"])
            if target_set is not None and sh_id not in target_set:
                continue
            sc = _find_scene_for_shot(self.db, fid, shot)
            sc_key = int(sc["id"]) if sc else int(shot.get("scene_num") or 1)
            sc_list = scene_groups.get(sc_key, [shot])
            idx_in_scene = next((i for i, item in enumerate(sc_list) if int(item["id"]) == sh_id), 0)

            existing = existing_by_shot.get(sh_id)
            if existing is not None and not overwrite:
                saved_storyboards.append(existing)
                continue

            payload, links = self._build_shot_storyboard_payload(
                film,
                shot,
                shot_idx=s_idx,
                total_in_scene=len(sc_list),
                idx_in_scene=idx_in_scene,
                scene=sc,
                chars_by_key=chars_by_key,
                locs_by_key=locs_by_key,
                props_by_key=props_by_key,
            )

            if existing is not None:
                payload["version"] = int(existing.get("version") or 1) + 1
                payload["approved"] = False
                payload["dirty"] = False
                payload["dirty_reason"] = ""
                payload["qc_status"] = "NOT_STARTED"
                sb = self.db.update_storyboard_asset(int(existing["id"]), **payload)
            else:
                payload["version"] = 1
                payload["approved"] = False
                payload["dirty"] = False
                payload["qc_status"] = "NOT_STARTED"
                sb = self.db.create_storyboard_asset(fid, **payload)

            self._wire_storyboard_dependencies(fid, int(sb["id"]), sh_id, links)
            saved_storyboards.append(sb)

        qc_summary: dict[str, Any] | None = None
        if run_qc and saved_storyboards:
            if target_set is not None and len(saved_storyboards) == 1:
                qc_summary = evaluate_storyboard_qc(
                    self.db, fid, storyboard_id=int(saved_storyboards[0]["id"])
                )
            else:
                qc_summary = evaluate_storyboard_qc(self.db, fid)
            # Reload hydrated records after QC updates
            saved_storyboards = [
                self.db.get_storyboard_asset(int(s["id"])) or s for s in saved_storyboards
            ]

        return {
            "film_id": fid,
            "storyboards": saved_storyboards,
            "qc": qc_summary,
        }

    def edit_storyboard_shot(
        self,
        film_id: int,
        target_id: int | None = None,
        *,
        storyboard_id: int | None = None,
        shot_id: int | None = None,
        mark_downstream_dirty: bool = True,
        **updates: Any,
    ) -> dict[str, Any]:
        """Edit one storyboard shot in isolation without regenerating other project shots."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Film #{fid} not found")
        sb = self._resolve_target_storyboard(
            fid, target_id, storyboard_id=storyboard_id, shot_id=shot_id
        )
        sb_id = int(sb["id"])

        payload = dict(updates)
        if "start_frame_description" in payload and "start_frame_desc" not in payload:
            payload["start_frame_desc"] = payload["start_frame_description"]
        elif "start_frame_desc" in payload and "start_frame_description" not in payload:
            payload["start_frame_description"] = payload["start_frame_desc"]
        if "end_frame_description" in payload and "end_frame_desc" not in payload:
            payload["end_frame_desc"] = payload["end_frame_description"]
        elif "end_frame_desc" in payload and "end_frame_description" not in payload:
            payload["end_frame_description"] = payload["end_frame_desc"]

        payload["version"] = int(sb.get("version") or 1) + 1
        payload["approved"] = False
        payload["dirty"] = False
        payload["dirty_reason"] = ""
        payload["qc_status"] = "NEEDS_REVIEW"

        merged = {**sb, **payload}
        if "storyboard_prompt" not in payload:
            cont = merged.get("continuity_reqs") if isinstance(merged.get("continuity_reqs"), dict) else {}
            locs = {int(l["id"]): l for l in self.db.list_locations(film_id=fid)}
            props = {int(p["id"]): p for p in self.db.list_props(film_id=fid)}
            c_states: list[dict[str, Any]] = []
            for cid in cont.get("character_ids") or []:
                try:
                    c_states.append(
                        self.world.resolve_character_state(
                            fid,
                            int(cid),
                            scene_id=merged.get("scene_id"),
                            shot_id=merged.get("shot_id"),
                        )
                    )
                except KeyError:
                    pass
            loc_obj = locs.get(int(cont["location_id"])) if cont.get("location_id") is not None else None
            prop_objs = [props[int(pid)] for pid in (cont.get("prop_ids") or []) if int(pid) in props]
            payload["storyboard_prompt"] = build_storyboard_prompt(
                merged,
                project_aspect_ratio=_film_aspect_ratio(film),
                visual_style=_film_visual_style(film),
                character_states=c_states,
                location=loc_obj,
                props=prop_objs,
            )

        updated = self.db.update_storyboard_asset(sb_id, **payload)
        invalidation = None
        if mark_downstream_dirty:
            invalidation = mark_dirty_downstream(
                self.db,
                fid,
                "storyboard_asset",
                sb_id,
                reason="storyboard_shot_edited",
            )
            # Clear the echo dirty flag on the just-edited storyboard source itself while
            # keeping downstream shots, frames, and clips marked stale.
            updated = self.db.update_storyboard_asset(sb_id, dirty=False, dirty_reason="")
        return {
            "ok": True,
            "storyboard": updated,
            "invalidation": invalidation,
        }

    def approve_storyboard_shot(
        self,
        film_id: int,
        target_id: int | None = None,
        *,
        storyboard_id: int | None = None,
        shot_id: int | None = None,
        actor: str = "director",
        reason: str = "",
        allow_override: bool = False,
    ) -> dict[str, Any]:
        """Grant human artistic approval to a single storyboard shot."""
        fid = int(film_id)
        human = _require_human_actor(actor, "storyboard_asset")
        sb = self._resolve_target_storyboard(
            fid, target_id, storyboard_id=storyboard_id, shot_id=shot_id
        )
        sb_id = int(sb["id"])

        cur_qc = str(sb.get("qc_status") or "NOT_STARTED").upper()
        if cur_qc in ("NOT_STARTED", "NEEDS_REVIEW"):
            qc_res = evaluate_storyboard_qc(self.db, fid, storyboard_id=sb_id)
            cur_qc = qc_res["verdict"]

        was_fail = cur_qc == "FAIL"
        if was_fail:
            if not allow_override:
                raise InvalidTransitionError(
                    f"Storyboard #{sb_id} failed Storyboard QC; fix issues or pass allow_override=True with reason."
                )
            if not str(reason or "").strip():
                raise InvalidTransitionError(
                    "Approving a failed storyboard with allow_override=True requires a non-empty reason."
                )

        updated = self.db.update_storyboard_asset(
            sb_id,
            approved=True,
            dirty=False,
            dirty_reason="",
            qc_status="PASS" if not was_fail else "APPROVED",
        )
        approval = self.db.create_approval_record(
            fid,
            "stage_05_storyboard",
            "EXCEPTION_OVERRIDE" if was_fail else "APPROVED",
            target_type="storyboard_asset",
            target_id=sb_id,
            actor=human,
            reason=reason or "Storyboard shot approved",
            source_version=int(updated.get("version") or 1),
            metadata={"shot_id": updated.get("shot_id")},
        )
        return {
            "ok": True,
            "storyboard": updated,
            "approval": approval,
        }

    def evaluate_qc(
        self,
        film_id: int,
        *,
        storyboard_id: int | None = None,
        shot_id: int | None = None,
        persist_report: bool = True,
    ) -> dict[str, Any]:
        return evaluate_storyboard_qc(
            self.db,
            film_id,
            storyboard_id=storyboard_id,
            shot_id=shot_id,
            persist_report=persist_report,
        )

    def list_storyboards(
        self,
        film_id: int,
        *,
        scene_id: int | None = None,
        shot_id: int | None = None,
        dirty_only: bool = False,
    ) -> list[dict[str, Any]]:
        return self.db.list_storyboard_assets(
            int(film_id),
            scene_id=scene_id,
            shot_id=shot_id,
            dirty_only=dirty_only,
        )


# ---------------------------------------------------------------------------
# Stage 06 — Reference & Frame Generation Registry
# ---------------------------------------------------------------------------


def probe_image_health(file_path: Path | str) -> dict[str, Any]:
    """Probe an image file via Pillow verify() + full pixel load() without trusting file extension."""
    path = Path(file_path)
    if not path.is_file():
        return {
            "ok": False,
            "exists": False,
            "file_path": str(path),
            "file_size": 0,
            "detected_format": "",
            "mime_type": "",
            "width": 0,
            "height": 0,
            "mode": "",
            "sha256": "",
            "error": "file_missing",
        }
    file_size = int(path.stat().st_size)
    if file_size <= 0:
        return {
            "ok": False,
            "exists": True,
            "file_path": str(path),
            "file_size": 0,
            "detected_format": "",
            "mime_type": "",
            "width": 0,
            "height": 0,
            "mode": "",
            "sha256": "",
            "error": "empty_file",
        }

    try:
        with Image.open(path) as verify_im:
            verify_im.verify()
        with Image.open(path) as full_im:
            full_im.load()
            fmt = str(full_im.format or "").upper()
            width, height = full_im.size
            mode = str(full_im.mode or "")
    except (UnidentifiedImageError, OSError, SyntaxError, EOFError, ValueError) as exc:
        return {
            "ok": False,
            "exists": True,
            "file_path": str(path),
            "file_size": file_size,
            "detected_format": "",
            "mime_type": detect_file_mime(path),
            "width": 0,
            "height": 0,
            "mode": "",
            "sha256": "",
            "error": "corrupted_image",
            "detail": str(exc),
        }

    if width <= 0 or height <= 0 or fmt not in _VALID_IMAGE_FORMATS:
        return {
            "ok": False,
            "exists": True,
            "file_path": str(path),
            "file_size": file_size,
            "detected_format": fmt,
            "mime_type": detect_file_mime(path),
            "width": int(width),
            "height": int(height),
            "mode": mode,
            "sha256": "",
            "error": "invalid_image_dimensions_or_format",
        }

    return {
        "ok": True,
        "exists": True,
        "file_path": str(path),
        "file_size": file_size,
        "detected_format": fmt,
        "mime_type": detect_file_mime(path),
        "width": int(width),
        "height": int(height),
        "mode": mode,
        "sha256": compute_file_sha256(path),
        "error": "",
    }


validate_image_health = probe_image_health


def needs_regeneration(
    asset: dict[str, Any] | int | str | None,
    prompt: str = "",
    settings: dict[str, Any] | None = None,
    input_hashes: dict[str, Any] | list[Any] | None = None,
    *,
    db: DB | None = None,
) -> bool:
    """Return False ONLY when asset is already APPROVED, healthy on disk, SHA-256 matches, and inputs are unchanged."""
    rec: dict[str, Any] | None = None
    if isinstance(asset, dict):
        rec = asset
    elif db is not None and asset is not None:
        if isinstance(asset, int) or str(asset).isdigit():
            rec = db.get_reference_asset(int(asset))
        else:
            rec = db.get_artifact_manifest(str(asset))

    if not rec:
        return True
    if bool(rec.get("dirty")):
        return True

    is_manifest_only = ("unique_id" in rec) and ("entity_type" not in rec) and ("status" not in rec)
    if is_manifest_only:
        gen_settings = rec.get("generation_settings") if isinstance(rec.get("generation_settings"), dict) else {}
        val_status = str(rec.get("validation_status") or "").strip().upper()
        approved_flag = bool(rec.get("approved")) if "approved" in rec else bool(gen_settings.get("approved", False))
        if val_status not in ("APPROVED", "VALID") or not approved_flag:
            return True
        recorded_prompt = str(rec.get("prompt_text") or gen_settings.get("prompt_text") or "")
        recorded_prompt_hash = str(rec.get("prompt_hash") or gen_settings.get("prompt_hash") or "")
        recorded_settings = gen_settings.get("settings") if "settings" in gen_settings else gen_settings
        recorded_settings_hash = str(gen_settings.get("settings_hash") or "")
        recorded_inputs = gen_settings.get("input_hashes", {})
        recorded_inputs_hash = str(gen_settings.get("input_hashes_digest") or "")
    else:
        status = str(rec.get("status") or "").strip().upper()
        if status != "APPROVED":
            return True
        if "approved" in rec and not bool(rec["approved"]):
            return True
        recorded_prompt = str(rec.get("prompt_text") or "")
        recorded_prompt_hash = str(rec.get("prompt_hash") or "")
        recorded_settings = rec.get("settings") if "settings" in rec else rec.get("generation_settings", {})
        recorded_settings_hash = str(rec.get("settings_hash") or "")
        recorded_inputs = rec.get("input_hashes", {})
        recorded_inputs_hash = str(rec.get("input_hashes_digest") or "")

    file_path = str(rec.get("file_path") or "").strip()
    recorded_hash = str(rec.get("content_hash") or "").strip()
    if not file_path or not recorded_hash:
        return True

    etype = str(rec.get("entity_type") or rec.get("artifact_type") or "").strip().lower()
    if etype == "voice":
        path_obj = Path(file_path)
        if not path_obj.is_file() or path_obj.stat().st_size <= 0:
            return True
        actual_hash = compute_file_sha256(path_obj)
    else:
        health = probe_image_health(file_path)
        if not health["ok"]:
            return True
        actual_hash = health["sha256"]

    if actual_hash != recorded_hash:
        return True

    prompt_clean = str(prompt or "")
    if recorded_prompt_hash:
        if compute_bytes_sha256(prompt_clean.encode("utf-8")) != recorded_prompt_hash:
            return True
    elif prompt_clean != recorded_prompt:
        return True

    norm_settings = settings if settings is not None else {}
    if recorded_settings_hash:
        if _canonical_hash(norm_settings) != recorded_settings_hash:
            return True
    else:
        clean_rec_settings = copy.deepcopy(recorded_settings) if isinstance(recorded_settings, dict) else {}
        clean_rec_settings.pop("approved", None)
        if _canonical_json(norm_settings) != _canonical_json(clean_rec_settings):
            return True

    norm_inputs = input_hashes if input_hashes is not None else {}
    if recorded_inputs_hash:
        if _canonical_hash(norm_inputs) != recorded_inputs_hash:
            return True
    elif _canonical_json(norm_inputs) != _canonical_json(recorded_inputs if recorded_inputs is not None else {}):
        return True

    return False


class ReferenceFrameRegistry:
    """Manages Stage 06 Reference Asset Registry, Frame Planning, Lighting Validation & Provenance."""

    def __init__(self, db: DB, world_manager: CharacterWorldManager | None = None) -> None:
        self.db = db
        self.world = world_manager or CharacterWorldManager(db)

    @staticmethod
    def validate_image(file_path: Path | str) -> dict[str, Any]:
        return probe_image_health(file_path)

    def needs_regeneration(
        self,
        asset: dict[str, Any] | int | str | None,
        prompt: str = "",
        settings: dict[str, Any] | None = None,
        input_hashes: dict[str, Any] | list[Any] | None = None,
    ) -> bool:
        return needs_regeneration(asset, prompt, settings, input_hashes, db=self.db)

    def register_reference(
        self,
        film_id: int | None,
        *,
        entity_type: str,
        entity_id: int | None,
        ref_key: str = "",
        variant_label: str = "default",
        file_path: Path | str = "",
        prompt_text: str = "",
        settings: dict[str, Any] | None = None,
        input_hashes: dict[str, Any] | list[Any] | None = None,
        source_version: int | None = None,
        status: str = "COMPLETED",
        approved: bool = False,
        actor: str = "system",
        dependency_refs: list[dict[str, Any]] | None = None,
        validate_image: bool = True,
        series_id: int | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """Register or version-bump a reference asset + SHA-256 ArtifactManifest record."""
        etype = str(entity_type or "").strip().lower()
        if etype not in REFERENCE_ENTITY_TYPES:
            raise PreprodError(f"Unsupported reference entity_type '{entity_type}'.")

        norm_status = normalize_status(status)
        if approved or norm_status == "APPROVED":
            _require_human_actor(actor, f"reference:{etype}")
            norm_status = "APPROVED"
            approved = True

        clean_key = str(ref_key or "").strip() or f"{etype}_{entity_id or 'item'}"
        clean_variant = str(variant_label or "default").strip() or "default"
        norm_settings = copy.deepcopy(settings or {})
        norm_inputs = copy.deepcopy(input_hashes if input_hashes is not None else {})
        prompt_str = str(prompt_text or "")
        prompt_hash = compute_bytes_sha256(prompt_str.encode("utf-8"))
        settings_hash = _canonical_hash(norm_settings)
        inputs_hash = _canonical_hash(norm_inputs)

        existing = None
        if film_id is not None:
            for cand in self.db.list_reference_assets(
                film_id=int(film_id), entity_type=etype, entity_id=entity_id
            ):
                if (
                    str(cand.get("ref_key") or "") == clean_key
                    and str(cand.get("variant_label") or "default") == clean_variant
                ):
                    existing = cand
                    break

        resolved_path = str(file_path or "").strip()
        mime_type = ""
        content_hash = ""
        image_meta: dict[str, Any] = {}
        if resolved_path:
            if validate_image and etype in VISUAL_REFERENCE_ENTITY_TYPES:
                health = probe_image_health(resolved_path)
                if not health["ok"]:
                    raise ImageHealthError(
                        f"Reference image failed health check ({health['error']}): {resolved_path}"
                    )
                mime_type = health["mime_type"]
                content_hash = health["sha256"]
                image_meta = {
                    "detected_format": health["detected_format"],
                    "width": health["width"],
                    "height": health["height"],
                    "mode": health["mode"],
                }
            else:
                p_obj = Path(resolved_path)
                if not p_obj.is_file() or p_obj.stat().st_size <= 0:
                    raise ImageHealthError(f"Reference file missing or empty: {resolved_path}")
                mime_type = detect_file_mime(p_obj)
                content_hash = compute_file_sha256(p_obj)

        prompt_ver = int(existing.get("prompt_version") or 1) if existing else 1
        asset_ver = int(existing.get("asset_version") or 1) if existing else 1
        if existing is not None:
            if prompt_str != str(existing.get("prompt_text") or ""):
                prompt_ver += 1
            if content_hash and content_hash != str(existing.get("content_hash") or ""):
                asset_ver += 1

        ver_src = int(source_version) if source_version is not None else max(prompt_ver, asset_ver)

        ref_fields: dict[str, Any] = {
            "film_id": int(film_id) if film_id is not None else None,
            "series_id": series_id,
            "entity_id": int(entity_id) if entity_id is not None else None,
            "ref_key": clean_key,
            "variant_label": clean_variant,
            "file_path": resolved_path,
            "mime_type": mime_type,
            "content_hash": content_hash,
            "prompt_text": prompt_str,
            "prompt_version": prompt_ver,
            "asset_version": asset_ver,
            "status": norm_status,
            "approved": bool(approved),
            "dirty": False,
            "dirty_reason": "",
            "prompt_hash": prompt_hash,
            "settings": norm_settings,
            "settings_hash": settings_hash,
            "input_hashes": norm_inputs,
            "input_hashes_digest": inputs_hash,
            **image_meta,
            **extra,
        }

        if existing is not None:
            saved_ref = self.db.update_reference_asset(int(existing["id"]), **ref_fields)
        else:
            saved_ref = self.db.create_reference_asset(etype, **ref_fields)

        ref_id = int(saved_ref["id"])
        dep_refs = list(dependency_refs or [])
        if etype in _CHARACTER_REF_TYPES and entity_id is not None:
            dep_refs.append({"node_type": "character", "node_id": int(entity_id)})
        elif etype in _LOCATION_REF_TYPES and entity_id is not None:
            dep_refs.append({"node_type": "location", "node_id": int(entity_id)})
        elif etype == "prop" and entity_id is not None:
            dep_refs.append({"node_type": "prop", "node_id": int(entity_id)})
        dep_refs.append({"node_type": "reference_asset", "node_id": ref_id})

        if film_id is not None:
            fid = int(film_id)
            if etype in _CHARACTER_REF_TYPES and entity_id is not None:
                _safe_add_edge(self.db, fid, "character", int(entity_id), "reference_asset", ref_id, relation="ref_of")
            elif etype in _LOCATION_REF_TYPES and entity_id is not None:
                _safe_add_edge(self.db, fid, "location", int(entity_id), "reference_asset", ref_id, relation="ref_of")
            elif etype == "prop" and entity_id is not None:
                _safe_add_edge(self.db, fid, "prop", int(entity_id), "reference_asset", ref_id, relation="ref_of")

        if resolved_path and film_id is not None:
            manifest_uid = str(saved_ref.get("manifest_uid") or f"ref_{ref_id}_{clean_variant}")
            manifest_rec = ArtifactManifest.register(
                self.db,
                project_id=int(film_id),
                file_path=resolved_path,
                source_version=ver_src,
                generation_settings={
                    "prompt_text": prompt_str,
                    "prompt_hash": prompt_hash,
                    "prompt_version": prompt_ver,
                    "asset_version": asset_ver,
                    "settings": norm_settings,
                    "settings_hash": settings_hash,
                    "input_hashes": norm_inputs,
                    "input_hashes_digest": inputs_hash,
                    "approved": bool(approved),
                },
                validation_status="APPROVED" if approved else "VALID",
                dependency_refs=dep_refs,
                unique_id=manifest_uid,
                project_type="film",
                film_id=int(film_id),
                artifact_type=etype,
                content_hash=content_hash,
                mime_type=mime_type,
                require_file=True,
                wire_dependencies=True,
            )
            saved_ref = self.db.update_reference_asset(
                ref_id,
                manifest_uid=manifest_rec["unique_id"],
            )

        return saved_ref

    def approve_reference(
        self,
        film_id: int,
        ref_id: int,
        *,
        actor: str = "director",
        reason: str = "",
    ) -> dict[str, Any]:
        """Verify image health and SHA-256 integrity before granting human APPROVED status."""
        fid = int(film_id)
        human = _require_human_actor(actor, "reference_asset")
        ref = self.db.get_reference_asset(int(ref_id))
        if ref is None or (ref.get("film_id") is not None and int(ref["film_id"]) != fid):
            raise KeyError(f"Reference asset #{ref_id} not found in film #{fid}")

        fpath = str(ref.get("file_path") or "").strip()
        if not fpath:
            raise ImageHealthError(f"Cannot approve reference #{ref_id}: file_path is empty.")
        etype = str(ref.get("entity_type") or "").strip().lower()
        if etype in VISUAL_REFERENCE_ENTITY_TYPES:
            health = probe_image_health(fpath)
            if not health["ok"]:
                raise ImageHealthError(
                    f"Cannot approve unhealthy reference #{ref_id} ({health['error']}): {fpath}"
                )
            actual_hash = health["sha256"]
        else:
            p_obj = Path(fpath)
            if not p_obj.is_file() or p_obj.stat().st_size <= 0:
                raise ImageHealthError(f"Cannot approve missing/empty reference #{ref_id}: {fpath}")
            actual_hash = compute_file_sha256(p_obj)

        recorded_hash = str(ref.get("content_hash") or "").strip()
        if recorded_hash and actual_hash != recorded_hash:
            raise ImageHealthError(
                f"Cannot approve tampered reference #{ref_id}: SHA-256 mismatch."
            )

        manifest_uid = str(ref.get("manifest_uid") or "").strip()
        if manifest_uid:
            chk = verify_artifact_integrity(self.db, manifest_uid)
            if not chk["exists"] or not chk.get("hash_match", False):
                raise ImageHealthError(
                    f"Artifact integrity verification failed for reference #{ref_id}: {chk.get('error')}"
                )
            art = self.db.get_artifact_manifest(manifest_uid)
            gen_settings = dict((art or {}).get("generation_settings") or {})
            gen_settings["approved"] = True
            self.db.update_artifact_manifest(
                manifest_uid,
                validation_status="APPROVED",
                generation_settings=gen_settings,
                dirty=False,
                dirty_reason="",
            )

        updated = self.db.update_reference_asset(
            int(ref_id),
            content_hash=recorded_hash or actual_hash,
            status="APPROVED",
            approved=True,
            dirty=False,
            dirty_reason="",
        )
        approval = self.db.create_approval_record(
            fid,
            "stage_06_refs_frames",
            "APPROVED",
            target_type="reference_asset",
            target_id=int(ref_id),
            actor=human,
            reason=reason or "Reference asset approved",
            source_version=int(updated.get("asset_version") or 1),
            metadata={"entity_type": etype, "content_hash": updated.get("content_hash", "")},
        )
        return {
            "ok": True,
            "reference": updated,
            "approval": approval,
        }

    def map_shot_to_references(
        self,
        film_id: int,
        shot_id: int,
        *,
        max_refs: int = 4,
        require_healthy_files: bool = False,
        wire_dependencies: bool = True,
    ) -> dict[str, Any]:
        """Map a shot to its ordered Stage 06 reference slots and compute upstream input_hashes."""
        fid = int(film_id)
        shot = self.db.get_shot(int(shot_id))
        if shot is None or int(shot["film_id"]) != fid:
            raise KeyError(f"Shot #{shot_id} not found in film #{fid}")
        scene = _find_scene_for_shot(self.db, fid, shot)
        storyboards = self.db.list_storyboard_assets(fid, shot_id=int(shot_id))
        sb = storyboards[0] if storyboards else None

        chars = self.db.list_characters(film_id=fid)
        locs = self.db.list_locations(film_id=fid)
        props = self.db.list_props(film_id=fid)
        char_lookup = _build_entity_lookup(chars, "char_key")
        loc_lookup = _build_entity_lookup(locs, "location_key")
        prop_lookup = _build_entity_lookup(props, "prop_key")

        all_refs = self.db.list_reference_assets(film_id=fid)

        def _pick_best_ref(entity_types: tuple[str, ...], eid: int, preferred_variant: str = "") -> dict[str, Any] | None:
            cands = [
                r
                for r in all_refs
                if str(r.get("entity_type") or "") in entity_types
                and r.get("entity_id") is not None
                and int(r["entity_id"]) == int(eid)
            ]
            if not cands:
                return None
            if require_healthy_files:
                cands = [
                    r
                    for r in cands
                    if r.get("file_path") and probe_image_health(r["file_path"])["ok"]
                ]
                if not cands:
                    return None
            if preferred_variant:
                pref_low = _canon(preferred_variant)
                exact = [
                    r
                    for r in cands
                    if pref_low in _canon(r.get("variant_label")) or pref_low in _canon(r.get("ref_key"))
                ]
                if exact:
                    cands = exact
            # Prefer approved, then latest asset_version, then entity_types order
            cands.sort(
                key=lambda r: (
                    1 if r.get("approved") else 0,
                    int(r.get("asset_version") or 1),
                    -entity_types.index(str(r.get("entity_type"))),
                ),
                reverse=True,
            )
            return cands[0]

        char_slots: list[dict[str, Any]] = []
        loc_slots: list[dict[str, Any]] = []
        prop_slots: list[dict[str, Any]] = []
        missing_refs: list[dict[str, Any]] = []
        input_hashes: dict[str, Any] = {}

        # Characters & dynamic states
        seen_cids: set[int] = set()
        for cref in _shot_character_refs(shot, scene):
            cobj = _resolve_entity(cref, char_lookup)
            if not cobj or int(cobj["id"]) in seen_cids:
                continue
            cid = int(cobj["id"])
            seen_cids.add(cid)
            st = self.world.resolve_character_state(
                fid,
                cid,
                scene_id=int(scene["id"]) if scene else None,
                shot_id=int(shot_id),
            )
            input_hashes[f"character:{cid}"] = {
                "version": int(cobj.get("version") or 1),
                "content_hash": cobj.get("content_hash", ""),
                "state_version": int(st.get("state_version") or 1),
                "costume": st.get("costume", ""),
                "emotional_state": st.get("emotional_state", ""),
                "injury_state": st.get("injury_state", ""),
            }
            ref = _pick_best_ref(
                ("costume", "face", "character", "hairstyle"),
                cid,
                preferred_variant=st.get("costume") or "",
            )
            if ref is None:
                missing_refs.append({"entity_type": "character", "entity_id": cid, "name": cobj["name"]})
            else:
                input_hashes[f"ref:{ref['id']}"] = ref.get("content_hash", "")
                char_slots.append(
                    {
                        "ref_id": int(ref["id"]),
                        "kind": "character",
                        "entity_type": ref["entity_type"],
                        "entity_id": cid,
                        "name": cobj["name"],
                        "desc": ", ".join(
                            p
                            for p in (
                                st.get("physical_appearance", ""),
                                f"wearing {st['costume']}" if st.get("costume") else "",
                                st.get("injury_state", ""),
                            )
                            if p
                        ),
                        "file_path": ref.get("file_path", ""),
                        "content_hash": ref.get("content_hash", ""),
                    }
                )

        # Location & lighting variant
        loc_obj: dict[str, Any] | None = None
        if scene and scene.get("location_id") is not None:
            loc_obj = _resolve_entity(scene["location_id"], loc_lookup)
        if loc_obj is None:
            loc_obj = _resolve_entity(shot.get("location_id") or shot.get("location"), loc_lookup)
        if loc_obj is not None:
            lid = int(loc_obj["id"])
            scene_mood = str((scene or {}).get("lighting_mood") or (sb or {}).get("lighting") or "")
            input_hashes[f"location:{lid}"] = {
                "version": int(loc_obj.get("version") or 1),
                "content_hash": loc_obj.get("content_hash", ""),
                "lighting_mood": scene_mood,
            }
            loc_ref = _pick_best_ref(
                ("lighting_variant", "location"),
                lid,
                preferred_variant=scene_mood,
            )
            if loc_ref is None:
                missing_refs.append({"entity_type": "location", "entity_id": lid, "name": loc_obj["name"]})
            else:
                input_hashes[f"ref:{loc_ref['id']}"] = loc_ref.get("content_hash", "")
                loc_slots.append(
                    {
                        "ref_id": int(loc_ref["id"]),
                        "kind": "scene",
                        "entity_type": loc_ref["entity_type"],
                        "entity_id": lid,
                        "name": loc_obj["name"],
                        "desc": loc_obj.get("description", ""),
                        "file_path": loc_ref.get("file_path", ""),
                        "content_hash": loc_ref.get("content_hash", ""),
                    }
                )

        # Props
        seen_pids: set[int] = set()
        for pref in _shot_prop_refs(shot):
            pobj = _resolve_entity(pref, prop_lookup)
            if not pobj or int(pobj["id"]) in seen_pids:
                continue
            pid = int(pobj["id"])
            seen_pids.add(pid)
            input_hashes[f"prop:{pid}"] = {
                "version": int(pobj.get("version") or 1),
                "content_hash": pobj.get("content_hash", ""),
            }
            prop_ref = _pick_best_ref(("prop",), pid)
            if prop_ref is None:
                missing_refs.append({"entity_type": "prop", "entity_id": pid, "name": pobj["name"]})
            else:
                input_hashes[f"ref:{prop_ref['id']}"] = prop_ref.get("content_hash", "")
                prop_slots.append(
                    {
                        "ref_id": int(prop_ref["id"]),
                        "kind": "prop",
                        "entity_type": prop_ref["entity_type"],
                        "entity_id": pid,
                        "name": pobj["name"],
                        "desc": pobj.get("description", ""),
                        "file_path": prop_ref.get("file_path", ""),
                        "content_hash": prop_ref.get("content_hash", ""),
                    }
                )

        if sb is not None:
            input_hashes[f"storyboard:{sb['id']}"] = int(sb.get("version") or 1)

        is_insert = "insert" in _canon(f"{shot.get('beat_type', '')} {shot.get('framing', '')} {shot.get('shot_type', '')}")
        if is_insert:
            ordered = prop_slots + loc_slots + char_slots
        else:
            ordered = char_slots[:1] + loc_slots[:1] + char_slots[1:] + prop_slots + loc_slots[1:]
        capped = ordered[: max(1, int(max_refs or 4))]

        if wire_dependencies:
            for cid in seen_cids:
                _safe_add_edge(self.db, fid, "character", cid, "shot", int(shot_id), relation="appears_in_shot")
            if loc_obj is not None:
                _safe_add_edge(
                    self.db, fid, "location", int(loc_obj["id"]), "shot", int(shot_id), relation="setting_for_shot"
                )
            for pid in seen_pids:
                _safe_add_edge(self.db, fid, "prop", pid, "shot", int(shot_id), relation="prop_in_shot")
            for slot in capped:
                rid = int(slot["ref_id"])
                _safe_add_edge(self.db, fid, "reference_asset", rid, "shot", int(shot_id), relation="mapped_to_shot")
                if sb is not None:
                    _safe_add_edge(
                        self.db,
                        fid,
                        "reference_asset",
                        rid,
                        "storyboard_asset",
                        int(sb["id"]),
                        relation="mapped_to_storyboard",
                    )

        return {
            "film_id": fid,
            "shot_id": int(shot_id),
            "storyboard_id": int(sb["id"]) if sb else None,
            "slots": capped,
            "missing_references": missing_refs,
            "input_hashes": input_hashes,
            "input_hashes_digest": _canonical_hash(input_hashes),
        }

    @staticmethod
    def _ordinal_slot_clause(slots: list[dict[str, Any]]) -> str:
        words = ("first", "second", "third", "fourth", "fifth", "sixth")
        clauses: list[str] = []
        for idx, slot in enumerate(slots[: len(words)]):
            ord_w = words[idx]
            kind = str(slot.get("kind") or "character")
            name = str(slot.get("name") or f"asset_{idx + 1}")
            desc = str(slot.get("desc") or "").strip()
            if kind == "scene":
                clauses.append(
                    f"use the {ord_w} image strictly as the empty background environment ({name}"
                    + (f": {desc}" if desc else "")
                    + ")"
                )
            elif kind == "prop":
                clauses.append(
                    f"use the {ord_w} image strictly as the physical prop reference for {name}"
                    + (f" ({desc})" if desc else "")
                )
            else:
                clauses.append(
                    f"use the {ord_w} image as the visual identity reference for {name}"
                    + (f" ({desc})" if desc else "")
                )
        if not clauses:
            return ""
        joined = "; ".join(clauses) + "."
        return joined[0].upper() + joined[1:]

    def _plan_single_shot_frames(
        self,
        film: dict[str, Any],
        shot: dict[str, Any],
        *,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fid = int(film["id"])
        sh_id = int(shot["id"])
        ratio = _film_aspect_ratio(film)
        style = _film_visual_style(film)
        frame_settings = {"aspect_ratio": ratio, "visual_style": style, **(settings or {})}

        storyboards = self.db.list_storyboard_assets(fid, shot_id=sh_id)
        sb = storyboards[0] if storyboards else None
        mapping = self.map_shot_to_references(fid, sh_id, wire_dependencies=True)
        slots = mapping["slots"]
        input_hashes = mapping["input_hashes"]
        ordinal_clause = self._ordinal_slot_clause(slots)

        start_desc = str(
            (sb or {}).get("start_frame_desc")
            or (sb or {}).get("start_frame_description")
            or shot.get("action")
            or "Opening composition of shot"
        ).strip()
        end_desc = str(
            (sb or {}).get("end_frame_desc")
            or (sb or {}).get("end_frame_description")
            or ""
        ).strip()
        lighting = str((sb or {}).get("lighting") or shot.get("lighting") or "consistent cinematic lighting").strip()
        color_tone = str((sb or {}).get("color_tone") or shot.get("color_palette") or "natural film color").strip()
        framing = str((sb or {}).get("shot_type") or shot.get("framing") or "medium shot").strip()
        angle = str((sb or {}).get("camera_angle") or shot.get("camera_angle") or "eye-level").strip()

        neg_tail = "STRICTLY NO text, NO borders, NO panel gridlines, NO subtitles, NO watermarks."
        start_prompt = " ".join(
            p
            for p in (
                ordinal_clause,
                f"{style}, {ratio} opening keyframe, {framing}, {angle}.",
                f"Start pose & scene: {start_desc}.",
                f"Lighting: {lighting}; Color tone: {color_tone}.",
                "Lips closed before speech, natural skin texture, five-fingered hands.",
                neg_tail,
            )
            if p
        ).strip()

        needs_end_frame = bool(end_desc and _canon(end_desc) != _canon(start_desc))
        end_prompt = (
            " ".join(
                p
                for p in (
                    ordinal_clause,
                    f"{style}, {ratio} closing keyframe, {framing}, {angle}.",
                    f"End pose & trajectory completion: {end_desc}.",
                    f"Lighting: {lighting}; Color tone: {color_tone}.",
                    neg_tail,
                )
                if p
            ).strip()
            if needs_end_frame
            else ""
        )

        existing_start = next(
            (
                r
                for r in self.db.list_reference_assets(
                    film_id=fid, entity_type="start_frame", entity_id=sh_id
                )
            ),
            None,
        )
        existing_end = next(
            (
                r
                for r in self.db.list_reference_assets(
                    film_id=fid, entity_type="end_frame", entity_id=sh_id
                )
            ),
            None,
        )

        start_regen = self.needs_regeneration(
            existing_start, start_prompt, frame_settings, input_hashes
        )
        end_regen = (
            self.needs_regeneration(existing_end, end_prompt, frame_settings, input_hashes)
            if needs_end_frame
            else False
        )

        return {
            "film_id": fid,
            "shot_id": sh_id,
            "storyboard_id": int(sb["id"]) if sb else None,
            "aspect_ratio": ratio,
            "reference_slots": slots,
            "missing_references": mapping["missing_references"],
            "input_hashes": input_hashes,
            "start_frame": {
                "role": "start_frame",
                "prompt_text": start_prompt,
                "settings": frame_settings,
                "needs_regeneration": start_regen,
                "skip_generation": not start_regen,
                "existing_ref_id": existing_start["id"] if existing_start else None,
            },
            "end_frame": {
                "role": "end_frame",
                "planned": needs_end_frame,
                "prompt_text": end_prompt,
                "settings": frame_settings,
                "needs_regeneration": end_regen,
                "skip_generation": needs_end_frame and (not end_regen),
                "existing_ref_id": existing_end["id"] if existing_end else None,
            },
        }

    def plan_shot_frames(
        self,
        film_id: int,
        shot_id: int | None = None,
        *,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        """Plan Start Frame and End Frame generation specs for a shot or all shots in a film."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Film #{fid} not found")
        if shot_id is not None:
            shot = self.db.get_shot(int(shot_id))
            if shot is None or int(shot["film_id"]) != fid:
                raise KeyError(f"Shot #{shot_id} not found in film #{fid}")
            return self._plan_single_shot_frames(film, shot, settings=settings)

        shots = self.db.get_shots(fid)
        return [self._plan_single_shot_frames(film, sh, settings=settings) for sh in shots]

    def register_shot_frame(
        self,
        film_id: int,
        shot_id: int,
        *,
        frame_role: str = "start_frame",
        file_path: Path | str,
        prompt_text: str = "",
        settings: dict[str, Any] | None = None,
        input_hashes: dict[str, Any] | None = None,
        storyboard_id: int | None = None,
        source_version: int = 1,
        status: str = "COMPLETED",
        approved: bool = False,
        actor: str = "system",
    ) -> dict[str, Any]:
        """Validate a generated start/end frame image via Pillow and register provenance + DAG edges."""
        fid = int(film_id)
        sh_id = int(shot_id)
        role = str(frame_role or "start_frame").strip().lower()
        if role not in ("start_frame", "end_frame", "frame"):
            raise PreprodError(f"Invalid frame_role '{frame_role}'. Expected start_frame, end_frame, or frame.")

        shot = self.db.get_shot(sh_id)
        if shot is None or int(shot["film_id"]) != fid:
            raise KeyError(f"Shot #{sh_id} not found in film #{fid}")

        sb: dict[str, Any] | None = None
        if storyboard_id is not None:
            sb = self.db.get_storyboard_asset(int(storyboard_id))
        else:
            sbs = self.db.list_storyboard_assets(fid, shot_id=sh_id)
            sb = sbs[0] if sbs else None

        mapping = self.map_shot_to_references(fid, sh_id, wire_dependencies=True)
        resolved_inputs = input_hashes if input_hashes is not None else mapping["input_hashes"]
        dep_refs: list[dict[str, Any]] = [{"node_type": "shot", "node_id": sh_id}]
        if sb is not None:
            dep_refs.append({"node_type": "storyboard_asset", "node_id": int(sb["id"])})
        for slot in mapping["slots"]:
            dep_refs.append({"node_type": "reference_asset", "node_id": int(slot["ref_id"])})

        ref_rec = self.register_reference(
            fid,
            entity_type=role,
            entity_id=sh_id,
            ref_key=f"shot_{sh_id}_{role}",
            variant_label="default",
            file_path=file_path,
            prompt_text=prompt_text,
            settings=settings,
            input_hashes=resolved_inputs,
            source_version=source_version,
            status=status,
            approved=approved,
            actor=actor,
            dependency_refs=dep_refs,
            validate_image=True,
        )

        ref_id = int(ref_rec["id"])
        manifest_uid = str(ref_rec.get("manifest_uid") or "")
        for slot in mapping["slots"]:
            _safe_add_edge(
                self.db, fid, "reference_asset", int(slot["ref_id"]), "reference_asset", ref_id, relation="feeds_frame"
            )
        if sb is not None:
            _safe_add_edge(
                self.db, fid, "storyboard_asset", int(sb["id"]), "reference_asset", ref_id, relation="storyboard_to_frame"
            )
            sb_updates: dict[str, Any] = {}
            if role in ("start_frame", "frame"):
                sb_updates["start_frame_path"] = str(file_path)
            else:
                sb_updates["end_frame_path"] = str(file_path)
            self.db.update_storyboard_asset(int(sb["id"]), **sb_updates)
        _safe_add_edge(self.db, fid, "shot", sh_id, "reference_asset", ref_id, relation="shot_frame")
        if manifest_uid:
            _safe_add_edge(self.db, fid, "shot", sh_id, "artifact", manifest_uid, relation="shot_frame_artifact")
            if sb is not None:
                _safe_add_edge(
                    self.db, fid, "storyboard_asset", int(sb["id"]), "artifact", manifest_uid, relation="sb_frame_artifact"
                )

        if role in ("start_frame", "frame"):
            self.db.update_shot(
                sh_id,
                frame_path=str(file_path),
                dirty=False,
                dirty_reason="",
                dirty_targets=[],
            )
            clear_dirty(self.db, fid, "shot", sh_id)

        return {
            "reference": ref_rec,
            "manifest_uid": manifest_uid,
            "shot_id": sh_id,
            "storyboard_id": int(sb["id"]) if sb else None,
        }

    def validate_lighting_consistency(
        self,
        film_id: int,
        *,
        scene_id: int | None = None,
        check_pixels: bool = False,
        persist_report: bool = False,
    ) -> dict[str, Any]:
        """Validate lighting & color tone consistency across shots within scenes and location variants."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Film #{fid} not found")

        scenes = self.db.list_scenes(fid)
        if scene_id is not None:
            scenes = [s for s in scenes if int(s["id"]) == int(scene_id)]
        locs_by_id = {int(l["id"]): l for l in self.db.list_locations(film_id=fid)}
        sbs = self.db.list_storyboard_assets(fid)
        sbs_by_shot = {int(s["shot_id"]): s for s in sbs if s.get("shot_id") is not None}
        shots = self.db.get_shots(fid)

        issues: list[dict[str, Any]] = []
        checked_scenes = 0
        for sc in scenes:
            checked_scenes += 1
            sc_id = int(sc["id"])
            sc_shots = [sh for sh in shots if (_find_scene_for_shot(self.db, fid, sh) or {}).get("id") == sc_id]
            loc = locs_by_id.get(int(sc["location_id"])) if sc.get("location_id") is not None else None
            known_variant_keys = {
                _canon(v.get("variant_key") or v.get("mood") or v.get("label"))
                for v in ((loc or {}).get("lighting_variants") or [])
                if isinstance(v, dict)
            }

            shot_buckets: list[tuple[int, str]] = []
            mean_lumas: list[tuple[int, float]] = []
            for sh in sc_shots:
                sh_id = int(sh["id"])
                sb = sbs_by_shot.get(sh_id)
                l_text = str((sb or {}).get("lighting") or sh.get("lighting") or "").strip()
                has_conflict, scene_bucket, sh_bucket = _resolve_lighting_conflict(sc, l_text)
                if has_conflict:
                    issues.append(
                        {
                            "scene_id": sc_id,
                            "shot_id": sh_id,
                            "type": "scene_lighting_mismatch",
                            "message": f"Shot #{sh_id} lighting '{sh_bucket}' conflicts with Scene #{sc_id} mood '{scene_bucket}'",
                        }
                    )
                if sh_bucket:
                    shot_buckets.append((sh_id, sh_bucket))

                if known_variant_keys and sh.get("lighting_variant"):
                    lv_canon = _canon(sh["lighting_variant"])
                    if lv_canon and lv_canon not in known_variant_keys:
                        issues.append(
                            {
                                "scene_id": sc_id,
                                "shot_id": sh_id,
                                "type": "unknown_lighting_variant",
                                "message": f"Shot #{sh_id} lighting_variant '{sh['lighting_variant']}' not registered on location",
                            }
                        )

                if check_pixels:
                    fpath = str((sb or {}).get("start_frame_path") or sh.get("frame_path") or "").strip()
                    if fpath and Path(fpath).is_file():
                        health = probe_image_health(fpath)
                        if not health["ok"]:
                            issues.append(
                                {
                                    "scene_id": sc_id,
                                    "shot_id": sh_id,
                                    "type": "corrupted_frame_image",
                                    "message": f"Frame image unhealthy ({health['error']}): {fpath}",
                                }
                            )
                        else:
                            with Image.open(fpath) as im:
                                gray = im.convert("L")
                                pixels = list(gray.getdata())
                                mean_luma = sum(pixels) / max(1, len(pixels))
                                mean_lumas.append((sh_id, mean_luma))

            unique_buckets = {b for _, b in shot_buckets}
            if len(unique_buckets) > 1:
                issues.append(
                    {
                        "scene_id": sc_id,
                        "shot_id": shot_buckets[-1][0],
                        "type": "intra_scene_lighting_drift",
                        "message": f"Scene #{sc_id} has conflicting shot lighting buckets: {sorted(unique_buckets)}",
                    }
                )
            if check_pixels and len(mean_lumas) >= 2:
                vals = [v for _, v in mean_lumas]
                if max(vals) - min(vals) > 130.0:
                    issues.append(
                        {
                            "scene_id": sc_id,
                            "shot_id": mean_lumas[-1][0],
                            "type": "extreme_luma_shift",
                            "message": f"Scene #{sc_id} luminance swings sharply ({min(vals):.1f}..{max(vals):.1f})",
                        }
                    )

        passed = len(issues) == 0
        if persist_report:
            self.db.create_qc_report(
                fid,
                stage_name="stage_06_refs_frames",
                qc_domain="lighting_consistency",
                verdict="PASS" if passed else "FAIL",
                technical_passed=passed,
                score=100.0 if passed else max(0.0, 100.0 - 20.0 * len(issues)),
                checks={"lighting_consistency": {"passed": passed, "issues": issues}},
                failure_reasons=[iss["message"] for iss in issues],
                unverified_checks=[] if check_pixels else ["pixel_histogram_luma"],
                summary=f"Lighting consistency {'PASS' if passed else 'FAIL'} across {checked_scenes} scene(s)",
            )
        return {
            "film_id": fid,
            "passed": passed,
            "checked_scenes": checked_scenes,
            "issues": issues,
        }

    def handle_upstream_invalidation(
        self,
        film_id: int,
        source_node_type: str,
        source_node_id: int | str,
        *,
        reason: str = "upstream_changed",
    ) -> dict[str, Any]:
        """Propagate selective dirty/NEEDS_REVIEW flags downstream without touching unaffected shots."""
        fid = int(film_id)
        report = mark_dirty_downstream(
            self.db,
            fid,
            source_node_type,
            source_node_id,
            reason=reason,
        )
        all_shots = self.db.get_shots(fid)
        dirty_shot_ids = [int(s["id"]) for s in all_shots if s.get("dirty")]
        clean_shot_ids = [int(s["id"]) for s in all_shots if not s.get("dirty")]
        return {
            **report,
            "dirty_shot_ids": dirty_shot_ids,
            "clean_shot_ids": clean_shot_ids,
            "affected_dependents": get_dependents(self.db, fid, source_node_type, source_node_id),
        }
