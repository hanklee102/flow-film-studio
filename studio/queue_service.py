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
    ) -> None:
        self.db = db
        self.film_service = film_service
        self.series_service = series_service
        self.hub = hub or default_hub

        self._task: asyncio.Task[None] | None = None
        self._paused: bool = False
        self._state: str = "idle"
        self._current_item_id: int | None = None
        self._stop_requested: bool = False

    def status(self) -> dict[str, Any]:
        running = bool(self._task is not None and not self._task.done())
        items = self.db.list_queue_items()
        counts = {
            "queued": sum(1 for x in items if x["status"] == "queued"),
            "running": sum(1 for x in items if x["status"] == "running"),
            "completed": sum(1 for x in items if x["status"] == "completed"),
            "error": sum(1 for x in items if x["status"] == "error"),
        }
        return {
            "ok": True,
            "running": running,
            "paused": self._paused,
            "state": self._state,
            "current_item_id": self._current_item_id,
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
    ) -> dict[str, Any]:
        ptype = "series" if str(project_type).strip().lower() == "series" else "film"
        pid = int(project_id)
        if ptype == "film" and self.db.get_film(pid) is None:
            raise KeyError(f"Không tìm thấy phim #{pid}")
        if ptype == "series" and self.db.get_series(pid) is None:
            raise KeyError(f"Không tìm thấy phim bộ #{pid}")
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
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await asyncio.wait_for(self._task, timeout=3.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        self._task = None
        self._current_item_id = None
        self._state = "idle"

    async def _worker_loop(self) -> None:
        try:
            while not self._paused and not self._stop_requested:
                items = [x for x in self.db.list_queue_items() if x["status"] == "queued"]
                if not items:
                    self._state = "paused" if self._paused else "idle"
                    self._current_item_id = None
                    self._publish()
                    break

                settings = self.db.get_settings()
                mode = str(settings.get("mode") or "mcp")
                health = await asyncio.to_thread(check_system_health, cfg.OUTPUT_DIR, mode)

                if health.get("disk_critical"):
                    self._state = "disk_critical"
                    self._paused = True
                    self.hub.log(
                        f"[DiskGuard] Ổ đĩa còn {health.get('free_gb', 0)} GB (< 0.5 GB) — đã tự động tạm dừng hàng chờ.",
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
                    await asyncio.sleep(5.0)
                    continue

                item = items[0]
                qid = int(item["id"])
                ptype = str(item.get("project_type") or "film")
                pid = int(item["project_id"])
                step = str(item.get("step") or "all")

                self._state = "running"
                self._current_item_id = qid
                self.db.update_queue_item(qid, status="running", error="")
                self._publish()

                try:
                    if ptype == "series":
                        res = await self.series_service.run_pipeline(pid, step=step)
                    else:
                        res = await self.film_service.run_pipeline(pid, step=step)

                    final_status = str((res or {}).get("status") or "").lower()
                    if final_status in ("completed", "done"):
                        self.db.update_queue_item(qid, status="completed", error="")
                    elif final_status == "stopped":
                        self.db.update_queue_item(qid, status="cancelled", error="Đã tạm dừng")
                    else:
                        err_msg = str((res or {}).get("error") or f"Trạng thái kết thúc: {final_status}")
                        self.db.update_queue_item(qid, status="error", error=err_msg)
                except asyncio.CancelledError:
                    self.db.update_queue_item(qid, status="queued", error="")
                    raise
                except Exception as exc:
                    self.hub.log(f"[StudioQueue] Lỗi mục #{qid} ({ptype} #{pid}): {exc}", level="error")
                    self.db.update_queue_item(qid, status="error", error=str(exc))
                finally:
                    self._current_item_id = None
                    self._publish()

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
