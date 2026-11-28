"""Wave 6C — Autonomous Department Dispatcher ("Tự Giác Dậy Làm").

Inspects a project's real on-disk state (`production_contract.json`, `cinematography_plan.json`,
`department_handoff.json`, `00_previz/`, `00_references/`, `01_storyboard/`, `03_raw_clips/`,
`04_audio/`, `05_master/`, `06_qa_reports/rework_tickets.json`) and deterministically computes:
- Which department / wave (`1A`, `1B`, selective `1C`, `d2`, `d3`, `d4`, `ep_gate`, or `complete`) comes next.
- Exactly which employees (14-staff roster: `5 + 2 + 4 + 3`) must wake up from sleep/idle and walk to their desks.
- Whether a human Executive Producer approval gate or escalated rework decision is blocking progress.
- Never triggers paid API calls (`allow_paid_calls=False`) and never mutates `output/*` during inspection.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from . import config as cfg
from .dept_handoff import (
    compute_storyboard_frames_digest,
    get_pending_shots_for_resume,
    load_batch_checkpoint,
    load_handoff_manifest,
    load_rework_tickets,
    resolve_employee_id,
    verify_storyboard_qa_report,
)
from .events import EventHub, hub as default_hub
from .studio_floor import (
    build_studio_floor_snapshot,
    report_employee_status,
    sanitize_project_slug,
)

__all__ = [
    "compute_next_department_dispatch",
    "auto_wake_next_department",
]


def _has_any_files(directory: Path, pattern: str = "*") -> bool:
    if not directory.is_dir():
        return False
    return any(p.is_file() for p in directory.glob(pattern))


def _latest_mtime(directory: Path, pattern: str = "*") -> float:
    if not directory.is_dir():
        return 0.0
    newest = 0.0
    for p in directory.glob(pattern):
        if not p.is_file():
            continue
        try:
            mt = float(p.stat().st_mtime)
        except OSError:
            continue
        if mt > newest:
            newest = mt
    return newest


_BLENDER_WIDE_OR_SPATIAL_SIZES: frozenset[str] = frozenset(
    {
        "wide",
        "extreme_wide",
        "establishing",
        "full_shot",
        "two_shot",
        "depth_two_shot",
        "three_shot",
        "depth_three_shot",
        "medium_wide",
        "dirty_ots",
        "over_the_shoulder",
    }
)
_BLENDER_STATIC_PORTRAIT_SIZES: frozenset[str] = frozenset(
    {"close_up", "medium_close_up", "extreme_close_up", "insert", "medium"}
)
_BLENDER_PRECISION_MOTION_TOKENS: tuple[str, ...] = (
    "push_in",
    "dolly",
    "orbit",
    "arc",
    "tracking",
    "truck",
    "crane",
    "parallax",
    "pedestal",
    "follow",
    "foreground_reveal",
    "whip_pan",
    "boom",
    "jib",
)
_BLENDER_ARCHITECTURAL_CUES: tuple[str, ...] = (
    "street",
    "city",
    "urban",
    "downtown",
    "architecture",
    "architectural",
    "building",
    "skyscraper",
    "facade",
    "corridor",
    "hallway",
    "plaza",
    "staircase",
    "courtyard",
    "alley",
    "avenue",
    "boulevard",
    "bridge",
    "station",
    "cathedral",
    "rooftop",
    "archway",
    "columns",
    "pillars",
    "complex interior",
)


def _fallback_shot_requires_blender(
    shot: Mapping[str, Any],
    scene_shot_counts: Mapping[str, int],
) -> tuple[bool, str]:
    """Strict selective Blender Previz check matching studio.blender_previz 4-trigger policy."""
    if bool(shot.get("force_blender_previz")) or bool(shot.get("geometry_rework_lock")):
        return True, "explicit_blender_override"

    shot_size = str(shot.get("shot_size") or shot.get("shot_size_v4") or "").strip().lower()
    raw_cam = shot.get("camera_movement")
    if isinstance(raw_cam, Mapping):
        move_id = str(raw_cam.get("movement_id") or "").strip().lower()
    else:
        move_id = str(raw_cam or shot.get("movement_id") or shot.get("camera") or "").strip().lower()

    if any(tok in move_id for tok in _BLENDER_PRECISION_MOTION_TOKENS):
        return True, f"precision_camera_motion:{move_id}"

    cam_cont = shot.get("camera_continuity")
    mobile_staging = bool(shot.get("mobile_staging")) or (
        isinstance(cam_cont, Mapping) and bool(cam_cont.get("mobile_staging"))
    )
    if mobile_staging:
        return True, "katz_mobile_staging"

    text_blob = " ".join(
        str(shot.get(k) or "")
        for k in ("scene_context", "story_beat", "action", "location", "setting", "prompt")
    ).lower()
    has_complex_arch = any(cue in text_blob for cue in _BLENDER_ARCHITECTURAL_CUES)
    if has_complex_arch and shot_size in _BLENDER_WIDE_OR_SPATIAL_SIZES:
        return True, f"complex_perspective_shot:{shot_size}"

    scene_id = str(shot.get("scene_id") or shot.get("scene_num") or "").strip()
    if scene_id and int(scene_shot_counts.get(scene_id, 0)) >= 3 and has_complex_arch and shot_size not in _BLENDER_STATIC_PORTRAIT_SIZES:
        return True, f"multi_shot_spatial_scene:{scene_id}"

    return False, "muse_pure_direct"


def _detect_shots_requiring_blender(proj: Path) -> list[dict[str, str]]:
    """Inspect cinematography_plan.json (read-only) for shots requiring Selective Blender Previz (Wave 1C)."""
    plan_path = proj / "cinematography_plan.json"
    if not plan_path.is_file():
        plan_path = proj / "cinematography_plan_v4.json"
    if not plan_path.is_file():
        return []
    try:
        raw = json.loads(plan_path.read_text(encoding="utf-8"))
    except Exception:
        return []

    if isinstance(raw, Mapping):
        shots = raw.get("shots") or []
    elif isinstance(raw, list):
        shots = raw
    else:
        shots = []
    if not isinstance(shots, list) or not shots:
        return []

    scene_shot_counts: dict[str, int] = {}
    for sh in shots:
        if isinstance(sh, Mapping):
            sc = str(sh.get("scene_id") or sh.get("scene_num") or "").strip()
            if sc:
                scene_shot_counts[sc] = scene_shot_counts.get(sc, 0) + 1

    try:
        from .blender_previz import shot_requires_blender as _blender_router_check
    except Exception:
        _blender_router_check = None

    needed: list[dict[str, str]] = []
    for idx, sh in enumerate(shots, start=1):
        if not isinstance(sh, Mapping):
            continue
        shot_id = str(sh.get("shot_id") or f"SH{idx:02d}").strip()
        needs = False
        reason = ""
        if _blender_router_check is not None:
            try:
                needs, reason = _blender_router_check(
                    sh,
                    scene_shot_counts=scene_shot_counts,
                    skip_static_cameras=True,
                )
            except Exception:
                needs, reason = _fallback_shot_requires_blender(sh, scene_shot_counts)
        else:
            needs, reason = _fallback_shot_requires_blender(sh, scene_shot_counts)
        if needs:
            needed.append({"shot_id": shot_id, "reason": str(reason or "blender_previz")})
    return needed


def _has_vfx_triage_done(proj: Path) -> bool:
    """Return True when 3.3 vfx-repair-artist has completed triage, local repair, or Colab offload."""
    return (
        (proj / "03_repaired_clips" / "vfx_triage_receipt.json").is_file()
        or _has_any_files(proj / "03_repaired_clips", "*.mp4")
        or (proj / "07_hollywood_audit" / "stage_3_receipt.json").is_file()
        or _has_any_files(proj / "colab_offload", "*")
        or _has_any_files(proj / "07_hollywood_audit" / "colab_offload_jobs", "*")
    )


def compute_next_department_dispatch(
    project_dir: Path | str,
    *,
    strict_gate4_before_dept3: bool = False,
) -> dict[str, Any]:
    """Read-only decision engine determining which employees should wake up next."""
    proj = Path(project_dir)
    project_id = proj.name

    manifest = load_handoff_manifest(proj)
    ep_gates = manifest.get("ep_gates") or {}
    handoffs = manifest.get("handoffs") or {}
    reworks = load_rework_tickets(proj)

    # Priority 1: Escalated rework tickets (>2 rounds) require human EP decision first
    escalated = [t for t in reworks if str(t.get("status", "")).upper() == "ESCALATED_TO_EP"]
    if escalated:
        first = escalated[0]
        return {
            "project_id": project_id,
            "stage": "ep_rework_escalation",
            "dept_id": "d4",
            "requires_ep_action": True,
            "ep_gate": None,
            "use_swarm": False,
            "wake_employees": ["visual-qa", "audio-blackbox-qa", "studio-monitor"],
            "summary": (
                f"Cần Giám Đốc quyết định phiếu {first.get('ticket_id')} ({first.get('defect_code')}) "
                f"đã vượt trần {first.get('max_rounds', 2)} vòng sửa."
            ),
            "auto_prompt": (
                f"Trình Giám Đốc quyết định phương án cho phiếu vượt trần {first.get('ticket_id')} "
                f"tại dự án output\\{project_id}\\."
            ),
            "blocking_tickets": escalated,
        }

    # Priority 2: Open rework tickets -> wake the exact responsible employee immediately!
    open_reworks = [t for t in reworks if str(t.get("status", "")).upper() == "OPEN"]
    if open_reworks:
        targets = sorted(
            {
                resolve_employee_id(str(t.get("target_employee", "")))
                for t in open_reworks
                if t.get("target_employee")
            }
        )
        depts = sorted({str(t.get("target_dept", "")) for t in open_reworks if t.get("target_dept")})
        primary_dept = depts[0] if depts else "d3"
        return {
            "project_id": project_id,
            "stage": "rework_fix",
            "dept_id": primary_dept,
            "requires_ep_action": False,
            "ep_gate": None,
            "use_swarm": len(targets) > 1 and primary_dept == "d1",
            "wake_employees": targets,
            "summary": f"Tự giác sửa {len(open_reworks)} phiếu trả bài mở giao cho: {', '.join(targets)}.",
            "auto_prompt": (
                f"Xử lý {len(open_reworks)} phiếu trả bài trong output\\{project_id}\\06_qa_reports\\rework_tickets.json "
                f"bởi {', '.join(targets)} rồi bàn giao lại cho Phòng 4 (4.1 visual-qa / 4.2 audio-blackbox-qa)."
            ),
            "blocking_tickets": open_reworks,
        }

    # Priority 3: Check progression through P1 (1A -> 1B -> selective 1C) -> EP Concept -> P2 -> P3 -> P4 -> EP Release
    has_contract = (proj / "production_contract.json").is_file()
    if not has_contract:
        return {
            "project_id": project_id,
            "stage": "wave1a",
            "dept_id": "d1",
            "requires_ep_action": False,
            "ep_gate": None,
            "use_swarm": False,
            "wake_employees": ["screenwriter", "studio-monitor"],
            "summary": "Nhịp 1A (0 credit): Đánh thức 1.1 screenwriter (Neon XHigh) khóa kịch bản & ProductionContract.",
            "auto_prompt": (
                f"Chạy Nhịp 1A (1.1 screenwriter) lập Story Bible, kịch bản giàu subtext & khóa production_contract.json "
                f"cho dự án output\\{project_id}\\ (0 credit)."
            ),
            "blocking_tickets": [],
        }

    has_master = _has_any_files(proj / "05_master", "*_MASTER*.mp4")
    has_cine = (
        (proj / "cinematography_plan.json").is_file()
        or (proj / "cinematography_plan_v4.json").is_file()
    ) and (proj / "compiled_prompts.json").is_file()
    has_art = (proj / "reference_specs.json").is_file() and (proj / "storyboard_specs.json").is_file()
    has_sound_bp = (proj / "sound_blueprint.json").is_file()
    if not has_master and not (has_cine and has_art and has_sound_bp):
        missing_emps: list[str] = []
        if not has_cine:
            missing_emps.append("director-dp")
        if not has_art:
            missing_emps.append("art-designer")
        if not has_sound_bp:
            missing_emps.append("sound-architect")
        missing_emps.extend(["visual-qa", "studio-monitor"])
        return {
            "project_id": project_id,
            "stage": "wave1b",
            "dept_id": "d1",
            "requires_ep_action": False,
            "ep_gate": None,
            "use_swarm": True,
            "wake_employees": missing_emps,
            "summary": f"Nhịp 1B (/swarm 0 credit): Bung song song {', '.join(missing_emps)} trên bản hợp đồng đã khóa.",
            "auto_prompt": (
                f"Chạy Nhịp 1B (/swarm 0 credit) hoàn thiện các hồ sơ tiền kỳ còn thiếu ({', '.join(missing_emps)} — "
                f"chạy `python main.py --compile-preprod --project-dir output\\{project_id}` để khóa P5 Steven Katz, 74 chuyển động máy, "
                f"<=65% góc máy, storyboard_specs.json & compiled_prompts.json chuẩn Locked-Frame; "
                f"đảm bảo 1.4 sound-architect khóa sound_blueprint.json kèm intentional_silence_pockets, bản đồ động lực >=7.5 dB "
                f"không lặp 4s và SNR thoại +8..+12 dB) và ký bàn giao d1 cho dự án output\\{project_id}\\."
            ),
            "blocking_tickets": [],
        }

    # Selective Wave 1C (Blender 4.2 Previz): ONLY wake 1.5 previz-artist when >= 1 shot needs Blender!
    has_raw_clips = (
        _has_any_files(proj / "03_raw_clips", "*.mp4")
        or _has_any_files(proj / "03_raw_clips", "scene_*/*.mp4")
    )
    concept_signed = bool((ep_gates.get("concept_approved") or {}).get("approved"))
    has_previz_manifest = (proj / "00_previz" / "previz_manifest.json").is_file()
    if not concept_signed and not has_raw_clips and not has_master and not has_previz_manifest:
        blender_shots = _detect_shots_requiring_blender(proj)
        if blender_shots:
            sample_ids = ", ".join(s["shot_id"] for s in blender_shots[:6])
            return {
                "project_id": project_id,
                "stage": "wave1c_previz",
                "dept_id": "d1",
                "requires_ep_action": False,
                "ep_gate": None,
                "use_swarm": False,
                "wake_employees": ["previz-artist", "studio-monitor"],
                "blender_required_shots": [s["shot_id"] for s in blender_shots],
                "blender_shot_count": len(blender_shots),
                "summary": (
                    f"Nhịp 1C chọn lọc (0 credit, Blender 4.2): Đánh thức 1.5 previz-artist khóa perspective & "
                    f"blocking 3D cho {len(blender_shots)} shot cần Blender (các shot CU/chân dung tĩnh bỏ qua chạy thẳng Muse)."
                ),
                "auto_prompt": (
                    f"Chạy Nhịp 1C (1.5 previz-artist, 0 credit) dựng Greybox Blender 4.2 chọn lọc (selective_blender=True) "
                    f"cho {len(blender_shots)} shot ({sample_ids}) vào output\\{project_id}\\00_previz\\ qua lệnh "
                    f"`python main.py --run-previz --project-dir output\\{project_id}` "
                    f"(previz_manifest.json + contact sheet + stills/clean) trước khi trình Cổng 1 Giám Đốc."
                ),
                "blocking_tickets": [],
            }

    # Concept EP Gate before Dept 2 spends any Muse/Flow credits
    if not concept_signed and not has_raw_clips and not has_master:
        return {
            "project_id": project_id,
            "stage": "ep_gate_concept",
            "dept_id": "d1",
            "requires_ep_action": True,
            "ep_gate": "concept_approved",
            "use_swarm": False,
            "wake_employees": ["visual-qa"],
            "summary": "Cổng 1 Giám Đốc: Tiền kỳ đã đủ hồ sơ — mời Đạo hữu duyệt Concept trước khi mở Phòng 2 (tốn credit).",
            "auto_prompt": f"Trình hồ sơ tiền kỳ output\\{project_id}\\ để Giám Đốc ký duyệt Concept (approve_ep_gate).",
            "blocking_tickets": [],
        }

    # Dept 2: Production (References -> Storyboard -> Mandatory Dept 4 QA -> EP Gate 2 -> Raw Clips)
    ckpt = load_batch_checkpoint(proj)
    pending_batches = get_pending_shots_for_resume(proj) if (ckpt.get("shots") or {}) else []
    has_refs = _has_any_files(proj / "00_references", "*.png") or _has_any_files(proj / "00_references", "*.jpg")
    _, sb_frame_count = compute_storyboard_frames_digest(proj)
    expected_shots = 0
    if has_contract:
        try:
            import json as _json
            _cobj = _json.loads((proj / "production_contract.json").read_text(encoding="utf-8"))
            if isinstance(_cobj.get("shots"), list):
                expected_shots = len(_cobj["shots"])
        except Exception:
            expected_shots = 0
    has_sb = sb_frame_count >= expected_shots if expected_shots > 0 else sb_frame_count > 0
    sb_signed = bool((ep_gates.get("storyboard_approved") or {}).get("approved"))

    if not has_master and (not has_refs or not has_sb or not has_raw_clips or pending_batches):
        if has_refs and has_sb and not sb_signed and not has_raw_clips:
            qa_ok, qa_reason, _ = verify_storyboard_qa_report(
                proj, expected_shot_count=expected_shots if expected_shots > 0 else None
            )
            if not qa_ok:
                return {
                    "project_id": project_id,
                    "stage": "dept4_storyboard_qa",
                    "dept_id": "d4",
                    "requires_ep_action": False,
                    "ep_gate": None,
                    "use_swarm": False,
                    "wake_employees": ["visual-qa", "studio-monitor"],
                    "qa_block_reason": qa_reason,
                    "summary": (
                        f"Phòng 4 Cổng 2 (READ-ONLY Hydrogen XHigh): Bắt buộc 4.1 visual-qa kiểm độc lập "
                        f"{sb_frame_count} ảnh Storyboard, Perspective & Pairwise Raccord ({qa_reason}) trước khi trình Giám Đốc."
                    ),
                    "auto_prompt": (
                        f"Triệu hồi Phòng 4 (4.1 visual-qa — Gemini 4 Hydrogen XHigh, 100% READ-ONLY) kiểm toàn bộ "
                        f"ảnh Storyboard gốc, Perspective & Pairwise Raccord (chạy trước `python main.py --prepare-gate2 --project-dir output\\{project_id}` nếu chưa có raccord_manifest.json) của output\\{project_id}\\, lập ReworkTicket nếu có lỗi "
                        f"hoặc xuất gate2_storyboard_qa.json (PASS) trước khi mở Cổng 2 Giám Đốc."
                    ),
                    "blocking_tickets": [],
                }
            return {
                "project_id": project_id,
                "stage": "ep_gate_storyboard",
                "dept_id": "d2",
                "requires_ep_action": True,
                "ep_gate": "storyboard_approved",
                "use_swarm": False,
                "wake_employees": ["visual-qa"],
                "summary": "Cổng 2 Giám Đốc: Phòng 4 (4.1 visual-qa Hydrogen XHigh) đã xác nhận Storyboard 100% PASS — mời Đạo hữu duyệt trước khi bấm quay video.",
                "auto_prompt": f"Trình kết quả gate2_storyboard_qa.json & Pairwise Raccord dự án output\\{project_id}\\ để Giám Đốc ký Cổng 2.",
                "blocking_tickets": [],
            }
        # Detect ready 4-Account Playwright Muse Pool profiles (read-only inspection)
        ready_pool_slots = 0
        try:
            from .muse_pool import _inspect_profile_auth

            prof_root = Path(cfg.PROFILES_DIR)
            if prof_root.is_dir():
                first_slug = "muse_main" if (prof_root / "muse_main").is_dir() else "muse_1"
                for slug in (first_slug, "muse_2", "muse_3", "muse_4"):
                    pdir = prof_root / slug
                    if pdir.is_dir():
                        cc, _ = _inspect_profile_auth(pdir)
                        if cc > 0:
                            ready_pool_slots += 1
        except Exception:
            ready_pool_slots = 0

        use_4acc_pool = ready_pool_slots >= 2
        if not has_refs:
            step_desc = "Ảnh Ref gốc (Bước 2A — neo 1 tài khoản chính muse_main)"
            pool_cmd = f"python main.py --muse-pool-run output\\{project_id}\\reference_specs.json --project-dir output\\{project_id} --media-kind ref"
        elif not has_sb:
            step_desc = (
                f"Storyboard t=0 ({sb_frame_count}/{expected_shots} shot)"
                if expected_shots > 0
                else "Storyboard t=0"
            )
            pool_cmd = f"python main.py --muse-pool-run output\\{project_id}\\storyboard_specs.json --project-dir output\\{project_id} --media-kind image"
        else:
            step_desc = "Video thô I2V neo first_frame t=0"
            pool_cmd = f"python main.py --muse-pool-run output\\{project_id}\\compiled_prompts.json --project-dir output\\{project_id} --media-kind video"

        if use_4acc_pool:
            return {
                "project_id": project_id,
                "stage": "dept2",
                "dept_id": "d2",
                "execution_mode": "muse_pool_4_playwright",
                "ready_muse_accounts": ready_pool_slots,
                "requires_ep_action": False,
                "ep_gate": None,
                "use_swarm": False,
                "wake_employees": ["set-producer", "gen-operator"],
                "summary": (
                    f"Phòng 2 ({ready_pool_slots} Tài khoản Playwright — {ready_pool_slots} luồng độc lập 1 tab/tài khoản, chống trùng MD5): "
                    f"Đánh thức 2.1 set-producer + 2.2 gen-operator sinh {step_desc}."
                ),
                "auto_prompt": (
                    f"Kích hoạt Phòng 2 bằng MultiAccountMusePool ({ready_pool_slots} tài khoản Playwright đã đăng nhập) "
                    f"sinh {step_desc} cho dự án output\\{project_id}\\ qua lệnh: {pool_cmd}"
                ),
                "blocking_tickets": [],
            }

        return {
            "project_id": project_id,
            "stage": "dept2",
            "dept_id": "d2",
            "execution_mode": "single_browser_fallback",
            "ready_muse_accounts": ready_pool_slots,
            "requires_ep_action": False,
            "ep_gate": None,
            "use_swarm": False,
            "wake_employees": ["set-producer", "gen-operator"],
            "summary": f"Phòng 2 (1 Chrome duy nhất): Đánh thức 2.1 set-producer + 2.2 gen-operator sinh {step_desc}.",
            "auto_prompt": (
                f"Kích hoạt Phòng 2 (set-producer + 1 gen-operator duy nhất) tiếp tục sinh {step_desc} "
                f"cho dự án output\\{project_id}\\ theo batch_checkpoint."
            ),
            "blocking_tickets": [],
        }

    # Optional Strict Mode (Phòng 4A Gate-4 Raw-Clip QC BEFORE Dept 3 postprod):
    has_gate4_raw_qc = (proj / "06_qa_reports" / "atomic_clip_reports.json").is_file()
    if strict_gate4_before_dept3 and has_raw_clips and not has_master and not has_gate4_raw_qc:
        return {
            "project_id": project_id,
            "stage": "dept4_gate4_raw_qc",
            "dept_id": "d4",
            "requires_ep_action": False,
            "ep_gate": None,
            "use_swarm": True,
            "wake_employees": ["visual-qa", "audio-blackbox-qa", "studio-monitor"],
            "summary": "Phòng 4A (Gate-4 Raw-Clip QC trước Phòng 3): Quét 100% clip thô 5 mốc + lip-sync + giọng trước khi VFX & Master.",
            "auto_prompt": (
                f"Chạy Phòng 4A (`python main.py --run-gate4-qc --project-dir output\\{project_id}`) "
                f"quét 100% 03_raw_clips/ (READ-ONLY) trước khi vào Phòng 3 VFX/Audio/Master."
            ),
            "blocking_tickets": [],
        }

    # Dept 3: Sequential Post-Production on RTX 3050 + Colab (3.1 -> 3.2 -> 3.3 -> 3.4)
    has_audio = _has_any_files(proj / "04_audio", "*.wav")
    has_edl = (
        (proj / "05_master" / "edl.json").is_file()
        or (proj / "05_master" / "edit_decision_list.json").is_file()
    )
    has_vfx_done = _has_vfx_triage_done(proj)
    repaired_mtime = _latest_mtime(proj / "03_repaired_clips", "*.mp4")
    master_mtime = _latest_mtime(proj / "05_master", "*_MASTER*.mp4")
    master_stale_after_vfx = bool(has_master and repaired_mtime > 0.0 and repaired_mtime > master_mtime)

    if not has_master or not has_edl or not has_audio or master_stale_after_vfx:
        if not has_audio:
            return {
                "project_id": project_id,
                "stage": "dept3_audio",
                "substage": "3.1",
                "dept_id": "d3",
                "requires_ep_action": False,
                "ep_gate": None,
                "use_swarm": False,
                "wake_employees": ["audio-engineer"],
                "summary": "Phòng 3.1 (0 credit, tuần tự RTX 3050): Đánh thức 3.1 audio-engineer tách thoại 48kHz Demucs, đồng nhất Seed-VC Speech, Foley & chống lặp BGM.",
                "auto_prompt": (
                    f"Chạy Phòng 3.1 (3.1 audio-engineer) cho dự án output\\{project_id}\\ (0 credit) qua lệnh "
                    f"`python main.py --run-audio-pipeline --project-dir output\\{project_id}`: "
                    f"tách vocal Demucs htdemucs 48kHz (cấm noise-gate bơm nền), đồng nhất giọng Seed-VC Speech "
                    f"(f0_condition=False, cấm PitchShift > ±1.5st), nạp Living Foley + vang phòng IR + room tone liên tục "
                    f"và kiểm audit_bgm_loop_fatigue(strict=True) trước khi bàn giao sang 3.2."
                ),
                "blocking_tickets": [],
            }
        if not has_edl:
            return {
                "project_id": project_id,
                "stage": "dept3_editorial",
                "substage": "3.2",
                "dept_id": "d3",
                "requires_ep_action": False,
                "ep_gate": None,
                "use_swarm": False,
                "wake_employees": ["film-editor"],
                "summary": "Phòng 3.2 (0 credit): Đánh thức 3.2 film-editor dựng EDL/J-L cut 0ms, Netflix SRT & timeline .otio/.fcpxml.",
                "auto_prompt": (
                    f"Chạy Phòng 3.2 (3.2 film-editor) cho dự án output\\{project_id}\\ (0 credit): "
                    f"dựng edl.json / edit_decision_list.json cắt nhịp thích ứng + J/L-cut 0.0ms lệch miệng, "
                    f"xuất Netflix SRT (<=42 ký tự/dòng, <=20 CPS), opening_title_card.png & .otio/.fcpxml."
                ),
                "blocking_tickets": [],
            }
        if not has_master and not has_vfx_done:
            return {
                "project_id": project_id,
                "stage": "dept3_vfx",
                "substage": "3.3",
                "dept_id": "d3",
                "requires_ep_action": False,
                "ep_gate": None,
                "use_swarm": False,
                "wake_employees": ["vfx-repair-artist"],
                "summary": "Phòng 3.3 (RTX 3050 + Colab 16GB+): Đánh thức 3.3 vfx-repair-artist soát vá phẫu thuật / upscale 4K hoặc ký 03_repaired_clips/vfx_triage_receipt.json.",
                "auto_prompt": (
                    f"Chạy Phòng 3.3 (3.3 vfx-repair-artist) cho dự án output\\{project_id}\\: "
                    f"nạp báo cáo Gate-4 (`python main.py --run-gate4-qc --project-dir output\\{project_id}` nếu chưa có) "
                    f"rồi chạy `python main.py --run-vfx-triage --project-dir output\\{project_id}` "
                    f"(LivePortrait, Practical-RIFE, cinema_live_action, Colab 16GB+ Offload hoặc ký 03_repaired_clips/vfx_triage_receipt.json) "
                    f"trước khi mở khóa 3.4 di-colorist."
                ),
                "blocking_tickets": [],
            }
        stale_note = " (tái kết xuất sau khi 3.3 cập nhật 03_repaired_clips)" if master_stale_after_vfx else ""
        return {
            "project_id": project_id,
            "stage": "dept3_di",
            "substage": "3.4",
            "dept_id": "d3",
            "requires_ep_action": False,
            "ep_gate": None,
            "use_swarm": False,
            "wake_employees": ["di-colorist"],
            "summary": f"Phòng 3.4 (0 credit, RTX 3050): Đánh thức 3.4 di-colorist cân màu L*a*b*, Kodak 2383 & mix Dialogue-First xuất Master BT.709{stale_note}.",
            "auto_prompt": (
                f"Chạy Phòng 3.4 (3.4 di-colorist) cho dự án output\\{project_id}\\ (0 credit){stale_note} qua lệnh "
                f"`python main.py --render-master --project-dir output\\{project_id}`: "
                f"cân màu CIE L*a*b*, phủ Kodak 2383 + RGB Halation + cờ BT.709, mix Dialogue-First "
                f"(SNR +8..+12 dB, BGM nền liên tục >=-27 dBFS ngoài silence_pockets, cấm dynaudnorm, "
                f"trần WAV tiền nén AAC <= -2.15 dBTP để QA_07 <= -1.50 dBTP) và xuất Master vào 05_master/."
            ),
            "blocking_tickets": [],
        }

    # Dept 4: Independent Black-Box QA & Release
    has_blackbox = (
        (proj / "06_qa_reports" / "blackbox_audit_report.json").is_file()
        or (proj / "06_qa_reports" / "blackbox_audit" / "blackbox_audit_report.json").is_file()
    )
    has_release_dec = (proj / "06_qa_reports" / "release_decision.json").is_file()
    release_signed = bool((ep_gates.get("release_approved") or {}).get("approved"))

    if not has_blackbox or not has_release_dec:
        return {
            "project_id": project_id,
            "stage": "dept4",
            "dept_id": "d4",
            "requires_ep_action": False,
            "ep_gate": None,
            "use_swarm": True,
            "wake_employees": ["visual-qa", "audio-blackbox-qa", "studio-monitor"],
            "summary": (
                "Phòng 4 (/swarm READ-ONLY Hydrogen XHigh): Đánh thức song song 4.1 visual-qa "
                "(Gate 4 hình ảnh/perspective) & 4.2 audio-blackbox-qa (ASR 100%, QA_06G/07 & Hộp đen rea-video)."
            ),
            "auto_prompt": (
                f"Chạy Phòng 4 song song (/swarm, Gemini 4 Hydrogen XHigh, 100% READ-ONLY): "
                f"4.1 visual-qa chạy `python main.py --run-gate4-qc --project-dir output\\{project_id}` kiểm Gate 4 Atomic 5 mốc & perspective/continuity; "
                f"4.2 audio-blackbox-qa kiểm Direct Master MP4 ASR 100% câu thoại + QA_06G + QA_07 hậu-AAC (<= -1.50 dBTP) "
                f"+ Hộp đen rea-video (whitelist intentional_silence_pockets) + nghe trực tiếp đủ toàn bộ thời lượng phim "
                f"(từng đoạn 45-60s + stems/vocals.wav) rồi chạy `python main.py --evaluate-release-project output\\{project_id}` "
                f"xuất Inspection Pack trình Giám Đốc người thật ký "
                f"(cấm AI tự ký reject_automated_actor=True) cho output\\{project_id}\\."
            ),
            "blocking_tickets": [],
        }

    if not release_signed and "d4" not in handoffs:
        return {
            "project_id": project_id,
            "stage": "ep_gate_release",
            "dept_id": "d4",
            "requires_ep_action": True,
            "ep_gate": "release_approved",
            "use_swarm": False,
            "wake_employees": ["audio-blackbox-qa"],
            "summary": "Cổng 3 Giám Đốc: Đã có báo cáo QA song song (4.1 & 4.2) — mời Đạo hữu nghe vocals.wav, xem keyframe_strip.png & ký RELEASE_APPROVED.",
            "auto_prompt": f"Mở Inspection Pack dự án output\\{project_id}\\ trình Giám Đốc duyệt và ký RELEASE_APPROVED.",
            "blocking_tickets": [],
        }

    return {
        "project_id": project_id,
        "stage": "complete",
        "dept_id": "d4",
        "requires_ep_action": False,
        "ep_gate": None,
        "use_swarm": False,
        "wake_employees": [],
        "summary": "Dự án đã hoàn tất toàn bộ 4 phòng ban & chữ ký Giám Đốc — nhân viên nghỉ ngơi nạp năng lượng!",
        "auto_prompt": "",
        "blocking_tickets": [],
    }


def auto_wake_next_department(
    project_id: str | None = None,
    *,
    ttl_sec: float = 300.0,
    hub: EventHub | None = None,
) -> dict[str, Any]:
    """Automatically wake the exact employees needed for the next stage on the live Studio Floor."""
    slug = sanitize_project_slug(project_id) if project_id else ""
    if not slug:
        init_snap = build_studio_floor_snapshot()
        slug = str(init_snap.get("project_id") or "")

    proj_dir = (Path(cfg.OUTPUT_DIR) / slug) if slug else Path(cfg.OUTPUT_DIR) / "__none__"
    plan = compute_next_department_dispatch(proj_dir)
    event_hub = hub if hub is not None else default_hub

    woken: list[dict[str, Any]] = []
    wake_ids = set(plan.get("wake_employees") or [])
    state_for_wake = "blocked" if plan["stage"] in ("rework_fix", "ep_rework_escalation") else "working"

    for emp_id in wake_ids:
        entry = report_employee_status(
            emp_id,
            state_for_wake,
            task=plan["summary"],
            project_id=slug,
            ttl_sec=ttl_sec,
            source="auto_wake",
            hub=event_hub,
        )
        woken.append(entry)

    snap = build_studio_floor_snapshot(project_id=slug or None)
    return {
        "project_id": slug,
        "dispatch": plan,
        "woken": woken,
        "snapshot": snap,
    }
