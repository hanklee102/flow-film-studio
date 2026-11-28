"""Starlette ASGI Server, REST API, SSE Event Stream & Validated Media Serving for Flow Film Studio."""

from __future__ import annotations

import asyncio
import base64
import binascii
from contextlib import asynccontextmanager
import inspect
import json
import mimetypes
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from typing import Any, AsyncIterator
import urllib.parse

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import config as cfg
from . import film_service as film_service_mod
from . import series_service as series_service_mod
from .browser import AccountBrowser
from .db import DB
from .events import EventHub, hub as default_hub
from .film_service import FilmStudioService
from .generation_engine import MODEL_CAPABILITIES, ModelCapabilityError
from .google_flow import FlowAuthRequiredError, FlowControllerError, FlowQuotaLimitError, GoogleFlowController
from .multimodal_qc import QCMasterGateError, can_include_in_master
from .postprod import LOUDNESS_PRESETS
from .preprod_engine import ImageHealthError
from .queue_service import DiskSpaceError, StudioQueueService, check_system_health, clean_temp_cache
from .routes._helpers import err_data, ok_data
from .series_service import SeriesStudioService
from .state_machine import PIPELINE_MODE_CONFIGS, STAGE_ORDER, STAGE_SPECS
from .story_engine import ConceptNotLockedError


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _read_json(request: Request) -> dict[str, Any]:
    try:
        raw = await request.body()
        if not raw or not raw.strip():
            return {}
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except Exception:
        return {}


_ALLOWED_LOCAL_HOSTS: frozenset[str] = frozenset(
    {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}
)
_BANNED_PATH_TOKENS: tuple[str, ...] = ("chrome_profile",)


def _parse_hostname(raw: str, *, is_url: bool = False) -> str | None:
    txt = (raw or "").strip()
    if not txt:
        return None
    try:
        parsed = urllib.parse.urlsplit(txt if is_url else f"http://{txt}")
        host = parsed.hostname
        return host.lower() if host else None
    except ValueError:
        return None


class _LocalOriginGuardMiddleware(BaseHTTPMiddleware):
    """Restrict access to loopback Host headers and reject cross-origin mutating requests."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        host_hdr = request.headers.get("host", "")
        host_name = _parse_hostname(host_hdr, is_url=False)
        if not host_name or host_name not in _ALLOWED_LOCAL_HOSTS:
            return JSONResponse(
                {"ok": False, "error": "Truy cập bị từ chối: Host không hợp lệ."},
                status_code=403,
            )

        if request.method.upper() in ("POST", "PUT", "DELETE", "PATCH"):
            origin = request.headers.get("origin")
            if origin is not None and origin.strip() != "":
                if origin.strip().lower() == "null":
                    return JSONResponse(
                        {"ok": False, "error": "Truy cập cross-origin bị từ chối (Origin null)."},
                        status_code=403,
                    )
                origin_host = _parse_hostname(origin, is_url=True)
                if not origin_host or origin_host not in _ALLOWED_LOCAL_HOSTS:
                    return JSONResponse(
                        {"ok": False, "error": "Truy cập cross-origin bị từ chối."},
                        status_code=403,
                    )

            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if sec_fetch_site == "cross-site":
                return JSONResponse(
                    {"ok": False, "error": "Truy cập cross-site bị từ chối."},
                    status_code=403,
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response


def _mask_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of settings with `gemini_api_key` masked for UI/API safety."""
    masked = dict(settings)
    raw_key = str(masked.get("gemini_api_key") or "").strip()
    if raw_key:
        tail = raw_key[-4:] if len(raw_key) >= 4 else ""
        masked["gemini_api_key"] = f"••••••••{tail}"
        masked["has_gemini_api_key"] = True
    else:
        masked["gemini_api_key"] = ""
        masked["has_gemini_api_key"] = False
    return masked


def _allowed_media_roots() -> list[Path]:
    roots: list[Path] = []
    for candidate in (
        cfg.OUTPUT_DIR,
        getattr(film_service_mod, "OUTPUT_DIR", cfg.OUTPUT_DIR),
        getattr(series_service_mod, "OUTPUT_DIR", cfg.OUTPUT_DIR),
    ):
        resolved = Path(candidate).resolve()
        if resolved not in roots:
            roots.append(resolved)
    return roots


def _has_symlink_component(candidate: Path, allowed_roots: list[Path]) -> bool:
    if candidate.is_symlink():
        return True
    for parent in candidate.parents:
        try:
            if parent.resolve() in allowed_roots:
                break
        except OSError:
            return True
        if parent.is_symlink():
            return True
    return False


def _is_banned_system_target(raw_path: str, resolved: Path | None = None) -> bool:
    low_raw = raw_path.replace("\\", "/").lower()
    if any(tok in low_raw for tok in _BANNED_PATH_TOKENS):
        return True
    if ".db" in Path(low_raw).name or ".sqlite" in Path(low_raw).name:
        return True
    if resolved is not None:
        low_parts = [p.lower() for p in resolved.parts]
        if any(tok in part for part in low_parts for tok in _BANNED_PATH_TOKENS):
            return True
        if resolved.suffix.lower() in (".db", ".sqlite", ".sqlite3", ".wal", ".shm"):
            return True
    return False


def _validate_media_path(raw_path: str) -> tuple[Path | None, int, str]:
    """Strictly validate requested media path inside OUTPUT_DIR with extension allowlist."""
    cleaned = (raw_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        return None, 400, "Thiếu đường dẫn tệp media hợp lệ."

    if _is_banned_system_target(cleaned):
        return None, 403, "Truy cập bị từ chối: Không được phép đọc tệp cơ sở dữ liệu hoặc hồ sơ trình duyệt."

    allowed_roots = _allowed_media_roots()
    req_path = Path(cleaned)

    if req_path.is_absolute():
        candidates = [req_path]
    else:
        rel = cleaned.lstrip("/\\")
        candidates = [root / rel for root in allowed_roots]

    in_bounds_candidates: list[Path] = []
    for cand in candidates:
        if _has_symlink_component(cand, allowed_roots):
            return None, 403, "Truy cập bị từ chối: Không cho phép liên kết symbolic (symlink)."
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if any(resolved.is_relative_to(root) for root in allowed_roots):
            if _is_banned_system_target(cleaned, resolved):
                return None, 403, "Truy cập bị từ chối: Đường dẫn hệ thống bị cấm."
            in_bounds_candidates.append(resolved)

    if not in_bounds_candidates:
        return None, 403, "Truy cập bị từ chối: Đường dẫn nằm ngoài thư mục OUTPUT_DIR."

    # Enforce allowlist before existence check to avoid file-existence probing
    allowed_exts = cfg.ALLOWED_MEDIA_EXTENSIONS
    valid_ext_candidates = [p for p in in_bounds_candidates if p.suffix.lower() in allowed_exts]
    if not valid_ext_candidates:
        return None, 403, "Truy cập bị từ chối: Định dạng tệp không được phép qua /api/media."

    for valid_path in valid_ext_candidates:
        if valid_path.is_file():
            return valid_path, 200, ""

    return None, 404, "Không tìm thấy tệp media yêu cầu."


def _validate_open_path(raw_path: str) -> tuple[Path | None, int, str]:
    """Validate an existing directory or allowed media file inside OUTPUT_DIR for Explorer reveal."""
    cleaned = (raw_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        return None, 400, "Thiếu đường dẫn thư mục hoặc tệp đầu ra."

    if _is_banned_system_target(cleaned):
        return None, 403, "Truy cập bị từ chối: Đường dẫn bị cấm."

    allowed_roots = _allowed_media_roots()
    req_path = Path(cleaned)
    candidates = [req_path] if req_path.is_absolute() else [root / cleaned.lstrip("/\\") for root in allowed_roots]

    in_bounds: list[Path] = []
    for cand in candidates:
        if _has_symlink_component(cand, allowed_roots):
            return None, 403, "Truy cập bị từ chối: Không cho phép symlink."
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if any(resolved.is_relative_to(root) for root in allowed_roots):
            if _is_banned_system_target(cleaned, resolved):
                return None, 403, "Truy cập bị từ chối."
            in_bounds.append(resolved)

    if not in_bounds:
        return None, 403, "Truy cập bị từ chối: Đường dẫn nằm ngoài OUTPUT_DIR."

    for target in in_bounds:
        if target.exists():
            if target.is_file() and target.suffix.lower() not in cfg.ALLOWED_MEDIA_EXTENSIONS:
                return None, 403, "Định dạng tệp không được phép mở."
            return target, 200, ""

    return None, 404, "Không tìm thấy thư mục hoặc tệp đầu ra."


def _open_in_file_manager(target: Path) -> None:
    """Open folder or highlight file in OS file manager."""
    if sys.platform == "win32":
        if target.is_file():
            subprocess.Popen(["explorer", "/select,", str(target)])
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        cmd = ["open", "-R", str(target)] if target.is_file() else ["open", str(target)]
        subprocess.Popen(cmd)
    else:
        open_dir = target.parent if target.is_file() else target
        subprocess.Popen(["xdg-open", str(open_dir)])


def _decode_upload_b64(body: dict[str, Any], default_name: str, max_bytes: int) -> tuple[str, bytes]:
    filename = str(body.get("filename") or default_name).strip() or default_name
    raw_b64 = str(body.get("data_base64") or "").strip()
    if not raw_b64:
        raise ValueError("Thiếu dữ liệu tệp tải lên (data_base64).")
    if "," in raw_b64 and raw_b64[:64].lower().startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1].strip()
    compact_b64 = "".join(raw_b64.split())
    try:
        decoded = base64.b64decode(compact_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Dữ liệu base64 tải lên không hợp lệ.") from exc
    if not decoded or len(decoded) > max_bytes:
        raise ValueError(f"Kích thước tệp tải lên không hợp lệ (tối đa {max_bytes // (1024 * 1024)} MB).")
    return filename, decoded


def _guess_media_type(path: Path) -> str:
    ext = path.suffix.lower()
    explicit = {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".srt": "text/plain; charset=utf-8",
        ".json": "application/json; charset=utf-8",
    }
    if ext in explicit:
        return explicit[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


_ALLOWED_BACKUP_EXTENSIONS: frozenset[str] = frozenset({".db", ".sqlite", ".sqlite3"})


def _allowed_backup_roots(db_inst: DB) -> list[Path]:
    roots: list[Path] = []
    for cand in (
        db_inst.path.parent / "backups",
        Path(cfg.DATA_DIR) / "backups",
        Path(cfg.BASE_DIR) / "backups",
    ):
        resolved = Path(cand).resolve()
        if resolved not in roots:
            roots.append(resolved)
    return roots


def _validate_backup_path(
    raw_path: str,
    db_inst: DB,
    *,
    must_exist: bool = False,
) -> tuple[Path | None, int, str]:
    """Confine backup & restore paths strictly inside allowed backups directories."""
    cleaned = (raw_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        return None, 400, "Thiếu đường dẫn tệp sao lưu hợp lệ."

    low_raw = cleaned.replace("\\", "/").lower()
    if any(tok in low_raw for tok in _BANNED_PATH_TOKENS):
        return None, 403, "Truy cập bị từ chối: Đường dẫn sao lưu không hợp lệ."

    if ".." in Path(cleaned).parts or ".." in low_raw.split("/"):
        return None, 403, "Truy cập bị từ chối: Không cho phép path traversal ('..')."

    req_path = Path(cleaned)
    if req_path.suffix.lower() not in _ALLOWED_BACKUP_EXTENSIONS:
        return None, 403, "Truy cập bị từ chối: Tệp sao lưu phải có đuôi .db/.sqlite/.sqlite3."

    roots = _allowed_backup_roots(db_inst)
    live_db = db_inst.path.resolve()

    if req_path.is_absolute():
        candidates = [req_path]
    else:
        rel = cleaned.lstrip("/\\")
        parts = Path(rel).parts
        if parts and parts[0].lower() == "backups":
            rel_inner = Path(*parts[1:]) if len(parts) > 1 else Path("backup.db")
        else:
            rel_inner = Path(rel)
        candidates = [root / rel_inner for root in roots]

    in_bounds: list[Path] = []
    for cand in candidates:
        if _has_symlink_component(cand, roots):
            return None, 403, "Truy cập bị từ chối: Không cho phép symlink trong thư mục backups."
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if any(resolved.is_relative_to(root) for root in roots):
            if resolved == live_db:
                return None, 403, "Truy cập bị từ chối: Không thể ghi đè trực tiếp DB đang hoạt động."
            in_bounds.append(resolved)

    if not in_bounds:
        return None, 403, "Truy cập bị từ chối: Đường dẫn phải nằm trong data/backups/ hoặc backups/."

    if must_exist:
        for cand in in_bounds:
            if cand.is_file():
                return cand, 200, ""
        return None, 404, "Không tìm thấy tệp sao lưu yêu cầu trong thư mục backups."

    return in_bounds[0], 200, ""


def _check_sqlite_integrity(db_file: Path) -> tuple[bool, str]:
    """Verify PRAGMA integrity_check == 'ok' on a candidate SQLite backup file before restoring."""
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=5.0)
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        vals = [str(r[0]).strip().lower() for r in rows]
        if vals == ["ok"]:
            return True, "ok"
        return False, "; ".join(vals) or "integrity_check_failed"
    except Exception as exc:
        return False, str(exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def create_app(
    db: DB | None = None,
    flow: GoogleFlowController | None = None,
    film_service: FilmStudioService | None = None,
    series_service: SeriesStudioService | None = None,
    queue_service: StudioQueueService | None = None,
    travel_service: Any | None = None,
    specialty_service: Any | None = None,
    proxy_manager: Any | None = None,
) -> Starlette:
    """Create and configure the Flow Film Studio Starlette ASGI application."""
    cfg.ensure_runtime_dirs()
    cfg.WEB_DIR.mkdir(parents=True, exist_ok=True)

    db_inst = db or DB()
    event_hub: EventHub = (
        getattr(flow, "hub", None)
        or getattr(film_service, "hub", None)
        or getattr(series_service, "hub", None)
        or getattr(queue_service, "hub", None)
        or default_hub
    )
    flow_inst = flow or GoogleFlowController(db=db_inst, hub=event_hub)
    film_svc = film_service or FilmStudioService(db=db_inst, flow=flow_inst, hub=event_hub)
    series_svc = series_service or SeriesStudioService(
        db=db_inst,
        flow=flow_inst,
        film_service=film_svc,
        hub=event_hub,
    )
    queue_svc = queue_service or StudioQueueService(
        db=db_inst,
        film_service=film_svc,
        series_service=series_svc,
        hub=event_hub,
    )
    startup_recovery = queue_svc.recover_orphaned_jobs()

    _open_browsers: dict[int, AccountBrowser] = {}
    _open_browser_tasks: dict[int, asyncio.Task] = {}

    def _get_engine_state() -> dict[str, Any]:
        return {
            "running": 0,
            "per_account": {},
            "open_browsers": list(_open_browsers.keys()),
            "busy_ops": {},
        }

    # Dynamic imports for Sprint 2 expanded ecosystem services
    try:
        from .travel_service import TravelStudioService
    except ImportError:
        TravelStudioService = None

    try:
        from .specialty_studios import SpecialtyStudioService
    except ImportError:
        SpecialtyStudioService = None

    try:
        from .proxy_manager import ProxyManager
    except ImportError:
        ProxyManager = None

    try:
        from . import postprod as postprod_mod
    except ImportError:
        postprod_mod = None

    travel_svc = travel_service or (
        TravelStudioService(db=db_inst, flow=flow_inst, postprod=postprod_mod)
        if TravelStudioService is not None
        else None
    )
    specialty_svc = specialty_service or (
        SpecialtyStudioService(db=db_inst, flow=flow_inst, postprod=postprod_mod)
        if SpecialtyStudioService is not None
        else None
    )
    proxy_mgr = proxy_manager or (
        ProxyManager(db=db_inst)
        if ProxyManager is not None
        else None
    )

    # ------------------------------------------------------------------
    # UI Entry & Media / SSE Endpoints
    # ------------------------------------------------------------------

    async def index_page(_request: Request) -> Response:
        index_file = cfg.WEB_DIR / "index.html"
        if not index_file.is_file():
            return JSONResponse({"ok": False, "error": "Missing studio/web/index.html"}, status_code=500)
        content = index_file.read_text(encoding="utf-8")
        content = (
            content.replace("__UI_LANGUAGE__", "vi")
            .replace("__APP_VERSION__", cfg.APP_VERSION or "1.12.0")
            .replace("__ASSET_V__", cfg.APP_VERSION or "1.12.0")
        )
        return HTMLResponse(content, media_type="text/html; charset=utf-8")

    async def sse_events(request: Request) -> StreamingResponse:
        once = request.query_params.get("once") in ("1", "true")

        async def _stream() -> AsyncIterator[str]:
            hello_payload = {
                "type": "connected",
                "payload": {"app": cfg.APP_NAME, "version": cfg.APP_VERSION},
            }
            yield f"data: {json.dumps(hello_payload, ensure_ascii=False)}\n\n"
            for item in event_hub.recent_logs(25):
                backlog_ev = {"type": "log", "payload": item}
                yield f"data: {json.dumps(backlog_ev, ensure_ascii=False, default=str)}\n\n"
            if once:
                return
            try:
                async for event in event_hub.subscribe():
                    if await request.is_disconnected():
                        break
                    yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
            except asyncio.CancelledError:
                return

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    async def serve_media(request: Request) -> Response:
        raw_path = request.query_params.get("path", "")
        resolved, status_code, err_msg = _validate_media_path(raw_path)
        if resolved is None:
            return JSONResponse({"ok": False, "error": err_msg}, status_code=status_code)
        return FileResponse(resolved, media_type=_guess_media_type(resolved))

    # ------------------------------------------------------------------
    # State, Settings & Logs Endpoints
    # ------------------------------------------------------------------

    async def api_state(_request: Request) -> JSONResponse:
        settings = db_inst.get_settings()
        raw_st = await flow_inst.status() if hasattr(flow_inst, "status") else {"mode": "mock"}
        flow_status = dict(raw_st) if isinstance(raw_st, dict) else {"status": "ok"}
        if "mode" not in flow_status:
            flow_status["mode"] = "mock" if flow_status.get("mock_mode") else str(settings.get("mode") or "mcp")
        if hasattr(flow_inst, "list_accounts_status"):
            accounts = await flow_inst.list_accounts_status()
        elif hasattr(db_inst, "list_accounts"):
            accounts = list(db_inst.list_accounts())
        else:
            accounts = []
        queue_state = queue_svc.status()
        health = await asyncio.to_thread(
            check_system_health,
            cfg.OUTPUT_DIR,
            str(settings.get("mode") or "mcp"),
        )
        films = await _maybe_await(film_svc.list_all(include_episodes=False))
        series_list = await _maybe_await(series_svc.list_all())
        travel_projects = []
        if travel_svc and hasattr(travel_svc, "list_projects"):
            try:
                travel_projects = list(await _maybe_await(travel_svc.list_projects()))
            except Exception:
                pass
        elif hasattr(db_inst, "list_travel_projects"):
            try:
                travel_projects = list(db_inst.list_travel_projects())
            except Exception:
                pass

        specialty_projects = []
        if specialty_svc and hasattr(specialty_svc, "list_projects"):
            try:
                specialty_projects = list(await _maybe_await(specialty_svc.list_projects()))
            except Exception:
                pass
        elif hasattr(db_inst, "list_specialty_projects"):
            try:
                specialty_projects = list(db_inst.list_specialty_projects())
            except Exception:
                pass

        proxies = []
        if proxy_mgr and hasattr(proxy_mgr, "list_proxies"):
            try:
                proxies = list(await _maybe_await(proxy_mgr.list_proxies()))
            except Exception:
                pass
        elif hasattr(db_inst, "list_proxies"):
            try:
                proxies = list(db_inst.list_proxies())
            except Exception:
                pass

        logs = event_hub.recent_logs(100)
        license_dict = {
            "valid": True,
            "open_mode": True,
            "permanent": True,
            "license_type": "lifetime",
            "plan_name": "Bản Thương Mại Vĩnh Viễn · Mở Khóa Đầy Đủ",
            "customer": "VIP Commercial License",
            "message": "Bản quyền thương mại vĩnh viễn không giới hạn",
            "features": [
                "image",
                "video",
                "war",
                "film",
                "studio",
                "aff",
                "dub",
                "srt",
                "library",
                "accounts",
                "proxies",
            ],
            "max_accounts": 9999,
            "max_threads": 99,
            "fes": True,
            "remaining_seconds": 999999999,
        }
        state_dict = {
            "ok": True,
            "app": {"name": "Flow Film Studio", "app_name": cfg.APP_NAME, "version": cfg.APP_VERSION},
            "settings": _mask_settings(settings),
            "license": license_dict,
            "default_flow_selectors": cfg.DEFAULT_FLOW_SELECTORS,
            "flow": flow_status,
            "accounts": accounts,
            "queue": queue_state,
            "health": health,
            "films": list(films),
            "series": list(series_list),
            "travel_projects": travel_projects,
            "specialty_projects": specialty_projects,
            "proxies": proxies,
            "logs": logs,
            "projects": [],
            "tasks": [],
            "default_templates": getattr(cfg, "DEFAULT_TEMPLATES", {}),
            "ratios": getattr(cfg, "RATIOS", ["16:9", "9:16", "1:1", "4:3", "3:4"]),
            "refs_dir": str(cfg.DATA_DIR / "refs"),
            "engine": _get_engine_state(),
        }
        return JSONResponse({"ok": True, "data": state_dict, **state_dict})

    async def api_get_settings(_request: Request) -> JSONResponse:
        masked = _mask_settings(db_inst.get_settings())
        return ok_data(masked)

    async def api_put_settings(request: Request) -> JSONResponse:
        body = await _read_json(request)
        raw_patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
        patch = dict(raw_patch or {})
        patch.pop("has_gemini_api_key", None)
        if "gemini_api_key" in patch:
            kval = str(patch.get("gemini_api_key") or "").strip()
            if kval.startswith("••••") or kval == "***":
                patch.pop("gemini_api_key", None)
        updated = db_inst.set_settings(patch)
        masked = _mask_settings(updated)
        event_hub.log(
            f"Đã cập nhật cài đặt hệ thống (mode={updated.get('mode')}).",
            level="info",
        )
        event_hub.publish("settings_updated", {"settings": masked})
        return ok_data(masked)

    async def api_get_logs(request: Request) -> JSONResponse:
        try:
            limit = int(request.query_params.get("limit", "120"))
        except ValueError:
            limit = 120
        return JSONResponse(event_hub.recent_logs(limit=limit))

    async def api_clear_logs(_request: Request) -> JSONResponse:
        event_hub.clear_logs()
        return JSONResponse({"ok": True})

    async def api_open_path(request: Request) -> JSONResponse:
        body = await _read_json(request)
        raw_path = str(body.get("path") or "").strip()
        dry_run = bool(body.get("dry_run", False))
        resolved, status_code, err_msg = _validate_open_path(raw_path)
        if resolved is None:
            return JSONResponse({"ok": False, "error": err_msg}, status_code=status_code)
        if not dry_run and "PYTEST_CURRENT_TEST" not in os.environ:
            try:
                _open_in_file_manager(resolved)
            except Exception as exc:
                return JSONResponse({"ok": False, "error": f"Không mở được thư mục: {exc}"}, status_code=500)
        return JSONResponse({"ok": True, "path": str(resolved)})

    # ------------------------------------------------------------------
    # Chrome DevTools MCP & Google Flow Control Endpoints
    # ------------------------------------------------------------------

    async def api_flow_status(_request: Request) -> JSONResponse:
        raw_st = await flow_inst.status()
        st = dict(raw_st) if isinstance(raw_st, dict) else {"status": "ok"}
        if "mode" not in st:
            st["mode"] = "mock" if st.get("mock_mode") else str(db_inst.get_settings().get("mode") or "mcp")
        return JSONResponse(st)

    async def api_flow_launch_chrome(request: Request) -> JSONResponse:
        body = await _read_json(request)
        visible = bool(body.get("visible", True))
        try:
            st = await flow_inst.launch_chrome(visible=visible)
            return JSONResponse({"ok": True, **st})
        except FlowAuthRequiredError as exc:
            return JSONResponse(
                {"ok": False, "auth_required": True, "error": str(exc)},
                status_code=401,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_flow_connect(_request: Request) -> JSONResponse:
        try:
            st = await flow_inst.connect_mcp()
            return JSONResponse({"ok": True, **st})
        except FlowAuthRequiredError as exc:
            return JSONResponse(
                {"ok": False, "auth_required": True, "error": str(exc)},
                status_code=401,
            )
        except FlowControllerError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_flow_inspect(_request: Request) -> JSONResponse:
        try:
            info = await flow_inst.inspect_flow_page()
            return JSONResponse(info)
        except FlowAuthRequiredError as exc:
            return JSONResponse(
                {"ok": False, "auth_required": True, "error": str(exc)},
                status_code=401,
            )
        except FlowControllerError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    # ------------------------------------------------------------------
    # Single Film A–Z Endpoints (/api/films)
    # ------------------------------------------------------------------

    async def api_list_films(request: Request) -> JSONResponse:
        inc_eps = request.query_params.get("include_episodes", "").lower() in ("1", "true", "yes")
        films = await _maybe_await(film_svc.list_all(include_episodes=inc_eps))
        return JSONResponse(list(films))

    async def api_create_film(request: Request) -> JSONResponse:
        body = await _read_json(request)
        try:
            created = await _maybe_await(film_svc.create(body))
            return JSONResponse(dict(created))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_get_film(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        detail = await _maybe_await(film_svc.get_detail(film_id))
        if detail is None:
            return JSONResponse({"ok": False, "error": f"Không tìm thấy phim #{film_id}"}, status_code=404)
        return JSONResponse(dict(detail))

    async def api_delete_film(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        if db_inst.get_film(film_id) is None:
            return JSONResponse({"ok": False, "error": f"Không tìm thấy phim #{film_id}"}, status_code=404)
        res = await _maybe_await(film_svc.delete(film_id))
        return JSONResponse(dict(res))

    async def api_update_film_settings(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            updated = await _maybe_await(film_svc.update_settings(film_id, body))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_update_film_character(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        char_id = str(request.path_params["char_id"])
        body = await _read_json(request)
        try:
            updated = await _maybe_await(film_svc.update_character(film_id, char_id, body))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_update_film_shot(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        shot_id = int(request.path_params["shot_id"])
        body = await _read_json(request)
        try:
            updated = await _maybe_await(film_svc.update_shot_item(film_id, shot_id, body))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_run_film(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        body = await _read_json(request)
        step = str(body.get("step") or "all").strip()
        force = bool(body.get("force", False))
        wait_sync = bool(body.get("wait", False))
        try:
            if wait_sync and hasattr(film_svc, "run_pipeline"):
                res = await film_svc.run_pipeline(film_id, step=step, force=force)
                return JSONResponse({"ok": True, "film_id": film_id, "step": step, "film": res, **res})
            res = await _maybe_await(film_svc.start_run(film_id, step=step, force=force))
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_stop_film(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        if db_inst.get_film(film_id) is None:
            return JSONResponse({"ok": False, "error": f"Không tìm thấy phim #{film_id}"}, status_code=404)
        res = await _maybe_await(film_svc.stop_run(film_id))
        return JSONResponse(dict(res))

    async def api_film_srt(request: Request) -> Response:
        film_id = int(request.path_params["film_id"])
        srt_path = await _maybe_await(film_svc.get_srt_path(film_id))
        if not srt_path or not Path(srt_path).is_file():
            return JSONResponse(
                {"ok": False, "error": f"Phim #{film_id} chưa có tệp phụ đề .SRT."},
                status_code=404,
            )
        p = Path(srt_path)
        return FileResponse(p, media_type="text/plain; charset=utf-8", filename=p.name)

    async def api_film_video(request: Request) -> Response:
        film_id = int(request.path_params["film_id"])
        video_path = await _maybe_await(film_svc.get_final_video_path(film_id))
        if not video_path or not Path(video_path).is_file():
            return JSONResponse(
                {"ok": False, "error": f"Phim #{film_id} chưa có video thành phẩm .MP4."},
                status_code=404,
            )
        p = Path(video_path)
        return FileResponse(p, media_type="video/mp4", filename=p.name)

    # ------------------------------------------------------------------
    # Multi-Episode Series Endpoints (/api/series)
    # ------------------------------------------------------------------

    async def api_list_series(_request: Request) -> JSONResponse:
        rows = await _maybe_await(series_svc.list_all())
        return JSONResponse(list(rows))

    async def api_create_series(request: Request) -> JSONResponse:
        body = await _read_json(request)
        try:
            created = await _maybe_await(series_svc.create(body))
            return JSONResponse(dict(created))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_get_series(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        detail = await _maybe_await(series_svc.get_detail(series_id))
        if detail is None:
            return JSONResponse(
                {"ok": False, "error": f"Không tìm thấy phim bộ #{series_id}"},
                status_code=404,
            )
        return JSONResponse(dict(detail))

    async def api_delete_series(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        if db_inst.get_series(series_id) is None:
            return JSONResponse(
                {"ok": False, "error": f"Không tìm thấy phim bộ #{series_id}"},
                status_code=404,
            )
        res = await _maybe_await(series_svc.delete(series_id))
        return JSONResponse(dict(res))

    async def api_update_series_settings(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        body = await _read_json(request)
        try:
            updated = await _maybe_await(series_svc.update_settings(series_id, body))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_update_series_character(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        char_id = str(request.path_params["char_id"])
        body = await _read_json(request)
        try:
            updated = await _maybe_await(series_svc.update_character(series_id, char_id, body))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_update_series_episode(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        ep_num = int(request.path_params["ep_num"])
        body = await _read_json(request)
        try:
            updated = await _maybe_await(series_svc.update_episode(series_id, ep_num, body))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_series_open_episode(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        body = await _read_json(request)
        ep_raw = (
            body.get("episode_num")
            or body.get("ep_num")
            or body.get("episode")
            or request.query_params.get("episode_num")
            or 1
        )
        try:
            ep_num = int(ep_raw)
            res = await _maybe_await(series_svc.ensure_episode_film(series_id, ep_num))
            if isinstance(res, dict):
                fid = int(res.get("film_id") or res.get("id"))
                film_detail = res.get("film") or await _maybe_await(film_svc.get_detail(fid))
                return JSONResponse(
                    {
                        "ok": True,
                        "series_id": series_id,
                        "episode_num": ep_num,
                        "film_id": fid,
                        "id": fid,
                        "film": dict(film_detail) if film_detail else None,
                    }
                )
            fid = int(res)
            film_detail = await _maybe_await(film_svc.get_detail(fid))
            return JSONResponse(
                {
                    "ok": True,
                    "series_id": series_id,
                    "episode_num": ep_num,
                    "film_id": fid,
                    "id": fid,
                    "film": dict(film_detail) if film_detail else None,
                }
            )
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_run_series(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        body = await _read_json(request)
        step = str(body.get("step") or "all").strip()
        force = bool(body.get("force", False))
        wait_sync = bool(body.get("wait", False))
        try:
            if wait_sync and hasattr(series_svc, "run_pipeline"):
                res = await series_svc.run_pipeline(series_id, step=step, force=force)
                return JSONResponse({"ok": True, "series_id": series_id, "step": step, "series": res, **res})
            res = await _maybe_await(series_svc.start_run(series_id, step=step, force=force))
            return JSONResponse(dict(res))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_stop_series(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        if db_inst.get_series(series_id) is None:
            return JSONResponse(
                {"ok": False, "error": f"Không tìm thấy phim bộ #{series_id}"},
                status_code=404,
            )
        res = await _maybe_await(series_svc.stop_run(series_id))
        return JSONResponse(dict(res))

    async def api_upload_film_ref(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        body = await _read_json(request)
        ref_id = str(body.get("ref_id") or "").strip()
        if not ref_id:
            return JSONResponse({"ok": False, "error": "Thiếu ref_id nhân vật/đạo cụ."}, status_code=400)
        try:
            filename, raw_bytes = _decode_upload_b64(body, "ref.png", 30 * 1024 * 1024)
            updated = await _maybe_await(film_svc.set_ref_image(film_id, ref_id, filename, raw_bytes))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_upload_film_bgm(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        body = await _read_json(request)
        try:
            filename, raw_bytes = _decode_upload_b64(body, "custom_bgm.mp3", 50 * 1024 * 1024)
            updated = await _maybe_await(film_svc.set_custom_bgm(film_id, filename, raw_bytes))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_upload_series_ref(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        body = await _read_json(request)
        ref_id = str(body.get("ref_id") or "").strip()
        if not ref_id:
            return JSONResponse({"ok": False, "error": "Thiếu ref_id nhân vật/đạo cụ."}, status_code=400)
        try:
            filename, raw_bytes = _decode_upload_b64(body, "ref.png", 30 * 1024 * 1024)
            updated = await _maybe_await(series_svc.set_ref_image(series_id, ref_id, filename, raw_bytes))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_upload_series_bgm(request: Request) -> JSONResponse:
        series_id = int(request.path_params["series_id"])
        body = await _read_json(request)
        try:
            filename, raw_bytes = _decode_upload_b64(body, "custom_bgm.mp3", 50 * 1024 * 1024)
            updated = await _maybe_await(series_svc.set_custom_bgm(series_id, filename, raw_bytes))
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    # ------------------------------------------------------------------
    # Travel Studio Endpoints (/api/travel)
    # ------------------------------------------------------------------



    # ------------------------------------------------------------------
    # Proxies Endpoints (/api/proxies)
    # ------------------------------------------------------------------

    async def api_list_proxies(_request: Request) -> JSONResponse:
        if proxy_mgr and hasattr(proxy_mgr, "list_proxies"):
            try:
                rows = await _maybe_await(proxy_mgr.list_proxies())
                return JSONResponse(list(rows))
            except Exception:
                pass
        if hasattr(db_inst, "list_proxies"):
            try:
                return JSONResponse(list(db_inst.list_proxies()))
            except Exception:
                pass
        return JSONResponse([])

    async def api_create_proxy(request: Request) -> JSONResponse:
        body = await _read_json(request)
        try:
            if proxy_mgr and hasattr(proxy_mgr, "create_proxy"):
                created = await _maybe_await(proxy_mgr.create_proxy(**body))
                return JSONResponse(dict(created))
            if hasattr(db_inst, "create_proxy"):
                created = db_inst.create_proxy(**body)
                return JSONResponse(dict(created))
            return JSONResponse({"ok": False, "error": "Proxy manager chưa sẵn sàng"}, status_code=500)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_update_proxy(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        body = await _read_json(request)
        try:
            if proxy_mgr and hasattr(proxy_mgr, "update_proxy"):
                updated = await _maybe_await(proxy_mgr.update_proxy(pid, **body))
                return JSONResponse(dict(updated))
            if hasattr(db_inst, "update_proxy"):
                updated = db_inst.update_proxy(pid, **body)
                return JSONResponse(dict(updated))
            return JSONResponse({"ok": True, "id": pid})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_delete_proxy(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        if proxy_mgr and hasattr(proxy_mgr, "delete_proxy"):
            await _maybe_await(proxy_mgr.delete_proxy(pid))
            return JSONResponse({"ok": True, "deleted_id": pid})
        if hasattr(db_inst, "delete_proxy"):
            db_inst.delete_proxy(pid)
            return JSONResponse({"ok": True, "deleted_id": pid})
        return JSONResponse({"ok": True, "deleted_id": pid})

    async def api_test_proxy(request: Request) -> JSONResponse:
        body = await _read_json(request)
        host = str(body.get("host") or "").strip()
        port = int(body.get("port") or 8080)
        proto = str(body.get("protocol") or "http").strip()
        prox_id = body.get("id")
        if not host and prox_id and hasattr(db_inst, "get_proxy"):
            p_obj = db_inst.get_proxy(int(prox_id))
            if p_obj:
                host = p_obj.get("host", "")
                port = int(p_obj.get("port") or 8080)
                proto = p_obj.get("protocol", "http")

        if proxy_mgr and hasattr(proxy_mgr, "test_proxy"):
            res = await _maybe_await(proxy_mgr.test_proxy(host=host, port=port, protocol=proto))
            return JSONResponse(dict(res))

        import socket, time
        t0 = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=3.0):
                lat = (time.perf_counter() - t0) * 1000
                if prox_id and hasattr(db_inst, "log_proxy_result"):
                    db_inst.log_proxy_result(int(prox_id), success=True, latency_ms=lat)
                return JSONResponse({"ok": True, "status": "active", "latency_ms": round(lat, 1)})
        except Exception as exc:
            lat = (time.perf_counter() - t0) * 1000
            if prox_id and hasattr(db_inst, "log_proxy_result"):
                db_inst.log_proxy_result(int(prox_id), success=False, latency_ms=lat)
            return JSONResponse({"ok": False, "status": "failed", "latency_ms": round(lat, 1), "error": str(exc)})

    # ------------------------------------------------------------------
    # Media Library Endpoints (/api/library)
    # ------------------------------------------------------------------

    async def api_list_library_items(request: Request) -> JSONResponse:
        p_type = request.query_params.get("project_type")
        m_type = request.query_params.get("media_type")
        items = []
        if hasattr(db_inst, "list_media_library"):
            try:
                items = list(db_inst.list_media_library(project_type=p_type, media_type=m_type))
            except Exception:
                pass
        if not items:
            auto_items = []
            for p in sorted(cfg.OUTPUT_DIR.rglob("*"), key=lambda x: x.stat().st_mtime if x.is_file() else 0, reverse=True):
                if p.is_file() and p.suffix.lower() in (".mp4", ".png", ".jpg", ".wav"):
                    suf = p.suffix.lower()
                    mt = "video" if suf == ".mp4" else ("image" if suf in (".png", ".jpg") else "audio")
                    if m_type and m_type != mt:
                        continue
                    sz = p.stat().st_size
                    auto_items.append({
                        "id": abs(hash(str(p))) % 1000000,
                        "project_type": "travel" if "travel" in str(p).lower() else ("specialty" if any(x in str(p).lower() for x in ["war", "farm", "aff"]) else "film"),
                        "project_id": 0,
                        "title": p.name,
                        "media_type": mt,
                        "file_path": str(p),
                        "duration_sec": 8.0 if mt == "video" else 0.0,
                        "resolution": "1080p" if mt == "video" else "1920x1080",
                        "file_size_bytes": sz,
                        "thumbnail_path": str(p) if mt == "image" else "",
                        "created_at": str(p.stat().st_mtime),
                    })
                    if len(auto_items) >= 120:
                        break
            items = auto_items
        return JSONResponse(items)

    async def api_delete_library_item(request: Request) -> JSONResponse:
        iid = int(request.path_params["id"])
        if hasattr(db_inst, "delete_media_item"):
            try:
                db_inst.delete_media_item(iid)
            except Exception:
                pass
        return JSONResponse({"ok": True, "deleted_id": iid})

    async def api_library_open_folder(request: Request) -> JSONResponse:
        body = await _read_json(request)
        raw = str(body.get("path") or body.get("file_path") or "").strip()
        target_dir = cfg.OUTPUT_DIR
        if raw:
            p = Path(raw)
            target_dir = p if p.is_dir() else p.parent
        allowed = _allowed_media_roots()
        try:
            resolved = target_dir.resolve()
        except OSError:
            resolved = cfg.OUTPUT_DIR.resolve()
        if not any(resolved.is_relative_to(r) for r in allowed):
            resolved = cfg.OUTPUT_DIR.resolve()

        if sys.platform == "win32" and resolved.is_dir():
            try:
                subprocess.Popen(["explorer", str(resolved)])
            except Exception:
                pass
        return JSONResponse({"ok": True, "folder": str(resolved)})

    # ------------------------------------------------------------------
    # Multi-Profile Flow Accounts Endpoints (/api/accounts)
    # ------------------------------------------------------------------

    async def api_list_accounts(_request: Request) -> JSONResponse:
        if hasattr(db_inst, "list_accounts"):
            accounts = list(db_inst.list_accounts())
        elif hasattr(flow_inst, "list_accounts_status"):
            accounts = await flow_inst.list_accounts_status()
        else:
            accounts = []
        return ok_data(accounts)

    async def api_create_account(request: Request) -> JSONResponse:
        body = await _read_json(request)
        try:
            bulk_text = body.get("bulk")
            if bulk_text and isinstance(bulk_text, str):
                created_list = []
                for line in bulk_text.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = [p.strip() for p in line.replace("\t", "|").split("|")]
                    if not parts or not parts[0]:
                        continue
                    first = parts[0]
                    email = first if "@" in first else ""
                    name = first if not email else (parts[1] if len(parts) > 1 and "@" not in parts[1] else email.split("@")[0])
                    password = parts[1] if len(parts) > 1 and parts[1] != name else (parts[2] if len(parts) > 2 else "")
                    proxy_raw = parts[2] if len(parts) > 2 and parts[2] != password else (parts[3] if len(parts) > 3 else "")

                    proxy_id = None
                    if proxy_raw and proxy_mgr and hasattr(proxy_mgr, "add_proxy_from_text"):
                        try:
                            p_obj = proxy_mgr.add_proxy_from_text(proxy_raw)
                            proxy_id = p_obj.get("id")
                        except Exception:
                            pass

                    acc_data = {
                        "name": name or f"TK #{len(created_list)+1}",
                        "email": email,
                        "password": password,
                        "proxy_id": proxy_id,
                    }
                    c = db_inst.create_account(acc_data)
                    created_list.append(c)
                event_hub.publish("accounts", {"accounts": list(db_inst.list_accounts())})
                event_hub.log(f"Đã thêm {len(created_list)} tài khoản", level="success")
                return ok_data(created_list)
            else:
                created = db_inst.create_account(body)
                event_hub.publish("accounts", {"accounts": list(db_inst.list_accounts())})
                return ok_data(created)
        except Exception as exc:
            return err_data(str(exc), status_code=400)

    async def api_update_account(request: Request) -> JSONResponse:
        acc_id = int(request.path_params["acc_id"])
        body = await _read_json(request)
        try:
            updated = db_inst.update_account(acc_id, **body)
            event_hub.publish("account", {"account": updated})
            event_hub.publish("accounts", {"accounts": list(db_inst.list_accounts())})
            return ok_data(updated)
        except KeyError as exc:
            return err_data(f"Không tìm thấy tài khoản #{acc_id}", status_code=404)
        except Exception as exc:
            return err_data(str(exc), status_code=400)

    async def api_delete_account(request: Request) -> JSONResponse:
        acc_id = int(request.path_params["acc_id"])
        try:
            browser = _open_browsers.pop(acc_id, None)
            if browser:
                try:
                    await browser.close()
                except Exception:
                    pass
            db_inst.delete_account(acc_id)
            event_hub.publish("accounts", {"accounts": list(db_inst.list_accounts())})
            event_hub.publish("engine", {"engine": _get_engine_state()})
            return ok_data({"deleted_id": acc_id})
        except KeyError as exc:
            return err_data(f"Không tìm thấy tài khoản #{acc_id}", status_code=404)
        except Exception as exc:
            return err_data(str(exc), status_code=400)

    async def api_launch_account_chrome(request: Request) -> JSONResponse:
        acc_id = int(request.path_params["acc_id"])
        body = await _read_json(request)
        visible = body.get("visible") if "visible" in body else None
        try:
            if hasattr(flow_inst, "launch_account_chrome"):
                st = await flow_inst.launch_account_chrome(acc_id, visible=visible)
            else:
                st = {"ok": True, "launched": True, "account_id": acc_id}
            return JSONResponse({"ok": True, **st})
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_connect_account_mcp(request: Request) -> JSONResponse:
        acc_id = int(request.path_params["acc_id"])
        try:
            if hasattr(flow_inst, "connect_account_mcp"):
                st = await flow_inst.connect_account_mcp(acc_id)
            else:
                st = {"ok": True, "connected": True, "account_id": acc_id}
            return JSONResponse({"ok": True, **st})
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except FlowAuthRequiredError as exc:
            return JSONResponse({"ok": False, "auth_required": True, "error": str(exc)}, status_code=401)
        except FlowControllerError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except FlowAuthRequiredError as exc:
            return JSONResponse({"ok": False, "auth_required": True, "error": str(exc)}, status_code=401)
        except FlowControllerError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    # ------------------------------------------------------------------
    # Storyboard Batch Regen, Overnight StudioQueue & System Health
    # ------------------------------------------------------------------

    async def api_batch_regen_film_shots(request: Request) -> JSONResponse:
        film_id = int(request.path_params["film_id"])
        body = await _read_json(request)
        raw_ids = body.get("shot_ids") or []
        shot_ids = [int(x) for x in raw_ids if str(x).strip()]
        if not shot_ids:
            return JSONResponse({"ok": False, "error": "Chưa chọn cảnh nào để tạo lại."}, status_code=400)
        stage = str(body.get("stage") or "clips").strip() or "clips"
        ai_rewrite = bool(body.get("ai_rewrite", False))
        try:
            updated = await _maybe_await(
                film_svc.batch_regenerate_shots(
                    film_id,
                    shot_ids,
                    stage=stage,
                    ai_rewrite=ai_rewrite,
                )
            )
            return JSONResponse(dict(updated))
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_get_queue(_request: Request) -> JSONResponse:
        return JSONResponse(queue_svc.status())

    async def api_enqueue_queue(request: Request) -> JSONResponse:
        body = await _read_json(request)
        ptype = str(body.get("project_type") or "film").strip()
        try:
            pid = int(body.get("project_id") or 0)
        except (TypeError, ValueError):
            pid = 0
        if pid <= 0:
            return JSONResponse({"ok": False, "error": "Thiếu project_id hợp lệ."}, status_code=400)
        step = str(body.get("step") or "all").strip() or "all"
        priority = int(body.get("priority") or 0)
        auto_start = bool(body.get("auto_start", False))
        try:
            item = queue_svc.enqueue_project(ptype, pid, step=step, priority=priority)
            if auto_start:
                await queue_svc.start()
            return JSONResponse({"ok": True, "item": item, "queue": queue_svc.status()})
        except KeyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_bulk_create_films(request: Request) -> JSONResponse:
        body = await _read_json(request)
        ideas = body.get("ideas") or []
        common_settings = (
            body.get("settings")
            if isinstance(body.get("settings"), dict)
            else {k: v for k, v in body.items() if k not in ("ideas", "auto_start")}
        )
        auto_start = bool(body.get("auto_start", False))
        try:
            res = await queue_svc.enqueue_bulk_films(
                ideas,
                common_settings=common_settings,
                auto_start=auto_start,
            )
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_queue_start(_request: Request) -> JSONResponse:
        st = await queue_svc.start()
        return JSONResponse(st)

    async def api_queue_pause(_request: Request) -> JSONResponse:
        st = await queue_svc.pause()
        return JSONResponse(st)

    async def api_queue_delete(request: Request) -> JSONResponse:
        qid = int(request.path_params["qid"])
        db_inst.delete_queue_item(qid)
        st = queue_svc.status()
        event_hub.publish("queue_updated", st)
        return JSONResponse({"ok": True, "queue": st})

    async def api_queue_clear(_request: Request) -> JSONResponse:
        removed = db_inst.clear_finished_queue_items()
        st = queue_svc.status()
        event_hub.publish("queue_updated", st)
        return JSONResponse({"ok": True, "removed": removed, "queue": st})

    async def api_system_health(_request: Request) -> JSONResponse:
        settings = db_inst.get_settings()
        health = await asyncio.to_thread(
            check_system_health,
            cfg.OUTPUT_DIR,
            str(settings.get("mode") or "mcp"),
        )
        return JSONResponse(health)

    async def api_system_clean_temp(request: Request) -> JSONResponse:
        body = await _read_json(request)
        active_render = any(
            str(f.get("status") or "") == "running" and str(f.get("step") or "") == "render"
            for f in db_inst.list_films()
        )
        default_age = 900.0 if active_render else 0.0
        min_age = float(body.get("min_age_sec", default_age))
        res = await asyncio.to_thread(clean_temp_cache, min_age)
        return JSONResponse(res)

    # ------------------------------------------------------------------
    # V3 10-Stage Studio, Continuity, Crash Recovery & Backup API (/api/v3)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # MuseStudio / HanhTrinhStudio Reverse-Engineered Handlers & Aliases
    # ------------------------------------------------------------------


    from .routes import (
        build_companion_engine_routes,
        build_ecosystem_studio_routes,
        build_spatial_memory_routes,
        build_studio_floor_routes,
        build_v3_studio_routes,
        build_v4_cinematography_routes,
    )

    routes = [
        Route("/", endpoint=index_page, methods=["GET"]),
        Route("/api/events", endpoint=sse_events, methods=["GET"]),
        Route("/api/media", endpoint=serve_media, methods=["GET"]),
        Route("/api/open", endpoint=api_open_path, methods=["POST"]),
        Route("/api/state", endpoint=api_state, methods=["GET"]),
        Route("/api/settings", endpoint=api_get_settings, methods=["GET"]),
        Route("/api/settings", endpoint=api_put_settings, methods=["PUT"]),
        Route("/api/logs", endpoint=api_get_logs, methods=["GET"]),
        Route("/api/logs/clear", endpoint=api_clear_logs, methods=["POST"]),
        Route("/api/system/health", endpoint=api_system_health, methods=["GET"]),
        Route("/api/system/clean-temp", endpoint=api_system_clean_temp, methods=["POST"]),
        Route("/api/flow/status", endpoint=api_flow_status, methods=["GET"]),
        Route("/api/flow/launch-chrome", endpoint=api_flow_launch_chrome, methods=["POST"]),
        Route("/api/flow/connect", endpoint=api_flow_connect, methods=["POST"]),
        Route("/api/flow/inspect", endpoint=api_flow_inspect, methods=["POST"]),
        Route("/api/accounts", endpoint=api_list_accounts, methods=["GET"]),
        Route("/api/accounts", endpoint=api_create_account, methods=["POST"]),
        Route("/api/accounts/{acc_id:int}", endpoint=api_update_account, methods=["PUT", "PATCH"]),
        Route("/api/accounts/{acc_id:int}", endpoint=api_delete_account, methods=["DELETE"]),
        Route("/api/accounts/{acc_id:int}/launch", endpoint=api_launch_account_chrome, methods=["POST"]),
        Route("/api/accounts/{acc_id:int}/connect", endpoint=api_connect_account_mcp, methods=["POST"]),
        Route("/api/films", endpoint=api_list_films, methods=["GET"]),
        Route("/api/films", endpoint=api_create_film, methods=["POST"]),
        Route("/api/films/bulk", endpoint=api_bulk_create_films, methods=["POST"]),
        Route("/api/films/{film_id:int}", endpoint=api_get_film, methods=["GET"]),
        Route("/api/films/{film_id:int}", endpoint=api_delete_film, methods=["DELETE"]),
        Route("/api/films/{film_id:int}/settings", endpoint=api_update_film_settings, methods=["PUT"]),
        Route(
            "/api/films/{film_id:int}/characters/{char_id:str}",
            endpoint=api_update_film_character,
            methods=["PUT"],
        ),
        Route(
            "/api/films/{film_id:int}/shots/{shot_id:int}",
            endpoint=api_update_film_shot,
            methods=["PUT"],
        ),
        Route(
            "/api/films/{film_id:int}/shots/batch-regen",
            endpoint=api_batch_regen_film_shots,
            methods=["POST"],
        ),
        Route("/api/films/{film_id:int}/upload-ref", endpoint=api_upload_film_ref, methods=["POST"]),
        Route("/api/films/{film_id:int}/upload-bgm", endpoint=api_upload_film_bgm, methods=["POST"]),
        Route("/api/films/{film_id:int}/run", endpoint=api_run_film, methods=["POST"]),
        Route("/api/films/{film_id:int}/stop", endpoint=api_stop_film, methods=["POST"]),
        Route("/api/films/{film_id:int}/srt", endpoint=api_film_srt, methods=["GET"]),
        Route("/api/films/{film_id:int}/video", endpoint=api_film_video, methods=["GET"]),
        Route("/api/queue", endpoint=api_get_queue, methods=["GET"]),
        Route("/api/queue/enqueue", endpoint=api_enqueue_queue, methods=["POST"]),
        Route("/api/queue/start", endpoint=api_queue_start, methods=["POST"]),
        Route("/api/queue/pause", endpoint=api_queue_pause, methods=["POST"]),
        Route("/api/queue/clear", endpoint=api_queue_clear, methods=["POST"]),
        Route("/api/queue/{qid:int}", endpoint=api_queue_delete, methods=["DELETE"]),
        Route("/api/series", endpoint=api_list_series, methods=["GET"]),
        Route("/api/series", endpoint=api_create_series, methods=["POST"]),
        Route("/api/series/{series_id:int}", endpoint=api_get_series, methods=["GET"]),
        Route("/api/series/{series_id:int}", endpoint=api_delete_series, methods=["DELETE"]),
        Route(
            "/api/series/{series_id:int}/settings",
            endpoint=api_update_series_settings,
            methods=["POST", "PUT"],
        ),
        Route(
            "/api/series/{series_id:int}/characters/{char_id:str}",
            endpoint=api_update_series_character,
            methods=["PUT"],
        ),
        Route(
            "/api/series/{series_id:int}/episodes/{ep_num:int}",
            endpoint=api_update_series_episode,
            methods=["PUT"],
        ),
        Route("/api/series/{series_id:int}/upload-ref", endpoint=api_upload_series_ref, methods=["POST"]),
        Route("/api/series/{series_id:int}/upload-bgm", endpoint=api_upload_series_bgm, methods=["POST"]),
        Route(
            "/api/series/{series_id:int}/open-episode",
            endpoint=api_series_open_episode,
            methods=["POST"],
        ),
        Route("/api/series/{series_id:int}/run", endpoint=api_run_series, methods=["POST"]),
        Route("/api/series/{series_id:int}/stop", endpoint=api_stop_series, methods=["POST"]),
        Route("/api/proxies", endpoint=api_list_proxies, methods=["GET"]),
        Route("/api/proxies", endpoint=api_create_proxy, methods=["POST"]),
        Route("/api/proxies/{id:int}", endpoint=api_update_proxy, methods=["PUT"]),
        Route("/api/proxies/{id:int}", endpoint=api_delete_proxy, methods=["DELETE"]),
        Route("/api/proxies/test", endpoint=api_test_proxy, methods=["POST"]),
        Route("/api/library/items", endpoint=api_list_library_items, methods=["GET"]),
        Route("/api/library/items/{id:int}", endpoint=api_delete_library_item, methods=["DELETE"]),
        Route("/api/library/open-folder", endpoint=api_library_open_folder, methods=["POST"]),
        Route("/api/film", endpoint=api_list_films, methods=["GET"]),
        Route("/api/film", endpoint=api_create_film, methods=["POST"]),
        Route("/api/film/bulk", endpoint=api_bulk_create_films, methods=["POST"]),
        Route("/api/film/{film_id:int}", endpoint=api_get_film, methods=["GET"]),
        Route("/api/film/{film_id:int}", endpoint=api_delete_film, methods=["DELETE"]),
        Route("/api/film/{film_id:int}/settings", endpoint=api_update_film_settings, methods=["POST", "PUT"]),
        Route("/api/film/{film_id:int}/run", endpoint=api_run_film, methods=["POST"]),
        Route("/api/film/{film_id:int}/stop", endpoint=api_stop_film, methods=["POST"]),
        Route("/api/film/{film_id:int}/srt", endpoint=api_film_srt, methods=["GET"]),
        Route("/api/series/{series_id:int}/open", endpoint=api_series_open_episode, methods=["POST"]),
        *build_v3_studio_routes(
            db_inst=db_inst,
            film_svc=film_svc,
            series_svc=series_svc,
            queue_svc=queue_svc,
        ),
        *build_v4_cinematography_routes(
            film_svc=film_svc,
        ),
        *build_ecosystem_studio_routes(
            db_inst=db_inst,
            travel_svc=travel_svc,
            specialty_svc=specialty_svc,
            api_update_film_character=api_update_film_character,
            api_update_film_shot=api_update_film_shot,
            api_update_series_character=api_update_series_character,
            api_update_series_episode=api_update_series_episode,
        ),
        *build_companion_engine_routes(
            db_inst=db_inst,
            proxy_mgr=proxy_mgr,
            queue_svc=queue_svc,
            event_hub=event_hub,
            _open_browsers=_open_browsers,
            _open_browser_tasks=_open_browser_tasks,
            _get_engine_state=_get_engine_state,
            api_connect_account_mcp=api_connect_account_mcp,
        ),
        *build_studio_floor_routes(
            event_hub=event_hub,
        ),
        *build_spatial_memory_routes(),
        Mount("/static", app=StaticFiles(directory=str(cfg.WEB_DIR)), name="static"),
    ]

    @asynccontextmanager
    async def _lifespan(_app: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            try:
                await queue_svc.stop()
            except Exception:
                pass
            try:
                await flow_inst.close()
            except Exception:
                pass

    app = Starlette(
        debug=False,
        routes=routes,
        middleware=[Middleware(_LocalOriginGuardMiddleware)],
        lifespan=_lifespan,
    )
    app.state.db = db_inst
    app.state.flow = flow_inst
    app.state.film_service = film_svc
    app.state.series_service = series_svc
    app.state.queue_service = queue_svc
    app.state.travel_service = travel_svc
    app.state.specialty_service = specialty_svc
    app.state.proxy_manager = proxy_mgr
    app.state.hub = event_hub
    app.state.last_recovery = startup_recovery
    return app
