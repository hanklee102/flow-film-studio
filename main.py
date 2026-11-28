"""Muse Studio / Hành Trình Studio — CLI Entrypoint & App Launcher."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from studio.config import APP_NAME, APP_VERSION, DEFAULT_PORT, ensure_runtime_dirs
from studio.db import DB
from studio.events import hub
from studio.film_service import FilmStudioService
from studio.queue_service import StudioQueueService
from studio.series_service import SeriesStudioService
from studio.server import create_app


def find_available_port(host: str = "127.0.0.1", preferred_port: int = DEFAULT_PORT, max_tries: int = 50) -> int:
    """Return `preferred_port` if free on `host`, otherwise scan upward for an available port."""
    bind_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    for offset in range(max(1, max_tries)):
        candidate = preferred_port + offset
        if candidate > 65535:
            break
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if os.name == "nt":
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((bind_host, candidate))
                return candidate
            except OSError:
                continue
    raise RuntimeError(f"Không tìm thấy cổng trống từ {preferred_port} trên {host}.")


def _is_existing_studio_alive(host: str, port: int, timeout: float = 1.2) -> bool:
    """Check if an instance of Studio is already serving on host:port."""
    check_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{check_host}:{port}/api/state"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _find_chromium_app_binary() -> str | None:
    """Locate Chrome or Edge on Windows/cross-platform for sleek `--app=` window mode."""
    candidates: list[str] = []
    for cmd in ("chrome", "google-chrome", "msedge", "chromium"):
        found = shutil.which(cmd)
        if found:
            candidates.append(found)

    if os.name == "nt":
        env_roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_paths = [
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
        ]
        for root in env_roots:
            if not root:
                continue
            for rel in rel_paths:
                exe = Path(root) / rel
                if exe.is_file():
                    candidates.append(str(exe))

    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def open_app_window(url: str) -> None:
    """Launch Chrome/Edge in standalone `--app=<url>` window, falling back to default browser."""
    exe = _find_chromium_app_binary()
    if exe:
        try:
            creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            subprocess.Popen(
                [exe, f"--app={url}", "--new-window"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags if os.name == "nt" else 0,
            )
            return
        except Exception:
            pass
    webbrowser.open(url)


def _wait_and_open_ui(host: str, port: int) -> None:
    """Wait until local uvicorn socket accepts HTTP requests, then open Studio UI."""
    target_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{target_host}:{port}"
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((target_host, port), timeout=0.3):
                break
        except OSError:
            time.sleep(0.15)
    open_app_window(url)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flow-film-studio",
        description=f"{APP_NAME} v{APP_VERSION} — Hệ Sinh Thái Làm Phim, Du Lịch & Bán Hàng A–Z với Playwright Chromium & Meta Muse (muse.ai).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Địa chỉ host lắng nghe (mặc định: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Cổng HTTP ưu tiên (mặc định: {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--no-ui",
        action="store_true",
        help="Chạy máy chủ headless không tự mở cửa sổ trình duyệt",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Chuyển chế độ mặc định sang 'mock' (mô phỏng offline 100%% để kiểm thử)",
    )
    parser.add_argument(
        "--validate-contract",
        metavar="JSON_PATH",
        default="",
        help="Validate a ProductionContract or legacy story_bible.json and exit (0=PASS, 2=BLOCKED/FAIL)",
    )
    parser.add_argument(
        "--evaluate-release",
        nargs=2,
        metavar=("CONTRACT_JSON", "MASTER_MP4"),
        default=None,
        help="Run independent ReleaseManager conformance evaluation and exit (0=RELEASE_APPROVED, 2=BLOCKED/FAIL)",
    )
    parser.add_argument(
        "--hollywood-arsenal",
        action="store_true",
        help="Probe D:\\AI_Cinema_Arsenal, vendor tools, CUDA/VRAM, and RTX 3050 vs Colab offload routing (prints JSON).",
    )
    parser.add_argument(
        "--hollywood-stage",
        metavar="STAGE",
        default="",
        help="Execute one strictly ordered Hollywood pipeline stage (0|1|2|3|4|all) on --project-dir.",
    )
    parser.add_argument(
        "--project-dir",
        metavar="PROJECT_DIR",
        default="",
        help="Project directory for --hollywood-stage (e.g. output/the_date_that_changed_everything).",
    )
    parser.add_argument(
        "--out-dir",
        metavar="AUDIT_DIR",
        default="",
        help="Optional audit output directory (defaults to <project_dir>/07_hollywood_audit).",
    )
    parser.add_argument(
        "--hollywood-audit",
        metavar="PROJECT_DIR",
        default="",
        help="Run full Stage 0->1->2->3->4 Hollywood audit sequentially into <project_dir>/07_hollywood_audit/.",
    )
    parser.add_argument(
        "--export-preprod",
        metavar="CONTRACT_OR_BIBLE_JSON",
        default="",
        help="Export Tech Breakdown .xlsx and Literary Script .html from a ProductionContract or legacy story_bible.json.",
    )
    parser.add_argument(
        "--plan-json",
        metavar="CINEMATOGRAPHY_PLAN_JSON",
        default="",
        help="Optional CinematicShotPlan JSON path to enrich --export-preprod.",
    )
    parser.add_argument(
        "--blackbox-audit",
        metavar="MASTER_MP4",
        default="",
        help="Run Wave 4 Independent Black-Box Post-Master Audit on a rendered master MP4.",
    )
    parser.add_argument(
        "--contract",
        metavar="CONTRACT_JSON",
        default="",
        help="Optional ProductionContract JSON for --blackbox-audit expected shots & cast count.",
    )
    parser.add_argument(
        "--edl",
        metavar="EDL_JSON",
        default="",
        help="Optional signed EDL JSON for --blackbox-audit exact cut boundaries.",
    )
    parser.add_argument(
        "--rea-breakdown",
        metavar="BREAKDOWN_JSON",
        default="",
        help="Optional pre-generated rea-video decompose breakdown.json for --blackbox-audit.",
    )
    parser.add_argument(
        "--run-rea-video",
        action="store_true",
        help="Invoke `rea-video decompose` automatically during --blackbox-audit (falls back to native offline if absent).",
    )
    parser.add_argument(
        "--inspection-receipt",
        metavar="RECEIPT_JSON",
        default="",
        help="Optional Anti-Blind-Approval InspectionProofReceipt JSON to verify during --blackbox-audit.",
    )
    parser.add_argument(
        "--extract-review-pack",
        action="store_true",
        help="Extract mono audio WAV + keyframe contact strip PNG for human/agent inspection during --blackbox-audit.",
    )
    parser.add_argument(
        "--muse-pool-status",
        action="store_true",
        help="Provision and inspect status of all 4 isolated Playwright Muse accounts (data/profiles/muse_1..4).",
    )
    parser.add_argument(
        "--muse-login-4",
        action="store_true",
        help="Open 4 tiled Playwright Chromium windows (2x2 grid) to log in to 4 Muse accounts and save cookies.",
    )
    parser.add_argument(
        "--muse-pool-run",
        metavar="MANIFEST_JSON",
        default="",
        help="Run a Step 2A (ref), 2B (image/storyboard), or 2C (video) manifest across the 4-account Playwright Muse Pool.",
    )
    parser.add_argument(
        "--media-kind",
        choices=("video", "image", "ref"),
        default="video",
        help="Media kind for --muse-pool-run: ref (Step 2A 1-account anchor), image (Step 2B 4-acc), video (Step 2C 4-acc I2V).",
    )
    parser.add_argument(
        "--accounts",
        type=int,
        default=4,
        help="Number of isolated Playwright Muse accounts in pool (default: 4).",
    )
    parser.add_argument(
        "--tabs-per-account",
        type=int,
        default=1,
        help="Concurrent tabs per Muse account (default: 1 to eliminate Hatch cross-tab workspace collisions; 4 accounts x 1 tab = 4 isolated streams).",
    )
    parser.add_argument(
        "--offscreen",
        action="store_true",
        help="Launch Playwright Muse browsers offscreen (--window-position=-32000,-32000).",
    )
    parser.add_argument(
        "--workspace-first-frame-dir",
        default="",
        help="Optional pre-seeded Hatch workspace folder (e.g. /home/hatch/workspace/cedar_sb) for zero-upload I2V start-frame locking.",
    )
    parser.add_argument(
        "--bypass-gate2-for-test",
        "--bypass-ep-gates-for-test",
        dest="bypass_gate2_for_test",
        action="store_true",
        help="Bypass EP Gate 1/2 & Locked-Frame Step-3 policy checks during offline mock tests of --muse-pool-run.",
    )
    parser.add_argument(
        "--compile-preprod",
        action="store_true",
        help="Compile production_contract.json -> cinematography_plan.json + storyboard_specs.json + compiled_prompts.json (Katz P5, 74 moves, <=65%% angles, Step-3 Locked-Frame) on --project-dir.",
    )
    parser.add_argument(
        "--provider",
        default="muse_video_default",
        help="Video provider profile for --compile-preprod (default: muse_video_default).",
    )
    parser.add_argument(
        "--cinema-style",
        default="prestige_drama",
        help="Cinematography style profile for --compile-preprod (default: prestige_drama).",
    )
    parser.add_argument(
        "--strict-wave5",
        action="store_true",
        help="Fail --validate-contract or --compile-preprod on Wave 5 dramaturgy/variety violations.",
    )
    parser.add_argument(
        "--compact-muse",
        action="store_true",
        help="Use compact Muse prompt formatting during --compile-preprod.",
    )
    parser.add_argument(
        "--run-previz",
        action="store_true",
        help="Run Wave 1C Selective Blender Previz on --project-dir (0 credit; skips static portrait shots).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Dry-run mode for --run-previz (compiles 3D specs + geometry safety audit without launching Blender).",
    )
    parser.add_argument(
        "--run-audio-pipeline",
        action="store_true",
        help="Run Dept 3.1 Audio Pipeline (Demucs 48kHz -> Seed-VC -> Room IR -> Living Foley -> BGM Fatigue) on --project-dir.",
    )
    parser.add_argument(
        "--bgm-wav",
        default="",
        help="Optional BGM WAV path for --run-audio-pipeline loop-fatigue audit.",
    )
    parser.add_argument(
        "--render-master",
        action="store_true",
        help="Run Dept 3.2 + 3.4 Master Render (J/L-cuts, Silence Pockets, Living Foley, Kodak 2383 Prestige) on --project-dir.",
    )
    parser.add_argument(
        "--cinema-look",
        default="kodak_2383_prestige",
        help="Cinema look profile for --render-master (default: kodak_2383_prestige).",
    )
    parser.add_argument(
        "--bgm-mood",
        default="dramatic",
        help="BGM mood for --render-master (default: dramatic).",
    )
    parser.add_argument(
        "--evaluate-release-project",
        metavar="PROJECT_DIR",
        default="",
        help="Run strict Dept 4 independent ReleaseManager evaluation (QA_01..QA_12 + Gate 4 Reports + Master Validator + Black-Box + InspectionProof) on a project directory.",
    )
    parser.add_argument(
        "--dept2-preflight",
        action="store_true",
        help="Run Dept 2.1 5-Pillar Preflight (evaluate_provider_batch_readiness + cast visual separation + ASCII lock) on --project-dir.",
    )
    parser.add_argument(
        "--prepare-gate2",
        action="store_true",
        help="Run Dept 2.1 -> 4.1 Gate-2 prep (evaluate_first_frame_camera_fit + build_pairwise_raccord_strip) on --project-dir.",
    )
    parser.add_argument(
        "--run-vfx-triage",
        action="store_true",
        help="Run Dept 3.3 VFX Repair Triage (probe RTX 3050 vs Colab + read Gate-4 atomic reports -> vfx_triage_receipt.json) on --project-dir.",
    )
    parser.add_argument(
        "--run-gate4-qc",
        action="store_true",
        help="Run Dept 4 READ-ONLY Gate-4 Clip QC (5-point Atomic + Motion + Camera + LipSync + Strict Audio + Speech + Cast Voice + Blender Adherence) on --project-dir.",
    )
    parser.add_argument(
        "--sign-handoff",
        choices=("d1", "d2", "d3", "d4"),
        default="",
        help="Sign SHA-256 inter-department handoff (d1|d2|d3|d4) on --project-dir.",
    )
    parser.add_argument(
        "--signed-by",
        default="studio-lead",
        help="Signer ID/name for --sign-handoff.",
    )
    parser.add_argument(
        "--sign-inspection-receipt",
        action="store_true",
        help="Create human-only EP Gate-3 InspectionProofReceipt on --project-dir (AI actors rejected by is_automated_actor).",
    )
    parser.add_argument(
        "--inspected-by",
        default="",
        help="Human Executive Producer name for --sign-inspection-receipt.",
    )
    parser.add_argument(
        "--audio-files",
        nargs="+",
        default=None,
        help="List of audio evidence files listened to by human EP for --sign-inspection-receipt.",
    )
    parser.add_argument(
        "--visual-files",
        nargs="+",
        default=None,
        help="List of visual keyframe/contact strip files inspected by human EP for --sign-inspection-receipt.",
    )
    return parser


def _configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_console()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.validate_contract:
        import json
        from studio.cinematography import (
            CinematicShotPlan,
            audit_cinematography_variety,
            audit_fm18_multi_char_safety,
        )
        from studio.dialogue_timing import audit_dramaturgy_and_subtext, audit_pacing_and_dead_air
        from studio.production_contract import ProductionContract, import_legacy_story_bible, validate_contract
        from studio.qa_engine import CentralQAEngine

        p = Path(args.validate_contract)
        raw = json.loads(p.read_text(encoding="utf-8"))
        contract = (
            ProductionContract.from_dict(raw)
            if "production_id" in raw and "target_duration_frames" in raw
            else import_legacy_story_bible(p)
        )
        strict_w5 = bool(args.strict_wave5)
        rep = validate_contract(contract, strict_dramaturgy=strict_w5)
        dram_rep = audit_dramaturgy_and_subtext(contract, strict=strict_w5)
        pacing_rep = audit_pacing_and_dead_air(contract, strict=strict_w5)
        qa = CentralQAEngine()
        g1 = qa.gate_01_screenplay_feasibility(contract)
        g2 = qa.gate_02_plan_math_consistency(contract)
        g3 = qa.gate_03_registry_integrity(contract)
        ok = rep.valid and g1.status == "PASS" and g2.status == "PASS" and g3.status == "PASS"
        if strict_w5 and (dram_rep.status == "FAIL" or pacing_rep.status == "FAIL"):
            ok = False

        variety_rep = None
        fm18_rep = None
        if args.plan_json:
            plan = CinematicShotPlan.from_dict(
                json.loads(Path(args.plan_json).read_text(encoding="utf-8"))
            )
            fps_val = float(contract.fps_num) / float(max(1, contract.fps_den))
            variety_rep = audit_cinematography_variety(
                plan,
                fps=fps_val,
                max_single_camera_level_ratio=0.65,
                strict=strict_w5,
            )
            fm18_rep = audit_fm18_multi_char_safety(plan.shots)
            if strict_w5 and (variety_rep.get("status") == "FAIL" or not fm18_rep.get("ok", True)):
                ok = False

        out = {
            "ok": ok,
            "status": "PASS" if ok else ("FAIL" if any(g.status == "FAIL" for g in (g1, g2, g3)) else "REVIEW_REQUIRED"),
            "contract_validation": rep.to_dict(),
            "dramaturgy_audit": dram_rep.to_dict(),
            "pacing_audit": pacing_rep.to_dict() if hasattr(pacing_rep, "to_dict") else vars(pacing_rep),
            "variety_audit": variety_rep,
            "fm18_audit": fm18_rep,
            "gates": {g.gate_id: g.to_dict() for g in (g1, g2, g3)},
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0 if ok else 2

    if args.compile_preprod:
        import json
        from studio.workflow_runner import compile_preprod_from_contract

        if not args.project_dir:
            print("Error: --compile-preprod requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        res = compile_preprod_from_contract(
            args.project_dir,
            contract_path=args.contract or None,
            provider=args.provider,
            cinematography_style=args.cinema_style,
            strict=bool(args.strict_wave5),
            compact_muse_mode=bool(args.compact_muse),
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.run_previz:
        import json
        from studio.workflow_runner import run_selective_previz

        if not args.project_dir:
            print("Error: --run-previz requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        res = run_selective_previz(args.project_dir, dry_run=bool(args.dry_run))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.run_audio_pipeline:
        import json
        from studio.workflow_runner import run_audio_master_pipeline

        if not args.project_dir:
            print("Error: --run-audio-pipeline requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        res = run_audio_master_pipeline(
            args.project_dir,
            bgm_wav=args.bgm_wav or None,
            prefer_demucs=not bool(args.mock),
            enable_seed_vc=not bool(args.mock),
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.render_master:
        import json
        from studio.workflow_runner import render_cinema_master

        if not args.project_dir:
            print("Error: --render-master requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        out_p = Path(args.out_dir) if args.out_dir else None
        res = render_cinema_master(
            args.project_dir,
            out_path=out_p,
            cinema_look_profile=args.cinema_look,
            bgm_mood=args.bgm_mood,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.dept2_preflight:
        import json
        from studio.workflow_runner import run_dept2_preflight

        if not args.project_dir:
            print("Error: --dept2-preflight requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        res = run_dept2_preflight(args.project_dir, provider_id=args.provider)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.prepare_gate2:
        import json
        from studio.workflow_runner import prepare_gate2_storyboard_pack

        if not args.project_dir:
            print("Error: --prepare-gate2 requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        res = prepare_gate2_storyboard_pack(args.project_dir)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.run_vfx_triage:
        import json
        from studio.workflow_runner import run_vfx_triage_from_gate4

        if not args.project_dir:
            print("Error: --run-vfx-triage requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        res = run_vfx_triage_from_gate4(args.project_dir)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.run_gate4_qc and not args.evaluate_release_project:
        import json
        from studio.workflow_runner import run_gate4_clip_qc

        if not args.project_dir:
            print("Error: --run-gate4-qc requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        res = run_gate4_clip_qc(args.project_dir, is_mock=bool(args.mock))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.sign_handoff:
        import json
        from studio.workflow_runner import sign_project_handoff

        if not args.project_dir:
            print("Error: --sign-handoff requires --project-dir <project_dir>.", file=sys.stderr)
            return 2
        res = sign_project_handoff(
            args.project_dir,
            args.sign_handoff,
            signed_by=args.signed_by,
            require_previous=(args.sign_handoff != "d1"),
            require_ep_gate=(args.sign_handoff != "d1"),
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.sign_inspection_receipt:
        import json
        from studio.workflow_runner import sign_human_inspection_receipt

        if not args.project_dir or not args.inspected_by or not args.audio_files or not args.visual_files:
            print(
                "Error: --sign-inspection-receipt requires --project-dir, --inspected-by, --audio-files, and --visual-files.",
                file=sys.stderr,
            )
            return 2
        res = sign_human_inspection_receipt(
            args.project_dir,
            inspected_by=args.inspected_by,
            audio_files=args.audio_files,
            visual_files=args.visual_files,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2

    if args.evaluate_release_project:
        import json
        from studio.workflow_runner import evaluate_project_release

        res = evaluate_project_release(
            args.evaluate_release_project,
            contract_path=args.contract or None,
            inspection_receipt_path=args.inspection_receipt or None,
            run_gate4_if_missing=bool(args.run_gate4_qc),
            run_blackbox_if_missing=bool(args.run_rea_video),
            run_rea_video=bool(args.run_rea_video),
            require_extended_gates=True,
            require_blackbox_audit=True,
            require_inspection_proof=True,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("approved") else 2

    if args.evaluate_release:
        import json
        import tempfile
        from studio.artifact_registry import ArtifactRegistry
        from studio.edl_engine import EditDecisionList
        from studio.hollywood_qa import extract_visual_scores_from_atomic_reports
        from studio.production_contract import ProductionContract, import_legacy_story_bible
        from studio.release_manager import ReleaseManager

        c_path = Path(args.evaluate_release[0])
        m_path = Path(args.evaluate_release[1])
        proj_root = c_path.parent
        raw = json.loads(c_path.read_text(encoding="utf-8"))
        contract = (
            ProductionContract.from_dict(raw)
            if "production_id" in raw and "target_duration_frames" in raw
            else import_legacy_story_bible(c_path)
        )
        edl_obj = None
        for ecand in (
            Path(args.edl) if args.edl else None,
            proj_root / "05_master" / "edl.json",
            proj_root / "05_master" / "edit_decision_list.json",
            proj_root / "approved_timeline.edl.json",
        ):
            if ecand and ecand.is_file():
                edl_obj = EditDecisionList.load(ecand)
                break

        reg_file = next(
            (
                rc
                for rc in (
                    proj_root / "06_qa_reports" / "artifact_registry.json",
                    proj_root / "artifact_registry.json",
                )
                if rc.is_file()
            ),
            None,
        )
        atomic_reports = None
        visual_scores = None
        for acand in (
            proj_root / "06_qa_reports" / "atomic_clip_reports.json",
            proj_root / "07_hollywood_audit" / "atomic_clip_reports.json",
        ):
            if acand.is_file():
                ar_raw = json.loads(acand.read_text(encoding="utf-8"))
                atomic_reports = ar_raw.get("atomic_clip_reports") if isinstance(ar_raw.get("atomic_clip_reports"), dict) else ar_raw
                if isinstance(atomic_reports, dict) and atomic_reports:
                    visual_scores, _ = extract_visual_scores_from_atomic_reports(atomic_reports, contract=contract)
                break
        bb_rep = None
        for bcand in (
            proj_root / "06_qa_reports" / "blackbox_audit_report.json",
            proj_root / "06_qa_reports" / "blackbox_audit" / "blackbox_audit_report.json",
        ):
            if bcand.is_file():
                bb_rep = json.loads(bcand.read_text(encoding="utf-8"))
                break
        insp_rec = None
        if args.inspection_receipt and Path(args.inspection_receipt).is_file():
            insp_rec = json.loads(Path(args.inspection_receipt).read_text(encoding="utf-8"))

        if reg_file is not None:
            reg = ArtifactRegistry(reg_file)
            rm = ReleaseManager()
            decision = rm.evaluate_release(
                contract=contract,
                registry=reg,
                edl=edl_obj,
                master_path=m_path,
                srt_path=m_path.with_suffix(".srt") if m_path.with_suffix(".srt").is_file() else None,
                visual_scores=visual_scores,
                atomic_clip_reports=atomic_reports,
                blackbox_audit_report=bb_rep,
                inspection_receipt=insp_rec,
                require_extended_gates=bool(edl_obj is not None and atomic_reports is not None),
                require_blackbox_audit=bool(bb_rep is not None),
                require_inspection_proof=bool(insp_rec is not None),
            )
        else:
            with tempfile.TemporaryDirectory() as td:
                reg = ArtifactRegistry(Path(td) / "reg.json")
                rm = ReleaseManager()
                decision = rm.evaluate_release(
                    contract=contract,
                    registry=reg,
                    edl=edl_obj,
                    master_path=m_path,
                )
        print(json.dumps(decision.to_dict(), indent=2, ensure_ascii=False))
        return 0 if decision.approved else 2

    if args.hollywood_arsenal:
        import json
        from studio.hollywood_arsenal import probe_hollywood_arsenal

        print(json.dumps(probe_hollywood_arsenal(), indent=2, ensure_ascii=False))
        return 0

    if args.hollywood_stage:
        import json
        from studio.hollywood_pipeline import StageOrderViolationError, run_hollywood_audit, run_stage

        if not args.project_dir:
            print("Error: --hollywood-stage requires --project-dir <dir>.", file=sys.stderr)
            return 2

        out_dir = args.out_dir or None
        try:
            if str(args.hollywood_stage).strip().lower() == "all":
                res = run_hollywood_audit(args.project_dir, out_dir=out_dir)
                print(json.dumps(res, indent=2, ensure_ascii=False))
                return 0 if (res.get("chain_verified") and res.get("status") != "FAIL") else 2
            res = run_stage(args.hollywood_stage, args.project_dir, out_dir=out_dir)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0 if res.get("status") != "FAIL" else 2
        except StageOrderViolationError as exc:
            err_payload = {
                "ok": False,
                "error": "StageOrderViolationError",
                "detail": str(exc),
            }
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
            print(f"StageOrderViolationError: {exc}", file=sys.stderr)
            return 2

    if args.hollywood_audit:
        import json
        from studio.hollywood_pipeline import StageOrderViolationError, run_hollywood_audit

        out_dir = args.out_dir or None
        try:
            res = run_hollywood_audit(args.hollywood_audit, out_dir=out_dir)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0 if (res.get("chain_verified") and res.get("status") != "FAIL") else 2
        except StageOrderViolationError as exc:
            err_payload = {
                "ok": False,
                "error": "StageOrderViolationError",
                "detail": str(exc),
            }
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
            print(f"StageOrderViolationError: {exc}", file=sys.stderr)
            return 2

    if args.export_preprod:
        import json
        from studio.cinematography import CinematicShotPlan
        from studio.preprod_export import export_preprod_package
        from studio.production_contract import ProductionContract, import_legacy_story_bible

        p = Path(args.export_preprod)
        raw = json.loads(p.read_text(encoding="utf-8"))
        contract = (
            ProductionContract.from_dict(raw)
            if "production_id" in raw and "target_duration_frames" in raw
            else import_legacy_story_bible(p)
        )
        plan = None
        if args.plan_json:
            plan = CinematicShotPlan.from_dict(
                json.loads(Path(args.plan_json).read_text(encoding="utf-8"))
            )
        out_dir = Path(args.out_dir) if args.out_dir else (p.parent / "06_preprod_exports")
        res = export_preprod_package(contract, out_dir, cinematography_plan=plan)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.blackbox_audit:
        import json
        from studio.blackbox_audit import (
            run_blackbox_postmaster_audit,
            verify_inspection_proof_receipt,
        )
        from studio.edl_engine import EditDecisionList
        from studio.production_contract import ProductionContract, import_legacy_story_bible

        contract = None
        if args.contract:
            cp = Path(args.contract)
            raw_c = json.loads(cp.read_text(encoding="utf-8"))
            contract = (
                ProductionContract.from_dict(raw_c)
                if "production_id" in raw_c and "target_duration_frames" in raw_c
                else import_legacy_story_bible(cp)
            )
        edl = None
        if args.edl:
            edl = EditDecisionList.from_dict(json.loads(Path(args.edl).read_text(encoding="utf-8")))

        out_dir = Path(args.out_dir) if args.out_dir else None
        report = run_blackbox_postmaster_audit(
            args.blackbox_audit,
            contract=contract,
            edl=edl,
            breakdown_json=args.rea_breakdown or None,
            run_rea_video=bool(args.run_rea_video),
            out_dir=out_dir,
            extract_review_pack=bool(args.extract_review_pack),
        )
        overall_ok = bool(report.get("ok"))
        if args.inspection_receipt:
            proof = verify_inspection_proof_receipt(
                args.inspection_receipt,
                expected_master_sha256=report.get("master_sha256") or None,
            )
            report["inspection_proof"] = proof
            overall_ok = overall_ok and bool(proof.get("ok"))
            if not proof.get("ok"):
                report["ok"] = False
                report["status"] = "FAIL"
                report["issue_codes"] = list(
                    dict.fromkeys([*(report.get("issue_codes") or []), *(proof.get("issue_codes") or [])])
                )
                report["issues"] = [*(report.get("issues") or []), *(proof.get("issues") or [])]

        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if overall_ok else 2

    if args.muse_pool_status or args.muse_login_4 or args.muse_pool_run:
        import asyncio
        import json
        from studio.muse_pool import MultiAccountMusePool
        from studio.proxy_manager import ProxyManager

        ensure_runtime_dirs()
        db = DB()
        proxy_mgr = ProxyManager(db=db)
        is_video_stage = bool(args.muse_pool_run and str(args.media_kind).lower() == "video")
        enforce_ep_gates = bool(args.muse_pool_run) and (not bool(args.bypass_gate2_for_test))
        enforce_step2c_guards = is_video_stage and enforce_ep_gates
        pool = MultiAccountMusePool(
            db=db,
            proxy_manager=proxy_mgr,
            hub=hub,
            mock_mode=bool(args.mock),
            account_count=max(1, int(args.accounts)),
            tabs_per_account=max(1, int(args.tabs_per_account)),
            offscreen=bool(args.offscreen),
            enforce_ep_gate1=enforce_ep_gates,
            enforce_ep_gate2=enforce_step2c_guards,
            enforce_locked_frame_policy=enforce_step2c_guards,
            auto_inspect_step4=is_video_stage,
            workspace_first_frame_dir=str(getattr(args, "workspace_first_frame_dir", "") or ""),
        )
        if args.muse_pool_status:
            st = pool.probe_pool_status()
            print(json.dumps(st, indent=2, ensure_ascii=False))
            return 0
        if args.muse_login_4:
            res = asyncio.run(pool.open_login_sessions(timeout_sec=600.0))
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0 if res.get("ok") else 2
        if args.muse_pool_run:
            if not args.project_dir:
                print("Error: --muse-pool-run requires --project-dir <project_dir>.", file=sys.stderr)
                return 2
            res = asyncio.run(
                pool.run_manifest(
                    args.muse_pool_run,
                    args.project_dir,
                    media_kind=args.media_kind,
                )
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0 if res.get("ok") else 2

    ensure_runtime_dirs()

    # Single-instance check when launching interactive desktop UI on default port
    if not args.no_ui and not args.mock and _is_existing_studio_alive(args.host, args.port):
        existing_url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}"
        print(f"[{APP_NAME}] Phát hiện phiên Studio đang chạy tại {existing_url} — đang mở giao diện...")
        open_app_window(existing_url)
        return 0

    port = find_available_port(host=args.host, preferred_port=args.port)

    db = DB()
    if args.mock:
        db.set_settings({"mode": "mock"})
        hub.log("Khởi động ở chế độ Mô Phỏng Offline (--mock).", level="info")

    # Try instantiating Playwright Muse controller or fallback to flow controller
    flow = None
    try:
        from studio.muse import MusePage
        flow = MusePage(hub=hub, mock_mode=bool(args.mock))
    except Exception:
        try:
            from studio.google_flow import GoogleFlowController
            flow = GoogleFlowController(db=db, hub=hub)
        except Exception:
            flow = None

    film_service = FilmStudioService(db=db, flow=flow, hub=hub)
    series_service = SeriesStudioService(db=db, flow=flow, film_service=film_service, hub=hub)
    queue_service = StudioQueueService(
        db=db,
        film_service=film_service,
        series_service=series_service,
        hub=hub,
    )

    travel_service = None
    try:
        from studio.travel_service import TravelStudioService
        from studio import postprod as postprod_mod
        travel_service = TravelStudioService(db=db, flow=flow, postprod=postprod_mod)
    except Exception:
        pass

    specialty_service = None
    try:
        from studio.specialty_studios import SpecialtyStudioService
        from studio import postprod as postprod_mod
        specialty_service = SpecialtyStudioService(db=db, flow=flow, postprod=postprod_mod)
    except Exception:
        pass

    proxy_manager = None
    try:
        from studio.proxy_manager import ProxyManager
        proxy_manager = ProxyManager(db=db)
    except Exception:
        pass

    app = create_app(
        db=db,
        flow=flow,
        film_service=film_service,
        series_service=series_service,
        queue_service=queue_service,
        travel_service=travel_service,
        specialty_service=specialty_service,
        proxy_manager=proxy_manager,
    )

    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{port}"
    hub.log(f"{APP_NAME} v{APP_VERSION} sẵn sàng tại {url}", level="info")
    print(f"[{APP_NAME} v{APP_VERSION}] Listening on {url} (mode={db.get_settings().get('mode')})")

    if not args.no_ui:
        opener = threading.Thread(target=_wait_and_open_ui, args=(args.host, port), daemon=True)
        opener.start()

    uvicorn.run(app, host=args.host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
