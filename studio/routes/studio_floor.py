"""Modular Starlette routes for the Live 2.5D Studio Floor, Auto-Dispatch & Model Selector."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncIterator

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from .. import config as cfg
from ..auto_dispatch import (
    auto_wake_next_department,
    compute_next_department_dispatch,
)
from ..dept_handoff import (
    HandoffIntegrityError,
    approve_ep_gate,
    build_worker_brief,
    load_batch_checkpoint,
    load_handoff_manifest,
    load_rework_tickets,
)
from ..events import EventHub
from ..studio_floor import (
    build_studio_floor_snapshot,
    clear_employee_heartbeats,
    report_employee_status,
    sanitize_project_slug,
    set_employee_model_override,
)

__all__ = ["build_studio_floor_routes"]


def build_studio_floor_routes(*, event_hub: EventHub) -> list[Route]:
    """Build routes for `/studio-floor` HTML view and `/api/v4/studio-floor/*` live endpoints."""
    from ..server import _read_json

    async def page_studio_floor(request: Request) -> HTMLResponse:
        html_path = Path(cfg.WEB_DIR) / "studio_floor.html"
        if not html_path.is_file():
            return HTMLResponse(
                "<h1>studio_floor.html chưa được khởi tạo</h1>",
                status_code=404,
            )
        return HTMLResponse(
            html_path.read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store"},
        )

    async def api_studio_floor_status(request: Request) -> JSONResponse:
        raw_proj = request.query_params.get("project")
        try:
            snap = build_studio_floor_snapshot(project_id=raw_proj)
            slug = snap.get("project_id", "")
            proj_dir = (Path(cfg.OUTPUT_DIR) / slug) if slug else (Path(cfg.OUTPUT_DIR) / "__none__")
            snap["next_action"] = compute_next_department_dispatch(proj_dir)
            return JSONResponse({"ok": True, **snap})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_next_action(request: Request) -> JSONResponse:
        raw_proj = request.query_params.get("project")
        try:
            slug = sanitize_project_slug(raw_proj)
            if not slug:
                snap = build_studio_floor_snapshot()
                slug = str(snap.get("project_id") or "")
            proj_dir = (Path(cfg.OUTPUT_DIR) / slug) if slug else (Path(cfg.OUTPUT_DIR) / "__none__")
            plan = compute_next_department_dispatch(proj_dir)
            return JSONResponse({"ok": True, "dispatch": plan})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_auto_wake(request: Request) -> JSONResponse:
        body = await _read_json(request)
        raw_proj = str(body.get("project_id", "")).strip() or None
        ttl_sec = float(body.get("ttl_sec", 300.0)) if body.get("ttl_sec") is not None else 300.0
        try:
            res = auto_wake_next_department(project_id=raw_proj, ttl_sec=ttl_sec, hub=event_hub)
            snap = res["snapshot"]
            snap["next_action"] = res["dispatch"]
            return JSONResponse({"ok": True, **res})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_ep_approve(request: Request) -> JSONResponse:
        body = await _read_json(request)
        raw_proj = str(body.get("project_id", "")).strip()
        gate_name = str(body.get("gate_name", "")).strip()
        approved_by = str(body.get("approved_by", "")).strip()
        note = str(body.get("note", "")).strip()
        try:
            slug = sanitize_project_slug(raw_proj)
            if not slug:
                return JSONResponse({"ok": False, "error": "Thiếu project_id hợp lệ."}, status_code=400)
            proj_dir = Path(cfg.OUTPUT_DIR) / slug
            if not proj_dir.is_dir():
                return JSONResponse({"ok": False, "error": f"Không tìm thấy dự án '{slug}'."}, status_code=404)
            gate = approve_ep_gate(proj_dir, gate_name, approved_by=approved_by, note=note)
            # Automatically wake the next department right after EP approval!
            wake_res = auto_wake_next_department(project_id=slug, hub=event_hub)
            snap = wake_res["snapshot"]
            snap["next_action"] = wake_res["dispatch"]
            return JSONResponse({"ok": True, "gate": gate, "dispatch": wake_res["dispatch"], "snapshot": snap})
        except (ValueError, HandoffIntegrityError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_model(request: Request) -> JSONResponse:
        body = await _read_json(request)
        emp_id = str(body.get("employee_id", "")).strip()
        model_id = str(body.get("model", "")).strip()
        project_id = str(body.get("project_id", "")).strip() or None
        try:
            entry = set_employee_model_override(emp_id, model_id, hub=event_hub)
            snap = build_studio_floor_snapshot(project_id=project_id)
            slug = snap.get("project_id", "")
            proj_dir = (Path(cfg.OUTPUT_DIR) / slug) if slug else (Path(cfg.OUTPUT_DIR) / "__none__")
            snap["next_action"] = compute_next_department_dispatch(proj_dir)
            return JSONResponse({"ok": True, "model_override": entry, "snapshot": snap})
        except (KeyError, ValueError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_heartbeat(request: Request) -> JSONResponse:
        body = await _read_json(request)
        emp_id = str(body.get("employee_id", "")).strip()
        state = str(body.get("state", "")).strip()
        task = str(body.get("task", "")).strip()
        project_id = str(body.get("project_id", "")).strip()
        ttl_sec = float(body.get("ttl_sec", 300.0)) if body.get("ttl_sec") is not None else 300.0
        source = str(body.get("source", "api_heartbeat")).strip() or "api_heartbeat"
        try:
            entry = report_employee_status(
                emp_id,
                state,
                task=task,
                project_id=project_id,
                ttl_sec=ttl_sec,
                source=source,
                hub=event_hub,
            )
            snap = build_studio_floor_snapshot(project_id=project_id or None)
            slug = snap.get("project_id", "")
            proj_dir = (Path(cfg.OUTPUT_DIR) / slug) if slug else (Path(cfg.OUTPUT_DIR) / "__none__")
            snap["next_action"] = compute_next_department_dispatch(proj_dir)
            return JSONResponse({"ok": True, "heartbeat": entry, "snapshot": snap})
        except (KeyError, ValueError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_reset(request: Request) -> JSONResponse:
        body = await _read_json(request)
        project_id = str(body.get("project_id", "")).strip() or None
        try:
            res = clear_employee_heartbeats(project_id=project_id, hub=event_hub)
            snap = build_studio_floor_snapshot(project_id=project_id)
            slug = snap.get("project_id", "")
            proj_dir = (Path(cfg.OUTPUT_DIR) / slug) if slug else (Path(cfg.OUTPUT_DIR) / "__none__")
            snap["next_action"] = compute_next_department_dispatch(proj_dir)
            return JSONResponse({"ok": True, **res, "snapshot": snap})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_worker_brief(request: Request) -> JSONResponse:
        emp_id = str(request.query_params.get("employee") or "").strip()
        raw_proj = request.query_params.get("project")
        if not emp_id:
            return JSONResponse({"ok": False, "error": "Thiếu tham số employee."}, status_code=400)
        try:
            slug = sanitize_project_slug(raw_proj) if raw_proj is not None and str(raw_proj).strip() != "" else ""
            if not slug:
                snap = build_studio_floor_snapshot()
                slug = str(snap.get("project_id") or "")
            proj_dir = (Path(cfg.OUTPUT_DIR) / slug) if slug else (Path(cfg.OUTPUT_DIR) / "__none__")
            brief = build_worker_brief(emp_id, proj_dir)
            return JSONResponse({"ok": True, "brief": brief})
        except (KeyError, ValueError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_handoff(request: Request) -> JSONResponse:
        raw_proj = request.query_params.get("project")
        try:
            slug = sanitize_project_slug(raw_proj)
            if not slug:
                snap = build_studio_floor_snapshot()
                slug = snap.get("project_id", "")
            proj_dir = Path(cfg.OUTPUT_DIR) / slug if slug else Path(cfg.OUTPUT_DIR) / "__none__"
            return JSONResponse(
                {
                    "ok": True,
                    "project_id": slug,
                    "handoff_manifest": load_handoff_manifest(proj_dir),
                    "batch_checkpoint": load_batch_checkpoint(proj_dir),
                    "rework_tickets": load_rework_tickets(proj_dir),
                    "next_action": compute_next_department_dispatch(proj_dir),
                }
            )
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_studio_floor_stream(request: Request) -> StreamingResponse:
        raw_proj = request.query_params.get("project")
        try:
            project_slug = sanitize_project_slug(raw_proj) if raw_proj else None
        except ValueError:
            project_slug = None

        async def _event_gen() -> AsyncIterator[str]:
            init_snap = build_studio_floor_snapshot(project_id=project_slug)
            s_slug = init_snap.get("project_id", "")
            p_dir = (Path(cfg.OUTPUT_DIR) / s_slug) if s_slug else (Path(cfg.OUTPUT_DIR) / "__none__")
            init_snap["next_action"] = compute_next_department_dispatch(p_dir)
            yield f"event: snapshot\ndata: {json.dumps(init_snap, ensure_ascii=False)}\n\n"

            sub = event_hub.subscribe()
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        evt = await asyncio.wait_for(sub.__anext__(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    except StopAsyncIteration:
                        break
                    etype = str(evt.get("type", ""))
                    if etype in ("studio_floor_update", "film_stage", "shot_progress", "qc_update", "log"):
                        snap = build_studio_floor_snapshot(project_id=project_slug)
                        cur_slug = snap.get("project_id", "")
                        cur_dir = (Path(cfg.OUTPUT_DIR) / cur_slug) if cur_slug else (Path(cfg.OUTPUT_DIR) / "__none__")
                        snap["next_action"] = compute_next_department_dispatch(cur_dir)
                        yield f"event: snapshot\ndata: {json.dumps(snap, ensure_ascii=False)}\n\n"
            finally:
                await sub.aclose()

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return [
        Route("/studio-floor", endpoint=page_studio_floor, methods=["GET"]),
        Route("/api/v4/studio-floor/status", endpoint=api_studio_floor_status, methods=["GET"]),
        Route("/api/v4/studio-floor/next-action", endpoint=api_studio_floor_next_action, methods=["GET"]),
        Route("/api/v4/studio-floor/auto-wake", endpoint=api_studio_floor_auto_wake, methods=["POST"]),
        Route("/api/v4/studio-floor/ep-approve", endpoint=api_studio_floor_ep_approve, methods=["POST"]),
        Route("/api/v4/studio-floor/model", endpoint=api_studio_floor_model, methods=["POST"]),
        Route("/api/v4/studio-floor/heartbeat", endpoint=api_studio_floor_heartbeat, methods=["POST"]),
        Route("/api/v4/studio-floor/reset", endpoint=api_studio_floor_reset, methods=["POST"]),
        Route("/api/v4/studio-floor/handoff", endpoint=api_studio_floor_handoff, methods=["GET"]),
        Route("/api/v4/studio-floor/worker-brief", endpoint=api_studio_floor_worker_brief, methods=["GET"]),
        Route("/api/v4/studio-floor/stream", endpoint=api_studio_floor_stream, methods=["GET"]),
    ]
