"""Async MCP JSON-RPC 2.0 stdio client for chrome-devtools-mcp + snapshot parser."""

from __future__ import annotations

import asyncio
from collections import deque
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from .config import CHROME_PROFILE_DIR, FLOW_URL


class McpError(RuntimeError):
    """Raised when MCP stdio transport or tool invocation fails."""


def resolve_npx_binary(npx_command: str = "npx") -> str:
    """Resolve npx executable cleanly across Windows (.cmd) and POSIX."""
    cmd = (npx_command or "npx").strip()
    candidate = Path(cmd)
    if candidate.is_file():
        return str(candidate)

    if os.name == "nt":
        base = candidate.name.lower()
        if base in ("npx", "npx.cmd", "npx.exe"):
            for variant in ("npx.cmd", "npx.exe", "npx"):
                found = shutil.which(variant)
                if found:
                    return found
            common_paths = [
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "npx.cmd",
                Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "nodejs" / "npx.cmd",
                Path(os.environ.get("APPDATA", "")) / "npm" / "npx.cmd",
            ]
            for cp in common_paths:
                if cp.is_file():
                    return str(cp)

    found = shutil.which(cmd)
    if found:
        return found
    raise FileNotFoundError(
        f"Không tìm thấy lệnh '{cmd}' (Node.js / npx). Hãy cài Node.js LTS để chạy chrome-devtools-mcp."
    )


def find_chrome_executable() -> str:
    """Find installed Google Chrome, Chromium, or Microsoft Edge on Windows/POSIX."""
    env_override = os.environ.get("CHROME_EXECUTABLE", "").strip()
    if env_override and Path(env_override).is_file():
        return env_override

    if os.name == "nt":
        roots = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_candidates = [
            r"Google\Chrome\Application\chrome.exe",
            r"Google\Chrome Beta\Application\chrome.exe",
            r"Chromium\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
        ]
        for root in roots:
            if not root:
                continue
            for rel in rel_candidates:
                exe = Path(root) / rel
                if exe.is_file():
                    return str(exe)

    for binary in ("google-chrome", "chrome", "chromium", "chromium-browser", "msedge"):
        found = shutil.which(binary)
        if found:
            return found

    raise FileNotFoundError(
        "Không tìm thấy trình duyệt Google Chrome hoặc Microsoft Edge trên hệ thống."
    )


def _mark_preferences_clean_exit(profile_dir: Path) -> bool:
    """Mark Chrome Preferences as cleanly exited only when profile is missing/dirty and unlocked."""
    for lock_name in ("lockfile", "SingletonLock"):
        lock_path = profile_dir / lock_name
        if lock_path.exists() or lock_path.is_symlink():
            return False

    default_dir = profile_dir / "Default"
    prefs_path = default_dir / "Preferences"

    prefs: dict[str, Any] = {}
    if prefs_path.is_file():
        try:
            parsed = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                profile_sec_existing = parsed.get("profile")
                if (
                    isinstance(profile_sec_existing, dict)
                    and profile_sec_existing.get("exit_type") == "Normal"
                    and profile_sec_existing.get("exited_cleanly") is True
                    and parsed.get("exited_cleanly") is True
                ):
                    return False
                prefs = parsed
        except Exception:
            prefs = {}

    default_dir.mkdir(parents=True, exist_ok=True)
    profile_sec = prefs.get("profile")
    if not isinstance(profile_sec, dict):
        profile_sec = {}
    profile_sec["exit_type"] = "Normal"
    profile_sec["exited_cleanly"] = True
    prefs["profile"] = profile_sec
    prefs["exited_cleanly"] = True

    try:
        prefs_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
        return True
    except OSError:
        return False


def launch_debug_chrome(
    port: int = 9222,
    profile_dir: Path = CHROME_PROFILE_DIR,
    visible: bool = True,
    start_url: str = FLOW_URL,
    proxy_server: str = "",
    offscreen: bool = False,
) -> subprocess.Popen[bytes]:
    """Launch Chrome/Edge with remote debugging enabled and a dedicated user profile."""
    profile_path = Path(profile_dir).resolve()
    profile_path.mkdir(parents=True, exist_ok=True)
    _mark_preferences_clean_exit(profile_path)

    exe = find_chrome_executable()
    args = [
        exe,
        f"--remote-debugging-port={int(port)}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={profile_path}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-default-apps",
        "--disable-features=Translate,OptimizationGuideModelDownloading",
        "--disable-blink-features=AutomationControlled",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--hide-crash-restore-bubble",
        "--disk-cache-size=268435456",
        "--media-cache-size=134217728",
    ]
    if proxy_server and proxy_server.strip():
        args.append(f"--proxy-server={proxy_server.strip()}")
    if offscreen:
        args.extend(["--window-position=-32000,-32000", "--window-size=1366,900"])
    elif not visible:
        args.append("--headless=new")
    if start_url:
        args.append(start_url)

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    return subprocess.Popen(args, **popen_kwargs)


# ---------------------------------------------------------------------------
# Accessibility Snapshot & Pages Parser
# ---------------------------------------------------------------------------

_UID_PREFIX_RE = re.compile(
    r"^(?:[-*•]\s*)?(?:\[\s*(?:uid\s*[:=]\s*)?(?P<b_uid>[A-Za-z0-9_.:-]+)\s*\]"
    r"|uid\s*[:=]\s*(?P<u_uid>[A-Za-z0-9_.:-]+))\s+(?P<rest>.+)$"
)
_UID_INLINE_RE = re.compile(
    r"^(?:[-*•]\s*)?(?P<before>.+?)\s+\[\s*(?:uid\s*[:=]\s*)?(?P<s_uid>[A-Za-z0-9_.:-]+)\s*\](?P<after>(?:\s+.*)?)$"
)
_ATTR_KV_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_-]*)=("((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|[^\s]+)')
_QUOTED_STR_RE = re.compile(r'"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'')


def _unescape_quoted(raw: str) -> str:
    return raw.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\")


def parse_a11y_snapshot(snapshot_text: str) -> list[dict[str, Any]]:
    """Parse chrome-devtools-mcp accessibility text snapshot into structured element dicts.

    Supports formats such as:
      uid=1_12 button "New project"
      uid=1_15 textbox "Generate a video..." value=""
      [uid=2_4] button "Create"
      - button "Generate" [uid=12] disabled
    """
    if not snapshot_text:
        return []

    elements: list[dict[str, Any]] = []
    for raw_line in snapshot_text.splitlines():
        if not raw_line.strip():
            continue
        stripped = raw_line.lstrip(" \t")
        indent = len(raw_line) - len(stripped)
        depth = indent // 2

        uid = ""
        rest = ""
        m_pre = _UID_PREFIX_RE.match(stripped)
        if m_pre:
            uid = m_pre.group("b_uid") or m_pre.group("u_uid") or ""
            rest = m_pre.group("rest").strip()
        else:
            m_inl = _UID_INLINE_RE.match(stripped)
            if m_inl:
                uid = m_inl.group("s_uid") or ""
                rest = f"{m_inl.group('before')} {m_inl.group('after') or ''}".strip()

        if not uid or not rest:
            continue

        # Extract role (first token before whitespace or quote)
        role_match = re.match(r"^([A-Za-z0-9_:-]+)(?:\s+(.*))?$", rest)
        if not role_match:
            continue
        role = role_match.group(1)
        tail = (role_match.group(2) or "").strip()

        # Extract key="value" attributes first so we don't confuse them with the primary label
        attrs: dict[str, str] = {}
        attr_spans: list[tuple[int, int]] = []
        for am in _ATTR_KV_RE.finditer(tail):
            k = am.group(1).lower()
            if am.group(3) is not None:
                v = _unescape_quoted(am.group(3))
            elif am.group(4) is not None:
                v = _unescape_quoted(am.group(4))
            else:
                v = am.group(2)
            attrs[k] = v
            attr_spans.append(am.span())

        # Remove key=value spans from tail to isolate standalone quoted name & boolean flags
        cleaned_chunks: list[str] = []
        cursor = 0
        for start, end in attr_spans:
            cleaned_chunks.append(tail[cursor:start])
            cursor = end
        cleaned_chunks.append(tail[cursor:])
        non_attr_tail = " ".join(cleaned_chunks).strip()

        name = ""
        qm = _QUOTED_STR_RE.search(non_attr_tail)
        if qm:
            raw_q = qm.group(1) if qm.group(1) is not None else (qm.group(2) or "")
            name = _unescape_quoted(raw_q)
            flags_str = (non_attr_tail[: qm.start()] + " " + non_attr_tail[qm.end() :]).strip()
        else:
            flags_str = non_attr_tail

        if not name and "name" in attrs:
            name = attrs["name"]
        elif not name and "label" in attrs:
            name = attrs["label"]

        flag_tokens = {tok.lower().strip(",;") for tok in flags_str.split() if tok.strip(",;")}
        value = attrs.get("value", "")
        description = attrs.get("description", "")
        url = attrs.get("url", "")
        text = name or value or description

        elements.append(
            {
                "uid": uid,
                "role": role,
                "name": name,
                "text": text,
                "value": value,
                "description": description,
                "url": url,
                "disabled": "disabled" in flag_tokens or attrs.get("disabled", "").lower() == "true",
                "focused": "focused" in flag_tokens,
                "checked": "checked" in flag_tokens,
                "depth": depth,
                "raw": stripped,
            }
        )

    return elements


def find_snapshot_elements(
    elements: list[dict[str, Any]],
    roles: tuple[str, ...] | list[str] | None = None,
    hints: str | list[str] = "",
    include_disabled: bool = False,
) -> list[dict[str, Any]]:
    """Filter parsed snapshot elements by accessible role and pipe-separated text hints."""
    role_set = {r.lower() for r in roles} if roles else None
    if isinstance(hints, str):
        hint_list = [h.strip().lower() for h in hints.split("|") if h.strip()]
    else:
        hint_list = [str(h).strip().lower() for h in hints if str(h).strip()]

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, el in enumerate(elements):
        if not include_disabled and el.get("disabled"):
            continue
        el_role = str(el.get("role", "")).lower()
        if role_set and el_role not in role_set:
            continue

        haystack = " ".join(
            [
                str(el.get("name", "")),
                str(el.get("text", "")),
                str(el.get("description", "")),
                str(el.get("value", "")),
            ]
        ).lower()

        if not hint_list:
            scored.append((1, -idx, el))
            continue

        best_score = 0
        for rank, h in enumerate(hint_list):
            # Ignore pure CSS syntax hints when matching a11y labels unless role matches
            if "[" in h or "." in h and " " not in h:
                continue
            if h == str(el.get("name", "")).strip().lower():
                best_score = max(best_score, 100 - rank)
            elif h in haystack:
                best_score = max(best_score, 60 - rank)

        if best_score > 0:
            scored.append((best_score, -idx, el))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored]


def _normalize_page_entry(entry: dict[str, Any], fallback_idx: int) -> dict[str, Any]:
    """Ensure every parsed page metadata dict includes integer id, pageId, and idx."""
    out = dict(entry)
    raw_pid = out.get("pageId", out.get("id", out.get("idx", fallback_idx)))
    try:
        pid = int(raw_pid)
    except (TypeError, ValueError):
        pid = fallback_idx
    out["id"] = pid
    out["pageId"] = pid
    out["idx"] = pid
    out["selected"] = bool(out.get("selected", False))
    return out


def parse_pages_output(pages_text: str) -> list[dict[str, Any]]:
    """Parse chrome-devtools-mcp list_pages text response into page metadata dicts."""
    pages: list[dict[str, Any]] = []
    if not pages_text:
        return pages

    # Try JSON first in case a custom/mock MCP server returns JSON text
    stripped = pages_text.strip()
    if stripped.startswith(("[", "{")):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, list):
                return [
                    _normalize_page_entry(p, idx)
                    for idx, p in enumerate(parsed)
                    if isinstance(p, dict)
                ]
            if isinstance(parsed, dict):
                raw_pages = parsed.get("pages")
                if not isinstance(raw_pages, list):
                    raw_pages = parsed.get("openedPages")
                if isinstance(raw_pages, list):
                    return [
                        _normalize_page_entry(p, idx)
                        for idx, p in enumerate(raw_pages)
                        if isinstance(p, dict)
                    ]
        except json.JSONDecodeError:
            pass

    # Typical chrome-devtools-mcp format:
    # 0: https://labs.google/fx/tools/flow [selected]
    # or "## Pages\n1: https://labs.google/fx/tools/flow [selected]"
    line_re = re.compile(r"^\s*(?:[-*]\s*)?(?P<idx>\d+)\s*[:.)]\s*(?P<rest>.+?)\s*$")
    url_re = re.compile(r"(https?://[^\s\]]+|about:[^\s\]]+|chrome://[^\s\]]+|file://[^\s\]]+)")
    for line in pages_text.splitlines():
        m = line_re.match(line)
        if not m:
            continue
        idx = int(m.group("idx"))
        rest = m.group("rest")
        um = url_re.search(rest)
        url = um.group(1) if um else rest.split()[0]
        if url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        selected = "[selected]" in rest.lower() or "(selected)" in rest.lower() or "* " in line
        title = rest
        if um:
            title = (rest[: um.start()] + " " + rest[um.end() :]).replace("[selected]", "").strip(" -—:")
        pages.append(
            {
                "id": idx,
                "pageId": idx,
                "idx": idx,
                "url": url,
                "title": title,
                "selected": selected,
                "raw": line.strip(),
            }
        )
    return pages


# ---------------------------------------------------------------------------
# MCP Stdio JSON-RPC 2.0 Client
# ---------------------------------------------------------------------------


class McpChromeDevToolsClient:
    """Async JSON-RPC 2.0 stdio client for chrome-devtools-mcp."""

    def __init__(
        self,
        browser_url: str = "http://127.0.0.1:9222",
        npx_command: str = "npx",
        mcp_package: str = "chrome-devtools-mcp@latest",
        command: list[str] | None = None,
        env: dict[str, str] | None = None,
        request_timeout: float = 60.0,
    ) -> None:
        self.browser_url = browser_url
        self.npx_command = npx_command
        self.mcp_package = mcp_package
        self._custom_command = list(command) if command else None
        self._env = dict(env) if env else None
        self.request_timeout = float(request_timeout)

        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._next_id = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._stderr_tail: deque[str] = deque(maxlen=50)
        self._tools: dict[str, dict[str, Any]] = {}
        self._server_info: dict[str, Any] = {}
        self._initialized = False
        self._active_page_id: int | None = None

    @property
    def is_connected(self) -> bool:
        return (
            self._proc is not None
            and self._proc.returncode is None
            and self._initialized
        )

    @property
    def tool_names(self) -> list[str]:
        return sorted(self._tools.keys())

    @property
    def stderr_output(self) -> str:
        return "\n".join(self._stderr_tail)

    async def __aenter__(self) -> McpChromeDevToolsClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    def _build_command(self) -> list[str]:
        if self._custom_command:
            return list(self._custom_command)
        npx_bin = resolve_npx_binary(self.npx_command)
        return [
            npx_bin,
            "-y",
            self.mcp_package,
            "--browserUrl",
            self.browser_url,
        ]

    async def connect(self) -> dict[str, Any]:
        """Spawn MCP server subprocess, perform MCP handshake, and discover tools."""
        if self.is_connected:
            return {
                "serverInfo": self._server_info,
                "tools": self.tool_names,
            }

        await self.close()
        cmd = self._build_command()
        merged_env = os.environ.copy()
        merged_env.setdefault("NO_COLOR", "1")
        if self._env:
            merged_env.update(self._env)

        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=merged_env,
            limit=16 * 1024 * 1024,  # 16MB line buffer for large snapshots/scripts
        )
        self._reader_task = asyncio.create_task(self._stdout_loop(), name="mcp-stdout")
        self._stderr_task = asyncio.create_task(self._stderr_loop(), name="mcp-stderr")

        try:
            init_res = await self.request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {
                        "name": "flow-film-studio",
                        "version": "1.0.0",
                    },
                },
                timeout=self.request_timeout,
            )
            self._server_info = init_res.get("serverInfo", {}) if isinstance(init_res, dict) else {}
            await self.notify("notifications/initialized", {})
            await self.list_tools()
            self._initialized = True
            return {
                "serverInfo": self._server_info,
                "tools": self.tool_names,
            }
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        """Cleanly terminate MCP subprocess and cancel pending requests."""
        self._initialized = False
        self._active_page_id = None
        proc = self._proc
        self._proc = None

        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(McpError("MCP connection closed"))
        self._pending.clear()

        if proc is not None:
            if proc.stdin and not proc.stdin.is_closing():
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(), timeout=0.4)
                except Exception:
                    pass
            if proc.returncode is None:
                if os.name == "nt" and proc.pid:
                    try:
                        await asyncio.to_thread(
                            subprocess.run,
                            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            check=False,
                        )
                    except Exception:
                        pass
                if proc.returncode is None:
                    try:
                        proc.terminate()
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except Exception:
                        try:
                            proc.kill()
                            await asyncio.wait_for(proc.wait(), timeout=1.5)
                        except Exception:
                            pass

        for task in (self._reader_task, self._stderr_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self._reader_task = None
        self._stderr_task = None

    async def _stderr_loop(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        stream = self._proc.stderr
        try:
            while True:
                line = await stream.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace").rstrip("\r\n")
                if decoded:
                    self._stderr_tail.append(decoded)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def _stdout_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        stream = self._proc.stdout
        try:
            while True:
                raw_line = await stream.readline()
                if not raw_line:
                    break

                stripped = raw_line.strip()
                if not stripped:
                    continue

                payload_bytes: bytes | None = None
                lower = stripped.lower()
                if lower.startswith(b"content-length:"):
                    length_str = stripped.split(b":", 1)[1].strip()
                    length = int(length_str)
                    # Consume header separator lines until blank line
                    while True:
                        hdr = await stream.readline()
                        if not hdr or hdr in (b"\r\n", b"\n"):
                            break
                    payload_bytes = await stream.readexactly(length)
                elif stripped.startswith(b"{"):
                    payload_bytes = stripped
                else:
                    # Ignore non-JSON banner lines
                    continue

                try:
                    msg = json.loads(payload_bytes.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue

                if not isinstance(msg, dict):
                    continue

                msg_id = msg.get("id")
                if msg_id is not None and ("result" in msg or "error" in msg):
                    try:
                        req_id = int(msg_id)
                    except (TypeError, ValueError):
                        continue
                    fut = self._pending.pop(req_id, None)
                    if fut is not None and not fut.done():
                        if "error" in msg and msg["error"] is not None:
                            err_obj = msg["error"]
                            err_msg = (
                                err_obj.get("message", str(err_obj))
                                if isinstance(err_obj, dict)
                                else str(err_obj)
                            )
                            fut.set_exception(McpError(f"MCP JSON-RPC error: {err_msg}"))
                        else:
                            res = msg.get("result")
                            fut.set_result(res if isinstance(res, dict) else {"value": res})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(McpError(f"MCP reader stream ended: {exc}"))
            self._pending.clear()
            return

        # EOF reached: fail any remaining pending requests with stderr details
        tail = self.stderr_output
        detail = f" (stderr: {tail[-400:]})" if tail else ""
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(McpError(f"MCP server exited unexpectedly{detail}"))
        self._pending.clear()

    async def _send_json(self, message: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None or self._proc.returncode is not None:
            raise McpError("MCP process is not running")
        encoded = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self._proc.stdin.write(encoded)
            await self._proc.stdin.drain()

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a JSON-RPC 2.0 notification (no id)."""
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        await self._send_json(msg)

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send a JSON-RPC 2.0 request and await its result."""
        self._next_id += 1
        req_id = self._next_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut

        msg: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            msg["params"] = params

        eff_timeout = self.request_timeout if timeout is None else float(timeout)
        try:
            await self._send_json(msg)
            return await asyncio.wait_for(fut, timeout=eff_timeout)
        except asyncio.TimeoutError as exc:
            self._pending.pop(req_id, None)
            raise McpError(f"MCP request '{method}' timed out after {eff_timeout:.1f}s") from exc
        except Exception:
            self._pending.pop(req_id, None)
            raise

    async def list_tools(self) -> list[dict[str, Any]]:
        """Call tools/list and cache tool input schemas."""
        res = await self.request("tools/list", {})
        tools = res.get("tools", []) if isinstance(res, dict) else []
        parsed_tools: list[dict[str, Any]] = []
        self._tools.clear()
        for t in tools:
            if isinstance(t, dict) and t.get("name"):
                name = str(t["name"])
                self._tools[name] = t
                parsed_tools.append(t)
        return parsed_tools

    @staticmethod
    def extract_text(result: dict[str, Any]) -> str:
        """Extract concatenated text content from an MCP tools/call result."""
        if not isinstance(result, dict):
            return str(result)
        content = result.get("content")
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") == "text" and "text" in item:
                        parts.append(str(item["text"]))
                    elif "text" in item:
                        parts.append(str(item["text"]))
            return "\n".join(parts)
        if "text" in result:
            return str(result["text"])
        return json.dumps(result, ensure_ascii=False)

    def _tool_prop_schema(self, tool_name: str, prop_name: str) -> dict[str, Any] | None:
        schema = self._tools.get(tool_name, {}).get("inputSchema", {})
        props = schema.get("properties", {}) if isinstance(schema, dict) else {}
        prop = props.get(prop_name) if isinstance(props, dict) else None
        return prop if isinstance(prop, dict) else None

    def _tool_has_prop(self, tool_name: str, prop_name: str) -> bool:
        return self._tool_prop_schema(tool_name, prop_name) is not None or (
            prop_name in (self._tools.get(tool_name, {}).get("inputSchema", {}).get("properties", {}) or {})
        )

    def _sync_pages_from_result(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        structured = result.get("structuredContent") if isinstance(result, dict) else None
        if isinstance(structured, dict):
            raw_list = structured.get("pages")
            if not isinstance(raw_list, list):
                raw_list = structured.get("openedPages")
            if isinstance(raw_list, list):
                entries = [
                    _normalize_page_entry(p, idx)
                    for idx, p in enumerate(raw_list)
                    if isinstance(p, dict)
                ]
        if not entries:
            entries = parse_pages_output(self.extract_text(result))

        selected_entry = next((e for e in entries if e.get("selected")), None)
        if selected_entry is not None:
            self._active_page_id = int(selected_entry["pageId"])
        elif self._active_page_id is None and entries:
            self._active_page_id = int(entries[0]["pageId"])
        return entries

    async def _resolve_page_id(self, page_id: int | None = None) -> int:
        if page_id is not None:
            return int(page_id)
        if self._active_page_id is not None:
            return self._active_page_id
        res = await self.call_tool("list_pages", {})
        self._sync_pages_from_result(res)
        return self._active_page_id if self._active_page_id is not None else 0

    async def _attach_page_target(
        self,
        tool_name: str,
        args: dict[str, Any],
        page_id: int | None = None,
    ) -> None:
        if self._tool_has_prop(tool_name, "pageId"):
            args["pageId"] = await self._resolve_page_id(page_id)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Invoke an MCP tool via tools/call and validate isError."""
        res = await self.request(
            "tools/call",
            {
                "name": name,
                "arguments": arguments or {},
            },
            timeout=timeout,
        )
        if isinstance(res, dict) and res.get("isError"):
            err_text = self.extract_text(res)
            raise McpError(f"MCP tool '{name}' returned error: {err_text}")
        return res

    # ------------------------------------------------------------------
    # High-level chrome-devtools-mcp tool wrappers
    # ------------------------------------------------------------------

    async def list_pages(self) -> str:
        res = await self.call_tool("list_pages", {})
        self._sync_pages_from_result(res)
        return self.extract_text(res)

    async def new_page(self, url: str = "about:blank", timeout: int | None = None) -> str:
        args: dict[str, Any] = {"url": url}
        if timeout is not None:
            args["timeout"] = int(timeout)
        res = await self.call_tool("new_page", args)
        self._sync_pages_from_result(res)
        return self.extract_text(res)

    async def select_page(self, page_idx: int, bring_to_front: bool = True) -> str:
        pid = int(page_idx)
        self._active_page_id = pid
        if self._tool_has_prop("select_page", "pageId"):
            args: dict[str, Any] = {"pageId": pid}
        else:
            args = {"pageIdx": pid}
        if bring_to_front and self._tool_has_prop("select_page", "bringToFront"):
            args["bringToFront"] = True
        res = await self.call_tool("select_page", args)
        self._sync_pages_from_result(res)
        return self.extract_text(res)

    async def navigate_page(
        self,
        url: str,
        nav_type: str = "url",
        timeout: int | None = None,
        page_id: int | None = None,
    ) -> str:
        args: dict[str, Any] = {"url": url}
        await self._attach_page_target("navigate_page", args, page_id)
        if self._tool_has_prop("navigate_page", "type"):
            args["type"] = nav_type
        if timeout is not None:
            args["timeout"] = int(timeout)
        res = await self.call_tool("navigate_page", args)
        return self.extract_text(res)

    async def wait_for(
        self,
        text: str | list[str],
        timeout: int = 30000,
        visible: bool | None = None,
        page_id: int | None = None,
    ) -> str:
        text_prop = self._tool_prop_schema("wait_for", "text")
        if isinstance(text_prop, dict) and text_prop.get("type") == "array":
            text_val: str | list[str] = [text] if isinstance(text, str) else [str(x) for x in text]
        else:
            text_val = text if isinstance(text, str) else (str(text[0]) if text else "")

        args: dict[str, Any] = {"text": text_val, "timeout": int(timeout)}
        if visible is not None and self._tool_has_prop("wait_for", "visible"):
            args["visible"] = bool(visible)
        await self._attach_page_target("wait_for", args, page_id)
        res = await self.call_tool("wait_for", args, timeout=max(35.0, timeout / 1000.0 + 5.0))
        return self.extract_text(res)

    async def take_snapshot(self, verbose: bool = False, page_id: int | None = None) -> str:
        args: dict[str, Any] = {}
        await self._attach_page_target("take_snapshot", args, page_id)
        if verbose and self._tool_has_prop("take_snapshot", "verbose"):
            args["verbose"] = True
        res = await self.call_tool("take_snapshot", args)
        return self.extract_text(res)

    async def click(
        self,
        uid: str,
        dbl_click: bool = False,
        page_id: int | None = None,
    ) -> str:
        args: dict[str, Any] = {"uid": str(uid)}
        await self._attach_page_target("click", args, page_id)
        if dbl_click:
            args["dblClick"] = True
        res = await self.call_tool("click", args)
        return self.extract_text(res)

    async def fill(self, uid: str, value: str, page_id: int | None = None) -> str:
        args: dict[str, Any] = {"uid": str(uid), "value": str(value)}
        await self._attach_page_target("fill", args, page_id)
        res = await self.call_tool("fill", args)
        return self.extract_text(res)

    async def upload_file(
        self,
        uid: str,
        file_path: str | Path | list[str | Path],
        page_id: int | None = None,
    ) -> str:
        raw_list = list(file_path) if isinstance(file_path, (list, tuple)) else [file_path]
        resolved_list = [str(Path(p).resolve()) for p in raw_list]
        args: dict[str, Any] = {"uid": str(uid)}
        await self._attach_page_target("upload_file", args, page_id)
        if self._tool_has_prop("upload_file", "filePaths"):
            args["filePaths"] = resolved_list
        else:
            args["filePath"] = resolved_list[0]
        res = await self.call_tool("upload_file", args)
        return self.extract_text(res)

    async def evaluate_script(
        self,
        function: str,
        args: list[dict[str, Any]] | None = None,
        page_id: int | None = None,
    ) -> str:
        payload: dict[str, Any] = {"function": function}
        await self._attach_page_target("evaluate_script", payload, page_id)
        if args:
            payload["args"] = args
        res = await self.call_tool("evaluate_script", payload)
        return self.extract_text(res)

    async def list_network_requests(
        self,
        resource_types: list[str] | None = None,
        page_size: int | None = None,
        page_idx: int | None = None,
        page_id: int | None = None,
    ) -> str:
        args: dict[str, Any] = {}
        await self._attach_page_target("list_network_requests", args, page_id)
        if resource_types:
            args["resourceTypes"] = resource_types
        if page_size is not None:
            args["pageSize"] = int(page_size)
        if page_idx is not None:
            args["pageIdx"] = int(page_idx)
        res = await self.call_tool("list_network_requests", args)
        return self.extract_text(res)

    async def get_network_request(
        self,
        reqid: int | None = None,
        page_id: int | None = None,
    ) -> str:
        args: dict[str, Any] = {}
        await self._attach_page_target("get_network_request", args, page_id)
        if reqid is not None:
            args["reqid"] = int(reqid)
        res = await self.call_tool("get_network_request", args)
        return self.extract_text(res)

    async def take_screenshot(
        self,
        file_path: str | Path | None = None,
        uid: str | None = None,
        full_page: bool = False,
        page_id: int | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {}
        await self._attach_page_target("take_screenshot", args, page_id)
        if file_path is not None:
            args["filePath"] = str(Path(file_path).resolve())
        if uid is not None:
            args["uid"] = str(uid)
        if full_page:
            args["fullPage"] = True
        return await self.call_tool("take_screenshot", args)
