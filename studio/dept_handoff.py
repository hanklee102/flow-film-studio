"""Wave 6B — 4-Department / 14-Employee Handoff, Single-Writer Guard, SoundBlueprint, Batch Checkpoint & Rework Router.

Provides hard programmatic enforcement for the 4-Department studio architecture (5 + 2 + 4 + 3 = 14 staff):
1. Canonical 4-Department / 14-Employee Pure-Gemini Roster (`DEPARTMENT_SPECS`, `EMPLOYEE_ROSTER`)
   with `check_single_writer_permission()` preventing cross-employee file overwrites, Selective Blender
   Previz Wave 1C (`1.5 previz-artist`), and split Dept 4 QA (`4.1 visual-qa` + `4.2 audio-blackbox-qa`
   + `4.3 studio-monitor`) with `LEGACY_EMPLOYEE_ALIASES` backwards compatibility.
2. `SoundBlueprint` dataclass connecting Dept 1 (`1.4 sound-architect`) directly to Dept 3
   (`3.1 audio-engineer` & `3.4 di-colorist`) with zero context loss.
3. Cryptographically chained `DepartmentHandoffManifest` (`d1 -> d2 -> d3 -> d4`) storing
   file SHA-256 digests and enforcing human-only Executive Producer approval gates
   (`is_automated_actor()`).
4. Room 2 `BatchCheckpoint` (`03_raw_clips/batch_checkpoint.json`) with per-shot MD5 tracking
   and hard credit-budget circuit breaker (`CreditBudgetExceededError`).
5. Automated `ReworkTicket` router (`06_qa_reports/rework_tickets.json`) mapping QA defects
   to the exact owner (`d1` script/art/3D previz geometry rescue vs `d2` regen vs `d3` surgical
   repair/audio/edit/DI) with a hard `max_rework_rounds = 2` cap escalating to the human Executive Producer.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Mapping, Sequence

from .blackbox_audit import is_automated_actor

__all__ = [
    "DEPARTMENT_ORDER",
    "DEPARTMENT_SPECS",
    "EMPLOYEE_ROSTER",
    "LEGACY_EMPLOYEE_ALIASES",
    "DEFAULT_MAX_REWORK_ROUNDS",
    "HandoffIntegrityError",
    "SingleWriterViolationError",
    "CreditBudgetExceededError",
    "SoundBlueprint",
    "ReworkTicket",
    "resolve_employee_id",
    "get_employee_spec",
    "check_single_writer_permission",
    "build_worker_brief",
    "build_sound_blueprint",
    "save_sound_blueprint",
    "load_sound_blueprint",
    "sound_blueprint_to_mix_kwargs",
    "sound_blueprint_to_postprod_kwargs",
    "sign_department_handoff",
    "approve_ep_gate",
    "verify_department_handoff",
    "load_handoff_manifest",
    "save_batch_checkpoint",
    "load_batch_checkpoint",
    "record_batch_shot_progress",
    "get_pending_shots_for_resume",
    "route_defect_to_owner",
    "create_rework_ticket",
    "load_rework_tickets",
    "resolve_rework_ticket",
    "STORYBOARD_QA_REL",
    "compute_storyboard_frames_digest",
    "compute_previz_manifest_digest",
    "save_storyboard_qa_report",
    "verify_storyboard_qa_report",
]

DEPARTMENT_ORDER: tuple[str, ...] = ("d1", "d2", "d3", "d4")
DEFAULT_MAX_REWORK_ROUNDS: int = 2
HANDOFF_FILENAME = "department_handoff.json"
SOUND_BLUEPRINT_FILENAME = "sound_blueprint.json"
BATCH_CHECKPOINT_REL = Path("03_raw_clips") / "batch_checkpoint.json"
REWORK_TICKETS_REL = Path("06_qa_reports") / "rework_tickets.json"
STORYBOARD_QA_REL = Path("06_qa_reports") / "gate2_storyboard_qa.json"


class HandoffIntegrityError(RuntimeError):
    """Raised when a department handoff chain, file SHA-256, or EP approval gate fails."""


class SingleWriterViolationError(PermissionError):
    """Raised when an employee attempts to write outside their exclusive Single-Writer scope."""


class CreditBudgetExceededError(RuntimeError):
    """Raised when Room 2 generation attempts to exceed the project's configured credit cap."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_json(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _atomic_write_json(path: Path, data: Mapping[str, Any] | list[Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, indent=2, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
        os.replace(str(tmp_path), str(path))
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def _norm_rel(path_str: str) -> str:
    cleaned = str(path_str or "").replace("\\", "/").strip()
    while "//" in cleaned:
        cleaned = cleaned.replace("//", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


DEPARTMENT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "d1",
        "code": "01",
        "name": "TIỀN KỲ & SÁNG TẠO",
        "short_name": "Tiền Kỳ",
        "badge": "1A → 1B → 1C • 0 CREDIT",
        "execution_mode": "swarm_two_wave",
        "accent": "#10B981",
        "required_ep_gate_after": "concept_approved",
    },
    {
        "id": "d2",
        "code": "02",
        "name": "TRƯỜNG QUAY AI",
        "short_name": "Trường Quay",
        "badge": "4-ACCOUNT POOL • MUSE/FLOW",
        "execution_mode": "sequential_batches",
        "accent": "#F59E0B",
        "required_ep_gate_after": "storyboard_approved",
    },
    {
        "id": "d3",
        "code": "03",
        "name": "HẬU KỲ, VÁ LỖI & 35mm DI",
        "short_name": "Hậu Kỳ DI",
        "badge": "RTX 3050 + COLAB",
        "execution_mode": "sequential_gpu",
        "accent": "#14B8A6",
        "required_ep_gate_after": None,
    },
    {
        "id": "d4",
        "code": "04",
        "name": "KIỂM ĐỊNH ĐỘC LẬP QA",
        "short_name": "Kiểm Định QA",
        "badge": "READ-ONLY • HỘP ĐEN",
        "execution_mode": "independent_readonly",
        "accent": "#34D399",
        "required_ep_gate_after": "release_approved",
    },
)


EMPLOYEE_ROSTER: tuple[dict[str, Any], ...] = (
    # ---- PHÒNG 1: TIỀN KỲ & SÁNG TẠO (5 NV — Nhịp 1A: 1.1 -> Nhịp 1B: 1.2 + 1.3 + 1.4 -> Nhịp 1C chọn lọc: 1.5) ----
    {
        "id": "screenwriter",
        "code": "1.1",
        "short": "Biên kịch",
        "role": "Biên kịch trưởng",
        "room": "d1",
        "wave": "1A",
        "model": "gemini-4-neon-xhigh",
        "model_short": "Neon XHigh",
        "shirt": "#059669",
        "hair": "#1E293B",
        "skin": "#F5D0B5",
        "acc": "glasses",
        "desk_type": "standard",
        "default_task": "Khóa kịch bản 3 hồi, subtext & ProductionContract số nguyên",
        "skills": ["AGENTS.md", "flow-muse-film-production"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_screenwriter.md"],
        "write_patterns": [
            "production_contract.json",
            "story_bible_*.md",
            "screenplay_*.md",
            "concept_*.md",
            "concept_*.json",
        ],
        "artifact_probes": ["production_contract.json", "screenplay_*.md", "story_bible_*.md"],
    },
    {
        "id": "director-dp",
        "code": "1.2",
        "short": "Đạo diễn DP",
        "role": "Đạo diễn & DP Hình ảnh",
        "room": "d1",
        "wave": "1B",
        "model": "gemini-4-neon-xhigh",
        "model_short": "Neon XHigh",
        "shirt": "#0D9488",
        "hair": "#0F172A",
        "skin": "#F1C5A3",
        "acc": "cap",
        "desk_type": "standard",
        "default_task": "74 góc/chuyển động máy • 13 hồ sơ cảm xúc (66 sắc thái) • 4 phong cách + Steven Katz (A/I/L, Pos 1–10, Static-First, Push/Zoom ≤20%) + FACS 2D + prompt <300 từ",
        "skills": ["AGENTS.md", "flow-muse-film-production"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_director_dp_74moves.md"],
        "write_patterns": [
            "cinematography_plan.json",
            "cinematography_plan_v4.json",
            "compiled_prompts.json",
            "speaker_isolation_plan.json",
        ],
        "artifact_probes": ["cinematography_plan.json", "cinematography_plan_v4.json", "compiled_prompts.json"],
    },
    {
        "id": "art-designer",
        "code": "1.3",
        "short": "Mỹ thuật",
        "role": "Thiết kế Mỹ thuật & Storyboard t=0",
        "room": "d1",
        "wave": "1B",
        "model": "gemini-4-neon-high",
        "model_short": "Neon High",
        "shirt": "#10B981",
        "hair": "#7C2D12",
        "skin": "#FADAC1",
        "acc": "beret",
        "desk_type": "standard",
        "default_task": "Tách 2 ref 180° + khóa phục trang + Storyboard 3-Layer t=0",
        "skills": ["AGENTS.md", "flow-muse-film-production"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_art_designer_3layer.md"],
        "write_patterns": [
            "reference_specs.json",
            "storyboard_specs.json",
            "06_preprod_exports/*",
        ],
        "artifact_probes": ["reference_specs.json", "storyboard_specs.json", "06_preprod_exports/*"],
    },
    {
        "id": "sound-architect",
        "code": "1.4",
        "short": "Nhạc & Foley",
        "role": "Kiến trúc Âm nhạc & Foley Tiền kỳ",
        "room": "d1",
        "wave": "1B",
        "model": "gemini-4-neon-xhigh",
        "model_short": "Neon XHigh",
        "shirt": "#D97706",
        "hair": "#1E293B",
        "skin": "#ECC0A0",
        "acc": "headphones",
        "desk_type": "standard",
        "default_task": "Bản đồ nhạc đa hồi + silence_pockets -48dB + sound_blueprint.json",
        "skills": ["AGENTS.md", "flow-muse-film-production"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_sound_architect.md"],
        "write_patterns": [SOUND_BLUEPRINT_FILENAME],
        "artifact_probes": [SOUND_BLUEPRINT_FILENAME],
    },
    {
        "id": "previz-artist",
        "code": "1.5",
        "short": "3D Previz",
        "role": "Kỹ sư Dựng Hình 3D Previz & Khóa Perspective Blender",
        "room": "d1",
        "wave": "1C",
        "model": "gemini-4-neon-high",
        "model_short": "Neon High",
        "shirt": "#0EA5E9",
        "hair": "#0F172A",
        "skin": "#F2C9A8",
        "acc": "visor",
        "desk_type": "previz",
        "default_task": "Nhịp 1C chọn lọc (0 credit): Dựng Greybox Blender 4.2 khóa góc máy, perspective kiến trúc/đường phố & cứu lỗi hình học cho shot cần thiết",
        "skills": ["AGENTS.md", "flow-muse-film-production"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_previz_artist_blender.md"],
        "write_patterns": ["00_previz/*"],
        "artifact_probes": [
            "00_previz/previz_manifest.json",
            "00_previz/previz_contact_sheet.png",
            "00_previz/stills/*",
        ],
    },
    # ---- PHÒNG 2: TRƯỜNG QUAY AI (2 NV — 4-Account Playwright Pool MultiAccountMusePool) ----
    {
        "id": "set-producer",
        "code": "2.1",
        "short": "1st AD",
        "role": "Trợ lý Đạo diễn Trường quay (1st AD)",
        "room": "d2",
        "wave": "2",
        "model": "gemini-4-neon-high",
        "model_short": "Neon High",
        "shirt": "#B45309",
        "hair": "#334155",
        "skin": "#F3CAA8",
        "acc": "mic",
        "desk_type": "standard",
        "default_task": "Preflight 5 trụ cột, chia lô 3–5 shot, Pairwise Raccord & kiểm MD5",
        "skills": ["AGENTS.md", "flow-muse-film-production"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_set_producer.md"],
        "write_patterns": [
            "browser_sandbox/references/*",
            "00_references/ref_manifest.json",
            "00_references/_contact_sheets/*",
            "01_storyboard/index.html",
            "01_storyboard/raccord_manifest.json",
            "01_storyboard/contact_sheets/*",
            "01_storyboard/raccord_strips/*",
            "03_raw_clips/batch_checkpoint.json",
            "03_raw_clips/contact_strips/*",
            "03_raw_clips/_downloads/*",
            "03_raw_clips/_backup/*",
            "department_handoff.json",
            "muse_generation_manifest.json",
            "artifact_registry.json",
        ],
        "artifact_probes": [
            "00_references/ref_manifest.json",
            "00_references/_contact_sheets/*",
            "01_storyboard/index.html",
            "01_storyboard/raccord_manifest.json",
            "01_storyboard/contact_sheets/*",
            "01_storyboard/raccord_strips/*",
            "03_raw_clips/batch_checkpoint.json",
            "03_raw_clips/contact_strips/*",
            "muse_generation_manifest.json",
            "artifact_registry.json",
            "department_handoff.json",
        ],
    },
    {
        "id": "gen-operator",
        "code": "2.2",
        "short": "KTV Máy quay",
        "role": "KTV Máy quay AI (Muse & Google Flow)",
        "room": "d2",
        "wave": "2",
        "model": "browser",
        "model_short": "Browser / MCP",
        "shirt": "#F59E0B",
        "hair": "#0F172A",
        "skin": "#F7D7BC",
        "acc": "glasses",
        "desk_type": "triple",
        "default_task": "4 Tài khoản Playwright Pool (MultiAccountMusePool: 4 luồng độc lập 1 tab/tài khoản, chống trùng MD5) hoặc Google Flow (khóa Agent OFF)",
        "skills": ["flow-muse-film-production", "google-flow-executor", "gemini-omni-flash-api"],
        "tools_and_mcp": ["chrome-devtools"],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_gen_operator.md"],
        "write_patterns": [
            "00_references/*.png",
            "00_references/*.jpg",
            "00_references/*.jpeg",
            "01_storyboard/*.png",
            "01_storyboard/*.jpg",
            "01_storyboard/*.jpeg",
            "01_storyboard/frames/*.png",
            "01_storyboard/frames/*.jpg",
            "01_storyboard/frames/*.jpeg",
            "03_raw_clips/*.mp4",
            "03_raw_clips/scene_*/*.mp4",
        ],
        "artifact_probes": [
            "00_references/*.png",
            "01_storyboard/frames/*.png",
            "03_raw_clips/*.mp4",
            "03_raw_clips/scene_*/*.mp4",
        ],
    },
    # ---- PHÒNG 3: HẬU KỲ, VÁ LỖI & 35mm DI (4 NV — Tuần tự RTX 3050 + Colab) ----
    {
        "id": "audio-engineer",
        "code": "3.1",
        "short": "Mix Audio",
        "role": "Kỹ sư Âm thanh, Thoại, Foley & BGM",
        "room": "d3",
        "wave": "3",
        "model": "gemini-4-neon-high",
        "model_short": "Neon High",
        "shirt": "#0F766E",
        "hair": "#1E293B",
        "skin": "#EFC3A4",
        "acc": "headphones",
        "desk_type": "eq",
        "default_task": "Tách thoại 48kHz + Reverb IR + Living Foley + chống lặp BGM",
        "skills": ["AGENTS.md", "flow-muse-film-production", "hollywood-cinema-finishing"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_audio_engineer_seedvc.md"],
        "write_patterns": ["04_audio/*"],
        "artifact_probes": ["04_audio/*"],
    },
    {
        "id": "film-editor",
        "code": "3.2",
        "short": "Dựng phim",
        "role": "KTV Dựng phim, J/L-Cut & Phụ đề",
        "room": "d3",
        "wave": "3",
        "model": "gemini-4-neon-xhigh",
        "model_short": "Neon XHigh",
        "shirt": "#14B8A6",
        "hair": "#27272A",
        "skin": "#F6D4B8",
        "acc": "none",
        "desk_type": "edit",
        "default_task": "EDL cắt nhịp thích ứng + J/L-cut 0ms + Netflix SRT + .otio/.fcpxml",
        "skills": ["AGENTS.md", "flow-muse-film-production", "hollywood-cinema-finishing"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_film_editor_edl.md"],
        "write_patterns": [
            "05_master/edl.json",
            "05_master/edit_decision_list.json",
            "05_master/end_card_timings.json",
            "05_master/*.srt",
            "05_master/*.otio",
            "05_master/*.fcpxml",
            "05_master/opening_title_card.png",
        ],
        "artifact_probes": [
            "05_master/edl.json",
            "05_master/edit_decision_list.json",
            "05_master/*.srt",
            "05_master/*.otio",
        ],
    },
    {
        "id": "vfx-repair-artist",
        "code": "3.3",
        "short": "Vá VFX / 4K",
        "role": "Chuyên viên Vá Phẫu Thuật & Upscale 4K",
        "room": "d3",
        "wave": "3",
        "model": "gemini-4-neon-high",
        "model_short": "Neon High",
        "shirt": "#0284C7",
        "hair": "#1E293B",
        "skin": "#F3CCB0",
        "acc": "visor",
        "desk_type": "vfx",
        "default_task": "Stage 0/3: LivePortrait, RIFE, cinema_live_action & Colab 16GB+ Offload",
        "skills": ["AGENTS.md", "hollywood-cinema-finishing"],
        "tools_and_mcp": ["colab-mcp"],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_vfx_repair_colab.md"],
        "write_patterns": [
            "03_repaired_clips/*",
            "07_hollywood_audit/stage_0_*",
            "07_hollywood_audit/stage_3_*",
            "07_hollywood_audit/colab_offload_jobs/*",
            "colab_offload/*",
        ],
        "artifact_probes": [
            "03_repaired_clips/*",
            "07_hollywood_audit/stage_3_*",
            "07_hollywood_audit/colab_offload_jobs/*",
            "colab_offload/*",
        ],
    },
    {
        "id": "di-colorist",
        "code": "3.4",
        "short": "Chỉnh màu DI",
        "role": "Chuyên gia Chỉnh màu 35mm DI & Master",
        "room": "d3",
        "wave": "3",
        "model": "gemini-4-neon-xhigh",
        "model_short": "Neon XHigh",
        "shirt": "#CA8A04",
        "hair": "#451A03",
        "skin": "#F2C9A8",
        "acc": "glasses",
        "desk_type": "color",
        "default_task": "Cân màu L*a*b* + Kodak 2383 + RGB Halation + BT.709 Master",
        "skills": ["AGENTS.md", "flow-muse-film-production", "hollywood-cinema-finishing"],
        "tools_and_mcp": ["davinci-resolve", "davinci-resolve-advanced"],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_di_colorist_35mm.md"],
        "write_patterns": [
            "05_master/*_MASTER*.mp4",
            "05_master/master_assembly_manifest.json",
            "05_master/render_manifest.json",
            "05_master/resolve_35mm_grade_plan.json",
            "07_hollywood_audit/stage_1_*",
        ],
        "artifact_probes": [
            "05_master/*_MASTER*.mp4",
            "05_master/master_assembly_manifest.json",
            "05_master/render_manifest.json",
        ],
    },
    # ---- PHÒNG 4: KIỂM ĐỊNH ĐỘC LẬP & ĐIỀU PHỐI (3 NV — 100% READ-ONLY trên 00_previz & 00..05) ----
    {
        "id": "visual-qa",
        "code": "4.1",
        "short": "QA Hình ảnh",
        "role": "Thanh tra Hình ảnh, Storyboard & Perspective Độc lập",
        "room": "d4",
        "wave": "4",
        "model": "gemini-4-hydrogen-xhigh",
        "model_short": "Hydrogen XHigh",
        "shirt": "#047857",
        "hair": "#0F172A",
        "skin": "#F4CEB0",
        "acc": "glasses",
        "desk_type": "qa",
        "default_task": "Kiểm chéo Hydrogen XHigh: Gate 2 Storyboard & Raccord, Perspective/Previz, Atomic 5 mốc & Stage 2 hình ảnh",
        "skills": ["AGENTS.md", "flow-muse-film-production", "hollywood-cinema-finishing"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_visual_qa.md"],
        "write_patterns": [
            "06_qa_reports/gate2_storyboard_qa.json",
            "06_qa_reports/gate4_atomic_qc.json",
            "06_qa_reports/visual_qa_*",
            "06_qa_reports/previz_qa_*",
            "07_hollywood_audit/stage_2_*",
        ],
        "artifact_probes": [
            "06_qa_reports/gate2_storyboard_qa.json",
            "06_qa_reports/gate4_atomic_qc.json",
            "07_hollywood_audit/stage_2_*",
        ],
    },
    {
        "id": "audio-blackbox-qa",
        "code": "4.2",
        "short": "QA Âm & Hộp đen",
        "role": "Thanh tra Âm thanh, ASR 100% & Hộp đen Master Độc lập",
        "room": "d4",
        "wave": "4",
        "model": "gemini-4-hydrogen-xhigh",
        "model_short": "Hydrogen XHigh",
        "shirt": "#065F46",
        "hair": "#1E293B",
        "skin": "#EFC3A4",
        "acc": "headphones",
        "desk_type": "qa",
        "default_task": "Kiểm chéo Hydrogen XHigh: Direct Master MP4 ASR 100%, QA_06G/QA_07 hậu-AAC, Hộp đen rea-video & Stage 4",
        "skills": ["AGENTS.md", "flow-muse-film-production", "hollywood-cinema-finishing", "rea-video"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_audio_blackbox_qa.md"],
        "write_patterns": [
            "06_qa_reports/blackbox_audit_report.json",
            "06_qa_reports/blackbox_inspection_receipt.json",
            "06_qa_reports/inspection_pack/*",
            "06_qa_reports/release_decision.json",
            "06_qa_reports/batch_readiness_decision.json",
            "06_qa_reports/audio_qa_*",
            "07_hollywood_audit/stage_4_*",
            "07_hollywood_audit/hollywood_audit_summary.json",
        ],
        "artifact_probes": [
            "06_qa_reports/blackbox_audit_report.json",
            "06_qa_reports/release_decision.json",
            "07_hollywood_audit/stage_4_*",
        ],
    },
    {
        "id": "studio-monitor",
        "code": "4.3",
        "short": "Giám sát",
        "role": "Điều phối Tiến độ, FSM & Chống Treo",
        "room": "d4",
        "wave": "4",
        "model": "gemini-3.8-flash-high",
        "model_short": "3.8 Flash",
        "shirt": "#0D9488",
        "hair": "#334155",
        "skin": "#F6D5BA",
        "acc": "headphones",
        "desk_type": "standard",
        "default_task": "Canh bảng Swarm, xác minh FSM & chuyển model dự phòng khi cần",
        "skills": ["swarm_monitor", "AGENTS.md"],
        "tools_and_mcp": [],
        "role_references": [".agents/skills/flow-muse-film-production/references/role_studio_monitor.md"],
        "write_patterns": [],
        "artifact_probes": ["department_handoff.json"],
    },
)

LEGACY_EMPLOYEE_ALIASES: dict[str, str] = {
    "qa-inspector": "visual-qa",
}

_EMPLOYEE_BY_ID: dict[str, dict[str, Any]] = {e["id"]: e for e in EMPLOYEE_ROSTER}


def resolve_employee_id(employee_id: str) -> str:
    """Resolve canonical employee_id, mapping legacy aliases (e.g. `qa-inspector` -> `visual-qa`)."""
    key = str(employee_id or "").strip()
    return LEGACY_EMPLOYEE_ALIASES.get(key, key)


def get_employee_spec(employee_id: str) -> dict[str, Any]:
    """Return canonical employee spec dict (resolving legacy aliases) or raise KeyError."""
    key = resolve_employee_id(employee_id)
    if key not in _EMPLOYEE_BY_ID:
        raise KeyError(f"Unknown studio employee_id: {employee_id!r}")
    return dict(_EMPLOYEE_BY_ID[key])


def _segment_glob_to_regex(norm_pat: str) -> re.Pattern[str]:
    """Translate a normalized relative path glob into a segment-aware regex.

    - Trailing `/*` matches any file anywhere inside that directory subtree (`prefix/.+`).
    - Any `*` inside a path segment translates to `[^/]*` (NEVER crosses `/`).
    - Any `?` inside a path segment translates to `[^/]`.
    """
    def _seg_to_re(segment: str) -> str:
        out: list[str] = []
        for ch in segment:
            if ch == "*":
                out.append("[^/]*")
            elif ch == "?":
                out.append("[^/]")
            else:
                out.append(re.escape(ch))
        return "".join(out)

    if norm_pat.endswith("/*"):
        prefix = norm_pat[:-2]
        prefix_re = "/".join(_seg_to_re(seg) for seg in prefix.split("/")) if prefix else ""
        expr = f"^{prefix_re}/.+$" if prefix_re else "^.+$"
    else:
        expr = "^" + "/".join(_seg_to_re(seg) for seg in norm_pat.split("/")) + "$"
    return re.compile(expr)


def _pattern_matches_rel(rel: str, norm_pat: str) -> bool:
    """Segment-aware relative-path glob matching (never allows `*` to cross `/`)."""
    clean_rel = _norm_rel(rel)
    clean_pat = _norm_rel(norm_pat)
    if not clean_rel or not clean_pat:
        return False
    return bool(_segment_glob_to_regex(clean_pat).match(clean_rel))


def check_single_writer_permission(
    employee_id: str,
    relative_path: str,
    *,
    raise_on_violation: bool = False,
) -> tuple[bool, str]:
    """Enforce Single-Writer Ownership so two subagents never overwrite each other's files."""
    canonical_id = resolve_employee_id(employee_id)
    if canonical_id not in _EMPLOYEE_BY_ID:
        msg = f"UNKNOWN_EMPLOYEE: {employee_id!r} is not in the 14-employee roster."
        if raise_on_violation:
            raise SingleWriterViolationError(msg)
        return False, msg

    rel = _norm_rel(relative_path)
    if not rel or ".." in Path(rel).parts:
        msg = f"INVALID_RELATIVE_PATH: {relative_path!r}"
        if raise_on_violation:
            raise SingleWriterViolationError(msg)
        return False, msg

    emp = _EMPLOYEE_BY_ID[canonical_id]
    patterns: list[str] = list(emp.get("write_patterns") or [])
    if not patterns:
        msg = f"READ_ONLY_EMPLOYEE: '{canonical_id}' has 0 file write permissions."
        if raise_on_violation:
            raise SingleWriterViolationError(msg)
        return False, msg

    # Hard guard: Dept 4 QA can never touch production artifacts 00_previz & 00..05
    if emp["room"] == "d4" and any(
        rel.startswith(p)
        for p in (
            "00_previz/",
            "00_references/",
            "01_storyboard/",
            "03_raw_clips/",
            "03_repaired_clips/",
            "04_audio/",
            "05_master/",
        )
    ):
        msg = f"QA_READONLY_VIOLATION: '{canonical_id}' cannot write to production path '{rel}'."
        if raise_on_violation:
            raise SingleWriterViolationError(msg)
        return False, msg

    for pat in patterns:
        norm_pat = _norm_rel(pat)
        if _pattern_matches_rel(rel, norm_pat):
            return True, f"ALLOWED:{canonical_id}:{rel}"

    msg = (
        f"SINGLE_WRITER_VIOLATION: '{canonical_id}' cannot write '{rel}'. "
        f"Allowed patterns: {patterns}."
    )
    if raise_on_violation:
        raise SingleWriterViolationError(msg)
    return False, msg


# =============================================================================
# 2. SoundBlueprint Schema — Bridges Dept 1 (1.4) -> Dept 3 (3.1 & 3.4)
# =============================================================================


@dataclass
class SoundBlueprint:
    """Structured sound & score blueprint authored by 1.4 sound-architect and consumed by Dept 3."""

    schema_version: str = "1.0.0"
    production_id: str = ""
    contract_hash: str = ""
    room_preset: str = "int_dining"
    room_tone_target_dbfs: float = -48.0
    spectral_ducking: bool = True
    target_lufs: float = -16.0
    true_peak_dbtp: float = -1.5
    silence_pockets: list[dict[str, Any]] = field(default_factory=list)
    foley_cues: list[dict[str, Any]] = field(default_factory=list)
    score_blueprint: dict[str, Any] = field(default_factory=dict)
    authored_by: str = "sound-architect"
    created_at: str = field(default_factory=_utc_now)
    blueprint_sha256: str = ""

    def compute_digest(self) -> str:
        raw = asdict(self)
        raw.pop("blueprint_sha256", None)
        return _sha256_json(raw)

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["blueprint_sha256"] = self.compute_digest()
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SoundBlueprint:
        bp = cls(
            schema_version=str(data.get("schema_version", "1.0.0")),
            production_id=str(data.get("production_id", "")),
            contract_hash=str(data.get("contract_hash", "")),
            room_preset=str(data.get("room_preset", "int_dining")),
            room_tone_target_dbfs=float(data.get("room_tone_target_dbfs", -48.0)),
            spectral_ducking=bool(data.get("spectral_ducking", True)),
            target_lufs=float(data.get("target_lufs", -16.0)),
            true_peak_dbtp=float(data.get("true_peak_dbtp", -1.5)),
            silence_pockets=[dict(x) for x in (data.get("silence_pockets") or []) if isinstance(x, Mapping)],
            foley_cues=[dict(x) for x in (data.get("foley_cues") or []) if isinstance(x, Mapping)],
            score_blueprint=dict(data.get("score_blueprint") or {}),
            authored_by=str(data.get("authored_by", "sound-architect")),
            created_at=str(data.get("created_at", _utc_now())),
            blueprint_sha256=str(data.get("blueprint_sha256", "")),
        )
        return bp


def build_sound_blueprint(
    contract: Any,
    edl: Any | None = None,
    *,
    room_preset: str = "int_dining",
    silence_pockets: Sequence[tuple[float, float] | Mapping[str, Any]] | None = None,
    foley_cues: Sequence[Mapping[str, Any]] | None = None,
    room_tone_target_dbfs: float = -48.0,
) -> SoundBlueprint:
    """Build a validated SoundBlueprint directly from a ProductionContract (and optional EDL)."""
    from .hollywood_audio import SCENE_ROOM_PRESETS, build_thematic_score_blueprint

    preset = str(room_preset or "int_dining").strip()
    if preset not in SCENE_ROOM_PRESETS:
        preset = next(iter(SCENE_ROOM_PRESETS.keys()), "int_dining")

    score_bp = build_thematic_score_blueprint(contract, edl=edl, silence_pockets=silence_pockets)
    pockets = [dict(p) for p in (score_bp.get("recommended_silence_pockets") or [])]

    c_hash = ""
    if hasattr(contract, "contract_hash") and callable(contract.contract_hash):
        c_hash = str(contract.contract_hash())

    bp = SoundBlueprint(
        production_id=str(getattr(contract, "production_id", "")),
        contract_hash=c_hash,
        room_preset=preset,
        room_tone_target_dbfs=float(room_tone_target_dbfs),
        spectral_ducking=True,
        target_lufs=-16.0,
        true_peak_dbtp=-1.5,
        silence_pockets=pockets,
        foley_cues=[dict(c) for c in (foley_cues or []) if isinstance(c, Mapping)],
        score_blueprint=score_bp,
        authored_by="sound-architect",
    )
    bp.blueprint_sha256 = bp.compute_digest()
    return bp


def save_sound_blueprint(project_dir: Path | str, blueprint: SoundBlueprint) -> Path:
    """Persist `sound_blueprint.json` atomically inside `project_dir`."""
    out = Path(project_dir) / SOUND_BLUEPRINT_FILENAME
    payload = blueprint.to_dict()
    blueprint.blueprint_sha256 = payload["blueprint_sha256"]
    return _atomic_write_json(out, payload)


def load_sound_blueprint(
    project_dir: Path | str,
    *,
    expected_contract_hash: str | None = None,
    verify_digest: bool = True,
) -> SoundBlueprint:
    """Load and validate `sound_blueprint.json` for Dept 3 audio/DI finishing."""
    p = Path(project_dir) / SOUND_BLUEPRINT_FILENAME
    if not p.is_file():
        raise FileNotFoundError(f"SoundBlueprint not found: {p}")
    raw = json.loads(p.read_text(encoding="utf-8"))
    bp = SoundBlueprint.from_dict(raw)
    if verify_digest and bp.blueprint_sha256:
        actual = bp.compute_digest()
        if actual != bp.blueprint_sha256:
            raise HandoffIntegrityError(
                f"SOUND_BLUEPRINT_TAMPERED: expected digest {bp.blueprint_sha256}, computed {actual}."
            )
    if expected_contract_hash and bp.contract_hash and bp.contract_hash != expected_contract_hash:
        raise HandoffIntegrityError(
            f"SOUND_BLUEPRINT_STALE_CONTRACT: blueprint bound to {bp.contract_hash}, "
            f"current contract is {expected_contract_hash}."
        )
    return bp


def sound_blueprint_to_mix_kwargs(blueprint: SoundBlueprint) -> dict[str, Any]:
    """Return exact kwargs unpackable directly into `hollywood_audio.mix_cinema_audio_pedalboard()`."""
    return {
        "silence_pockets": [dict(p) for p in blueprint.silence_pockets],
        "room_tone_target_dbfs": float(blueprint.room_tone_target_dbfs),
        "spectral_ducking": bool(blueprint.spectral_ducking),
        "target_lufs": float(blueprint.target_lufs),
        "max_true_peak_dbtp": float(blueprint.true_peak_dbtp),
    }


def sound_blueprint_to_postprod_kwargs(blueprint: SoundBlueprint) -> dict[str, Any]:
    """Return structured finishing kwargs + room preset metadata for Dept 3 audio & DI."""
    return {
        **sound_blueprint_to_mix_kwargs(blueprint),
        "room_preset": blueprint.room_preset,
        "foley_cues": [dict(c) for c in blueprint.foley_cues],
    }


# =============================================================================
# 3. SHA-256 Chained Department Handoff & Human EP Gate Lock
# =============================================================================


def load_handoff_manifest(project_dir: Path | str) -> dict[str, Any]:
    """Load `<project_dir>/department_handoff.json`, returning an empty template if absent."""
    p = Path(project_dir) / HANDOFF_FILENAME
    if not p.is_file():
        return {
            "schema_version": "1.0.0",
            "project_dir": str(Path(project_dir)),
            "handoffs": {},
            "ep_gates": {
                "concept_approved": {"approved": False, "approved_by": None, "approved_at": None, "contract_hash": None},
                "storyboard_approved": {"approved": False, "approved_by": None, "approved_at": None, "contract_hash": None},
                "release_approved": {"approved": False, "approved_by": None, "approved_at": None, "contract_hash": None},
            },
        }
    return json.loads(p.read_text(encoding="utf-8"))


def _read_contract_hash_if_present(project_dir: Path) -> str:
    cpath = project_dir / "production_contract.json"
    if not cpath.is_file():
        return ""
    try:
        from .production_contract import ProductionContract

        data = json.loads(cpath.read_text(encoding="utf-8"))
        return str(ProductionContract.from_dict(data).contract_hash())
    except Exception:
        return _sha256_file(cpath)


def sign_department_handoff(
    project_dir: Path | str,
    dept_id: str,
    deliverable_files: Sequence[str | Path],
    *,
    signed_by: str,
    notes: str = "",
    require_previous: bool = True,
    require_ep_gate: bool = True,
) -> dict[str, Any]:
    """Cryptographically seal a department's deliverables for the next department."""
    proj = Path(project_dir)
    if dept_id not in DEPARTMENT_ORDER:
        raise ValueError(f"Unknown dept_id {dept_id!r}; expected one of {DEPARTMENT_ORDER}.")

    manifest = load_handoff_manifest(proj)
    idx = DEPARTMENT_ORDER.index(dept_id)
    prev_sha = ""

    if idx > 0 and require_previous:
        verify_department_handoff(proj, target_dept=dept_id, require_ep_gate=require_ep_gate)
        prev_dept = DEPARTMENT_ORDER[idx - 1]
        prev_sha = str(manifest["handoffs"][prev_dept]["handoff_sha256"])
    elif idx > 0 and DEPARTMENT_ORDER[idx - 1] in manifest.get("handoffs", {}):
        prev_sha = str(manifest["handoffs"][DEPARTMENT_ORDER[idx - 1]].get("handoff_sha256", ""))

    file_records: list[dict[str, Any]] = []
    if not deliverable_files:
        raise HandoffIntegrityError(f"EMPTY_HANDOFF: dept '{dept_id}' must sign at least 1 deliverable file.")

    for item in deliverable_files:
        p = Path(item)
        full = p if p.is_absolute() else (proj / p)
        if not full.is_file():
            raise HandoffIntegrityError(f"MISSING_DELIVERABLE: '{full}' does not exist for dept '{dept_id}'.")
        try:
            rel = full.resolve().relative_to(proj.resolve()).as_posix()
        except ValueError:
            rel = _norm_rel(str(item))
        file_records.append(
            {
                "rel_path": rel,
                "size_bytes": int(full.stat().st_size),
                "sha256": _sha256_file(full),
            }
        )

    record_body: dict[str, Any] = {
        "dept_id": dept_id,
        "signed_by": str(signed_by or "").strip() or dept_id,
        "signed_at": _utc_now(),
        "contract_hash": _read_contract_hash_if_present(proj),
        "predecessor_handoff_sha256": prev_sha,
        "files": sorted(file_records, key=lambda x: x["rel_path"]),
        "notes": str(notes or "").strip(),
    }
    record_body["handoff_sha256"] = _sha256_json(record_body)

    manifest.setdefault("handoffs", {})[dept_id] = record_body
    _atomic_write_json(proj / HANDOFF_FILENAME, manifest)
    return record_body


def _is_non_human_ep_actor(actor: str) -> bool:
    """Return True if actor is empty, automated, or any AI studio subagent/department ID."""
    cleaned = str(actor or "").strip().lower()
    if not cleaned:
        return True
    if is_automated_actor(cleaned):
        return True
    if (
        cleaned in _EMPLOYEE_BY_ID
        or cleaned in LEGACY_EMPLOYEE_ALIASES
        or cleaned in DEPARTMENT_ORDER
    ):
        return True
    return False


def approve_ep_gate(
    project_dir: Path | str,
    gate_name: str,
    *,
    approved_by: str,
    note: str = "",
) -> dict[str, Any]:
    """Record a human-only Executive Producer approval gate (blocks automated AI actors)."""
    valid_gates = ("concept_approved", "storyboard_approved", "release_approved")
    if gate_name not in valid_gates:
        raise ValueError(f"Invalid EP gate {gate_name!r}; expected one of {valid_gates}.")

    actor = str(approved_by or "").strip()
    if _is_non_human_ep_actor(actor):
        raise HandoffIntegrityError(
            f"AUTOMATED_EP_APPROVAL_BLOCKED: actor {approved_by!r} cannot sign human EP gate '{gate_name}'."
        )

    proj = Path(project_dir)
    manifest = load_handoff_manifest(proj)
    gate_entry = {
        "approved": True,
        "approved_by": actor,
        "approved_at": _utc_now(),
        "contract_hash": _read_contract_hash_if_present(proj),
        "note": str(note or "").strip(),
    }
    manifest.setdefault("ep_gates", {})[gate_name] = gate_entry
    _atomic_write_json(proj / HANDOFF_FILENAME, manifest)
    return gate_entry


def verify_department_handoff(
    project_dir: Path | str,
    *,
    target_dept: str,
    require_ep_gate: bool = True,
) -> dict[str, Any]:
    """Verify predecessor chain integrity, file SHA-256 freshness, and EP approval before `target_dept` runs."""
    proj = Path(project_dir)
    if target_dept not in DEPARTMENT_ORDER:
        raise ValueError(f"Unknown target_dept {target_dept!r}.")

    idx = DEPARTMENT_ORDER.index(target_dept)
    if idx == 0:
        return {"ok": True, "target_dept": target_dept, "verified_predecessors": []}

    manifest = load_handoff_manifest(proj)
    handoffs = manifest.get("handoffs") or {}
    ep_gates = manifest.get("ep_gates") or {}
    current_contract_hash = _read_contract_hash_if_present(proj)

    verified: list[str] = []
    expected_prev_sha = ""

    for prev_dept in DEPARTMENT_ORDER[:idx]:
        rec = handoffs.get(prev_dept)
        if not isinstance(rec, Mapping):
            raise HandoffIntegrityError(
                f"HANDOFF_ORDER_VIOLATION: cannot start '{target_dept}' before '{prev_dept}' signs handoff."
            )
        rec_copy = dict(rec)
        claimed_sha = str(rec_copy.pop("handoff_sha256", ""))
        recomputed = _sha256_json(rec_copy)
        if not claimed_sha or claimed_sha != recomputed:
            raise HandoffIntegrityError(
                f"HANDOFF_TAMPERED: '{prev_dept}' handoff_sha256 mismatch ({claimed_sha} != {recomputed})."
            )
        if expected_prev_sha and str(rec.get("predecessor_handoff_sha256", "")) != expected_prev_sha:
            raise HandoffIntegrityError(
                f"HANDOFF_CHAIN_BROKEN: '{prev_dept}' does not link to prior handoff hash {expected_prev_sha}."
            )
        if current_contract_hash and rec.get("contract_hash") and rec["contract_hash"] != current_contract_hash:
            raise HandoffIntegrityError(
                f"STALE_CONTRACT_HANDOFF: '{prev_dept}' was signed for contract {rec['contract_hash']}, "
                f"but disk now has {current_contract_hash}. Re-run '{prev_dept}' before proceeding."
            )

        # Verify every signed deliverable still exists and matches its exact SHA-256
        for f_rec in rec.get("files") or []:
            rel = str(f_rec.get("rel_path", ""))
            full = proj / rel
            if not full.is_file():
                raise HandoffIntegrityError(
                    f"HANDOFF_FILE_MISSING: signed deliverable '{rel}' from '{prev_dept}' is missing."
                )
            actual_sha = _sha256_file(full)
            if actual_sha != str(f_rec.get("sha256", "")):
                raise HandoffIntegrityError(
                    f"HANDOFF_FILE_MODIFIED: '{rel}' changed after '{prev_dept}' handoff "
                    f"({actual_sha[:12]} != {str(f_rec.get('sha256', ''))[:12]})."
                )

        # Enforce human EP gate when required between departments
        if require_ep_gate:
            dept_spec = next(d for d in DEPARTMENT_SPECS if d["id"] == prev_dept)
            gate_key = dept_spec.get("required_ep_gate_after")
            if gate_key:
                gate_obj = ep_gates.get(gate_key) or {}
                if not gate_obj.get("approved") or _is_non_human_ep_actor(str(gate_obj.get("approved_by") or "")):
                    raise HandoffIntegrityError(
                        f"EP_GATE_REQUIRED: human Executive Producer must approve '{gate_key}' "
                        f"before '{target_dept}' can start."
                    )

        expected_prev_sha = claimed_sha
        verified.append(prev_dept)

    return {
        "ok": True,
        "target_dept": target_dept,
        "verified_predecessors": verified,
        "contract_hash": current_contract_hash,
    }


# =============================================================================
# 4. Room 2 Batch Checkpoint & Credit Circuit Breaker
# =============================================================================


def load_batch_checkpoint(project_dir: Path | str) -> dict[str, Any]:
    """Load Room 2's resumable batch checkpoint (`03_raw_clips/batch_checkpoint.json`)."""
    p = Path(project_dir) / BATCH_CHECKPOINT_REL
    if not p.is_file():
        return {
            "schema_version": "1.0.0",
            "provider": "muse",
            "batch_size": 4,
            "max_credits_budget": 100,
            "credits_spent": 0,
            "shots": {},
            "updated_at": None,
        }
    return json.loads(p.read_text(encoding="utf-8"))


def save_batch_checkpoint(
    project_dir: Path | str,
    shot_ids: Sequence[str],
    *,
    provider: str = "muse",
    batch_size: int = 4,
    max_credits_budget: int = 100,
) -> dict[str, Any]:
    """Initialize or merge Room 2's batch checkpoint without erasing already-verified shots."""
    proj = Path(project_dir)
    ckpt = load_batch_checkpoint(proj)
    ckpt["provider"] = str(provider or "muse").strip().lower()
    ckpt["batch_size"] = max(1, min(5, int(batch_size)))
    ckpt["max_credits_budget"] = max(1, int(max_credits_budget))
    shots = ckpt.setdefault("shots", {})
    for sid in shot_ids:
        key = str(sid).strip()
        if key and key not in shots:
            shots[key] = {
                "status": "pending",
                "attempts": 0,
                "credits": 0,
                "clip_path": "",
                "md5": "",
                "updated_at": None,
            }
    ckpt["updated_at"] = _utc_now()
    _atomic_write_json(proj / BATCH_CHECKPOINT_REL, ckpt)
    return ckpt


def record_batch_shot_progress(
    project_dir: Path | str,
    shot_id: str,
    *,
    status: str,
    credits_delta: int = 0,
    clip_path: str = "",
    md5: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Update a single shot's checkpoint state and enforce the hard credit circuit breaker."""
    valid_statuses = ("pending", "generated", "downloaded", "verified_md5", "failed")
    if status not in valid_statuses:
        raise ValueError(f"Invalid shot checkpoint status {status!r}; expected {valid_statuses}.")

    proj = Path(project_dir)
    ckpt = load_batch_checkpoint(proj)
    projected_credits = int(ckpt.get("credits_spent", 0)) + max(0, int(credits_delta))
    budget = int(ckpt.get("max_credits_budget", 100))
    if projected_credits > budget:
        raise CreditBudgetExceededError(
            f"CREDIT_BUDGET_EXCEEDED: projected {projected_credits} > max_credits_budget {budget} on shot '{shot_id}'."
        )

    shots = ckpt.setdefault("shots", {})
    entry = dict(shots.get(shot_id) or {"status": "pending", "attempts": 0, "credits": 0})
    entry["status"] = status
    if status in ("generated", "failed"):
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
    entry["credits"] = int(entry.get("credits", 0)) + max(0, int(credits_delta))
    if clip_path:
        entry["clip_path"] = str(clip_path)
    if md5:
        entry["md5"] = str(md5)
    if note:
        entry["note"] = str(note)
    entry["updated_at"] = _utc_now()

    shots[shot_id] = entry
    ckpt["credits_spent"] = projected_credits
    ckpt["updated_at"] = _utc_now()
    _atomic_write_json(proj / BATCH_CHECKPOINT_REL, ckpt)
    return ckpt


def get_pending_shots_for_resume(project_dir: Path | str) -> list[list[str]]:
    """Return remaining unverified shots grouped into safe batches of `batch_size` (3-5)."""
    ckpt = load_batch_checkpoint(project_dir)
    bsize = max(1, min(5, int(ckpt.get("batch_size", 4))))
    pending = [
        sid
        for sid, info in (ckpt.get("shots") or {}).items()
        if str(info.get("status", "pending")) != "verified_md5"
    ]
    return [pending[i : i + bsize] for i in range(0, len(pending), bsize)]


# =============================================================================
# 5. Rework Ticket Router (P4 -> P3 / P2 / P1) with Hard Max-2-Rounds Cap
# =============================================================================


_DEFECT_ROUTING_TABLE: dict[str, tuple[str, str, str]] = {
    # Dept 2 Regen (Generation / Identity / Costume / Crowd / Gate 2 Storyboard)
    "COSTUME_CONTINUITY_FAIL": ("d2", "set-producer", "Variant B regen via gen-operator with locked costume ref"),
    "FACE_IDENTITY_SEVERE_DRIFT": ("d2", "set-producer", "Variant B regen via gen-operator with canonical face ref"),
    "CROWD_TELEPORT_DETECTED": ("d2", "set-producer", "Lock SceneSpec.crowd_state and regenerate shot"),
    "CROWD_CONTINUITY_CONFLICT": ("d2", "set-producer", "Lock SceneSpec.crowd_state and regenerate shot"),
    "STORYBOARD_RACCORD_FAIL": ("d2", "set-producer", "Patch Storyboard t=0 frame in Dept 2 via gen-operator Variant B before video"),
    "STORYBOARD_PROP_TEXT_DEFECT": ("d2", "set-producer", "Regenerate Storyboard frame with exact scripted prop text, timestamps, or dates"),
    "STORYBOARD_CONTINUITY_FAIL": ("d2", "set-producer", "Fix missing characters, wardrobe drift, or 180-deg background break on Storyboard"),
    "STORYBOARD_PRE_ACTION_FAIL": ("d2", "set-producer", "Regenerate pure t=0 pre-action closed-mouth Storyboard Start-Frame"),
    "CAST_LOOKALIKE_COLLISION": ("d1", "art-designer", "Regenerate distinct cast reference silhouette before video"),
    # Dept 3.3 Surgical Repair & 4K Upscale / Colab Offload
    "FROZEN_SHOT_DETECTED": ("d3", "vfx-repair-artist", "Stage 3 LivePortrait / ffmpeg_micro_drift unfreeze"),
    "SPLICE_JUMPCUT_DETECTED": ("d3", "vfx-repair-artist", "Stage 3 Practical-RIFE bridge or cutaway insert"),
    "REVERSED_DOLLY_FOREGROUND_GROWTH": ("d3", "vfx-repair-artist", "Stage 3 ReCamMaster Colab 16GB+ trajectory repair"),
    "LOW_RESOLUTION": ("d3", "vfx-repair-artist", "Stage 3 SeedVR2 Colab offload or cinema_live_action upscale"),
    # Dept 3.1 Audio Engineering
    "AUDIO_CUT_BACKGROUND_JUMP": ("d3", "audio-engineer", "Re-clean dialogue 48kHz + 30ms cosine cut fades + room tone"),
    "BGM_DROPOUT_DETECTED": ("d3", "audio-engineer", "Repair continuous BGM bed or whitelist intentional silence pocket"),
    "BGM_REPETITIVE_LOOP_FATIGUE": ("d3", "audio-engineer", "Replace looping BGM using SoundBlueprint multi-act cues"),
    "VOICE_TIMBRE_MISMATCH": ("d3", "audio-engineer", "Run unify_voice_timbre + verify cast F0 separation"),
    "CAST_PITCH_BUCKET_COLLAPSE": ("d3", "audio-engineer", "Remove aggressive PitchShift collapsing distinct cast F0"),
    "CONTENT_WORD_DRIFT": ("d3", "audio-engineer", "Verify ASR vs script; dispatch Seed-VC/LatentSync or regen"),
    # Dept 3.2 Editorial / Subtitles
    "EXCESS_INTERNAL_CUTS": ("d3", "film-editor", "Trim unwanted internal cut in EDL or request Variant B"),
    "METRONOMIC_SHOT_DURATION": ("d3", "film-editor", "Apply adaptive_rhythm_trim and J/L-cut overlaps"),
    # Dept 3.4 DI Color & Mastering
    "COLOR_CONTINUITY_DRIFT": ("d3", "di-colorist", "Run CIE L*a*b* auto_color_match_shots before 35mm look"),
    # Dept 1 Dramaturgy / Script & 1.5 Selective Blender Previz Geometry Rescue
    "EARLY_TWIST_EXPOSITION_LEAK": ("d1", "screenwriter", "Move twist reveal to Act 3 and re-lock contract"),
    "MORALIZING_VO_OVEREXPLANATION": ("d1", "screenwriter", "Cut moralizing V.O. and replace with visual subtext"),
    "ON_THE_NOSE_VILLAIN_CLICHE": ("d1", "screenwriter", "Rewrite villain dialogue with grounded subtext"),
    "PERSPECTIVE_WARP": (
        "d1",
        "previz-artist",
        "Lock 3D perspective/base image via studio/blender_previz.py (00_previz/) and return to Dept 2 Muse",
    ),
    "GEOMETRY_DISTORTION": (
        "d1",
        "previz-artist",
        "Lock 3D perspective/base image via studio/blender_previz.py (00_previz/) and return to Dept 2 Muse",
    ),
    "BUILDING_BEND": (
        "d1",
        "previz-artist",
        "Lock 3D perspective/base image via studio/blender_previz.py (00_previz/) and return to Dept 2 Muse",
    ),
    "SPATIAL_DRIFT": (
        "d1",
        "previz-artist",
        "Lock 3D perspective/base image via studio/blender_previz.py (00_previz/) and return to Dept 2 Muse",
    ),
    "CAMERA_TRAJECTORY_MISMATCH": (
        "d1",
        "previz-artist",
        "Lock 3D perspective/base image via studio/blender_previz.py (00_previz/) and return to Dept 2 Muse",
    ),
    "GREYBOX_BLEED_DETECTED": (
        "d1",
        "previz-artist",
        "Lock 3D perspective/base image via studio/blender_previz.py (00_previz/) and return to Dept 2 Muse",
    ),
    "PREVIZ_MISMATCH": (
        "d1",
        "previz-artist",
        "Lock 3D perspective/base image via studio/blender_previz.py (00_previz/) and return to Dept 2 Muse",
    ),
}


def route_defect_to_owner(defect_code: str) -> tuple[str, str, str]:
    """Map any QA/Stage-2 defect code to `(target_dept, target_employee, recommended_action)`."""
    code = str(defect_code or "").strip().upper()
    if code in _DEFECT_ROUTING_TABLE:
        return _DEFECT_ROUTING_TABLE[code]
    if code.startswith("PREVIZ_") or code.startswith("PERSPECTIVE_") or code.startswith("GEOMETRY_"):
        return (
            "d1",
            "previz-artist",
            "Lock 3D perspective/base image via studio/blender_previz.py (00_previz/) and return to Dept 2 Muse",
        )
    if code.startswith("STORYBOARD_"):
        return ("d2", "set-producer", f"Patch Storyboard defect {code} via Dept 2 gen-operator before Gate 2")
    if code.startswith("LIPSYNC_"):
        return ("d3", "vfx-repair-artist", "Stage 3 LatentSync Colab 16GB+ lip-sync repair")
    if code.startswith("SUBTITLE_") or code.startswith("NETFLIX_SRT"):
        return ("d3", "film-editor", "Regenerate Netflix-compliant SRT (<=42 chars, <=20 CPS)")
    if code.startswith("VOICE_") or code.startswith("AUDIO_") or code.startswith("BGM_"):
        return ("d3", "audio-engineer", "Inspect and repair audio stem in Dept 3.1")
    if code.startswith("COLOR_") or code.startswith("BT709_"):
        return ("d3", "di-colorist", "Re-grade and re-export Master with BT.709 tags")
    # Default conservative route: Stage 3 surgical triage first
    return ("d3", "vfx-repair-artist", f"Inspect defect {code} and dispatch surgical repair or escalate to Dept 2")


@dataclass
class ReworkTicket:
    ticket_id: str
    shot_id: str
    defect_code: str
    round_number: int
    max_rounds: int
    target_dept: str
    target_employee: str
    recommended_action: str
    status: str  # "OPEN" | "RESOLVED" | "ESCALATED_TO_EP"
    requires_human_decision: bool
    raised_by: str = "visual-qa"
    evidence: str = ""
    created_at: str = field(default_factory=_utc_now)
    resolved_at: str | None = None
    resolution_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_rework_tickets(project_dir: Path | str) -> list[dict[str, Any]]:
    """Return all recorded rework tickets for a project."""
    p = Path(project_dir) / REWORK_TICKETS_REL
    if not p.is_file():
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    return list(raw.get("tickets") or []) if isinstance(raw, Mapping) else []


def create_rework_ticket(
    project_dir: Path | str,
    *,
    shot_id: str,
    defect_code: str,
    evidence: str = "",
    raised_by: str = "visual-qa",
    max_rounds: int = DEFAULT_MAX_REWORK_ROUNDS,
) -> ReworkTicket:
    """Create a routed ReworkTicket; auto-escalates to human EP once round > max_rounds."""
    proj = Path(project_dir)
    tickets = load_rework_tickets(proj)
    norm_shot = str(shot_id or "").strip()
    norm_code = str(defect_code or "").strip().upper()
    prior_same = [
        t for t in tickets
        if str(t.get("shot_id", "")).strip() == norm_shot
        and str(t.get("defect_code", "")).strip().upper() == norm_code
    ]
    round_num = len(prior_same) + 1
    cap = max(1, int(max_rounds))
    target_dept, target_emp, rec_action = route_defect_to_owner(norm_code)
    escalated = round_num > cap

    canon_raiser = resolve_employee_id(str(raised_by or "visual-qa"))
    ticket = ReworkTicket(
        ticket_id=f"RWK-{len(tickets) + 1:03d}-{norm_shot or 'GLOBAL'}",
        shot_id=norm_shot,
        defect_code=norm_code,
        round_number=round_num,
        max_rounds=cap,
        target_dept="ep" if escalated else target_dept,
        target_employee="executive-producer" if escalated else target_emp,
        recommended_action=(
            f"ESCALATED_TO_EP: shot '{norm_shot}' failed '{norm_code}' for round {round_num} (> {cap}). "
            "Stop automated retries and request human Executive Producer decision."
            if escalated
            else rec_action
        ),
        status="ESCALATED_TO_EP" if escalated else "OPEN",
        requires_human_decision=escalated,
        raised_by=canon_raiser or "visual-qa",
        evidence=str(evidence or "").strip(),
    )
    tickets.append(ticket.to_dict())
    _atomic_write_json(
        proj / REWORK_TICKETS_REL,
        {
            "schema_version": "1.0.0",
            "max_rework_rounds": cap,
            "updated_at": _utc_now(),
            "tickets": tickets,
        },
    )
    return ticket


def resolve_rework_ticket(
    project_dir: Path | str,
    ticket_id: str,
    *,
    resolution_note: str = "",
) -> dict[str, Any]:
    """Mark an open or escalated rework ticket as RESOLVED."""
    proj = Path(project_dir)
    tickets = load_rework_tickets(proj)
    found: dict[str, Any] | None = None
    for t in tickets:
        if str(t.get("ticket_id")) == str(ticket_id):
            t["status"] = "RESOLVED"
            t["resolved_at"] = _utc_now()
            t["resolution_note"] = str(resolution_note or "").strip()
            found = t
            break
    if found is None:
        raise KeyError(f"ReworkTicket not found: {ticket_id!r}")
    _atomic_write_json(
        proj / REWORK_TICKETS_REL,
        {
            "schema_version": "1.0.0",
            "updated_at": _utc_now(),
            "tickets": tickets,
        },
    )
    return found


# =============================================================================
# 6. Independent Dept 4 Storyboard QA Receipt (Blocks Dept 2 Self-Approval)
# =============================================================================


def _list_storyboard_frame_files(project_dir: Path) -> list[Path]:
    """Return sorted Storyboard image files (prefers 01_storyboard/frames/* over root)."""
    frames_dir = project_dir / "01_storyboard" / "frames"
    if frames_dir.is_dir():
        files = sorted(
            p for p in frames_dir.iterdir()
            if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg"}
        )
        if files:
            return files
    sb_root = project_dir / "01_storyboard"
    if sb_root.is_dir():
        return sorted(
            p for p in sb_root.iterdir()
            if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg"}
        )
    return []


def compute_storyboard_frames_digest(project_dir: Path | str) -> tuple[str, int]:
    """Compute a deterministic SHA-256 digest over all current Storyboard frames on disk."""
    proj = Path(project_dir)
    files = _list_storyboard_frame_files(proj)
    if not files:
        return "", 0
    rows = [{"name": p.name, "sha256": _sha256_file(p)} for p in files]
    return _sha256_json({"frames": rows}), len(files)


def _is_cross_variant_qa_model(reviewer_model: str) -> bool:
    """Verify reviewer_model is an independent Pure-Gemini cross-variant (not Neon author self-QA)."""
    m = str(reviewer_model or "").strip().lower()
    if not m:
        return False
    if any(tok in m for tok in ("claude", "gpt", "openai")):
        return False
    if "neon" in m:
        return False
    return any(tok in m for tok in ("hydrogen", "argon", "carbon"))


def compute_previz_manifest_digest(project_dir: Path | str) -> tuple[str, int]:
    """Compute SHA-256 digest and shot count of `00_previz/previz_manifest.json` when present."""
    manifest_p = Path(project_dir) / "00_previz" / "previz_manifest.json"
    if not manifest_p.is_file():
        return "", 0
    try:
        data = json.loads(manifest_p.read_text(encoding="utf-8"))
        shots = data.get("shots") or []
        return _sha256_file(manifest_p), len(shots)
    except Exception:
        return "", 0


def save_storyboard_qa_report(
    project_dir: Path | str,
    *,
    status: str,
    inspected_shot_ids: Sequence[str],
    defects: Sequence[Mapping[str, Any]] = (),
    reviewer_model: str = "gemini-4-hydrogen-xhigh",
    authored_by: str = "visual-qa",
    summary: str = "",
    raccord_strips_checked: int = 0,
    previz_inspected_shot_ids: Sequence[str] = (),
) -> dict[str, Any]:
    """Persist cryptographically sealed Dept 4 Gate-2 Storyboard QA receipt (`gate2_storyboard_qa.json`).

    Enforces:
    - Exclusive Dept 4 Visual QA write permission (`authored_by == 'visual-qa'` or legacy alias `'qa-inspector'`).
    - Cross-variant reviewer guard (`gemini-4-hydrogen-xhigh` / non-Neon) when issuing `PASS`.
    - SHA-256 binding to current `01_storyboard/frames/*` (and `00_previz/previz_manifest.json`
      when Q6 dual-layer Blender Previz + Slim Anchor Gate 2 is used) so post-QA edits invalidate stale PASSes.
    """
    actor = resolve_employee_id(str(authored_by or "").strip())
    if actor != "visual-qa":
        raise SingleWriterViolationError(
            f"GATE2_QA_WRITER_VIOLATION: only 'visual-qa' (Dept 4 READ-ONLY) may issue "
            f"{STORYBOARD_QA_REL.as_posix()}, got {authored_by!r}."
        )
    check_single_writer_permission(actor, STORYBOARD_QA_REL.as_posix(), raise_on_violation=True)

    norm_status = str(status or "").strip().upper()
    if norm_status not in {"PASS", "FAIL", "REVIEW_REQUIRED"}:
        raise ValueError(f"Invalid Storyboard QA status {status!r}; expected PASS, FAIL, or REVIEW_REQUIRED.")

    if norm_status == "PASS" and not _is_cross_variant_qa_model(reviewer_model):
        raise HandoffIntegrityError(
            f"SELF_CONFIRMATION_QA_BLOCKED: Gate 2 PASS requires an independent cross-variant Gemini QA "
            f"model (e.g. 'gemini-4-hydrogen-xhigh'), got {reviewer_model!r}."
        )

    proj = Path(project_dir)
    frames_digest, frame_count = compute_storyboard_frames_digest(proj)
    previz_digest, previz_count = compute_previz_manifest_digest(proj)
    unique_inspected = sorted({str(s).strip() for s in inspected_shot_ids if str(s).strip()})
    unique_previz = sorted({str(s).strip() for s in previz_inspected_shot_ids if str(s).strip()})
    defect_list = [dict(d) for d in defects]

    if norm_status == "PASS":
        if defect_list:
            raise HandoffIntegrityError("GATE2_QA_DEFECTS_PRESENT: cannot record PASS with non-empty defects.")
        if frame_count <= 0 or len(unique_inspected) < frame_count:
            raise HandoffIntegrityError(
                f"GATE2_BLIND_QA_BLOCKED: inspected {len(unique_inspected)}/{frame_count} frames; "
                "all Storyboard frames must be inspected before PASS."
            )
        if previz_count > 0 and unique_previz and len(unique_previz) < previz_count:
            raise HandoffIntegrityError(
                f"GATE2_PREVIZ_BLIND_QA_BLOCKED: inspected {len(unique_previz)}/{previz_count} Blender previz shots; "
                "all Annotated Previz shots must be inspected before PASS."
            )

    body: dict[str, Any] = {
        "schema_version": "1.0.0",
        "gate": "gate2_storyboard_qa",
        "status": norm_status,
        "authored_by": actor,
        "reviewer_model": str(reviewer_model).strip(),
        "contract_hash": _read_contract_hash_if_present(proj),
        "frames_digest": frames_digest,
        "frame_count": frame_count,
        "inspected_count": len(unique_inspected),
        "inspected_shot_ids": unique_inspected,
        "raccord_strips_checked": int(raccord_strips_checked),
        "defect_count": len(defect_list),
        "defects": defect_list,
        "summary": str(summary or "").strip(),
        "audited_at": _utc_now(),
    }
    if previz_count > 0 and unique_previz:
        body["gate2_mode"] = "previz_hybrid_dual_layer"
        body["previz_manifest_sha256"] = previz_digest
        body["previz_shot_count"] = previz_count
        body["previz_inspected_count"] = len(unique_previz)
        body["previz_inspected_shot_ids"] = unique_previz
    body["report_sha256"] = _sha256_json(body)
    _atomic_write_json(proj / STORYBOARD_QA_REL, body)
    return body


def verify_storyboard_qa_report(
    project_dir: Path | str,
    *,
    expected_shot_count: int | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify whether Dept 4's independent Gate-2 Storyboard QA receipt is valid, fresh, and PASS."""
    proj = Path(project_dir)
    p = proj / STORYBOARD_QA_REL
    if not p.is_file():
        return False, "MISSING_GATE2_STORYBOARD_QA_REPORT", None

    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return False, "CORRUPT_GATE2_STORYBOARD_QA_REPORT", None

    if not isinstance(raw, Mapping):
        return False, "INVALID_GATE2_STORYBOARD_QA_REPORT", None

    copy_body = dict(raw)
    claimed_sha = str(copy_body.pop("report_sha256", ""))
    if not claimed_sha or claimed_sha != _sha256_json(copy_body):
        return False, "GATE2_STORYBOARD_QA_TAMPERED", dict(raw)

    raw_author = str(raw.get("authored_by") or "").strip()
    if resolve_employee_id(raw_author) != "visual-qa":
        return False, "GATE2_STORYBOARD_QA_WRONG_AUTHOR", dict(raw)

    if not _is_cross_variant_qa_model(str(raw.get("reviewer_model") or "")):
        return False, "SELF_CONFIRMATION_QA_BLOCKED", dict(raw)

    if str(raw.get("status") or "").strip().upper() != "PASS" or int(raw.get("defect_count") or 0) > 0:
        return False, f"GATE2_STORYBOARD_QA_{str(raw.get('status') or 'FAIL').upper()}", dict(raw)

    cur_digest, cur_count = compute_storyboard_frames_digest(proj)
    if cur_count <= 0 or cur_digest != str(raw.get("frames_digest") or ""):
        return False, "GATE2_STORYBOARD_QA_STALE_FRAMES", dict(raw)

    is_hybrid = str(raw.get("gate2_mode") or "") == "previz_hybrid_dual_layer"
    if is_hybrid:
        cur_p_sha, cur_p_cnt = compute_previz_manifest_digest(proj)
        if cur_p_cnt <= 0 or cur_p_sha != str(raw.get("previz_manifest_sha256") or ""):
            return False, "GATE2_PREVIZ_QA_STALE_MANIFEST", dict(raw)
        if int(raw.get("previz_inspected_count") or 0) < cur_p_cnt:
            return False, "GATE2_PREVIZ_BLIND_QA_BLOCKED", dict(raw)
        # Supports BOTH legacy Q6 (all shots previz + slim anchors) AND Selective Blender Previz PA3
        # (subset of N selective 3D previz shots + full 100% Storyboard frames = expected_shot_count).
        if expected_shot_count is not None and max(cur_count, cur_p_cnt) < int(expected_shot_count):
            return False, f"GATE2_PREVIZ_INCOMPLETE_{max(cur_count, cur_p_cnt)}_OF_{expected_shot_count}", dict(raw)
    else:
        if expected_shot_count is not None and cur_count < int(expected_shot_count):
            return False, f"GATE2_STORYBOARD_INCOMPLETE_{cur_count}_OF_{expected_shot_count}", dict(raw)

    if int(raw.get("inspected_count") or 0) < cur_count:
        return False, "GATE2_BLIND_QA_BLOCKED", dict(raw)

    open_tickets = [
        t for t in load_rework_tickets(proj)
        if str(t.get("status") or "").upper() in {"OPEN", "ESCALATED_TO_EP"}
    ]
    if open_tickets:
        return False, f"OPEN_REWORK_TICKETS:{len(open_tickets)}", dict(raw)

    return True, "PASS", dict(raw)


# =============================================================================
# 7. Scoped Worker Brief Generator (100% READ-ONLY, Lessons-Capped)
# =============================================================================

_MAX_LESSONS_BULLETS = 10
_MAX_LESSONS_CHARS = 1200
_PROJECT_HEADER_RE = re.compile(r"^##\s*\[PROJECT:\s*([^\]]+)\]\s*$", re.IGNORECASE)
_STUDIO_HEADER_RE = re.compile(r"^##\s*\[STUDIO\]\s*$", re.IGNORECASE)
_ANY_H2_RE = re.compile(r"^##\s+")
_BULLET_LINE_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")

_ROLE_READ_INPUTS: dict[str, tuple[str, ...]] = {
    "screenwriter": ("AGENTS.md", "concept_*.md", "concept_*.json"),
    "director-dp": ("production_contract.json", "story_bible_*.md", "screenplay_*.md"),
    "art-designer": ("production_contract.json", "cinematography_plan.json", "cinematography_plan_v4.json", "00_previz/*", "story_bible_*.md"),
    "sound-architect": ("production_contract.json", "cinematography_plan.json", "screenplay_*.md"),
    "previz-artist": (
        "production_contract.json",
        "cinematography_plan.json",
        "cinematography_plan_v4.json",
        "compiled_prompts.json",
        "06_qa_reports/rework_tickets.json",
    ),
    "set-producer": (
        "production_contract.json",
        "cinematography_plan.json",
        "compiled_prompts.json",
        "00_previz/*",
        "reference_specs.json",
        "storyboard_specs.json",
        "department_handoff.json",
    ),
    "gen-operator": (
        "browser_sandbox/references/*",
        "00_previz/*",
        "00_references/ref_manifest.json",
        "compiled_prompts.json",
        "storyboard_specs.json",
        "03_raw_clips/batch_checkpoint.json",
    ),
    "audio-engineer": (
        "production_contract.json",
        "sound_blueprint.json",
        "03_raw_clips/*.mp4",
        "03_raw_clips/scene_*/*.mp4",
        "department_handoff.json",
    ),
    "film-editor": (
        "production_contract.json",
        "cinematography_plan.json",
        "sound_blueprint.json",
        "03_raw_clips/*.mp4",
        "03_raw_clips/scene_*/*.mp4",
        "04_audio/*",
    ),
    "vfx-repair-artist": (
        "production_contract.json",
        "03_raw_clips/*.mp4",
        "03_raw_clips/scene_*/*.mp4",
        "05_master/edl.json",
        "05_master/edit_decision_list.json",
        "06_qa_reports/*",
    ),
    "di-colorist": (
        "production_contract.json",
        "sound_blueprint.json",
        "03_raw_clips/*.mp4",
        "03_raw_clips/scene_*/*.mp4",
        "03_repaired_clips/*",
        "04_audio/*",
        "05_master/edl.json",
        "05_master/edit_decision_list.json",
    ),
    "visual-qa": (
        "production_contract.json",
        "cinematography_plan.json",
        "00_previz/*",
        "00_references/*",
        "01_storyboard/*",
        "03_raw_clips/*",
        "03_repaired_clips/*",
        "05_master/*",
        "department_handoff.json",
    ),
    "audio-blackbox-qa": (
        "production_contract.json",
        "cinematography_plan.json",
        "sound_blueprint.json",
        "03_raw_clips/*",
        "04_audio/*",
        "05_master/*",
        "06_qa_reports/gate2_storyboard_qa.json",
        "06_qa_reports/gate4_atomic_qc.json",
        "department_handoff.json",
    ),
    "studio-monitor": (
        "department_handoff.json",
        "03_raw_clips/batch_checkpoint.json",
        "06_qa_reports/rework_tickets.json",
    ),
}

_ROLE_DONE_WHEN: dict[str, tuple[str, ...]] = {
    "screenwriter": (
        "production_contract.json exists and passes validate_contract() with exact integer 24fps frames",
        "audit_pacing_and_dead_air() and audit_dramaturgy_and_subtext() report 0 blocking leaks/cliches",
        "story_bible_*.md and screenplay_*.md match contract dialogue manifest 1:1",
    ),
    "director-dp": (
        "cinematography_plan.json (and/or cinematography_plan_v4.json) generated with 74-move registry & 4-style budgets",
        "audit_cinematography_variety() and SpatialContinuityEngine.validate_plan() pass",
        "compiled_prompts.json has 0 lint_prompt_contradictions() errors, <300 words/shot, and strict voice_accent_lock",
    ),
    "art-designer": (
        "reference_specs.json locks distinct cast silhouettes & separate Axis_A / Axis_B 180-deg location refs",
        "storyboard_specs.json injects geometric_affordance + 3-Layer Depth & passes lint_storyboard_start_frame_prompt()",
        "Optional preprod exports saved under 06_preprod_exports/ with zero edits to production_contract.json",
    ),
    "sound-architect": (
        "sound_blueprint.json saved atomically via save_sound_blueprint() with valid blueprint_sha256",
        "Multi-act score map (>=7.5 dB dynamic range, anti-loop) + intentional_silence_pockets + SCENE_ROOM_PRESETS locked",
        "Dialogue-First target locked (SNR +8..+12 dB, BGM bed >= -27 dBFS outside silence_pockets, true peak <= -1.5 dBTP)",
    ),
    "previz-artist": (
        "Step 1 Previz only (build simple set once/scene, 16:9 24fps focal/height, export & inspect t0/t50/t100 via audit_previz_geometry_safety; skip static/portrait shots -> muse_pure_direct; D:\\ cache only)",
        "Step 2 Locked-Frame prompt separates Blender t0 (layout/cam/light) + Char Ref (face/wardrobe) + Loc Ref (walls/furniture); verify smooth surfaces, closed lips, eyeline before Step 3",
        "Step 3 I2V strictly uses 1 locked frame ONLY (0 extra refs, never Blender+refs straight to video), pure screen-space 0%/50%/100% bounds (0 dx/dy/dz), 1920x1080 & 'strictly' duration; Step 4 ffprobe + 0%/50%/90% non-destructive decision gate",
    ),
    "set-producer": (
        "evaluate_provider_batch_readiness() returns APPROVED_FOR_BATCH (ASCII filenames, 0 CAST_LOOKALIKE_COLLISION)",
        "Pairwise Raccord strips (01_storyboard/raccord_strips/*) + 01_storyboard/index.html built for Dept 4 Gate-2 QA",
        "03_raw_clips/batch_checkpoint.json tracks MD5-verified batches and department_handoff.json signed after EP gate",
    ),
    "gen-operator": (
        "4-Account Playwright Pool (MultiAccountMusePool) preferred, or 1-Chrome fallback (Muse Mode A Zero-Upload / Google Flow Agent OFF & 6 settings verified)",
        "Step 3 I2V attaches strictly 1 approved locked frame only (0 extra refs, never direct Blender+refs to video); media written exclusively to 00_references/, 01_storyboard/frames/, 03_raw_clips/",
        "Zero overwrites of manifests, contact sheets, or checkpoints owned by 2.1 set-producer; preserve clips intact for Step 4 decision gate",
    ),
    "audio-engineer": (
        "48kHz clean dialogue isolated via Demucs htdemucs (no pumping noise-gate) under 04_audio/",
        "Cast + *_VO timbre unified with Seed-VC Speech (f0_condition=False, 0ms drift, no PitchShift > +/-1.5st)",
        "audit_bgm_loop_fatigue(strict=True) and audit_cast_voice_consistency() pass; pre-AAC ceiling <= -2.15 dBTP",
    ),
    "film-editor": (
        "05_master/edl.json (or edit_decision_list.json) built with adaptive_rhythm_trim & 0.0ms-drift J/L-cuts",
        "Netflix-compliant 05_master/*.srt (<=42 chars/line, <=20 CPS, no speaker prefixes) validated",
        "05_master/*.otio and 05_master/*.fcpxml exported with opening_title_card.png / end_card_timings.json",
    ),
    "vfx-repair-artist": (
        "Stage 0 hardware probe logged under 07_hollywood_audit/stage_0_* (heavy caches strictly on D:\\AI_Cinema_Arsenal\\)",
        "Either repaired clips saved to 03_repaired_clips/*.mp4 / colab_offload jobs OR explicit 03_repaired_clips/vfx_triage_receipt.json written when 0 repairs needed",
        "Live-action upscales use cinema_live_action profile (never realesr-animevideov3); heavy >14GB models routed to Colab 16GB+",
    ),
    "di-colorist": (
        "05_master/*_MASTER.mp4 rendered with CIE L*a*b* match, 35mm Kodak 2383 + RGB Halation, BT.709 color tags",
        "Dialogue-First mix verified (no dynaudnorm, SNR +8..+12 dB, post-AAC <= -1.50 dBTP, -16.0 LUFS)",
        "05_master/master_assembly_manifest.json / render_manifest.json & 07_hollywood_audit/stage_1_* written",
    ),
    "visual-qa": (
        "100% READ-ONLY on 00_previz and 00_references..05_master; cross-variant Hydrogen XHigh model verified (zero Neon self-QA)",
        "Gate 2 Storyboard & Previz QA sealed in 06_qa_reports/gate2_storyboard_qa.json (SHA-256 frames + previz manifest)",
        "Gate 4 Atomic 5-timestamp visual/perspective QC (06_qa_reports/gate4_atomic_qc.json) & Stage 2 receipt completed; geometry defects routed via create_rework_ticket() to 1.5 previz-artist",
    ),
    "audio-blackbox-qa": (
        "100% READ-ONLY on 00_previz and 00_references..05_master; cross-variant Hydrogen XHigh model verified (zero Neon self-QA)",
        "Direct Master MP4 ASR 100% dialogue check + QA_06G + post-AAC QA_07 (<= -1.50 dBTP) + Black-Box rea-video (QA_12) + full audio listen completed",
        "Inspection Pack (06_qa_reports/inspection_pack/*), blackbox_audit_report.json, release_decision.json & Stage 4 receipt prepared for human-only EP signature",
    ),
    "studio-monitor": (
        "Zero project files modified (0 write permissions); Swarm board & FSM state transitions monitored cleanly",
        "Stalls/quota blocks detected early and Pure-Gemini fallback models coordinated via studio_floor_state.json",
        "Handoff readiness & open rework escalations reported accurately to coordinator / EP",
    ),
}


def _resolve_effective_model(spec: Mapping[str, Any], studio_root: Path | None) -> tuple[str, str]:
    """Read-only lookup of Pure-Gemini model override from studio_floor_state.json."""
    state_candidates: list[Path] = []
    if studio_root is not None:
        state_candidates.append(studio_root / "data" / "studio_floor_state.json")
    else:
        try:
            from . import config as cfg

            state_candidates.append(Path(cfg.DATA_DIR) / "studio_floor_state.json")
        except Exception:
            pass
        state_candidates.append(Path(__file__).resolve().parent.parent / "data" / "studio_floor_state.json")

    for st_path in state_candidates:
        if not st_path.is_file():
            continue
        try:
            data = json.loads(st_path.read_text(encoding="utf-8"))
            overrides_map = (data.get("model_overrides") or {}) if isinstance(data, Mapping) else {}
            ov = overrides_map.get(spec["id"])
            if ov is None:
                for legacy_id, canon_id in LEGACY_EMPLOYEE_ALIASES.items():
                    if canon_id == spec["id"] and legacy_id in overrides_map:
                        ov = overrides_map.get(legacy_id)
                        break
            if isinstance(ov, Mapping):
                m = str(ov.get("model") or "").strip()
                low = m.lower()
                if m and "claude" not in low and "gpt" not in low:
                    m_short = str(ov.get("model_short") or spec.get("model_short") or m)
                    return m, m_short
        except Exception:
            continue
    return str(spec["model"]), str(spec.get("model_short") or spec["model"])


def _extract_scoped_lessons(
    project_dir: Path,
    project_slug: str,
    studio_lessons_file: Path,
) -> tuple[list[str], str]:
    """Extract lessons strictly scoped to `project_slug` first, then `## [STUDIO]`.

    Never bleeds unrelated `## [PROJECT: <other>]` sections; hard-capped at
    <= 10 bullets AND <= 1,200 characters.
    """
    slug_low = project_slug.strip().lower()
    project_bullets: list[str] = []
    studio_bullets: list[str] = []

    def _parse_file(path: Path, *, is_project_local: bool) -> None:
        if not path.is_file():
            return
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return

        # Section scope: "project" | "studio" | "foreign" | "other"
        scope = "project" if is_project_local else "other"
        for raw_line in lines:
            stripped = raw_line.strip()
            m_proj = _PROJECT_HEADER_RE.match(stripped)
            if m_proj:
                sec_slug = m_proj.group(1).strip().lower()
                scope = "project" if (slug_low and sec_slug == slug_low) else "foreign"
                continue
            if _STUDIO_HEADER_RE.match(stripped):
                scope = "project" if is_project_local else "studio"
                continue
            if _ANY_H2_RE.match(stripped):
                scope = "project" if is_project_local else "other"
                continue

            if scope in ("foreign", "other"):
                continue
            m_bul = _BULLET_LINE_RE.match(raw_line)
            if not m_bul:
                continue
            text = " ".join(m_bul.group(1).split())
            if not text:
                continue
            if scope == "project":
                project_bullets.append(text)
            elif scope == "studio":
                studio_bullets.append(text)

    if project_dir.is_dir():
        _parse_file(project_dir / "LESSONS_LEARNED.md", is_project_local=True)
    _parse_file(studio_lessons_file, is_project_local=False)

    # Deduplicate preserving strict project-first -> studio-fallback priority
    ordered: list[str] = []
    seen: set[str] = set()
    for item in (*project_bullets, *studio_bullets):
        key = item.lower()
        if key not in seen:
            seen.add(key)
            ordered.append(item)

    capped: list[str] = []
    used_chars = 0
    for item in ordered:
        if len(capped) >= _MAX_LESSONS_BULLETS:
            break
        sep = 1 if capped else 0
        line_len = 2 + len(item) + sep  # "- " + text + optional "\n"
        if used_chars + line_len <= _MAX_LESSONS_CHARS:
            capped.append(item)
            used_chars += line_len
        else:
            remaining = _MAX_LESSONS_CHARS - used_chars - sep - 2
            if remaining >= 24:
                capped.append(item[: remaining - 3].rstrip() + "...")
                used_chars = _MAX_LESSONS_CHARS
            break

    rendered = "\n".join(f"- {b}" for b in capped)
    return capped, rendered


def build_worker_brief(
    employee_id: str,
    project_dir: Path | str,
    *,
    studio_root: Path | str | None = None,
    lessons_path: Path | str | None = None,
) -> dict[str, Any]:
    """Assemble a 100% READ-ONLY, scoped execution brief for one of the 14 studio employees."""
    spec = get_employee_spec(employee_id)
    proj = Path(project_dir)
    project_id = proj.name
    project_exists = proj.is_dir()

    s_root_explicit = Path(studio_root) if studio_root is not None else None
    s_root = s_root_explicit if s_root_explicit is not None else Path(__file__).resolve().parent.parent

    eff_model, eff_model_short = _resolve_effective_model(spec, s_root_explicit)

    role_refs: list[dict[str, Any]] = []
    for ref_rel in spec.get("role_references") or []:
        norm_ref = _norm_rel(str(ref_rel))
        abs_p = (s_root / norm_ref).resolve()
        role_refs.append(
            {
                "rel_path": norm_ref,
                "abs_path": str(abs_p),
                "exists": abs_p.is_file(),
            }
        )

    own_writes = list(spec.get("write_patterns") or [])
    forbidden_set: set[str] = set()
    for other in EMPLOYEE_ROSTER:
        if other["id"] == spec["id"]:
            continue
        for pat in other.get("write_patterns") or []:
            forbidden_set.add(str(pat))
    if spec["room"] == "d4":
        forbidden_set.update(
            {
                "00_previz/*",
                "00_references/*",
                "01_storyboard/*",
                "03_raw_clips/*",
                "04_audio/*",
                "05_master/*",
            }
        )
    forbidden_paths = sorted(forbidden_set)

    # Predecessor handoff status (never fatal on unsigned or missing project)
    room = str(spec["room"])
    room_idx = DEPARTMENT_ORDER.index(room) if room in DEPARTMENT_ORDER else 0
    if room_idx == 0:
        predecessor_handoff: dict[str, Any] = {
            "predecessor_dept": None,
            "status": "NO_PREDECESSOR",
            "verified": True,
            "handoff_sha256": "",
            "contract_hash": "",
            "signed_at": None,
            "signed_by": None,
            "detail": "Department d1 is the initial pre-production stage (no upstream handoff required).",
            "signed_files": [],
        }
    else:
        prev_dept = DEPARTMENT_ORDER[room_idx - 1]
        manifest = load_handoff_manifest(proj) if project_exists else {"handoffs": {}, "ep_gates": {}}
        prev_rec = (manifest.get("handoffs") or {}).get(prev_dept) or {}
        handoff_sha256 = str(prev_rec.get("handoff_sha256") or "")
        contract_hash = str(prev_rec.get("contract_hash") or "")
        signed_at = prev_rec.get("signed_at")
        signed_by = prev_rec.get("signed_by")
        signed_files = [
            str(f.get("rel_path", ""))
            for f in (prev_rec.get("files") or [])
            if isinstance(f, Mapping) and f.get("rel_path")
        ]
        if not project_exists:
            predecessor_handoff = {
                "predecessor_dept": prev_dept,
                "status": "PROJECT_NOT_CREATED",
                "verified": False,
                "handoff_sha256": "",
                "contract_hash": "",
                "signed_at": None,
                "signed_by": None,
                "detail": f"Project directory '{proj}' does not exist yet; predecessor '{prev_dept}' handoff is unsigned.",
                "signed_files": [],
            }
        else:
            try:
                verify_department_handoff(proj, target_dept=room, require_ep_gate=True)
                predecessor_handoff = {
                    "predecessor_dept": prev_dept,
                    "status": "VERIFIED",
                    "verified": True,
                    "handoff_sha256": handoff_sha256,
                    "contract_hash": contract_hash,
                    "signed_at": signed_at,
                    "signed_by": signed_by,
                    "detail": f"Predecessor '{prev_dept}' SHA-256 chain & EP gate verified.",
                    "signed_files": signed_files,
                }
            except HandoffIntegrityError as exc:
                predecessor_handoff = {
                    "predecessor_dept": prev_dept,
                    "status": "UNVERIFIED",
                    "verified": False,
                    "handoff_sha256": handoff_sha256,
                    "contract_hash": contract_hash,
                    "signed_at": signed_at,
                    "signed_by": signed_by,
                    "detail": str(exc),
                    "signed_files": signed_files,
                }

    lessons_file = Path(lessons_path) if lessons_path is not None else (s_root / "LESSONS_LEARNED.md")
    lessons_bullets, lessons_text = _extract_scoped_lessons(proj, project_id, lessons_file)

    read_inputs = list(_ROLE_READ_INPUTS.get(spec["id"], ()))
    done_when = list(_ROLE_DONE_WHEN.get(spec["id"], ()))
    skills = list(spec.get("skills") or [])
    tools_and_mcp = list(spec.get("tools_and_mcp") or [])

    handoff_md_lines = [
        f"- **Predecessor:** `{predecessor_handoff['predecessor_dept']}` — `{predecessor_handoff['status']}` ({predecessor_handoff['detail']})",
    ]
    if predecessor_handoff.get("handoff_sha256"):
        handoff_md_lines.append(
            f"- **Predecessor SHA-256:** `{predecessor_handoff['handoff_sha256']}` "
            f"(signed_by=`{predecessor_handoff.get('signed_by') or ''}`, signed_at=`{predecessor_handoff.get('signed_at') or ''}`)"
        )
    if predecessor_handoff.get("contract_hash"):
        handoff_md_lines.append(f"- **Contract Hash:** `{predecessor_handoff['contract_hash']}`")

    md_lines = [
        f"# Worker Brief — {spec['code']} {spec['short']} (`{spec['id']}`)",
        f"- **Role:** {spec['role']} (Room `{room}`, Wave `{spec['wave']}`)",
        f"- **Model:** `{eff_model}` ({eff_model_short})",
        f"- **Project:** `{project_id}` (`{proj}`, exists={project_exists})",
        f"- **Skills:** {', '.join(skills) if skills else 'none'}",
        f"- **Tools & MCP:** {', '.join(tools_and_mcp) if tools_and_mcp else 'none'}",
        "",
        "## Specialist Role Playbooks",
        *[f"- `{r['rel_path']}` (exists={r['exists']})" for r in role_refs],
        "",
        "## Upstream Read Inputs",
        *([f"- `{p}`" for p in read_inputs] or ["- none"]),
        "",
        "## Exclusive Single-Writer Ownership (`write_patterns`)",
        *([f"- `{p}`" for p in own_writes] or ["- READ-ONLY (0 write permissions)"]),
        "",
        "## Predecessor Handoff Gate",
        *handoff_md_lines,
        "",
        "## Done When (Verifiable Disk Checklist)",
        *[f"- [ ] {item}" for item in done_when],
    ]
    if lessons_bullets:
        md_lines.extend(["", "## Scoped Lessons Learned", lessons_text])

    brief_markdown = "\n".join(md_lines).strip() + "\n"

    return {
        "employee_id": spec["id"],
        "code": spec["code"],
        "short": spec["short"],
        "role": spec["role"],
        "room": room,
        "wave": spec["wave"],
        "model": eff_model,
        "model_short": eff_model_short,
        "project_id": project_id,
        "project_dir": str(proj),
        "project_exists": project_exists,
        "skills": skills,
        "tools_and_mcp": tools_and_mcp,
        "role_references": role_refs,
        "read_inputs": read_inputs,
        "write_patterns": own_writes,
        "forbidden_paths": forbidden_paths,
        "predecessor_handoff": predecessor_handoff,
        "done_when": done_when,
        "lessons_learned": lessons_bullets,
        "lessons_learned_text": lessons_text,
        "brief_markdown": brief_markdown,
    }
