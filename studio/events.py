"""Thread-safe and asyncio-friendly pub/sub EventHub for SSE and live logging."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import itertools
import threading
import time
from typing import Any, AsyncIterator


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class _EventSubscription:
    """Async iterator for EventHub that registers its queue immediately upon creation."""

    def __init__(
        self,
        hub_ref: EventHub,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue[dict[str, Any]],
    ) -> None:
        self._hub = hub_ref
        self._sub = (loop, queue)
        self._queue = queue
        self._closed = False

    def __aiter__(self) -> _EventSubscription:
        return self

    async def __anext__(self) -> dict[str, Any]:
        if self._closed:
            raise StopAsyncIteration
        try:
            return await self._queue.get()
        except asyncio.CancelledError:
            await self.aclose()
            raise

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            self._hub._unsubscribe(self._sub)

    def __del__(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._hub._unsubscribe(self._sub)
            except Exception:
                pass


class EventHub:
    """Broadcasts studio pipeline events and structured logs to SSE subscribers."""

    def __init__(self, max_logs: int = 500) -> None:
        self._lock = threading.Lock()
        self._logs: deque[dict[str, Any]] = deque(maxlen=max_logs)
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = set()
        self._seq = itertools.count(1)

    def _unsubscribe(
        self,
        sub: tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]],
    ) -> None:
        with self._lock:
            self._subscribers.discard(sub)

    def publish(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        """Publish an event to all active async SSE subscribers (thread-safe)."""
        data = dict(payload) if payload else {}
        event: dict[str, Any] = {
            "id": next(self._seq),
            "type": str(event_type),
            "payload": data,
            "ts": _utc_iso(),
            "timestamp": time.time(),
        }
        with self._lock:
            subs = list(self._subscribers)

        for loop, queue in subs:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(self._enqueue_nowait, queue, event)
            except RuntimeError:
                pass

    @staticmethod
    def _enqueue_nowait(queue: asyncio.Queue[dict[str, Any]], event: dict[str, Any]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            pass

    def log(self, message: str, level: str = "info", **extra: Any) -> None:
        """Record a log entry and broadcast it as a 'log' event."""
        entry: dict[str, Any] = {
            "id": next(self._seq),
            "ts": _utc_iso(),
            "timestamp": time.time(),
            "level": str(level).lower(),
            "message": str(message),
        }
        if extra:
            entry.update(extra)

        with self._lock:
            self._logs.append(entry)

        self.publish("log", entry)

    def recent_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return the most recent log entries in chronological order."""
        safe_limit = max(1, int(limit))
        with self._lock:
            items = list(self._logs)
        return items[-safe_limit:]

    def clear_logs(self) -> None:
        """Clear all buffered log entries thread-safely and broadcast reset."""
        with self._lock:
            self._logs.clear()
        self.publish("logs_cleared", {})

    def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        """Subscribe to live events as an async iterator suitable for SSE."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        sub = (loop, queue)
        with self._lock:
            self._subscribers.add(sub)
        return _EventSubscription(self, loop, queue)


hub = EventHub()
