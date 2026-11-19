"""Overnight StudioQueue, NetWatch connectivity probe & DiskGuard health service."""

from __future__ import annotations

import asyncio
import ctypes
from datetime import datetime, timezone
import inspect
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import time
from typing import Any

from . import config as cfg
from .db import DB
from .events import EventHub, hub as default_hub

_TEMP_PREFIXES: tuple[str, ...] = ("flow_assemble_", "flow_recap_", "flow_mock_clip_")

_NETWORK_ERROR_MARKERS: tuple[str, ...] = (
    "network",
    "offline",
    "connectionerror",
    "connection aborted",
    "connection reset",
    "connection refused",
    "timed out",
    "timeout",
    "name or service not known",
    "temporary failure in name resolution",
    "getaddrinfo failed",
    "nodename nor servname",
    "unreachable",
    "remote end closed",
    "mất kết nối",
)


class DiskSpaceError(RuntimeError):
    """Raised when available disk space is below the safe preflight threshold."""

    def __init__(self, message: str, *, free_gb: float = 0.0, required_gb: float = 0.5) -> None:
        super().__init__(message)
        self.free_gb = float(free_gb)
        self.required_gb = float(required_gb)


def _is_network_error(exc: BaseException | str | None) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError, socket.timeout, socket.gaierror)):
        return True
    txt = str(exc or "").strip().lower()
    return any(marker in txt for marker in _NETWORK_ERROR_MARKERS)


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _probe_ram_available_gb() -> float | None:
    """Return available physical RAM in GiB (cross-platform best-effort)."""
    if sys.platform == "win32":
        try:
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
                return round(stat.ullAvailPhys / (1024 ** 3), 2)
        except Exception:
            return None

    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemAvailable:"):
                    kb = float(line.split()[1])
                    return round(kb / (1024 * 1024), 2)
        except Exception:
            return None
    return None


def _probe_network_online(mode: str = "mcp") -> bool:
    """Return True immediately in mock mode; otherwise run a quick TCP connectivity probe."""
    if str(mode or "").strip().lower() == "mock":
        return True
    for host, port in (("8.8.8.8", 53), ("labs.google", 443)):
        try:
            with socket.create_connection((host, port), timeout=1.2):
                return True
        except OSError:
            continue
    return False


def check_system_health(output_dir: Path | None = None, mode: str = "mcp") -> dict[str, Any]:
    """Inspect free disk space, available RAM, and Internet reachability."""
    raw_target = Path(output_dir or cfg.OUTPUT_DIR).resolve()
    probe_dir = raw_target
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent

    try:
        usage = shutil.disk_usage(probe_dir)
        free_gb = round(usage.free / (1024 ** 3), 2)
        total_gb = round(usage.total / (1024 ** 3), 2)
    except OSError:
        free_gb = 0.0
        total_gb = 0.0

    ram_avail_gb = _probe_ram_available_gb()
    network_online = _probe_network_online(mode=mode)

    return {
        "ok": True,
        "output_dir": str(raw_target),
        "free_gb": free_gb,
        "total_gb": total_gb,
        "disk_warning": free_gb < 3.0,
        "disk_critical": free_gb < 0.5,
        "ram_available_gb": ram_avail_gb,
        "network_online": network_online,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _dir_size_bytes(root: Path) -> int:
    total = 0
    try:
        for item in root.rglob("*"):
            if item.is_file():
                try:
                    total += int(item.stat().st_size)
                except OSError:
                    pass
    except OSError:
        pass
    return total


def clean_temp_cache(min_age_sec: float = 900.0) -> dict[str, Any]:
    """Delete stale temporary FFmpeg/recap/mock directories safely."""
    temp_root = Path(tempfile.gettempdir())
    now = time.time()
    removed_count = 0
    freed_bytes = 0

    try:
        entries = list(temp_root.iterdir())
    except OSError:
        entries = []

    for entry in entries:
        if not entry.is_dir():
            continue
        if not entry.name.startswith(_TEMP_PREFIXES):
            continue
        try:
            st = entry.stat()
            if float(min_age_sec) > 0.0 and (now - st.st_mtime) < float(min_age_sec):
                continue
            size_est = _dir_size_bytes(entry)
            shutil.rmtree(entry)
            removed_count += 1
            freed_bytes += size_est
        except OSError:
            continue

    return {
        "ok": True,
        "removed_count": removed_count,
        "freed_bytes": freed_bytes,
    }


class StudioQueueService:
    """Persistent FIFO/priority overnight production queue with NetWatch & DiskGuard."""

    def __init__(
        self,
        db: DB,
        film_service: Any,
        series_service: Any,
        hub: EventHub | None = None,
        *,
        min_free_gb: float = 0.5,
        network_poll_interval_sec: float = 5.0,
    ) -> None:
        self.db = db
        self.film_service = film_service
        self.series_service = series_service
        self.hub = hub or default_hub
        self.min_free_gb = max(0.0, float(min_free_gb))
        self.network_poll_interval_sec = max(0.05, float(network_poll_interval_sec))

        self._task: asyncio.Task[None] | None = None
        self._paused: bool = False
        self._state: str = "idle"
        self._current_item_id: int | None = None
        self._stop_requested: bool = False
        self._cancelled_item_ids: set[int] = set()
        self._last_recovery: dict[str, Any] | None = None

    def preflight_disk_space(
        self,
        min_free_gb: float | None = None,
        *,
        output_dir: Path | None = None,
    ) -> dict[str, Any]:
        """Verify free disk space before enqueuing or executing jobs."""
        required_gb = self.min_free_gb if min_free_gb is None else max(0.0, float(min_free_gb))
        health = check_system_health(output_dir or cfg.OUTPUT_DIR, mode="mock")
        free_gb = float(health.get("free_gb") or 0.0)
        is_critical = (required_gb > 0.0 and free_gb < required_gb) or (
            min_free_gb is None and bool(health.get("disk_critical"))
        )
        if is_critical:
            raise DiskSpaceError(
                f"Ổ đĩa chỉ còn {free_gb:.2f} GB (< ngưỡng tối thiểu {required_gb:.2f} GB).",
                free_gb=free_gb,
                required_gb=required_gb,
            )
        return health

    def recover_orphaned_jobs(self) -> dict[str, Any]:
        """Startup crash-recovery: safely reset dangling running/in-progress jobs and clean temp render files."""
        stale_base = int(self.db.reset_stale_runs())
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")

        gen_jobs_reset = 0
        attempts_failed = 0
        for job in self.db.list_generation_jobs(status="IN_PROGRESS"):
            jid = int(job["id"])
            for att in self.db.list_generation_attempts(jid):
                if str(att.get("status") or "").upper() == "IN_PROGRESS":
                    self.db.update_generation_attempt(
                        int(att["id"]),
                        status="FAILED",
                        error_code="CRASH_INTERRUPTED",
                        error_message="Interrupted by unexpected shutdown / restart.",
                        finished_at=now,
                    )
                    attempts_failed += 1
            self.db.update_generation_job(
                jid,
                status="NOT_STARTED",
                error_code="CRASH_INTERRUPTED",
                error_message="Reset after startup crash recovery; ready to resume.",
            )
            gen_jobs_reset += 1

        render_jobs_failed = 0
        stages_recovered = 0
        cleaned_tmp = 0
        for film in self.db.list_films(include_episodes=True):
            fid = int(film["id"])
            for rj in self.db.list_render_jobs(fid):
                st = str(rj.get("status") or "").upper()
                if st in ("IN_PROGRESS", "RUNNING", "PENDING"):
                    out_p = str(rj.get("output_path") or "")
                    if out_p:
                        tmp_candidate = Path(out_p).with_suffix(".tmp.mp4")
                        if tmp_candidate.is_file():
                            try:
                                tmp_candidate.unlink()
                                cleaned_tmp += 1
                            except OSError:
                                pass
                    self.db.update_render_job(
                        int(rj["id"]),
                        status="FAILED",
                        error_message="Render interrupted by process shutdown / crash recovery.",
                        finished_at=now,
                    )
                    render_jobs_failed += 1

            for st_row in self.db.list_stage_states(fid, auto_init=False):
                if str(st_row.get("status") or "").upper() == "IN_PROGRESS":
                    try:
                        self.db.transition_stage_state(
                            fid,
                            str(st_row["stage_name"]),
                            "BLOCKED",
                            actor="system",
                            reason="Startup crash recovery reset dangling IN_PROGRESS stage.",
                            blocked_reason="crash_recovery",
                        )
                        stages_recovered += 1
                    except Exception:
                        pass

        out_root = Path(cfg.OUTPUT_DIR)
        if out_root.exists():
            try:
                for tmp_file in out_root.rglob("*.tmp.mp4"):
                    if tmp_file.is_file():
                        try:
                            tmp_file.unlink()
                            cleaned_tmp += 1
                        except OSError:
                            pass
            except OSError:
                pass

        summary = {
            "ok": True,
            "recovered_at": now,
            "stale_runs_reset": stale_base,
            "generation_jobs_reset": gen_jobs_reset,
            "generation_attempts_failed": attempts_failed,
            "render_jobs_failed": render_jobs_failed,
            "stage_states_recovered": stages_recovered,
            "orphan_temp_files_cleaned": cleaned_tmp,
        }
        self._last_recovery = summary
        total = stale_base + gen_jobs_reset + render_jobs_failed + stages_recovered
        if total > 0 or cleaned_tmp > 0:
            self.hub.log(
                f"[CrashRecovery] Đã khôi phục an toàn {total} tác vụ dở dang và dọn {cleaned_tmp} file render tạm.",
                level="warning",
            )
            self.hub.publish("recovery_completed", summary)
        return summary

    def status(self) -> dict[str, Any]:
        running = bool(self._task is not None and not self._task.done())
        items = self.db.list_queue_items()
        counts = {
            "queued": sum(1 for x in items if x["status"] == "queued"),
            "running": sum(1 for x in items if x["status"] == "running"),
            "waiting_network": sum(1 for x in items if x["status"] == "waiting_network"),
            "completed": sum(1 for x in items if x["status"] == "completed"),
            "cancelled": sum(1 for x in items if x["status"] == "cancelled"),
            "error": sum(1 for x in items if x["status"] == "error"),
        }
        return {
            "ok": True,
            "running": running,
            "paused": self._paused,
            "state": self._state,
            "current_item_id": self._current_item_id,
            "min_free_gb": self.min_free_gb,
            "last_recovery": self._last_recovery,
            "counts": counts,
            "items": items,
        }

    def _publish(self) -> None:
        self.hub.publish("queue_updated", self.status())

    def enqueue_project(
        self,
        project_type: str,
        project_id: int,
        step: str = "all",
        priority: int = 0,
        *,
        check_disk: bool = True,
    ) -> dict[str, Any]:
        ptype = "series" if str(project_type).strip().lower() == "series" else "film"
        pid = int(project_id)
        if ptype == "film" and self.db.get_film(pid) is None:
            raise KeyError(f"Không tìm thấy phim #{pid}")
        if ptype == "series" and self.db.get_series(pid) is None:
            raise KeyError(f"Không tìm thấy phim bộ #{pid}")
        if check_disk:
            self.preflight_disk_space()
        item = self.db.enqueue_item(ptype, pid, step=step, priority=priority)
        self.hub.log(f"[StudioQueue] Đã thêm {ptype} #{pid} vào hàng chờ ({step}).", level="info")
        self._publish()
        return item

    async def enqueue_bulk_films(
        self,
        ideas: list[str] | str,
        common_settings: dict[str, Any] | None = None,
        auto_start: bool = False,
    ) -> dict[str, Any]:
        self.preflight_disk_space()
        if isinstance(ideas, str):
            raw_lines = [ln.strip() for ln in ideas.splitlines() if ln.strip()]
        elif isinstance(ideas, list):
            raw_lines = [str(x).strip() for x in ideas if str(x).strip()]
        else:
            raw_lines = []

        if not raw_lines:
            raise ValueError("Danh sách ý tưởng trống — hãy nhập ít nhất 1 dòng ý tưởng.")

        base_cfg = dict(common_settings or {})
        created_films: list[dict[str, Any]] = []
        queued_items: list[dict[str, Any]] = []

        for idx, line in enumerate(raw_lines, start=1):
            if "|" in line:
                part_name, part_idea = [p.strip() for p in line.split("|", 1)]
                title = part_name or part_idea[:56]
                idea_txt = part_idea or part_name
            else:
                idea_txt = line
                snippet = line[:54].strip(" .,-:;!?")
                title = f"{snippet}..." if len(line) > 54 else (snippet or f"Phim tự động #{idx}")

            payload = {**base_cfg, "name": title, "idea": idea_txt}
            film = await _maybe_await(self.film_service.create(payload))
            film_dict = dict(film)
            created_films.append(film_dict)
            q_item = self.db.enqueue_item("film", int(film_dict["id"]), step="all", priority=0)
            queued_items.append(q_item)

        self.hub.log(
            f"[StudioQueue] Đã nạp lô {len(created_films)} dự án phim vào hàng chờ tự động.",
            level="info",
        )
        if auto_start:
            await self.start()
        else:
            self._publish()

        return {
            "ok": True,
            "created_count": len(created_films),
            "films": created_films,
            "items": queued_items,
            "queue": self.status(),
        }

    async def start(self) -> dict[str, Any]:
        self.preflight_disk_space()
        self._paused = False
        self._stop_requested = False
        if self._task is None or self._task.done():
            self._state = "running"
            self._task = asyncio.create_task(self._worker_loop(), name="studio-queue-worker")
        self._publish()
        return self.status()

    async def pause(self) -> dict[str, Any]:
        self._paused = True
        if self._current_item_id is None:
            self._state = "paused"
        self.hub.log("[StudioQueue] Đã tạm dừng hàng chờ (tác vụ đang chạy sẽ hoàn tất an toàn).", level="info")
        self._publish()
        return self.status()

    async def stop(self) -> None:
        self._paused = True
        self._stop_requested = True
        active_qid = self._current_item_id
        if active_qid is not None:
            items = {int(x["id"]): x for x in self.db.list_queue_items()}
            active = items.get(int(active_qid))
            if active:
                pid = int(active["project_id"])
                ptype = str(active.get("project_type") or "film")
                try:
                    if ptype == "series" and hasattr(self.series_service, "stop_run"):
                        self.series_service.stop_run(pid)
                    elif hasattr(self.film_service, "stop_run"):
                        self.film_service.stop_run(pid)
                except Exception:
                    pass
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await asyncio.wait_for(self._task, timeout=3.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        self._task = None
        self._current_item_id = None
        self._state = "idle"
        self._publish()

    async def cancel_job(self, qid: int, reason: str = "Người dùng đã hủy tác vụ.") -> dict[str, Any]:
        """Cleanly cancel a queued or active job without deleting project history."""
        item_id = int(qid)
        items = {int(x["id"]): x for x in self.db.list_queue_items()}
        item = items.get(item_id)
        if item is None:
            raise KeyError(f"Không tìm thấy tác vụ hàng chờ #{item_id}")

        self._cancelled_item_ids.add(item_id)
        updated = self.db.update_queue_item(item_id, status="cancelled", error=str(reason or "Cancelled"))
        if self._current_item_id == item_id:
            ptype = str(item.get("project_type") or "film")
            pid = int(item["project_id"])
            try:
                if ptype == "series" and hasattr(self.series_service, "stop_run"):
                    self.series_service.stop_run(pid)
                elif hasattr(self.film_service, "stop_run"):
                    self.film_service.stop_run(pid)
            except Exception:
                pass
        self.hub.log(f"[StudioQueue] Đã hủy tác vụ #{item_id}: {reason}", level="warning")
        self._publish()
        return {"ok": True, "item": updated or item}

    async def resume_job(self, qid: int, *, auto_start: bool = False) -> dict[str, Any]:
        """Idempotently resume a cancelled, errored, or interrupted queue item."""
        item_id = int(qid)
        items = {int(x["id"]): x for x in self.db.list_queue_items()}
        item = items.get(item_id)
        if item is None:
            raise KeyError(f"Không tìm thấy tác vụ hàng chờ #{item_id}")

        cur_status = str(item.get("status") or "").lower()
        if cur_status == "completed":
            return {"ok": True, "already_completed": True, "item": item}

        self._cancelled_item_ids.discard(item_id)
        self.preflight_disk_space()
        updated = self.db.update_queue_item(item_id, status="queued", error="")
        self.hub.log(f"[StudioQueue] Đã đặt lại tác vụ #{item_id} để tiếp tục chạy.", level="info")
        if auto_start:
            await self.start()
        else:
            self._publish()
        return {"ok": True, "already_completed": False, "item": updated or item}

    async def _execute_queue_item(self, ptype: str, pid: int, step: str) -> Any:
        if ptype == "series":
            return await self.series_service.run_pipeline(pid, step=step)

        film = self.db.get_film(pid) or {}
        settings = dict(film.get("settings") or {})
        is_v3 = (
            step.startswith("v3:")
            or step in ("v3", "resume_v3")
            or str(settings.get("pipeline_version") or "").lower() == "v3"
        )
        if is_v3:
            if step in ("v3", "resume_v3", "all") and hasattr(self.film_service, "resume_film_v3"):
                return await _maybe_await(self.film_service.resume_film_v3(pid))
            stage_key = step.split(":", 1)[1] if step.startswith("v3:") else step
            if stage_key and stage_key != "all" and hasattr(self.film_service, "run_stage_v3"):
                return await _maybe_await(self.film_service.run_stage_v3(pid, stage_key))
            if hasattr(self.film_service, "run_pipeline_v3"):
                return await _maybe_await(self.film_service.run_pipeline_v3(pid))
        return await self.film_service.run_pipeline(pid, step=step)

    async def _worker_loop(self) -> None:
        try:
            while not self._paused and not self._stop_requested:
                items = [x for x in self.db.list_queue_items() if x["status"] in ("queued", "waiting_network")]
                if not items:
                    self._state = "paused" if self._paused else "idle"
                    self._current_item_id = None
                    self._publish()
                    break

                settings = self.db.get_settings()
                mode = str(settings.get("mode") or "mcp")
                health = await asyncio.to_thread(check_system_health, cfg.OUTPUT_DIR, mode)
                free_gb = float(health.get("free_gb") or 0.0)
                is_disk_crit = bool(health.get("disk_critical")) or (self.min_free_gb > 0.0 and free_gb < self.min_free_gb)

                if is_disk_crit:
                    self._state = "disk_critical"
                    self._paused = True
                    self.hub.log(
                        f"[DiskGuard] Ổ đĩa còn {free_gb} GB (< {self.min_free_gb} GB) — đã tự động tạm dừng hàng chờ.",
                        level="error",
                    )
                    self._publish()
                    break

                if not health.get("network_online"):
                    if self._state != "waiting_network":
                        self.hub.log(
                            "[NetWatch] Mất kết nối Internet — hàng chờ tạm đứng chờ (tự chạy tiếp khi có mạng).",
                            level="warning",
                        )
                    self._state = "waiting_network"
                    self._publish()
                    await asyncio.sleep(self.network_poll_interval_sec)
                    continue

                item = items[0]
                qid = int(item["id"])
                if qid in self._cancelled_item_ids:
                    self.db.update_queue_item(qid, status="cancelled", error="Người dùng đã hủy tác vụ.")
                    self._cancelled_item_ids.discard(qid)
                    continue

                ptype = str(item.get("project_type") or "film")
                pid = int(item["project_id"])
                step = str(item.get("step") or "all")

                self._state = "running"
                self._current_item_id = qid
                self.db.update_queue_item(qid, status="running", error="")
                self._publish()

                wait_for_network = False
                try:
                    res = await self._execute_queue_item(ptype, pid, step)
                    res_dict = dict(res or {}) if isinstance(res, dict) else {}
                    final_status = str(res_dict.get("status") or ("completed" if res_dict.get("ok") else "")).lower()

                    latest_rows = {int(x["id"]): x for x in self.db.list_queue_items()}
                    if qid in self._cancelled_item_ids or str((latest_rows.get(qid) or {}).get("status") or "").lower() == "cancelled":
                        self.db.update_queue_item(qid, status="cancelled", error="Người dùng đã hủy tác vụ.")
                        self._cancelled_item_ids.discard(qid)
                    elif final_status in ("completed", "done"):
                        self.db.update_queue_item(qid, status="completed", error="")
                    elif final_status == "stopped":
                        self.db.update_queue_item(qid, status="cancelled", error="Đã tạm dừng")
                    else:
                        err_msg = str(res_dict.get("error") or f"Trạng thái kết thúc: {final_status}")
                        net_health = await asyncio.to_thread(check_system_health, cfg.OUTPUT_DIR, mode)
                        if _is_network_error(err_msg) and not net_health.get("network_online"):
                            wait_for_network = True
                            self.db.update_queue_item(
                                qid,
                                status="waiting_network",
                                error=f"Mất mạng giữa chừng — chờ kết nối để chạy tiếp ({err_msg})",
                            )
                        else:
                            self.db.update_queue_item(qid, status="error", error=err_msg)
                except asyncio.CancelledError:
                    latest_rows = {int(x["id"]): x for x in self.db.list_queue_items()}
                    if qid in self._cancelled_item_ids or str((latest_rows.get(qid) or {}).get("status") or "").lower() == "cancelled":
                        self.db.update_queue_item(qid, status="cancelled", error="Người dùng đã hủy tác vụ.")
                        self._cancelled_item_ids.discard(qid)
                    else:
                        self.db.update_queue_item(qid, status="queued", error="")
                    raise
                except Exception as exc:
                    latest_rows = {int(x["id"]): x for x in self.db.list_queue_items()}
                    if qid in self._cancelled_item_ids or str((latest_rows.get(qid) or {}).get("status") or "").lower() == "cancelled":
                        self.db.update_queue_item(qid, status="cancelled", error="Người dùng đã hủy tác vụ.")
                        self._cancelled_item_ids.discard(qid)
                    else:
                        net_health = await asyncio.to_thread(check_system_health, cfg.OUTPUT_DIR, mode)
                        if _is_network_error(exc) and not net_health.get("network_online"):
                            wait_for_network = True
                            self.db.update_queue_item(
                                qid,
                                status="waiting_network",
                                error=f"Mất mạng giữa chừng — chờ kết nối để chạy tiếp ({exc})",
                            )
                        else:
                            self.hub.log(f"[StudioQueue] Lỗi mục #{qid} ({ptype} #{pid}): {exc}", level="error")
                            self.db.update_queue_item(qid, status="error", error=str(exc))
                finally:
                    self._current_item_id = None
                    self._publish()

                if wait_for_network and not self._paused and not self._stop_requested:
                    self._state = "waiting_network"
                    self.hub.log(
                        f"[NetWatch] Tác vụ #{qid} tạm dừng do mất mạng — sẽ tự chạy tiếp khi kết nối phục hồi.",
                        level="warning",
                    )
                    self._publish()
                    await asyncio.sleep(self.network_poll_interval_sec)
                    continue

                # Opportunistic background temp cleanup (> 15 min stale) between queue jobs
                try:
                    await asyncio.to_thread(clean_temp_cache, 900.0)
                except Exception:
                    pass
        except asyncio.CancelledError:
            self._current_item_id = None
            self._state = "paused"
            return
        finally:
            if self._paused and self._state == "running":
                self._state = "paused"
            elif not self._paused and self._state == "running":
                self._state = "idle"
            self._publish()
