"""Shared HTTP response and error-mapping helpers for modular Starlette route builders."""

from __future__ import annotations

from typing import Any

from starlette.responses import JSONResponse

from ..generation_engine import ModelCapabilityError
from ..google_flow import FlowAuthRequiredError, FlowQuotaLimitError
from ..multimodal_qc import QCMasterGateError
from ..preprod_engine import ImageHealthError
from ..queue_service import DiskSpaceError
from ..story_engine import ConceptNotLockedError

__all__ = ["v3_err", "ok_data", "err_data"]


def v3_err(exc: Exception) -> JSONResponse:
    if isinstance(exc, KeyError):
        return JSONResponse({"ok": False, "error_code": "NOT_FOUND", "error": str(exc)}, status_code=404)
    if isinstance(exc, FileNotFoundError):
        return JSONResponse({"ok": False, "error_code": "FILE_NOT_FOUND", "error": str(exc)}, status_code=404)
    if isinstance(exc, ConceptNotLockedError):
        return JSONResponse({"ok": False, "error_code": "CONCEPT_NOT_LOCKED", "error": str(exc)}, status_code=409)
    if isinstance(exc, QCMasterGateError):
        return JSONResponse({"ok": False, "error_code": "QC_MASTER_GATE_BLOCKED", "error": str(exc)}, status_code=409)
    if isinstance(exc, PermissionError):
        return JSONResponse({"ok": False, "error_code": "FORBIDDEN", "error": str(exc)}, status_code=403)
    if isinstance(exc, FlowAuthRequiredError):
        return JSONResponse({"ok": False, "error_code": "FLOW_AUTH_REQUIRED", "error": str(exc)}, status_code=401)
    if isinstance(exc, FlowQuotaLimitError):
        return JSONResponse({"ok": False, "error_code": "QUOTA_EXHAUSTED", "error": str(exc)}, status_code=429)
    if isinstance(exc, DiskSpaceError):
        return JSONResponse(
            {
                "ok": False,
                "error_code": "DISK_SPACE_LOW",
                "free_gb": exc.free_gb,
                "required_gb": exc.required_gb,
                "error": str(exc),
            },
            status_code=507,
        )
    if isinstance(exc, (ImageHealthError, ModelCapabilityError, ValueError)):
        return JSONResponse({"ok": False, "error_code": type(exc).__name__.upper(), "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": False, "error_code": "V3_ERROR", "error": str(exc)}, status_code=400)


def ok_data(data: Any = None, **kwargs: Any) -> JSONResponse:
    if isinstance(data, dict):
        payload = {"ok": True, "data": data, **data, **kwargs}
    elif isinstance(data, list):
        payload = {"ok": True, "data": data, "items": data, **kwargs}
    elif data is None:
        payload = {"ok": True, "data": kwargs, **kwargs}
    else:
        payload = {"ok": True, "data": data, **kwargs}
    return JSONResponse(payload)


def err_data(msg: str, status_code: int = 400, **kwargs: Any) -> JSONResponse:
    payload = {"ok": False, "error": msg, **kwargs}
    return JSONResponse(payload, status_code=status_code)
