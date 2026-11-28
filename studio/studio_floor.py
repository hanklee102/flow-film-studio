"""Wave 6B — Live 4-Department / 14-Employee Studio Floor Telemetry & Artifact Scanner.

Strictly READ-ONLY on `output/*` and `audit/*`. Persists transient employee heartbeats in
`data/studio_floor_state.json`, scans project artifacts + `department_handoff.json` +
`batch_checkpoint.json` + `rework_tickets.json`, and pushes live updates through `EventHub`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Mapping

from . import config as cfg
from .dept_handoff import (
    DEPARTMENT_SPECS,
    EMPLOYEE_ROSTER,
    LEGACY_EMPLOYEE_ALIASES,
    get_employee_spec,
    load_batch_checkpoint,
    load_handoff_manifest,
    load_rework_tickets,
    resolve_employee_id,
)
from .events import EventHub, hub as default_hub

__all__ = [
    "VALID_EMPLOYEE_STATES",
    "ALLOWED_PURE_GEMINI_MODELS",
    "sanitize_project_slug",
    "list_studio_projects",
    "report_employee_status",
    "set_employee_model_override",
    "clear_employee_heartbeats",
    "build_studio_floor_snapshot",
]

VALID_EMPLOYEE_STATES: frozenset[str] = frozenset({"working", "idle", "sleeping", "done", "blocked"})
ALLOWED_PURE_GEMINI_MODELS: dict[str, str] = {
    "gemini-4-neon-xhigh": "Neon XHigh",
    "gemini-4-neon-high": "Neon High",
    "gemini-4-hydrogen-xhigh": "Hydrogen XHigh",
    "gemini-4-hydrogen-high": "Hydrogen High",
    "gemini-4-carbon-high": "Carbon High",
    "gemini-4-argon-high": "Argon High",
    "gemini-3.8-flash-high": "3.8 Flash",
    "gemini-3.8-flash-medium": "3.8 Flash Med",
    "browser": "Browser / MCP",
}
STATE_FILENAME = "studio_floor_state.json"
_STATE_LOCK = threading.Lock()
_SAFE_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _state_file_path() -> Path:
    return Path(cfg.DATA_DIR) / STATE_FILENAME


def sanitize_project_slug(raw: str | None) -> str:
    """Validate a single-segment project directory slug safely (blocks traversal)."""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return ""
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or not _SAFE_SLUG_RE.match(cleaned):
        raise ValueError(f"Invalid project slug: {raw!r}")
    return cleaned


def _load_heartbeat_store() -> dict[str, Any]:
    p = _state_file_path()
    if not p.is_file():
        return {"schema_version": "1.0.0", "heartbeats": {}, "updated_at": None}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("heartbeats", {})
            data.setdefault("model_overrides", {})
            return data
    except Exception:
        pass
    return {"schema_version": "1.0.0", "heartbeats": {}, "model_overrides": {}, "updated_at": None}


def _save_heartbeat_store(store: Mapping[str, Any]) -> Path:
    p = _state_file_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(store, indent=2, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(prefix=".studio_floor_", suffix=".tmp", dir=str(p.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
        os.replace(str(tmp_path), str(p))
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return p


def _is_film_project_dir(d: Path) -> bool:
    """Detect whether an output subdirectory is a cinema film project."""
    markers = (
        "production_contract.json",
        "cinematography_plan.json",
        "cinematography_plan_v4.json",
        "department_handoff.json",
        "05_master",
        "03_raw_clips",
        "00_previz",
        "00_references",
        "01_storyboard",
    )
    return any((d / m).exists() for m in markers)


def list_studio_projects() -> list[dict[str, Any]]:
    """List projects under `cfg.OUTPUT_DIR` with cinema film projects prioritized first."""
    out_dir = Path(cfg.OUTPUT_DIR)
    if not out_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for child in out_dir.iterdir():
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        is_film = _is_film_project_dir(child)
        has_master = any((child / "05_master").glob("*_MASTER*.mp4")) if (child / "05_master").is_dir() else False
        has_contract = (child / "production_contract.json").is_file()
        try:
            mtime = float(child.stat().st_mtime)
        except OSError:
            mtime = 0.0
        entries.append(
            {
                "id": child.name,
                "is_film": is_film,
                "has_contract": has_contract,
                "has_master": has_master,
                "updated_ts": mtime,
            }
        )
    entries.sort(key=lambda x: (not x["is_film"], not x["has_contract"], -x["updated_ts"], x["id"]))
    return entries


def report_employee_status(
    employee_id: str,
    state: str,
    *,
    task: str = "",
    project_id: str = "",
    ttl_sec: float = 300.0,
    source: str = "heartbeat",
    hub: EventHub | None = None,
) -> dict[str, Any]:
    """Push a real-time employee status heartbeat and broadcast via SSE EventHub."""
    spec = get_employee_spec(employee_id)
    norm_state = str(state or "").strip().lower()
    if norm_state not in VALID_EMPLOYEE_STATES:
        raise ValueError(f"Invalid employee state {state!r}; expected one of {sorted(VALID_EMPLOYEE_STATES)}.")
    slug = sanitize_project_slug(project_id) if project_id else ""
    now_ts = time.time()
    ttl = max(5.0, min(86400.0, float(ttl_sec)))

    entry = {
        "employee_id": spec["id"],
        "state": norm_state,
        "task": str(task or "").strip() or spec["default_task"],
        "project_id": slug,
        "source": str(source or "heartbeat"),
        "updated_at": _utc_now(),
        "updated_ts": now_ts,
        "expires_ts": now_ts + ttl,
    }
    with _STATE_LOCK:
        store = _load_heartbeat_store()
        hbs = store.setdefault("heartbeats", {})
        for legacy_id, canon_id in LEGACY_EMPLOYEE_ALIASES.items():
            if canon_id == spec["id"] and legacy_id in hbs:
                hbs.pop(legacy_id, None)
        hbs[spec["id"]] = entry
        store["updated_at"] = entry["updated_at"]
        _save_heartbeat_store(store)

    event_hub = hub if hub is not None else default_hub
    try:
        event_hub.publish(
            "studio_floor_update",
            {
                "employee_id": spec["id"],
                "state": norm_state,
                "task": entry["task"],
                "project_id": slug,
                "updated_at": entry["updated_at"],
            },
        )
    except Exception:
        pass
    return entry


def set_employee_model_override(
    employee_id: str,
    model_id: str,
    *,
    hub: EventHub | None = None,
) -> dict[str, Any]:
    """Persist a Pure-Gemini model override for an employee (strictly blocks Claude/GPT)."""
    spec = get_employee_spec(employee_id)
    chosen = str(model_id or "").strip()
    low = chosen.lower()
    if "claude" in low or "gpt" in low or chosen not in ALLOWED_PURE_GEMINI_MODELS:
        raise ValueError(
            f"PURE_GEMINI_POLICY_BLOCKED: model {model_id!r} is not allowed. "
            f"Choose one of: {sorted(ALLOWED_PURE_GEMINI_MODELS.keys())}."
        )

    entry = {
        "employee_id": spec["id"],
        "model": chosen,
        "model_short": ALLOWED_PURE_GEMINI_MODELS[chosen],
        "updated_at": _utc_now(),
    }
    with _STATE_LOCK:
        store = _load_heartbeat_store()
        ovs = store.setdefault("model_overrides", {})
        for legacy_id, canon_id in LEGACY_EMPLOYEE_ALIASES.items():
            if canon_id == spec["id"] and legacy_id in ovs:
                ovs.pop(legacy_id, None)
        ovs[spec["id"]] = entry
        store["updated_at"] = entry["updated_at"]
        _save_heartbeat_store(store)

    event_hub = hub if hub is not None else default_hub
    try:
        event_hub.publish("studio_floor_update", {"model_changed": entry})
    except Exception:
        pass
    return entry


def clear_employee_heartbeats(
    project_id: str | None = None,
    *,
    hub: EventHub | None = None,
) -> dict[str, Any]:
    """Clear stored heartbeats (all or scoped to a single project)."""
    slug = sanitize_project_slug(project_id) if project_id else ""
    with _STATE_LOCK:
        store = _load_heartbeat_store()
        hbs = dict(store.get("heartbeats") or {})
        if slug:
            hbs = {k: v for k, v in hbs.items() if str(v.get("project_id", "")) != slug}
        else:
            hbs = {}
        store["heartbeats"] = hbs
        store["updated_at"] = _utc_now()
        _save_heartbeat_store(store)

    event_hub = hub if hub is not None else default_hub
    try:
        event_hub.publish("studio_floor_update", {"cleared": True, "project_id": slug})
    except Exception:
        pass
    return {"cleared": True, "project_id": slug, "remaining": len(hbs)}


def _probe_employee_artifacts(project_dir: Path, patterns: list[str], now_ts: float) -> dict[str, Any]:
    """Read-only scan of a project directory for an employee's deliverable files."""
    if not project_dir.is_dir():
        return {"count": 0, "latest_file": "", "latest_age_sec": None, "sample_files": []}

    matched: list[tuple[float, str]] = []
    seen: set[str] = set()
    for pat in patterns:
        norm = str(pat or "").replace("\\", "/").strip()
        if not norm:
            continue
        try:
            for p in project_dir.glob(norm):
                if not p.is_file():
                    continue
                try:
                    rel = p.relative_to(project_dir).as_posix()
                except ValueError:
                    rel = p.name
                if rel in seen:
                    continue
                seen.add(rel)
                try:
                    mt = float(p.stat().st_mtime)
                except OSError:
                    mt = 0.0
                matched.append((mt, rel))
        except Exception:
            continue

    matched.sort(key=lambda x: -x[0])
    latest_age = max(0.0, now_ts - matched[0][0]) if matched else None
    return {
        "count": len(matched),
        "latest_file": matched[0][1] if matched else "",
        "latest_age_sec": round(latest_age, 1) if latest_age is not None else None,
        "sample_files": [rel for _, rel in matched[:5]],
    }


def _infer_ep_gates(project_dir: Path, handoff_manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Combine explicit EP gates from `department_handoff.json` with read-only artifact clues."""
    raw_gates = dict(handoff_manifest.get("ep_gates") or {})
    out: dict[str, Any] = {}
    for gname, label in (
        ("concept_approved", "1. Duyệt Concept & Kịch bản"),
        ("storyboard_approved", "2. Duyệt Ref & Storyboard"),
        ("release_approved", "3. Duyệt Master Phát hành"),
    ):
        g = dict(raw_gates.get(gname) or {})
        explicit = bool(g.get("approved"))
        inferred_ready = False
        if not explicit and project_dir.is_dir():
            if gname == "concept_approved":
                inferred_ready = (project_dir / "production_contract.json").is_file()
            elif gname == "storyboard_approved":
                sb = project_dir / "01_storyboard"
                sb_frames = sb / "frames"
                inferred_ready = sb.is_dir() and (
                    any(sb.glob("*.png")) or (sb_frames.is_dir() and any(sb_frames.glob("*.png")))
                )
            elif gname == "release_approved":
                rel_file = project_dir / "06_qa_reports" / "release_decision.json"
                if rel_file.is_file():
                    try:
                        rd = json.loads(rel_file.read_text(encoding="utf-8"))
                        inferred_ready = str(rd.get("release_status", "")).upper() == "RELEASE_APPROVED"
                    except Exception:
                        inferred_ready = False
        out[gname] = {
            "label": label,
            "approved": explicit,
            "inferred_ready": inferred_ready,
            "approved_by": g.get("approved_by"),
            "approved_at": g.get("approved_at"),
        }
    return out


def build_studio_floor_snapshot(
    project_id: str | None = None,
    *,
    active_window_sec: float = 90.0,
) -> dict[str, Any]:
    """Assemble the complete live state snapshot for the 4-Room / 14-Employee Studio Floor UI."""
    projects = list_studio_projects()
    chosen_slug = ""
    if project_id:
        chosen_slug = sanitize_project_slug(project_id)
    elif projects:
        chosen_slug = projects[0]["id"]

    project_dir = (Path(cfg.OUTPUT_DIR) / chosen_slug) if chosen_slug else Path(cfg.OUTPUT_DIR) / "__none__"
    now_ts = time.time()

    with _STATE_LOCK:
        store = _load_heartbeat_store()
    raw_heartbeats: dict[str, Any] = dict(store.get("heartbeats") or {})
    heartbeats: dict[str, Any] = {}
    for raw_k, val in raw_heartbeats.items():
        clean_k = str(raw_k or "").strip()
        canon_k = resolve_employee_id(clean_k)
        if canon_k not in heartbeats or clean_k == canon_k:
            if isinstance(val, Mapping):
                merged = dict(val)
                merged["employee_id"] = canon_k
                heartbeats[canon_k] = merged
            else:
                heartbeats[canon_k] = val

    raw_overrides: dict[str, Any] = dict(store.get("model_overrides") or {})
    model_overrides: dict[str, Any] = {}
    for raw_k, val in raw_overrides.items():
        clean_k = str(raw_k or "").strip()
        canon_k = resolve_employee_id(clean_k)
        if canon_k not in model_overrides or clean_k == canon_k:
            if isinstance(val, Mapping):
                merged = dict(val)
                merged["employee_id"] = canon_k
                model_overrides[canon_k] = merged
            else:
                model_overrides[canon_k] = val

    handoff_manifest = load_handoff_manifest(project_dir) if project_dir.is_dir() else load_handoff_manifest(project_dir)
    batch_ckpt = load_batch_checkpoint(project_dir) if project_dir.is_dir() else load_batch_checkpoint(project_dir)
    rework_tickets = load_rework_tickets(project_dir) if project_dir.is_dir() else []
    open_reworks = [t for t in rework_tickets if str(t.get("status", "")).upper() in ("OPEN", "ESCALATED_TO_EP")]

    rework_by_emp: dict[str, list[dict[str, Any]]] = {}
    for tk in open_reworks:
        canon_target = resolve_employee_id(str(tk.get("target_employee", "")))
        rework_by_emp.setdefault(canon_target, []).append(tk)

    employees_out: list[dict[str, Any]] = []
    counts = {"working": 0, "idle": 0, "sleeping": 0, "done": 0, "blocked": 0}

    for spec in EMPLOYEE_ROSTER:
        emp_id = spec["id"]
        probe = _probe_employee_artifacts(project_dir, list(spec.get("artifact_probes") or []), now_ts)
        emp_reworks = rework_by_emp.get(emp_id, [])

        # Priority 1: Active non-expired heartbeat
        hb = heartbeats.get(emp_id)
        hb_valid = (
            isinstance(hb, Mapping)
            and float(hb.get("expires_ts", 0.0)) > now_ts
            and (not hb.get("project_id") or not chosen_slug or hb.get("project_id") == chosen_slug)
        )

        done_flag = probe["count"] > 0
        if hb_valid:
            state = str(hb.get("state", "idle"))
            task_note = str(hb.get("task", "") or spec["default_task"])
            signal_source = str(hb.get("source", "heartbeat"))
            if state == "done":
                done_flag = True
        elif emp_reworks:
            state = "blocked"
            first_tk = emp_reworks[0]
            task_note = (
                f"Phiếu trả bài {first_tk.get('ticket_id')}: {first_tk.get('defect_code')} "
                f"(vòng {first_tk.get('round_number')}/{first_tk.get('max_rounds')})"
            )
            signal_source = "rework_ticket"
        elif probe["latest_age_sec"] is not None and probe["latest_age_sec"] <= float(active_window_sec):
            state = "working"
            task_note = f"Đang ghi tệp {probe['latest_file']} ({int(probe['latest_age_sec'])}s trước)"
            signal_source = "artifact_mtime"
        elif probe["count"] > 0:
            state = "idle"
            task_note = f"Đã bàn giao {probe['count']} tệp ({probe['latest_file']}) — đang nghỉ giải lao"
            signal_source = "artifact_done"
        else:
            state = "sleeping"
            task_note = "Đang nghỉ chờ lệnh bàn giao (0 token / 0 credit)"
            signal_source = "idle_default"

        counts[state] = counts.get(state, 0) + 1
        ov = model_overrides.get(emp_id) if isinstance(model_overrides.get(emp_id), Mapping) else None
        eff_model = str(ov.get("model")) if ov and ov.get("model") in ALLOWED_PURE_GEMINI_MODELS else spec["model"]
        eff_model_short = ALLOWED_PURE_GEMINI_MODELS.get(eff_model, spec["model_short"])
        employees_out.append(
            {
                "id": emp_id,
                "code": spec["code"],
                "short": spec["short"],
                "role": spec["role"],
                "room": spec["room"],
                "wave": spec["wave"],
                "model": eff_model,
                "model_short": eff_model_short,
                "default_model": spec["model"],
                "shirt": spec["shirt"],
                "hair": spec["hair"],
                "skin": spec["skin"],
                "acc": spec["acc"],
                "desk_type": spec["desk_type"],
                "skills": list(spec.get("skills") or []),
                "tools_and_mcp": list(spec.get("tools_and_mcp") or []),
                "role_references": list(spec.get("role_references") or []),
                "state": state,
                "done_flag": done_flag,
                "task": task_note,
                "default_task": spec["default_task"],
                "signal_source": signal_source,
                "artifacts": probe,
                "open_reworks": emp_reworks,
            }
        )

    shots_map = batch_ckpt.get("shots") or {}
    verified_shots = sum(1 for v in shots_map.values() if str(v.get("status")) == "verified_md5")

    return {
        "schema_version": "1.0.0",
        "generated_at": _utc_now(),
        "project_id": chosen_slug,
        "project_exists": project_dir.is_dir(),
        "projects": projects[:30],
        "departments": [dict(d) for d in DEPARTMENT_SPECS],
        "allowed_models": dict(ALLOWED_PURE_GEMINI_MODELS),
        "employees": employees_out,
        "counts": counts,
        "ep_gates": _infer_ep_gates(project_dir, handoff_manifest),
        "handoffs": {
            dept_id: {
                "signed": dept_id in (handoff_manifest.get("handoffs") or {}),
                "signed_at": (handoff_manifest.get("handoffs") or {}).get(dept_id, {}).get("signed_at"),
                "signed_by": (handoff_manifest.get("handoffs") or {}).get(dept_id, {}).get("signed_by"),
                "file_count": len((handoff_manifest.get("handoffs") or {}).get(dept_id, {}).get("files") or []),
            }
            for dept_id in ("d1", "d2", "d3", "d4")
        },
        "batch_checkpoint": {
            "provider": batch_ckpt.get("provider", "muse"),
            "credits_spent": int(batch_ckpt.get("credits_spent", 0)),
            "max_credits_budget": int(batch_ckpt.get("max_credits_budget", 100)),
            "verified_shots": verified_shots,
            "total_shots": len(shots_map),
        },
        "open_rework_tickets": open_reworks,
    }
