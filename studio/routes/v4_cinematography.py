"""V4 ProductionContract, ReleaseManager, Speaker Isolation, Cinematography, Preflight & Preprod Export Routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ._helpers import v3_err as _v3_err

__all__ = ["build_v4_cinematography_routes"]


def build_v4_cinematography_routes(
    *,
    film_svc: Any,
) -> list[Route]:
    from ..server import _maybe_await, _read_json, _validate_media_path

    async def api_v4_film_release_status(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        try:
            data = film_svc.get_release_status_v4(fid)
            return JSONResponse({"ok": True, **data})
        except Exception as exc:
            return _v3_err(exc)

    async def api_v4_film_evaluate_release(request: Request) -> JSONResponse:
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
            res = await film_svc.evaluate_release_v4(
                fid,
                master_path=master_arg,
                srt_path=srt_arg,
                asr_by_shot=body.get("asr_by_shot") if isinstance(body.get("asr_by_shot"), dict) else None,
                visual_scores=body.get("visual_scores") if isinstance(body.get("visual_scores"), dict) else None,
                soundtrack_present=body.get("soundtrack_present"),
                cloud_subagent_report=body.get("cloud_subagent_report") if isinstance(body.get("cloud_subagent_report"), dict) else None,
            )
            return JSONResponse({"ok": bool(res.get("approved")), **res}, status_code=200 if res.get("approved") else 422)
        except Exception as exc:
            return _v3_err(exc)

    async def api_v4_validate_contract(request: Request) -> JSONResponse:
        from ..production_contract import ProductionContract, import_legacy_story_bible, render_validation_report, validate_contract
        from ..qa_engine import CentralQAEngine

        body = await _read_json(request)
        try:
            if isinstance(body.get("contract"), dict):
                contract = ProductionContract.from_dict(body["contract"])
            elif isinstance(body.get("story_bible"), dict):
                contract = import_legacy_story_bible(
                    body["story_bible"],
                    target_duration_sec=float(body["target_duration_sec"]) if body.get("target_duration_sec") is not None else None,
                )
            else:
                contract = ProductionContract.from_dict(body)
            rep = validate_contract(contract)
            qa = CentralQAEngine()
            g1 = qa.gate_01_screenplay_feasibility(contract)
            g2 = qa.gate_02_plan_math_consistency(contract)
            g3 = qa.gate_03_registry_integrity(contract)
            ok = rep.valid and g1.status == "PASS" and g2.status == "PASS" and g3.status == "PASS"
            return JSONResponse(
                {
                    "ok": ok,
                    "status": "PASS" if ok else ("FAIL" if any(g.status == "FAIL" for g in (g1, g2, g3)) else "REVIEW_REQUIRED"),
                    "contract_validation": rep.to_dict(),
                    "gates": {g.gate_id: g.to_dict() for g in (g1, g2, g3)},
                    "markdown_report": render_validation_report(rep),
                },
                status_code=200 if ok else 422,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_speaker_isolation_plan(request: Request) -> JSONResponse:
        from ..production_contract import CharacterSpec, DialogueLineSpec
        from ..speaker_isolation import plan_dialogue_shots

        body = await _read_json(request)
        try:
            char_reg = {
                str(c["character_id"]).lower(): CharacterSpec(**c)
                for c in (body.get("characters") or [])
                if isinstance(c, dict) and c.get("character_id")
            }
            lines = [DialogueLineSpec(**ln) for ln in (body.get("dialogue_lines") or []) if isinstance(ln, dict)]
            planned = plan_dialogue_shots(
                lines,
                character_registry=char_reg,
                scene_context=body.get("scene_context") or {},
                insert_listener_reactions=bool(body.get("insert_listener_reactions", True)),
                use_external_dialogue_track=bool(body.get("use_external_dialogue_track", False)),
                framing_mode=str(body.get("framing_mode") or "isolated"),
                enable_katz_staging=bool(body.get("enable_katz_staging", False)),
            )
            return JSONResponse({"ok": True, "shot_count": len(planned), "shots": [p.to_dict() for p in planned]})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_speaker_isolation_audit_bible(request: Request) -> JSONResponse:
        from ..production_contract import ProductionContract, import_legacy_story_bible
        from ..speaker_isolation import audit_legacy_story_bible_speaker_isolation

        body = await _read_json(request)
        try:
            if isinstance(body.get("contract"), dict):
                contract = ProductionContract.from_dict(body["contract"])
            else:
                contract = import_legacy_story_bible(body.get("story_bible") or body)
            report = audit_legacy_story_bible_speaker_isolation(contract)
            return JSONResponse({"ok": True, **report})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_cinematography_movements(_request: Request) -> JSONResponse:
        from ..cinematography import (
            CAMERA_LEVELS,
            EMOTION_PROFILES,
            EXTENDED_SHOT_SIZES,
            KATZ_SHOT_SIZES,
            SHOT_SIZES,
            list_movement_categories,
            list_movements,
            list_provider_profiles,
        )

        emotion_details: dict[str, Any] = {}
        for emo_key, prof in EMOTION_PROFILES.items():
            emotion_details[emo_key] = {
                "preferred_movements": list(prof.get("preferred_movements") or ()),
                "preferred_shot_size": prof.get("preferred_shot_size"),
                "camera_level": prof.get("camera_level"),
                "lens_feel": prof.get("lens_feel"),
                "dof": prof.get("dof"),
                "rationale": prof.get("rationale"),
                "color_palette_hex": list(prof.get("color_palette_hex") or ()),
                "visual_cause": prof.get("visual_cause"),
            }

        return JSONResponse(
            {
                "ok": True,
                "count": len(list_movements()),
                "categories": list_movement_categories(),
                "movements": [m.to_dict() for m in list_movements()],
                "shot_sizes": list(EXTENDED_SHOT_SIZES),
                "legacy_shot_sizes": list(SHOT_SIZES),
                "katz_shot_sizes": list(KATZ_SHOT_SIZES),
                "camera_levels": list(CAMERA_LEVELS),
                "emotion_profiles": list(EMOTION_PROFILES.keys()),
                "emotion_profile_details": emotion_details,
                "providers": list_provider_profiles(),
            }
        )

    async def api_v4_film_cinematography_get(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        try:
            res = await _maybe_await(film_svc.get_cinematography_plan_v4(film_id))
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_film_cinematography_auto_direct(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(
                film_svc.auto_direct_cinematography_v4(
                    film_id,
                    provider=str(body.get("provider") or "muse_video_default"),
                    cinematography_style=str(body.get("cinematography_style") or "prestige_drama"),
                    allow_experimental=bool(body.get("allow_experimental", False)),
                    respect_locked=bool(body.get("respect_locked", True)),
                )
            )
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_film_cinematography_override_shot(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        shot_id = str(request.path_params["shot_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(film_svc.override_shot_cinematography_v4(film_id, shot_id, body))
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_cinematography_prompt_preview(request: Request) -> JSONResponse:
        from ..cinematography import CinematicShotSpec, compile_cinematic_muse_prompt

        body = await _read_json(request)
        try:
            shot = CinematicShotSpec.from_dict(body.get("shot") or body)
            compiled = compile_cinematic_muse_prompt(
                shot,
                fps=int(body.get("fps") or 24),
                character_registry=body.get("character_registry") or {},
                all_film_character_ids=body.get("all_film_character_ids"),
                reference_asset_paths=body.get("reference_asset_paths"),
                include_color_palette=bool(body.get("include_color_palette", True)),
                strict_aspect_ratio_lock=body.get("strict_aspect_ratio_lock"),
                compact_muse_mode=bool(body.get("compact_muse_mode", False)),
            )
            return JSONResponse({"ok": True, "prompt_preview": compiled.to_dict()})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_cinematography_camera_fit(request: Request) -> JSONResponse:
        from ..cinematography import (
            CameraMovementInstruction,
            CinematicShotSpec,
            evaluate_first_frame_camera_fit,
        )

        body = await _read_json(request)
        sf_path: Path | None = None
        if body.get("start_frame_path"):
            valid_sf, code, msg = _validate_media_path(str(body["start_frame_path"]))
            if valid_sf is None:
                return JSONResponse({"ok": False, "error": msg}, status_code=code)
            sf_path = valid_sf
        try:
            raw_shot = dict(body.get("shot") or body)
            if "camera_movement" not in raw_shot and raw_shot.get("movement_id"):
                raw_shot["camera_movement"] = CameraMovementInstruction.from_registry(
                    str(raw_shot["movement_id"]),
                    duration_frames=int(raw_shot.get("duration_frames") or 120),
                ).to_dict()
            raw_shot.setdefault("shot_id", "PREVIEW_SHOT")
            raw_shot.setdefault("scene_id", "SC01")
            shot = CinematicShotSpec.from_dict(raw_shot)
            res = evaluate_first_frame_camera_fit(
                shot,
                start_frame_path=sf_path,
                start_frame_prompt=str(body.get("start_frame_prompt") or ""),
                provider_id=body.get("provider_id"),
                allow_experimental=body.get("allow_experimental"),
            )
            return JSONResponse({"ok": True, "camera_fit": res.to_dict()})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_film_cinematography_preflight(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(
                film_svc.run_preflight_batch_readiness_v4(
                    film_id,
                    provider_id=str(body.get("provider_id") or "muse_video_default"),
                    scene_reference_paths=body.get("scene_reference_paths"),
                    costume_metadata_by_char=body.get("costume_metadata_by_char"),
                    allow_paid_calls=bool(body.get("allow_paid_calls", False)),
                    live_mode=bool(body.get("live_mode", False)),
                    require_ascii_filenames=bool(body.get("require_ascii_filenames", True)),
                    strict_aspect_ratio_lock=bool(body.get("strict_aspect_ratio_lock", False)),
                    aspect_ratio_tolerance=float(body.get("aspect_ratio_tolerance", 0.05)),
                )
            )
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except PermissionError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=403)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_film_cinematography_prompt_versions(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        shot_id = request.query_params.get("shot_id")
        try:
            res = await _maybe_await(film_svc.list_prompt_versions_v4(film_id, shot_id=shot_id))
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_film_cinematography_quality_fallback(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        shot_id = str(request.path_params["shot_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(film_svc.propose_quality_fallback_v4(film_id, shot_id, body))
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_film_cinematography_ab_test(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        shot_id = str(request.path_params["shot_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(film_svc.run_ab_prompt_test_v4(film_id, shot_id, body))
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_v4_film_preprod_export(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            res = await _maybe_await(
                film_svc.export_preprod_docs_v4(
                    film_id,
                    formats=body.get("formats"),
                    include_tech_badges=bool(body.get("include_tech_badges", True)),
                )
            )
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    return [
        Route("/api/v3/films/{film_id:int}/release-status", endpoint=api_v4_film_release_status, methods=["GET"]),
        Route("/api/v3/films/{film_id:int}/evaluate-release", endpoint=api_v4_film_evaluate_release, methods=["POST"]),
        Route("/api/v4/films/{film_id:int}/release-status", endpoint=api_v4_film_release_status, methods=["GET"]),
        Route("/api/v4/films/{film_id:int}/evaluate-release", endpoint=api_v4_film_evaluate_release, methods=["POST"]),
        Route("/api/v4/contracts/validate", endpoint=api_v4_validate_contract, methods=["POST"]),
        Route("/api/v4/speaker-isolation/plan", endpoint=api_v4_speaker_isolation_plan, methods=["POST"]),
        Route("/api/v4/speaker-isolation/audit-bible", endpoint=api_v4_speaker_isolation_audit_bible, methods=["POST"]),
        Route("/api/v4/cinematography/movements", endpoint=api_v4_cinematography_movements, methods=["GET"]),
        Route("/api/v4/cinematography/prompt-preview", endpoint=api_v4_cinematography_prompt_preview, methods=["POST"]),
        Route("/api/v4/cinematography/camera-fit", endpoint=api_v4_cinematography_camera_fit, methods=["POST"]),
        Route("/api/v4/films/{film_id:int}/cinematography", endpoint=api_v4_film_cinematography_get, methods=["GET"]),
        Route("/api/v4/films/{film_id:int}/cinematography/auto-direct", endpoint=api_v4_film_cinematography_auto_direct, methods=["POST"]),
        Route("/api/v4/films/{film_id:int}/cinematography/shots/{shot_id:str}", endpoint=api_v4_film_cinematography_override_shot, methods=["PUT", "POST"]),
        Route("/api/v4/films/{film_id:int}/cinematography/preflight", endpoint=api_v4_film_cinematography_preflight, methods=["POST"]),
        Route("/api/v4/films/{film_id:int}/cinematography/prompt-versions", endpoint=api_v4_film_cinematography_prompt_versions, methods=["GET"]),
        Route("/api/v4/films/{film_id:int}/cinematography/shots/{shot_id:str}/quality-fallback", endpoint=api_v4_film_cinematography_quality_fallback, methods=["POST"]),
        Route("/api/v4/films/{film_id:int}/cinematography/shots/{shot_id:str}/ab-test", endpoint=api_v4_film_cinematography_ab_test, methods=["POST"]),
        Route("/api/v4/films/{film_id:int}/preprod/export", endpoint=api_v4_film_preprod_export, methods=["POST"]),
    ]
