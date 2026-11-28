"""Stage 3 — Anti-Skip Sequential Hollywood Pipeline Enforcer (Stage 0 -> 1 -> 2 -> 3 -> 4).

Enforces strict sequential execution across:
  Stage 0: STAGE_0_ARSENAL_PREFLIGHT
  Stage 1: STAGE_1_AUDIO_EDITORIAL_FINISHING
  Stage 2: STAGE_2_VISUAL_QA_CROWD_CAMERA
  Stage 3: STAGE_3_SURGICAL_REPAIR_AND_4K
  Stage 4: STAGE_4_FINAL_AUDIT_APPROVAL

Every stage writes `<out_dir>/stage_<N>_receipt.json` cryptographically linked via
`predecessor_receipt_sha256` and verified via canonical `receipt_sha256`. Skipping
stages, running out of order, or tampering with any prior receipt raises
`StageOrderViolationError`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from .artifact_registry import compute_sha256, inspect_media_file
from .cinematography import SpatialContinuityEngine, evaluate_clip_camera_motion
from .edl_engine import (
    EditDecisionList,
    generate_subtitles_from_edl,
    validate_subtitles_against_edl,
)
from .hollywood_arsenal import ensure_vendor_paths, probe_hollywood_arsenal
from .hollywood_audio import build_cinema_soundscape_plan
from .hollywood_finishing import (
    build_resolve_35mm_grade_plan,
    compute_seamless_end_card_timings,
    export_edl_to_otio,
    render_opening_title_card,
)
from .hollywood_qa import (
    audit_scene_crowd_consistency,
    compute_visual_identity_scores,
    detect_content_word_substitutions,
    detect_freeze_and_jumpcuts,
)
from .hollywood_repair import (
    build_surgical_repair_plan,
    recapture_camera_trajectory,
    repair_shot_lipsync,
)
from .production_contract import ProductionContract, frames_to_seconds
from .qa_engine import CentralQAEngine
from .upscale import resolve_upscaler_profile

__all__ = [
    "HollywoodStage",
    "HOLLYWOOD_STAGE_SEQUENCE",
    "PROTECTED_V1_MASTER_NAME",
    "PROTECTED_V1_MASTER_SHA256",
    "StageOrderViolationError",
    "resolve_stage",
    "stage_index",
    "compute_canonical_receipt_sha256",
    "verify_hollywood_stage_chain",
    "run_stage",
    "run_hollywood_audit",
]

PROTECTED_V1_MASTER_NAME = "THE_DATE_THAT_CHANGED_EVERYTHING_MASTER.mp4"
PROTECTED_V1_MASTER_SHA256 = "6427458ef5780fb4b4cd7defd19a83720b3b3631a5c9dddbbda05ffc6719b37d"


class StageOrderViolationError(RuntimeError):
    """Raised when Hollywood pipeline stages are skipped, reordered, missing, or tampered."""


class HollywoodStage(str, Enum):
    STAGE_0_ARSENAL_PREFLIGHT = "STAGE_0_ARSENAL_PREFLIGHT"
    STAGE_1_AUDIO_EDITORIAL_FINISHING = "STAGE_1_AUDIO_EDITORIAL_FINISHING"
    STAGE_2_VISUAL_QA_CROWD_CAMERA = "STAGE_2_VISUAL_QA_CROWD_CAMERA"
    STAGE_3_SURGICAL_REPAIR_AND_4K = "STAGE_3_SURGICAL_REPAIR_AND_4K"
    STAGE_4_FINAL_AUDIT_APPROVAL = "STAGE_4_FINAL_AUDIT_APPROVAL"


HOLLYWOOD_STAGE_SEQUENCE: tuple[HollywoodStage, ...] = (
    HollywoodStage.STAGE_0_ARSENAL_PREFLIGHT,
    HollywoodStage.STAGE_1_AUDIO_EDITORIAL_FINISHING,
    HollywoodStage.STAGE_2_VISUAL_QA_CROWD_CAMERA,
    HollywoodStage.STAGE_3_SURGICAL_REPAIR_AND_4K,
    HollywoodStage.STAGE_4_FINAL_AUDIT_APPROVAL,
)

_STAGE_INDEX_BY_STAGE: dict[HollywoodStage, int] = {
    st: idx for idx, st in enumerate(HOLLYWOOD_STAGE_SEQUENCE)
}

_STAGE_ALIASES: dict[str, HollywoodStage] = {}
for _idx, _st in enumerate(HOLLYWOOD_STAGE_SEQUENCE):
    _STAGE_ALIASES[str(_idx)] = _st
    _STAGE_ALIASES[f"stage_{_idx}"] = _st
    _STAGE_ALIASES[f"stage{_idx}"] = _st
    _STAGE_ALIASES[_st.value.lower()] = _st
    _STAGE_ALIASES[_st.name.lower()] = _st


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolve_stage(stage: HollywoodStage | int | str) -> HollywoodStage:
    """Resolve an enum, integer (0..4), or string identifier into a HollywoodStage."""
    if isinstance(stage, HollywoodStage):
        return stage
    if isinstance(stage, int) and not isinstance(stage, bool):
        if 0 <= stage < len(HOLLYWOOD_STAGE_SEQUENCE):
            return HOLLYWOOD_STAGE_SEQUENCE[stage]
        raise StageOrderViolationError(f"Unknown Hollywood stage index: {stage}")
    key = str(stage or "").strip().lower()
    if key in _STAGE_ALIASES:
        return _STAGE_ALIASES[key]
    raise StageOrderViolationError(f"Unknown Hollywood stage identifier: {stage!r}")


def stage_index(stage: HollywoodStage | int | str) -> int:
    return _STAGE_INDEX_BY_STAGE[resolve_stage(stage)]


def compute_canonical_receipt_sha256(payload: Mapping[str, Any]) -> str:
    """Compute SHA-256 over canonical JSON representation excluding `receipt_sha256`."""
    clean = dict(payload)
    clean.pop("receipt_sha256", None)
    encoded = json.dumps(clean, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _canonical_dict_sha256(data: Any) -> str:
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _write_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def _receipt_path(audit_dir: Path, idx: int) -> Path:
    return audit_dir / f"stage_{idx}_receipt.json"


def _write_stage_receipt(
    audit_dir: Path,
    stage: HollywoodStage,
    *,
    status: str,
    input_sha256: str,
    predecessor_receipt_sha256: str | None,
    artifacts: dict[str, Any],
    checks: dict[str, Any],
) -> dict[str, Any]:
    if status not in {"PASS", "AUDIT_FINDINGS", "FAIL"}:
        raise ValueError(f"Invalid stage receipt status: {status}")
    idx = _STAGE_INDEX_BY_STAGE[stage]
    receipt: dict[str, Any] = {
        "schema_version": "1.0.0",
        "stage": stage.value,
        "stage_index": idx,
        "status": status,
        "input_sha256": input_sha256,
        "predecessor_receipt_sha256": predecessor_receipt_sha256,
        "artifacts": artifacts,
        "checks": checks,
        "timestamp": _utc_now(),
    }
    receipt["receipt_sha256"] = compute_canonical_receipt_sha256(receipt)
    r_path = _receipt_path(audit_dir, idx)
    _write_json(r_path, receipt)
    return {**receipt, "receipt_path": str(r_path)}


def verify_hollywood_stage_chain(
    out_dir: Path | str,
    up_to_stage: HollywoodStage | int | str | None = None,
) -> dict[str, Any]:
    """Cryptographically verify sequential `stage_0 .. stage_N` receipts & hash linkage."""
    audit_dir = Path(out_dir)
    target_idx = 4 if up_to_stage is None else stage_index(up_to_stage)

    verified_chain: list[dict[str, Any]] = []
    prev_sha: str | None = None

    for idx in range(target_idx + 1):
        expected_stage = HOLLYWOOD_STAGE_SEQUENCE[idx]
        r_path = _receipt_path(audit_dir, idx)
        if not r_path.is_file():
            raise StageOrderViolationError(
                f"Stage order violation: missing predecessor receipt for {expected_stage.value} ({r_path}). "
                "Execute stages sequentially from Stage 0."
            )

        try:
            data = json.loads(r_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise StageOrderViolationError(
                f"Stage order violation: unreadable/corrupt receipt JSON at {r_path}: {exc}"
            ) from exc

        if not isinstance(data, dict):
            raise StageOrderViolationError(f"Stage order violation: receipt is not a JSON object: {r_path}")

        if data.get("stage") != expected_stage.value or int(data.get("stage_index", -1)) != idx:
            raise StageOrderViolationError(
                f"Stage order violation: receipt {r_path} claims stage={data.get('stage')!r} "
                f"(expected {expected_stage.value!r})."
            )

        stored_hash = str(data.get("receipt_sha256") or "")
        computed_hash = compute_canonical_receipt_sha256(data)
        if not stored_hash or stored_hash != computed_hash:
            raise StageOrderViolationError(
                f"Stage order violation: receipt tampering detected at {r_path} "
                f"(stored receipt_sha256={stored_hash[:12]} != computed={computed_hash[:12]})."
            )

        pred_sha = data.get("predecessor_receipt_sha256")
        if idx == 0:
            if pred_sha not in (None, ""):
                raise StageOrderViolationError(
                    f"Stage order violation: stage_0_receipt must have null predecessor_receipt_sha256, got {pred_sha!r}."
                )
        else:
            if not pred_sha or pred_sha != prev_sha:
                raise StageOrderViolationError(
                    f"Stage order violation: broken receipt chain at stage {idx} ({r_path}); "
                    f"predecessor_receipt_sha256={pred_sha!r} != expected={prev_sha!r}."
                )

        st_status = str(data.get("status") or "")
        if st_status not in {"PASS", "AUDIT_FINDINGS"}:
            raise StageOrderViolationError(
                f"Stage order violation: predecessor stage {idx} ({expected_stage.value}) "
                f"has blocking status '{st_status}'."
            )

        prev_sha = stored_hash
        verified_chain.append(
            {
                "stage": expected_stage.value,
                "stage_index": idx,
                "status": st_status,
                "receipt_sha256": stored_hash,
                "predecessor_receipt_sha256": pred_sha,
                "receipt_path": str(r_path),
            }
        )

    return {
        "ok": True,
        "audit_dir": str(audit_dir),
        "verified_up_to_stage": HOLLYWOOD_STAGE_SEQUENCE[target_idx].value,
        "verified_stage_index": target_idx,
        "last_receipt_sha256": prev_sha,
        "chain": verified_chain,
    }


def _discover_project_files(project_dir: Path) -> dict[str, Path | None]:
    contract_p = project_dir / "production_contract.json"
    if not contract_p.is_file():
        cands = sorted(project_dir.glob("production_contract*.json"))
        contract_p = cands[0] if cands else None

    edl_p: Path | None = None
    for cand in (
        project_dir / "05_master" / "edit_decision_list.json",
        project_dir / "05_master" / "edl.json",
        project_dir / "approved_timeline.edl.json",
        project_dir / "edit_decision_list.json",
        project_dir / "edl.json",
    ):
        if cand.is_file():
            edl_p = cand
            break

    master_cands: list[Path] = [project_dir / "05_master" / PROTECTED_V1_MASTER_NAME]
    if (project_dir / "05_master").is_dir():
        master_cands.extend(sorted((project_dir / "05_master").glob("*MASTER*.mp4")))
    if (project_dir / "master").is_dir():
        master_cands.extend(sorted((project_dir / "master").glob("*MASTER*.mp4")))
    master_p: Path | None = next((cand for cand in master_cands if cand.is_file()), None)

    manifest_p = project_dir / "05_master" / "render_manifest.json"
    cinema_plan_p = project_dir / "cinematography_plan.json"
    qa_dir = project_dir / "06_qa_reports"

    return {
        "contract_path": contract_p if contract_p and contract_p.is_file() else None,
        "edl_path": edl_p if edl_p and edl_p.is_file() else None,
        "master_path": master_p if master_p and master_p.is_file() else None,
        "render_manifest_path": manifest_p if manifest_p.is_file() else None,
        "cinematography_plan_path": cinema_plan_p if cinema_plan_p.is_file() else None,
        "qa_reports_dir": qa_dir if qa_dir.is_dir() else None,
    }


def _file_sha_or_empty(path: Path | None) -> str:
    if path is not None and path.is_file():
        return compute_sha256(path)
    return ""


def _artifact_record(path: Path) -> dict[str, Any]:
    return {
        "path": str(path),
        "exists": path.is_file(),
        "size_bytes": path.stat().st_size if path.is_file() else 0,
        "sha256": compute_sha256(path) if path.is_file() else None,
    }


# ---------------------------------------------------------------------------
# Individual Stage Runners
# ---------------------------------------------------------------------------


def _exec_stage_0(project_dir: Path, audit_dir: Path) -> dict[str, Any]:
    vendor_paths = ensure_vendor_paths()
    probe = probe_hollywood_arsenal()

    probe_json = audit_dir / "stage_0_arsenal_probe.json"
    _write_json(probe_json, probe)

    files = _discover_project_files(project_dir)
    input_sha = _canonical_dict_sha256(
        {
            "project_dir": str(project_dir.resolve()) if project_dir.exists() else str(project_dir),
            "contract_sha256": _file_sha_or_empty(files["contract_path"]),
            "edl_sha256": _file_sha_or_empty(files["edl_path"]),
            "execution_profile": probe.get("execution_profile"),
        }
    )

    repos = probe.get("repos") or {}
    vtools = probe.get("vendor_tools") or {}
    bins = probe.get("binaries") or {}
    stor = probe.get("storage_gb") or {}
    env = probe.get("env") or {}

    checks = {
        "project_dir_exists": project_dir.is_dir(),
        "ffmpeg_available": bool((bins.get("ffmpeg") or {}).get("available")),
        "ffprobe_available": bool((bins.get("ffprobe") or {}).get("available")),
        "resolve_available": bool((bins.get("davinci_resolve") or {}).get("available")),
        "cuda_available": bool((probe.get("torch") or {}).get("cuda_available")),
        "gpu_name": (probe.get("gpu") or {}).get("name", ""),
        "gpu_vram_gb": (probe.get("gpu") or {}).get("vram_gb", 0.0),
        "execution_profile": probe.get("execution_profile"),
        "heavy_offload_profile": probe.get("heavy_offload_profile"),
        "hf_home_on_d": str(env.get("HF_HOME") or "").upper().startswith("D:"),
        "torch_home_on_d": str(env.get("TORCH_HOME") or "").upper().startswith("D:"),
        "vendor_paths_active": vendor_paths,
        "all_arsenal_repos_present": all(bool(r.get("exists")) for r in repos.values()) if repos else False,
        "all_vendor_tools_present": all(bool(t.get("exists")) for t in vtools.values()) if vtools else False,
        "c_drive_free_gb": (stor.get("C") or {}).get("free_gb", 0.0),
        "d_drive_free_gb": (stor.get("D") or {}).get("free_gb", 0.0),
    }
    status = "PASS" if (checks["project_dir_exists"] and checks["ffmpeg_available"]) else "FAIL"
    return _write_stage_receipt(
        audit_dir,
        HollywoodStage.STAGE_0_ARSENAL_PREFLIGHT,
        status=status,
        input_sha256=input_sha,
        predecessor_receipt_sha256=None,
        artifacts={"arsenal_probe_json": _artifact_record(probe_json)},
        checks=checks,
    )


def _exec_stage_1(
    project_dir: Path,
    audit_dir: Path,
    predecessor_sha: str,
) -> dict[str, Any]:
    files = _discover_project_files(project_dir)
    contract_p = files["contract_path"]
    edl_p = files["edl_path"]

    contract = ProductionContract.load(contract_p) if contract_p else None
    edl = EditDecisionList.load(edl_p) if edl_p else None

    prod_id = contract.production_id if contract else (edl.production_id if edl else project_dir.name)
    title = contract.title if contract else project_dir.name.replace("_", " ").title()
    subtitle = (
        str((contract.metadata or {}).get("subtitle") or (contract.metadata or {}).get("tagline") or "")
        if contract
        else ""
    )

    input_sha = _canonical_dict_sha256(
        {
            "predecessor_sha": predecessor_sha,
            "contract_sha256": _file_sha_or_empty(contract_p),
            "edl_sha256": _file_sha_or_empty(edl_p),
            "production_id": prod_id,
        }
    )

    artifacts: dict[str, Any] = {}
    checks: dict[str, Any] = {
        "contract_present": contract is not None,
        "edl_present": edl is not None,
        "audio_cut_fade_ms": 30.0,
        "audio_target_lufs": float(contract.audio_delivery_spec.target_lufs) if contract else -16.0,
        "audio_max_true_peak_dbtp": float(contract.audio_delivery_spec.max_true_peak_dbtp) if contract else -1.5,
    }

    # 1. Opening RGBA title overlay
    title_png = audit_dir / "opening_title_card.png"
    render_opening_title_card(title, subtitle, title_png, width=1920, height=1080)
    artifacts["opening_title_card"] = _artifact_record(title_png)

    # 2. OpenTimelineIO export & Netflix timed-text SRT + validation
    otio_path = audit_dir / f"{prod_id}.otio"
    srt_validation: dict[str, Any] | None = None
    if edl is not None:
        export_edl_to_otio(edl, contract, otio_path)
        artifacts["otio_timeline"] = _artifact_record(otio_path)

        pic_items = edl.tracks["picture"].items if "picture" in edl.tracks else []
        checks["otio_picture_clips"] = len(pic_items)

        sub_items = edl.tracks["subtitles"].items if "subtitles" in edl.tracks else []
        if contract is not None and sub_items:
            netflix_srt = audit_dir / f"{prod_id}_netflix.srt"
            generate_subtitles_from_edl(edl, contract, netflix_srt, netflix_mode=True)
            srt_validation = validate_subtitles_against_edl(netflix_srt, edl, contract, strict_netflix=True)
            artifacts["netflix_srt"] = _artifact_record(netflix_srt)
            checks["netflix_srt"] = srt_validation
        else:
            checks["netflix_srt"] = {"ok": True, "skipped_reason": "no_dialogue_subtitles_in_edl"}

        if pic_items:
            final_pic = pic_items[-1]
            final_st_s = frames_to_seconds(final_pic.timeline_start_frame, edl.fps_num, edl.fps_den)
            total_s = float(edl.total_duration_sec)
        else:
            final_st_s, total_s = 5.0, 10.0
    else:
        final_st_s, total_s = 5.0, 10.0
        checks["netflix_srt"] = {"ok": True, "skipped_reason": "no_edl_present"}

    # 3. Seamless zero-gap end card overlap timings
    end_timings = compute_seamless_end_card_timings(final_st_s, total_s)
    end_timings_json = audit_dir / "end_card_timings.json"
    _write_json(end_timings_json, end_timings)
    artifacts["end_card_timings"] = _artifact_record(end_timings_json)
    checks["end_card_black_gap_sec"] = end_timings["black_gap_sec"]
    checks["end_card_overlap_sec"] = end_timings["overlap_sec"]

    # 4. DaVinci Resolve 35mm DCTL grade plan
    grade_plan = build_resolve_35mm_grade_plan(otio_path)
    grade_json = audit_dir / "resolve_35mm_grade_plan.json"
    _write_json(grade_json, grade_plan)
    artifacts["resolve_35mm_grade_plan"] = _artifact_record(grade_json)
    checks["resolve_node_count"] = len(grade_plan.get("node_graph") or [])
    checks["dctl_count"] = len(grade_plan.get("discovered_dctls") or [])

    # 5. Cinema soundscape plan (ACE-Step-1.5 + MMAudio + Pedalboard + PyLoudNorm)
    if edl is not None and contract is not None:
        soundscape = build_cinema_soundscape_plan(edl, contract)
    else:
        soundscape = {
            "production_id": prod_id,
            "title": title,
            "note": "minimal_fixture_without_edl_or_contract",
            "mixing_spec": {
                "sample_rate": 48000,
                "target_lufs": -16.0,
                "max_true_peak_dbtp": -1.5,
                "cut_fade_ms": 30.0,
            },
        }
    soundscape_json = audit_dir / "cinema_soundscape_plan.json"
    _write_json(soundscape_json, soundscape)
    artifacts["cinema_soundscape_plan"] = _artifact_record(soundscape_json)

    srt_ok = True if srt_validation is None else bool(srt_validation.get("ok"))
    status = "PASS" if (srt_ok and end_timings["black_gap_sec"] == 0.0) else "FAIL"
    return _write_stage_receipt(
        audit_dir,
        HollywoodStage.STAGE_1_AUDIO_EDITORIAL_FINISHING,
        status=status,
        input_sha256=input_sha,
        predecessor_receipt_sha256=predecessor_sha,
        artifacts=artifacts,
        checks=checks,
    )


def _discover_shot_clip(project_dir: Path, shot_id: str, *, prefer_prepared: bool = False) -> Path | None:
    if prefer_prepared:
        prep = project_dir / "05_master" / "prepared_clips" / f"{shot_id}.mp4"
        if prep.is_file():
            return prep
    sc_folder = shot_id.split("_")[0].replace("SC", "scene_") if "_" in shot_id else ""
    if sc_folder:
        raw = project_dir / "03_raw_clips" / sc_folder / f"{shot_id}.mp4"
        if raw.is_file():
            return raw
    for root in (project_dir / "03_raw_clips", project_dir / "05_master" / "prepared_clips", project_dir / "clips"):
        if root.is_dir():
            hits = sorted(root.rglob(f"{shot_id}.mp4"))
            if hits:
                return hits[0]
    return None


def _exec_stage_2(
    project_dir: Path,
    audit_dir: Path,
    predecessor_sha: str,
    *,
    scene_clips: Mapping[str, Sequence[Path | str]] | Sequence[Path | str] | None = None,
    clip_paths: Mapping[str, Path | str] | Sequence[Path | str] | None = None,
    dialogue_asr_pairs: Mapping[str, tuple[str, str]] | Sequence[tuple[str, str, str]] | None = None,
    camera_checks: Sequence[tuple[str, Path | str, str]] | None = None,
    shot_frames: dict[str, Any] | None = None,
    character_refs: dict[str, Any] | None = None,
    crowd_sample_frames: int = 2,
    include_4k_upscale_check: bool = True,
) -> dict[str, Any]:
    files = _discover_project_files(project_dir)
    contract_p = files["contract_path"]
    manifest_p = files["render_manifest_path"]
    cinema_plan_p = files["cinematography_plan_path"]
    qa_dir = files["qa_reports_dir"]

    contract = ProductionContract.load(contract_p) if contract_p else None
    manifest_data = json.loads(manifest_p.read_text(encoding="utf-8")) if manifest_p else {}
    cinema_data = json.loads(cinema_plan_p.read_text(encoding="utf-8")) if cinema_plan_p else {}

    input_sha = _canonical_dict_sha256(
        {
            "predecessor_sha": predecessor_sha,
            "contract_sha256": _file_sha_or_empty(contract_p),
            "render_manifest_sha256": _file_sha_or_empty(manifest_p),
            "cinematography_plan_sha256": _file_sha_or_empty(cinema_plan_p),
        }
    )

    findings: list[dict[str, Any]] = []
    issue_codes: list[str] = []

    def _add_finding(entry: dict[str, Any]) -> None:
        code = str(entry.get("defect_code") or "")
        if code and code not in issue_codes:
            issue_codes.append(code)
        findings.append(entry)

    # 1. Live-action upscaler profile validation
    upscale_prof = resolve_upscaler_profile("cinema_live_action")
    if upscale_prof.get("model_name") == "realesr-animevideov3":
        _add_finding(
            {
                "defect_code": "LOW_RESOLUTION",
                "shot_id": "MASTER",
                "scene_id": "ALL",
                "details": "Forbidden anime upscaler selected on live-action profile.",
                "metrics": upscale_prof,
            }
        )

    # 2. Plan-level scene crowd continuity lock
    continuity_report: dict[str, Any] | None = None
    planned_shots = cinema_data.get("shots") or (
        [{"shot_id": s.shot_id, "scene_id": s.scene_id, "action": s.action} for s in contract.shots]
        if contract
        else []
    )
    if planned_shots:
        sc_cont = SpatialContinuityEngine().validate_scene_crowd_continuity(
            planned_shots,
            scene_specs=contract.scene_registry if contract else None,
        )
        continuity_report = sc_cont.to_dict()
        for iss in sc_cont.issues:
            _add_finding(
                {
                    "defect_code": iss.code,
                    "shot_id": iss.shot_id,
                    "scene_id": iss.shot_id.split("_")[0] if "_" in iss.shot_id else "",
                    "details": iss.message,
                    "metrics": {"previous_shot_id": iss.previous_shot_id, "remediation": iss.remediation},
                }
            )

    # 3. Visual scene crowd consistency audit (audit_scene_crowd_consistency)
    crowd_reports: dict[str, Any] = {}
    if scene_clips is not None:
        sc_map = dict(scene_clips) if isinstance(scene_clips, Mapping) else {"SCENE": list(scene_clips)}
    else:
        sc_map = {}
        raw_root = project_dir / "03_raw_clips"
        if raw_root.is_dir():
            for sd in sorted(raw_root.glob("scene_*")):
                if sd.is_dir():
                    clips = sorted(sd.glob("*.mp4"))
                    if len(clips) >= 2:
                        sc_map[sd.name] = clips

    for sc_id, clips in sc_map.items():
        crep = audit_scene_crowd_consistency(clips, sample_frames=max(1, int(crowd_sample_frames)))
        crowd_reports[str(sc_id)] = crep
        if crep.get("crowd_teleport_detected"):
            per_clip = crep.get("per_clip") or []
            zero_clips = [c["clip_id"] for c in per_clip if c.get("median_background_count", 0) == 0]
            _add_finding(
                {
                    "defect_code": "CROWD_TELEPORT_DETECTED",
                    "shot_id": ",".join(zero_clips) if zero_clips else str(sc_id),
                    "scene_id": str(sc_id),
                    "details": "; ".join(crep.get("issues") or []),
                    "metrics": {
                        "min_background_count": crep.get("min_background_count"),
                        "max_background_count": crep.get("max_background_count"),
                        "crowd_jump": crep.get("crowd_jump"),
                        "backend": crep.get("backend"),
                    },
                }
            )

    # 4. Freeze-frame & splice jump-cut detection (detect_freeze_and_jumpcuts)
    scene_qa_rows: dict[str, dict[str, Any]] = {}
    if qa_dir is not None:
        for qf in sorted(qa_dir.glob("scene_*_qa.json")):
            try:
                qdata = json.loads(qf.read_text(encoding="utf-8"))
                for sr in qdata.get("shot_reports") or []:
                    if sr.get("shot_id"):
                        scene_qa_rows[str(sr["shot_id"])] = sr
            except Exception:
                continue

    temporal_targets: dict[str, Path] = {}
    if clip_paths is not None:
        items = (
            list(clip_paths.items())
            if isinstance(clip_paths, Mapping)
            else [(Path(p).stem, p) for p in clip_paths]
        )
        for cid, cp in items:
            temporal_targets[str(cid)] = Path(cp)
    else:
        # Include all spliced/prepared clips referenced in editorial_prep_notes
        for note in manifest_data.get("editorial_prep_notes") or []:
            sid = str(note.get("shot_id") or "")
            if not sid:
                continue
            prep = project_dir / "05_master" / "prepared_clips" / f"{sid}.mp4"
            if prep.is_file():
                temporal_targets[f"{sid}_prepared"] = prep

        # Include low-motion static candidates from scene QA reports (mean_mag < 0.03)
        for sid, sr in sorted(scene_qa_rows.items()):
            mm = (sr.get("camera_qa") or {}).get("measured_metrics") or {}
            mean_mag = mm.get("mean_mag")
            if mean_mag is not None and float(mean_mag) < 0.03:
                cp = _discover_shot_clip(project_dir, sid)
                if cp is not None:
                    temporal_targets[sid] = cp

        # For small fixtures without render_manifest/scene_qa, check all raw/prepared clips (up to 24)
        if not temporal_targets:
            for root in (project_dir / "05_master" / "prepared_clips", project_dir / "03_raw_clips", project_dir / "clips"):
                if root.is_dir():
                    for p in sorted(root.rglob("*.mp4"))[:24]:
                        temporal_targets[p.stem] = p

    pol = contract.qa_policy if contract else None
    freeze_thresh = pol.max_freeze_frame_ratio if pol else 0.45
    jump_thresh = pol.max_splice_jumpcut_ratio if pol else 3.0

    temporal_reports: dict[str, Any] = {}
    excision_map = {
        str(n.get("shot_id")): list(n.get("excisions_sec") or [])
        for n in (manifest_data.get("editorial_prep_notes") or [])
        if n.get("shot_id")
    }
    for cid, cp in temporal_targets.items():
        trep = detect_freeze_and_jumpcuts(
            cp,
            jump_ratio_thresh=jump_thresh,
            max_freeze_frame_ratio=freeze_thresh,
        )
        temporal_reports[cid] = trep
        base_shot = cid.removesuffix("_prepared")
        scene_id = base_shot.split("_")[0] if "_" in base_shot else ""
        if trep.get("frozen_shot_detected"):
            _add_finding(
                {
                    "defect_code": "FROZEN_SHOT_DETECTED",
                    "shot_id": base_shot,
                    "scene_id": scene_id,
                    "clip_path": str(cp),
                    "details": "; ".join(trep.get("issues") or []),
                    "metrics": {
                        "near_still_ratio": trep.get("near_still_ratio"),
                        "median_diff": trep.get("median_diff"),
                    },
                }
            )
        if trep.get("splice_jumpcut_detected"):
            _add_finding(
                {
                    "defect_code": "SPLICE_JUMPCUT_DETECTED",
                    "shot_id": base_shot,
                    "scene_id": scene_id,
                    "clip_path": str(cp),
                    "details": "; ".join(trep.get("issues") or []),
                    "metrics": {
                        "jump_ratio": trep.get("jump_ratio"),
                        "max_diff": trep.get("max_diff"),
                        "max_diff_frame_index": trep.get("max_diff_frame_index"),
                        "excisions_sec": excision_map.get(base_shot, []),
                    },
                }
            )

    # 5. Content-word substitution detection (detect_content_word_substitutions)
    word_pairs: list[tuple[str, str, str]] = []
    if dialogue_asr_pairs is not None:
        if isinstance(dialogue_asr_pairs, Mapping):
            word_pairs = [(str(k), str(v[0]), str(v[1])) for k, v in dialogue_asr_pairs.items()]
        else:
            word_pairs = [(str(a), str(b), str(c)) for a, b, c in dialogue_asr_pairs]
    else:
        for sid, sr in sorted(scene_qa_rows.items()):
            dv = sr.get("dialogue_verification") or {}
            line_results = dv.get("line_results") or []
            spoken = str((sr.get("asr") or {}).get("spoken_text") or "").strip()
            if len(line_results) == 1 and spoken:
                lr = line_results[0]
                word_pairs.append(
                    (f"{sid}:{lr.get('line_id', 'L1')}", str(lr.get("approved_text") or ""), spoken)
                )
            else:
                for lr in line_results:
                    exp_txt = str(lr.get("approved_text") or "").strip()
                    act_txt = str(lr.get("matched_asr_text") or "").strip()
                    if exp_txt and act_txt:
                        word_pairs.append((f"{sid}:{lr.get('line_id', 'L')}", exp_txt, act_txt))

    word_drift_reports: dict[str, Any] = {}
    for item_id, exp_txt, asr_txt in word_pairs:
        wrep = detect_content_word_substitutions(exp_txt, asr_txt)
        if wrep.get("content_word_drift_detected"):
            word_drift_reports[item_id] = wrep
            shot_id = item_id.split(":")[0]
            _add_finding(
                {
                    "defect_code": "CONTENT_WORD_DRIFT",
                    "shot_id": shot_id,
                    "scene_id": shot_id.split("_")[0] if "_" in shot_id else "",
                    "clip_path": str(_discover_shot_clip(project_dir, shot_id) or ""),
                    "details": "; ".join(wrep.get("issues") or []),
                    "metrics": {
                        "line_key": item_id,
                        "expected_text": exp_txt,
                        "asr_text": asr_txt,
                        "normalized_similarity": wrep.get("normalized_similarity"),
                        "substitutions": wrep.get("substitutions"),
                    },
                }
            )

    # 6. Fixed optical-flow camera motion QA (evaluate_clip_camera_motion)
    cam_targets: list[tuple[str, Path, str]] = []
    if camera_checks is not None:
        cam_targets = [(str(sid), Path(cp), str(mv)) for sid, cp, mv in camera_checks]
    else:
        source_shots = cinema_data.get("shots") or []
        pullback_ids = {"dolly_out", "slow_pull_back", "pull_back_reveal", "zoom_out"}
        if source_shots:
            check_all = len(source_shots) <= 16
            for sh in source_shots:
                sid = str(sh.get("shot_id") or "")
                mv = str((sh.get("camera_movement") or {}).get("movement_id") or "")
                qa_status = str((scene_qa_rows.get(sid) or {}).get("camera_qa", {}).get("status") or "")
                if check_all or mv in pullback_ids or (qa_status and qa_status != "PASS"):
                    cp = _discover_shot_clip(project_dir, sid)
                    if cp is not None and mv:
                        cam_targets.append((sid, cp, mv))
        elif contract is not None and len(contract.shots) <= 16:
            for sh in contract.shots:
                cp = _discover_shot_clip(project_dir, sh.shot_id)
                if cp is not None and sh.camera:
                    cam_targets.append((sh.shot_id, cp, sh.camera))

    camera_reports: dict[str, Any] = {}
    for sid, cp, mv in cam_targets:
        res = evaluate_clip_camera_motion(cp, expected_movement_id=mv, shot_id=sid)
        res_d = res.to_dict()
        camera_reports[sid] = res_d
        if res.status == "FAIL":
            iss_joined = "; ".join(res.issues)
            code = (
                "REVERSED_DOLLY_FOREGROUND_GROWTH"
                if "REVERSED_DOLLY_FOREGROUND_GROWTH" in iss_joined
                else "CAMERA_MOTION_MISMATCH"
            )
            _add_finding(
                {
                    "defect_code": code,
                    "shot_id": sid,
                    "scene_id": sid.split("_")[0] if "_" in sid else "",
                    "clip_path": str(cp),
                    "expected_movement_id": mv,
                    "details": iss_joined,
                    "metrics": res_d.get("measured_metrics") or {},
                }
            )

    # 7. Automated QA_06 visual identity scoring
    resolved_char_refs = dict(character_refs or {})
    if not resolved_char_refs and contract is not None:
        for cid, cs in contract.character_registry.items():
            if cs.reference_asset_path and Path(cs.reference_asset_path).is_file():
                resolved_char_refs[cid] = cs.reference_asset_path

    resolved_shot_frames = dict(shot_frames or {})
    if not resolved_shot_frames and contract is not None and resolved_char_refs:
        frames_dir = project_dir / "01_storyboard" / "frames"
        if frames_dir.is_dir():
            char_shots = [sh for sh in contract.shots if sh.character_ids]
            # Uniformly sample up to 24 character-bearing storyboard frames across the film
            if len(char_shots) > 24:
                step = len(char_shots) / 24.0
                char_shots = [char_shots[int(i * step)] for i in range(24)]
            for sh in char_shots:
                fp = frames_dir / f"{sh.shot_id}.png"
                if fp.is_file():
                    resolved_shot_frames[sh.shot_id] = {
                        "path": str(fp),
                        "character_ids": list(sh.character_ids),
                    }

    visual_scores: dict[str, float] | None = None
    qa06_dict: dict[str, Any] | None = None
    if contract is not None and resolved_shot_frames and resolved_char_refs:
        visual_scores = compute_visual_identity_scores(resolved_shot_frames, resolved_char_refs)
        qa06 = CentralQAEngine().gate_06_visual_continuity(contract, visual_scores)
        qa06_dict = qa06.to_dict()

    # 8. 4K cinema delivery resolution audit
    if include_4k_upscale_check and contract is not None:
        w = int(contract.resolution.width)
        h = int(contract.resolution.height)
        if w < 3840 or h < 2160:
            _add_finding(
                {
                    "defect_code": "LOW_RESOLUTION",
                    "shot_id": "MASTER",
                    "scene_id": "ALL",
                    "details": f"Delivery master resolution {w}x{h} is below 4K (3840x2160) cinema mastering target.",
                    "metrics": {
                        "current_width": w,
                        "current_height": h,
                        "target_width": 3840,
                        "target_height": 2160,
                    },
                }
            )

    findings_payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "project_dir": str(project_dir),
        "upscaler_profile": upscale_prof,
        "issue_codes": issue_codes,
        "findings_count": len(findings),
        "findings": findings,
        "continuity_report": continuity_report,
        "crowd_reports": crowd_reports,
        "temporal_reports_summary": {
            k: {
                "status": v.get("status"),
                "near_still_ratio": v.get("near_still_ratio"),
                "jump_ratio": v.get("jump_ratio"),
                "issue_codes": v.get("issue_codes"),
            }
            for k, v in temporal_reports.items()
        },
        "word_drift_reports": word_drift_reports,
        "camera_reports": {
            k: {
                "status": v.get("status"),
                "expected_movement_id": v.get("expected_movement_id"),
                "issues": v.get("issues"),
                "measured_metrics": v.get("measured_metrics"),
            }
            for k, v in camera_reports.items()
        },
        "visual_scores": visual_scores,
        "qa_06_visual_continuity": qa06_dict,
    }
    findings_json = audit_dir / "stage_2_findings.json"
    _write_json(findings_json, findings_payload)

    status = "AUDIT_FINDINGS" if findings else "PASS"
    checks = {
        "upscaler_model": upscale_prof.get("model_name"),
        "anime_model_forbidden": "realesr-animevideov3" in (upscale_prof.get("forbidden_models") or []),
        "scenes_crowd_audited": len(crowd_reports),
        "clips_temporal_audited": len(temporal_reports),
        "dialogue_lines_word_audited": len(word_pairs),
        "camera_shots_audited": len(camera_reports),
        "visual_identity_shots_scored": len(visual_scores or {}),
        "findings_count": len(findings),
        "issue_codes": issue_codes,
    }
    return _write_stage_receipt(
        audit_dir,
        HollywoodStage.STAGE_2_VISUAL_QA_CROWD_CAMERA,
        status=status,
        input_sha256=input_sha,
        predecessor_receipt_sha256=predecessor_sha,
        artifacts={"stage_2_findings": _artifact_record(findings_json)},
        checks=checks,
    )


def _exec_stage_3(
    project_dir: Path,
    audit_dir: Path,
    predecessor_sha: str,
) -> dict[str, Any]:
    findings_json = audit_dir / "stage_2_findings.json"
    if not findings_json.is_file():
        raise StageOrderViolationError(
            f"Stage 3 requires Stage 2 findings artifact at {findings_json}."
        )
    findings_data = json.loads(findings_json.read_text(encoding="utf-8"))
    input_sha = _canonical_dict_sha256(
        {
            "predecessor_sha": predecessor_sha,
            "stage_2_findings_sha256": compute_sha256(findings_json),
        }
    )

    plan_json = audit_dir / "stage_3_repair_plan.json"
    plan = build_surgical_repair_plan(findings_data, plan_json)

    # Generate explicit Colab offload job manifests for heavy 16GB+ repair actions (non-destructive!)
    offload_dir = audit_dir / "colab_offload_jobs"
    generated_manifests: list[str] = []
    for act in plan.get("actions") or []:
        shot_id = str(act.get("shot_id") or "SHOT")
        safe_shot = re.sub(r"[^A-Za-z0-9._-]+", "_", shot_id).strip("_") or "SHOT"
        if act.get("action") == "RECAPTURE_CAMERA_TRAJECTORY":
            mv_id = str(
                next(
                    (
                        f.get("expected_movement_id")
                        for f in (findings_data.get("findings") or [])
                        if f.get("shot_id") == shot_id and f.get("expected_movement_id")
                    ),
                    "dolly_out",
                )
            )
            m_res = recapture_camera_trajectory(
                act.get("clip_path") or (project_dir / f"{safe_shot}.mp4"),
                mv_id,
                offload_dir / f"{act['repair_id']}_{safe_shot}_recam.json",
            )
            if m_res.get("manifest_path"):
                generated_manifests.append(m_res["manifest_path"])
        elif act.get("dispatcher") == "repair_shot_lipsync" and act.get("execution_profile") == "COLAB_OFFLOAD_16GB_PLUS":
            m_res = repair_shot_lipsync(
                act.get("clip_path") or (project_dir / f"{safe_shot}.mp4"),
                project_dir / "04_audio" / f"{safe_shot}_corrected.wav",
                offload_dir / f"{act['repair_id']}_{safe_shot}_lipsync.json",
            )
            if m_res.get("manifest_path"):
                generated_manifests.append(m_res["manifest_path"])

    upscale_prof = resolve_upscaler_profile(
        "cinema_live_action",
        prefer_offload=True,
        target_width=3840,
        target_height=2160,
    )
    upscale_manifest = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "profile": upscale_prof,
        "target_resolution": "3840x2160",
        "execution_profile": upscale_prof.get("heavy_model_routing", {}).get("SeedVR2", "COLAB_OFFLOAD_16GB_PLUS"),
        "local_fallback_engine": upscale_prof.get("model_name"),
        "forbidden_models": upscale_prof.get("forbidden_models"),
    }
    upscale_manifest_json = audit_dir / "stage_3_upscale_manifest.json"
    _write_json(upscale_manifest_json, upscale_manifest)

    colab_manifest = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "hardware_profile": plan.get("hardware_profile"),
        "heavy_offload_profile": plan.get("heavy_offload_profile"),
        "colab_offload_jobs_count": len(plan.get("colab_offload_jobs") or []),
        "colab_offload_jobs": plan.get("colab_offload_jobs") or [],
        "generated_job_manifests": generated_manifests,
        "upscale_4k_job": upscale_manifest,
    }
    colab_manifest_json = audit_dir / "stage_3_colab_offload_manifest.json"
    _write_json(colab_manifest_json, colab_manifest)

    artifacts = {
        "stage_3_repair_plan": _artifact_record(plan_json),
        "stage_3_upscale_manifest": _artifact_record(upscale_manifest_json),
        "stage_3_colab_offload_manifest": _artifact_record(colab_manifest_json),
    }
    checks = {
        "total_findings_mapped": plan.get("total_findings", 0),
        "summary_by_action": plan.get("summary_by_action", {}),
        "summary_by_execution_profile": plan.get("summary_by_execution_profile", {}),
        "regen_required_count": len(plan.get("regen_required_shots") or []),
        "colab_offload_jobs_count": len(plan.get("colab_offload_jobs") or []),
        "local_repair_jobs_count": len(plan.get("local_repair_jobs") or []),
        "upscaler_selected_engine": upscale_prof.get("selected_engine"),
        "upscaler_anime_blocked": "realesr-animevideov3" in (upscale_prof.get("forbidden_models") or []),
    }
    return _write_stage_receipt(
        audit_dir,
        HollywoodStage.STAGE_3_SURGICAL_REPAIR_AND_4K,
        status="PASS",
        input_sha256=input_sha,
        predecessor_receipt_sha256=predecessor_sha,
        artifacts=artifacts,
        checks=checks,
    )


def _exec_stage_4(
    project_dir: Path,
    audit_dir: Path,
    predecessor_sha: str,
    prior_chain: dict[str, Any],
    *,
    blackbox_breakdown_json: Path | str | None = None,
    inspection_receipt_json: Path | str | None = None,
    enforce_blackbox_audit: bool = False,
) -> dict[str, Any]:
    files = _discover_project_files(project_dir)
    master_p = files["master_path"]
    manifest_p = files["render_manifest_path"]
    manifest_data = json.loads(manifest_p.read_text(encoding="utf-8")) if manifest_p else {}

    protected_master_sha_live = compute_sha256(master_p) if master_p else None
    expected_master_sha: str | None = None
    if master_p is not None and master_p.name == PROTECTED_V1_MASTER_NAME:
        expected_master_sha = PROTECTED_V1_MASTER_SHA256
    elif manifest_data.get("master_sha256"):
        expected_master_sha = str(manifest_data["master_sha256"])

    protected_master_verified = (
        True
        if (master_p is None or expected_master_sha is None)
        else (protected_master_sha_live == expected_master_sha)
    )

    stage2_findings = json.loads((audit_dir / "stage_2_findings.json").read_text(encoding="utf-8"))
    stage3_plan = json.loads((audit_dir / "stage_3_repair_plan.json").read_text(encoding="utf-8"))

    stage3_actions = list(stage3_plan.get("actions") or [])
    stage3_total_actions = int(
        stage3_plan.get("total_findings")
        if stage3_plan.get("total_findings") is not None
        else len(stage3_actions)
    )
    all_marked_executed = bool(
        stage3_plan.get("repairs_executed") or stage3_plan.get("all_repairs_executed")
    )
    pending_repairs: list[dict[str, Any]] = []
    if not all_marked_executed:
        if stage3_actions:
            for act in stage3_actions:
                if not isinstance(act, Mapping):
                    continue
                act_done = bool(act.get("executed")) or str(act.get("status") or "").upper() in {
                    "EXECUTED",
                    "REPAIRED_LOCAL",
                    "COMPLETED",
                    "APPLIED",
                }
                if not act_done:
                    rep_out = str(act.get("repaired_clip_path") or act.get("out_path") or "").strip()
                    if rep_out:
                        rp = Path(rep_out)
                        if rp.is_file() and rp.suffix.lower() in {".mp4", ".mov", ".wav"} and rp.stat().st_size > 0:
                            act_done = True
                if not act_done:
                    pending_repairs.append(dict(act))
        elif stage3_total_actions > 0:
            pending_repairs = [{"repair_id": f"PENDING_{i + 1}"} for i in range(stage3_total_actions)]
    pending_repairs_count = len(pending_repairs)

    # Optional Wave 4 Black-Box Post-Master Audit + Anti-Blind-Approval inspection verification
    blackbox_summary: dict[str, Any] | None = None
    blackbox_ok = True
    inspection_proof_summary: dict[str, Any] | None = None
    inspection_proof_ok = True

    existing_bb_report = audit_dir / "blackbox_audit_report.json"
    if blackbox_breakdown_json is not None or existing_bb_report.is_file() or enforce_blackbox_audit:
        from .blackbox_audit import run_blackbox_postmaster_audit, verify_inspection_proof_receipt

        if blackbox_breakdown_json is not None:
            contract_obj = None
            if files.get("contract_path") and Path(files["contract_path"]).is_file():
                contract_obj = ProductionContract.from_dict(
                    json.loads(Path(files["contract_path"]).read_text(encoding="utf-8"))
                )
            edl_obj = None
            if files.get("edl_path") and Path(files["edl_path"]).is_file():
                edl_obj = EditDecisionList.from_dict(json.loads(Path(files["edl_path"]).read_text(encoding="utf-8")))
            blackbox_summary = run_blackbox_postmaster_audit(
                master_p or "",
                contract=contract_obj,
                edl=edl_obj,
                breakdown_json=blackbox_breakdown_json,
                out_dir=audit_dir,
            )
        elif existing_bb_report.is_file():
            blackbox_summary = json.loads(existing_bb_report.read_text(encoding="utf-8"))
        elif enforce_blackbox_audit and master_p is not None and master_p.is_file():
            contract_obj = None
            if files.get("contract_path") and Path(files["contract_path"]).is_file():
                contract_obj = ProductionContract.from_dict(
                    json.loads(Path(files["contract_path"]).read_text(encoding="utf-8"))
                )
            edl_obj = None
            if files.get("edl_path") and Path(files["edl_path"]).is_file():
                edl_obj = EditDecisionList.from_dict(json.loads(Path(files["edl_path"]).read_text(encoding="utf-8")))
            blackbox_summary = run_blackbox_postmaster_audit(
                master_p,
                contract=contract_obj,
                edl=edl_obj,
                out_dir=audit_dir,
            )

        if blackbox_summary is not None:
            blackbox_ok = bool(blackbox_summary.get("ok"))
        elif enforce_blackbox_audit:
            blackbox_ok = False

        rec_path = (
            Path(inspection_receipt_json)
            if inspection_receipt_json is not None
            else (audit_dir / "blackbox_inspection_receipt.json")
        )
        if inspection_receipt_json is not None or rec_path.is_file() or enforce_blackbox_audit:
            inspection_proof_summary = verify_inspection_proof_receipt(
                rec_path if rec_path.is_file() else None,
                expected_master_sha256=protected_master_sha_live,
            )
            inspection_proof_ok = bool(inspection_proof_summary.get("ok"))

    input_sha = _canonical_dict_sha256(
        {
            "predecessor_sha": predecessor_sha,
            "chain_hashes": [c["receipt_sha256"] for c in prior_chain.get("chain") or []],
            "protected_master_sha256": protected_master_sha_live,
        }
    )

    stage4_passed = protected_master_verified and (
        (not enforce_blackbox_audit) or (blackbox_ok and inspection_proof_ok)
    )
    if not stage4_passed:
        status = "FAIL"
    elif pending_repairs_count > 0:
        status = "AUDIT_FINDINGS"
    else:
        status = "PASS"

    summary_payload = {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "project_dir": str(project_dir),
        "audit_dir": str(audit_dir),
        "chain_verified": True,
        "verified_predecessors": prior_chain.get("chain"),
        "protected_master": {
            "path": str(master_p) if master_p else None,
            "expected_sha256": expected_master_sha,
            "live_sha256": protected_master_sha_live,
            "verified_unmodified": protected_master_verified,
        },
        "stage_2_summary": {
            "findings_count": stage2_findings.get("findings_count", 0),
            "issue_codes": stage2_findings.get("issue_codes", []),
        },
        "stage_3_summary": {
            "total_actions": stage3_total_actions,
            "pending_repairs_count": pending_repairs_count,
            "repairs_pending": pending_repairs_count > 0,
            "summary_by_action": stage3_plan.get("summary_by_action", {}),
            "summary_by_execution_profile": stage3_plan.get("summary_by_execution_profile", {}),
            "regen_required_shots": stage3_plan.get("regen_required_shots", []),
        },
        "blackbox_postmaster_audit": blackbox_summary,
        "inspection_proof_verification": inspection_proof_summary,
        "final_status": status,
    }
    summary_json = audit_dir / "hollywood_audit_summary.json"
    _write_json(summary_json, summary_payload)

    checks = {
        "chain_0_to_3_verified": True,
        "protected_master_verified": protected_master_verified,
        "protected_master_sha256": protected_master_sha_live,
        "stage_2_findings_count": stage2_findings.get("findings_count", 0),
        "stage_3_actions_planned": stage3_total_actions,
        "stage_3_pending_repairs_count": pending_repairs_count,
        "stage_3_repairs_executed": pending_repairs_count == 0,
    }
    if blackbox_summary is not None or enforce_blackbox_audit:
        checks["blackbox_audit_status"] = (blackbox_summary or {}).get("status", "UNKNOWN")
        checks["blackbox_audit_ok"] = blackbox_ok
    if inspection_proof_summary is not None or enforce_blackbox_audit:
        checks["inspection_proof_verified"] = inspection_proof_ok

    return _write_stage_receipt(
        audit_dir,
        HollywoodStage.STAGE_4_FINAL_AUDIT_APPROVAL,
        status=status,
        input_sha256=input_sha,
        predecessor_receipt_sha256=predecessor_sha,
        artifacts={"hollywood_audit_summary": _artifact_record(summary_json)},
        checks=checks,
    )


def run_stage(
    stage: HollywoodStage | int | str,
    project_dir: Path | str,
    out_dir: Path | str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Execute one Hollywood pipeline stage strictly enforcing prior cryptographic receipts.

    Raises `StageOrderViolationError` whenever any prior stage (`0..N-1`) receipt is
    missing, out of sequence, tampered with, or has a blocking status.
    """
    target = resolve_stage(stage)
    idx = _STAGE_INDEX_BY_STAGE[target]
    proj = Path(project_dir)
    audit_dir = Path(out_dir) if out_dir is not None else (proj / "07_hollywood_audit")

    predecessor_sha: str | None = None
    prior_chain: dict[str, Any] = {}
    if idx >= 1:
        prior_chain = verify_hollywood_stage_chain(audit_dir, up_to_stage=idx - 1)
        predecessor_sha = str(prior_chain["last_receipt_sha256"])

    audit_dir.mkdir(parents=True, exist_ok=True)

    if target == HollywoodStage.STAGE_0_ARSENAL_PREFLIGHT:
        return _exec_stage_0(proj, audit_dir)
    if target == HollywoodStage.STAGE_1_AUDIO_EDITORIAL_FINISHING:
        assert predecessor_sha is not None
        return _exec_stage_1(proj, audit_dir, predecessor_sha)
    if target == HollywoodStage.STAGE_2_VISUAL_QA_CROWD_CAMERA:
        assert predecessor_sha is not None
        return _exec_stage_2(proj, audit_dir, predecessor_sha, **kwargs)
    if target == HollywoodStage.STAGE_3_SURGICAL_REPAIR_AND_4K:
        assert predecessor_sha is not None
        return _exec_stage_3(proj, audit_dir, predecessor_sha)
    if target == HollywoodStage.STAGE_4_FINAL_AUDIT_APPROVAL:
        assert predecessor_sha is not None
        return _exec_stage_4(proj, audit_dir, predecessor_sha, prior_chain, **kwargs)

    raise StageOrderViolationError(f"Unsupported Hollywood stage: {target}")


def run_hollywood_audit(
    project_dir: Path | str,
    out_dir: Path | str | None = None,
    **stage2_kwargs: Any,
) -> dict[str, Any]:
    """Execute Stage 0 -> 1 -> 2 -> 3 -> 4 sequentially into `<project_dir>/07_hollywood_audit`."""
    proj = Path(project_dir)
    audit_dir = Path(out_dir) if out_dir is not None else (proj / "07_hollywood_audit")

    receipts: dict[str, dict[str, Any]] = {}
    for st in HOLLYWOOD_STAGE_SEQUENCE:
        kw = stage2_kwargs if st == HollywoodStage.STAGE_2_VISUAL_QA_CROWD_CAMERA else {}
        rec = run_stage(st, proj, out_dir=audit_dir, **kw)
        receipts[st.value] = rec
        if rec.get("status") == "FAIL":
            break

    final_receipt = receipts[list(receipts.keys())[-1]]
    chain_ok = final_receipt.get("stage") == HollywoodStage.STAGE_4_FINAL_AUDIT_APPROVAL.value and final_receipt.get("status") != "FAIL"
    chain_report = verify_hollywood_stage_chain(audit_dir, up_to_stage=4) if chain_ok else None

    return {
        "ok": bool(chain_ok and final_receipt.get("status") == "PASS"),
        "status": final_receipt.get("status"),
        "project_dir": str(proj),
        "audit_dir": str(audit_dir),
        "chain_verified": bool(chain_report and chain_report.get("ok")),
        "receipts": receipts,
    }
