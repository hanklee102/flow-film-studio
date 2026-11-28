"""Flow Film Studio 3.0 — Story & Script Engine (Stages 01, 02, 03).

Implements:
- Stage 01: Concept & Story Design (12 mandatory fields, edit & explicit user lock)
- Stage 02: Adaptive Script Development (short_film / feature_film / series),
            11 narrative beats, 13-field Character Bible with voice contrast,
            and 10-criteria Story Quality Control separating objective technical
            gates from subjective artistic observations (never auto-approving art).
- Stage 03: Hierarchical Script Breakdown (Film -> Acts -> Sequences -> Scenes -> Shots)
            with all 19 V3 shot fields, flexible non-8s duration allocation,
            timeline totals, and SQLite persistence keeping legacy `shots` compatible.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import math
import re
from typing import Any

from .db import DB, slugify
from .dependency_graph import add_dependency, mark_dirty_downstream
from .dramaturgy import (
    CAMERA_MOVES,
    adaptive_story_budget,
    address_for,
    address_lint,
    assign_cameras,
    build_flow_frame_prompt,
    build_flow_veo_clip_prompt,
    cast_voices,
    check_speech_budget,
    clean_address_table,
    count_speech_words,
    estimate_speech_duration_sec,
    framing_for_shot,
    lint_vietnamese_dialogue_naturalness,
    normalize_accent,
    normalize_series_bible,
    pick_cold_open_shot,
    scene_sides,
    slugify_vi,
    story_lint,
    suggest_shot_camera_specs,
)
from .state_machine import (
    InvalidTransitionError,
    evaluate_stage_outcome,
    get_pipeline_mode_config,
)

__all__ = [
    "StoryEngineError",
    "ConceptNotLockedError",
    "CONCEPT_REQUIRED_FIELDS",
    "CHARACTER_BIBLE_FIELDS",
    "STORY_BEATS",
    "STORY_QC_CRITERIA",
    "SHOT_V3_FIELDS",
    "ConceptDesigner",
    "ScriptDeveloper",
    "ScriptBreakdownEngine",
    "design_concept",
    "edit_concept",
    "lock_concept",
    "is_concept_locked",
    "require_concept_locked",
    "build_character_bible",
    "develop_script",
    "evaluate_story_qc",
    "approve_story_qc",
    "allocate_shot_durations",
    "breakdown_script",
    "approve_breakdown",
]


class StoryEngineError(RuntimeError):
    """Base error for Story & Script Engine operations."""


class ConceptNotLockedError(ValueError):
    """Raised when downstream production attempts to proceed before Stage 01 concept lock."""


CONCEPT_REQUIRED_FIELDS: tuple[str, ...] = (
    "title",
    "logline",
    "theme",
    "genre",
    "tone",
    "audience",
    "setting",
    "main_conflict",
    "stakes",
    "story_type_combination",
    "b_story",
    "ending_strategy",
)

CHARACTER_BIBLE_FIELDS: tuple[str, ...] = (
    "character_id",
    "name",
    "role",
    "archetype",
    "physical_appearance",
    "personality",
    "ghost",
    "lie",
    "want",
    "need",
    "character_arc",
    "relationships",
    "voice_profile",
)

STORY_BEATS: tuple[str, ...] = (
    "inciting_incident",
    "first_turning_point",
    "midpoint",
    "crisis",
    "climax",
    "resolution",
    "setup_payoff",
    "foreshadowing",
    "plot_twist",
    "character_arc",
    "conflict_escalation",
)

STORY_QC_CRITERIA: tuple[str, ...] = (
    "causal_logic",
    "character_consistency",
    "motivation",
    "conflict",
    "pacing",
    "duration_match",
    "internal_contradictions",
    "setup_payoff_balance",
    "twist_logic",
    "natural_vietnamese_dialogue",
)

SHOT_V3_FIELDS: tuple[str, ...] = (
    "shot_id",
    "scene_id",
    "shot_order",
    "intended_duration",
    "shot_type",
    "camera_level",
    "camera_angle",
    "lens",
    "camera_movement",
    "character_ids",
    "prop_ids",
    "location_id",
    "action",
    "dialogue",
    "emotional_beat",
    "lighting",
    "color_palette",
    "sound_requirements",
    "continuity_requirements",
)

_SYSTEM_ACTORS: frozenset[str] = frozenset({"system", "pipeline", "auto", "worker", "bot"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canon(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _is_system_actor(actor: str) -> bool:
    return _canon(actor) in _SYSTEM_ACTORS


def _assert_human_actor(actor: str, action_label: str) -> str:
    clean = str(actor or "").strip()
    if not clean:
        raise InvalidTransitionError(f"{action_label} requires a non-empty human actor identifier.")
    if _is_system_actor(clean):
        raise InvalidTransitionError(
            f"Automated actor '{clean}' cannot execute '{action_label}'; human approval is required."
        )
    return clean


def _advance_stage_to_review_or_completed(
    db: DB,
    film_id: int,
    stage_name: str,
    target_status: str,
    *,
    reason: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Safely move a V3 stage to COMPLETED, NEEDS_REVIEW, or FAILED via valid transitions."""
    db.ensure_film_stage_states(film_id)
    cur = db.get_stage_state(film_id, stage_name)
    cur_status = str((cur or {}).get("status") or "NOT_STARTED").upper()

    if cur_status == target_status:
        return db.upsert_stage_state(film_id, stage_name, metadata=metadata or {})

    if cur_status == "NOT_STARTED":
        db.transition_stage_state(
            film_id,
            stage_name,
            "IN_PROGRESS",
            actor="system",
            reason=f"Start {stage_name}",
        )
        cur_status = "IN_PROGRESS"
    elif cur_status in ("APPROVED", "COMPLETED", "NEEDS_REVIEW", "FAILED", "BLOCKED"):
        if target_status != "APPROVED":
            db.transition_stage_state(
                film_id,
                stage_name,
                "IN_PROGRESS",
                actor="system",
                reason=f"Re-evaluate {stage_name}",
            )
            cur_status = "IN_PROGRESS"

    return db.transition_stage_state(
        film_id,
        stage_name,
        target_status,
        actor="system",
        reason=reason,
        metadata=metadata,
    )


# ---------------------------------------------------------------------------
# Stage 01 — Concept & Story Design
# ---------------------------------------------------------------------------

_GENRE_STYLE_HINTS: dict[str, dict[str, str]] = {
    "thriller": {
        "tone": "Căng thẳng, dồn dập, giàu ẩn ức và nghi vấn tâm lý",
        "story_type_combination": "Tâm lý giật gân × Điều tra bí mật",
        "ending_strategy": "Cú lật bất ngờ có cơ sở manh mối, khép lại câu hỏi cốt lõi nhưng để lại dư âm lạnh",
    },
    "mystery": {
        "tone": "U tối, tò mò, tiết lộ manh mối từng lớp",
        "story_type_combination": "Trinh thám manh mối × Chính kịch nội tâm",
        "ending_strategy": "Giải mã bí mật trung tâm cùng hệ quả cảm xúc không thể đảo ngược",
    },
    "romance": {
        "tone": "Trữ tình, tinh tế, giàu khoảng lặng cảm xúc",
        "story_type_combination": "Tình cảm hiện thực × Xung đột lựa chọn cá nhân",
        "ending_strategy": "Hội ngộ hoặc chia xa có chủ đích gắn với sự trưởng thành của nhân vật",
    },
    "sci-fi": {
        "tone": "Lạnh sắc, hiện đại, tương phản giữa công nghệ và nhân tính",
        "story_type_combination": "Khoa học viễn tưởng gần × Chính kịch đạo đức",
        "ending_strategy": "Lựa chọn đạo đức giải quyết hệ quả công nghệ với cái giá rõ ràng",
    },
    "action": {
        "tone": "Khẩn trương, trực diện, nhịp cắt dứt khoát",
        "story_type_combination": "Hành động sinh tồn × Chính kịch đồng đội",
        "ending_strategy": "Đối đầu trực diện giải quyết mục tiêu sinh tử và hoàn tất lời hứa",
    },
    "comedy": {
        "tone": "Dí dỏm, châm biếm nhẹ nhàng, ấm áp tình người",
        "story_type_combination": "Hài tình huống × Chính kịch gia đình",
        "ending_strategy": "Hiểu lầm được hóa giải qua khoảnh khắc chân thành",
    },
}


def _infer_genre_profile(genre: str) -> dict[str, str]:
    g = _canon(genre)
    if any(k in g for k in ("thriller", "giật gân", "tâm lý tội phạm", "kịch tính")):
        return _GENRE_STYLE_HINTS["thriller"]
    if any(k in g for k in ("mystery", "trinh thám", "bí ẩn")):
        return _GENRE_STYLE_HINTS["mystery"]
    if any(k in g for k in ("romance", "tình cảm", "lãng mạn")):
        return _GENRE_STYLE_HINTS["romance"]
    if any(k in g for k in ("sci-fi", "viễn tưởng", "tương lai", "ai", "cyber")):
        return _GENRE_STYLE_HINTS["sci-fi"]
    if any(k in g for k in ("action", "hành động", "võ thuật", "tiên hiệp")):
        return _GENRE_STYLE_HINTS["action"]
    if any(k in g for k in ("comedy", "hài")):
        return _GENRE_STYLE_HINTS["comedy"]
    return {
        "tone": "Chân thực, giàu chiều sâu cảm xúc và kịch tính dồn nén",
        "story_type_combination": "Chính kịch tâm lý × Bí mật gia đình",
        "ending_strategy": "Cao trào lựa chọn đạo đức mang lại kết cục súc tích, giàu dư âm",
    }


def _default_setting_for_region(accent_vi: str, visual_style: str) -> str:
    if accent_vi == "Bắc":
        loc = "Không gian phố cổ Hà Nội trong đêm mưa se lạnh, ánh đèn vàng phản chiếu mặt đường ẩm ướt"
    elif accent_vi == "Trung":
        loc = "Không gian Huế trầm mặc bên dòng sông Hương và ngôi nhà gỗ cổ ánh đèn dầu ấm"
    else:
        loc = "Không gian đô thị Sài Gòn hiện đại xen lẫn tiệm cà phê hẻm cũ lúc hoàng hôn và đêm khuya"
    return f"{loc} ({visual_style})"


def _derive_title_from_idea(idea: str) -> str:
    clean = re.sub(r"\s+", " ", str(idea or "").strip())
    if not clean:
        return "Dấu Vết Trong Đêm"
    words = clean.split()
    snippet = " ".join(words[:7]).strip(" ,.;:!?\"'")
    if len(words) > 7:
        return snippet
    return snippet[:60]


def validate_concept_fields(concept: dict[str, Any]) -> None:
    """Validate that all 12 mandatory Stage 01 concept fields are present and non-empty."""
    missing = [f for f in CONCEPT_REQUIRED_FIELDS if not str(concept.get(f) or "").strip()]
    if missing:
        raise ValueError(f"Concept is missing mandatory fields: {', '.join(missing)}")


def design_concept(
    idea: str,
    *,
    genre: str = "Chính kịch điện ảnh",
    duration_min: float = 2.0,
    audience: str = "Khán giả trưởng thành (16+)",
    visual_style: str = "Cinematic realistic Vietnamese drama, 35mm film lens",
    complexity: str = "medium",
    language: str = "vi",
    region: str = "",
    accent: str = "",
    pipeline_mode: str = "short_film",
    title: str = "",
    overrides: dict[str, Any] | None = None,
    db: DB | None = None,
    film_id: int | None = None,
    series_id: int | None = None,
    episode_num: int | None = None,
) -> dict[str, Any]:
    """Generate and optionally persist a complete 12-field Stage 01 Concept & Story Design."""
    clean_idea = str(idea or "").strip() or "Cuộc đối mặt giữa hai người bạn cũ xoay quanh một bí mật bị chôn giấu."
    mode_cfg = get_pipeline_mode_config(pipeline_mode, strict=True)
    dur_min = max(0.25, float(duration_min or mode_cfg.default_minutes))
    accent_vi = normalize_accent(region or accent or "Nam")
    clean_genre = str(genre or "Chính kịch điện ảnh").strip()
    clean_style = str(visual_style or "Cinematic realistic Vietnamese drama, 35mm film lens").strip()
    clean_audience = str(audience or "Khán giả trưởng thành (16+)").strip()
    clean_complexity = str(complexity or "medium").strip().lower()
    if clean_complexity not in ("simple", "low", "medium", "high", "complex"):
        clean_complexity = "medium"
    clean_lang = str(language or "vi").strip().lower()

    profile = _infer_genre_profile(clean_genre)
    derived_title = str(title or "").strip() or _derive_title_from_idea(clean_idea)

    if mode_cfg.mode == "series":
        b_story_default = (
            "Mối quan hệ tin tưởng - nghi kỵ giữa hai nhân vật trung tâm biến chuyển xuyên tập, "
            "phản chiếu chủ đề sự thật và lòng trung thành."
        )
        ending_default = (
            "Giải quyết nút thắt của tập hiện tại đồng thời mở cliffhanger kết nối thẳng sang tập kế tiếp."
        )
    elif mode_cfg.mode == "short_film" and dur_min <= 5.0:
        b_story_default = (
            "Mảnh ký ức chung nhỏ (vết rạn tình cảm giữa hai nhân vật) âm thầm chi phối quyết định cuối."
        )
        ending_default = (
            f"Cú payoff súc tích trong hồi kết: {profile['ending_strategy']}."
        )
    else:
        b_story_default = (
            "Hành trình hàn gắn niềm tin và đối diện quá khứ giữa nhân vật chính và người đồng hành, "
            "giúp nhân vật nhận ra nhu cầu nội tâm (Need) vượt lên trên ám ảnh ban đầu (Lie)."
        )
        ending_default = profile["ending_strategy"]

    concept: dict[str, Any] = {
        "title": derived_title,
        "logline": (
            f"Khi biến cố bất ngờ xoay quanh '{clean_idea}' bùng nổ, nhân vật chính buộc phải đối đầu "
            f"với quá khứ và người thân cận nhất để giành lấy sự thật trước khi quá muộn."
        ),
        "theme": "Sự thật luôn đòi hỏi cái giá của lòng can đảm, và chỉ sự đối diện trung thực mới giải thoát con người khỏi quá khứ.",
        "genre": clean_genre,
        "tone": profile["tone"],
        "audience": clean_audience,
        "setting": _default_setting_for_region(accent_vi, clean_style),
        "main_conflict": (
            f"Xung đột trực diện giữa mục tiêu che giấu hay phơi bày sự thật đằng sau '{clean_idea}', "
            f"đẩy các nhân vật vào thế đối đầu không thể thỏa hiệp."
        ),
        "stakes": (
            "Nếu thất bại, nhân vật chính đánh mất danh dự, niềm tin của người quan trọng nhất và cơ hội sửa chữa sai lầm quá khứ."
        ),
        "story_type_combination": profile["story_type_combination"],
        "b_story": b_story_default,
        "ending_strategy": ending_default,
        # Input/context metadata
        "idea": clean_idea,
        "duration_min": round(dur_min, 2),
        "visual_style": clean_style,
        "complexity": clean_complexity,
        "language": clean_lang,
        "region": accent_vi,
        "accent": accent_vi,
        "pipeline_mode": mode_cfg.mode,
        "series_id": int(series_id) if series_id is not None else None,
        "episode_num": int(episode_num) if episode_num is not None else None,
        "locked": False,
        "updated_at": _utc_now(),
    }

    if isinstance(overrides, dict):
        for k, v in overrides.items():
            if v is not None and k != "locked":
                concept[k] = v

    validate_concept_fields(concept)

    if db is not None and film_id is not None:
        fid = int(film_id)
        if db.get_film(fid) is None:
            raise KeyError(f"Film {fid} not found")
        active_ver = db.get_active_film_version(fid)
        if active_ver is not None and not active_ver.get("locked"):
            ver = db.update_film_version(
                int(active_ver["id"]),
                pipeline_mode=mode_cfg.mode,
                concept=concept,
                locked=False,
            )
        else:
            ver = db.create_film_version(
                fid,
                pipeline_mode=mode_cfg.mode,
                concept=concept,
                is_active=True,
                locked=False,
            )
        concept["version_id"] = int(ver["id"])
        concept["version_num"] = int(ver["version_num"])
        concept["film_id"] = fid
        _advance_stage_to_review_or_completed(
            db,
            fid,
            "stage_01_concept",
            "NEEDS_REVIEW",
            reason="Concept drafted and awaiting director review/lock",
            metadata={"version_id": int(ver["id"]), "version_num": int(ver["version_num"])},
        )
        add_dependency(db, fid, "concept", str(ver["id"]), "stage", "stage_02_script", relation="feeds")

    return concept


def edit_concept(
    db: DB,
    film_id: int,
    patch: dict[str, Any],
    *,
    actor: str = "director",
    reason: str = "Concept edited",
) -> dict[str, Any]:
    """Edit the active concept in DB; unlocks and invalidates downstream stages if previously locked."""
    fid = int(film_id)
    if db.get_film(fid) is None:
        raise KeyError(f"Film {fid} not found")

    active_ver = db.get_active_film_version(fid)
    if active_ver is None:
        base = design_concept(
            str((patch or {}).get("idea") or "Ý tưởng mới"),
            pipeline_mode=str((patch or {}).get("pipeline_mode") or "short_film"),
            db=db,
            film_id=fid,
        )
        active_ver = db.get_active_film_version(fid)
        assert active_ver is not None
        concept = copy.deepcopy(base)
    else:
        concept = copy.deepcopy(active_ver.get("concept") or {})

    was_locked = bool(active_ver.get("locked"))
    for k, v in (patch or {}).items():
        if k not in ("locked", "version_id", "version_num", "film_id") and v is not None:
            concept[k] = v

    concept["locked"] = False
    concept["updated_at"] = _utc_now()
    validate_concept_fields(concept)

    mode = str(concept.get("pipeline_mode") or active_ver.get("pipeline_mode") or "short_film")
    if was_locked:
        # Preserve locked historical snapshot and create new unlocked active version
        ver = db.create_film_version(
            fid,
            pipeline_mode=mode,
            concept=concept,
            treatment=active_ver.get("treatment") or {},
            script_text=active_ver.get("script_text") or "",
            is_active=True,
            locked=False,
            notes=f"Edited from v{active_ver['version_num']}: {reason}",
        )
        mark_dirty_downstream(db, fid, "concept", str(active_ver["id"]), reason=reason or "concept_edited")
        for st_name in ("stage_02_script", "stage_03_breakdown"):
            st_row = db.get_stage_state(fid, st_name)
            if st_row and str(st_row.get("status") or "").upper() in ("COMPLETED", "APPROVED"):
                db.transition_stage_state(fid, st_name, "NEEDS_REVIEW", actor="system", reason="Upstream concept edited")
            if st_row and str(st_row.get("status") or "").upper() != "NOT_STARTED":
                db.upsert_stage_state(fid, st_name, dirty=True, dirty_reason="concept_edited")
    else:
        ver = db.update_film_version(
            int(active_ver["id"]),
            pipeline_mode=mode,
            concept=concept,
            locked=False,
        )

    concept["version_id"] = int(ver["id"])
    concept["version_num"] = int(ver["version_num"])
    concept["film_id"] = fid

    _advance_stage_to_review_or_completed(
        db,
        fid,
        "stage_01_concept",
        "NEEDS_REVIEW",
        reason=reason,
        metadata={"version_id": int(ver["id"]), "edited_by": actor},
    )
    add_dependency(db, fid, "concept", str(ver["id"]), "stage", "stage_02_script", relation="feeds")
    return concept


def lock_concept(
    db: DB,
    film_id: int,
    *,
    actor: str = "director",
    reason: str = "Director approved and locked story concept",
    version_id: int | None = None,
) -> dict[str, Any]:
    """Explicitly lock Stage 01 concept by a human actor, persisting to film_versions, approval_records, and stage_states."""
    human_actor = _assert_human_actor(actor, "lock_concept")
    fid = int(film_id)
    if db.get_film(fid) is None:
        raise KeyError(f"Film {fid} not found")

    ver = db.get_film_version(int(version_id)) if version_id is not None else db.get_active_film_version(fid)
    if ver is None or int(ver.get("film_id") or 0) != fid:
        raise ConceptNotLockedError(f"Film {fid} has no drafted concept version to lock.")

    concept = copy.deepcopy(ver.get("concept") or {})
    validate_concept_fields(concept)

    concept["locked"] = True
    concept["locked_at"] = _utc_now()
    concept["locked_by"] = human_actor
    updated_ver = db.update_film_version(int(ver["id"]), concept=concept, locked=True)

    db.ensure_film_stage_states(fid)
    st = db.get_stage_state(fid, "stage_01_concept")
    cur_status = str((st or {}).get("status") or "NOT_STARTED").upper()
    if cur_status == "NOT_STARTED":
        db.transition_stage_state(fid, "stage_01_concept", "IN_PROGRESS", actor="system", reason="Concept created")
        cur_status = "IN_PROGRESS"
    if cur_status == "IN_PROGRESS":
        db.transition_stage_state(fid, "stage_01_concept", "COMPLETED", actor="system", reason="Concept validated")
        cur_status = "COMPLETED"
    elif cur_status == "FAILED":
        raise InvalidTransitionError("Cannot lock Stage 01 concept while stage_01_concept is FAILED; edit concept first.")

    if cur_status != "APPROVED":
        stage_state = db.transition_stage_state(
            fid,
            "stage_01_concept",
            "APPROVED",
            actor=human_actor,
            reason=reason,
            metadata={"version_id": int(updated_ver["id"]), "version_num": int(updated_ver["version_num"])},
        )
    else:
        stage_state = db.get_stage_state(fid, "stage_01_concept")

    approval = db.create_approval_record(
        fid,
        "stage_01_concept",
        "LOCKED",
        target_type="concept",
        target_id=int(updated_ver["id"]),
        actor=human_actor,
        reason=reason,
        source_version=int(updated_ver["version_num"]),
        metadata={"title": concept["title"], "pipeline_mode": updated_ver.get("pipeline_mode", "short_film")},
    )

    return {
        "ok": True,
        "locked": True,
        "film_id": fid,
        "version_id": int(updated_ver["id"]),
        "version_num": int(updated_ver["version_num"]),
        "concept": concept,
        "stage_state": stage_state,
        "approval_record": approval,
    }


def is_concept_locked(db_or_concept: DB | dict[str, Any], film_id: int | None = None) -> bool:
    """Return True only if concept is explicitly locked (and stage_01_concept is APPROVED when DB-backed)."""
    if isinstance(db_or_concept, dict):
        return bool(db_or_concept.get("locked"))
    if film_id is None:
        raise ValueError("film_id is required when checking concept lock from DB.")
    fid = int(film_id)
    ver = db_or_concept.get_active_film_version(fid)
    if ver is None or not bool(ver.get("locked")):
        return False
    st = db_or_concept.get_stage_state(fid, "stage_01_concept")
    if st is not None and str(st.get("status") or "").upper() != "APPROVED":
        return False
    return True


def require_concept_locked(db_or_concept: DB | dict[str, Any], film_id: int | None = None) -> None:
    """Raise ConceptNotLockedError if Stage 01 concept has not been explicitly locked."""
    if not is_concept_locked(db_or_concept, film_id):
        target = f"film #{film_id}" if film_id is not None else "concept"
        raise ConceptNotLockedError(
            f"Stage 01 concept for {target} is not locked. Call lock_concept() before production proceeds."
        )


class ConceptDesigner:
    """Stage 01 Concept & Story Design facade supporting optional DB persistence."""

    def __init__(self, db: DB | None = None) -> None:
        self.db = db

    def design(self, idea: str, *, film_id: int | None = None, **kwargs: Any) -> dict[str, Any]:
        return design_concept(idea, db=self.db, film_id=film_id, **kwargs)

    def edit(
        self,
        film_id: int,
        patch: dict[str, Any],
        *,
        actor: str = "director",
        reason: str = "Concept edited",
    ) -> dict[str, Any]:
        if self.db is None:
            raise StoryEngineError("ConceptDesigner.edit requires a DB instance.")
        return edit_concept(self.db, film_id, patch, actor=actor, reason=reason)

    def lock(
        self,
        film_id: int,
        *,
        actor: str = "director",
        reason: str = "Director approved and locked story concept",
        version_id: int | None = None,
    ) -> dict[str, Any]:
        if self.db is None:
            raise StoryEngineError("ConceptDesigner.lock requires a DB instance.")
        return lock_concept(self.db, film_id, actor=actor, reason=reason, version_id=version_id)

    def get(self, film_id: int) -> dict[str, Any] | None:
        if self.db is None:
            return None
        ver = self.db.get_active_film_version(int(film_id))
        if ver is None:
            return None
        concept = copy.deepcopy(ver.get("concept") or {})
        concept["locked"] = bool(ver.get("locked"))
        concept["version_id"] = int(ver["id"])
        concept["version_num"] = int(ver["version_num"])
        return concept

    def is_locked(self, film_id: int) -> bool:
        if self.db is None:
            return False
        return is_concept_locked(self.db, film_id)

    def require_locked(self, film_id: int) -> None:
        if self.db is None:
            raise StoryEngineError("ConceptDesigner.require_locked requires a DB instance.")
        require_concept_locked(self.db, film_id)


# ---------------------------------------------------------------------------
# Stage 02 — Character Bible & Adaptive Script Development
# ---------------------------------------------------------------------------

_ARCHETYPE_BY_ROLE: dict[str, str] = {
    "protagonist": "Người tìm kiếm sự thật (The Seeker)",
    "antagonist": "Người gác bí mật (The Shadow Strategist)",
    "mentor": "Người nắm giữ ký ức (The Wise Keeper)",
    "ally": "Người đồng hành trung thành (The Steadfast Ally)",
    "foil": "Tấm gương phản chiếu (The Moral Foil)",
}


def build_character_bible(
    raw_characters: list[dict[str, Any]] | None = None,
    *,
    accent: str = "Nam",
    concept: dict[str, Any] | None = None,
    address_table: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Normalize characters into full 13-field Character Bible entries with voice contrast & address table."""
    locked_accent = normalize_accent(accent or (concept or {}).get("accent") or "Nam")
    idea_txt = str((concept or {}).get("idea") or "bí mật bị chôn giấu").strip()

    defaults: list[dict[str, Any]] = [
        {
            "character_id": "minh",
            "name": "Minh",
            "role": "protagonist",
            "archetype": _ARCHETYPE_BY_ROLE["protagonist"],
            "gender": "male",
            "age": 28,
            "physical_appearance": "28-year-old Vietnamese man, sharp weary eyes, neat dark hair, olive linen overshirt over charcoal tee",
            "personality": "Điềm tĩnh, quan sát tỉ mỉ nhưng dễ tự dằn vặt khi đối diện quá khứ",
            "ghost": "Từng im lặng trước một sai lầm nghiêm trọng khiến người thân phải trả giá",
            "lie": "Tin rằng tự gánh vác một mình sẽ bảo vệ được người khác khỏi tổn thương",
            "want": f"Phơi bày sự thật đằng sau {idea_txt}",
            "need": "Học cách tin tưởng người đồng hành và đối mặt với lỗi lầm cũ",
            "character_arc": "Từ khép kín, tự cô lập -> bị dồn đến lựa chọn sống còn -> can đảm nói ra sự thật",
        },
        {
            "character_id": "linh",
            "name": "Linh",
            "role": "foil",
            "archetype": _ARCHETYPE_BY_ROLE["foil"],
            "gender": "female",
            "age": 25,
            "physical_appearance": "25-year-old Vietnamese woman, focused expressive gaze, shoulder-length black hair, emerald silk blouse",
            "personality": "Sắc sảo, quyết đoán, thẳng thắn nhưng mang nỗi sợ bị phản bội",
            "ghost": "Từng đặt niềm tin nhầm chỗ và mất đi cơ hội quan trọng nhất",
            "lie": "Tin rằng cảm xúc là điểm yếu khiến con người dễ bị lợi dụng",
            "want": "Kiểm chứng động cơ thật sự của Minh và bảo vệ chứng cứ",
            "need": "Mở lòng tin vào sự chuộc lỗi chân thành",
            "character_arc": "Từ nghi ngờ phòng thủ -> cùng chia sẻ áp lực sự thật -> lựa chọn tin tưởng có điều kiện",
        },
        {
            "character_id": "khai",
            "name": "Khải",
            "role": "antagonist",
            "archetype": _ARCHETYPE_BY_ROLE["antagonist"],
            "gender": "male",
            "age": 34,
            "physical_appearance": "34-year-old Vietnamese man, composed posture, tailored dark charcoal blazer, steel-rimmed watch",
            "personality": "Lịch thiệp, tính toán lạnh lùng, luôn kiểm soát nhịp đối thoại",
            "ghost": "Từng bị tước đoạt công sức trong quá khứ nên ám ảnh quyền kiểm soát",
            "lie": "Tin rằng mục đích cao hơn cho phép chôn vùi mọi sự thật bất lợi",
            "want": "Chặn đứng việc công bố chứng cứ để bảo toàn vị thế hiện tại",
            "need": "Chấp nhận giới hạn đạo đức trước khi đánh mất hoàn toàn nhân tính",
            "character_arc": "Từ tự tin kiểm soát cục diện -> rạn nứt khi manh mối lộ sáng -> thất thế trước sự thật",
        },
    ]

    mode_cfg = get_pipeline_mode_config((concept or {}).get("pipeline_mode") or "short_film")
    dur = float((concept or {}).get("duration_min") or mode_cfg.default_minutes)
    max_default_cast = 2 if (mode_cfg.mode == "short_film" and dur <= 1.5) else 3

    source = copy.deepcopy(raw_characters) if raw_characters else defaults[:max_default_cast]
    prepared: list[dict[str, Any]] = []
    for idx, item in enumerate(source):
        ch = copy.deepcopy(item or {})
        name = str(ch.get("name") or f"Nhân vật {idx + 1}").strip()
        cid = str(ch.get("character_id") or ch.get("id") or ch.get("char_key") or slugify_vi(name, f"char_{idx + 1}")).strip()
        ch["id"] = cid
        ch["character_id"] = cid
        ch["name"] = name
        role_raw = str(ch.get("role") or ("protagonist" if idx == 0 else ("antagonist" if idx == 2 else "foil"))).strip()
        ch["role"] = role_raw
        role_key = _canon(role_raw)
        default_arch = _ARCHETYPE_BY_ROLE.get(
            "protagonist" if "chính" in role_key or "protagonist" in role_key else (
                "antagonist" if "phản" in role_key or "antagonist" in role_key else "foil"
            ),
            "Nhân vật hành động có mục tiêu rõ ràng",
        )
        ch["archetype"] = str(ch.get("archetype") or default_arch).strip()
        phys = str(
            ch.get("physical_appearance")
            or ch.get("appearance")
            or f"Vietnamese {ch.get('gender', 'adult')} character, expressive natural facial features, consistent signature wardrobe"
        ).strip()
        ch["physical_appearance"] = phys
        ch["appearance"] = phys
        ch["personality"] = str(ch.get("personality") or "Kiên định, kín đáo, phản ứng chân thực trước áp lực").strip()
        ch["ghost"] = str(ch.get("ghost") or "Mang ký ức chưa được hóa giải từ một biến cố cũ").strip()
        ch["lie"] = str(ch.get("lie") or "Tin rằng che giấu cảm xúc sẽ giữ mình an toàn").strip()
        ch["want"] = str(ch.get("want") or f"Đạt được mục tiêu cấp bách liên quan tới {idea_txt}").strip()
        ch["need"] = str(ch.get("need") or "Đối diện thẳng thắn với sự thật nội tâm").strip()
        ch["character_arc"] = str(ch.get("character_arc") or "Từ phòng thủ -> đối mặt khủng hoảng -> chuyển hóa lựa chọn").strip()
        prepared.append(ch)

    casted = cast_voices(prepared, accent=locked_accent)
    cleaned_addr = clean_address_table(address_table or [], casted)

    bible_chars: list[dict[str, Any]] = []
    for ch in casted:
        voice_profile = {
            "accent": ch["accent"],
            "gender": ch["gender"],
            "age_bracket": ch["age_bracket"],
            "pitch_timbre": ch["pitch_timbre"],
            "timbre": ch["timbre"],
            "pace": ch["pace"],
            "voice_brief": ch["voice_brief"],
        }
        if isinstance(ch.get("voice_profile"), dict):
            # Preserve any extra voice_profile metadata while keeping cast_voices contrast fields authoritative
            merged_vp = dict(ch["voice_profile"])
            merged_vp.update(voice_profile)
            voice_profile = merged_vp

        rels = ch.get("relationships")
        if not isinstance(rels, list) or not rels:
            rels = []
            for other in casted:
                if other["character_id"] == ch["character_id"]:
                    continue
                rule = address_for(cleaned_addr, ch["name"], other["name"], scene_num=1, characters=casted) or {
                    "self": "tôi",
                    "other": "bạn",
                    "from_scene": 1,
                }
                rels.append(
                    {
                        "target_id": other["character_id"],
                        "target_name": other["name"],
                        "dynamic": f"Liên kết kịch tính giữa {ch['name']} ({ch['role']}) và {other['name']} ({other['role']})",
                        "address_self": rule["self"],
                        "address_other": rule["other"],
                        "progression": "Căng thẳng tăng dần qua từng biến cố",
                    }
                )

        ch["relationships"] = rels
        ch["voice_profile"] = voice_profile
        ch["voice_brief"] = voice_profile["voice_brief"]
        bible_chars.append(ch)

    return bible_chars, cleaned_addr


def _build_safe_vietnamese_line(
    speaker: dict[str, Any],
    listener: dict[str, Any],
    address_table: list[dict[str, Any]],
    characters: list[dict[str, Any]],
    scene_num: int,
    template_kind: str,
) -> dict[str, str]:
    """Construct a Vietnamese dialogue line strictly matching active pair-wise pronoun rules."""
    rule = address_for(
        address_table,
        speaker["name"],
        listener["name"],
        scene_num=scene_num,
        characters=characters,
    ) or {"self": "tôi", "other": "bạn"}
    sp = rule["self"]
    op = rule["other"]

    if template_kind == "hook":
        text = f"{op.capitalize()} nhìn kỹ xem, thứ này vừa xuất hiện đúng lúc nửa đêm."
    elif template_kind == "conflict":
        text = f"{op.capitalize()} định giấu {sp} chuyện này đến bao giờ nữa?"
    elif template_kind == "defense":
        text = f"{sp.capitalize()} giữ kín mọi thứ chỉ để {op} không bị liên lụy."
    elif template_kind == "twist":
        text = f"Chính {op} đã ký tên lên tập hồ sơ đó từ năm ngoái."
    elif template_kind == "resolution":
        text = f"{sp.capitalize()} chọn nói hết sự thật ngay bây giờ, cùng {op} gánh hậu quả."
    else:
        text = f"{op.capitalize()} nghe {sp} nói một câu cuối trước khi rời đi."

    line = {"speaker": speaker["name"], "to": listener["name"], "text": text}
    # Verify pronoun integrity via dramaturgy.address_lint
    address_lint([{"scene_num": scene_num, "lines": [line]}], address_table, characters, auto_fix=True)
    return line


def _build_scene_blueprint(
    scene_num: int,
    title: str,
    summary: str,
    location: dict[str, Any],
    characters: list[dict[str, Any]],
    address_table: list[dict[str, Any]],
    props: list[dict[str, Any]],
    *,
    act_num: int,
    sequence_num: int,
    time_of_day: str,
    lighting_mood: str,
    color_palette: str,
    emotional_arc: str,
    target_duration_sec: float,
    causal_from: str,
    causal_to: str,
    shot_templates: list[dict[str, Any]],
) -> dict[str, Any]:
    sc_chars = [c["name"] for c in characters[: min(3, len(characters))]]
    sides = scene_sides({"characters": sc_chars}, characters)
    ch_a = characters[0]
    ch_b = characters[1] if len(characters) >= 2 else characters[0]

    shots: list[dict[str, Any]] = []
    for idx, tmpl in enumerate(shot_templates):
        beat = tmpl.get("beat_type", "dialogue")
        lines: list[dict[str, str]] = []
        if tmpl.get("line_kind") and ch_a["name"] != ch_b["name"]:
            spk = ch_a if idx % 2 == 0 else ch_b
            lst = ch_b if spk is ch_a else ch_a
            lines = [_build_safe_vietnamese_line(spk, lst, address_table, characters, scene_num, tmpl["line_kind"])]
        shots.append(
            {
                "scene_num": scene_num,
                "beat_type": beat,
                "action": tmpl["action"],
                "emotional_beat": tmpl.get("emotional_beat") or emotional_arc,
                "characters": sc_chars,
                "character_ids": [c["character_id"] for c in characters[: min(3, len(characters))]],
                "prop_ids": list(tmpl.get("prop_ids") or ([props[0]["id"]] if idx == 0 and props else [])),
                "location_id": location["id"],
                "location_name": location["name"],
                "time_of_day": time_of_day,
                "lighting": lighting_mood,
                "color_palette": color_palette,
                "sides": dict(sides),
                "tension": int(tmpl.get("tension") or 3),
                "transition": str(tmpl.get("transition") or "cut"),
                "lines": lines,
                "dialogue": lines,
            }
        )

    allocated_shots = allocate_shot_durations(shots)["shots"]

    return {
        "scene_num": scene_num,
        "act_num": act_num,
        "sequence_num": sequence_num,
        "title": title,
        "summary": summary,
        "location_id": location["id"],
        "location_name": location["name"],
        "location_description": location["description"],
        "time_of_day": time_of_day,
        "lighting_mood": lighting_mood,
        "color_palette": color_palette,
        "emotional_arc": emotional_arc,
        "target_duration_sec": round(target_duration_sec, 2),
        "characters": sc_chars,
        "sides": sides,
        "causal_from": causal_from,
        "causal_to": causal_to,
        "continuity_notes": f"Giữ nguyên phục trang và đạo cụ {', '.join(p['name'] for p in props[:1])} từ cảnh trước.",
        "shots": allocated_shots,
    }


def _synthesize_short_film_script(
    concept: dict[str, Any],
    characters: list[dict[str, Any]],
    address_table: list[dict[str, Any]],
    locations: list[dict[str, Any]],
    props: list[dict[str, Any]],
    budget: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Build compact short-film script prioritizing hook, conflict escalation, and payoff without 90-min bloat."""
    target_sec = float(budget["target_duration_sec"])
    scene_count = max(2, min(4, int(budget["scene_count"])))
    ch_a = characters[0]["name"]
    ch_b = characters[1]["name"] if len(characters) >= 2 else ch_a
    prop_id = props[0]["id"]
    prop_name = props[0]["name"]

    # Calculate shots per scene so allocated durations closely match target_sec (never padding 3 acts)
    scene_count = max(2, int(budget["scene_count"]))
    est_shots_needed = max(4, int(round(target_sec / 4.2)))
    per_scene = max(2, int(math.ceil(est_shots_needed / scene_count)))

    scenes: list[dict[str, Any]] = []
    act_title = "Cấu trúc rút gọn Phim Ngắn (Hook - Xung đột - Payoff)"
    acts = [
        {
            "act_num": 1,
            "title": act_title,
            "summary": f"Mở màn bằng hook tức thì, đẩy xung đột giữa {ch_a} và {ch_b}, chốt bằng payoff xoay quanh {prop_name}.",
            "dramatic_goal": concept["main_conflict"],
            "turning_point": f"Bí mật từ {prop_name} đảo chiều cục diện.",
            "target_duration_sec": round(target_sec, 2),
        }
    ]
    sequences: list[dict[str, Any]] = []  # Short film compact mode does not require padded sequences

    templates_pool = [
        {
            "title": "Hook & Cài đặt chứng cứ",
            "summary": f"{ch_a} đặt {prop_name} lên bàn trước ánh mắt cảnh giác của {ch_b}, mở ra nghi vấn trung tâm.",
            "tod": "Hoàng hôn",
            "light": "Warm tungsten lamp contrasted with cool window dusk",
            "palette": "Amber highlight, deep teal shadow",
            "arc": "Nghi hoặc & Tò mò",
            "causal_from": "Khởi phát xung đột từ premise",
            "causal_to": "Buộc hai nhân vật đối chất trực tiếp",
            "shots": [
                {"beat_type": "establishing", "action": f"Toàn cảnh {locations[0]['name']}, {ch_a} và {ch_b} ngồi đối diện bên {prop_name}.", "tension": 2, "prop_ids": [prop_id]},
                {"beat_type": "insert", "action": f"Cận cảnh {prop_name} với vết xước đặc trưng dưới ánh đèn bàn.", "tension": 3, "prop_ids": [prop_id]},
                {"beat_type": "dialogue", "action": f"{ch_a} đẩy nhẹ {prop_name} sang phía {ch_b}, ánh mắt dò xét.", "line_kind": "hook", "tension": 3, "prop_ids": [prop_id]},
                {"beat_type": "reaction", "action": f"{ch_b} khựng lại nửa giây, ngón tay siết nhẹ mép bàn.", "tension": 3},
            ],
        },
        {
            "title": "Leo thang xung đột & Cú lật",
            "summary": f"{ch_b} chất vấn động cơ của {ch_a}; mảnh sự thật ẩn sau {prop_name} đảo ngược thế chủ động.",
            "tod": "Đêm muộn",
            "light": "Nocturnal low-key overhead lamp with sharp rim contrast",
            "palette": "Slate blue shadow, warm skin tone",
            "arc": "Căng thẳng dâng cao",
            "causal_from": "Phản ứng phòng thủ của cảnh trước kích hoạt đối đầu",
            "causal_to": "Đẩy tới khoảnh khắc quyết định ở hồi kết",
            "shots": [
                {"beat_type": "establishing", "action": f"Góc rộng cho thấy khoảng cách căng thẳng giữa {ch_a} và {ch_b} trong phòng.", "tension": 3},
                {"beat_type": "dialogue", "action": f"{ch_b} nghiêng người tới trước, giọng hạ thấp đầy áp lực.", "line_kind": "conflict", "tension": 4},
                {"beat_type": "dialogue", "action": f"{ch_a} giữ ánh nhìn thẳng, bàn tay đặt lên {prop_name}.", "line_kind": "defense", "tension": 4, "prop_ids": [prop_id]},
                {"beat_type": "reaction", "action": f"{ch_b} chớp mắt, thoáng dao động trước câu trả lời dứt khoát.", "tension": 4},
                {"beat_type": "dialogue", "action": f"{ch_a} lật mặt sau của {prop_name}, hé lộ dấu vết thật sự.", "line_kind": "twist", "tension": 5, "prop_ids": [prop_id], "transition": "white_flash"},
            ],
        },
        {
            "title": "Cao trào & Payoff khép màn",
            "summary": f"Chứng cứ từ {prop_name} được kích hoạt trọn vẹn; {ch_a} và {ch_b} đưa ra lựa chọn cuối cùng.",
            "tod": "Khuya tĩnh",
            "light": "Crisp moonlight rim plus single warm desk lamp",
            "palette": "Deep indigo, warm gold payoff glow",
            "arc": "Bùng nổ -> Lắng đọng",
            "causal_from": "Cú lật từ tập trung manh mối buộc phải lựa chọn",
            "causal_to": "Hoàn tất thông điệp chủ đề và payoff",
            "shots": [
                {"beat_type": "establishing", "action": f"Không gian tĩnh lặng chỉ còn tiếng đồng hồ, {ch_a} đứng sát bên cửa sổ.", "tension": 4},
                {"beat_type": "climax", "action": f"{ch_a} đưa ra quyết định dứt khoát, trả lại {prop_name} đúng vị trí.", "line_kind": "resolution", "tension": 5, "prop_ids": [prop_id]},
                {"beat_type": "insert", "action": f"Cận cảnh {prop_name} phản chiếu tia sáng bình minh đầu tiên.", "tension": 3, "prop_ids": [prop_id]},
                {"beat_type": "reaction", "action": f"{ch_b} khẽ gật đầu, ánh mắt trút bỏ gánh nặng.", "tension": 2, "transition": "dip_to_black"},
            ],
        },
    ]

    for idx in range(scene_count):
        if idx == 0:
            tpl = templates_pool[0]
        elif idx == scene_count - 1:
            tpl = templates_pool[2]
        else:
            tpl = templates_pool[1]
        loc = locations[idx % len(locations)]
        base_shots = copy.deepcopy(tpl["shots"])
        # Scale shots to match requested short-film runtime without bloated 3-act padding
        while len(base_shots) < per_scene and len(base_shots) < 30:
            is_dlg = len(base_shots) % 2 == 0
            base_shots.insert(
                -1,
                {
                    "beat_type": "dialogue" if is_dlg else "reaction",
                    "action": f"{ch_a} và {ch_b} trao đổi ánh mắt căng thẳng trước bước ngoặt tiếp theo.",
                    "line_kind": "defense" if is_dlg else None,
                    "tension": 3,
                },
            )
        scenes.append(
            _build_scene_blueprint(
                idx + 1,
                tpl["title"] if idx < len(templates_pool) else f"Cảnh {idx + 1}: Diễn biến nối tiếp",
                tpl["summary"],
                loc,
                characters,
                address_table,
                props,
                act_num=1,
                sequence_num=1,
                time_of_day=tpl["tod"],
                lighting_mood=tpl["light"],
                color_palette=tpl["palette"],
                emotional_arc=tpl["arc"],
                target_duration_sec=round(target_sec / scene_count, 2),
                causal_from=tpl["causal_from"],
                causal_to=tpl["causal_to"],
                shot_templates=base_shots,
            )
        )

    beats: dict[str, Any] = {
        "inciting_incident": {"scene_num": 1, "description": f"{ch_a} đặt {prop_name} lộ diện ngay mở màn.", "compact_merged": False},
        "first_turning_point": {"scene_num": min(2, scene_count), "description": f"{ch_b} chất vấn sự thật đằng sau {prop_name}.", "compact_merged": scene_count <= 2},
        "midpoint": {"scene_num": min(2, scene_count), "description": "Thế cân bằng quyền lực đảo chiều giữa cuộc đối thoại.", "compact_merged": True},
        "crisis": {"scene_num": max(1, scene_count - 1), "description": "Cả hai đối mặt lựa chọn bảo vệ bản thân hay phơi bày sự thật.", "compact_merged": scene_count <= 2},
        "climax": {"scene_num": scene_count, "description": f"{ch_a} và {ch_b} đối diện khoảnh khắc sự thật không thể né tránh.", "compact_merged": False},
        "resolution": {"scene_num": scene_count, "description": f"Quyết định dứt khoát và payoff cảm xúc quanh {prop_name}.", "compact_merged": False},
        "setup_payoff": [
            {
                "setup_id": prop_id,
                "setup_scene": 1,
                "setup_detail": f"Vết xước đặc trưng trên {prop_name} được nhấn cận cảnh ở Cảnh 1.",
                "payoff_scene": scene_count,
                "payoff_detail": f"Chính vết xước trên {prop_name} xác nhận sự thật và khép lại xung đột ở Cảnh {scene_count}.",
                "resolved": True,
            }
        ],
        "foreshadowing": [
            {
                "clue_id": f"clue_{prop_id}",
                "scene_num": 1,
                "hint": f"Ánh mắt {ch_b} khựng lại khi thấy {prop_name} ở Cảnh 1.",
                "target_reveal": f"Hé lộ lý do {ch_b} liên quan đến {prop_name} ở Cảnh {min(2, scene_count)}.",
                "resolved": True,
            }
        ],
        "plot_twist": [
            {
                "twist_id": "twist_01",
                "scene_num": min(2, scene_count),
                "revelation": f"Dấu vết trên {prop_name} chứng minh người khởi đầu chuỗi biến cố chính là người đứng đối diện.",
                "logical_basis": f"Đã cài chi tiết vết xước và phản ứng giật mình của {ch_b} từ Cảnh 1.",
                "foreshadowed_by": [f"clue_{prop_id}"],
            }
        ],
        "character_arc": [
            {
                "character_id": ch["character_id"],
                "name": ch["name"],
                "start_state": ch["lie"],
                "midpoint_shift": "Áp lực sự thật làm lung lay niềm tin sai lệch",
                "end_state": ch["need"],
                "ghost": ch["ghost"],
                "lie": ch["lie"],
                "want": ch["want"],
                "need": ch["need"],
            }
            for ch in characters
        ],
        "conflict_escalation": [
            {
                "step": i + 1,
                "scene_num": sc["scene_num"],
                "tension_level": min(5, 2 + i),
                "obstacle": sc["summary"],
                "consequence": sc["causal_to"],
            }
            for i, sc in enumerate(scenes)
        ],
    }

    return acts, sequences, scenes, beats


def _synthesize_feature_film_script(
    concept: dict[str, Any],
    characters: list[dict[str, Any]],
    address_table: list[dict[str, Any]],
    locations: list[dict[str, Any]],
    props: list[dict[str, Any]],
    budget: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """Build 3-act -> sequences -> scenes -> shots feature script with production batches & character arcs."""
    target_sec = float(budget["target_duration_sec"])
    act_durations = [round(target_sec * 0.25, 2), round(target_sec * 0.50, 2), round(target_sec * 0.25, 2)]
    ch_a = characters[0]["name"]
    ch_b = characters[1]["name"] if len(characters) >= 2 else ch_a
    prop_id = props[0]["id"]
    prop_name = props[0]["name"]

    acts = [
        {
            "act_num": 1,
            "title": "Hồi I — Thiết lập Thế giới & Biến cố Khơi mào",
            "summary": f"Giới thiệu bối cảnh, {ch_a} nhận ra rạn nứt từ {prop_name} và bước vào hành trình.",
            "dramatic_goal": "Thiết lập trạng thái bình thường, Lie và Inciting Incident.",
            "turning_point": "First Turning Point: vượt qua ngưỡng không thể quay đầu.",
            "target_duration_sec": act_durations[0],
        },
        {
            "act_num": 2,
            "title": "Hồi II — Đối đầu, Trung điểm & Khủng hoảng",
            "summary": f"{ch_a} và {ch_b} lần theo manh mối, va chạm lực lượng đối kháng qua Midpoint và Crisis.",
            "dramatic_goal": "Leo thang xung đột ngoài lẫn xung đột nội tâm (Want vs Need).",
            "turning_point": "Crisis: thất bại tạm thời buộc từ bỏ Lie cũ.",
            "target_duration_sec": act_durations[1],
        },
        {
            "act_num": 3,
            "title": "Hồi III — Cao trào & Giải quyết",
            "summary": f"Đối mặt tối hậu, cú lật sự thật từ {prop_name} và kết cục trọn vẹn.",
            "dramatic_goal": "Giải quyết toàn bộ setup-payoff và hoàn tất Character Arc.",
            "turning_point": "Climax & Resolution.",
            "target_duration_sec": act_durations[2],
        },
    ]

    seq_specs = [
        (1, 1, "Chuỗi 1: Thế giới bình thường & Dấu hiệu bất ổn", "Nhịp giới thiệu không gian, nhân vật và manh mối đầu tiên.", 0.12),
        (1, 2, "Chuỗi 2: Biến cố khơi mào & Bước ngoặt Hồi I", "Quyết định nhập cuộc không thể rút lại.", 0.13),
        (2, 3, "Chuỗi 3: Thử thách mới & Liên minh mong manh", "Thiết lập động lực giữa các tuyến nhân vật và B-Story.", 0.16),
        (2, 4, "Chuỗi 4: Trung điểm (Midpoint) — Đảo chiều nhận thức", "Phát hiện sự thật nửa chừng làm thay đổi mục tiêu.", 0.17),
        (2, 5, "Chuỗi 5: Phe đối kháng phản công & Khủng hoảng", "Cái giá phải trả tăng cao, hệ thống niềm tin sụp đổ.", 0.17),
        (3, 6, "Chuỗi 6: Tập hợp lực lượng, Cao trào & Kết thúc", "Đối đầu cuối, payoff hoàn chỉnh và dư âm hậu biến cố.", 0.25),
    ]

    sequences: list[dict[str, Any]] = []
    scenes: list[dict[str, Any]] = []
    production_batches: list[dict[str, Any]] = []
    scene_counter = 0

    for act_num, seq_num, seq_title, seq_summary, share in seq_specs:
        seq_dur = round(target_sec * share, 2)
        sequences.append(
            {
                "sequence_num": seq_num,
                "act_num": act_num,
                "title": seq_title,
                "summary": seq_summary,
                "pacing_note": "Nhịp tăng tiến dần, xen kẽ đối thoại và khoảng lặng phản ứng.",
                "target_duration_sec": seq_dur,
            }
        )
        seq_scene_nums: list[int] = []
        for sub_idx in range(2):
            scene_counter += 1
            seq_scene_nums.append(scene_counter)
            loc = locations[(scene_counter - 1) % len(locations)]
            is_opening = scene_counter == 1
            is_midpoint = seq_num == 4 and sub_idx == 0
            is_climax = seq_num == 6 and sub_idx == 0
            is_final = seq_num == 6 and sub_idx == 1

            line_kind = "hook" if is_opening else ("twist" if is_midpoint else ("resolution" if is_final else ("conflict" if sub_idx == 0 else "defense")))
            shot_tmpls = [
                {
                    "beat_type": "establishing",
                    "action": f"Toàn cảnh {loc['name']}, thiết lập không gian và vị trí nhân vật trong {seq_title}.",
                    "tension": 2 if act_num == 1 else (4 if act_num == 2 else 5),
                    "prop_ids": [prop_id] if (is_opening or is_midpoint or is_final) else [],
                },
                {
                    "beat_type": "dialogue",
                    "action": f"{ch_a} đối diện {ch_b}, trao đổi trực tiếp dưới áp lực của hồi {act_num}.",
                    "line_kind": line_kind,
                    "tension": 3 if act_num == 1 else 4,
                    "prop_ids": [prop_id] if is_opening else [],
                },
                {
                    "beat_type": "reaction",
                    "action": f"{ch_b} lặng nhìn, biểu cảm thay đổi trước thông tin mới.",
                    "tension": 4 if act_num >= 2 else 2,
                },
                {
                    "beat_type": "climax" if (is_climax or is_midpoint) else "insert",
                    "action": f"Cận cảnh hành động then chốt xoay quanh {prop_name} đẩy mạch truyện sang bước tiếp theo.",
                    "tension": 5 if (is_climax or is_midpoint) else 3,
                    "prop_ids": [prop_id],
                    "transition": "dip_to_black" if is_final else ("white_flash" if is_midpoint else "cut"),
                },
            ]

            scenes.append(
                _build_scene_blueprint(
                    scene_counter,
                    f"Cảnh {scene_counter}: {seq_title.split(':', 1)[-1].strip()} ({'A' if sub_idx == 0 else 'B'})",
                    f"{seq_summary} — Phần {'khởi phát' if sub_idx == 0 else 'chuyển hóa'}.",
                    loc,
                    characters,
                    address_table,
                    props,
                    act_num=act_num,
                    sequence_num=seq_num,
                    time_of_day="Hoàng hôn" if act_num == 1 else ("Đêm muộn" if act_num == 2 else "Rạng sáng"),
                    lighting_mood="Balanced golden dusk natural cinematic light" if act_num == 1 else ("Nocturnal high-contrast chiaroscuro" if act_num == 2 else "Crisp dawn rim light"),
                    color_palette="Warm neutral" if act_num == 1 else ("Teal & dark amber" if act_num == 2 else "Clean gold & slate"),
                    emotional_arc="Tò mò -> Áp lực -> Bước ngoặt" if act_num <= 2 else "Bùng nổ -> Thanh lọc",
                    target_duration_sec=round(seq_dur / 2.0, 2),
                    causal_from="Mở đầu phim" if scene_counter == 1 else f"Hệ quả trực tiếp từ Cảnh {scene_counter - 1}",
                    causal_to="Hoàn tất câu chuyện" if is_final else f"Kích hoạt Cảnh {scene_counter + 1}",
                    shot_templates=shot_tmpls,
                )
            )

        production_batches.append(
            {
                "batch_id": f"batch_act{act_num}_seq{seq_num}",
                "act_num": act_num,
                "sequence_num": seq_num,
                "scene_nums": seq_scene_nums,
                "priority": "high" if act_num == 3 else "normal",
                "continuity_lock": True,
            }
        )

    total_sc = len(scenes)
    beats: dict[str, Any] = {
        "inciting_incident": {"scene_num": 2, "description": f"Biến cố với {prop_name} phá vỡ trạng thái cũ của {ch_a}."},
        "first_turning_point": {"scene_num": 4, "description": f"{ch_a} quyết định dấn thân điều tra toàn bộ sự thật."},
        "midpoint": {"scene_num": 7, "description": "Cú lật giữa phim phơi bày mối liên hệ bất ngờ với phe đối lập."},
        "crisis": {"scene_num": 10, "description": "Mọi manh mối tưởng như sụp đổ, buộc nhân vật đối mặt nỗi sợ lớn nhất."},
        "climax": {"scene_num": total_sc - 1, "description": "Cuộc đối đầu quyết định giữa sự thật và che đậy."},
        "resolution": {"scene_num": total_sc, "description": "Hòa giải nội tâm và xác lập trật tự mới."},
        "setup_payoff": [
            {
                "setup_id": prop_id,
                "setup_scene": 1,
                "setup_detail": f"Cài đặt chi tiết {prop_name} ở Cảnh 1.",
                "payoff_scene": total_sc,
                "payoff_detail": f"Giải quyết dứt điểm ý nghĩa {prop_name} ở Cảnh {total_sc}.",
                "resolved": True,
            }
        ],
        "foreshadowing": [
            {
                "clue_id": "clue_midpoint",
                "scene_num": 3,
                "hint": f"Chi tiết mâu thuẫn trong lời kể của {ch_b} tại Cảnh 3.",
                "target_reveal": "Giải mã tại Midpoint (Cảnh 7).",
                "resolved": True,
            }
        ],
        "plot_twist": [
            {
                "twist_id": "twist_midpoint",
                "scene_num": 7,
                "revelation": f"Tài liệu gắn với {prop_name} tiết lộ thỏa thuận ngầm trước đó.",
                "logical_basis": "Được gieo manh mối từ Cảnh 1 và Cảnh 3.",
                "foreshadowed_by": ["clue_midpoint"],
            }
        ],
        "character_arc": [
            {
                "character_id": ch["character_id"],
                "name": ch["name"],
                "start_state": ch["lie"],
                "midpoint_shift": "Nghi ngờ niềm tin sai lầm trước bằng chứng mới",
                "end_state": ch["need"],
                "ghost": ch["ghost"],
                "lie": ch["lie"],
                "want": ch["want"],
                "need": ch["need"],
            }
            for ch in characters
        ],
        "conflict_escalation": [
            {
                "step": i + 1,
                "scene_num": sc["scene_num"],
                "tension_level": min(5, 1 + (i // 2)),
                "obstacle": sc["summary"],
                "consequence": sc["causal_to"],
            }
            for i, sc in enumerate(scenes)
        ],
    }

    return acts, sequences, scenes, beats, production_batches


def _synthesize_series_episode_script(
    concept: dict[str, Any],
    characters: list[dict[str, Any]],
    address_table: list[dict[str, Any]],
    locations: list[dict[str, Any]],
    props: list[dict[str, Any]],
    budget: dict[str, Any],
    series_context: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Build Series Episode Bible script with cross-episode arc, relationship progression, cliffhanger & recap."""
    sb_raw = copy.deepcopy(series_context or {})
    ep_num = int(sb_raw.get("episode_num") or concept.get("episode_num") or 1)
    ep_count = max(ep_num, int(sb_raw.get("episode_count") or len(sb_raw.get("episodes") or []) or 3))
    norm_sb = normalize_series_bible(
        sb_raw if sb_raw else {"title": concept["title"], "logline": concept["logline"]},
        idea=concept.get("idea") or concept["logline"],
        settings={
            "episode_count": ep_count,
            "episode_minutes": concept.get("duration_min") or 3.0,
            "accent": concept.get("accent") or "Nam",
            "visual_style": concept.get("visual_style") or "",
        },
    )

    # Keep series bible persistent characters aligned
    ep_meta = next((e for e in norm_sb["episodes"] if int(e.get("episode_num") or 0) == ep_num), norm_sb["episodes"][0])
    prior_eps = [e for e in norm_sb["episodes"] if int(e.get("episode_num") or 0) < ep_num]

    target_sec = float(budget["target_duration_sec"])
    scene_count = max(3, min(6, int(budget["scene_count"])))
    ch_a = characters[0]["name"]
    ch_b = characters[1]["name"] if len(characters) >= 2 else ch_a
    prop_id = props[0]["id"]
    prop_name = props[0]["name"]

    acts = [
        {
            "act_num": 1,
            "title": f"Tập {ep_num}: Mở màn & Nhắc lại mạch tập trước" if ep_num > 1 else f"Tập {ep_num}: Khởi động chuỗi bí ẩn",
            "summary": ep_meta.get("synopsis") or concept["logline"],
            "dramatic_goal": f"Đẩy câu hỏi trung tâm '{norm_sb['central_question']}' tiến thêm một nấc.",
            "turning_point": ep_meta.get("turning_point") or "Manh mối mới thay đổi quan hệ các nhân vật.",
            "target_duration_sec": round(target_sec, 2),
        }
    ]
    sequences = [
        {
            "sequence_num": 1,
            "act_num": 1,
            "title": f"Mạch Tập {ep_num}",
            "summary": ep_meta.get("synopsis") or concept["logline"],
            "pacing_note": "Nhịp phim bộ giữ tò mò cao và kết bằng cliffhanger.",
            "target_duration_sec": round(target_sec, 2),
        }
    ]

    scenes: list[dict[str, Any]] = []
    for i in range(scene_count):
        sc_no = i + 1
        loc = locations[i % len(locations)]
        is_last = sc_no == scene_count
        line_kind = "hook" if sc_no == 1 else ("twist" if is_last else ("conflict" if sc_no % 2 == 0 else "defense"))
        shot_tmpls = [
            {
                "beat_type": "establishing",
                "action": f"Toàn cảnh {loc['name']}, nối tiếp mạch Tập {ep_num}.",
                "tension": 2 if sc_no == 1 else (5 if is_last else 3),
                "prop_ids": [prop_id] if sc_no in (1, scene_count) else [],
            },
            {
                "beat_type": "dialogue",
                "action": f"{ch_a} đối thoại cùng {ch_b}, bộc lộ chuyển biến quan hệ trong tập.",
                "line_kind": line_kind,
                "tension": 4 if is_last else 3,
                "prop_ids": [prop_id] if is_last else [],
            },
            {
                "beat_type": "reaction",
                "action": f"{ch_b} sững người trước tín hiệu bất ngờ mở đường cho tập sau.",
                "tension": 5 if is_last else 3,
                "transition": "glitch_cut" if is_last else "cut",
            },
        ]
        scenes.append(
            _build_scene_blueprint(
                sc_no,
                f"Tập {ep_num} — Cảnh {sc_no}",
                f"Tình tiết tập {ep_num}: {'Mở màn và kết nối tập trước' if sc_no == 1 else ('Cliffhanger cuối tập' if is_last else 'Đẩy xung đột quan hệ')}.",
                loc,
                characters,
                address_table,
                props,
                act_num=1,
                sequence_num=1,
                time_of_day="Đêm mưa" if is_last else "Chiều muộn",
                lighting_mood="Dramatic nocturnal rim lighting" if is_last else "Late-afternoon dusk natural atmospheric lighting",
                color_palette="Deep teal & crimson hint" if is_last else "Warm slate",
                emotional_arc="Tò mò -> Bấp bênh -> Sững sờ" if is_last else "Đối đầu thăm dò",
                target_duration_sec=round(target_sec / scene_count, 2),
                causal_from="Tiếp nối cliffhanger tập trước" if (sc_no == 1 and ep_num > 1) else ("Khởi điểm series" if sc_no == 1 else f"Hệ quả Cảnh {sc_no - 1}"),
                causal_to=f"Gieo cliffhanger Tập {ep_num + 1}" if (is_last and ep_num < ep_count) else (f"Khép mùa" if is_last else f"Dẫn sang Cảnh {sc_no + 1}"),
                shot_templates=shot_tmpls,
            )
        )

    relationship_progression = [
        {
            "from_character_id": characters[0]["character_id"],
            "to_character_id": characters[1]["character_id"] if len(characters) > 1 else characters[0]["character_id"],
            "previous_stage": "Nghi ngờ dè chừng" if ep_num == 1 else f"Đồng minh bất đắc dĩ từ Tập {ep_num - 1}",
            "current_stage": "Thử thách lòng tin trước bí mật mới",
            "episode_num": ep_num,
        }
    ]

    cliffhanger_hook = str(
        ep_meta.get("hook")
        or (
            f"Cuối Tập {ep_num}, {prop_name} phát ra tín hiệu bất thường dẫn thẳng tới Tập {ep_num + 1}."
            if ep_num < ep_count
            else f"Giải quyết toàn bộ câu hỏi trung tâm của Tập cuối {ep_num}."
        )
    )

    episode_bible = {
        "series_title": norm_sb["title"],
        "central_question": norm_sb["central_question"],
        "episode_num": ep_num,
        "episode_count": ep_count,
        "episode_title": ep_meta.get("title") or f"Tập {ep_num}",
        "synopsis": ep_meta.get("synopsis") or concept["logline"],
        "cross_episode_arc": {
            "season_question": norm_sb["central_question"],
            "episode_milestone": ep_meta.get("turning_point") or concept["main_conflict"],
            "next_episode_num": ep_num + 1 if ep_num < ep_count else None,
        },
        "relationship_progression": relationship_progression,
        "cliffhanger": {
            "has_cliffhanger": ep_num < ep_count,
            "hook_text": cliffhanger_hook,
            "hook_scene": scene_count,
            "unresolved_question": norm_sb["central_question"] if ep_num < ep_count else "",
        },
        "recap_metadata": {
            "required": ep_num > 1,
            "prior_episodes": [
                {
                    "episode_num": int(pe["episode_num"]),
                    "title": pe.get("title", ""),
                    "summary": pe.get("synopsis", ""),
                    "hook": pe.get("hook", ""),
                }
                for pe in prior_eps
            ],
            "recap_duration_sec": 6.0 if ep_num > 1 else 0.0,
        },
        "persistent_character_ids": [c["character_id"] for c in characters],
    }

    beats: dict[str, Any] = {
        "inciting_incident": {"scene_num": 1, "description": f"Biến cố mở đầu Tập {ep_num} kích hoạt manh mối mới."},
        "first_turning_point": {"scene_num": min(2, scene_count), "description": "Thỏa thuận hoặc xung đột mới giữa các nhân vật."},
        "midpoint": {"scene_num": max(1, (scene_count + 1) // 2), "description": "Chuyển biến niềm tin trong tập."},
        "crisis": {"scene_num": max(1, scene_count - 1), "description": "Áp lực kép từ quá khứ và tập hiện tại."},
        "climax": {"scene_num": scene_count, "description": cliffhanger_hook},
        "resolution": {"scene_num": scene_count, "description": "Kết tập bằng câu hỏi mở sang tập sau." if ep_num < ep_count else "Kết trọn vẹn toàn series."},
        "setup_payoff": [
            {
                "setup_id": prop_id,
                "setup_scene": 1,
                "setup_detail": f"Cài dấu hiệu trên {prop_name} ở đầu Tập {ep_num}.",
                "payoff_scene": scene_count,
                "payoff_detail": f"{prop_name} kích hoạt bước ngoặt cuối Tập {ep_num}.",
                "resolved": True,
            }
        ],
        "foreshadowing": [
            {
                "clue_id": f"ep{ep_num}_clue",
                "scene_num": 1,
                "hint": f"Ánh nhìn dò xét của {ch_b} về phía {prop_name}.",
                "target_reveal": cliffhanger_hook,
                "resolved": True,
            }
        ],
        "plot_twist": [
            {
                "twist_id": f"ep{ep_num}_twist",
                "scene_num": scene_count,
                "revelation": cliffhanger_hook,
                "logical_basis": f"Bắt nguồn từ chi tiết {prop_name} cài đặt ở Cảnh 1.",
                "foreshadowed_by": [f"ep{ep_num}_clue"],
            }
        ],
        "character_arc": [
            {
                "character_id": ch["character_id"],
                "name": ch["name"],
                "start_state": ch["lie"],
                "midpoint_shift": "Tác động từ diễn biến quan hệ trong tập",
                "end_state": ch["need"],
                "ghost": ch["ghost"],
                "lie": ch["lie"],
                "want": ch["want"],
                "need": ch["need"],
            }
            for ch in characters
        ],
        "conflict_escalation": [
            {
                "step": i + 1,
                "scene_num": sc["scene_num"],
                "tension_level": min(5, 2 + i),
                "obstacle": sc["summary"],
                "consequence": sc["causal_to"],
            }
            for i, sc in enumerate(scenes)
        ],
    }

    return acts, sequences, scenes, beats, episode_bible


def _format_script_text(title: str, scenes: list[dict[str, Any]]) -> str:
    lines: list[str] = [f"# {title}", ""]
    for sc in scenes:
        lines.append(f"SCENE {sc['scene_num']} - {sc.get('location_name', '').upper()} - {sc.get('time_of_day', '').upper()}")
        lines.append(sc.get("summary", ""))
        for sh in sc.get("shots") or []:
            lines.append(f"  [SHOT] {sh.get('action', '')}")
            for dl in sh.get("lines") or sh.get("dialogue") or []:
                lines.append(f"    {dl.get('speaker', '')}: {dl.get('text', '')}")
        lines.append("")
    return "\n".join(lines).strip()


def _sync_characters_to_db(db: DB, film_id: int, characters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Upsert Character Bible rows into DB `characters` table without duplicating on re-runs."""
    existing = {str(c.get("char_key") or ""): c for c in db.list_characters(film_id=film_id)}
    saved: list[dict[str, Any]] = []
    for ch in characters:
        ckey = str(ch["character_id"])
        payload = {
            "char_key": ckey,
            "character_id": ckey,
            "role": ch["role"],
            "archetype": ch["archetype"],
            "gender": ch.get("gender", ""),
            "age": ch.get("age"),
            "physical_appearance": ch["physical_appearance"],
            "costume_default": ch.get("wardrobe") or ch.get("costume_default") or "",
            "hairstyle_default": ch.get("hairstyle_default") or "",
            "personality": ch["personality"],
            "ghost": ch["ghost"],
            "lie": ch["lie"],
            "want": ch["want"],
            "need": ch["need"],
            "character_arc": ch["character_arc"],
            "relationships": ch["relationships"],
            "voice_profile": ch["voice_profile"],
        }
        if ckey in existing:
            upd_payload = {k: v for k, v in payload.items() if k != "character_id"}
            row = db.update_character(int(existing[ckey]["id"]), name=ch["name"], **upd_payload)
        else:
            row = db.create_character(ch["name"], film_id=film_id, **payload)
        merged = dict(ch)
        merged["db_id"] = int(row["id"])
        saved.append(merged)
    return saved


def develop_script(
    concept: dict[str, Any],
    *,
    characters: list[dict[str, Any]] | None = None,
    locations: list[dict[str, Any]] | None = None,
    props: list[dict[str, Any]] | None = None,
    address_table: list[dict[str, Any]] | None = None,
    series_context: dict[str, Any] | None = None,
    db: DB | None = None,
    film_id: int | None = None,
    enforce_concept_lock: bool = False,
) -> dict[str, Any]:
    """Develop an adaptive Stage 02 Script, 13-field Character Bible, and narrative beats."""
    if enforce_concept_lock:
        if db is not None and film_id is not None:
            require_concept_locked(db, film_id)
        else:
            require_concept_locked(concept)

    mode_cfg = get_pipeline_mode_config(concept.get("pipeline_mode") or "short_film", strict=True)
    duration_min = max(0.25, float(concept.get("duration_min") or mode_cfg.default_minutes))
    accent_vi = normalize_accent(concept.get("region") or concept.get("accent") or "Nam")
    budget = adaptive_story_budget(duration_min, mode_cfg.mode)

    sb_dict = series_context if isinstance(series_context, dict) else {}
    effective_chars = characters if characters is not None else sb_dict.get("characters")
    effective_addr = address_table if address_table is not None else sb_dict.get("address_table")
    effective_locs = locations if locations is not None else sb_dict.get("locations")
    effective_props = props if props is not None else sb_dict.get("props")

    bible_chars, cleaned_addr = build_character_bible(
        effective_chars,
        accent=accent_vi,
        concept=concept,
        address_table=effective_addr,
    )

    norm_locs: list[dict[str, Any]] = []
    raw_locs = effective_locs or [
        {
            "id": "loc_chinh",
            "name": "Căn phòng làm việc ánh đèn vàng",
            "description": "Atmospheric Vietnamese wooden study room, warm desk lamp, rain streaks on window glass",
        },
        {
            "id": "loc_hien",
            "name": "Hành lang ngoài hiên đêm",
            "description": "Quiet narrow Vietnamese corridor outside apartment, subtle tungsten light, wet stone floor",
        },
    ]
    for i, loc in enumerate(raw_locs):
        lid = slugify_vi(loc.get("id") or loc.get("location_key") or loc.get("name") or f"loc_{i + 1}", f"loc_{i + 1}")
        norm_locs.append(
            {
                "id": lid,
                "location_key": lid,
                "name": str(loc.get("name") or f"Bối cảnh {i + 1}"),
                "description": str(loc.get("description") or "Cinematic Vietnamese location, natural lighting"),
            }
        )

    norm_props: list[dict[str, Any]] = []
    raw_props = effective_props or [
        {
            "id": "ky_vat_chung_cu",
            "name": "Chiếc đồng hồ quả quýt khắc ký hiệu",
            "description": "Vintage brass pocket watch with a tiny hairline crack and engraved initials inside lid",
        }
    ]
    for i, pr in enumerate(raw_props):
        pid = slugify_vi(pr.get("id") or pr.get("prop_key") or pr.get("name") or f"prop_{i + 1}", f"prop_{i + 1}")
        norm_props.append(
            {
                "id": pid,
                "prop_key": pid,
                "name": str(pr.get("name") or f"Đạo cụ {i + 1}"),
                "description": str(pr.get("description") or "Distinctive story hero prop"),
            }
        )

    production_batches: list[dict[str, Any]] = []
    episode_bible: dict[str, Any] | None = None

    if mode_cfg.mode == "feature_film":
        acts, sequences, scenes, beats, production_batches = _synthesize_feature_film_script(
            concept, bible_chars, cleaned_addr, norm_locs, norm_props, budget
        )
    elif mode_cfg.mode == "series":
        acts, sequences, scenes, beats, episode_bible = _synthesize_series_episode_script(
            concept, bible_chars, cleaned_addr, norm_locs, norm_props, budget, series_context=series_context
        )
    else:
        acts, sequences, scenes, beats = _synthesize_short_film_script(
            concept, bible_chars, cleaned_addr, norm_locs, norm_props, budget
        )

    estimated_dur_sec = round(sum(float(sc.get("target_duration_sec") or 0.0) for sc in scenes), 2)
    script_text = _format_script_text(concept["title"], scenes)

    script: dict[str, Any] = {
        "title": concept["title"],
        "logline": concept["logline"],
        "theme": concept["theme"],
        "genre": concept["genre"],
        "tone": concept["tone"],
        "pipeline_mode": mode_cfg.mode,
        "structure_mode": mode_cfg.act_structure,
        "duration_min": round(duration_min, 2),
        "target_duration_sec": round(duration_min * 60.0, 2),
        "estimated_duration_sec": estimated_dur_sec,
        "language": concept.get("language") or "vi",
        "accent": accent_vi,
        "visual_style": concept.get("visual_style") or "",
        "prioritizes_hook": mode_cfg.prioritize_hook,
        "prioritizes_payoff": mode_cfg.prioritize_payoff,
        "padded_three_act": mode_cfg.mode == "feature_film",
        "concept": copy.deepcopy(concept),
        "characters": bible_chars,
        "locations": norm_locs,
        "props": norm_props,
        "address_table": cleaned_addr,
        "acts": acts,
        "sequences": sequences,
        "scenes": scenes,
        "beats": beats,
        "production_batches": production_batches,
        "episode_bible": episode_bible,
        "script_text": script_text,
        "budget": budget,
    }

    if db is not None and film_id is not None:
        fid = int(film_id)
        if db.get_film(fid) is None:
            raise KeyError(f"Film {fid} not found")
        synced_chars = _sync_characters_to_db(db, fid, bible_chars)
        script["characters"] = synced_chars
        script["film_id"] = fid

        ver = db.get_active_film_version(fid)
        treatment_payload = {
            "pipeline_mode": mode_cfg.mode,
            "structure_mode": mode_cfg.act_structure,
            "beats": beats,
            "acts": acts,
            "sequences": sequences,
            "scenes": scenes,
            "characters": synced_chars,
            "locations": norm_locs,
            "props": norm_props,
            "address_table": cleaned_addr,
            "production_batches": production_batches,
            "episode_bible": episode_bible,
            "estimated_duration_sec": estimated_dur_sec,
            "target_duration_sec": round(duration_min * 60.0, 2),
        }
        if ver is not None:
            ver = db.update_film_version(
                int(ver["id"]),
                pipeline_mode=mode_cfg.mode,
                treatment=treatment_payload,
                script_text=script_text,
            )
        else:
            ver = db.create_film_version(
                fid,
                pipeline_mode=mode_cfg.mode,
                concept=concept,
                treatment=treatment_payload,
                script_text=script_text,
                is_active=True,
                locked=bool(concept.get("locked")),
            )
        script["version_id"] = int(ver["id"])
        script["version_num"] = int(ver["version_num"])

        _advance_stage_to_review_or_completed(
            db,
            fid,
            "stage_02_script",
            "NEEDS_REVIEW",
            reason="Script developed; run Story QC and director artistic review",
            metadata={"version_id": int(ver["id"]), "pipeline_mode": mode_cfg.mode},
        )
        add_dependency(db, fid, "script", str(ver["id"]), "stage", "stage_03_breakdown", relation="feeds")

    return script


# ---------------------------------------------------------------------------
# Stage 02 — Story Quality Control (10 Criteria, Objective vs Subjective)
# ---------------------------------------------------------------------------


def _collect_script_shots(script: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect flattened shots from either script['shots'] or script['scenes'][i]['shots']."""
    if isinstance(script.get("shots"), list) and script["shots"]:
        out = []
        for idx, sh in enumerate(script["shots"]):
            if isinstance(sh, dict):
                s_copy = copy.deepcopy(sh)
                s_copy.setdefault("shot_num", int(s_copy.get("shot_order") or s_copy.get("shot_num") or (idx + 1)))
                s_copy.setdefault("scene_num", 1)
                if "lines" not in s_copy and isinstance(s_copy.get("dialogue"), list):
                    s_copy["lines"] = s_copy["dialogue"]
                out.append(s_copy)
        return out

    flat: list[dict[str, Any]] = []
    counter = 0
    for sc in script.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        sc_no = int(sc.get("scene_num") or 1)
        sc_shots = sc.get("shots") or []
        if sc_shots:
            for sh in sc_shots:
                if isinstance(sh, dict):
                    counter += 1
                    s_copy = copy.deepcopy(sh)
                    s_copy.setdefault("scene_num", sc_no)
                    s_copy.setdefault("shot_num", int(s_copy.get("shot_order") or s_copy.get("shot_num") or counter))
                    if "lines" not in s_copy and isinstance(s_copy.get("dialogue"), list):
                        s_copy["lines"] = s_copy["dialogue"]
                    flat.append(s_copy)
        elif sc.get("lines") or sc.get("dialogue"):
            counter += 1
            raw_lines = sc.get("lines") if isinstance(sc.get("lines"), list) else sc.get("dialogue")
            flat.append(
                {
                    "scene_num": sc_no,
                    "shot_num": counter,
                    "action": sc.get("summary") or sc.get("action") or "",
                    "duration_sec": float(sc.get("target_duration_sec") or 6.0),
                    "lines": raw_lines if isinstance(raw_lines, list) else [],
                    "characters": sc.get("characters") or [],
                }
            )
    return flat


def _evaluate_causal_logic(script: dict[str, Any], scenes: list[dict[str, Any]], beats: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    if not scenes:
        failures.append("Kịch bản không có cảnh nào (scenes rỗng), đứt gãy mạch nhân quả.")
    known_facts: set[str] = set()
    for idx, sc in enumerate(scenes):
        sc_no = int(sc.get("scene_num") or (idx + 1))
        if sc.get("causal_chain_broken") is True:
            failures.append(f"Cảnh {sc_no}: bị đánh dấu đứt gãy logic nhân quả (causal_chain_broken=True).")
        if idx > 0:
            causal_from = str(sc.get("causal_from") or sc.get("triggered_by") or "").strip()
            if "causal_from" in sc and not causal_from:
                failures.append(f"Cảnh {sc_no}: thiếu nguyên nhân dẫn xuất từ cảnh trước (causal_from rỗng).")
            if "không rõ nguyên nhân" in _canon(causal_from) or "tự nhiên xuất hiện" in _canon(sc.get("summary") or ""):
                failures.append(f"Cảnh {sc_no}: diễn biến thiếu động lực nhân quả hợp lý ('{causal_from or sc.get('summary')}').")
        # Precondition / fact ordering check
        for req in sc.get("requires") or sc.get("preconditions") or []:
            r_key = _canon(req)
            if r_key and r_key not in known_facts:
                failures.append(f"Cảnh {sc_no}: đòi hỏi tiền đề '{req}' chưa được thiết lập ở các cảnh trước.")
        for est in sc.get("establishes") or sc.get("effects") or []:
            e_key = _canon(est)
            if e_key:
                known_facts.add(e_key)
        if not str(sc.get("summary") or "").strip() and not (sc.get("shots") or []):
            failures.append(f"Cảnh {sc_no}: nội dung cảnh và danh sách shot đều trống.")

    # Beat order sanity: inciting_incident <= climax <= resolution
    inc_sc = (beats.get("inciting_incident") or {}).get("scene_num") if isinstance(beats.get("inciting_incident"), dict) else None
    clx_sc = (beats.get("climax") or {}).get("scene_num") if isinstance(beats.get("climax"), dict) else None
    res_sc = (beats.get("resolution") or {}).get("scene_num") if isinstance(beats.get("resolution"), dict) else None
    if isinstance(inc_sc, int) and isinstance(clx_sc, int) and inc_sc > clx_sc:
        failures.append(f"Trình tự nhân quả đảo ngược: inciting_incident (Cảnh {inc_sc}) xảy ra sau climax (Cảnh {clx_sc}).")
    if isinstance(clx_sc, int) and isinstance(res_sc, int) and clx_sc > res_sc:
        failures.append(f"Trình tự nhân quả đảo ngược: climax (Cảnh {clx_sc}) xảy ra sau resolution (Cảnh {res_sc}).")

    return {
        "criterion": "causal_logic",
        "category": "objective",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Chuỗi nhân quả giữa các cảnh và các beat chính hợp lệ."],
        "needs_user_approval": False,
        "artistic_notes": [],
    }


def _evaluate_character_consistency(
    characters: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    shots: list[dict[str, Any]],
) -> dict[str, Any]:
    failures: list[str] = []
    if not characters:
        failures.append("Character Bible trống: chưa khai báo nhân vật nào.")
        return {
            "criterion": "character_consistency",
            "category": "objective",
            "passed": False,
            "findings": failures,
            "reasons": failures,
            "needs_user_approval": False,
            "artistic_notes": [],
        }

    known_keys: set[str] = set()
    for c in characters:
        for k in (c.get("character_id"), c.get("id"), c.get("name")):
            if k:
                known_keys.add(_canon(k))
                known_keys.add(slugify_vi(str(k), ""))
        missing_bio = [
            f
            for f in ("name", "role", "physical_appearance", "personality", "ghost", "lie", "want", "need", "character_arc", "voice_profile")
            if not c.get(f)
        ]
        if missing_bio:
            failures.append(f"Nhân vật '{c.get('name', '?')}' thiếu trường Character Bible: {', '.join(missing_bio)}.")

    # Track deceased/exited characters not reappearing without explanation
    departed_chars: dict[str, int] = {}
    for sc in scenes:
        sc_no = int(sc.get("scene_num") or 1)
        for ch_ref in sc.get("characters") or []:
            ck = _canon(ch_ref)
            if ck and ck not in known_keys and slugify_vi(ck, "") not in known_keys:
                failures.append(f"Cảnh {sc_no}: nhân vật '{ch_ref}' chưa có trong Character Bible.")
            if ck in departed_chars and not sc.get("flashback"):
                failures.append(
                    f"Cảnh {sc_no}: nhân vật '{ch_ref}' đã chết/rời khỏi câu chuyện vĩnh viễn từ Cảnh {departed_chars[ck]}."
                )
        for dead in sc.get("deceased_characters") or []:
            departed_chars[_canon(dead)] = sc_no

    for sh in shots:
        sc_no = int(sh.get("scene_num") or 1)
        for ln in sh.get("lines") or sh.get("dialogue") or []:
            if isinstance(ln, dict):
                spk = str(ln.get("speaker") or "").strip()
                if spk and _canon(spk) not in known_keys and slugify_vi(spk, "") not in known_keys:
                    failures.append(f"Cảnh {sc_no} Shot {sh.get('shot_num', '?')}: người thoại '{spk}' không nằm trong Character Bible.")
                if _canon(spk) in departed_chars and not sh.get("flashback"):
                    failures.append(f"Cảnh {sc_no} Shot {sh.get('shot_num', '?')}: nhân vật '{spk}' đã rời/chết từ Cảnh {departed_chars[_canon(spk)]} vẫn thoại.")

    return {
        "criterion": "character_consistency",
        "category": "objective",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Hồ sơ nhân vật nhất quán với các cảnh và lời thoại."],
        "needs_user_approval": False,
        "artistic_notes": [],
    }


def _evaluate_motivation(characters: list[dict[str, Any]], beats: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    artistic_notes: list[str] = []
    for c in characters:
        if not str(c.get("want") or "").strip():
            failures.append(f"Nhân vật '{c.get('name', '?')}' thiếu động cơ bên ngoài (want).")
        if not str(c.get("need") or "").strip():
            failures.append(f"Nhân vật '{c.get('name', '?')}' thiếu nhu cầu nội tâm (need).")
        if not str(c.get("ghost") or "").strip():
            failures.append(f"Nhân vật '{c.get('name', '?')}' thiếu vết thương quá khứ (ghost) lý giải động cơ.")
    if not beats.get("character_arc"):
        artistic_notes.append("Cân nhắc kiểm tra chiều sâu chuyển biến động cơ của nhân vật qua các điểm ngoặt.")
    else:
        artistic_notes.append("Độ thuyết phục tâm lý của động cơ nhân vật cần đạo diễn thẩm định cảm xúc.")

    return {
        "criterion": "motivation",
        "category": "hybrid",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Động cơ nhân vật (Ghost/Lie/Want/Need) đã khai báo đầy đủ; chiều sâu tâm lý chờ duyệt."],
        "needs_user_approval": True,
        "artistic_notes": artistic_notes,
    }


def _evaluate_conflict(script: dict[str, Any], scenes: list[dict[str, Any]], beats: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    concept = script.get("concept") or {}
    main_conflict = str(concept.get("main_conflict") or script.get("main_conflict") or "").strip()
    stakes = str(concept.get("stakes") or script.get("stakes") or "").strip()
    if not main_conflict and not beats.get("conflict_escalation"):
        failures.append("Thiếu xung đột trung tâm (main_conflict) hoặc đường leo thang xung đột.")
    if not stakes:
        failures.append("Thiếu hệ quả đánh đổi (stakes) khiến xung đột kém trọng lượng.")
    if len(scenes) >= 2:
        tensions = []
        for sc in scenes:
            sh_t = [int(sh.get("tension") or 0) for sh in (sc.get("shots") or []) if isinstance(sh, dict)]
            if sh_t:
                tensions.append(max(sh_t))
        if tensions and max(tensions) <= 1:
            failures.append("Mức độ căng thẳng kịch tính suốt phim quá thấp (tension <= 1 ở mọi cảnh).")

    return {
        "criterion": "conflict",
        "category": "hybrid",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Xung đột chính và stakes rõ ràng; độ kịch tính nghệ thuật chờ duyệt."],
        "needs_user_approval": True,
        "artistic_notes": ["Đánh giá sức nặng kịch tính và mức độ đồng cảm với xung đột thuộc thẩm quyền đạo diễn."],
    }


def _evaluate_pacing(
    script: dict[str, Any],
    scenes: list[dict[str, Any]],
    shots: list[dict[str, Any]],
    mode: str,
    duration_min: float,
) -> dict[str, Any]:
    failures: list[str] = []
    artistic_notes: list[str] = []
    acts = script.get("acts") or []

    # Enforce fix.txt rule: do NOT force 90-min 3-act padding onto a short film
    if mode == "short_film" and duration_min <= 5.0:
        if len(acts) >= 3:
            failures.append(
                f"Phim ngắn {duration_min} phút bị ép cấu trúc {len(acts)} hồi dài dòng như phim điện ảnh."
            )
        if len(scenes) > 10:
            failures.append(
                f"Phim ngắn {duration_min} phút có quá nhiều cảnh ({len(scenes)} cảnh) gây vụn nhịp."
            )
    elif mode == "feature_film" and len(acts) < 3:
        failures.append(f"Phim dài (feature_film) cần đủ cấu trúc 3 hồi, hiện chỉ có {len(acts)} hồi.")

    if shots:
        lint_res = story_lint({"address_table": [], "characters": script.get("characters") or []}, shots)
        for iss in lint_res.get("issues") or []:
            if iss.get("type") in ("dialogue_streak", "camera_monotony"):
                failures.append(str(iss.get("message") or iss["type"]))
            elif iss.get("type") in ("missing_reaction", "missing_establishing"):
                artistic_notes.append(str(iss.get("message") or iss["type"]))

    artistic_notes.append("Nhịp điệu cảm xúc và khoảng lặng giữa các cảnh cần đạo diễn duyệt trước quay.")
    return {
        "criterion": "pacing",
        "category": "hybrid",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Cấu trúc nhịp phim phù hợp pipeline_mode; nhịp nghệ thuật chờ duyệt."],
        "needs_user_approval": True,
        "artistic_notes": artistic_notes,
    }


def _evaluate_duration_match(
    script: dict[str, Any],
    scenes: list[dict[str, Any]],
    shots: list[dict[str, Any]],
    mode: str,
    duration_min: float,
) -> dict[str, Any]:
    failures: list[str] = []
    target_sec = max(15.0, float(duration_min or 1.0) * 60.0)

    shot_sum = sum(float(sh.get("intended_duration") or sh.get("duration_sec") or 0.0) for sh in shots)
    scene_sum = sum(float(sc.get("target_duration_sec") or 0.0) for sc in scenes)
    explicit_est = float(script.get("estimated_duration_sec") or 0.0)

    if mode == "short_film":
        measured_sec = shot_sum if shot_sum > 0 else (scene_sum if scene_sum > 0 else explicit_est)
    else:
        measured_sec = scene_sum if scene_sum > 0 else (explicit_est if explicit_est > 0 else shot_sum)

    if measured_sec <= 0:
        failures.append("Không xác định được tổng thời lượng dự kiến của kịch bản.")
    else:
        ratio = measured_sec / target_sec
        if ratio < 0.55 or ratio > 1.65:
            failures.append(
                f"Thời lượng kịch bản ({measured_sec:.1f}s) lệch chuẩn thời lượng mục tiêu ({target_sec:.1f}s, tỷ lệ {ratio:.2f}x)."
            )

    return {
        "criterion": "duration_match",
        "category": "objective",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or [f"Thời lượng dự kiến ({measured_sec:.1f}s) khớp khung mục tiêu ({target_sec:.1f}s)."],
        "needs_user_approval": False,
        "artistic_notes": [],
        "metrics": {"target_sec": round(target_sec, 2), "measured_sec": round(measured_sec, 2)},
    }


def _evaluate_internal_contradictions(script: dict[str, Any], scenes: list[dict[str, Any]]) -> dict[str, Any]:
    failures: list[str] = []
    if script.get("contradictions"):
        for c in script["contradictions"]:
            failures.append(f"Mâu thuẫn nội dung: {c}")

    destroyed_props: dict[str, int] = {}
    for sc in scenes:
        sc_no = int(sc.get("scene_num") or 1)
        if sc.get("contradiction"):
            failures.append(f"Cảnh {sc_no}: {sc['contradiction']}")
        for pid in sc.get("used_props") or []:
            pk = _canon(pid)
            if pk in destroyed_props:
                failures.append(f"Cảnh {sc_no}: đạo cụ '{pid}' đã bị phá hủy ở Cảnh {destroyed_props[pk]} nhưng lại được dùng nguyên vẹn.")
        for sh in sc.get("shots") or []:
            for pid in sh.get("prop_ids") or []:
                pk = _canon(pid)
                if pk in destroyed_props and not sc.get("flashback"):
                    failures.append(f"Cảnh {sc_no}: đạo cụ '{pid}' đã hỏng/mất ở Cảnh {destroyed_props[pk]} vẫn xuất hiện trong shot.")
        for dp in sc.get("destroyed_props") or []:
            destroyed_props[_canon(dp)] = sc_no

        # Contradictory simultaneous location check
        loc_by_char = sc.get("character_locations") or {}
        if isinstance(loc_by_char, dict):
            for ch_name, loc_val in loc_by_char.items():
                if isinstance(loc_val, (list, set)) and len(set(loc_val)) > 1:
                    failures.append(f"Cảnh {sc_no}: nhân vật '{ch_name}' xuất hiện đồng thời tại nhiều địa điểm {sorted(set(loc_val))}.")

    return {
        "criterion": "internal_contradictions",
        "category": "objective",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Không phát hiện mâu thuẫn trạng thái nhân vật, bối cảnh hoặc đạo cụ."],
        "needs_user_approval": False,
        "artistic_notes": [],
    }


def _evaluate_setup_payoff_balance(beats: dict[str, Any], max_scene: int) -> dict[str, Any]:
    failures: list[str] = []
    setups = beats.get("setup_payoff") or []
    foreshadows = beats.get("foreshadowing") or []

    if isinstance(setups, list):
        for idx, sp in enumerate(setups):
            if not isinstance(sp, dict):
                continue
            sid = str(sp.get("setup_id") or f"setup_{idx + 1}")
            s_sc = sp.get("setup_scene")
            p_sc = sp.get("payoff_scene")
            p_det = str(sp.get("payoff_detail") or "").strip()
            resolved = sp.get("resolved")

            if resolved is False or p_sc is None or not p_det:
                failures.append(f"Setup '{sid}' (Cảnh {s_sc}) chưa có payoff giải quyết (setup without payoff).")
            elif isinstance(s_sc, int) and isinstance(p_sc, int) and p_sc < s_sc:
                failures.append(f"Setup '{sid}': payoff ở Cảnh {p_sc} xảy ra trước setup ở Cảnh {s_sc}.")
            elif isinstance(p_sc, int) and max_scene > 0 and p_sc > max_scene:
                failures.append(f"Setup '{sid}': payoff chỉ định Cảnh {p_sc} vượt quá tổng số cảnh ({max_scene}).")

    if isinstance(foreshadows, list):
        for idx, fs in enumerate(foreshadows):
            if not isinstance(fs, dict):
                continue
            if fs.get("resolved") is False:
                failures.append(f"Foreshadowing '{fs.get('clue_id', idx + 1)}' chưa được hồi đáp.")

    return {
        "criterion": "setup_payoff_balance",
        "category": "objective",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Mọi chi tiết setup và foreshadowing đều có payoff tương ứng."],
        "needs_user_approval": False,
        "artistic_notes": [],
    }


def _evaluate_twist_logic(beats: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    artistic_notes: list[str] = []
    twists = beats.get("plot_twist") or []
    foreshadows = beats.get("foreshadowing") or []
    setups = beats.get("setup_payoff") or []

    clue_scenes: dict[str, int] = {}
    for fs in foreshadows if isinstance(foreshadows, list) else []:
        if isinstance(fs, dict) and fs.get("clue_id"):
            clue_scenes[str(fs["clue_id"])] = int(fs.get("scene_num") or 1)
    for sp in setups if isinstance(setups, list) else []:
        if isinstance(sp, dict) and sp.get("setup_id"):
            clue_scenes[str(sp["setup_id"])] = int(sp.get("setup_scene") or 1)

    if isinstance(twists, list):
        for idx, tw in enumerate(twists):
            if not isinstance(tw, dict):
                continue
            tid = str(tw.get("twist_id") or f"twist_{idx + 1}")
            tw_sc = int(tw.get("scene_num") or 1)
            basis = str(tw.get("logical_basis") or "").strip()
            refs = list(tw.get("foreshadowed_by") or [])
            if not basis:
                failures.append(f"Plot twist '{tid}' (Cảnh {tw_sc}) thiếu cơ sở logic (logical_basis).")
            if not refs and not any(sc < tw_sc for sc in clue_scenes.values()):
                failures.append(f"Plot twist '{tid}' (Cảnh {tw_sc}) thiếu manh mối cài cắm (foreshadowing) từ cảnh trước.")
            else:
                for ref_id in refs:
                    if ref_id in clue_scenes and clue_scenes[ref_id] > tw_sc:
                        failures.append(
                            f"Plot twist '{tid}' (Cảnh {tw_sc}) tham chiếu manh mối '{ref_id}' nằm ở cảnh sau ({clue_scenes[ref_id]})."
                        )
            artistic_notes.append(f"Mức độ bất ngờ và tác động cảm xúc của twist '{tid}' cần người dùng phê duyệt.")

    return {
        "criterion": "twist_logic",
        "category": "hybrid",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Cú twist có nền tảng logic và manh mối cài trước; sức nặng bất ngờ chờ duyệt."],
        "needs_user_approval": True,
        "artistic_notes": artistic_notes or ["Không có twist hoặc cần thẩm định độ tự nhiên của bước ngoặt."],
    }


def _evaluate_natural_dialogue(
    script: dict[str, Any],
    shots: list[dict[str, Any]],
) -> dict[str, Any]:
    address_table = script.get("address_table") or []
    characters = script.get("characters") or []
    language = str(script.get("language") or "vi")

    lint = lint_vietnamese_dialogue_naturalness(
        {"shots": shots},
        table=address_table,
        characters=characters,
        language=language,
    )
    failures: list[str] = []
    for v in lint["pronoun_violations"]:
        failures.append(str(v.get("message") or f"Sai xưng hô: {v}"))
    for s in lint["speech_overflows"]:
        failures.append(str(s.get("message") or f"Vượt ngân sách thoại: {s}"))
    for d in lint["diacritic_or_placeholder_issues"]:
        failures.append(str(d.get("message") or f"Thoại chưa tự nhiên: {d}"))

    artistic_notes = [str(r.get("message")) for r in lint["repetitive_lines"]]
    artistic_notes.append("Ngữ điệu tự nhiên, ẩn ý (subtext) và chất riêng từng nhân vật cần đạo diễn duyệt.")

    return {
        "criterion": "natural_vietnamese_dialogue",
        "category": "hybrid",
        "passed": len(failures) == 0,
        "findings": failures,
        "reasons": failures or ["Xưng hô tiếng Việt và ngân sách thoại đạt chuẩn; sắc thái thoại chờ duyệt."],
        "needs_user_approval": True,
        "artistic_notes": artistic_notes,
        "lint_details": lint,
    }


def evaluate_story_qc(
    script: dict[str, Any],
    *,
    db: DB | None = None,
    film_id: int | None = None,
) -> dict[str, Any]:
    """Run all 10 Story QC checks, strictly separating objective gates from subjective artistic review."""
    scenes = [sc for sc in (script.get("scenes") or []) if isinstance(sc, dict)]
    characters = [ch for ch in (script.get("characters") or []) if isinstance(ch, dict)]
    beats = script.get("beats") if isinstance(script.get("beats"), dict) else {}
    shots = _collect_script_shots(script)
    mode = str(script.get("pipeline_mode") or (script.get("concept") or {}).get("pipeline_mode") or "short_film").strip().lower()
    dur_min = float(script.get("duration_min") or (script.get("concept") or {}).get("duration_min") or 2.0)

    results: dict[str, dict[str, Any]] = {
        "causal_logic": _evaluate_causal_logic(script, scenes, beats),
        "character_consistency": _evaluate_character_consistency(characters, scenes, shots),
        "motivation": _evaluate_motivation(characters, beats),
        "conflict": _evaluate_conflict(script, scenes, beats),
        "pacing": _evaluate_pacing(script, scenes, shots, mode, dur_min),
        "duration_match": _evaluate_duration_match(script, scenes, shots, mode, dur_min),
        "internal_contradictions": _evaluate_internal_contradictions(script, scenes),
        "setup_payoff_balance": _evaluate_setup_payoff_balance(beats, len(scenes)),
        "twist_logic": _evaluate_twist_logic(beats),
        "natural_vietnamese_dialogue": _evaluate_natural_dialogue(script, shots),
    }

    objective_failures: list[dict[str, Any]] = []
    failure_reasons: list[str] = []
    subjective_observations: list[dict[str, Any]] = []

    for cname in STORY_QC_CRITERIA:
        item = results[cname]
        if not item["passed"]:
            for msg in item["findings"]:
                objective_failures.append({"criterion": cname, "reason": msg})
                failure_reasons.append(f"[{cname}] {msg}")
        if item["needs_user_approval"]:
            subjective_observations.append(
                {
                    "criterion": cname,
                    "notes": list(item.get("artistic_notes") or []),
                    "needs_user_approval": True,
                    "auto_approved": False,
                }
            )

    # Always include holistic artistic checks that NEVER auto-decide via a single AI score
    subjective_observations.append(
        {
            "criterion": "overall_artistic_vision",
            "notes": [
                "Cảm xúc chủ đề, chất giọng văn hóa và cao trào nghệ thuật đòi hỏi phê duyệt chủ quan của đạo diễn.",
            ],
            "needs_user_approval": True,
            "auto_approved": False,
        }
    )

    technical_passed = len(objective_failures) == 0
    # Artistic quality ALWAYS requires human review; never auto-approved or auto-decided by a single score
    verdict = "FAIL" if not technical_passed else "NEEDS_REVIEW"
    stage_outcome = evaluate_stage_outcome(
        technical_passed=technical_passed,
        requires_human_approval=True,
        has_warnings=False,
    )

    summary = (
        f"Story QC FAILED ({len(failure_reasons)} technical issue(s)): {failure_reasons[0]}"
        if not technical_passed
        else f"Story QC objective checks PASSED (10/10 criteria checked); {len(subjective_observations)} subjective artistic observation(s) require human approval."
    )

    report: dict[str, Any] = {
        "stage_name": "stage_02_script",
        "qc_domain": "story",
        "verdict": verdict,
        "stage_outcome": stage_outcome,
        "technical_passed": technical_passed,
        "objective_passed": technical_passed,
        "artistic_approved": False,
        "needs_user_approval": True,
        "requires_human_approval": True,
        "single_score_auto_decision": False,
        "score": None,
        "criteria": results,
        "objective_checks": {k: results[k] for k in STORY_QC_CRITERIA},
        "objective_failures": objective_failures,
        "failure_reasons": failure_reasons,
        "subjective_observations": subjective_observations,
        "unverified_checks": ["artistic_emotional_resonance (requires human review)"],
        "summary": summary,
    }

    target_film_id = film_id if film_id is not None else script.get("film_id")
    if db is not None and target_film_id is not None:
        fid = int(target_film_id)
        if db.get_film(fid) is None:
            raise KeyError(f"Film {fid} not found")
        qc_row = db.create_qc_report(
            fid,
            stage_name="stage_02_script",
            qc_domain="story",
            verdict=verdict,
            technical_passed=technical_passed,
            score=None,
            checks={
                "criteria": results,
                "subjective_observations": subjective_observations,
                "single_score_auto_decision": False,
                "needs_user_approval": True,
            },
            failure_reasons=failure_reasons,
            unverified_checks=report["unverified_checks"],
            summary=summary,
            is_selected=True,
        )
        report["qc_report_id"] = int(qc_row["id"])
        report["film_id"] = fid

        ver = db.get_active_film_version(fid)
        if ver is not None:
            db.update_film_version(int(ver["id"]), story_qc=report)

        _advance_stage_to_review_or_completed(
            db,
            fid,
            "stage_02_script",
            stage_outcome,
            reason=summary,
            metadata={"qc_report_id": int(qc_row["id"]), "technical_passed": technical_passed},
        )

    return report


def approve_story_qc(
    db: DB,
    film_id: int,
    *,
    actor: str = "director",
    reason: str = "Director approved script artistic quality",
) -> dict[str, Any]:
    """Human artistic sign-off for Stage 02 after objective technical checks pass."""
    human_actor = _assert_human_actor(actor, "approve_story_qc")
    fid = int(film_id)
    if db.get_film(fid) is None:
        raise KeyError(f"Film {fid} not found")

    reports = db.list_qc_reports(fid, stage_name="stage_02_script", qc_domain="story")
    if reports and not bool(reports[-1].get("technical_passed")):
        raise InvalidTransitionError(
            "Cannot approve Stage 02 script while the latest Story QC has objective technical failures."
        )

    db.ensure_film_stage_states(fid)
    cur = db.get_stage_state(fid, "stage_02_script")
    cur_status = str((cur or {}).get("status") or "NOT_STARTED").upper()
    if cur_status == "NOT_STARTED":
        db.transition_stage_state(fid, "stage_02_script", "IN_PROGRESS", actor="system", reason="Script review")
        cur_status = "IN_PROGRESS"
    if cur_status == "IN_PROGRESS":
        db.transition_stage_state(fid, "stage_02_script", "NEEDS_REVIEW", actor="system", reason="Awaiting artistic sign-off")

    stage_state = db.transition_stage_state(
        fid,
        "stage_02_script",
        "APPROVED",
        actor=human_actor,
        reason=reason,
    )
    return {"ok": True, "film_id": fid, "stage_state": stage_state, "actor": human_actor}


class ScriptDeveloper:
    """Stage 02 Script Development & Story QC facade."""

    def __init__(self, db: DB | None = None) -> None:
        self.db = db

    def build_character_bible(
        self,
        raw_characters: list[dict[str, Any]] | None = None,
        *,
        accent: str = "Nam",
        concept: dict[str, Any] | None = None,
        address_table: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        return build_character_bible(raw_characters, accent=accent, concept=concept, address_table=address_table)

    def develop(self, concept: dict[str, Any], *, film_id: int | None = None, **kwargs: Any) -> dict[str, Any]:
        return develop_script(concept, db=self.db, film_id=film_id, **kwargs)

    def evaluate_qc(self, script: dict[str, Any], *, film_id: int | None = None) -> dict[str, Any]:
        return evaluate_story_qc(script, db=self.db, film_id=film_id)

    def approve_qc(
        self,
        film_id: int,
        *,
        actor: str = "director",
        reason: str = "Director approved script artistic quality",
    ) -> dict[str, Any]:
        if self.db is None:
            raise StoryEngineError("ScriptDeveloper.approve_qc requires a DB instance.")
        return approve_story_qc(self.db, film_id, actor=actor, reason=reason)


# ---------------------------------------------------------------------------
# Stage 03 — Script Breakdown & Flexible Duration Allocator
# ---------------------------------------------------------------------------


def _extract_shot_lines(shot: dict[str, Any]) -> list[dict[str, Any]]:
    raw = shot.get("dialogue")
    if isinstance(raw, list) and raw:
        return [ln for ln in raw if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
    raw_lines = shot.get("lines")
    if isinstance(raw_lines, list) and raw_lines:
        return [ln for ln in raw_lines if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
    if isinstance(raw, str) and raw.strip():
        return [{"speaker": "", "to": "", "text": raw.strip()}]
    dlg_txt = str(shot.get("dialogue_text") or "").strip()
    if dlg_txt:
        return [{"speaker": "", "to": "", "text": dlg_txt}]
    return []


def _base_action_duration_sec(shot: dict[str, Any]) -> float:
    """Compute realistic visual beat duration (not hardcoded to 8s) for silent/action portions."""
    if shot.get("action_beat_sec") is not None:
        try:
            return max(1.0, float(shot["action_beat_sec"]))
        except (TypeError, ValueError):
            pass

    hint = _canon(f"{shot.get('beat_type', '')} {shot.get('shot_type', '')} {shot.get('framing', '')}")
    if "insert" in hint or "macro" in hint or "extreme_close" in hint or "detail" in hint:
        base = 2.3
    elif "reaction" in hint:
        base = 2.6
    elif "pov" in hint:
        base = 2.9
    elif "establish" in hint or "wide" in hint:
        base = 4.0
    elif "climax" in hint:
        base = 4.2
    elif "action" in hint or "chase" in hint:
        base = 4.5
    else:
        base = 3.2

    action_words = len(re.findall(r"[^\W_]+", str(shot.get("action") or ""), flags=re.UNICODE))
    if action_words > 24:
        base += 0.9
    elif action_words > 12:
        base += 0.4
    tension = int(shot.get("tension") or 3)
    if tension >= 5 and "insert" not in hint:
        base += 0.3
    return round(base, 2)


def allocate_shot_durations(
    shots: list[dict[str, Any]],
    model_max_sec: float = 8.0,
    model_min_sec: float = 2.0,
    *,
    words_per_sec: float = 2.5,
    speech_margin_sec: float = 0.8,
    postprod_buffer_ratio: float = 0.05,
    min_postprod_buffer_sec: float = 1.0,
) -> dict[str, Any]:
    """Dynamically allocate non-8s-forced durations per shot from dialogue syllables + action beat + model limits."""
    mn = max(0.5, float(model_min_sec))
    mx = max(mn, float(model_max_sec))
    wps = max(0.5, float(words_per_sec))
    margin = max(0.0, float(speech_margin_sec))

    allocated: list[dict[str, Any]] = []
    total_dialogue = 0.0
    total_action = 0.0
    total_transition = 0.0
    needs_split: list[int] = []

    prev_scene_key: Any = None
    for idx, raw_sh in enumerate(shots or []):
        sh = copy.deepcopy(raw_sh or {})
        lines = _extract_shot_lines(sh)
        speech_est = estimate_speech_duration_sec(
            lines,
            words_per_sec=wps,
            turn_pause_sec=0.25,
            safety_margin_sec=margin,
        )
        word_count = int(speech_est["word_count"])
        speech_sec = float(speech_est["speech_sec"])

        if word_count > 0:
            visual_pad = 0.4 if speech_est["line_count"] <= 1 else 0.6
            raw_dur = speech_sec + margin + visual_pad
        else:
            raw_dur = _base_action_duration_sec(sh)

        clamped = round(max(mn, min(mx, raw_dur)), 2)
        overflow = word_count > 0 and (speech_sec > max(0.2, clamped - margin) + 1e-6)
        if overflow:
            needs_split.append(int(sh.get("shot_order") or sh.get("shot_num") or (idx + 1)))

        shot_dialogue_sec = round(min(clamped, speech_sec), 2) if word_count > 0 else 0.0
        shot_action_sec = round(max(0.0, clamped - shot_dialogue_sec), 2)

        sh["intended_duration"] = clamped
        sh["duration_sec"] = clamped
        sh["dialogue_duration_sec"] = shot_dialogue_sec
        sh["action_duration_sec"] = shot_action_sec
        sh["speech_word_count"] = word_count
        sh["speech_overflow"] = overflow

        total_dialogue += shot_dialogue_sec
        total_action += shot_action_sec

        cur_scene_key = sh.get("scene_id") if sh.get("scene_id") is not None else sh.get("scene_num", 1)
        if idx > 0:
            trans = _canon(sh.get("transition") or "cut")
            if trans in ("white_flash", "glitch_cut", "dip_to_black", "dissolve", "crossfade", "fade"):
                total_transition += 0.5
            elif cur_scene_key != prev_scene_key:
                total_transition += 0.3
            else:
                total_transition += 0.1
        prev_scene_key = cur_scene_key

        allocated.append(sh)

    dialogue_duration = round(total_dialogue, 2)
    action_duration = round(total_action, 2)
    transition_duration = round(total_transition, 2)
    raw_shots_total = dialogue_duration + action_duration
    postprod_buffer = (
        round(max(float(min_postprod_buffer_sec), raw_shots_total * float(postprod_buffer_ratio)), 2)
        if allocated
        else 0.0
    )
    total_planned_duration = round(raw_shots_total + transition_duration + postprod_buffer, 2)

    totals = {
        "total_planned_duration": total_planned_duration,
        "dialogue_duration": dialogue_duration,
        "action_duration": action_duration,
        "transition_duration": transition_duration,
        "postprod_buffer": postprod_buffer,
        "shot_count": len(allocated),
    }

    return {
        "shots": allocated,
        "model_min_sec": mn,
        "model_max_sec": mx,
        "total_planned_duration": total_planned_duration,
        "dialogue_duration": dialogue_duration,
        "action_duration": action_duration,
        "transition_duration": transition_duration,
        "postprod_buffer": postprod_buffer,
        "timeline_totals": totals,
        "needs_split_shots": needs_split,
    }


def _sync_locations_and_props(
    db: DB,
    film_id: int,
    locations: list[dict[str, Any]],
    props: list[dict[str, Any]],
) -> tuple[dict[str, int], dict[str, int]]:
    existing_locs = {str(l.get("location_key") or ""): l for l in db.list_locations(film_id=film_id)}
    loc_id_map: dict[str, int] = {}
    for loc in locations:
        lkey = str(loc.get("location_key") or loc.get("id") or slugify_vi(loc.get("name", "loc"), "loc"))
        if lkey in existing_locs:
            row = db.update_location(
                int(existing_locs[lkey]["id"]),
                name=loc.get("name") or lkey,
                description=loc.get("description") or "",
            )
        else:
            row = db.create_location(
                loc.get("name") or lkey,
                film_id=film_id,
                location_key=lkey,
                description=loc.get("description") or "",
            )
        loc_id_map[lkey] = int(row["id"])

    existing_props = {str(p.get("prop_key") or ""): p for p in db.list_props(film_id=film_id)}
    prop_id_map: dict[str, int] = {}
    for pr in props:
        pkey = str(pr.get("prop_key") or pr.get("id") or slugify_vi(pr.get("name", "prop"), "prop"))
        if pkey in existing_props:
            row = db.update_prop(
                int(existing_props[pkey]["id"]),
                name=pr.get("name") or pkey,
                description=pr.get("description") or "",
            )
        else:
            row = db.create_prop(
                pr.get("name") or pkey,
                film_id=film_id,
                prop_key=pkey,
                description=pr.get("description") or "",
            )
        prop_id_map[pkey] = int(row["id"])

    return loc_id_map, prop_id_map


def _sync_hierarchy_to_db(
    db: DB,
    film_id: int,
    version_id: int | None,
    acts_data: list[dict[str, Any]],
    sequences_data: list[dict[str, Any]],
    scenes_data: list[dict[str, Any]],
    loc_db_map: dict[str, int],
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Persist Acts -> Sequences -> Scenes safely (idempotent on re-runs, honoring unique/FK constraints)."""
    # 1. Acts (UNIQUE (film_id, act_num))
    existing_acts = {int(a["act_num"]): a for a in db.list_acts(film_id)}
    new_act_nums = {int(a["act_num"]) for a in acts_data}
    for old_num, old_row in existing_acts.items():
        if old_num not in new_act_nums:
            db.delete_act(int(old_row["id"]))

    act_by_num: dict[int, dict[str, Any]] = {}
    for a in acts_data:
        anum = int(a["act_num"])
        payload = {
            "version_id": version_id,
            "act_num": anum,
            "title": str(a.get("title") or f"Hồi {anum}"),
            "summary": str(a.get("summary") or ""),
            "dramatic_goal": str(a.get("dramatic_goal") or ""),
            "turning_point": str(a.get("turning_point") or ""),
            "target_duration_sec": float(a.get("target_duration_sec") or 0.0),
        }
        if anum in existing_acts:
            row = db.update_act(int(existing_acts[anum]["id"]), **payload)
        else:
            row = db.create_act(film_id, **payload)
        act_by_num[anum] = row

    # 2. Sequences
    existing_seqs = {
        (int(sq.get("act_id") or 0), int(sq["sequence_num"])): sq
        for sq in db.list_sequences(film_id)
    }
    desired_seq_keys = {
        (int(act_by_num[int(sq.get("act_num") or 1)]["id"]) if int(sq.get("act_num") or 1) in act_by_num else 0, int(sq["sequence_num"]))
        for sq in sequences_data
    }
    for old_key, old_srow in existing_seqs.items():
        if old_key not in desired_seq_keys:
            db.delete_sequence(int(old_srow["id"]))

    seq_by_num: dict[int, dict[str, Any]] = {}
    for sq in sequences_data:
        snum = int(sq["sequence_num"])
        parent_act = act_by_num.get(int(sq.get("act_num") or 1))
        act_id_val = int(parent_act["id"]) if parent_act else None
        payload = {
            "act_id": act_id_val,
            "sequence_num": snum,
            "title": str(sq.get("title") or f"Chuỗi {snum}"),
            "summary": str(sq.get("summary") or ""),
            "pacing_note": str(sq.get("pacing_note") or ""),
            "target_duration_sec": float(sq.get("target_duration_sec") or 0.0),
        }
        seq_key = (act_id_val or 0, snum)
        if seq_key in existing_seqs:
            row = db.update_sequence(int(existing_seqs[seq_key]["id"]), **payload)
        else:
            row = db.create_sequence(film_id, **payload)
        seq_by_num[snum] = row

    # 3. Scenes (UNIQUE (film_id, scene_num), FK location_id -> locations(id))
    existing_scenes = {int(sc["scene_num"]): sc for sc in db.list_scenes(film_id)}
    new_scene_nums = {int(sc["scene_num"]) for sc in scenes_data}
    for old_scnum, old_scrow in existing_scenes.items():
        if old_scnum not in new_scene_nums:
            db.delete_scene(int(old_scrow["id"]))

    scene_by_num: dict[int, dict[str, Any]] = {}
    for sc in scenes_data:
        sc_num = int(sc["scene_num"])
        parent_act = act_by_num.get(int(sc.get("act_num") or 1))
        parent_seq = seq_by_num.get(int(sc.get("sequence_num") or 1))
        loc_key = str(sc.get("location_id") or "")
        loc_db_id = loc_db_map.get(loc_key)
        row = db.upsert_scene(
            film_id,
            sc_num,
            act_id=int(parent_act["id"]) if parent_act else None,
            sequence_id=int(parent_seq["id"]) if parent_seq else None,
            location_id=loc_db_id,
            location_key=loc_key,
            location_name=str(sc.get("location_name") or ""),
            title=str(sc.get("title") or f"Cảnh {sc_num}"),
            time_of_day=str(sc.get("time_of_day") or ""),
            lighting_mood=str(sc.get("lighting_mood") or ""),
            color_palette=str(sc.get("color_palette") or ""),
            summary=str(sc.get("summary") or ""),
            emotional_arc=str(sc.get("emotional_arc") or ""),
            target_duration_sec=float(sc.get("target_duration_sec") or 0.0),
            continuity_notes=str(sc.get("continuity_notes") or ""),
        )
        scene_by_num[sc_num] = row

    return act_by_num, seq_by_num, scene_by_num


def breakdown_script(
    script: dict[str, Any],
    *,
    model_max_sec: float = 8.0,
    model_min_sec: float = 2.0,
    db: DB | None = None,
    film_id: int | None = None,
    require_concept_lock: bool = False,
) -> dict[str, Any]:
    """Break a Stage 02 Script into Film -> Acts -> Sequences -> Scenes -> Shots with all 19 V3 shot fields."""
    target_film_id = film_id if film_id is not None else script.get("film_id")
    if require_concept_lock:
        if db is not None and target_film_id is not None:
            require_concept_locked(db, int(target_film_id))
        else:
            require_concept_locked(script.get("concept") or {})

    mode = str(script.get("pipeline_mode") or "short_film").strip().lower()
    characters = [c for c in (script.get("characters") or []) if isinstance(c, dict)]
    locations = [l for l in (script.get("locations") or []) if isinstance(l, dict)]
    props = [p for p in (script.get("props") or []) if isinstance(p, dict)]
    address_table = list(script.get("address_table") or [])

    char_id_by_name = {}
    for c in characters:
        cid = str(c.get("character_id") or c.get("id") or slugify_vi(c.get("name", "char"), "char"))
        char_id_by_name[_canon(c.get("name"))] = cid
        char_id_by_name[_canon(cid)] = cid

    raw_scenes = [copy.deepcopy(sc) for sc in (script.get("scenes") or []) if isinstance(sc, dict)]
    if not raw_scenes:
        raise ValueError("Cannot break down script with empty scenes list.")

    raw_acts = [copy.deepcopy(a) for a in (script.get("acts") or []) if isinstance(a, dict)]
    if not raw_acts:
        raw_acts = [
            {
                "act_num": 1,
                "title": "Hồi chính" if mode != "short_film" else "Cấu trúc rút gọn Phim Ngắn",
                "summary": script.get("logline") or "",
                "dramatic_goal": (script.get("concept") or {}).get("main_conflict") or "",
                "turning_point": "",
                "target_duration_sec": float(script.get("target_duration_sec") or 120.0),
            }
        ]

    raw_seqs = [copy.deepcopy(sq) for sq in (script.get("sequences") or []) if isinstance(sq, dict)]
    if not raw_seqs:
        # Ensure Film -> Acts -> Sequences -> Scenes -> Shots hierarchy links cleanly
        raw_seqs = [
            {
                "sequence_num": 1,
                "act_num": int(raw_acts[0].get("act_num") or 1),
                "title": "Chuỗi cảnh chính",
                "summary": script.get("logline") or "",
                "pacing_note": "Adaptive pacing",
                "target_duration_sec": float(script.get("target_duration_sec") or 120.0),
            }
        ]

    # Build shot drafts across scenes before flexible duration allocation
    draft_shots: list[dict[str, Any]] = []
    global_order = 0
    for sc_idx, sc in enumerate(raw_scenes):
        sc_no = int(sc.get("scene_num") or (sc_idx + 1))
        sc["scene_num"] = sc_no
        sc.setdefault("act_num", int(raw_acts[min(sc_idx, len(raw_acts) - 1)].get("act_num") or 1))
        sc.setdefault("sequence_num", int(raw_seqs[min(sc_idx, len(raw_seqs) - 1)].get("sequence_num") or 1))

        loc_id = str(sc.get("location_id") or (locations[sc_idx % len(locations)]["id"] if locations else "loc_1"))
        sc["location_id"] = loc_id
        sides = sc.get("sides") or scene_sides(sc, characters)
        sc["sides"] = sides

        sc_shots = list(sc.get("shots") or [])
        if not sc_shots:
            sc_shots = [
                {
                    "beat_type": "establishing",
                    "action": f"Toàn cảnh {sc.get('location_name', 'bối cảnh')}, {sc.get('summary', '')}",
                    "characters": sc.get("characters") or [c["name"] for c in characters[:2]],
                    "lines": [],
                },
                {
                    "beat_type": "reaction",
                    "action": "Ánh mắt phản ứng lắng đọng.",
                    "characters": sc.get("characters") or [c["name"] for c in characters[:2]],
                    "lines": [],
                },
            ]

        total_in_sc = len(sc_shots)
        for sh_idx, raw_sh in enumerate(sc_shots):
            global_order += 1
            sh = copy.deepcopy(raw_sh)
            beat = str(sh.get("beat_type") or ("establishing" if sh_idx == 0 else "dialogue"))
            tension = int(sh.get("tension") or (4 if sh_idx == total_in_sc - 1 else 3))
            lines = _extract_shot_lines(sh)
            sc_ctx = f"{sc.get('location_name', '')} {sc.get('summary', '')} {sh.get('action', '')}"
            cam_specs = suggest_shot_camera_specs(
                beat,
                shot_index=sh_idx,
                total_shots=total_in_sc,
                tension=tension,
                emotion=str(sh.get("emotional_beat") or sh.get("emotion") or ""),
                scene_context=sc_ctx,
                has_dialogue=bool(lines),
                cinematography_style=str((script.get("concept") or {}).get("cinematography_style") or "prestige_drama"),
            )

            sh_chars = list(sh.get("characters") or sc.get("characters") or [c["name"] for c in characters[:2]])
            sh_char_ids = list(
                sh.get("character_ids")
                or [char_id_by_name.get(_canon(ch), slugify_vi(str(ch), "char")) for ch in sh_chars]
            )
            sh_prop_ids = [str(pid) for pid in (sh.get("prop_ids") or [])]

            sh_sides = sh.get("sides") or sides
            frame_meta = framing_for_shot(
                {**sh, "lines": lines, "beat_type": beat, "sides": sh_sides},
                shot_index_in_scene=sh_idx,
                total_shots_in_scene=total_in_sc,
                sides=sh_sides,
            )

            lighting = str(sh.get("lighting") or sc.get("lighting_mood") or "Natural cinematic three-point lighting")
            palette = str(sh.get("color_palette") or sc.get("color_palette") or "Warm skin natural, balanced cool shadows")
            ambience = f"Room tone / environment ambience at {sc.get('location_name') or loc_id}"
            sound_reqs = sh.get("sound_requirements") or {
                "dialogue_clean": bool(lines),
                "ambience": ambience,
                "foley": list(sh.get("sfx_cues") or ["subtle footsteps", "cloth rustle"]),
                "music_cue": "underscore_tense" if tension >= 4 else "underscore_subtle",
            }
            cont_reqs = sh.get("continuity_requirements") or {
                "axis_sides": copy.deepcopy(sh_sides),
                "time_of_day": sc.get("time_of_day") or "",
                "lighting_variant": lighting,
                "active_props": sh_prop_ids,
                "character_state_lock": True,
            }

            shot_v3: dict[str, Any] = {
                "shot_id": str(sh.get("shot_id") or f"shot_{global_order:03d}"),
                "scene_id": f"scene_{sc_no:02d}",
                "shot_order": global_order,
                "intended_duration": float(sh.get("intended_duration") or sh.get("duration_sec") or 0.0),
                "shot_type": str(sh.get("shot_type") or cam_specs["shot_type"]),
                "camera_level": str(sh.get("camera_level") or cam_specs["camera_level"]),
                "camera_angle": str(sh.get("camera_angle") or cam_specs["camera_angle"]),
                "lens": str(sh.get("lens") or cam_specs["lens"]),
                "camera_movement": str(sh.get("camera_movement") or sh.get("camera") or cam_specs["camera_movement"]),
                "movement_id": str(sh.get("movement_id") or cam_specs.get("movement_id") or ""),
                "geometric_affordance": str(sh.get("geometric_affordance") or cam_specs.get("geometric_affordance") or ""),
                "character_ids": sh_char_ids,
                "prop_ids": sh_prop_ids,
                "location_id": str(sh.get("location_id") or loc_id),
                "action": str(sh.get("action") or "Nhân vật phản ứng tự nhiên trong bối cảnh."),
                "dialogue": lines,
                "emotional_beat": str(sh.get("emotional_beat") or sh.get("emotion") or sc.get("emotional_arc") or beat),
                "lighting": lighting,
                "color_palette": palette,
                "sound_requirements": sound_reqs,
                "continuity_requirements": cont_reqs,
                # Legacy shots table compatibility fields
                "idx": global_order - 1,
                "shot_num": global_order,
                "scene_num": sc_no,
                "scene_title": str(sc.get("title") or f"Cảnh {sc_no}"),
                "location": str(sc.get("location_name") or loc_id),
                "location_name": str(sc.get("location_name") or loc_id),
                "time_of_day": str(sc.get("time_of_day") or ""),
                "beat_type": frame_meta["beat_type"],
                "framing": str(sh.get("framing") or frame_meta["shot_size"]),
                "emotion": str(sh.get("emotional_beat") or sh.get("emotion") or frame_meta["beat_type"]),
                "characters": sh_chars,
                "sides": copy.deepcopy(sh_sides),
                "lines": lines,
                "tension": tension,
                "transition": str(sh.get("transition") or "cut"),
            }
            draft_shots.append(shot_v3)

    # Guarantee camera movement variety via dramaturgy.assign_cameras
    for sh in draft_shots:
        sh["camera"] = sh["camera_movement"]
    draft_shots = assign_cameras(draft_shots, max_consecutive=3)
    for sh in draft_shots:
        sh["camera_movement"] = sh["camera"]

    # Flexible duration allocation (NEVER forces all shots to 8s)
    alloc = allocate_shot_durations(draft_shots, model_max_sec=model_max_sec, model_min_sec=model_min_sec)
    allocated_shots = alloc["shots"]

    # Build Flow prompts & dialogue_text + Cold Open hook marker
    bible_for_prompts = {
        "visual_style": script.get("visual_style") or "Cinematic realistic 35mm film",
        "aspect_ratio": (script.get("concept") or {}).get("aspect_ratio") or "16:9",
        "accent": script.get("accent") or "Nam",
        "characters": characters,
        "locations": locations,
        "props": props,
        "address_table": address_table,
        "scenes": raw_scenes,
    }
    scenes_by_num = {int(s["scene_num"]): s for s in raw_scenes}
    hook_pick = pick_cold_open_shot(allocated_shots)
    hook_num = int(hook_pick["shot_num"]) if hook_pick else None

    for sh in allocated_shots:
        sc_obj = scenes_by_num.get(int(sh["scene_num"]))
        sh["frame_prompt"] = build_flow_frame_prompt(sh, bible_for_prompts, sc_obj)
        vp = build_flow_veo_clip_prompt(sh, bible_for_prompts, sc_obj)
        sh["veo_prompt"] = vp
        sh["clip_prompt"] = vp
        sh["dialogue_text"] = " / ".join(
            f"{ln.get('speaker', '')}: {ln.get('text', '')}" for ln in (sh.get("dialogue") or []) if ln.get("text")
        )
        sh["is_hook"] = bool(hook_num is not None and int(sh["shot_num"]) == hook_num)

    # Update scene planned durations from allocated shots if short_film or missing
    shots_by_scene: dict[int, list[dict[str, Any]]] = {}
    for sh in allocated_shots:
        shots_by_scene.setdefault(int(sh["scene_num"]), []).append(sh)
    for sc in raw_scenes:
        sc_shs = shots_by_scene.get(int(sc["scene_num"]), [])
        sc["planned_shot_duration_sec"] = round(sum(float(s["intended_duration"]) for s in sc_shs), 2)
        sc["shots"] = sc_shs

    persisted_acts = raw_acts
    persisted_seqs = raw_seqs
    persisted_scenes = raw_scenes

    if db is not None and target_film_id is not None:
        fid = int(target_film_id)
        if db.get_film(fid) is None:
            raise KeyError(f"Film {fid} not found")

        synced_chars = _sync_characters_to_db(db, fid, characters)
        loc_db_map, prop_db_map = _sync_locations_and_props(db, fid, locations, props)
        ver = db.get_active_film_version(fid)
        ver_id = int(ver["id"]) if ver else None

        act_rows, seq_rows, scene_rows = _sync_hierarchy_to_db(
            db, fid, ver_id, raw_acts, raw_seqs, raw_scenes, loc_db_map
        )

        # Link scene DB IDs into shots before saving legacy+V3 shots
        for sh in allocated_shots:
            sc_row = scene_rows.get(int(sh["scene_num"]))
            if sc_row is not None:
                sh["scene_id"] = int(sc_row["id"])
                sh["scene_key"] = f"scene_{int(sh['scene_num']):02d}"
            loc_db_id = loc_db_map.get(str(sh["location_id"]))
            if loc_db_id is not None:
                sh["location_db_id"] = loc_db_id

        saved_shots = db.upsert_shots(fid, allocated_shots)
        allocated_shots = saved_shots
        persisted_acts = list(act_rows.values())
        persisted_seqs = list(seq_rows.values())
        persisted_scenes = list(scene_rows.values())

        # Wire dependency DAG edges
        char_db_by_key = {str(c.get("character_id") or c.get("char_key") or ""): c.get("db_id") for c in synced_chars}
        for sh in allocated_shots:
            sh_id = str(sh["id"])
            if sh.get("scene_id") is not None:
                add_dependency(db, fid, "scene", str(sh["scene_id"]), "shot", sh_id, relation="contains")
            for ckey in sh.get("character_ids") or []:
                cdb = char_db_by_key.get(str(ckey))
                if cdb is not None:
                    add_dependency(db, fid, "character", str(cdb), "shot", sh_id, relation="appears_in")
            for pkey in sh.get("prop_ids") or []:
                pdb = prop_db_map.get(str(pkey))
                if pdb is not None:
                    add_dependency(db, fid, "prop", str(pdb), "shot", sh_id, relation="used_in")

        has_overflow = len(alloc["needs_split_shots"]) > 0
        stage_outcome = evaluate_stage_outcome(
            technical_passed=True,
            requires_human_approval=has_overflow,
            has_warnings=has_overflow,
        )
        _advance_stage_to_review_or_completed(
            db,
            fid,
            "stage_03_breakdown",
            stage_outcome,
            reason="Script breakdown persisted (Film -> Acts -> Sequences -> Scenes -> Shots)",
            metadata={
                "act_count": len(persisted_acts),
                "sequence_count": len(persisted_seqs),
                "scene_count": len(persisted_scenes),
                "shot_count": len(allocated_shots),
                "timeline_totals": alloc["timeline_totals"],
            },
        )

    return {
        "film_id": int(target_film_id) if target_film_id is not None else None,
        "pipeline_mode": mode,
        "acts": persisted_acts,
        "sequences": persisted_seqs,
        "scenes": persisted_scenes,
        "shots": allocated_shots,
        "model_min_sec": alloc["model_min_sec"],
        "model_max_sec": alloc["model_max_sec"],
        "total_planned_duration": alloc["total_planned_duration"],
        "dialogue_duration": alloc["dialogue_duration"],
        "action_duration": alloc["action_duration"],
        "transition_duration": alloc["transition_duration"],
        "postprod_buffer": alloc["postprod_buffer"],
        "timeline_totals": alloc["timeline_totals"],
        "needs_split_shots": alloc["needs_split_shots"],
    }


def approve_breakdown(
    db: DB,
    film_id: int,
    *,
    actor: str = "director",
    reason: str = "Director approved script breakdown",
) -> dict[str, Any]:
    """Human sign-off for Stage 03 Script Breakdown."""
    human_actor = _assert_human_actor(actor, "approve_breakdown")
    fid = int(film_id)
    if db.get_film(fid) is None:
        raise KeyError(f"Film {fid} not found")
    stage_state = db.transition_stage_state(
        fid,
        "stage_03_breakdown",
        "APPROVED",
        actor=human_actor,
        reason=reason,
    )
    return {"ok": True, "film_id": fid, "stage_state": stage_state, "actor": human_actor}


class ScriptBreakdownEngine:
    """Stage 03 Script Breakdown & Flexible Duration Allocator facade."""

    def __init__(self, db: DB | None = None) -> None:
        self.db = db

    def allocate_durations(
        self,
        shots: list[dict[str, Any]],
        model_max_sec: float = 8.0,
        model_min_sec: float = 2.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return allocate_shot_durations(shots, model_max_sec=model_max_sec, model_min_sec=model_min_sec, **kwargs)

    def breakdown(
        self,
        script: dict[str, Any],
        *,
        film_id: int | None = None,
        model_max_sec: float = 8.0,
        model_min_sec: float = 2.0,
        require_concept_lock: bool = False,
    ) -> dict[str, Any]:
        return breakdown_script(
            script,
            model_max_sec=model_max_sec,
            model_min_sec=model_min_sec,
            db=self.db,
            film_id=film_id,
            require_concept_lock=require_concept_lock,
        )

    def approve(
        self,
        film_id: int,
        *,
        actor: str = "director",
        reason: str = "Director approved script breakdown",
    ) -> dict[str, Any]:
        if self.db is None:
            raise StoryEngineError("ScriptBreakdownEngine.approve requires a DB instance.")
        return approve_breakdown(self.db, film_id, actor=actor, reason=reason)
