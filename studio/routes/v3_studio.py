"""V3 10-Stage Studio, Preprod, Multimodal QC, Recovery, Queue & Series Continuity Routes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..generation_engine import MODEL_CAPABILITIES
from ..multimodal_qc import can_include_in_master
from ..postprod import LOUDNESS_PRESETS
from ..state_machine import PIPELINE_MODE_CONFIGS, STAGE_ORDER, STAGE_SPECS
from ._helpers import v3_err as _v3_err

__all__ = ["build_v3_studio_routes"]


def build_v3_studio_routes(
    *,
    db_inst: Any,
    film_svc: Any,
    series_svc: Any,
    queue_svc: Any,
) -> list[Route]:
    from ..server import (
        _ALLOWED_BACKUP_EXTENSIONS,
        _allowed_backup_roots,
        _check_sqlite_integrity,
        _mask_settings,
        _maybe_await,
        _read_json,
        _validate_backup_path,
        _validate_media_path,
    )

    def _mask_v3_overview(raw: dict[str, Any]) -> dict[str, Any]:
        out = dict(raw)
        if isinstance(out.get("film"), dict) and isinstance(out["film"].get("settings"), dict):
            out["film"] = {**out["film"], "settings": _mask_settings(out["film"]["settings"])}
        out["global_settings"] = _mask_settings(db_inst.get_settings())
        return out

    async def api_v3_models(_request: Request) -> JSONResponse:
        models_list = [
            {
                "model_id": cap.model_id,
                "display_name": cap.display_name,
                "media_kind": cap.media_kind,
                "supported_durations_sec": list(cap.supported_durations_sec),
                "min_duration_sec": cap.min_duration_sec,
                "max_duration_sec": cap.max_duration_sec,
                "max_refs": cap.max_refs,
                "supports_native_audio": cap.supports_native_audio,
                "supports_first_last_frame": cap.supports_first_last_frame,
                "supports_ingredients": cap.supports_ingredients,
                "supported_aspect_ratios": list(cap.supported_aspect_ratios),
                "max_first_last_duration_sec": cap.max_first_last_duration_sec,
            }
            for cap in MODEL_CAPABILITIES.values()
        ]
        return JSONResponse(
            {
                "ok": True,
                "models": models_list,
                "models_by_id": {m["model_id"]: m for m in models_list},
                "pipeline_modes": {k: v.to_dict() for k, v in PIPELINE_MODE_CONFIGS.items()},
                "loudness_presets": dict(LOUDNESS_PRESETS),
                "stages": [
                    STAGE_SPECS[s].to_dict()
                    for s in sorted(STAGE_ORDER.keys(), key=lambda k: int(STAGE_ORDER[k]))
                    if s in STAGE_SPECS
                ],
            }
        )

    async def api_v3_film_overview(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        try:
            res = await _maybe_await(film_svc.get_v3_overview(fid))
            return JSONResponse(_mask_v3_overview(dict(res)))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_pipeline_mode(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        mode = str(body.get("mode") or body.get("pipeline_mode") or "").strip()
        if not mode:
            return JSONResponse({"ok": False, "error": "Missing mode/pipeline_mode"}, status_code=400)
        try:
            res = await _maybe_await(
                film_svc.set_pipeline_mode(fid, mode, settings_patch=body.get("settings"))
            )
            return JSONResponse(_mask_v3_overview(dict(res)))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_stage_run(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        stage_key = str(request.path_params["stage_key"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(film_svc.run_stage_v3(fid, stage_key, options=body))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_pipeline_run(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            if body.get("background"):
                res = await _maybe_await(
                    film_svc.start_run_v3(
                        fid,
                        stage_key=body.get("stage_key"),
                        resume=bool(body.get("resume", False)),
                        options=body,
                    )
                )
            else:
                res = await _maybe_await(
                    film_svc.run_pipeline_v3(
                        fid,
                        from_stage=body.get("from_stage"),
                        to_stage=body.get("to_stage"),
                        resume=bool(body.get("resume", False)),
                        options=body,
                    )
                )
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_stop(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        try:
            res = await _maybe_await(film_svc.stop_run(fid))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_concept(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(film_svc.update_concept_v3(fid, body))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_concept_lock(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(
                film_svc.lock_concept_v3(
                    fid,
                    actor=str(body.get("actor") or "director"),
                    reason=str(body.get("reason") or "Director approved and locked story concept"),
                    version_id=int(body["version_id"]) if body.get("version_id") is not None else None,
                )
            )
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_get_character_states(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        if db_inst.get_film(fid) is None:
            return JSONResponse({"ok": False, "error": f"Film #{fid} not found"}, status_code=404)
        char_id_q = request.query_params.get("character_id")
        scene_id_q = request.query_params.get("scene_id")
        shot_id_q = request.query_params.get("shot_id")
        states = db_inst.list_character_states(
            fid,
            character_id=int(char_id_q) if char_id_q else None,
            scene_id=int(scene_id_q) if scene_id_q else None,
            shot_id=int(shot_id_q) if shot_id_q else None,
        )
        return JSONResponse(
            {
                "ok": True,
                "film_id": fid,
                "characters": db_inst.list_characters(film_id=fid),
                "character_states": states,
            }
        )

    async def api_v3_film_post_character_state(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        raw_cid = body.pop("character_id", None)
        if raw_cid is None:
            return JSONResponse({"ok": False, "error": "Missing character_id"}, status_code=400)
        try:
            res = await _maybe_await(film_svc.record_character_state_v3(fid, int(raw_cid), **body))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_get_storyboard(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        if db_inst.get_film(fid) is None:
            return JSONResponse({"ok": False, "error": f"Film #{fid} not found"}, status_code=404)
        dirty_only = request.query_params.get("dirty_only") in ("1", "true")
        return JSONResponse(
            {
                "ok": True,
                "film_id": fid,
                "storyboard_assets": db_inst.list_storyboard_assets(fid, dirty_only=dirty_only),
                "shots": db_inst.get_shots(fid),
            }
        )

    async def api_v3_film_put_storyboard_shot(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        sid = int(request.path_params["shot_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(film_svc.edit_storyboard_shot_v3(fid, sid, body))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_get_qc(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        if db_inst.get_film(fid) is None:
            return JSONResponse({"ok": False, "error": f"Film #{fid} not found"}, status_code=404)
        reports = db_inst.list_qc_reports(fid)
        approvals = db_inst.list_approval_records(fid)
        shots = db_inst.get_shots(fid)
        eligibility = []
        for s in shots:
            elig = can_include_in_master(db_inst, fid, int(s["id"]), allow_missing_report=True)
            eligibility.append(
                {
                    "shot_id": int(s["id"]),
                    "shot_num": s.get("shot_num"),
                    "eligible": bool(elig.get("allowed")),
                    "verdict": elig.get("verdict"),
                    "reason": str(elig.get("reason") or ""),
                }
            )
        return JSONResponse(
            {
                "ok": True,
                "film_id": fid,
                "qc_reports": reports,
                "approval_records": approvals,
                "shot_eligibility": eligibility,
                "master_reports": [r for r in reports if str(r.get("stage_name") or "") == "stage_10_final_master"],
            }
        )

    async def api_v3_film_post_approval(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        stage_name = str(body.get("stage_name") or body.get("stage") or "").strip()
        if not stage_name:
            return JSONResponse({"ok": False, "error": "Missing stage_name"}, status_code=400)
        try:
            res = await _maybe_await(
                film_svc.approve_record_v3(
                    fid,
                    stage_name=stage_name,
                    decision=str(body.get("decision") or "APPROVED"),
                    actor=str(body.get("actor") or "director"),
                    reason=str(body.get("reason") or body.get("notes") or ""),
                    shot_id=int(body["shot_id"]) if body.get("shot_id") is not None else None,
                    ref_id=int(body["ref_id"]) if body.get("ref_id") is not None else None,
                    storyboard_id=int(body["storyboard_id"]) if body.get("storyboard_id") is not None else None,
                    allow_override=bool(body.get("allow_override", False)),
                    metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else None,
                )
            )
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_select_take(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        sid = int(request.path_params["shot_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(
                film_svc.select_shot_take_v3(
                    fid,
                    sid,
                    attempt_id=int(body["attempt_id"]) if body.get("attempt_id") is not None else None,
                    job_id=int(body["job_id"]) if body.get("job_id") is not None else None,
                    clip_path=body.get("clip_path"),
                    actor=str(body.get("actor") or "director"),
                    reason=str(body.get("reason") or "Selected preferred take"),
                )
            )
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_validate_master(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        master_arg: Path | None = None
        srt_arg: Path | None = None
        if body.get("master_path"):
            valid_m, code, msg = _validate_media_path(str(body["master_path"]))
            if valid_m is None:
                return JSONResponse({"ok": False, "error": msg}, status_code=code)
            master_arg = valid_m
        if body.get("srt_path"):
            valid_s, code, msg = _validate_media_path(str(body["srt_path"]))
            if valid_s is None:
                return JSONResponse({"ok": False, "error": msg}, status_code=code)
            srt_arg = valid_s
        try:
            res = await film_svc.validate_master_v3(
                fid,
                master_path=master_arg,
                srt_path=srt_arg,
                loudness_platform=body.get("loudness_platform"),
                loudness_target_lufs=float(body["loudness_target_lufs"]) if body.get("loudness_target_lufs") is not None else None,
            )
            return JSONResponse(dict(res), status_code=200 if res.get("passed") else 422)
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_film_resume(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            if body.get("background"):
                res = await _maybe_await(film_svc.start_run_v3(fid, resume=True, options=body))
            else:
                res = await _maybe_await(film_svc.resume_film_v3(fid, options=body))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_list_backups(_request: Request) -> JSONResponse:
        files: list[dict[str, Any]] = []
        seen: set[Path] = set()
        for root in _allowed_backup_roots(db_inst):
            if not root.is_dir():
                continue
            for item in sorted(root.iterdir()):
                if item.is_file() and item.suffix.lower() in _ALLOWED_BACKUP_EXTENSIONS and item.resolve() not in seen:
                    seen.add(item.resolve())
                    st = item.stat()
                    files.append({"name": item.name, "path": str(item.resolve()), "size_bytes": int(st.st_size)})
        return JSONResponse({"ok": True, "backup_dir": str(_allowed_backup_roots(db_inst)[0]), "backups": files})

    async def api_v3_backup(request: Request) -> JSONResponse:
        body = await _read_json(request)
        raw_name = str(body.get("backup_path") or body.get("filename") or body.get("name") or "").strip()
        if not raw_name:
            ts = int(asyncio.get_running_loop().time() * 1000)
            raw_name = f"flow_studio_backup_{ts}.db"
        dest_path, code, msg = _validate_backup_path(raw_name, db_inst, must_exist=False)
        if dest_path is None:
            return JSONResponse({"ok": False, "error": msg}, status_code=code)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            res = await asyncio.to_thread(db_inst.backup_to, dest_path, write_manifest=bool(body.get("write_manifest", True)))
            return JSONResponse({"ok": True, **res})
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_recovery_restore(request: Request) -> JSONResponse:
        body = await _read_json(request)
        raw_path = str(body.get("backup_path") or body.get("filename") or body.get("name") or "").strip()
        src_path, code, msg = _validate_backup_path(raw_path, db_inst, must_exist=True)
        if src_path is None:
            return JSONResponse({"ok": False, "error": msg}, status_code=code)

        integrity_ok, integrity_msg = await asyncio.to_thread(_check_sqlite_integrity, src_path)
        if not integrity_ok:
            return JSONResponse(
                {"ok": False, "error_code": "CORRUPT_BACKUP", "error": f"PRAGMA integrity_check failed: {integrity_msg}"},
                status_code=400,
            )

        try:
            restore_res = await asyncio.to_thread(
                db_inst.restore_from,
                src_path,
                migrate=True,
                create_safety_backup=bool(body.get("create_safety_backup", True)),
            )
            recovery_res = queue_svc.recover_orphaned_jobs()
            return JSONResponse(
                {
                    "ok": True,
                    "backup_path": str(src_path),
                    "integrity_check": "ok",
                    "restore": restore_res,
                    "recovery": recovery_res,
                }
            )
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_recover_orphans(_request: Request) -> JSONResponse:
        res = queue_svc.recover_orphaned_jobs()
        return JSONResponse(res)

    async def api_v3_queue_cancel(request: Request) -> JSONResponse:
        qid = int(request.path_params["qid"])
        body = await _read_json(request)
        try:
            res = await queue_svc.cancel_job(qid, reason=str(body.get("reason") or "Người dùng đã hủy tác vụ."))
            return JSONResponse(res)
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_queue_resume(request: Request) -> JSONResponse:
        qid = int(request.path_params["qid"])
        body = await _read_json(request)
        try:
            res = await queue_svc.resume_job(qid, auto_start=bool(body.get("auto_start", False)))
            return JSONResponse(res)
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_series_overview(request: Request) -> JSONResponse:
        sid = int(request.path_params["series_id"])
        try:
            res = await _maybe_await(series_svc.get_series_v3_overview(sid))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_series_episode_bible(request: Request) -> JSONResponse:
        sid = int(request.path_params["series_id"])
        ep_no = int(request.path_params["ep_num"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(series_svc.generate_episode_bible_v3(sid, ep_no, payload=body))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_series_character_states(request: Request) -> JSONResponse:
        sid = int(request.path_params["series_id"])
        body = await _read_json(request)
        try:
            ep_no = int(body.pop("episode_num", 1))
            char_ref = body.pop("character", None) or body.pop("character_id", None) or body.pop("character_name", "")
            if not char_ref:
                return JSONResponse({"ok": False, "error": "Missing character / character_id"}, status_code=400)
            res = await _maybe_await(series_svc.record_episode_character_state_v3(sid, ep_no, char_ref, **body))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_series_relationships(request: Request) -> JSONResponse:
        sid = int(request.path_params["series_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(
                series_svc.track_relationship_progression_v3(
                    sid,
                    episode_num=int(body.get("episode_num") or 1),
                    char_a=str(body.get("char_a") or ""),
                    char_b=str(body.get("char_b") or ""),
                    stage_label=str(body.get("stage_label") or ""),
                    delta_summary=str(body.get("delta_summary") or ""),
                    tension_level=int(body.get("tension_level") if body.get("tension_level") is not None else 5),
                    trust_level=int(body.get("trust_level") if body.get("trust_level") is not None else 5),
                    notes=str(body.get("notes") or ""),
                )
            )
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_series_cliffhangers(request: Request) -> JSONResponse:
        sid = int(request.path_params["series_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(
                series_svc.track_cliffhanger_v3(
                    sid,
                    int(body.get("episode_num") or 1),
                    hook_text=str(body.get("hook_text") or body.get("hook") or ""),
                    resolution_episode_num=int(body["resolution_episode_num"]) if body.get("resolution_episode_num") is not None else None,
                    resolved=bool(body.get("resolved", False)),
                    recap_summary=str(body.get("recap_summary") or ""),
                    tags=body.get("tags"),
                )
            )
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    async def api_v3_series_validate_continuity(request: Request) -> JSONResponse:
        sid = int(request.path_params["series_id"])
        try:
            res = await _maybe_await(series_svc.validate_cross_episode_continuity_v3(sid))
            return JSONResponse(dict(res))
        except Exception as exc:
            return _v3_err(exc)

    return [
        Route("/api/v3/models", endpoint=api_v3_models, methods=["GET"]),
        Route("/api/v3/films/{film_id:int}/overview", endpoint=api_v3_film_overview, methods=["GET"]),
        Route("/api/v3/films/{film_id:int}/pipeline-mode", endpoint=api_v3_film_pipeline_mode, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/stage/{stage_key:str}/run", endpoint=api_v3_film_stage_run, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/pipeline/run", endpoint=api_v3_film_pipeline_run, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/stop", endpoint=api_v3_film_stop, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/concept", endpoint=api_v3_film_concept, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/concept/lock", endpoint=api_v3_film_concept_lock, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/character-states", endpoint=api_v3_film_get_character_states, methods=["GET"]),
        Route("/api/v3/films/{film_id:int}/character-states", endpoint=api_v3_film_post_character_state, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/storyboard", endpoint=api_v3_film_get_storyboard, methods=["GET"]),
        Route("/api/v3/films/{film_id:int}/storyboard/{shot_id:int}", endpoint=api_v3_film_put_storyboard_shot, methods=["PUT"]),
        Route("/api/v3/films/{film_id:int}/qc", endpoint=api_v3_film_get_qc, methods=["GET"]),
        Route("/api/v3/films/{film_id:int}/approvals", endpoint=api_v3_film_post_approval, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/shots/{shot_id:int}/select-take", endpoint=api_v3_film_select_take, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/validate-master", endpoint=api_v3_film_validate_master, methods=["POST"]),
        Route("/api/v3/films/{film_id:int}/resume", endpoint=api_v3_film_resume, methods=["POST"]),
        Route("/api/v3/backups", endpoint=api_v3_list_backups, methods=["GET"]),
        Route("/api/v3/backup", endpoint=api_v3_backup, methods=["POST"]),
        Route("/api/v3/recovery/restore", endpoint=api_v3_recovery_restore, methods=["POST"]),
        Route("/api/v3/recovery/recover-orphans", endpoint=api_v3_recover_orphans, methods=["POST"]),
        Route("/api/v3/queue/{qid:int}/cancel", endpoint=api_v3_queue_cancel, methods=["POST"]),
        Route("/api/v3/queue/{qid:int}/resume", endpoint=api_v3_queue_resume, methods=["POST"]),
        Route("/api/v3/series/{series_id:int}/overview", endpoint=api_v3_series_overview, methods=["GET"]),
        Route("/api/v3/series/{series_id:int}/episodes/{ep_num:int}/bible", endpoint=api_v3_series_episode_bible, methods=["POST"]),
        Route("/api/v3/series/{series_id:int}/character-states", endpoint=api_v3_series_character_states, methods=["POST"]),
        Route("/api/v3/series/{series_id:int}/relationships", endpoint=api_v3_series_relationships, methods=["POST"]),
        Route("/api/v3/series/{series_id:int}/cliffhangers", endpoint=api_v3_series_cliffhangers, methods=["POST"]),
        Route("/api/v3/series/{series_id:int}/validate-continuity", endpoint=api_v3_series_validate_continuity, methods=["POST"]),
    ]
