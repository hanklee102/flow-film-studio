"""Proxy Manager for Google Flow accounts and multi-IP rotation."""

from __future__ import annotations

import socket
import threading
import time
from typing import Any

from .db import DB


class ProxyManager:
    """Manages proxy validation, latency probing, Chrome argument formatting, and healthy round-robin rotation."""

    def __init__(self, db: DB) -> None:
        self.db = db
        self._rr_index = -1
        self._lock = threading.Lock()

    def test_proxy(
        self,
        host: str,
        port: int,
        protocol: str = "http",
        timeout: float = 3.0,
    ) -> dict[str, Any]:
        """Test proxy host/port connectivity and calculate round-trip latency in milliseconds."""
        clean_host = str(host or "").strip()
        proto = str(protocol or "http").strip().lower()

        if "://" in clean_host:
            proto_prefix, clean_host = clean_host.split("://", 1)
            if proto_prefix:
                proto = proto_prefix.lower()

        if ":" in clean_host and not clean_host.startswith("["):
            parts = clean_host.split(":", 1)
            clean_host = parts[0]
            try:
                port = int(parts[1])
            except (ValueError, TypeError):
                pass

        try:
            port_num = int(port)
        except (ValueError, TypeError):
            return {
                "ok": False,
                "host": clean_host,
                "port": 0,
                "protocol": proto,
                "latency_ms": 0.0,
                "error": "Invalid port number",
            }

        start = time.perf_counter()
        try:
            with socket.create_connection((clean_host, port_num), timeout=max(0.2, float(timeout))):
                pass
            latency = round((time.perf_counter() - start) * 1000.0, 2)
            return {
                "ok": True,
                "host": clean_host,
                "port": port_num,
                "protocol": proto,
                "latency_ms": latency,
                "error": "",
            }
        except Exception as exc:
            latency = round((time.perf_counter() - start) * 1000.0, 2)
            return {
                "ok": False,
                "host": clean_host,
                "port": port_num,
                "protocol": proto,
                "latency_ms": latency,
                "error": str(exc),
            }

    def format_chrome_arg(self, proxy: dict[str, Any] | None) -> str:
        """Format proxy dict into Chrome command line argument (`--proxy-server=protocol://host:port`)."""
        if not proxy or not isinstance(proxy, dict):
            return ""

        host = str(proxy.get("host") or "").strip()
        if not host:
            return ""

        try:
            port = int(proxy.get("port") or 8080)
        except (ValueError, TypeError):
            port = 8080

        proto = str(proxy.get("protocol") or "http").strip().lower()
        if proto not in ("http", "https", "socks4", "socks5"):
            proto = "http"

        if "://" in host:
            host = host.split("://", 1)[1]
        if ":" in host and not host.startswith("["):
            host = host.split(":", 1)[0]

        return f"--proxy-server={proto}://{host}:{port}"

    def get_next_healthy_proxy(self) -> dict[str, Any] | None:
        """Return the next available healthy proxy using round-robin rotation."""
        proxies = self.db.list_proxies()
        if not proxies:
            return None

        # Filter strictly healthy proxies (active or idle, fail_count < 3)
        healthy = [
            p
            for p in proxies
            if str(p.get("status", "active")).lower() in ("active", "idle", "ok", "")
            and int(p.get("fail_count", 0)) < 3
        ]

        if not healthy:
            # Fallback to any proxy that is not explicitly disabled
            healthy = [
                p
                for p in proxies
                if str(p.get("status", "")).lower() != "disabled"
                and int(p.get("fail_count", 0)) < 5
            ]

        if not healthy:
            return None

        with self._lock:
            self._rr_index = (self._rr_index + 1) % len(healthy)
            return healthy[self._rr_index]

    def test_and_record(self, proxy_id: int, timeout: float = 3.0) -> dict[str, Any]:
        """Test a proxy by ID, record latency & status in database, and return results."""
        proxy = self.db.get_proxy(proxy_id)
        if not proxy:
            raise KeyError(f"Proxy {proxy_id} not found")

        res = self.test_proxy(
            host=str(proxy.get("host") or ""),
            port=int(proxy.get("port") or 8080),
            protocol=str(proxy.get("protocol") or "http"),
            timeout=timeout,
        )
        updated = self.db.log_proxy_result(
            proxy_id=proxy_id,
            success=bool(res["ok"]),
            latency_ms=float(res["latency_ms"]),
        )
        return {
            **res,
            "proxy": updated,
        }

    def test_all_proxies(self, timeout: float = 3.0) -> list[dict[str, Any]]:
        """Test all registered proxies and update their database records."""
        results: list[dict[str, Any]] = []
        for p in self.db.list_proxies():
            pid = int(p["id"])
            try:
                res = self.test_and_record(pid, timeout=timeout)
                results.append(res)
            except Exception as exc:
                results.append({"proxy_id": pid, "ok": False, "error": str(exc)})
        return results
