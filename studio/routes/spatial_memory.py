"""Modular Starlette routes for Self-Improving 3D Spatial Memory & Asset Bank (`/api/spatial-memory/*`)."""

from __future__ import annotations

from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..spatial_memory import (
    SpatialLearningMemory,
    SpatialMemoryError,
    classify_location_scene_category,
)

__all__ = ["build_spatial_memory_routes"]


def build_spatial_memory_routes() -> list[Route]:
    """Expose read/recommend/review/promote endpoints for `studio_learning_db.sqlite` & 3D Asset Bank."""
    from ..server import _read_json

    async def api_spatial_summary(request: Request) -> JSONResponse:
        try:
            mem = SpatialLearningMemory()
            return JSONResponse({"ok": True, **mem.summary()})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_spatial_rules(request: Request) -> JSONResponse:
        try:
            mem = SpatialLearningMemory()
            cat = request.query_params.get("scene_category") or None
            active_only = (request.query_params.get("active_only", "true").lower() != "false")
            return JSONResponse({"ok": True, "rules": mem.list_rules(scene_category=cat, active_only=active_only)})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_spatial_runs(request: Request) -> JSONResponse:
        try:
            mem = SpatialLearningMemory()
            prod = request.query_params.get("production_id") or None
            cat = request.query_params.get("scene_category") or None
            verdict = request.query_params.get("human_verdict") or None
            limit = int(request.query_params.get("limit", "50"))
            return JSONResponse(
                {
                    "ok": True,
                    "runs": mem.list_runs(
                        production_id=prod,
                        scene_category=cat,
                        human_verdict=verdict,
                        limit=limit,
                    ),
                }
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_spatial_assets(request: Request) -> JSONResponse:
        try:
            mem = SpatialLearningMemory()
            cat = request.query_params.get("category") or None
            verified_only = (request.query_params.get("verified_only", "false").lower() == "true")
            return JSONResponse({"ok": True, "assets": mem.find_matching_assets(category=cat, verified_only=verified_only, limit=50)})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_spatial_recommend(request: Request) -> JSONResponse:
        try:
            body = await _read_json(request)
            loc_name = str(body.get("location_name") or "")
            desc = str(body.get("location_description") or "")
            cat = str(body.get("scene_category") or "").strip() or classify_location_scene_category(loc_name, desc)
            mem = SpatialLearningMemory()
            rec = mem.recommend_recipe(
                scene_category=cat,
                location_description=f"{loc_name} {desc}".strip(),
                era_style=str(body.get("era_style") or ""),
                tags=body.get("tags") or [],
            )
            return JSONResponse({"ok": True, "recommendation": rec})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_spatial_review(request: Request) -> JSONResponse:
        try:
            body = await _read_json(request)
            run_id = str(body.get("run_id") or "").strip()
            verdict = str(body.get("verdict") or "").strip()
            reviewer = str(body.get("reviewer") or "").strip()
            defect_tags = body.get("defect_tags") or []
            notes = str(body.get("notes") or "")
            auto_learn = bool(body.get("auto_learn", True))
            mem = SpatialLearningMemory()
            res = mem.record_human_review(
                run_id,
                verdict=verdict,
                reviewer=reviewer,
                defect_tags=defect_tags,
                notes=notes,
                auto_learn=auto_learn,
            )
            return JSONResponse({"ok": True, **res})
        except SpatialMemoryError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_spatial_promote_asset(request: Request) -> JSONResponse:
        try:
            body = await _read_json(request)
            module_id = str(body.get("module_id") or "").strip()
            approved_by = str(body.get("approved_by") or "").strip()
            mem = SpatialLearningMemory()
            asset = mem.promote_asset_module(module_id, approved_by=approved_by, qa_passed=True)
            return JSONResponse({"ok": True, "asset": asset})
        except SpatialMemoryError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    return [
        Route("/api/spatial-memory/summary", endpoint=api_spatial_summary, methods=["GET"]),
        Route("/api/spatial-memory/rules", endpoint=api_spatial_rules, methods=["GET"]),
        Route("/api/spatial-memory/runs", endpoint=api_spatial_runs, methods=["GET"]),
        Route("/api/spatial-memory/assets", endpoint=api_spatial_assets, methods=["GET"]),
        Route("/api/spatial-memory/recommend", endpoint=api_spatial_recommend, methods=["POST"]),
        Route("/api/spatial-memory/review", endpoint=api_spatial_review, methods=["POST"]),
        Route("/api/spatial-memory/assets/promote", endpoint=api_spatial_promote_asset, methods=["POST"]),
    ]
