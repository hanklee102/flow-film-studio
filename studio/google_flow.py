"""Google Flow & Gemini controller supporting Chrome DevTools MCP, Gemini API, and Mock modes."""

from __future__ import annotations

import asyncio
import base64
import contextvars
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import inspect
import json
import math
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import textwrap
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import (
    CHROME_PROFILE_DIR,
    DEFAULT_FLOW_SELECTORS,
    FLOW_URL,
    GEMINI_WEB_URL,
)
from .db import DB
from .events import EventHub, hub as default_hub
from .mcp_devtools import (
    McpChromeDevToolsClient,
    McpError,
    find_snapshot_elements,
    launch_debug_chrome,
    parse_a11y_snapshot,
    parse_pages_output,
)


class FlowControllerError(RuntimeError):
    """Base error for Google Flow controller operations."""


class FlowAuthRequiredError(FlowControllerError):
    """Raised when Google authentication or human security verification is required.

    By strict policy, Flow Film Studio NEVER attempts to solve, click through,
    wait out, or bypass login walls, CAPTCHAs, or anti-bot challenges.
    """


class FlowQuotaLimitError(FlowControllerError):
    """Raised when Google Flow / Gemini quota or rate limit is reached."""


class FlowUIPollingTimeoutError(FlowControllerError):
    """
    Raised when the UI DOM poll times out without locating a new media tile.
    Explicitly distinct from a generation rejection: the video may have already
    finished rendering off-viewport. Callers MUST NOT auto-resubmit the prompt
    (to prevent duplicate generation & credit waste).
    """
    error_category: str = "UI_POLLING_TIMEOUT"
    safe_to_resubmit: bool = False


_AUTH_URL_PATTERNS: tuple[str, ...] = (
    "accounts.google.com",
    "/servicelogin",
    "/v3/signin",
    "/signin/v2",
    "google.com/sorry",
    "/recaptcha/",
    "challenge/recaptcha",
    "challenge/pwd",
    "challenge/totp",
)

_CAPTCHA_TEXT_PATTERNS: tuple[str, ...] = (
    "g-recaptcha",
    "recaptcha/api",
    "hcaptcha",
    "cf-turnstile",
    "verify you are human",
    "xác minh bạn là con người",
    "unusual traffic from your computer",
    "lưu lượng truy cập bất thường",
    "i'm not a robot",
    "tôi không phải là người máy",
)

_UNUSUAL_ACTIVITY_TEXT_PATTERNS: tuple[str, ...] = (
    "hoạt động bất thường",
    "unusual activity",
    "public_error_unusual_activity",
    "tiện ích trình duyệt sửa đổi trang",
    "browser extensions that modify",
)

_LOGIN_GATE_TEXT_PATTERNS: tuple[str, ...] = (
    "sign in to continue to google",
    "sign in - google accounts",
    "đăng nhập bằng google",
    "đăng nhập để tiếp tục",
    "choose an account",
    "chọn một tài khoản",
    "create with google flow",
)

_FLOW_REJECTION_PATTERNS: tuple[str, ...] = (
    "couldn't generate",
    "could not generate",
    "violates",
    "content policy",
    "safety policy",
    "unable to generate",
    "quota exceeded",
    "limit reached",
    "daily limit",
    "too many requests",
    "something went wrong",
    "không thể tạo",
    "vi phạm chính sách",
    "hết lượt",
)

_QUOTA_ERROR_TOKENS: tuple[str, ...] = (
    "quota",
    "limit reached",
    "daily limit",
    "rate limit",
    "hạn mức",
    "hết lượt",
    "too many requests",
    "too many",
    "429",
    "resource_exhausted",
    "exceeded",
    "try again later",
)


def _find_ffmpeg_exe() -> str:
    """Locate system ffmpeg (resolving Windows .bat wrappers cleanly) or imageio-ffmpeg."""
    found = shutil.which("ffmpeg")
    if found:
        fpath = Path(found)
        if fpath.suffix.lower() in (".bat", ".cmd") and fpath.is_file():
            try:
                txt = fpath.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'"([^"]*ffmpeg\.exe)"', txt, flags=re.IGNORECASE)
                if m and Path(m.group(1)).is_file():
                    return m.group(1)
            except OSError:
                pass
        return found

    try:
        import imageio_ffmpeg  # type: ignore

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception as exc:
        raise FlowControllerError(
            "Không tìm thấy FFmpeg trên hệ thống hoặc trong imageio-ffmpeg."
        ) from exc


def _resolution_for_ratio(aspect_ratio: str) -> tuple[int, int]:
    ratio = (aspect_ratio or "16:9").strip()
    if ratio == "9:16":
        return (720, 1280)
    if ratio == "1:1":
        return (1024, 1024)
    return (1280, 720)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract the first valid JSON object (or list wrapped into dict) from LLM text."""
    if not raw_text:
        raise ValueError("Empty response text when expecting JSON")

    cleaned = raw_text.strip()
    # 1. Direct JSON parse
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
        if isinstance(obj, list):
            return {"items": obj, "shots": obj}
    except json.JSONDecodeError:
        pass

    # 2. Markdown ```json ... ``` code fence
    fences = re.findall(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    for block in reversed(fences):
        candidate = block.strip()
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
            if isinstance(obj, list):
                return {"items": obj, "shots": obj}
        except json.JSONDecodeError:
            continue

    # 3. Balanced brace scan from outermost '{'
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", cleaned):
        start = match.start()
        try:
            obj, _ = decoder.raw_decode(cleaned[start:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    raise ValueError(f"Could not extract valid JSON object from text: {cleaned[:240]}")


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


_ACTIVE_ACCOUNT_VAR: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "flow_active_account", default=None
)


@dataclass
class _AccountWorkerSlot:
    """Per-account Chrome/MCP execution slot with independent lock & cooldown."""

    account_id: int
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    mcp: McpChromeDevToolsClient | None = None
    chrome_proc: subprocess.Popen[bytes] | None = None
    cooldown_until: float = 0.0
    gemini_turns: int = 0
    auth_required: bool = False
    last_error: str = ""


class GoogleFlowController:
    """Orchestrates Google Flow (Imagen + Veo) and Gemini via Chrome DevTools MCP."""

    def __init__(
        self,
        db: DB,
        hub: EventHub | None = None,
        mcp_client: McpChromeDevToolsClient | None = None,
    ) -> None:
        self.db = db
        self.hub = hub or default_hub
        self._mcp: McpChromeDevToolsClient | None = mcp_client
        self._injected_mcp: bool = mcp_client is not None
        self._chrome_proc: subprocess.Popen[bytes] | None = None
        self._op_lock = asyncio.Lock()
        self._account_slots: dict[int, _AccountWorkerSlot] = {}
        self._auth_required = False
        self._last_error = ""
        self._gemini_turns = 0

    # ------------------------------------------------------------------
    # Safety Boundary: Auth & Anti-Bot / CAPTCHA Detection
    # ------------------------------------------------------------------

    def check_auth_or_challenge(
        self,
        url: str = "",
        snapshot_text: str = "",
        pages: list[dict[str, Any]] | None = None,
        *,
        include_unusual_activity: bool = True,
    ) -> None:
        """Detect Google login walls or CAPTCHA challenges and halt immediately."""
        urls_to_check = [url] if url else []
        for p in pages or []:
            if p.get("selected") and p.get("url"):
                urls_to_check.append(str(p["url"]))

        for u in urls_to_check:
            low_u = u.lower()
            for pat in _AUTH_URL_PATTERNS:
                if pat in low_u:
                    self._auth_required = True
                    msg = (
                        f"Phát hiện trang đăng nhập hoặc xác minh bảo mật ({u}). "
                        "Vui lòng đăng nhập Google trực tiếp trên cửa sổ Chrome đã mở rồi thử lại. "
                        "Hệ thống tuyệt đối không tự động vượt qua CAPTCHA hay bước xác thực."
                    )
                    self._last_error = msg
                    self.hub.log(msg, level="warning", auth_required=True, url=u)
                    raise FlowAuthRequiredError(msg)

        if snapshot_text:
            low_snap = snapshot_text.lower()
            patterns = (
                _CAPTCHA_TEXT_PATTERNS + _UNUSUAL_ACTIVITY_TEXT_PATTERNS
                if include_unusual_activity
                else _CAPTCHA_TEXT_PATTERNS
            )
            for cpat in patterns:
                if cpat in low_snap:
                    self._auth_required = True
                    msg = (
                        f"Phát hiện cổng xác minh CAPTCHA / chống bot / hoạt động bất thường ({cpat}) trên trình duyệt. "
                        "Đã dừng tự động hóa ngay lập tức — vui lòng kiểm tra trực tiếp trên cửa sổ Chrome "
                        "(xóa dữ liệu trang web flow.google.com, tắt tiện ích mở rộng chỉnh sửa trang/VPN và đăng nhập lại)."
                    )
                    self._last_error = msg
                    self.hub.log(msg, level="warning", auth_required=True)
                    raise FlowAuthRequiredError(msg)

            for lpat in _LOGIN_GATE_TEXT_PATTERNS:
                if lpat in low_snap:
                    self._auth_required = True
                    msg = (
                        "Phiên Google trên Chrome chưa đăng nhập. "
                        "Vui lòng đăng nhập tài khoản Google Labs Flow trên cửa sổ Chrome rồi nhấn Kết Nối lại."
                    )
                    self._last_error = msg
                    self.hub.log(msg, level="warning", auth_required=True)
                    raise FlowAuthRequiredError(msg)

            # Check url="..." attributes inside RootWebArea snapshot lines
            for m in re.finditer(r'url="([^"]+)"', snapshot_text):
                snap_url = m.group(1).lower()
                if any(pat in snap_url for pat in _AUTH_URL_PATTERNS):
                    self._auth_required = True
                    msg = (
                        f"Trang hiện tại yêu cầu đăng nhập Google ({m.group(1)}). "
                        "Vui lòng hoàn tất đăng nhập thủ công trên cửa sổ Chrome."
                    )
                    self._last_error = msg
                    self.hub.log(msg, level="warning", auth_required=True, url=m.group(1))
                    raise FlowAuthRequiredError(msg)

        self._auth_required = False

    # ------------------------------------------------------------------
    # Browser Debug Port & MCP Lifecycle
    # ------------------------------------------------------------------

    @staticmethod
    def _probe_cdp_http(port: int) -> dict[str, Any] | None:
        target_port = int(port)
        try:
            with socket.create_connection(("127.0.0.1", target_port), timeout=0.2):
                pass
        except OSError:
            return None

        url = f"http://127.0.0.1:{target_port}/json/version"
        req = urllib.request.Request(url, method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=0.6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                return data if isinstance(data, dict) else {}
        except Exception:
            return None

    async def status(self) -> dict[str, Any]:
        """Return live status of engine mode, Chrome remote debug port, and MCP client."""
        settings = self.db.get_settings()
        port = int(settings.get("chrome_debug_port") or 9222)
        mode = str(settings.get("mode") or "mcp")
        cdp_info = await asyncio.to_thread(self._probe_cdp_http, port)
        chrome_running = cdp_info is not None
        mcp_connected = bool(self._mcp is not None and self._mcp.is_connected)

        return {
            "mode": mode,
            "chrome_debug_port": port,
            "chrome_running": chrome_running,
            "browser_version": (cdp_info or {}).get("Browser", ""),
            "web_socket_debugger_url": (cdp_info or {}).get("webSocketDebuggerUrl", ""),
            "mcp_connected": mcp_connected,
            "mcp_tools": self._mcp.tool_names if mcp_connected and self._mcp else [],
            "gemini_api_configured": bool(str(settings.get("gemini_api_key") or "").strip()),
            "profile_dir": str(CHROME_PROFILE_DIR),
            "flow_url": FLOW_URL,
            "gemini_web_url": GEMINI_WEB_URL,
            "auth_required": self._auth_required,
            "last_error": self._last_error,
        }

    async def launch_chrome(self, visible: bool = True) -> dict[str, Any]:
        """Launch Chrome/Edge with --remote-debugging-port and Google Flow open."""
        settings = self.db.get_settings()
        port = int(settings.get("chrome_debug_port") or 9222)

        existing = await asyncio.to_thread(self._probe_cdp_http, port)
        if existing is not None:
            self.hub.log(
                f"Chrome Debug đã sẵn sàng trên cổng {port} ({existing.get('Browser', 'Chrome')}).",
                level="info",
            )
            st = await self.status()
            st["already_running"] = True
            return st

        default_acc = self._default_account()
        default_slot = self._get_slot(int(default_acc["id"]))
        proxy_server = str(default_acc.get("proxy_server") or "").strip()
        offscreen = bool(default_acc.get("offscreen", False)) if visible else False

        self.hub.log(
            f"Đang mở Chrome với hồ sơ riêng tại {CHROME_PROFILE_DIR} (cổng debug {port})...",
            level="info",
        )
        proc = await asyncio.to_thread(
            launch_debug_chrome,
            port,
            CHROME_PROFILE_DIR,
            visible,
            FLOW_URL,
            proxy_server,
            offscreen,
        )
        self._chrome_proc = proc
        default_slot.chrome_proc = proc

        # Poll up to 8 seconds for CDP endpoint readiness
        for _ in range(16):
            await asyncio.sleep(0.5)
            info = await asyncio.to_thread(self._probe_cdp_http, port)
            if info is not None:
                break

        st = await self.status()
        st["launched"] = True
        self.hub.publish("flow_status", st)
        if st["chrome_running"]:
            self.hub.log(
                f"Đã mở Chrome thành công (cổng {port}). Hãy đăng nhập Google Flow nếu đây là lần đầu.",
                level="info",
            )
        else:
            self.hub.log(
                f"Đã gọi mở Chrome nhưng cổng {port} chưa phản hồi. Hãy đóng các cửa sổ Chrome chiếm hồ sơ cũ nếu có.",
                level="warning",
            )
        return st

    async def connect_mcp(self) -> dict[str, Any]:
        """Spawn/connect chrome-devtools-mcp to the active Chrome debug port."""
        settings = self.db.get_settings()
        port = int(settings.get("chrome_debug_port") or 9222)
        browser_url = f"http://127.0.0.1:{port}"
        npx_cmd = str(settings.get("npx_command") or "npx")
        mcp_pkg = str(settings.get("mcp_package") or "chrome-devtools-mcp@latest")

        if self._mcp is None or (
            not self._mcp.is_connected and self._mcp._custom_command is None
        ):
            if self._mcp is not None:
                await self._mcp.close()
            self._mcp = McpChromeDevToolsClient(
                browser_url=browser_url,
                npx_command=npx_cmd,
                mcp_package=mcp_pkg,
            )

        try:
            await self._mcp.connect()
            default_acc = self._default_account()
            self._get_slot(int(default_acc["id"])).mcp = self._mcp
            pages_raw = await self._mcp.list_pages()
            pages = parse_pages_output(pages_raw)
            # Check if the currently selected page is a login/CAPTCHA wall
            self.check_auth_or_challenge(pages=pages)
            self._last_error = ""
            st = await self.status()
            st["pages"] = pages
            self.hub.log(
                f"Đã kết nối Chrome DevTools MCP thành công ({len(st['mcp_tools'])} công cụ, {len(pages)} tab).",
                level="info",
            )
            self.hub.publish("flow_status", st)
            return st
        except FlowAuthRequiredError:
            raise
        except Exception as exc:
            self._last_error = str(exc)
            self.hub.log(f"Lỗi kết nối Chrome DevTools MCP: {exc}", level="error")
            raise FlowControllerError(f"Không thể kết nối Chrome DevTools MCP: {exc}") from exc

    async def _ensure_mcp(self) -> McpChromeDevToolsClient:
        if self._mcp is not None and self._mcp.is_connected:
            return self._mcp
        await self.connect_mcp()
        assert self._mcp is not None
        return self._mcp

    async def _run_with_mcp_retry(self, op_factory: Any) -> Any:
        """Execute an MCP operation, reconnecting once cleanly on transient disconnects."""
        try:
            return await op_factory()
        except McpError as exc:
            if self._mcp is not None and self._mcp._custom_command is None:
                self.hub.log(
                    f"Kết nối Chrome DevTools MCP bị gián đoạn ({exc}) — đang tự kết nối lại và thử lại 1 lần...",
                    level="warning",
                )
                try:
                    await self._mcp.close()
                except Exception:
                    pass
                await self.connect_mcp()
                return await op_factory()
            raise

    def _get_slot(self, account_id: int) -> _AccountWorkerSlot:
        aid = int(account_id)
        slot = self._account_slots.get(aid)
        if slot is None:
            slot = _AccountWorkerSlot(account_id=aid)
            self._account_slots[aid] = slot
        return slot

    def _default_account(self) -> dict[str, Any]:
        accounts = self.db.list_accounts()
        for acc in accounts:
            if acc.get("profile_slug") == "default":
                return acc
        return accounts[0]

    @staticmethod
    def _is_quota_or_rate_text(text: str) -> bool:
        low = str(text or "").lower()
        return any(tok in low for tok in _QUOTA_ERROR_TOKENS)

    @classmethod
    def _is_quota_or_rate_error(cls, exc: BaseException) -> bool:
        if isinstance(exc, FlowQuotaLimitError):
            return True
        return cls._is_quota_or_rate_text(str(exc))

    def _pick_account_candidate(
        self,
        exclude_ids: set[int],
    ) -> tuple[dict[str, Any], _AccountWorkerSlot] | None:
        now = time.monotonic()
        accounts = self.db.list_accounts()
        candidates: list[tuple[tuple[int, int, int], dict[str, Any], _AccountWorkerSlot]] = []
        for acc in accounts:
            aid = int(acc["id"])
            if aid in exclude_ids:
                continue
            if not acc.get("enabled"):
                continue
            if int(acc.get("remaining_24h") or 0) <= 0:
                continue
            slot = self._get_slot(aid)
            if slot.auth_required or now < slot.cooldown_until:
                continue
            rank = (1 if slot.lock.locked() else 0, -int(acc.get("remaining_24h") or 0), aid)
            candidates.append((rank, acc, slot))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        _, chosen_acc, chosen_slot = candidates[0]
        return chosen_acc, chosen_slot

    async def _slot_ensure_mcp(
        self,
        slot: _AccountWorkerSlot,
        acc: dict[str, Any],
        settings: dict[str, Any],
    ) -> McpChromeDevToolsClient:
        if self._injected_mcp and self._mcp is not None:
            if not self._mcp.is_connected:
                await self._mcp.connect()
            return self._mcp
        if slot.mcp is not None and slot.mcp.is_connected:
            return slot.mcp

        port = int(acc.get("debug_port") or settings.get("chrome_debug_port") or 9222)
        browser_url = f"http://127.0.0.1:{port}"
        npx_cmd = str(settings.get("npx_command") or "npx")
        mcp_pkg = str(settings.get("mcp_package") or "chrome-devtools-mcp@latest")
        if slot.mcp is not None:
            try:
                await slot.mcp.close()
            except Exception:
                pass
        slot.mcp = McpChromeDevToolsClient(
            browser_url=browser_url,
            npx_command=npx_cmd,
            mcp_package=mcp_pkg,
        )
        await slot.mcp.connect()
        if acc.get("profile_slug") == "default" or int(acc["id"]) == 1:
            self._mcp = slot.mcp
        return slot.mcp

    async def _run_slot_with_mcp_retry(
        self,
        slot: _AccountWorkerSlot,
        acc: dict[str, Any],
        op_factory: Any,
    ) -> Any:
        try:
            return await op_factory(acc, slot)
        except McpError as exc:
            if slot.mcp is not None and slot.mcp._custom_command is None:
                self.hub.log(
                    f"Kết nối MCP tài khoản #{acc['id']} bị gián đoạn ({exc}) — đang tự kết nối lại...",
                    level="warning",
                )
                try:
                    await slot.mcp.close()
                except Exception:
                    pass
                slot.mcp = None
                return await op_factory(acc, slot)
            raise

    @staticmethod
    def _call_with_optional_slot(
        fn: Any,
        *args: Any,
        mcp_client: McpChromeDevToolsClient | None = None,
        account: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
            accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            extra = dict(kwargs)
            if accepts_var_kw or "mcp_client" in params:
                extra["mcp_client"] = mcp_client
            if accepts_var_kw or "account" in params:
                extra["account"] = account
            return fn(*args, **extra)
        except (TypeError, ValueError):
            return fn(*args, **kwargs)

    async def _run_via_account_pool(
        self,
        kind: str,
        op_factory: Any,
        allow_quota_rotation: bool = True,
    ) -> Any:
        if self._injected_mcp:
            async with self._op_lock:
                try:
                    return await self._run_with_mcp_retry(lambda: op_factory(None, None))
                except (FlowAuthRequiredError, FlowQuotaLimitError):
                    raise
                except FlowControllerError as exc:
                    if self._is_quota_or_rate_error(exc):
                        raise FlowQuotaLimitError(str(exc)) from exc
                    raise

        if not allow_quota_rotation:
            enabled_accs = [a for a in self.db.list_accounts() if a.get("enabled")]
            if not enabled_accs:
                raise FlowControllerError("Không có tài khoản Chrome nào đang bật.")
            primary_acc = next(
                (a for a in enabled_accs if a.get("profile_slug") == "default"),
                enabled_accs[0],
            )
            aid = int(primary_acc["id"])
            slot = self._get_slot(aid)
            if slot.auth_required:
                raise FlowAuthRequiredError(
                    slot.last_error
                    or "Phiên Google trên Chrome yêu cầu đăng nhập hoặc xác minh bảo mật."
                )
            if int(primary_acc.get("remaining_24h") or 0) <= 0 or time.monotonic() < slot.cooldown_until:
                raise FlowQuotaLimitError(
                    slot.last_error
                    or f"Tài khoản #{aid} ({primary_acc['name']}) đã chạm hạn mức hoặc đang tạm nghỉ (không xoay vòng tài khoản)."
                )

            async with slot.lock:
                token = _ACTIVE_ACCOUNT_VAR.set(primary_acc)
                try:
                    res = await self._run_slot_with_mcp_retry(slot, primary_acc, op_factory)
                    self.db.record_gen_usage(aid, kind=kind, status="ok")
                    return res
                except FlowAuthRequiredError as exc:
                    slot.auth_required = True
                    slot.last_error = str(exc)
                    self._auth_required = True
                    self._last_error = str(exc)
                    raise
                except FlowQuotaLimitError as exc:
                    slot.last_error = str(exc)
                    slot.cooldown_until = time.monotonic() + 600.0
                    self._last_error = str(exc)
                    self.hub.log(
                        f"[Compliance Halt] Tài khoản #{aid} ({primary_acc['name']}) chạm hạn mức — dừng ngay, không xoay vòng tài khoản: {exc}",
                        level="warning",
                    )
                    raise
                except (FlowControllerError, McpError) as exc:
                    slot.last_error = str(exc)
                    self._last_error = str(exc)
                    if self._is_quota_or_rate_error(exc):
                        slot.cooldown_until = time.monotonic() + 600.0
                        self.hub.log(
                            f"[Compliance Halt] Tài khoản #{aid} ({primary_acc['name']}) chạm hạn mức — dừng ngay, không xoay vòng tài khoản: {exc}",
                            level="warning",
                        )
                        raise FlowQuotaLimitError(str(exc)) from exc
                    raise
                finally:
                    _ACTIVE_ACCOUNT_VAR.reset(token)

        tried: set[int] = set()
        last_exc: Exception | None = None
        while True:
            picked = self._pick_account_candidate(tried)
            if picked is None:
                if last_exc is not None:
                    raise last_exc
                raise FlowControllerError(
                    "Không còn tài khoản Chrome nào đang bật và còn hạn mức 24h để tạo mới."
                )

            acc, slot = picked
            aid = int(acc["id"])
            tried.add(aid)

            async with slot.lock:
                token = _ACTIVE_ACCOUNT_VAR.set(acc)
                try:
                    res = await self._run_slot_with_mcp_retry(slot, acc, op_factory)
                    self.db.record_gen_usage(aid, kind=kind, status="ok")
                    return res
                except FlowAuthRequiredError as exc:
                    slot.auth_required = True
                    slot.last_error = str(exc)
                    self._auth_required = True
                    self._last_error = str(exc)
                    raise
                except (FlowControllerError, McpError) as exc:
                    last_exc = exc
                    is_quota = self._is_quota_or_rate_error(exc)
                    slot.last_error = str(exc)
                    slot.cooldown_until = time.monotonic() + (600.0 if is_quota else 15.0)
                    next_cand = self._pick_account_candidate(tried)
                    if next_cand is not None:
                        next_acc = next_cand[0]
                        self.hub.log(
                            f"[Hedger Failover] Tài khoản #{aid} ({acc['name']}) chạm hạn mức/lỗi — "
                            f"tự động chuyển cảnh sang Tài khoản #{next_acc['id']} ({next_acc['name']}): {exc}",
                            level="warning",
                        )
                        continue
                    if is_quota and not isinstance(exc, FlowQuotaLimitError):
                        raise FlowQuotaLimitError(str(exc)) from exc
                    raise
                finally:
                    _ACTIVE_ACCOUNT_VAR.reset(token)

    async def list_accounts_status(self) -> list[dict[str, Any]]:
        """Return all multi-profile Flow accounts enriched with live CDP/MCP & cooldown state."""
        accounts = self.db.list_accounts()
        now = time.monotonic()
        enriched: list[dict[str, Any]] = []
        for acc in accounts:
            aid = int(acc["id"])
            port = int(acc.get("debug_port") or 9222)
            slot = self._get_slot(aid)
            cdp_info = await asyncio.to_thread(self._probe_cdp_http, port)
            mcp_conn = bool(
                (slot.mcp is not None and slot.mcp.is_connected)
                or ((acc.get("profile_slug") == "default" or aid == 1) and self._mcp is not None and self._mcp.is_connected)
            )
            item = dict(acc)
            item["chrome_running"] = cdp_info is not None
            item["browser_version"] = (cdp_info or {}).get("Browser", "")
            item["mcp_connected"] = mcp_conn
            item["auth_required"] = slot.auth_required
            item["last_error"] = slot.last_error
            item["cooldown_remaining_sec"] = max(0, int(round(slot.cooldown_until - now)))
            enriched.append(item)
        return enriched

    async def launch_account_chrome(
        self,
        account_id: int,
        visible: bool | None = None,
        start_url: str | None = None,
    ) -> dict[str, Any]:
        """Launch dedicated Chrome profile & remote debugging port for a specific account."""
        acc = self.db.get_account(account_id)
        if acc is None:
            raise KeyError(f"Không tìm thấy tài khoản #{account_id}")
        aid = int(acc["id"])
        port = int(acc.get("debug_port") or 9222)
        offscreen = bool(acc.get("offscreen", False))
        use_visible = (not offscreen) if visible is None else bool(visible)
        proxy_server = str(acc.get("proxy_server") or "").strip()
        profile_dir = Path(acc["profile_dir"])
        slot = self._get_slot(aid)

        existing = await asyncio.to_thread(self._probe_cdp_http, port)
        if existing is None:
            self.hub.log(
                f"Đang mở Chrome tài khoản '{acc['name']}' (cổng {port}, offscreen={offscreen})...",
                level="info",
            )
            target_url = start_url or MUSE_URL or FLOW_URL
            proc = await asyncio.to_thread(
                launch_debug_chrome,
                port,
                profile_dir,
                use_visible,
                target_url,
                proxy_server,
                offscreen,
            )
            slot.chrome_proc = proc
            if acc.get("profile_slug") == "default" or aid == 1:
                self._chrome_proc = proc

            for _ in range(16):
                await asyncio.sleep(0.5)
                if await asyncio.to_thread(self._probe_cdp_http, port) is not None:
                    break

        statuses = await self.list_accounts_status()
        current = next((x for x in statuses if int(x["id"]) == aid), dict(acc))
        current["launched"] = existing is None
        current["already_running"] = existing is not None
        if acc.get("profile_slug") == "default" or aid == 1:
            self.hub.publish("flow_status", await self.status())
        return current

    async def connect_account_mcp(self, account_id: int) -> dict[str, Any]:
        """Connect chrome-devtools-mcp client to a specific account's debug Chrome port."""
        acc = self.db.get_account(account_id)
        if acc is None:
            raise KeyError(f"Không tìm thấy tài khoản #{account_id}")
        aid = int(acc["id"])
        slot = self._get_slot(aid)
        settings = self.db.get_settings()

        try:
            mcp = await self._slot_ensure_mcp(slot, acc, settings)
            pages_raw = await mcp.list_pages()
            pages = parse_pages_output(pages_raw)
            self.check_auth_or_challenge(pages=pages)
            slot.auth_required = False
            slot.last_error = ""
            if acc.get("profile_slug") == "default" or aid == 1:
                self._auth_required = False
                self._last_error = ""
                st = await self.status()
                st["pages"] = pages
                self.hub.publish("flow_status", st)
            statuses = await self.list_accounts_status()
            res = next((x for x in statuses if int(x["id"]) == aid), dict(acc))
            res["pages"] = pages
            self.hub.log(
                f"Đã kết nối MCP cho tài khoản '{acc['name']}' (cổng {acc['debug_port']}, {len(pages)} tab).",
                level="info",
            )
            return res
        except FlowAuthRequiredError as exc:
            slot.auth_required = True
            slot.last_error = str(exc)
            raise
        except Exception as exc:
            slot.last_error = str(exc)
            raise FlowControllerError(
                f"Không thể kết nối MCP cho tài khoản '{acc['name']}': {exc}"
            ) from exc

    async def close(self) -> None:
        seen_ids: set[int] = set()
        if self._mcp is not None:
            seen_ids.add(id(self._mcp))
            await self._mcp.close()
        for slot in self._account_slots.values():
            if slot.mcp is not None and id(slot.mcp) not in seen_ids:
                seen_ids.add(id(slot.mcp))
                try:
                    await slot.mcp.close()
                except Exception:
                    pass

    async def _select_or_open_tab(
        self,
        mcp: McpChromeDevToolsClient,
        target_url_prefix: str,
        open_url: str,
    ) -> dict[str, Any]:
        """Select an open browser tab matching target_url_prefix, or open a new tab."""
        pages_raw = await mcp.list_pages()
        pages = parse_pages_output(pages_raw)

        # First check if any open page is already a Google auth/challenge gate
        for p in pages:
            u = str(p.get("url") or "")
            if any(pat in u.lower() for pat in _AUTH_URL_PATTERNS):
                self.check_auth_or_challenge(url=u, pages=pages)

        prefixes = [p.strip().lower() for p in target_url_prefix.split("|") if p.strip()]
        chosen: dict[str, Any] | None = None
        for p in pages:
            pu = str(p.get("url") or "").lower()
            if any(pref in pu for pref in prefixes):
                chosen = p
                break

        if chosen is not None:
            if not chosen.get("selected"):
                await mcp.select_page(int(chosen["idx"]))
            return chosen

        # Otherwise open a new tab to open_url
        await mcp.new_page(open_url)
        pages_raw = await mcp.list_pages()
        pages = parse_pages_output(pages_raw)
        active = next((p for p in pages if p.get("selected")), pages[-1] if pages else {"idx": 0, "url": open_url})
        self.check_auth_or_challenge(url=str(active.get("url") or ""), pages=pages)
        return active

    async def inspect_flow_page(self) -> dict[str, Any]:
        """List open Chrome tabs, take live accessibility snapshot of Flow tab, and parse UIDs."""
        mcp = await self._ensure_mcp()
        pages_raw = await mcp.list_pages()
        pages = parse_pages_output(pages_raw)

        # Select Flow tab if present, else inspect currently selected tab
        flow_tab = next(
            (p for p in pages if "labs.google" in str(p.get("url") or "").lower() or "flow" in str(p.get("url") or "").lower()),
            None,
        )
        if flow_tab is not None and not flow_tab.get("selected"):
            await mcp.select_page(int(flow_tab["idx"]))
            flow_tab["selected"] = True

        active_tab = flow_tab or next((p for p in pages if p.get("selected")), pages[0] if pages else {"url": ""})
        active_url = str(active_tab.get("url") or "")
        self.check_auth_or_challenge(url=active_url, pages=pages)

        snapshot_text = await mcp.take_snapshot()
        is_project_gallery = (
            "flow.google.com/project/" in active_url.lower()
            or "flow.google.com/project/" in snapshot_text.lower()
        )
        self.check_auth_or_challenge(
            url=active_url,
            snapshot_text=snapshot_text,
            pages=pages,
            include_unusual_activity=(not is_project_gallery),
        )

        elements = parse_a11y_snapshot(snapshot_text)
        interactive_roles = {
            "button",
            "textbox",
            "searchbox",
            "combobox",
            "menuitem",
            "tab",
            "radio",
            "checkbox",
            "link",
            "slider",
        }
        interactive = [
            el for el in elements if str(el.get("role", "")).lower() in interactive_roles
        ]

        selectors = self.db.get_settings().get("flow_selectors") or DEFAULT_FLOW_SELECTORS
        matched_controls: dict[str, dict[str, Any] | None] = {
            "project_button": (
                find_snapshot_elements(elements, ("button", "link"), selectors.get("project_button", "")) or [None]
            )[0],
            "composer_textarea": (
                find_snapshot_elements(elements, ("textbox", "searchbox"), selectors.get("composer_textarea", "")) or [None]
            )[0],
            "mode_switcher": (
                find_snapshot_elements(elements, ("combobox", "button", "tab"), selectors.get("mode_switcher", "")) or [None]
            )[0],
            "aspect_ratio_selector": (
                find_snapshot_elements(elements, ("combobox", "button", "radio", "tab"), selectors.get("aspect_ratio_selector", "")) or [None]
            )[0],
            "file_upload_input": (
                find_snapshot_elements(elements, ("button", "menuitem"), selectors.get("file_upload_input", "")) or [None]
            )[0],
            "generate_button": (
                find_snapshot_elements(elements, ("button",), selectors.get("generate_button", ""), include_disabled=True) or [None]
            )[0],
        }

        result = {
            "ok": True,
            "active_url": active_url,
            "pages": pages,
            "element_count": len(elements),
            "interactive_count": len(interactive),
            "elements": elements[:300],
            "interactive_elements": interactive[:150],
            "matched_controls": matched_controls,
            "snapshot_excerpt": snapshot_text[:4000],
        }
        self.hub.log(
            f"Đã quét Snapshot trang ({active_url or 'tab hiện tại'}): {len(elements)} phần tử, {len(interactive)} nút/ô tương tác.",
            level="info",
        )
        return result

    # ------------------------------------------------------------------
    # 1. Structured JSON Generation (MCP Gemini Web | Gemini API | Mock)
    # ------------------------------------------------------------------

    async def generate_json(
        self,
        prompt: str,
        schema_hint: str = "",
        allow_quota_rotation: bool = True,
    ) -> dict[str, Any]:
        """Generate structured JSON for Story Bibles, Scene Storyboards, and Continuity Reviews."""
        settings = self.db.get_settings()
        mode = str(settings.get("mode") or "mcp").lower()

        if mode == "mock":
            return self._generate_json_mock(prompt, schema_hint)

        if mode == "gemini_api":
            api_key = str(settings.get("gemini_api_key") or "").strip()
            model = str(settings.get("gemini_model") or "gemini-2.5-flash").strip()
            if not api_key:
                raise FlowControllerError(
                    "Chưa cấu hình Gemini API Key cho chế độ 'gemini_api'. "
                    "Hãy nhập khóa API trong mục Cài đặt hoặc chuyển sang chế độ MCP / Mock."
                )
            return await asyncio.to_thread(self._call_gemini_rest_json, prompt, schema_hint, api_key, model)

        # Default: "mcp" mode via Gemini Web tab (parallel account pool + quota failover)
        return await self._run_via_account_pool(
            "json",
            lambda acc, slot: self._call_with_optional_slot(
                self._generate_json_via_mcp,
                prompt,
                schema_hint,
                settings,
                mcp_client=(slot.mcp if slot is not None else self._mcp),
                account=acc,
            ),
            allow_quota_rotation=allow_quota_rotation,
        )

    def _call_gemini_rest_json(
        self,
        prompt: str,
        schema_hint: str,
        api_key: str,
        model: str,
    ) -> dict[str, Any]:
        full_prompt = prompt
        if schema_hint:
            full_prompt += f"\n\nSchema hint: {schema_hint}\nReturn ONLY valid JSON."

        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(api_key)}"
        )
        payload = {
            "contents": [{"role": "user", "parts": [{"text": full_prompt}]}],
            "generationConfig": {
                "temperature": 0.65,
                "responseMimeType": "application/json",
            },
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90.0) as resp:
                body = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
            if exc.code == 429 or self._is_quota_or_rate_text(err_body):
                raise FlowQuotaLimitError(f"Gemini API HTTP {exc.code}: {err_body}") from exc
            raise FlowControllerError(f"Gemini API HTTP {exc.code}: {err_body}") from exc
        except Exception as exc:
            raise FlowControllerError(f"Lỗi kết nối Gemini API: {exc}") from exc

        candidates = body.get("candidates") or []
        if not candidates:
            raise FlowControllerError(f"Gemini API không trả về kết quả: {body}")
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "\n".join(str(p.get("text") or "") for p in parts)
        return extract_json_object(text)

    @staticmethod
    def _unwrap_eval_string(raw: str) -> str:
        """Unwrap chrome-devtools-mcp markdown envelopes and outer JSON string literals."""
        txt = (raw or "").strip()
        if not txt:
            return ""
        # Unwrap markdown code fence emitted by some MCP versions around evaluate_script return
        fences = re.findall(r"```(?:json|text)?\s*([\s\S]*?)```", txt, flags=re.IGNORECASE)
        if fences:
            txt = fences[-1].strip()
        elif txt.startswith("##") and "\n" in txt:
            # Strip leading markdown heading like '## Script result'
            lines = [ln for ln in txt.splitlines() if not ln.strip().startswith("#")]
            txt = "\n".join(lines).strip()

        for _ in range(2):
            if len(txt) >= 2 and txt.startswith('"') and txt.endswith('"'):
                try:
                    decoded = json.loads(txt)
                    if isinstance(decoded, str):
                        txt = decoded.strip()
                        continue
                except json.JSONDecodeError:
                    break
            break
        return txt

    @classmethod
    def _parse_eval_int(cls, raw: str, default: int = 0) -> int:
        """Safely extract integer result from evaluate_script output without header-number collisions."""
        unwrapped = cls._unwrap_eval_string(raw)
        if not unwrapped:
            return default
        try:
            val = json.loads(unwrapped)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return int(val)
        except json.JSONDecodeError:
            pass
        nums = re.findall(r"-?\d+", unwrapped)
        return int(nums[-1]) if nums else default

    async def _generate_json_via_mcp(
        self,
        prompt: str,
        schema_hint: str,
        settings: dict[str, Any],
        *,
        mcp_client: McpChromeDevToolsClient | None = None,
        account: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        slot = self._get_slot(int(account["id"])) if account is not None else None
        if mcp_client is not None:
            mcp = mcp_client
        elif slot is not None and not self._injected_mcp:
            mcp = await self._slot_ensure_mcp(slot, account or {}, settings)
        else:
            mcp = await self._ensure_mcp()
        selectors = settings.get("flow_selectors") or DEFAULT_FLOW_SELECTORS
        tab = await self._select_or_open_tab(mcp, "gemini.google.com", GEMINI_WEB_URL)
        snap = await mcp.take_snapshot()
        self.check_auth_or_challenge(url=str(tab.get("url") or ""), snapshot_text=snap)
        elements = parse_a11y_snapshot(snap)

        turns_now = slot.gemini_turns if slot is not None else self._gemini_turns
        # Rotate to a fresh Gemini chat every 5 prompts to prevent cross-scene context pollution
        if turns_now >= 5:
            new_chat_btns = find_snapshot_elements(
                elements,
                ("button", "link"),
                selectors.get("gemini_new_chat", "New chat|Cuộc trò chuyện mới|Start a new chat"),
            )
            rotated = False
            if new_chat_btns:
                try:
                    await mcp.click(new_chat_btns[0]["uid"])
                    await asyncio.sleep(1.2)
                    rotated = True
                except Exception:
                    rotated = False
            if not rotated:
                try:
                    await mcp.navigate_page(GEMINI_WEB_URL)
                    await asyncio.sleep(1.5)
                except Exception:
                    pass
            if slot is not None:
                slot.gemini_turns = 0
            else:
                self._gemini_turns = 0
            snap = await mcp.take_snapshot()
            self.check_auth_or_challenge(snapshot_text=snap)
            elements = parse_a11y_snapshot(snap)

        prompt_boxes = find_snapshot_elements(
            elements,
            ("textbox", "searchbox"),
            selectors.get("gemini_prompt_box", ""),
        )
        if not prompt_boxes:
            prompt_boxes = [e for e in elements if str(e.get("role", "")).lower() == "textbox" and not e.get("disabled")]
        if not prompt_boxes:
            raise FlowControllerError(
                "Không tìm thấy ô nhập câu lệnh trên trang Gemini Web. Hãy kiểm tra đăng nhập Gemini trên Chrome."
            )

        raw_container_sel = str(
            selectors.get(
                "gemini_response_container",
                "message-content, model-response, .model-response-text",
            )
            or "message-content, model-response, .model-response-text"
        )
        # Prefer top-level response container parts over inner <code> tags when counting blocks
        msg_parts = [
            p.strip()
            for p in raw_container_sel.split(",")
            if p.strip() and p.strip() not in ("pre code", "code")
        ]
        block_sel = ", ".join(msg_parts) if msg_parts else raw_container_sel

        count_js = f"""() => {{
            const nodes = document.querySelectorAll({json.dumps(block_sel)});
            return nodes.length;
        }}"""
        try:
            before_raw = await mcp.evaluate_script(count_js)
            before_count = self._parse_eval_int(before_raw, default=0)
        except Exception:
            before_count = 0

        strict_prompt = (
            f"{prompt}\n\n"
            f"{f'Schema: {schema_hint}' if schema_hint else ''}\n"
            "QUAN TRỌNG: Chỉ trả về DUY NHẤT 1 khối ```json ... ``` hợp lệ, không giải thích thêm."
        ).strip()

        await mcp.fill(prompt_boxes[0]["uid"], strict_prompt)

        # ProseMirror / Rich-Textarea fallback: verify box is non-empty after fill(), else insertText via DOM
        verify_fill_js = """() => {
            const box = document.querySelector('rich-textarea [contenteditable="true"], [role="textbox"][contenteditable="true"], textarea, [role="textbox"]');
            if (!box) return 'UNKNOWN';
            const txt = ('value' in box ? box.value : (box.innerText || box.textContent || '')).trim();
            return txt.length > 0 ? 'OK' : 'EMPTY';
        }"""
        try:
            fill_state = self._unwrap_eval_string(await mcp.evaluate_script(verify_fill_js)).upper()
            if fill_state == "EMPTY":
                inject_js = f"""() => {{
                    const box = document.querySelector('rich-textarea [contenteditable="true"], [role="textbox"][contenteditable="true"], textarea, [role="textbox"]');
                    if (!box) return false;
                    box.focus();
                    const val = {json.dumps(strict_prompt)};
                    if ('value' in box) {{
                        box.value = val;
                        box.dispatchEvent(new Event('input', {{ bubbles: true }}));
                        box.dispatchEvent(new Event('change', {{ bubbles: true }}));
                        return true;
                    }}
                    let ok = false;
                    try {{
                        ok = document.execCommand('insertText', false, val);
                    }} catch (_) {{}}
                    if (!ok || !(box.innerText || '').trim()) {{
                        box.textContent = val;
                        box.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: val, inputType: 'insertText' }}));
                    }}
                    return true;
                }}"""
                await mcp.evaluate_script(inject_js)
                await asyncio.sleep(0.3)
        except Exception:
            pass

        # Re-snapshot to click enabled Send button
        snap_after_fill = await mcp.take_snapshot()
        els_after = parse_a11y_snapshot(snap_after_fill)
        send_btns = find_snapshot_elements(
            els_after,
            ("button",),
            selectors.get("gemini_send_button", "Send|Gửi"),
        )
        if send_btns:
            await mcp.click(send_btns[0]["uid"])
        else:
            # Trigger Enter key on active composer if button uses icon-only label
            await mcp.evaluate_script(
                """() => {
                    const el = document.activeElement;
                    if (el) {
                        el.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', bubbles: true}));
                    }
                    return true;
                }"""
            )
        if slot is not None:
            slot.gemini_turns += 1
        else:
            self._gemini_turns += 1

        # Poll for stabilized model response containing valid JSON after streaming ends
        read_latest_js = f"""() => {{
            const nodes = Array.from(document.querySelectorAll({json.dumps(block_sel)}));
            if (nodes.length <= {before_count}) return '';
            const last = nodes[nodes.length - 1];
            return last ? (last.innerText || last.textContent || '') : '';
        }}"""
        stop_hint = selectors.get("gemini_stop_button", "Stop generating|Stop response|Dừng tạo|Dừng")
        check_stop_js = """() => {
            const stopEl = document.querySelector(
                '[data-testid="hatch-composer-stop-button"], button[aria-label*="Stop" i], button[aria-label*="Dừng" i]'
            );
            return Boolean(stopEl && stopEl.offsetParent !== null);
        }"""

        last_text = ""
        stable_ticks = 0
        for tick in range(60):
            await asyncio.sleep(1.5)
            raw_eval = await mcp.evaluate_script(read_latest_js)
            candidate_txt = self._unwrap_eval_string(raw_eval)

            # Check whether Gemini is still streaming
            still_streaming = False
            try:
                stop_raw = await mcp.evaluate_script(check_stop_js)
                if self._unwrap_eval_string(stop_raw).lower() == "true":
                    still_streaming = True
            except Exception:
                pass
            if not still_streaming and tick % 2 == 1:
                try:
                    snap_poll = await mcp.take_snapshot()
                    self.check_auth_or_challenge(snapshot_text=snap_poll)
                    poll_els = parse_a11y_snapshot(snap_poll)
                    if find_snapshot_elements(poll_els, ("button",), stop_hint):
                        still_streaming = True
                except FlowAuthRequiredError:
                    raise
                except Exception:
                    pass

            if candidate_txt and candidate_txt == last_text and not still_streaming:
                stable_ticks += 1
            else:
                stable_ticks = 0
                if candidate_txt:
                    last_text = candidate_txt

            if last_text and stable_ticks >= 2:
                try:
                    return extract_json_object(last_text)
                except ValueError:
                    pass

        if last_text:
            return extract_json_object(last_text)
        raise FlowControllerError("Hết thời gian chờ phản hồi JSON từ Gemini Web qua MCP.")

    # ------------------------------------------------------------------
    # Deterministic Structured Mock Generator (Offline / E2E Testing)
    # ------------------------------------------------------------------

    def _generate_json_mock(self, prompt: str, schema_hint: str = "") -> dict[str, Any]:
        """Produce rich, dramaturgy-compliant Vietnamese JSON deterministically for offline tests."""
        combined = f"{schema_hint}\n{prompt}"
        low = combined.lower()

        # 1. Director Continuity Review
        if "fixes" in low and ("hook_shot_num" in low or "kiểm duyệt" in low or "lint report" in low):
            m_hook = re.search(r'"hook_shot_num"\s*:\s*(\d+)', prompt)
            hook_num = int(m_hook.group(1)) if m_hook else 2
            return {
                "approved": True,
                "fixes": [],
                "hook_shot_num": hook_num,
                "notes": "Continuity 180°, giọng vùng miền và bảng xưng hô hoàn toàn nhất quán.",
            }

        # 2. Scene Shots / Storyboard Breakdown
        if (
            '"shots"' in prompt
            and ("beat_type" in prompt or "trục 180 độ" in low or "shot" in schema_hint.lower())
            and '"scenes"' not in prompt
            and '"episodes"' not in prompt
        ):
            return self._mock_scene_shots(prompt)

        # 3. Multi-Episode Series Bible
        if "series bible" in low or ("episodes" in low and "central_question" in low) or "series" in schema_hint.lower():
            return self._mock_series_bible(prompt)

        # 4. Single Film / Episode Story Bible
        return self._mock_film_bible(prompt)

    def _mock_series_bible(self, prompt: str) -> dict[str, Any]:
        m_ep = re.search(r"Số tập:\s*(\d+)", prompt)
        ep_count = max(2, int(m_ep.group(1))) if m_ep else 2

        m_idea = re.search(r"Ý tưởng gốc:\s*(.+)", prompt)
        idea = m_idea.group(1).strip() if m_idea else "Bí mật chiếc đồng hồ ngọc bích giữa lòng Sài Gòn"
        accent = "Bắc" if "miền bắc" in prompt.lower() else "Nam"

        episodes: list[dict[str, Any]] = []
        for ep_no in range(1, ep_count + 1):
            episodes.append(
                {
                    "episode_num": ep_no,
                    "title": f"Manh mối thứ {ep_no}" if ep_no < ep_count else "Sự thật sau màn mưa",
                    "synopsis": (
                        f"Tập {ep_no}: Minh và Linh lần theo dấu vết chiếc đồng hồ cổ trong '{idea[:60]}', "
                        f"phát hiện bức mật thư thay đổi toàn bộ cục diện."
                    ),
                    "turning_point": f"Minh nhận ra ký hiệu khắc dưới đáy đồng hồ dẫn tới cuộc hẹn lúc nửa đêm (Tập {ep_no}).",
                    "hook": (
                        f"Đúng lúc Minh vừa mở nắp chiếc đồng hồ ở cuối Tập {ep_no}, tiếng bước chân lạ vang lên ngoài hiên mưa!"
                        if ep_no < ep_count
                        else "Minh và Linh đối mặt người đứng sau tất cả và đưa ra lựa chọn cuối cùng dưới ánh bình minh."
                    ),
                }
            )

        return {
            "title": idea[:44].strip(" .,-") or "Hồi Ức Ngọc Bích",
            "logline": f"Hành trình {ep_count} tập đầy kịch tính của Minh và Linh giải mã bí ẩn: {idea[:90]}.",
            "central_question": "Ai là người thực sự đứng sau chiếc đồng hồ ngọc bích và bức mật thư năm xưa?",
            "genre": "Chính kịch trinh thám điện ảnh",
            "bgm_mood": "tense",
            "accent": accent,
            "characters": [
                {
                    "id": "minh",
                    "name": "Minh",
                    "gender": "male",
                    "age": 28,
                    "role": "Kiến trúc sư phục chế cổ vật",
                    "appearance": "28-year-old Vietnamese man, sharp observant eyes, short neat black hair, subtle jawline",
                    "wardrobe": "dark emerald field jacket over charcoal crewneck tee, vintage leather strap watch",
                    "personality": "Điềm tĩnh, sâu sắc, kiên định",
                },
                {
                    "id": "linh",
                    "name": "Linh",
                    "gender": "female",
                    "age": 25,
                    "role": "Phóng viên điều tra",
                    "appearance": "25-year-old Vietnamese woman, expressive warm eyes, shoulder-length layered black hair",
                    "wardrobe": "tailored ivory silk shirt with slate trench vest, small jade pendant necklace",
                    "personality": "Nhạy bén, dứt khoát, giàu lòng trắc ẩn",
                },
            ],
            "locations": [
                {
                    "id": "tiem_dong_ho_co",
                    "name": "Tiệm đồng hồ cổ hẻm nhỏ",
                    "description": "Atmospheric Vietnamese vintage watchmaker studio, warm tungsten desk lamp, rain streaks on glass window, zero text or signage",
                },
                {
                    "id": "san_thuong_hoang_hon",
                    "name": "Sân thượng nhìn xuống phố đêm",
                    "description": "Cinematic Saigon rooftop terrace at dusk, emerald and amber city bokeh lights, wet concrete reflections, zero text",
                },
            ],
            "props": [
                {
                    "id": "dong_ho_ngoc_bich",
                    "name": "Chiếc đồng hồ quả quýt ngọc bích",
                    "description": "Antique brass pocket watch inlaid with a deep emerald jade ring and hairline crystal crack",
                }
            ],
            "address_table": [
                {"from": "Minh", "to": "Linh", "self": "anh", "other": "em", "from_scene": 1},
                {"from": "Linh", "to": "Minh", "self": "em", "other": "anh", "from_scene": 1},
            ],
            "episodes": episodes,
        }

    def _mock_film_bible(self, prompt: str) -> dict[str, Any]:
        m_shots = re.search(r"Tổng số shot:\s*(\d+)", prompt)
        total_shots = max(3, int(m_shots.group(1))) if m_shots else 4

        m_scenes = re.search(r"Số cảnh\s*\(scenes\):\s*(\d+)", prompt)
        scene_count = max(1, int(m_scenes.group(1))) if m_scenes else (1 if total_shots <= 4 else 2)

        m_idea = re.search(r"Ý tưởng trọng tâm:\s*(.+)", prompt)
        idea = m_idea.group(1).strip() if m_idea else "Cuộc hẹn dưới mưa và bí mật chưa kể"
        accent = "Bắc" if "miền bắc" in prompt.lower() else "Nam"

        # Preserve locked cast if injected from Series Continuity Lock
        characters = [
            {
                "id": "minh",
                "name": "Minh",
                "gender": "male",
                "age": 28,
                "role": "Nam chính",
                "appearance": "28-year-old Vietnamese man, sharp observant eyes, short neat black hair, lean build",
                "wardrobe": "dark emerald field jacket over charcoal crewneck tee",
            },
            {
                "id": "linh",
                "name": "Linh",
                "gender": "female",
                "age": 25,
                "role": "Nữ chính",
                "appearance": "25-year-old Vietnamese woman, expressive warm eyes, shoulder-length black hair",
                "wardrobe": "tailored ivory silk shirt with small jade pendant",
            },
        ]
        m_locked_chars = re.search(r"Dàn nhân vật cố định[^:]*:\s*(\[[^\n]+\])", prompt)
        if m_locked_chars:
            try:
                parsed_chars = json.loads(m_locked_chars.group(1))
                if isinstance(parsed_chars, list) and len(parsed_chars) >= 2:
                    characters = parsed_chars
            except json.JSONDecodeError:
                pass

        char_names = [str(c.get("name") or "Minh") for c in characters[:2]]
        locations = [
            {
                "id": "tiem_dong_ho_co",
                "name": "Tiệm đồng hồ cổ hẻm nhỏ",
                "description": "Atmospheric Vietnamese vintage wooden room, warm amber lamp light, rain on window, no text",
            },
            {
                "id": "san_thuong_hoang_hon",
                "name": "Sân thượng nhìn xuống phố đêm",
                "description": "Cinematic rooftop terrace at nightfall, emerald city bokeh lights, wet reflections, no text",
            },
        ]
        props = [
            {
                "id": "dong_ho_ngoc_bich",
                "name": "Chiếc đồng hồ quả quýt ngọc bích",
                "description": "Antique brass pocket watch inlaid with an emerald jade ring, clean studio detail",
            }
        ]

        base = total_shots // scene_count
        rem = total_shots % scene_count
        scenes: list[dict[str, Any]] = []
        for idx in range(scene_count):
            loc = locations[idx % len(locations)]
            scenes.append(
                {
                    "scene_num": idx + 1,
                    "title": f"Cảnh {idx + 1}: {loc['name']}",
                    "location_id": loc["id"],
                    "time_of_day": "Chiều mưa" if idx == 0 else "Đêm khuya",
                    "summary": (
                        f"{char_names[0]} đưa chiếc đồng hồ cổ cho {char_names[1]} xem manh mối đầu tiên."
                        if idx == 0
                        else f"Cao trào đối mặt giữa {char_names[0]} và {char_names[1]} khi sự thật bất ngờ hé lộ."
                    ),
                    "characters": char_names,
                    "target_shots": max(2, base + (1 if idx < rem else 0)),
                }
            )

        return {
            "title": idea[:44].strip(" .,-") or "Khoảnh Khắc Định Mệnh",
            "logline": idea,
            "bgm_mood": "warm",
            "accent": accent,
            "characters": characters,
            "locations": locations,
            "props": props,
            "address_table": [
                {"from": char_names[0], "to": char_names[1], "self": "anh", "other": "em", "from_scene": 1},
                {"from": char_names[1], "to": char_names[0], "self": "em", "other": "anh", "from_scene": 1},
            ],
            "scenes": scenes,
        }

    def _mock_scene_shots(self, prompt: str) -> dict[str, Any]:
        m_target = re.search(r"thành đúng\s*\*\*(\d+)\s*shot\*\*", prompt, flags=re.IGNORECASE)
        if not m_target:
            m_target = re.search(r"(\d+)\s*shot", prompt, flags=re.IGNORECASE)
        count = max(2, int(m_target.group(1))) if m_target else 4

        # Extract locked 180-degree sides & pronoun rules from prompt if present
        sides: dict[str, str] = {"Minh": "left", "Linh": "right"}
        m_sides = re.search(r"Trục 180 độ CỐ ĐỊNH[^:]*:\s*(\{[^\n]+\})", prompt)
        if m_sides:
            try:
                parsed_sides = json.loads(m_sides.group(1))
                if isinstance(parsed_sides, dict) and parsed_sides:
                    sides = {str(k): str(v) for k, v in parsed_sides.items()}
            except json.JSONDecodeError:
                pass

        chars = list(sides.keys())
        char_a = chars[0] if chars else "Minh"
        char_b = chars[1] if len(chars) >= 2 else char_a

        ab_self, ab_other = "anh", "em"
        ba_self, ba_other = "em", "anh"
        m_rules = re.search(r"Bảng xưng hô BẮT BUỘC[^:]*:\s*(\[[^\n]+\])", prompt)
        if m_rules:
            try:
                rules = json.loads(m_rules.group(1))
                if isinstance(rules, list):
                    for r in rules:
                        if not isinstance(r, dict):
                            continue
                        if str(r.get("from", "")).lower() == char_a.lower() and str(r.get("to", "")).lower() == char_b.lower():
                            ab_self = str(r.get("self") or ab_self)
                            ab_other = str(r.get("other") or ab_other)
                        elif str(r.get("from", "")).lower() == char_b.lower() and str(r.get("to", "")).lower() == char_a.lower():
                            ba_self = str(r.get("self") or ba_self)
                            ba_other = str(r.get("other") or ba_other)
            except json.JSONDecodeError:
                pass

        cameras = [
            "locked-off static",
            "over-the-shoulder drift",
            "gentle pan",
            "subtle rack focus",
            "slow pull-back",
            "subtle handheld",
        ]

        shots: list[dict[str, Any]] = []
        reaction_slot = max(1, count - 2) if count >= 3 else -1

        for i in range(count):
            cam = cameras[i % len(cameras)]
            if i == 0:
                shots.append(
                    {
                        "beat_type": "establishing",
                        "framing": "wide establishing shot",
                        "camera": cam,
                        "characters": chars,
                        "prop_ids": [],
                        "action": f"Toàn cảnh không gian trầm lắng, {char_a} và {char_b} đứng đối diện nhau dưới ánh đèn ấm.",
                        "tension": 2,
                        "lines": [
                            {
                                "speaker": char_a,
                                "to": char_b,
                                "text": f"{ab_other.capitalize()} nhìn chiếc đồng hồ này đi, {ab_self} vừa phát hiện ký hiệu ẩn bên trong.",
                            }
                        ],
                    }
                )
            elif i == reaction_slot:
                shots.append(
                    {
                        "beat_type": "reaction",
                        "framing": "close-up reaction shot",
                        "camera": cam,
                        "characters": chars,
                        "prop_ids": [],
                        "action": f"Cận cảnh phản ứng sững sờ của {char_b}, ánh mắt lặng đi khi nhận ra manh mối.",
                        "tension": 4,
                        "lines": [],
                    }
                )
            elif i == count - 1:
                shots.append(
                    {
                        "beat_type": "climax",
                        "framing": "medium close-up",
                        "camera": "locked-off static",
                        "characters": chars,
                        "prop_ids": [],
                        "action": f"Cao trào bất ngờ: {char_b} nắm chặt tay, đối mặt {char_a} khi bí mật hé lộ!",
                        "tension": 5,
                        "lines": [
                            {
                                "speaker": char_b,
                                "to": char_a,
                                "text": f"Không thể nào! Vậy ra bấy lâu nay {ba_other} vẫn giấu {ba_self} bí mật này sao?",
                            }
                        ],
                    }
                )
            else:
                is_a = i % 2 == 0
                spk = char_a if is_a else char_b
                lst = char_b if is_a else char_a
                s_p, o_p = (ab_self, ab_other) if is_a else (ba_self, ba_other)
                shots.append(
                    {
                        "beat_type": "dialogue",
                        "framing": "medium over-the-shoulder",
                        "camera": cam,
                        "characters": chars,
                        "prop_ids": [],
                        "action": f"{spk} nghiêng người về phía trước, giọng nói trầm và dứt khoát.",
                        "tension": 3,
                        "lines": [
                            {
                                "speaker": spk,
                                "to": lst,
                                "text": f"{o_p.capitalize()} nghe {s_p} nói hết đã, thời gian của hai đứa không còn nhiều đâu.",
                            }
                        ],
                    }
                )

        return {"shots": shots}

    # ------------------------------------------------------------------
    # 2. Image / Keyframe Generation (MCP Google Flow | Mock Pillow)
    # ------------------------------------------------------------------

    async def generate_image(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str = "16:9",
        ref_images: list[Path] | None = None,
        allow_quota_rotation: bool = True,
    ) -> Path:
        """Generate a character/prop reference sheet or opening shot keyframe."""
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        settings = self.db.get_settings()
        mode = str(settings.get("mode") or "mcp").lower()

        if mode == "mock":
            await asyncio.to_thread(
                self._render_mock_storyboard_png,
                prompt,
                target,
                aspect_ratio,
                ref_images,
            )
            return target

        return await self._run_via_account_pool(
            "image",
            lambda acc, slot: self._call_with_optional_slot(
                self._generate_image_via_mcp,
                prompt=prompt,
                out_path=target,
                aspect_ratio=aspect_ratio,
                ref_images=ref_images,
                settings=settings,
                mcp_client=(slot.mcp if slot is not None else self._mcp),
                account=acc,
            ),
            allow_quota_rotation=allow_quota_rotation,
        )

    def _render_mock_storyboard_png(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str = "16:9",
        ref_images: list[Path] | None = None,
    ) -> Path:
        """Render a crisp cinema-grade emerald/gold storyboard frame via Pillow."""
        w, h = _resolution_for_ratio(aspect_ratio)
        digest = hashlib.sha256(prompt.encode("utf-8")).digest()
        accent_shift = digest[0] % 28

        # Vertical gradient in deep cave emerald palette (#050E0B -> #112E25)
        y_idx = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        x_idx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
        radial = np.clip(1.0 - 0.45 * (x_idx**2 + (y_idx - 0.42) ** 2), 0.25, 1.0)

        r = np.clip((6 + 14 * y_idx + accent_shift * 0.35) * radial, 4, 48).astype(np.uint8)
        g = np.clip((18 + 38 * y_idx + accent_shift * 0.6) * radial, 12, 96).astype(np.uint8)
        b = np.clip((14 + 30 * y_idx + accent_shift * 0.45) * radial, 10, 82).astype(np.uint8)
        rgb = np.stack([r, g, b], axis=-1)

        img = Image.fromarray(rgb, mode="RGB")
        draw = ImageDraw.Draw(img, "RGBA")

        # Subtle rule-of-thirds guides & cinema matte border
        grid_col = (20, 184, 166, 38)
        draw.line([(w // 3, 0), (w // 3, h)], fill=grid_col, width=1)
        draw.line([(2 * w // 3, 0), (2 * w // 3, h)], fill=grid_col, width=1)
        draw.line([(0, h // 3), (w, h // 3)], fill=grid_col, width=1)
        draw.line([(0, 2 * h // 3), (w, 2 * h // 3)], fill=grid_col, width=1)

        # Stylized left / right blocking silhouettes reflecting 180-degree axis
        low_p = prompt.lower()
        is_prop = "hero prop" in low_p or "clean plate" in low_p
        is_scene_plate = "empty clean architectural scene plate" in low_p or "empty background environment" in low_p and "movie still" not in low_p
        is_turnaround = "3-angle character turnaround" in low_p
        if is_scene_plate:
            # Empty architectural environment grid (strictly 0 people)
            draw.rectangle([int(w * 0.14), int(h * 0.16), int(w * 0.86), int(h * 0.72)], outline=(20, 184, 166, 150), width=2)
            draw.line([(int(w * 0.14), int(h * 0.60)), (int(w * 0.86), int(h * 0.60))], fill=(245, 158, 11, 130), width=2)
        elif is_turnaround:
            # Three side-by-side turnaround silhouettes (0° Front | 90° Profile | 180° Back)
            hr = max(18, min(w, h) // 20)
            for frac, col in ((0.24, (16, 185, 129)), (0.50, (20, 184, 166)), (0.76, (245, 158, 11))):
                cx, cy = int(w * frac), int(h * 0.38)
                draw.ellipse([cx - hr, cy - hr, cx + hr, cy + hr], fill=(*col, 72), outline=(*col, 200), width=2)
                draw.rounded_rectangle(
                    [cx - int(hr * 1.2), cy + hr + 4, cx + int(hr * 1.2), cy + int(hr * 3.1)],
                    radius=14,
                    fill=(*col, 52),
                    outline=(*col, 150),
                    width=2,
                )
        elif is_prop:
            cx, cy = w // 2, int(h * 0.44)
            rad = min(w, h) // 7
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(16, 185, 129, 68), outline=(245, 158, 11, 210), width=3)
            draw.ellipse([cx - rad // 2, cy - rad // 2, cx + rad // 2, cy + rad // 2], outline=(20, 184, 166, 190), width=2)
        else:
            # Left subject silhouette (emerald rim)
            lx, ly = int(w * 0.31), int(h * 0.45)
            hr = max(22, min(w, h) // 16)
            draw.ellipse([lx - hr, ly - hr, lx + hr, ly + hr], fill=(16, 185, 129, 76), outline=(52, 211, 153, 185), width=2)
            draw.rounded_rectangle([lx - int(hr * 1.5), ly + hr + 4, lx + int(hr * 1.5), ly + int(hr * 3.4)], radius=18, fill=(16, 185, 129, 58), outline=(52, 211, 153, 140), width=2)

            if "character reference portrait" not in low_p:
                # Right subject silhouette (golden rim)
                rx, ry = int(w * 0.69), int(h * 0.46)
                draw.ellipse([rx - hr, ry - hr, rx + hr, ry + hr], fill=(245, 158, 11, 68), outline=(251, 191, 36, 185), width=2)
                draw.rounded_rectangle([rx - int(hr * 1.45), ry + hr + 4, rx + int(hr * 1.45), ry + int(hr * 3.35)], radius=18, fill=(245, 158, 11, 52), outline=(251, 191, 36, 140), width=2)

        # Optional reference image thumbnails in top-right corner
        valid_refs = [Path(p) for p in (ref_images or []) if p and Path(p).is_file()]
        thumb_x = w - 28
        for ref_p in valid_refs[:4]:
            try:
                with Image.open(ref_p) as rimg:
                    thumb = rimg.convert("RGB").resize((76, 46))
                thumb_x -= 82
                img.paste(thumb, (thumb_x, 22))
                draw.rectangle([thumb_x, 22, thumb_x + 76, 68], outline=(20, 184, 166, 220), width=2)
            except Exception:
                pass

        # Header badge & bottom storyboard slate
        font_badge = _load_font(max(16, h // 38), bold=True)
        font_body = _load_font(max(14, h // 46), bold=False)

        badge_text = f"FLOW STUDIO MOCK  •  {aspect_ratio}  •  {out_path.stem[:28]}"
        draw.rounded_rectangle([24, 20, min(w - 24, 520), 58], radius=8, fill=(5, 14, 11, 215), outline=(16, 185, 129, 200), width=2)
        draw.text((38, 28), badge_text, fill=(110, 231, 183, 255), font=font_badge)

        slate_top = int(h * 0.76)
        draw.rectangle([0, slate_top, w, h], fill=(5, 14, 11, 218))
        draw.line([(0, slate_top), (w, slate_top)], fill=(16, 185, 129, 190), width=2)

        wrapped = textwrap.wrap(prompt.strip(), width=max(38, w // 15))[:3]
        ty = slate_top + 16
        for line in wrapped:
            draw.text((28, ty), line, fill=(240, 253, 244, 245), font=font_body)
            ty += max(20, h // 32)

        draw.rectangle([2, 2, w - 3, h - 3], outline=(20, 184, 166, 120), width=2)
        img.save(out_path, format="PNG")
        return out_path

    async def _generate_image_via_mcp(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str,
        ref_images: list[Path] | None,
        settings: dict[str, Any],
        *,
        mcp_client: McpChromeDevToolsClient | None = None,
        account: dict[str, Any] | None = None,
    ) -> Path:
        if mcp_client is not None:
            mcp = mcp_client
        elif account is not None and not self._injected_mcp:
            mcp = await self._slot_ensure_mcp(self._get_slot(int(account["id"])), account, settings)
        else:
            mcp = await self._ensure_mcp()
        selectors = settings.get("flow_selectors") or DEFAULT_FLOW_SELECTORS
        tab = await self._select_or_open_tab(mcp, "labs.google|flow.google.com", FLOW_URL)
        snap = await mcp.take_snapshot()
        tab_url = str(tab.get("url") or "")
        is_gallery = "flow.google.com/project/" in tab_url.lower() or "flow.google.com/project/" in snap.lower()
        self.check_auth_or_challenge(
            url=tab_url,
            snapshot_text=snap,
            include_unusual_activity=(not is_gallery),
        )

        elements = parse_a11y_snapshot(snap)
        # Enter project workspace if currently on Flow landing/project list
        composer = find_snapshot_elements(
            elements, ("textbox", "searchbox"), selectors.get("composer_textarea", "")
        )
        if not composer:
            proj_btns = find_snapshot_elements(
                elements, ("button", "link"), selectors.get("project_button", "")
            )
            if proj_btns:
                await mcp.click(proj_btns[0]["uid"])
                await asyncio.sleep(2.0)
                snap = await mcp.take_snapshot()
                is_gallery2 = "flow.google.com/project/" in tab_url.lower() or "flow.google.com/project/" in snap.lower()
                self.check_auth_or_challenge(
                    snapshot_text=snap,
                    include_unusual_activity=(not is_gallery2),
                )
                elements = parse_a11y_snapshot(snap)

        # Clear stale attachments / composer text from previous shots before configuring next shot
        await self._reset_flow_composer(mcp, selectors)
        await self._ensure_flow_agent_mode_off(mcp)

        # Switch to Image mode + aspect ratio + x1 output inside Flow settings popover
        settings_btns = find_snapshot_elements(
            elements, ("button", "combobox"), selectors.get("settings_button", "Điều kiện kích hoạt cài đặt|Settings")
        )
        if settings_btns:
            try:
                await mcp.click(settings_btns[0]["uid"])
                await asyncio.sleep(0.4)
                snap_s = await mcp.take_snapshot()
                cur_els = parse_a11y_snapshot(snap_s)
                img_radios = find_snapshot_elements(cur_els, ("radio", "tab", "menuitem"), selectors.get("mode_image", "Hình ảnh|Image"))
                if img_radios and not img_radios[0].get("checked"):
                    await mcp.click(img_radios[0]["uid"])
                    await asyncio.sleep(0.3)
                    cur_els = parse_a11y_snapshot(await mcp.take_snapshot())
                ar_radios = find_snapshot_elements(cur_els, ("radio", "button", "option"), aspect_ratio)
                if ar_radios and not ar_radios[0].get("checked"):
                    await mcp.click(ar_radios[0]["uid"])
                    await asyncio.sleep(0.2)
                x1_radios = [
                    el for el in cur_els
                    if str(el.get("role", "")).lower() == "radio"
                    and str(el.get("name", "")).strip().lower() in ("x1", "1", "1 output")
                ]
                if x1_radios and not x1_radios[0].get("checked"):
                    await mcp.click(x1_radios[0]["uid"])
                    await asyncio.sleep(0.2)
                await mcp.click(settings_btns[0]["uid"])
                await asyncio.sleep(0.3)
            except Exception:
                pass
        else:
            await self._try_switch_flow_mode(mcp, elements, selectors.get("mode_switcher", ""), selectors.get("mode_image", ""))
            await self._try_select_aspect_ratio(mcp, aspect_ratio, selectors)

        # Upload reference images if provided
        max_refs = max(1, min(6, int(settings.get("max_ingredients") or 4)))
        valid_refs = [Path(p) for p in (ref_images or []) if p and Path(p).is_file()][:max_refs]
        if valid_refs:
            await self._upload_refs_to_flow(mcp, valid_refs, selectors)

        # Record existing image URLs before clicking Generate
        baseline_urls = await self._collect_dom_media_urls(mcp, kind="image")

        snap = await mcp.take_snapshot()
        elements = parse_a11y_snapshot(snap)
        composer = find_snapshot_elements(
            elements, ("textbox", "searchbox"), selectors.get("composer_textarea", "")
        ) or [e for e in elements if str(e.get("role", "")).lower() == "textbox" and not e.get("disabled")]
        if not composer:
            raise FlowControllerError("Không tìm thấy ô nhập prompt trên Google Flow.")

        await mcp.fill(composer[0]["uid"], prompt)
        if valid_refs:
            await self._verify_pre_generate_guard(
                mcp,
                kind="image",
                require_attachment=True,
                min_attachments=len(valid_refs),
                first_frame_slot=False,
                aspect_ratio=aspect_ratio,
                selectors=selectors,
            )
        await self._click_flow_generate(mcp, selectors)

        self.hub.log(f"Đang chờ Google Flow kết xuất hình ảnh ({out_path.name})...", level="info")
        img_bytes = await self._poll_new_media_bytes(
            mcp,
            kind="image",
            baseline_urls=baseline_urls,
            timeout_sec=120.0,
        )
        out_path.write_bytes(img_bytes)
        return out_path

    # ------------------------------------------------------------------
    # 3. Video Clip Generation (MCP Google Flow Veo | Mock FFmpeg H.264+AAC)
    # ------------------------------------------------------------------

    async def generate_clip(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str = "16:9",
        first_frame: Path | None = None,
        ref_images: list[Path] | None = None,
        duration_sec: int = 8,
        allow_quota_rotation: bool = True,
        last_frame: Path | None = None,
    ) -> Path:
        """Generate an 8-second Veo video clip with spoken Vietnamese lip-sync audio."""
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        settings = self.db.get_settings()
        mode = str(settings.get("mode") or "mcp").lower()

        if mode == "mock":
            await asyncio.to_thread(
                self._render_mock_clip_mp4,
                prompt,
                target,
                aspect_ratio,
                first_frame,
                ref_images,
                max(2, int(duration_sec or 8)),
            )
            return target

        return await self._run_via_account_pool(
            "clip",
            lambda acc, slot: self._call_with_optional_slot(
                self._generate_clip_via_mcp,
                prompt=prompt,
                out_path=target,
                aspect_ratio=aspect_ratio,
                first_frame=first_frame,
                ref_images=ref_images,
                duration_sec=max(4, int(duration_sec or 8)),
                settings=settings,
                mcp_client=(slot.mcp if slot is not None else self._mcp),
                account=acc,
                last_frame=last_frame,
            ),
            allow_quota_rotation=allow_quota_rotation,
        )

    @staticmethod
    def _synthesize_speech_cadence_wav(wav_path: Path, prompt: str, duration_sec: int) -> None:
        """Synthesize natural syllable-cadence audio tone + room air for mock MP4 clips."""
        sr = 44100
        total_samples = int(sr * duration_sec)
        t = np.linspace(0.0, float(duration_sec), total_samples, endpoint=False, dtype=np.float32)

        low_p = prompt.lower()
        has_speech = "no spoken dialogue" not in low_p
        digest = hashlib.md5(prompt.encode("utf-8")).digest()

        # Focus gender pitch detection on voice/dialogue segment first if present
        voice_focus = low_p
        for marker in ("voice:", "spoken dialogue", "dialogue:", "speaks"):
            pos = low_p.find(marker)
            if pos >= 0:
                voice_focus = low_p[max(0, pos - 40):]
                break

        has_female = bool(re.search(r"\bfemale\b|giọng nữ|\bbright\b|\bsoprano\b|\blinh\b", voice_focus))
        has_male = bool(re.search(r"\bmale\b|giọng nam|\bbaritone\b|\btenor\b|\bminh\b", voice_focus))
        if has_female and not has_male:
            f0 = 195.0 + (digest[0] % 40)
        elif has_male and not has_female:
            f0 = 115.0 + (digest[0] % 45)
        else:
            f0 = 155.0 + (digest[0] % 85)

        # Gentle room tone bed
        rng = np.random.default_rng(int.from_bytes(digest[:4], "little"))
        signal = rng.normal(0.0, 0.004, size=total_samples).astype(np.float32)

        if has_speech:
            # Speech-like 4.2 Hz syllable envelope active between 0.35s and duration - 0.45s
            syllable_env = np.clip(np.sin(2.0 * math.pi * 4.2 * t) * 0.65 + 0.35, 0.0, 1.0)
            phrase_gate = ((t >= 0.35) & (t <= max(0.8, duration_sec - 0.45))).astype(np.float32)
            # Short pause mid-clip for natural conversational breathing
            mid = duration_sec * 0.52
            breath_mask = np.where((t > mid - 0.22) & (t < mid + 0.22), 0.08, 1.0).astype(np.float32)
            env = syllable_env * phrase_gate * breath_mask

            vib_freq = 5.3
            vib_depth = 0.012
            phase = 2.0 * math.pi * f0 * (
                t - (vib_depth / (2.0 * math.pi * vib_freq)) * np.cos(2.0 * math.pi * vib_freq * t)
            )
            voice = (
                0.55 * np.sin(phase)
                + 0.28 * np.sin(2.0 * phase)
                + 0.12 * np.sin(3.0 * phase)
            ).astype(np.float32)
            signal = signal + 0.16 * env * voice

        # Smooth fade-in / fade-out to avoid clicks
        fade_len = min(int(0.05 * sr), total_samples // 4)
        if fade_len > 0:
            fade = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
            signal[:fade_len] *= fade
            signal[-fade_len:] *= fade[::-1]

        stereo = np.stack([signal, signal], axis=-1)
        pcm16 = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)

        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm16.tobytes())

    def _render_mock_clip_mp4(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str,
        first_frame: Path | None,
        ref_images: list[Path] | None,
        duration_sec: int,
    ) -> Path:
        """Encode a valid H.264 + AAC MP4 clip from first_frame (or Pillow card) + WAV."""
        ffmpeg_exe = _find_ffmpeg_exe()
        w, h = _resolution_for_ratio(aspect_ratio)

        with tempfile.TemporaryDirectory(prefix="flow_mock_clip_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            frame_png = tmp_root / "frame.png"
            audio_wav = tmp_root / "speech.wav"

            if first_frame is not None and Path(first_frame).is_file():
                with Image.open(first_frame) as src_img:
                    resized = src_img.convert("RGB").resize((w, h))
                    resized.save(frame_png, format="PNG")
            else:
                self._render_mock_storyboard_png(prompt, frame_png, aspect_ratio, ref_images)

            self._synthesize_speech_cadence_wav(audio_wav, prompt, duration_sec)

            cmd = [
                ffmpeg_exe,
                "-y",
                "-loop",
                "1",
                "-framerate",
                "24",
                "-i",
                str(frame_png),
                "-i",
                str(audio_wav),
                "-t",
                str(duration_sec),
                "-r",
                "24",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "stillimage",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
                raise FlowControllerError(
                    f"FFmpeg lỗi khi dựng clip mô phỏng ({proc.returncode}): {proc.stderr[-500:]}"
                )

        return out_path

    async def _generate_clip_via_mcp(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str,
        first_frame: Path | None,
        ref_images: list[Path] | None,
        duration_sec: int,
        settings: dict[str, Any],
        *,
        mcp_client: McpChromeDevToolsClient | None = None,
        account: dict[str, Any] | None = None,
        last_frame: Path | None = None,
    ) -> Path:
        if mcp_client is not None:
            mcp = mcp_client
        elif account is not None and not self._injected_mcp:
            mcp = await self._slot_ensure_mcp(self._get_slot(int(account["id"])), account, settings)
        else:
            mcp = await self._ensure_mcp()
        selectors = settings.get("flow_selectors") or DEFAULT_FLOW_SELECTORS
        tab = await self._select_or_open_tab(mcp, "labs.google|flow.google.com", FLOW_URL)
        snap = await mcp.take_snapshot()
        tab_url = str(tab.get("url") or "")
        is_gallery = "flow.google.com/project/" in tab_url.lower() or "flow.google.com/project/" in snap.lower()
        self.check_auth_or_challenge(
            url=tab_url,
            snapshot_text=snap,
            include_unusual_activity=(not is_gallery),
        )

        elements = parse_a11y_snapshot(snap)
        composer = find_snapshot_elements(
            elements, ("textbox", "searchbox"), selectors.get("composer_textarea", "")
        )
        if not composer:
            proj_btns = find_snapshot_elements(
                elements, ("button", "link"), selectors.get("project_button", "")
            )
            if proj_btns:
                await mcp.click(proj_btns[0]["uid"])
                await asyncio.sleep(2.0)
                snap = await mcp.take_snapshot()
                is_gallery2 = "flow.google.com/project/" in tab_url.lower() or "flow.google.com/project/" in snap.lower()
                self.check_auth_or_challenge(
                    snapshot_text=snap,
                    include_unusual_activity=(not is_gallery2),
                )
                elements = parse_a11y_snapshot(snap)

        await self._reset_flow_composer(mcp, selectors)
        await self._ensure_flow_agent_mode_off(mcp)

        has_first = first_frame is not None and Path(first_frame).is_file()
        has_last = last_frame is not None and Path(last_frame).is_file()
        max_refs = max(1, min(6, int(settings.get("max_ingredients") or 6)))
        valid_refs = [Path(p) for p in (ref_images or []) if p and Path(p).is_file()]
        ref_mode_cfg = str(settings.get("video_ref_mode") or "").strip().lower()
        expected_outputs = max(1, min(4, int(settings.get("outputs_count") or 1)))
        force_upload = bool(settings.get("force_upload", False))

        if last_frame is not None and not has_first:
            raise FlowControllerError(
                "Xung đột chế độ khung hình trên Google Flow Web: last_frame yêu cầu phải có first_frame."
            )
        if has_last and int(duration_sec or 8) > 10:
            raise FlowControllerError(
                f"Google Flow Web Start+End Frames chỉ hỗ trợ tối đa 10 giây (nhận {duration_sec}s)."
            )

        # Strict Flow slot discipline:
        # Frames to Video accepts First/End frames ONLY; Ingredients to Video accepts 1..6 reference assets.
        if ref_mode_cfg == "auto":
            if (has_first or has_last) and valid_refs:
                raise FlowControllerError(
                    "Xung đột chế độ tham chiếu trên Google Flow Web: không thể đồng thời nạp cả "
                    "first_frame lẫn ref_images ở chế độ 'auto'. Hãy chọn rõ video_ref_mode='frames', "
                    "video_ref_mode='ingredients', hoặc dùng Gemini Omni API."
                )
            if has_first and first_frame is not None:
                target_mode_kind = "frames"
                target_mode_hint = selectors.get("mode_frames", "Frames to Video|Khung hình")
                uploads = [Path(first_frame)]
                use_first_frame_slot = True
            elif valid_refs:
                target_mode_kind = "ingredients"
                target_mode_hint = selectors.get("mode_ingredients", "Ingredients to Video|Thành phần")
                uploads = valid_refs[:max_refs]
                use_first_frame_slot = False
            else:
                target_mode_kind = "text"
                target_mode_hint = selectors.get("mode_text_to_video", "Text to Video")
                uploads = []
                use_first_frame_slot = False
        elif ref_mode_cfg == "ingredients":
            if has_first or has_last:
                raise FlowControllerError(
                    "Xung đột chế độ tham chiếu trên Google Flow Web: chế độ 'ingredients' không nhận first_frame/last_frame."
                )
            if valid_refs:
                target_mode_kind = "ingredients"
                target_mode_hint = selectors.get("mode_ingredients", "Ingredients to Video|Thành phần")
                uploads = valid_refs[:max_refs]
                use_first_frame_slot = False
            else:
                target_mode_kind = "text"
                target_mode_hint = selectors.get("mode_text_to_video", "Text to Video")
                uploads = []
                use_first_frame_slot = False
        elif ref_mode_cfg == "frames":
            if valid_refs:
                raise FlowControllerError(
                    "Xung đột chế độ tham chiếu trên Google Flow Web: chế độ 'frames' không nhận ref_images."
                )
            if has_first and first_frame is not None:
                target_mode_kind = "frames"
                target_mode_hint = selectors.get("mode_frames", "Frames to Video|Khung hình")
                uploads = [Path(first_frame)]
                use_first_frame_slot = True
            else:
                target_mode_kind = "text"
                target_mode_hint = selectors.get("mode_text_to_video", "Text to Video")
                uploads = []
                use_first_frame_slot = False
        elif has_first and first_frame is not None:
            target_mode_kind = "frames"
            target_mode_hint = selectors.get("mode_frames", "Frames to Video|Khung hình")
            uploads = [Path(first_frame)]
            use_first_frame_slot = True
        elif valid_refs:
            target_mode_kind = "ingredients"
            target_mode_hint = selectors.get("mode_ingredients", "Ingredients to Video|Thành phần")
            uploads = valid_refs[:max_refs]
            use_first_frame_slot = False
        else:
            target_mode_kind = "text"
            target_mode_hint = selectors.get("mode_text_to_video", "Text to Video")
            uploads = []
            use_first_frame_slot = False

        end_frame_path = (
            Path(last_frame)
            if (target_mode_kind == "frames" and has_last and last_frame is not None)
            else None
        )
        use_end_frame_slot = end_frame_path is not None

        # Configure & strictly verify Video + Mode + Aspect Ratio + Model + Resolution + Outputs xN + Duration inside popover
        settings_btns = find_snapshot_elements(
            elements, ("button", "combobox"), selectors.get("settings_button", "Điều kiện kích hoạt cài đặt|Settings")
        )
        verified_popover: dict[str, Any] | None = None
        if settings_btns:
            verified_popover = await self._configure_and_verify_video_popover(
                mcp,
                settings_btns[0]["uid"],
                selectors,
                target_mode_kind=target_mode_kind,
                target_mode_hint=target_mode_hint,
                aspect_ratio=aspect_ratio,
                expected_outputs=expected_outputs,
                duration_sec=duration_sec,
            )
        else:
            await self._try_switch_flow_mode(mcp, elements, selectors.get("mode_switcher", ""), target_mode_hint)
            await self._try_configure_flow_veo_settings(mcp, elements, selectors, duration_sec)
            await self._try_select_aspect_ratio(mcp, aspect_ratio, selectors)

        if uploads:
            await self._upload_refs_to_flow(
                mcp,
                uploads,
                selectors,
                first_frame_slot=use_first_frame_slot,
                force_upload=force_upload,
            )
        if end_frame_path is not None:
            await self._upload_refs_to_flow(
                mcp,
                [end_frame_path],
                selectors,
                first_frame_slot=False,
                end_frame_slot=True,
                force_upload=force_upload,
            )

        await self._ensure_video_gallery_tab(mcp)
        baseline_urls = await self._collect_dom_media_urls(mcp, kind="video")
        baseline_tiles = await self._snapshot_video_tiles(mcp)

        snap = await mcp.take_snapshot()
        elements = parse_a11y_snapshot(snap)
        composer = find_snapshot_elements(
            elements, ("textbox", "searchbox"), selectors.get("composer_textarea", "")
        ) or [e for e in elements if str(e.get("role", "")).lower() == "textbox" and not e.get("disabled")]
        if not composer:
            raise FlowControllerError("Không tìm thấy ô nhập prompt tạo video trên Google Flow.")

        await mcp.fill(composer[0]["uid"], prompt)
        # Ensure ProseMirror/Angular composer registers input and enables Generate button
        sync_pm_js = f"""() => {{
            const pm = document.querySelector('.ProseMirror, [role="textbox"][contenteditable="true"]');
            if (!pm) return 'NO_PM';
            const target = {json.dumps(prompt)};
            if (!(pm.innerText || '').trim()) {{
                pm.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                document.execCommand('insertText', false, target);
            }}
            pm.dispatchEvent(new Event('input', {{ bubbles: true }}));
            pm.dispatchEvent(new Event('change', {{ bubbles: true }}));
            pm.dispatchEvent(new InputEvent('input', {{ inputType: 'insertText', data: ' ', bubbles: true, cancelable: true }}));
            pm.dispatchEvent(new KeyboardEvent('keydown', {{ key: ' ', keyCode: 32, bubbles: true }}));
            pm.dispatchEvent(new KeyboardEvent('keyup', {{ key: ' ', keyCode: 32, bubbles: true }}));
            const gen = document.querySelector('button[aria-label="Bắt đầu tạo"], button[aria-label*="Generate" i]');
            return gen && gen.disabled ? 'GEN_DISABLED' : 'OK';
        }}"""
        try:
            await mcp.evaluate_script(sync_pm_js)
            await asyncio.sleep(0.25)
        except Exception:
            pass
        total_attachments = len(uploads) + (1 if use_end_frame_slot else 0)
        await self._verify_pre_generate_guard(
            mcp,
            kind="video",
            require_attachment=bool(total_attachments),
            min_attachments=total_attachments,
            first_frame_slot=use_first_frame_slot,
            end_frame_slot=use_end_frame_slot,
            aspect_ratio=aspect_ratio,
            selectors=selectors,
            expected_outputs=expected_outputs,
            target_mode_kind=target_mode_kind,
            verified_popover=verified_popover,
        )
        await self._click_flow_generate(mcp, selectors)

        self.hub.log(
            f"Đang chờ Google Flow Veo kết xuất clip {duration_sec}s ({out_path.name})...",
            level="info",
        )
        video_bytes = await self._poll_new_media_bytes(
            mcp,
            kind="video",
            baseline_urls=baseline_urls,
            timeout_sec=240.0,
            baseline_tiles=baseline_tiles,
        )
        out_path.write_bytes(video_bytes)
        return out_path

    # ------------------------------------------------------------------
    # Shared Google Flow DOM / Media Helpers
    # ------------------------------------------------------------------

    async def _ensure_flow_agent_mode_off(
        self,
        mcp: McpChromeDevToolsClient,
    ) -> bool:
        """PRE-RENDER HARD GATE: enforce Google Flow Agent ('Tác nhân Flow') mode is 100% OFF.

        If Agent mode toggle is active (aria-pressed='true' or spark icon),
        clicks it to turn it off and closes any open agent side panel.
        Raises FlowControllerError if Agent mode cannot be disabled.
        """
        agent_js = """(() => {
            const agentBtn = document.querySelector(
                'button[aria-label*="Tác nhân Flow" i], button[aria-label*="Flow Agent" i], button[aria-label*="Tác nhân" i], button.switch:has([class*="spark"])'
            );
            if (!agentBtn) return {found: false, ok: true};
            const isPressed = agentBtn.getAttribute('aria-pressed') === 'true';
            const isChecked = agentBtn.getAttribute('aria-checked') === 'true' ||
                agentBtn.classList.contains('mat-mdc-slide-toggle-checked');
            const iconText = (agentBtn.innerText || '').trim().toLowerCase();
            const isOn = isPressed || isChecked || (iconText === 'spark' || iconText === 'sparkle');
            if (isOn) {
                agentBtn.click();
                return {found: true, was_on: true, turned_off: true};
            }
            return {found: true, was_on: false, ok: true};
        })()"""
        try:
            raw = await mcp.evaluate_script(agent_js)
            cleaned = self._unwrap_eval_string(raw)
            if cleaned and cleaned.startswith("{"):
                st = json.loads(cleaned)
                if st.get("was_on"):
                    self.hub.log(
                        "PRE-RENDER HARD GATE: Phát hiện Flow Agent (Tác nhân Flow) đang BẬT. Đã tự động tắt trước khi tạo.",
                        level="warning",
                    )
                    await asyncio.sleep(0.3)
                    raw2 = await mcp.evaluate_script(agent_js)
                    cleaned2 = self._unwrap_eval_string(raw2)
                    if cleaned2 and cleaned2.startswith("{"):
                        st2 = json.loads(cleaned2)
                        if st2.get("was_on"):
                            raise FlowControllerError(
                                "PRE-RENDER HARD GATE: Không thể tắt chế độ Tác nhân Flow (Flow Agent)! "
                                "Đã chặn toàn bộ tiến trình tạo để tuân thủ quy định an toàn tuyệt đối."
                            )
            return True
        except FlowControllerError:
            raise
        except Exception as exc:
            self.hub.log(f"Kiểm tra Agent toggle: {exc}", level="debug")
            return True

    async def _reset_flow_composer(
        self,
        mcp: McpChromeDevToolsClient,
        selectors: dict[str, str],
    ) -> None:
        """Remove stale attached frame/ingredient chips and clear composer text between shots."""
        clear_dom_js = """() => {
            const box = document.querySelector('.ProseMirror, [role="textbox"][contenteditable="true"], textarea:not(.g-recaptcha-response), [role="textbox"]');
            let removed = 0;
            // Remove existing Flow ingredient chips cleanly (supporting legacy and new Flow UI)
            const chips = document.querySelectorAll('flow-ingredient-chip, flow-image-ingredient-chip, .reference-ingredient-chip');
            chips.forEach((chip) => {
                const btn = chip.querySelector('button, .hover-icon-overlay, mat-icon, button[aria-label*="xóa" i], button[aria-label*="remove" i]');
                if (btn) { btn.click(); removed++; }
            });
            if (box) {
                if ('value' in box) {
                    box.value = '';
                } else {
                    box.focus();
                    try {
                        document.execCommand('selectAll', false, null);
                        document.execCommand('delete', false, null);
                    } catch (_) {
                        box.textContent = '';
                    }
                }
                box.dispatchEvent(new Event('input', { bubbles: true }));
                box.dispatchEvent(new Event('change', { bubbles: true }));

                let scope = box.closest('form') || box.parentElement;
                for (let step = 0; step < 3 && scope && scope.parentElement; step++) {
                    if (scope.querySelectorAll('img, button').length >= 2) break;
                    scope = scope.parentElement;
                }
                if (scope) {
                    const rmBtns = scope.querySelectorAll(
                        'button[aria-label*="remove" i], button[aria-label*="clear" i], button[aria-label*="delete" i], ' +
                        'button[aria-label*="xóa" i], button[aria-label*="gỡ" i], button[data-testid*="remove" i]'
                    );
                    for (const btn of rmBtns) {
                        const lbl = (btn.getAttribute('aria-label') || btn.innerText || '').toLowerCase();
                        if (/generate|create|send|submit|run|tạo|gửi/.test(lbl)) continue;
                        if (btn.offsetParent !== null) {
                            btn.click();
                            removed += 1;
                        }
                    }
                }
            }
            return removed;
        }"""
        try:
            await mcp.evaluate_script(clear_dom_js)
        except Exception:
            pass

        clear_hints = selectors.get(
            "clear_attachment_button",
            "Xoá câu lệnh|Xóa câu lệnh|Clear prompt|Remove image|Remove frame|Remove ingredient|Remove attachment|Clear attachment|Xóa ảnh|Gỡ ảnh",
        )
        if clear_hints:
            for _ in range(4):
                try:
                    snap = await mcp.take_snapshot()
                    elements = parse_a11y_snapshot(snap)
                    rm_btns = find_snapshot_elements(elements, ("button",), clear_hints)
                    if not rm_btns:
                        break
                    await mcp.click(rm_btns[0]["uid"])
                    await asyncio.sleep(0.35)
                except Exception:
                    break

    @staticmethod
    def _matches_any_hint(text: str, hints: str) -> bool:
        low = (text or "").strip().lower()
        if not low:
            return False
        tokens = [tok.strip().lower() for tok in (hints or "").split("|") if tok.strip()]
        return any(tok in low for tok in tokens)

    async def _read_video_popover_state(
        self,
        mcp: McpChromeDevToolsClient,
        fallback_els: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Read live checked radios, duration, and selected model text directly from Flow settings popover."""
        read_js = """() => {
            const overlay = document.querySelector('.cdk-overlay-container, flow-prompt-box-settings');
            if (!overlay) return JSON.stringify({open: false});
            const radios = Array.from(overlay.querySelectorAll('[role="radio"], [role="tab"]'))
                .map(el => ({
                    role: el.getAttribute('role') || '',
                    text: (el.innerText || el.getAttribute('aria-label') || '').trim(),
                    checked: el.getAttribute('aria-checked') === 'true' || el.getAttribute('aria-selected') === 'true'
                }));
            const modelBtn = Array.from(overlay.querySelectorAll('button, [role="combobox"]')).find(el => {
                const a = (el.getAttribute('aria-label') || '').toLowerCase();
                return a.includes('chọn nhóm mô hình') || a.includes('model family') || a.includes('select model');
            });
            const modelText = modelBtn ? (modelBtn.innerText || modelBtn.textContent || '').replace(/arrow_drop_down/gi, '').trim() : '';
            const sliderInput = overlay.querySelector('mat-slider.duration-slider input, input[aria-label*="Độ dài"], input[aria-label*="Duration"]');
            const sliderVal = sliderInput ? parseInt(sliderInput.value, 10) : null;
            const durationSec = (sliderVal !== null && !isNaN(sliderVal)) ? sliderVal + 3 : null;
            return JSON.stringify({
                open: radios.length > 0 || Boolean(modelBtn),
                radios,
                modelText,
                durationSec
            });
        }"""
        try:
            raw = await mcp.evaluate_script(read_js)
            cleaned = self._unwrap_eval_string(raw)
            if cleaned and cleaned.startswith("{"):
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict) and parsed.get("open"):
                    return parsed
        except Exception:
            pass

        # Fallback to parsed accessibility snapshot (supports unit tests / non-CDK UIs)
        els = fallback_els or []
        radios = [
            {
                "role": str(el.get("role", "")),
                "text": str(el.get("name") or el.get("text") or "").strip(),
                "checked": bool(el.get("checked")),
            }
            for el in els
            if str(el.get("role", "")).lower() in ("radio", "tab")
        ]
        model_btns = find_snapshot_elements(
            els, ("button", "combobox"), "Chọn nhóm mô hình|Model family|Select model"
        )
        model_text = ""
        if model_btns:
            model_text = str(model_btns[0].get("text") or model_btns[0].get("value") or model_btns[0].get("name") or "").strip()
        slider_els = [
            el for el in els
            if str(el.get("role", "")).lower() == "slider" or "độ dài" in str(el.get("name", "")).lower()
        ]
        duration_sec = None
        if slider_els:
            try:
                v = slider_els[0].get("value")
                if v is not None:
                    duration_sec = int(v) + 3
            except Exception:
                pass
        return {
            "open": bool(radios or model_btns),
            "radios": radios,
            "modelText": model_text,
            "durationSec": duration_sec,
        }

    def _evaluate_popover_mismatches(
        self,
        state: dict[str, Any],
        *,
        target_mode_kind: str,
        target_mode_hint: str,
        aspect_ratio: str,
        veo_hints: str,
        res_hint: str,
        expected_outputs: int,
        expected_duration_sec: int | None = None,
    ) -> dict[str, Any]:
        """Compare live popover controls against all required video settings."""
        radios = state.get("radios") or []
        checked_texts = [str(r.get("text") or "").strip() for r in radios if r.get("checked")]
        all_texts = [str(r.get("text") or "").strip() for r in radios]
        model_text = str(state.get("modelText") or "").strip()
        mismatches: list[str] = []

        # 1. Video mode radio
        has_video_radio = any("video" in t.lower() for t in all_texts)
        video_ok = (not has_video_radio) or any("video" in t.lower() for t in checked_texts)
        if not video_ok:
            mismatches.append("mode=Video chưa được chọn")

        # 2. Reference sub-mode (Frames vs Ingredients; text-to-video works on either when 0 attachments)
        mode_ok = True
        if target_mode_kind in ("frames", "ingredients"):
            has_sub_radio = any(self._matches_any_hint(t, target_mode_hint) for t in all_texts)
            if has_sub_radio:
                mode_ok = any(self._matches_any_hint(t, target_mode_hint) for t in checked_texts)
                if not mode_ok:
                    mismatches.append(f"ref_mode={target_mode_kind} chưa khớp (checked={checked_texts})")
            else:
                mode_ok = False
                mismatches.append(f"không tìm thấy radio cho ref_mode={target_mode_kind}")

        # 3. Aspect ratio
        ar_clean = (aspect_ratio or "16:9").strip().lower()
        has_ar_radio = any(ar_clean in t.lower() for t in all_texts)
        ratio_ok = any(ar_clean in t.lower() for t in checked_texts) if has_ar_radio else True
        if has_ar_radio and not ratio_ok:
            mismatches.append(f"aspect_ratio={aspect_ratio} chưa được chọn")

        # 4. Model
        model_ok = True
        if model_text and veo_hints:
            model_ok = self._matches_any_hint(model_text, veo_hints)
            if not model_ok:
                mismatches.append(f"model={model_text!r} không khớp yêu cầu ({veo_hints!r})")

        # 5. Resolution (strict: if requested resolution isn't checked or unavailable, block!)
        res_clean = (res_hint or "").strip().lower()
        res_ok = True
        if res_clean:
            has_any_res = any(any(k in t.lower() for k in ("360p", "720p", "1080p", "4k")) for t in all_texts)
            if has_any_res:
                res_ok = any(res_clean in t.lower() for t in checked_texts)
                if not res_ok:
                    avail = [t.replace("\n", " ") for t in all_texts if any(k in t.lower() for k in ("360p", "720p", "1080p", "4k"))]
                    mismatches.append(f"resolution={res_hint} chưa khớp (hiện có: {avail}, checked={checked_texts})")

        # 6. Outputs count (x1..x4)
        exp_tag = f"x{expected_outputs}"
        has_out_radios = any(re.search(r"\bx[1-4]\b", t.lower()) for t in all_texts)
        out_ok = True
        if has_out_radios:
            out_ok = any(
                t.strip().lower() in (exp_tag, str(expected_outputs), f"{expected_outputs} output")
                or re.search(rf"\b{re.escape(exp_tag)}\b", t.lower())
                for t in checked_texts
            )
            if not out_ok:
                mismatches.append(f"outputs={exp_tag} chưa được chọn (checked={checked_texts})")

        # 7. Duration (Omni 1.2: 3..15s)
        dur_val = state.get("durationSec")
        dur_ok = True
        if expected_duration_sec is not None and 3 <= expected_duration_sec <= 15:
            if dur_val is not None:
                dur_ok = dur_val == expected_duration_sec
                if not dur_ok:
                    mismatches.append(f"duration={dur_val}s chưa khớp yêu cầu ({expected_duration_sec}s)")

        return {
            "open": bool(state.get("open")),
            "video_ok": video_ok,
            "mode_ok": mode_ok,
            "ratio_ok": ratio_ok,
            "model_ok": model_ok,
            "resolution_ok": res_ok,
            "outputs_ok": out_ok,
            "duration_ok": dur_ok,
            "duration_sec": dur_val,
            "model_text": model_text,
            "checked": checked_texts,
            "mismatches": mismatches,
        }

    async def _configure_and_verify_video_popover(
        self,
        mcp: McpChromeDevToolsClient,
        settings_btn_uid: str,
        selectors: dict[str, str],
        *,
        target_mode_kind: str,
        target_mode_hint: str,
        aspect_ratio: str,
        expected_outputs: int = 1,
        duration_sec: int = 8,
        max_attempts: int = 2,
    ) -> dict[str, Any]:
        """Configure and strictly verify all video settings inside Flow's settings popover."""
        await self._ensure_flow_agent_mode_off(mcp)
        veo_hints = selectors.get("veo_audio_model", "Omni 1.2 Flash|Omni 1.2|Veo 3.1")
        res_hint = str(selectors.get("video_resolution", "360p")).strip()
        exp_out_tag = f"x{expected_outputs}"
        popover_opened = False
        last_eval: dict[str, Any] = {"open": False, "mismatches": []}

        try:
            await mcp.click(settings_btn_uid)
            popover_opened = True
            await asyncio.sleep(0.45)

            for attempt in range(max_attempts):
                cur_els = parse_a11y_snapshot(await mcp.take_snapshot())

                # 1. Video mode
                vid_radios = find_snapshot_elements(cur_els, ("radio", "tab"), "Video")
                if vid_radios and not vid_radios[0].get("checked"):
                    await mcp.click(vid_radios[0]["uid"])
                    await asyncio.sleep(0.35)
                    cur_els = parse_a11y_snapshot(await mcp.take_snapshot())

                # 2. Sub-mode (Khung hình / Thành phần)
                if target_mode_kind in ("frames", "ingredients"):
                    sub_radios = find_snapshot_elements(cur_els, ("radio", "tab", "menuitem"), target_mode_hint)
                    if sub_radios and not sub_radios[0].get("checked"):
                        await mcp.click(sub_radios[0]["uid"])
                        await asyncio.sleep(0.3)
                        cur_els = parse_a11y_snapshot(await mcp.take_snapshot())

                # 3. Aspect ratio
                ar_radios = find_snapshot_elements(cur_els, ("radio", "button", "option"), aspect_ratio)
                if ar_radios and not ar_radios[0].get("checked"):
                    await mcp.click(ar_radios[0]["uid"])
                    await asyncio.sleep(0.25)
                    cur_els = parse_a11y_snapshot(await mcp.take_snapshot())

                # 4. Model selection (only open model menu if current button text doesn't match target)
                pre_state = await self._read_video_popover_state(mcp, fallback_els=cur_els)
                cur_model_text = str(pre_state.get("modelText") or "")
                model_family_btns = find_snapshot_elements(
                    cur_els, ("button", "combobox"), "Chọn nhóm mô hình|Model family|Select model"
                )
                if model_family_btns and not self._matches_any_hint(cur_model_text, veo_hints):
                    await mcp.click(model_family_btns[0]["uid"])
                    await asyncio.sleep(0.4)
                    menu_els = parse_a11y_snapshot(await mcp.take_snapshot())
                    model_opts = find_snapshot_elements(
                        menu_els, ("menuitem", "menuitemradio", "option", "radio", "button"), veo_hints
                    )
                    if model_opts:
                        await mcp.click(model_opts[0]["uid"])
                        await asyncio.sleep(0.4)
                        cur_els = parse_a11y_snapshot(await mcp.take_snapshot())

                # 5. Resolution
                if res_hint:
                    res_opts = find_snapshot_elements(cur_els, ("radio", "option", "menuitem", "button"), res_hint)
                    if res_opts and not res_opts[0].get("checked"):
                        await mcp.click(res_opts[0]["uid"])
                        await asyncio.sleep(0.25)
                        cur_els = parse_a11y_snapshot(await mcp.take_snapshot())

                # 6. Outputs count (x1..x4)
                out_radios = [
                    el for el in cur_els
                    if str(el.get("role", "")).lower() == "radio"
                    and (
                        str(el.get("name", "")).strip().lower() in (exp_out_tag, str(expected_outputs), f"{expected_outputs} output")
                        or re.search(rf"\b{re.escape(exp_out_tag)}\b", str(el.get("name", "")).lower())
                    )
                ]
                if out_radios and not out_radios[0].get("checked"):
                    await mcp.click(out_radios[0]["uid"])
                    await asyncio.sleep(0.25)
                    cur_els = parse_a11y_snapshot(await mcp.take_snapshot())

                # 7. Duration slider (3..15s)
                if 3 <= int(duration_sec) <= 15:
                    set_slider_js = f"""() => {{
                        const input = document.querySelector('mat-slider.duration-slider input, input[aria-label*="Độ dài"], input[aria-label*="Duration"]');
                        if (!input) return false;
                        const target = String(Math.max(0, Math.min(12, {int(duration_sec)} - 3)));
                        if (input.value !== target) {{
                            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
                            if (setter) setter.call(input, target);
                            else input.value = target;
                            input.dispatchEvent(new Event('input', {{ bubbles: true }}));
                            input.dispatchEvent(new Event('change', {{ bubbles: true }}));
                        }}
                        return true;
                    }}"""
                    try:
                        await mcp.evaluate_script(set_slider_js)
                        await asyncio.sleep(0.2)
                    except Exception:
                        pass

                # 8. Verify all settings directly inside open popover
                post_state = await self._read_video_popover_state(mcp, fallback_els=cur_els)
                last_eval = self._evaluate_popover_mismatches(
                    post_state,
                    target_mode_kind=target_mode_kind,
                    target_mode_hint=target_mode_hint,
                    aspect_ratio=aspect_ratio,
                    veo_hints=veo_hints,
                    res_hint=res_hint,
                    expected_outputs=expected_outputs,
                    expected_duration_sec=duration_sec,
                )
                if not last_eval["open"] or not last_eval["mismatches"]:
                    break
                if attempt + 1 < max_attempts:
                    self.hub.log(
                        f"Popover cài đặt chưa khớp ({'; '.join(last_eval['mismatches'])}), tự thử lại lần {attempt + 2}...",
                        level="warning",
                    )
                    await asyncio.sleep(0.35)
        finally:
            if popover_opened:
                try:
                    # Only click trigger to close if popover is still open
                    st_close = await self._read_video_popover_state(mcp)
                    if st_close.get("open", True):
                        await mcp.click(settings_btn_uid)
                        await asyncio.sleep(0.35)
                except Exception:
                    pass

        if last_eval.get("open") and last_eval.get("mismatches"):
            raise FlowControllerError(
                "PRE-GENERATE GUARD (Settings Popover): Không khớp cấu hình sau 2 lần thiết lập: "
                + "; ".join(last_eval["mismatches"])
                + ". Đã chặn tạo video để bảo vệ credit."
            )
        return last_eval

    async def _try_configure_flow_veo_settings(
        self,
        mcp: McpChromeDevToolsClient,
        elements: list[dict[str, Any]],
        selectors: dict[str, str],
        duration_sec: int,
    ) -> None:
        """Best-effort selection of audio-capable Veo 3/3.1 model & 1 output per prompt."""
        veo_hints = selectors.get("veo_audio_model", "Veo 3.1|Veo 3|Audio|Âm thanh|Native audio|Quality")
        out_hints = selectors.get("outputs_count_1", "Outputs per prompt|1 output|Outputs")
        settings_hints = selectors.get("settings_button", "Settings|Model|Tune|Cài đặt|Options|tune")

        try:
            snap = await mcp.take_snapshot()
            cur_els = parse_a11y_snapshot(snap)
        except Exception:
            cur_els = elements

        opened_popover = False
        # First check if a model selector / settings button is visible
        settings_btns = find_snapshot_elements(cur_els, ("button", "combobox"), settings_hints)
        if settings_btns:
            # Only click settings/model trigger if audio/model options aren't already open in menu
            already_menu = find_snapshot_elements(cur_els, ("menuitem", "option", "radio"), veo_hints)
            if not already_menu:
                try:
                    await mcp.click(settings_btns[0]["uid"])
                    opened_popover = True
                    await asyncio.sleep(0.4)
                    snap = await mcp.take_snapshot()
                    cur_els = parse_a11y_snapshot(snap)
                except Exception:
                    opened_popover = False

        try:
            # Ensure Video mode is selected inside Flow settings popover if radio exists
            vid_radios = find_snapshot_elements(cur_els, ("radio", "tab"), "Video")
            if vid_radios and not vid_radios[0].get("checked"):
                await mcp.click(vid_radios[0]["uid"])
                await asyncio.sleep(0.35)
                snap = await mcp.take_snapshot()
                cur_els = parse_a11y_snapshot(snap)

            # Open "Chọn nhóm mô hình" dropdown if present
            model_family_btns = find_snapshot_elements(
                cur_els, ("button", "combobox"), "Chọn nhóm mô hình|Model family|Select model"
            )
            if model_family_btns:
                await mcp.click(model_family_btns[0]["uid"])
                await asyncio.sleep(0.4)
                snap_m = await mcp.take_snapshot()
                menu_els = parse_a11y_snapshot(snap_m)
                model_opts = find_snapshot_elements(
                    menu_els, ("menuitem", "menuitemradio", "option", "radio", "button"), veo_hints
                )
                if model_opts:
                    preferred = [
                        m for m in model_opts
                        if any(k in f"{m.get('name', '')} {m.get('text', '')}".lower() for k in ("omni 1.2", "veo 3", "audio", "âm thanh"))
                    ]
                    pick = preferred[0] if preferred else model_opts[0]
                    await mcp.click(pick["uid"])
                    await asyncio.sleep(0.35)
                    snap = await mcp.take_snapshot()
                    cur_els = parse_a11y_snapshot(snap)
            else:
                # Prefer Omni 1.2 / Veo 3.1 audio-capable options
                model_opts = find_snapshot_elements(
                    cur_els,
                    ("menuitem", "option", "radio", "button", "combobox"),
                    veo_hints,
                )
                if model_opts:
                    preferred = [
                        m for m in model_opts
                        if any(k in f"{m.get('name', '')} {m.get('text', '')}".lower() for k in ("omni 1.2", "veo 3", "audio", "âm thanh"))
                    ]
                    pick = preferred[0] if preferred else model_opts[0]
                    await mcp.click(pick["uid"])
                    await asyncio.sleep(0.35)
                    if str(pick.get("role", "")).lower() == "combobox":
                        snap_m = await mcp.take_snapshot()
                        sub_opts = find_snapshot_elements(
                            parse_a11y_snapshot(snap_m),
                            ("menuitem", "option", "radio", "button"),
                            veo_hints,
                        )
                        sub_pref = [
                            m for m in sub_opts
                            if any(k in f"{m.get('name', '')} {m.get('text', '')}".lower() for k in ("omni 1.2", "veo 3", "audio", "âm thanh"))
                        ]
                        if sub_pref:
                            await mcp.click(sub_pref[0]["uid"])
                            await asyncio.sleep(0.3)

            # Select 360p resolution if configured or available for cost savings
            res_hint = str(selectors.get("video_resolution", "360p")).strip()
            if res_hint:
                res_opts = find_snapshot_elements(cur_els, ("radio", "option", "menuitem", "button"), res_hint)
                if res_opts and not res_opts[0].get("checked"):
                    await mcp.click(res_opts[0]["uid"])
                    await asyncio.sleep(0.25)

            # Set Outputs per prompt = x1 / 1 if present
            x1_radios = [
                el for el in cur_els
                if str(el.get("role", "")).lower() == "radio"
                and str(el.get("name", "")).strip().lower() in ("x1", "1", "1 output")
            ]
            if x1_radios and not x1_radios[0].get("checked"):
                await mcp.click(x1_radios[0]["uid"])
                await asyncio.sleep(0.25)
            else:
                out_ctrl = find_snapshot_elements(cur_els, ("combobox", "button", "option", "menuitem"), out_hints)
                if out_ctrl:
                    target_out = out_ctrl[0]
                    if "1 output" in str(target_out.get("name", "")).lower():
                        await mcp.click(target_out["uid"])
                    elif str(target_out.get("role", "")).lower() in ("combobox", "button"):
                        await mcp.click(target_out["uid"])
                        await asyncio.sleep(0.25)
                        snap_o = await mcp.take_snapshot()
                        one_opts = find_snapshot_elements(
                            parse_a11y_snapshot(snap_o),
                            ("option", "menuitem", "radio", "button"),
                            "x1|1|1 output|One",
                        )
                        exact_one = [
                            o for o in one_opts
                            if str(o.get("name", "")).strip().lower() in ("x1", "1", "1 output", "1 outputs")
                        ]
                        if exact_one:
                            await mcp.click(exact_one[0]["uid"])
                            await asyncio.sleep(0.25)

            # Select duration (3..15s slider in new UI, fallback to option/button)
            if 3 <= int(duration_sec) <= 15:
                slider_js = f"""() => {{
                    const input = document.querySelector('mat-slider.duration-slider input, input[aria-label*="Độ dài"], input[aria-label*="Duration"]');
                    if (!input) return false;
                    const target = String(Math.max(0, Math.min(12, {int(duration_sec)} - 3)));
                    if (input.value !== target) {{
                        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
                        if (setter) setter.call(input, target);
                        else input.value = target;
                        input.dispatchEvent(new Event('input', {{ bubbles: true }}));
                        input.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    }}
                    return true;
                }}"""
                try:
                    await mcp.evaluate_script(slider_js)
                    await asyncio.sleep(0.2)
                except Exception:
                    pass
            dur_label = f"{int(duration_sec)}s|{int(duration_sec)} sec"
            dur_opts = find_snapshot_elements(cur_els, ("option", "menuitem", "radio", "button"), dur_label)
            if dur_opts:
                await mcp.click(dur_opts[0]["uid"])
                await asyncio.sleep(0.2)
        except Exception:
            pass
        finally:
            if opened_popover and settings_btns:
                try:
                    await mcp.click(settings_btns[0]["uid"])
                    await asyncio.sleep(0.25)
                except Exception:
                    pass

    async def _try_switch_flow_mode(
        self,
        mcp: McpChromeDevToolsClient,
        elements: list[dict[str, Any]],
        switcher_hints: str,
        option_hints: str,
    ) -> None:
        if not option_hints:
            return
        # Check if desired mode tab/button is directly visible
        direct = find_snapshot_elements(elements, ("tab", "button", "radio"), option_hints)
        if direct:
            try:
                await mcp.click(direct[0]["uid"])
                await asyncio.sleep(0.5)
                return
            except Exception:
                pass

        switchers = find_snapshot_elements(elements, ("combobox", "button"), switcher_hints)
        if not switchers:
            return
        try:
            await mcp.click(switchers[0]["uid"])
            await asyncio.sleep(0.5)
            snap = await mcp.take_snapshot()
            menu_els = parse_a11y_snapshot(snap)
            opts = find_snapshot_elements(menu_els, ("menuitem", "option", "button", "radio"), option_hints)
            if opts:
                await mcp.click(opts[0]["uid"])
                await asyncio.sleep(0.5)
        except Exception:
            pass

    async def _try_select_aspect_ratio(
        self,
        mcp: McpChromeDevToolsClient,
        aspect_ratio: str,
        selectors: dict[str, str],
    ) -> None:
        snap = await mcp.take_snapshot()
        elements = parse_a11y_snapshot(snap)
        direct = find_snapshot_elements(elements, ("button", "radio", "tab"), aspect_ratio)
        if direct:
            try:
                await mcp.click(direct[0]["uid"])
                return
            except Exception:
                pass

        ar_switch = find_snapshot_elements(
            elements, ("combobox", "button"), selectors.get("aspect_ratio_selector", "Aspect ratio")
        )
        if ar_switch:
            try:
                await mcp.click(ar_switch[0]["uid"])
                await asyncio.sleep(0.4)
                snap2 = await mcp.take_snapshot()
                opts = find_snapshot_elements(parse_a11y_snapshot(snap2), ("menuitem", "option", "radio", "button"), aspect_ratio)
                if opts:
                    await mcp.click(opts[0]["uid"])
            except Exception:
                pass

    async def _confirm_flow_crop_modal(
        self,
        mcp: McpChromeDevToolsClient,
        selectors: dict[str, str],
    ) -> bool:
        """Detect & confirm Google Flow 'Crop and Save' / 'Cắt và lưu' dialog after upload_file."""
        crop_hints = selectors.get(
            "crop_confirm_button",
            "Crop and Save|Crop & Save|Cắt và lưu|Save crop|Use image|Apply|Done",
        )
        gen_hints = {
            p.strip().lower()
            for p in str(selectors.get("generate_button", "Generate|Create|Tạo")).split("|")
            if p.strip()
        }
        for attempt in range(6):
            await asyncio.sleep(0.15 if attempt == 0 else (0.25 if attempt == 1 else 0.45))
            try:
                snap = await mcp.take_snapshot()
            except Exception:
                return False
            elements = parse_a11y_snapshot(snap)
            candidates = find_snapshot_elements(elements, ("button", "menuitem"), crop_hints)
            safe_btns = [
                el
                for el in candidates
                if (
                    any(
                        k in str(el.get("name", "") or "").lower()
                        for k in ("crop", "cắt", "save crop", "use image", "apply", "done", "save")
                    )
                    or str(el.get("name", "") or "").strip().lower() not in gen_hints
                )
            ]
            if safe_btns:
                await mcp.click(safe_btns[0]["uid"])
                await asyncio.sleep(0.5)
                return True
            has_dialog = any(str(el.get("role", "")).lower() == "dialog" for el in elements)
            if attempt >= 1 and not has_dialog:
                return False
        return False

    async def _inject_file_via_picker_click(
        self,
        mcp: McpChromeDevToolsClient,
        file_path: Path,
    ) -> bool:
        """Upload a local image into Flow's media picker by intercepting its dynamic file input."""
        raw_bytes = file_path.read_bytes()
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        ext = file_path.suffix.lower()
        mime = (
            "image/jpeg"
            if ext in (".jpg", ".jpeg")
            else ("image/webp" if ext == ".webp" else "image/png")
        )
        inject_js = f"""() => {{
            const b64 = {json.dumps(b64)};
            const bin = atob(b64);
            const bytes = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
            const file = new File([bytes], {json.dumps(file_path.name)}, {{ type: {json.dumps(mime)} }});
            const dt = new DataTransfer();
            dt.items.add(file);

            let captured = false;
            const origClick = HTMLInputElement.prototype.click;
            HTMLInputElement.prototype.click = function() {{
                if (this.type === 'file') {{
                    captured = true;
                    this.files = dt.files;
                    this.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    this.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    return;
                }}
                return origClick.apply(this, arguments);
            }};
            try {{
                const pool = Array.from(document.querySelectorAll('.cdk-overlay-pane button, .cdk-overlay-pane [role="menuitem"], [role="dialog"] button, button, [role="menuitem"]'));
                const upBtn = pool.find(b => {{
                    const t = (b.innerText || b.getAttribute('aria-label') || '').toLowerCase();
                    if (t.includes('tệp tải lên')) return false;
                    return t.includes('tải nội dung nghe nhìn lên') || t.includes('upload media') || t.includes('upload image') || t.includes('choose file') || /\bupload\b/.test(t);
                }});
                if (!upBtn) return 'NO_UP_BTN';
                upBtn.click();
                return captured ? 'CAPTURED' : 'NO_INPUT';
            }} finally {{
                HTMLInputElement.prototype.click = origClick;
            }}
        }}"""
        raw = self._unwrap_eval_string(await mcp.evaluate_script(inject_js)).strip('"')
        return raw == "CAPTURED"

    async def _select_uploaded_picker_item(
        self,
        mcp: McpChromeDevToolsClient,
        file_name: str,
    ) -> bool:
        """Wait for upload to finish, select the option in Flow's media picker, and click 'Thêm vào câu lệnh'."""
        for _ in range(30):
            await asyncio.sleep(0.5)
            pick_js = f"""() => {{
                const opts = Array.from(document.querySelectorAll('[role="option"], .asset-item, button.asset-item'));
                if (!opts.length) return 'NO_OPTS';
                const matching = opts.filter(o => (o.innerText || o.getAttribute('aria-label') || '').includes({json.dumps(file_name)}));
                if (!matching.length) return 'WAITING';
                const ready = matching.find(o => {{
                    const t = (o.innerText || '').toLowerCase();
                    return !t.includes('đang tải lên') && !t.includes('uploading');
                }});
                if (!ready) return 'UPLOADING';
                ready.click();
                return 'SELECTED';
            }}"""
            state = self._unwrap_eval_string(await mcp.evaluate_script(pick_js)).strip('"')
            if state == "SELECTED":
                await asyncio.sleep(0.5)
                snap = await mcp.take_snapshot()
                els = parse_a11y_snapshot(snap)
                add_btns = find_snapshot_elements(
                    els,
                    ("button",),
                    "Thêm vào câu lệnh|Add to prompt|detail-add-to-prompt-btn|Confirm|Xác nhận",
                )
                if add_btns:
                    await mcp.click(add_btns[0]["uid"])
                    await asyncio.sleep(0.8)
                else:
                    try:
                        await mcp.evaluate_script(
                            "() => { const b = document.querySelector('.detail-add-to-prompt-btn'); if (b) b.click(); }"
                        )
                        await asyncio.sleep(0.8)
                    except Exception:
                        pass
                return True
            if state == "NO_OPTS":
                return False
        return False

    async def _count_composer_attachments(
        self,
        mcp: McpChromeDevToolsClient,
        *,
        first_frame_slot: bool = False,
        end_frame_slot: bool = False,
    ) -> int | None:
        """Count real attached image chips or filled first/end-frame slot in Flow composer.

        Returns None when running against a stub MCP without a live Flow DOM.
        """
        count_js = """() => {
            const composer = document.querySelector('.ProseMirror, [role="textbox"], textarea, [contenteditable="true"]');
            if (!composer) return JSON.stringify({live: false});
            const chipCount = document.querySelectorAll('flow-ingredient-chip, flow-image-ingredient-chip, .reference-ingredient-chip').length;
            const emptyChips = Array.from(document.querySelectorAll('button.empty-chip'))
                .map(b => (b.innerText || b.getAttribute('aria-label') || '').trim().toLowerCase());
            const hasEmptyFirst = emptyChips.some(c => c.includes('bắt đầu') || c.includes('first frame') || c.includes('start frame'));
            const hasEmptyEnd = emptyChips.some(c => c.includes('kết thúc') || c.includes('end frame') || c.includes('last frame'));
            // Real attachment preview imgs (exclude small icons/avatars <= 28px)
            let scope = composer.parentElement;
            for (let i = 0; i < 4 && scope && scope.parentElement; i++) {
                if (scope.querySelectorAll('flow-ingredient-chip, flow-image-ingredient-chip, .reference-ingredient-chip, button.empty-chip, img').length >= 2) break;
                scope = scope.parentElement;
            }
            const realImgs = scope
                ? Array.from(scope.querySelectorAll('img')).filter(img => {
                    const r = img.getBoundingClientRect();
                    return (r.width >= 30 || img.naturalWidth >= 48) && !String(img.className || '').toLowerCase().includes('avatar');
                }).length
                : 0;
            return JSON.stringify({live: true, chipCount, hasEmptyFirst, hasEmptyEnd, realImgs});
        }"""
        try:
            raw = await mcp.evaluate_script(count_js)
        except Exception:
            return None
        cleaned = self._unwrap_eval_string(raw)
        if not cleaned or not cleaned.startswith("{"):
            return None
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict) or not data.get("live"):
            return None
        chip_count = int(data.get("chipCount") or 0)
        real_imgs = int(data.get("realImgs") or 0)
        if end_frame_slot:
            if data.get("hasEmptyEnd"):
                return 0
            return max(chip_count, real_imgs, 0)
        if first_frame_slot:
            if data.get("hasEmptyFirst"):
                return 0
            return max(chip_count, real_imgs, 0)
        # In Ingredients mode, prefer explicit flow-ingredient-chip count when present
        return chip_count if chip_count > 0 else real_imgs

    async def _attach_single_ref_attempt(
        self,
        mcp: McpChromeDevToolsClient,
        file_path: Path,
        selectors: dict[str, str],
        *,
        first_frame_slot: bool = False,
        end_frame_slot: bool = False,
        allow_reuse_existing: bool = True,
    ) -> None:
        """Execute one upload/pick attempt for a single reference, first-frame, or end-frame file."""
        upload_hints = selectors.get("file_upload_input", "Bắt đầu|Upload|Add image|First frame")
        snap = await mcp.take_snapshot()
        elements = parse_a11y_snapshot(snap)
        if end_frame_slot:
            upload_btns = [
                el
                for el in find_snapshot_elements(elements, ("button",), "Kết thúc|End frame|Last frame")
                if str(el.get("name", "")).strip().lower() not in ("bắt đầu tạo",)
                and "tạo" not in str(el.get("name", "")).strip().lower()
            ]
        elif first_frame_slot:
            start_btns = [
                el
                for el in find_snapshot_elements(elements, ("button",), "Bắt đầu|First frame|Start frame")
                if str(el.get("name", "")).strip().lower() not in ("bắt đầu tạo",)
                and "tạo" not in str(el.get("name", "")).strip().lower()
            ]
            upload_btns = start_btns or find_snapshot_elements(
                elements, ("button", "menuitem", "textbox"), upload_hints
            )
        else:
            upload_btns = find_snapshot_elements(
                elements,
                ("button", "menuitem", "textbox"),
                upload_hints,
            )
        if not upload_btns:
            if end_frame_slot:
                raise FlowControllerError(
                    f"Không tìm thấy nút 'Kết thúc' trống để tải khung hình cuối ({file_path.name}). "
                    "Có thể khung hình cũ chưa được xóa hoặc chưa chọn chế độ Khung hình."
                )
            if first_frame_slot:
                raise FlowControllerError(
                    f"Không tìm thấy nút 'Bắt đầu' trống để tải khung hình đầu ({file_path.name}). "
                    "Có thể khung hình cũ chưa được xóa."
                )
            raise FlowControllerError(
                f"Không tìm thấy nút thêm ảnh tham chiếu cho tệp {file_path.name}."
            )
        target_uid = upload_btns[0]["uid"]
        target_name = str(upload_btns[0].get("name", "")).strip().lower()

        if (
            first_frame_slot
            or end_frame_slot
            or target_name in ("bắt đầu", "kết thúc", "end frame", "last frame", "thêm thành phần vào ô nhập câu lệnh")
        ):
            try:
                already_open = [
                    b for b in find_snapshot_elements(
                        elements,
                        ("button", "menuitem"),
                        "Tải nội dung nghe nhìn lên|Upload media|Upload image",
                    )
                    if "tệp tải lên" not in str(b.get("name", "")).lower()
                ]
                if not already_open:
                    await mcp.click(target_uid)
                    await asyncio.sleep(0.6)
                    snap2 = await mcp.take_snapshot()
                    els2 = parse_a11y_snapshot(snap2)
                    sub_btns = [
                        b for b in find_snapshot_elements(
                            els2,
                            ("button", "menuitem"),
                            "Tải nội dung nghe nhìn lên|Upload|Choose file|Add image",
                        )
                        if "tệp tải lên" not in str(b.get("name", "")).lower()
                    ]
                else:
                    sub_btns = already_open

                picked_existing = False
                if allow_reuse_existing:
                    # Exact filename / stem match ONLY (reject ambiguous duplicates to prevent substring collision)
                    pick_existing_js = f"""async () => {{
                        const panel = document.querySelector('.add-menu-popover-container, .cdk-overlay-container');
                        if (!panel) return 'NO_PANEL';
                        const exactName = {json.dumps(file_path.name.lower())};
                        const exactStem = {json.dumps(file_path.stem.lower())};
                        const items = Array.from(panel.querySelectorAll('.asset-item, button'));
                        const matches = items.filter((el) => {{
                            const lines = (el.innerText || '').split(/\\r?\\n/).map(s => s.trim().toLowerCase()).filter(Boolean);
                            return lines.some(line => line === exactName || line === exactStem);
                        }});
                        if (matches.length !== 1) return matches.length > 1 ? 'AMBIGUOUS' : 'NOT_FOUND';
                        matches[0].click();
                        await new Promise((r) => setTimeout(r, 220));
                        const addBtn = panel.querySelector('.detail-add-to-prompt-btn');
                        if (addBtn) {{
                            addBtn.click();
                            await new Promise((r) => setTimeout(r, 400));
                        }}
                        return 'PICKED';
                    }}"""
                    try:
                        pick_res = self._unwrap_eval_string(await mcp.evaluate_script(pick_existing_js)).upper()
                        picked_existing = pick_res == "PICKED"
                    except Exception:
                        picked_existing = False
                if picked_existing:
                    await self._confirm_flow_crop_modal(mcp, selectors)
                    await asyncio.sleep(0.35)
                    return

                uploaded = False
                if sub_btns:
                    try:
                        await mcp.upload_file(sub_btns[0]["uid"], file_path)
                        uploaded = True
                    except Exception:
                        uploaded = await self._inject_file_via_picker_click(mcp, file_path)
                else:
                    uploaded = await self._inject_file_via_picker_click(mcp, file_path)
                if uploaded:
                    await self._select_uploaded_picker_item(mcp, file_path.name)
                    await self._confirm_flow_crop_modal(mcp, selectors)
                    await asyncio.sleep(0.5)
                    return
            except Exception as exc:
                self.hub.log(f"Cảnh báo tải ảnh khung hình/thành phần {file_path.name}: {exc}", level="warning")

        try:
            await mcp.upload_file(target_uid, file_path)
            await self._confirm_flow_crop_modal(mcp, selectors)
            await asyncio.sleep(0.5)
        except Exception as exc:
            try:
                await mcp.click(target_uid)
                await asyncio.sleep(0.5)
                snap2 = await mcp.take_snapshot()
                els2 = parse_a11y_snapshot(snap2)
                sub_btns = find_snapshot_elements(
                    els2,
                    ("menuitem", "button"),
                    "Tải nội dung nghe nhìn lên|Upload|Tải lên|Choose file|Add image",
                )
                chosen = next((b for b in sub_btns if b["uid"] != target_uid), sub_btns[0] if sub_btns else None)
                if chosen is not None:
                    try:
                        await mcp.upload_file(chosen["uid"], file_path)
                    except Exception:
                        await self._inject_file_via_picker_click(mcp, file_path)
                    await self._select_uploaded_picker_item(mcp, file_path.name)
                    await self._confirm_flow_crop_modal(mcp, selectors)
                    await asyncio.sleep(0.5)
                    return
            except Exception:
                pass
            self.hub.log(f"Cảnh báo tải ảnh tham chiếu {file_path.name}: {exc}", level="warning")

    async def _upload_refs_to_flow(
        self,
        mcp: McpChromeDevToolsClient,
        files: list[Path],
        selectors: dict[str, str],
        *,
        first_frame_slot: bool = False,
        end_frame_slot: bool = False,
        force_upload: bool = False,
    ) -> None:
        """Attach every required image with per-file +1 chip verification and 1x upload retry."""
        for idx, file_path in enumerate(files, start=1):
            before = await self._count_composer_attachments(
                mcp,
                first_frame_slot=first_frame_slot,
                end_frame_slot=end_frame_slot,
            )
            await self._attach_single_ref_attempt(
                mcp,
                file_path,
                selectors,
                first_frame_slot=first_frame_slot,
                end_frame_slot=end_frame_slot,
                allow_reuse_existing=(not force_upload),
            )
            if before is None:
                continue  # Stub/non-live DOM in unit tests

            after = await self._count_composer_attachments(
                mcp,
                first_frame_slot=first_frame_slot,
                end_frame_slot=end_frame_slot,
            )
            if after is not None and after > before:
                continue

            # Retry once with forced fresh upload from disk (skip picker reuse)
            self.hub.log(
                f"Ảnh #{idx} ({file_path.name}) chưa tăng chip trong composer ({before}->{after}); thử upload mới lại 1 lần...",
                level="warning",
            )
            await asyncio.sleep(0.4)
            await self._attach_single_ref_attempt(
                mcp,
                file_path,
                selectors,
                first_frame_slot=first_frame_slot,
                end_frame_slot=end_frame_slot,
                allow_reuse_existing=False,
            )
            after_retry = await self._count_composer_attachments(
                mcp,
                first_frame_slot=first_frame_slot,
                end_frame_slot=end_frame_slot,
            )
            if after_retry is not None and after_retry <= before:
                raise FlowControllerError(
                    f"THIẾU ẢNH THAM CHIẾU: Đã thử 2 lần nhưng tệp #{idx} ({file_path.name}) không xuất hiện "
                    f"trong composer (chip trước={before}, sau={after_retry}). Đã dừng trước khi tạo để bảo vệ credit."
                )

    async def _verify_pre_generate_guard(
        self,
        mcp: McpChromeDevToolsClient,
        *,
        kind: str,
        require_attachment: bool,
        min_attachments: int = 1,
        first_frame_slot: bool,
        aspect_ratio: str,
        selectors: dict[str, str],
        expected_outputs: int = 1,
        target_mode_kind: str = "",
        verified_popover: dict[str, Any] | None = None,
        end_frame_slot: bool = False,
    ) -> None:
        """HARD PRE-GENERATE GUARD: verify attachments & all 5 locked video settings before spending credits."""
        await self._ensure_flow_agent_mode_off(mcp)
        if verified_popover and verified_popover.get("open") and verified_popover.get("mismatches"):
            raise FlowControllerError(
                "PRE-GENERATE GUARD (Popover): Lệch cấu hình video ("
                + "; ".join(verified_popover["mismatches"])
                + "). Đã chặn nút Tạo để bảo vệ credit."
            )

        probe_js = """() => {
            const composer = document.querySelector('[role="textbox"], textarea, [contenteditable="true"]');
            let scope = composer ? composer.parentElement : null;
            for (let i = 0; i < 4 && scope && scope.parentElement; i++) {
                if (scope.querySelectorAll('flow-ingredient-chip, flow-image-ingredient-chip, .reference-ingredient-chip, img, button').length >= 3) break;
                scope = scope.parentElement;
            }
            const emptyChips = Array.from(document.querySelectorAll('button.empty-chip'))
                .map(b => (b.innerText || b.getAttribute('aria-label') || '').trim().toLowerCase());
            const ingredientChipCount = document.querySelectorAll('flow-ingredient-chip, flow-image-ingredient-chip, .reference-ingredient-chip').length;
            const composerImgs = scope
                ? Array.from(scope.querySelectorAll('img')).filter(img => {
                    const r = img.getBoundingClientRect();
                    return (r.width >= 30 || img.naturalWidth >= 48) && !String(img.className || '').toLowerCase().includes('avatar');
                }).map(i => i.src || i.alt || 'img')
                : [];
            const triggerBtn = Array.from(document.querySelectorAll('button')).find(b => {
                const a = (b.getAttribute('aria-label') || '').toLowerCase();
                return a.includes('điều kiện kích hoạt cài đặt') || a.includes('settings') || b.classList.contains('settings-trigger-button');
            });
            const triggerText = triggerBtn ? (triggerBtn.innerText || triggerBtn.textContent || '').trim() : '';
            return JSON.stringify({
                hasComposer: Boolean(composer),
                emptyChips,
                ingredientChipCount,
                composerImgCount: composerImgs.length,
                triggerText,
            });
        }"""
        try:
            raw = await mcp.evaluate_script(probe_js)
        except McpError:
            raise
        except Exception:
            return

        cleaned = self._unwrap_eval_string(raw)
        if not cleaned or not cleaned.startswith("{"):
            # Stubbed/mock MCP in unit tests without live Flow DOM
            return
        try:
            state = json.loads(cleaned)
        except json.JSONDecodeError:
            return
        if not isinstance(state, dict) or not state.get("hasComposer"):
            return

        empty_chips = [str(c).lower() for c in (state.get("emptyChips") or [])]
        chip_count = int(state.get("ingredientChipCount") or 0)
        img_count = int(state.get("composerImgCount") or 0)
        trigger_text = str(state.get("triggerText") or "")
        trigger_low = trigger_text.lower()

        if require_attachment:
            expected_min = max(1, int(min_attachments or 1))
            if first_frame_slot or end_frame_slot:
                has_empty_first = any(
                    "bắt đầu" in c or "first frame" in c or "start frame" in c
                    for c in empty_chips
                )
                has_empty_end = any(
                    "kết thúc" in c or "end frame" in c or "last frame" in c
                    for c in empty_chips
                )
                if first_frame_slot and has_empty_first:
                    raise FlowControllerError(
                        "PRE-GENERATE GUARD: Khung hình đầu tiên ('Bắt đầu') CHƯA được đính kèm vào ô nhập! "
                        "Đã chặn nút Tạo để không lãng phí credit."
                    )
                if end_frame_slot and has_empty_end:
                    raise FlowControllerError(
                        "PRE-GENERATE GUARD: Khung hình cuối ('Kết thúc' / End frame) CHƯA được đính kèm vào ô nhập! "
                        "Đã chặn nút Tạo để không lãng phí credit."
                    )
                req_frames = max(expected_min, 2 if (first_frame_slot and end_frame_slot) else 1)
                if max(chip_count, img_count) < req_frames:
                    raise FlowControllerError(
                        f"PRE-GENERATE GUARD: Phát hiện {max(chip_count, img_count)}/{req_frames} khung hình "
                        "trong composer! Đã chặn nút Tạo để không lãng phí credit."
                    )
            else:
                effective_count = chip_count if (chip_count > 0 or target_mode_kind == "ingredients") else img_count
                if effective_count < expected_min:
                    raise FlowControllerError(
                        f"PRE-GENERATE GUARD: Chỉ phát hiện {effective_count}/{expected_min} chip ảnh thành phần "
                        f"(chips={chip_count}, imgs={img_count}) trong composer! Đã chặn nút Tạo để không lãng phí credit."
                    )

        if kind == "video" and trigger_low:
            missing: list[str] = []
            if "video" not in trigger_low:
                missing.append("Video")
            res_hint = str(selectors.get("video_resolution", "360p")).strip().lower()
            if res_hint and res_hint not in trigger_low:
                missing.append(res_hint)
            exp_out_tag = f"x{max(1, min(4, int(expected_outputs or 1)))}"
            if exp_out_tag not in trigger_low:
                missing.append(exp_out_tag)
            ar_clean = (aspect_ratio or "16:9").strip().lower()
            ar_alt = ar_clean.replace(":", "_")
            if ar_clean not in trigger_low and ar_alt not in trigger_low:
                missing.append(aspect_ratio)
            if missing:
                raise FlowControllerError(
                    f"PRE-GENERATE GUARD: Cấu hình Video trên Flow chưa khớp ({', '.join(missing)} thiếu; "
                    f"hiện tại: {trigger_text!r}). Đã chặn nút Tạo để bảo vệ credit."
                )

    async def _click_flow_generate(
        self,
        mcp: McpChromeDevToolsClient,
        selectors: dict[str, str],
    ) -> None:
        hints = selectors.get("generate_button", "Bắt đầu tạo|Generate|arrow_forward")
        for attempt in range(3):
            await asyncio.sleep(0.6)
            snap = await mcp.take_snapshot()
            elements = parse_a11y_snapshot(snap)
            gen_btns = find_snapshot_elements(elements, ("button",), hints)
            if not gen_btns:
                if attempt > 0:
                    return
                raise FlowControllerError("Không tìm thấy nút Generate đang bật trên trang Google Flow.")
            await mcp.click(gen_btns[0]["uid"])
            await asyncio.sleep(0.8)
            snap_after = await mcp.take_snapshot()
            still_enabled = find_snapshot_elements(parse_a11y_snapshot(snap_after), ("button",), hints)
            if not still_enabled:
                return

    async def _ensure_video_gallery_tab(self, mcp: McpChromeDevToolsClient) -> None:
        """Select the left-nav 'Video' filter once before baseline capture (not on every poll tick)."""
        try:
            switched = self._unwrap_eval_string(
                await mcp.evaluate_script(
                    """() => {
                        const navBtns = Array.from(document.querySelectorAll('nav button, button'));
                        const vidBtn = navBtns.find(b => {
                            const t = (b.innerText || b.getAttribute('aria-label') || '').trim().toLowerCase();
                            return t === 'video' || t === 'videocam\\nvideo';
                        });
                        if (!vidBtn) return 'NO_BTN';
                        const pressed = vidBtn.getAttribute('aria-pressed') === 'true' || vidBtn.classList.contains('active') || vidBtn.classList.contains('selected');
                        if (pressed) return 'ALREADY';
                        vidBtn.click();
                        return 'SWITCHED';
                    }"""
                )
            ).strip('"')
            if switched == "SWITCHED":
                await asyncio.sleep(0.5)
        except McpError:
            raise
        except Exception:
            pass

    async def _collect_dom_media_urls(
        self,
        mcp: McpChromeDevToolsClient,
        kind: str,
    ) -> list[str]:
        js = (
            """() => {
                const seen = new Set();
                const urls = [];
                const push = (u) => {
                    if (u && !seen.has(u)) {
                        seen.add(u);
                        urls.push(u);
                    }
                };
                for (const v of document.querySelectorAll('video')) {
                    push(v.currentSrc);
                    push(v.src);
                    for (const s of v.querySelectorAll('source')) {
                        push(s.src);
                    }
                }
                for (const a of document.querySelectorAll('a[href*="/asb/"], a[download*=".mp4"]')) {
                    push(a.href);
                }
                // Note: Do NOT push raw <img src> thumbnails into video media URLs (they are JPEG/WebP
                // and fail MP4 'ftyp' validation, causing 240s false UI_POLLING_TIMEOUT!).
                // Only collect real <video> / MP4 links here; tile completion is checked passively via _snapshot_video_tiles.
                return JSON.stringify(urls);
            }"""
            if kind == "video"
            else """() => {
                const seen = new Set();
                const urls = [];
                for (const img of document.querySelectorAll('img')) {
                    const w = img.naturalWidth || img.width || 0;
                    const h = img.naturalHeight || img.height || 0;
                    if ((w >= 256 || h >= 256) && img.src && !seen.has(img.src)) {
                        seen.add(img.src);
                        urls.push(img.src);
                    }
                }
                return JSON.stringify(urls);
            }"""
        )
        try:
            raw = await mcp.evaluate_script(js)
            arr = self._parse_eval_json_list(raw)
            dedup: list[str] = []
            seen: set[str] = set()
            for item in arr:
                if item and item not in seen:
                    seen.add(item)
                    dedup.append(item)
            return dedup
        except McpError:
            raise
        except Exception:
            return []

    async def _snapshot_video_tiles(self, mcp: McpChromeDevToolsClient) -> dict[str, Any]:
        """Read-only inspection of top Flow Angular video tiles without synthetic hovers or clicks."""
        js = """() => {
            const tiles = Array.from(document.querySelectorAll('flow-grid-tile-container, flow-tile-container'));
            const items = tiles.slice(0, 12).map((t, idx) => {
                const isVideoTile = Boolean(t.querySelector('flow-video-tile') || t.querySelector('video'));
                const v = t.querySelector('video');
                const img = t.querySelector('img');
                const vSrc = v ? (v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src) || '') : '';
                const imgSrc = img ? (img.currentSrc || img.src || img.getAttribute('src') || '') : '';
                const mediaSrc = vSrc || imgSrc || '';
                const baseMedia = mediaSrc ? mediaSrc.split('=')[0] : '';
                const hasMoreBtn = Boolean(
                    t.querySelector('button[aria-label*="Tuỳ chọn khác" i], button[aria-label*="Tùy chọn khác" i], button[aria-label*="More options" i]')
                );
                const text = (t.innerText || t.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 300);
                const hasError = Boolean(
                    t.querySelector('.retry-button, [class*="error" i]')
                ) || /không thành công|failed|hoạt động bất thường|unusual activity/i.test(text);
                const hasSpinner = Boolean(
                    t.querySelector('[role="progressbar"], mat-progress-spinner, mat-spinner, [aria-busy="true"]')
                );
                const isPlaceholder = !mediaSrc || mediaSrc.includes('media.html') || mediaSrc.endsWith('.html');
                let status = 'processing';
                if (hasError) {
                    status = 'failed';
                } else if (isVideoTile && !hasSpinner && (mediaSrc.startsWith('http') || mediaSrc.startsWith('blob:')) && !isPlaceholder) {
                    status = 'ready';
                }
                return { idx, isVideoTile, mediaSrc, baseMedia, hasMoreBtn, text, status };
            });
            return JSON.stringify({ total: tiles.length, items });
        }"""
        try:
            raw = await mcp.evaluate_script(js)
            cleaned = self._unwrap_eval_string(raw)
            if not cleaned:
                return {"total": 0, "items": []}
            parsed = json.loads(cleaned)
            if isinstance(parsed, str):
                parsed = json.loads(parsed)
            if isinstance(parsed, dict):
                items = parsed.get("items")
                return {
                    "total": int(parsed.get("total") or 0),
                    "items": items if isinstance(items, list) else [],
                }
        except McpError:
            raise
        except Exception:
            pass
        return {"total": 0, "items": []}

    @staticmethod
    def _parse_eval_json_list(raw: str) -> list[str]:
        txt = (raw or "").strip()
        fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, flags=re.IGNORECASE)
        if fence:
            txt = fence.group(1).strip()
        # Unwrap outer string literal if chrome-devtools-mcp serialized return string
        for _ in range(3):
            try:
                val = json.loads(txt)
                if isinstance(val, list):
                    return [str(x) for x in val if x]
                if isinstance(val, str):
                    txt = val
                    continue
            except json.JSONDecodeError:
                break
        m = re.search(r"\[[\s\S]*\]", txt)
        if m:
            try:
                val = json.loads(m.group(0))
                if isinstance(val, list):
                    return [str(x) for x in val if x]
            except json.JSONDecodeError:
                pass
        return []

    async def _check_flow_errors_and_auth(self, mcp: McpChromeDevToolsClient) -> None:
        """Inspect active Flow DOM & snapshot for auth gates, policy rejections, or quota alerts."""
        alert_js = """() => {
            const sels = '[role="alert"], [aria-live="assertive"], [data-sonner-toast], .snackbar, .toast, [class*="error" i], [class*="alert" i]';
            const texts = [];
            for (const el of document.querySelectorAll(sels)) {
                if (el.closest('flow-grid-tile-container, flow-tile-container')) continue;
                const t = (el.innerText || el.textContent || '').trim();
                if (t && t.length <= 500) texts.push(t);
            }
            return JSON.stringify(texts);
        }"""
        try:
            raw_alerts = await mcp.evaluate_script(alert_js)
            for txt in self._parse_eval_json_list(raw_alerts):
                self.check_auth_or_challenge(snapshot_text=txt)
                low = txt.lower()
                if any(pat in low for pat in _FLOW_REJECTION_PATTERNS) or self._is_quota_or_rate_text(low):
                    err_cls = FlowQuotaLimitError if self._is_quota_or_rate_text(low) else FlowControllerError
                    raise err_cls(f"Google Flow từ chối hoặc báo lỗi: {txt[:240]}")
        except (FlowControllerError, McpError):
            raise
        except Exception:
            pass

        try:
            snap = await mcp.take_snapshot()
        except McpError:
            raise
        except Exception:
            return

        is_project_gallery = "flow.google.com/project/" in snap.lower()
        self.check_auth_or_challenge(
            snapshot_text=snap,
            include_unusual_activity=(not is_project_gallery),
        )
        elements = parse_a11y_snapshot(snap)
        for el in elements:
            role = str(el.get("role", "")).lower()
            if role in ("textbox", "searchbox", "combobox", "textarea"):
                continue
            combined = " ".join(
                str(el.get(k, "") or "") for k in ("name", "text", "description", "value")
            ).strip()
            low_c = combined.lower()
            if not low_c:
                continue
            if role in ("alert", "status") or any(pat in low_c for pat in _FLOW_REJECTION_PATTERNS):
                if any(pat in low_c for pat in _FLOW_REJECTION_PATTERNS) or (
                    role in ("alert", "status") and self._is_quota_or_rate_text(low_c)
                ):
                    err_cls = FlowQuotaLimitError if self._is_quota_or_rate_text(low_c) else FlowControllerError
                    raise err_cls(f"Google Flow từ chối hoặc báo lỗi: {combined[:240]}")

    async def _scroll_grid_to_top(self, mcp: McpChromeDevToolsClient) -> None:
        """Scroll Google Flow virtualized media grid back to top so newly rendered tiles mount in DOM."""
        js = (
            "() => {"
            "  let scrolled = 0;"
            "  document.querySelectorAll('*').forEach(el => {"
            "    if (el.scrollHeight > el.clientHeight + 50 && el.scrollTop > 0) {"
            "      el.scrollTop = 0; scrolled++;"
            "    }"
            "  });"
            "  if (window.scrollY > 0) { window.scrollTo(0, 0); scrolled++; }"
            "  return scrolled;"
            "}"
        )
        try:
            await mcp.evaluate_script(js)
        except Exception:
            pass

    async def _poll_new_media_bytes(
        self,
        mcp: McpChromeDevToolsClient,
        kind: str,
        baseline_urls: list[str] | set[str],
        timeout_sec: float,
        *,
        baseline_tiles: dict[str, Any] | None = None,
    ) -> bytes:
        baseline_set = set(baseline_urls)
        base_items = list((baseline_tiles or {}).get("items") or [])
        baseline_total = int((baseline_tiles or {}).get("total") or 0)
        baseline_tile_keys = {
            str(it.get("baseMedia") or it.get("mediaSrc") or "")
            for it in base_items
            if it.get("baseMedia") or it.get("mediaSrc")
        }
        baseline_top_failed_text = (
            str(base_items[0].get("text") or "")
            if (base_items and base_items[0].get("status") == "failed")
            else ""
        )
        seen_hashes: set[str] | None = getattr(self, "_seen_media_hashes", None)
        if seen_hashes is None:
            seen_hashes = set()
            self._seen_media_hashes = seen_hashes
        deadline = asyncio.get_running_loop().time() + timeout_sec
        first_tick = True

        # Always reset scroll position to top once before polling (fixes --force-upload bottom-scroll bug)
        await self._scroll_grid_to_top(mcp)

        async def _try_tile_download_and_check_errors() -> bytes | None:
            if kind != "video":
                return None
            tile_state = await self._snapshot_video_tiles(mcp)
            items = tile_state.get("items") or []
            total_tiles = int(tile_state.get("total") or 0)
            if items and items[0].get("status") == "failed":
                top_txt = str(items[0].get("text") or "")
                if (total_tiles > baseline_total) or (top_txt and top_txt != baseline_top_failed_text):
                    self.check_auth_or_challenge(snapshot_text=top_txt)
                    low_top = top_txt.lower()
                    err_cls = FlowQuotaLimitError if self._is_quota_or_rate_text(low_top) else FlowControllerError
                    raise err_cls(f"Google Flow từ chối hoặc báo lỗi: {top_txt[:240]}")
            for tile in items:
                if tile.get("isVideoTile") and tile.get("status") == "ready":
                    tile_key = str(tile.get("baseMedia") or tile.get("mediaSrc") or "")
                    if tile_key and tile_key not in baseline_tile_keys:
                        data = await self._download_video_via_flow_tile_menu(
                            mcp, str(tile.get("mediaSrc") or tile_key)
                        )
                        if data and len(data) > 1024 and self._is_valid_media_bytes(data, kind="video"):
                            if len(data) >= 32768:
                                digest = hashlib.sha256(data).hexdigest()
                                if digest in seen_hashes:
                                    baseline_tile_keys.add(tile_key)
                                    continue
                                seen_hashes.add(digest)
                            self._last_media_url = str(tile.get("mediaSrc") or tile_key)
                            return data
            return None

        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep((3.5 if kind == "video" else 1.0) if first_tick else (8.0 if kind == "video" else 2.5))
            first_tick = False
            await self._check_flow_errors_and_auth(mcp)

            current_urls = await self._collect_dom_media_urls(mcp, kind=kind)
            new_urls = [u for u in current_urls if u not in baseline_set]
            # Evaluate newest rendered candidate first (reverse DOM order)
            for media_url in reversed(new_urls):
                data = await self._download_media_from_page(mcp, media_url, kind=kind)
                if data and len(data) > 1024 and self._is_valid_media_bytes(data, kind=kind):
                    if len(data) >= 32768:
                        digest = hashlib.sha256(data).hexdigest()
                        if digest in seen_hashes:
                            baseline_set.add(media_url)
                            continue
                        seen_hashes.add(digest)
                    self._last_media_url = media_url
                    return data

            tile_data = await _try_tile_download_and_check_errors()
            if tile_data is not None:
                return tile_data

        # Final top-of-grid safety sweep before declaring UI_POLLING_TIMEOUT
        await self._scroll_grid_to_top(mcp)
        await asyncio.sleep(0.8)
        final_urls = await self._collect_dom_media_urls(mcp, kind=kind)
        for media_url in reversed([u for u in final_urls if u not in baseline_set]):
            data = await self._download_media_from_page(mcp, media_url, kind=kind)
            if data and len(data) > 1024 and self._is_valid_media_bytes(data, kind=kind):
                self._last_media_url = media_url
                return data

        final_tile_data = await _try_tile_download_and_check_errors()
        if final_tile_data is not None:
            return final_tile_data

        raise FlowUIPollingTimeoutError(
            f"[UI_POLLING_TIMEOUT] Hết thời gian chờ ({int(timeout_sec)}s) tìm tile {kind} mới trên Google Flow. "
            f"KHÔNG tự động gửi lại prompt (video có thể đã render xong ngoài viewport; kiểm tra tab trước khi retry)."
        )

    @staticmethod
    def _is_valid_media_bytes(data: bytes, kind: str) -> bool:
        """Reject HTML/text responses and verify magic headers for video or image payloads."""
        if not data or len(data) < 16:
            return False
        head_low = data[:256].lstrip().lower()
        if head_low.startswith((b"<!doctype", b"<html", b"<head", b"<body", b"<?xml", b"{")):
            return False
        if kind == "video":
            # MP4/MOV ('ftyp' at offset 4), WebM/Matroska (0x1A45DFA3), or Ogg ('OggS')
            if len(data) >= 12 and data[4:8] == b"ftyp":
                return True
            if data[:4] == b"\x1a\x45\xdf\xa3" or data[:4] == b"OggS":
                return True
            return False
        if kind == "image":
            if data.startswith(b"\x89PNG\r\n\x1a\n"):
                return True
            if data.startswith(b"\xff\xd8\xff"):
                return True
            if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                return True
            if data.startswith((b"GIF87a", b"GIF89a")):
                return True
            return False
        return True

    async def _download_media_from_page(
        self,
        mcp: McpChromeDevToolsClient,
        media_url: str,
        kind: str = "",
    ) -> bytes | None:
        if media_url.startswith("data:"):
            parts = media_url.split(",", 1)
            if len(parts) == 2:
                raw = base64.b64decode(parts[1])
                if not kind or self._is_valid_media_bytes(raw, kind):
                    return raw
                return None

        # Fetch in browser context (with cookies / blob: support); stage >4MB payloads to stay well below MCP 16MB stdio line cap
        fetch_js = f"""async () => {{
            const resp = await fetch({json.dumps(media_url)}, {{ credentials: 'include' }});
            if (!resp.ok) return '';
            const ct = (resp.headers.get('content-type') || '').toLowerCase();
            if (ct.includes('text/html') || ct.includes('application/xhtml')) return '';
            const buf = await resp.arrayBuffer();
            const bytes = new Uint8Array(buf);
            if (bytes.length > 4000000) {{
                window.__ffsDl = bytes;
                return 'CHUNKED:' + bytes.length;
            }}
            let binary = '';
            const chunk = 0x8000;
            for (let i = 0; i < bytes.length; i += chunk) {{
                binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
            }}
            return btoa(binary);
        }}"""
        try:
            b64_raw = await mcp.evaluate_script(fetch_js)
            cleaned = self._unwrap_eval_string(b64_raw).strip('"')
            if cleaned.startswith("CHUNKED:"):
                total_len = int(cleaned.split(":", 1)[1])
                chunks: list[bytes] = []
                step = 3_000_000
                try:
                    for offset in range(0, total_len, step):
                        slice_js = f"""() => {{
                            const arr = window.__ffsDl;
                            if (!arr) return '';
                            const sub = arr.subarray({offset}, {min(offset + step, total_len)});
                            let binary = '';
                            const ch = 0x8000;
                            for (let i = 0; i < sub.length; i += ch) {{
                                binary += String.fromCharCode.apply(null, sub.subarray(i, i + ch));
                            }}
                            return btoa(binary);
                        }}"""
                        part_raw = self._unwrap_eval_string(await mcp.evaluate_script(slice_js)).strip('"')
                        part_runs = re.findall(r"[A-Za-z0-9+/=]+", part_raw)
                        if part_runs:
                            chunks.append(base64.b64decode("".join(part_runs)))
                finally:
                    try:
                        await mcp.evaluate_script("() => { delete window.__ffsDl; return true; }")
                    except Exception:
                        pass
                if chunks:
                    joined = b"".join(chunks)
                    if not kind or self._is_valid_media_bytes(joined, kind):
                        return joined

            # Extract longest base64 run if tool output includes wrapper prose
            runs = re.findall(r"[A-Za-z0-9+/=]{128,}", cleaned)
            if runs:
                longest = max(runs, key=len)
                decoded = base64.b64decode(longest)
                if not kind or self._is_valid_media_bytes(decoded, kind):
                    return decoded
        except Exception:
            pass

        if media_url.startswith(("http://", "https://")) and "/asb/" not in media_url:
            try:
                raw = await asyncio.to_thread(self._http_get_bytes, media_url)
                if not kind or self._is_valid_media_bytes(raw, kind):
                    return raw
            except Exception:
                return None

        if kind == "video" and ("flow.google.com/asb/" in media_url or "labs.google" in media_url):
            return await self._download_video_via_flow_tile_menu(mcp, media_url)
        return None

    async def _download_video_via_flow_tile_menu(
        self,
        mcp: McpChromeDevToolsClient,
        media_url: str,
    ) -> bytes | None:
        """Download a generated Flow video via the tile's 'Tuỳ chọn khác -> Tải xuống -> 720p/Kích thước gốc' menu."""
        dl_dir = Path.home() / "Downloads"
        dl_exts = (".mp4", ".webm", ".mov")
        before_files = (
            {p for p in dl_dir.iterdir() if p.is_file() and p.suffix.lower() in dl_exts}
            if dl_dir.is_dir()
            else set()
        )
        base_id = (media_url or "").split("=", 1)[0]

        trigger_js = f"""async () => {{
            const sleep = (ms) => new Promise(r => setTimeout(r, ms));
            const base = {json.dumps(base_id)};
            const tiles = Array.from(document.querySelectorAll('flow-grid-tile-container, flow-tile-container'));
            let target = base
                ? tiles.find(t => Array.from(t.querySelectorAll('img, video')).some(el => (el.src || el.currentSrc || '').startsWith(base)))
                : null;
            if (!target) {{
                const vts = tiles.filter(t => t.querySelector('flow-video-tile') || t.querySelector('video'));
                if (vts.length) target = vts[0];
            }}
            if (!target && tiles.length) target = tiles[0];
            if (!target) return 'NO_TILE';
            target.scrollIntoView({{ block: 'center' }});
            const moreBtn = target.querySelector(
                'button[aria-label*="Tuỳ chọn khác" i], button[aria-label*="Tùy chọn khác" i], button[aria-label*="More options" i]'
            );
            if (!moreBtn) return 'NO_MORE_BTN';
            moreBtn.click();
            await sleep(450);

            const btns = Array.from(document.querySelectorAll('.cdk-overlay-container [role="menuitem"], .mat-mdc-menu-panel [role="menuitem"]'));
            const dl = btns.find(x => (x.innerText || '').includes('Tải xuống') || (x.innerText || '').includes('Download'));
            if (!dl) return 'NO_DL';

            dl.dispatchEvent(new MouseEvent('mouseenter', {{ bubbles: true }}));
            dl.click();
            await sleep(450);

            const subBtns = Array.from(document.querySelectorAll('.cdk-overlay-container [role="menuitem"], .mat-mdc-menu-panel [role="menuitem"]'));
            const opt = subBtns.find(x => {{
                const t = (x.innerText || '').toLowerCase();
                return t.includes('720p') || t.includes('kích thước gốc') || t.includes('kích thước gốc') || t.includes('original') || t.includes('mp4');
            }});
            if (!opt) return 'NO_720P_OPTION';
            opt.click();
            return 'TRIGGERED';
        }}"""
        try:
            triggered = self._unwrap_eval_string(await mcp.evaluate_script(trigger_js)).strip('"')
            if triggered != "TRIGGERED":
                return None

            for _ in range(60):
                await asyncio.sleep(0.5)
                if not dl_dir.is_dir():
                    continue
                after_files = {
                    p for p in dl_dir.iterdir()
                    if p.is_file()
                    and p.suffix.lower() in dl_exts
                    and not p.name.endswith((".crdownload", ".tmp"))
                }
                new_files = list(after_files - before_files)
                if new_files:
                    newest = max(new_files, key=lambda p: p.stat().st_mtime)
                    size1 = newest.stat().st_size
                    await asyncio.sleep(0.25)
                    if not newest.is_file():
                        continue
                    size2 = newest.stat().st_size
                    if size1 != size2 or size2 <= 1024:
                        continue
                    data = newest.read_bytes()
                    if self._is_valid_media_bytes(data, kind="video"):
                        try:
                            newest.unlink()
                        except OSError:
                            pass
                        return data
        except McpError:
            raise
        except Exception:
            return None
        return None

    @staticmethod
    def _http_get_bytes(url: str) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60.0) as resp:
            return resp.read()
