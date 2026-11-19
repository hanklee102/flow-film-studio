"""Unit & integration tests for Layer 1: Config, EventHub, DB, MCP DevTools Client, and GoogleFlowController."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from studio import config, db as db_mod, events, google_flow, mcp_devtools
from studio.db import DB
from studio.events import EventHub
from studio.google_flow import FlowAuthRequiredError, GoogleFlowController
from studio.mcp_devtools import McpChromeDevToolsClient, McpError, find_snapshot_elements, parse_a11y_snapshot, parse_pages_output


# ---------------------------------------------------------------------------
# 1. Snapshot & Page Parser Tests
# ---------------------------------------------------------------------------


def test_parse_a11y_snapshot_extracts_uid_role_name_and_flags() -> None:
    sample_snapshot = """
uid=1_0 RootWebArea "Google Labs Flow" url="https://labs.google/fx/tools/flow"
  uid=1_12 button "New project" focused
  [uid=2_4] combobox "Frames to Video" value="Frames to Video"
  - textbox "Generate a video with text and frames..." [uid=1_15] value=""
  * button "Generate" [uid=99] disabled
  uid=3_8 link name="Documentation" url="https://labs.google/docs"
"""
    elements = parse_a11y_snapshot(sample_snapshot)
    assert len(elements) == 6

    by_uid = {el["uid"]: el for el in elements}
    assert by_uid["1_0"]["role"] == "RootWebArea"
    assert by_uid["1_0"]["name"] == "Google Labs Flow"
    assert by_uid["1_0"]["url"] == "https://labs.google/fx/tools/flow"

    assert by_uid["1_12"]["role"] == "button"
    assert by_uid["1_12"]["name"] == "New project"
    assert by_uid["1_12"]["focused"] is True
    assert by_uid["1_12"]["disabled"] is False

    assert by_uid["2_4"]["role"] == "combobox"
    assert by_uid["2_4"]["name"] == "Frames to Video"
    assert by_uid["2_4"]["value"] == "Frames to Video"

    assert by_uid["1_15"]["role"] == "textbox"
    assert "Generate a video" in by_uid["1_15"]["name"]

    assert by_uid["99"]["role"] == "button"
    assert by_uid["99"]["name"] == "Generate"
    assert by_uid["99"]["disabled"] is True

    assert by_uid["3_8"]["role"] == "link"
    assert by_uid["3_8"]["name"] == "Documentation"

    # find_snapshot_elements skips disabled unless requested
    enabled_gen = find_snapshot_elements(elements, ("button",), "Generate", include_disabled=False)
    assert enabled_gen == []
    all_gen = find_snapshot_elements(elements, ("button",), "Generate", include_disabled=True)
    assert len(all_gen) == 1 and all_gen[0]["uid"] == "99"


def test_parse_pages_output_formats() -> None:
    raw = """
0: https://labs.google/fx/tools/flow - Flow Studio [selected]
1: https://gemini.google.com/app - Gemini
"""
    pages = parse_pages_output(raw)
    assert len(pages) == 2
    assert pages[0]["idx"] == 0
    assert pages[0]["url"] == "https://labs.google/fx/tools/flow"
    assert pages[0]["selected"] is True
    assert pages[1]["idx"] == 1
    assert pages[1]["selected"] is False


# ---------------------------------------------------------------------------
# 2. Fake Stdio MCP Server Subprocess Tests (JSON-RPC 2.0 + Content-Length / Line Framing)
# ---------------------------------------------------------------------------

FAKE_MCP_SERVER_CODE = r'''
import json
import sys

mode = sys.argv[1] if len(sys.argv) > 1 else "line"
calls = []
current_url = sys.argv[2] if len(sys.argv) > 2 else "https://labs.google/fx/tools/flow"
snapshot_override = sys.argv[3] if len(sys.argv) > 3 else ""

def send(obj):
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if mode == "content-length":
        hdr = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        sys.stdout.buffer.write(hdr + raw)
    else:
        sys.stdout.buffer.write(raw + b"\n")
    sys.stdout.buffer.flush()

for raw_line in sys.stdin.buffer:
    line = raw_line.strip()
    if not line:
        continue
    msg = json.loads(line.decode("utf-8"))
    method = msg.get("method", "")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if req_id is None:
        # Notification such as notifications/initialized
        calls.append({"notification": method})
        continue

    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "fake-chrome-devtools-mcp", "version": "0.9.9"},
                "capabilities": {"tools": {}},
            },
        })
    elif method == "tools/list":
        tool_names = [
            "list_pages", "new_page", "select_page", "navigate_page",
            "wait_for", "take_snapshot", "click", "fill", "upload_file",
            "evaluate_script", "list_network_requests", "get_network_request",
            "take_screenshot",
        ]
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": name,
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "bringToFront": {"type": "boolean"},
                                "verbose": {"type": "boolean"},
                                "type": {"type": "string"},
                            },
                        },
                    }
                    for name in tool_names
                ]
            },
        })
    elif method == "tools/call":
        tname = params.get("name")
        targs = params.get("arguments") or {}
        calls.append({"tool": tname, "args": targs})
        if tname == "list_pages":
            text = f"0: {current_url} [selected]"
        elif tname == "take_snapshot":
            text = snapshot_override or (
                f'uid=1_0 RootWebArea "Flow" url="{current_url}"\n'
                '  uid=1_2 textbox "Generate a video..." value=""\n'
                '  uid=1_3 button "Generate"\n'
            )
        elif tname == "evaluate_script":
            text = json.dumps({"calls": calls})
        elif tname == "fail_tool":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"isError": True, "content": [{"type": "text", "text": "boom"}]},
            })
            continue
        else:
            text = f"ok:{tname}:{json.dumps(targs, sort_keys=True)}"
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": text}]},
        })
    else:
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unknown method {method}"},
        })
'''


@pytest.mark.parametrize("framing_mode", ["line", "content-length"])
def test_mcp_chrome_devtools_client_stdio_framing(tmp_path: Path, framing_mode: str) -> None:
    server_script = tmp_path / "fake_mcp_server.py"
    server_script.write_text(FAKE_MCP_SERVER_CODE, encoding="utf-8")

    sample_upload = tmp_path / "ingredient.png"
    sample_upload.write_bytes(b"\x89PNG\r\n\x1a\n")

    async def _run() -> None:
        client = McpChromeDevToolsClient(
            command=[sys.executable, "-u", str(server_script), framing_mode],
            request_timeout=10.0,
        )
        async with client:
            assert client.is_connected
            assert "take_snapshot" in client.tool_names
            assert "upload_file" in client.tool_names

            pages_txt = await client.list_pages()
            assert "labs.google/fx/tools/flow" in pages_txt

            snap_txt = await client.take_snapshot(verbose=True)
            parsed = parse_a11y_snapshot(snap_txt)
            assert any(el["uid"] == "1_2" and el["role"] == "textbox" for el in parsed)

            fill_res = await client.fill("1_2", "Cinematic rain in Saigon")
            assert "Cinematic rain in Saigon" in fill_res

            up_res = await client.upload_file("1_2", sample_upload)
            assert str(sample_upload.resolve()).replace("\\", "\\\\") in up_res or sample_upload.name in up_res

            click_res = await client.click("1_3")
            assert "1_3" in click_res

            eval_txt = await client.evaluate_script("() => 1")
            recorded = json.loads(eval_txt)["calls"]
            assert {"notification": "notifications/initialized"} in recorded
            assert any(c.get("tool") == "fill" for c in recorded)

            with pytest.raises(McpError):
                await client.call_tool("fail_tool", {})

        assert not client.is_connected

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. DB, EventHub & GoogleFlowController Mock + Auth/CAPTCHA Guardrail Tests
# ---------------------------------------------------------------------------


def test_db_and_event_hub_roundtrip(tmp_path: Path) -> None:
    test_db = DB(tmp_path / "studio_test.db")
    settings = test_db.set_settings({"mode": "mock", "default_accent": "bac", "drama_speed": 1.1})
    assert settings["mode"] == "mock"
    assert settings["default_accent"] == "bac"
    assert abs(settings["drama_speed"] - 1.1) < 1e-6

    film = test_db.create_film("Phim Đêm Mưa", {"minutes": 1.0})
    shots = test_db.upsert_shots(
        film["id"],
        [
            {
                "idx": 0,
                "scene_num": 1,
                "camera": "slow push-in",
                "lines": [{"speaker": "Minh", "to": "Linh", "text": "Em nghe anh nói nhé."}],
                "sides": {"Minh": "left", "Linh": "right"},
                "is_hook": True,
            }
        ],
    )
    assert len(shots) == 1
    assert shots[0]["is_hook"] is True
    assert shots[0]["sides"] == {"Minh": "left", "Linh": "right"}

    async def _hub_check() -> None:
        local_hub = EventHub()
        sub = local_hub.subscribe()
        local_hub.log("Xin chào kiểm thử", level="info", step="test")
        ev = await asyncio.wait_for(sub.__anext__(), timeout=2.0)
        assert ev["type"] == "log"
        assert ev["payload"]["message"] == "Xin chào kiểm thử"
        await sub.aclose()

    asyncio.run(_hub_check())


def test_google_flow_controller_mock_mode_media_and_json(tmp_path: Path) -> None:
    test_db = DB(tmp_path / "mock_flow.db")
    test_db.set_settings({"mode": "mock"})
    local_hub = EventHub()
    ctrl = GoogleFlowController(db=test_db, hub=local_hub)

    async def _run() -> None:
        st = await ctrl.status()
        assert st["mode"] == "mock"

        bible = await ctrl.generate_json(
            "Ý tưởng trọng tâm: Bí mật tiệm đồng hồ cổ\nTổng số shot: 4\nSố cảnh (scenes): 2",
            schema_hint="film_bible",
        )
        assert isinstance(bible, dict)
        assert len(bible.get("characters", [])) >= 2
        assert len(bible.get("scenes", [])) == 2

        img_path = tmp_path / "out" / "frame_01.png"
        await ctrl.generate_image("Wide shot rain on window, left subject Minh", img_path, aspect_ratio="16:9")
        assert img_path.is_file() and img_path.stat().st_size > 1000

        clip_path = tmp_path / "out" / "clip_01.mp4"
        await ctrl.generate_clip(
            "Slow push-in, Minh speaks in warm Vietnamese voice",
            clip_path,
            aspect_ratio="16:9",
            first_frame=img_path,
            duration_sec=3,
        )
        assert clip_path.is_file() and clip_path.stat().st_size > 2000

        # Confirm valid video + audio streams via ffmpeg
        probe = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", str(clip_path)],
            capture_output=True,
            text=True,
        )
        assert "Video: h264" in probe.stderr
        assert "Audio: aac" in probe.stderr

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("bad_url", "bad_snapshot"),
    [
        ("https://accounts.google.com/v3/signin/identifier", ""),
        ("https://www.google.com/sorry/index", ""),
        (
            "https://labs.google/fx/tools/flow",
            'uid=1_0 RootWebArea "Security" \n uid=1_1 iframe "g-recaptcha" \n uid=1_2 StaticText "Verify you are human"',
        ),
        (
            "https://labs.google/fx/tools/flow",
            'uid=1_0 RootWebArea "Sign in - Google Accounts" \n uid=1_2 button "Choose an account"',
        ),
    ],
)
def test_google_flow_controller_halts_on_login_or_captcha_without_bypass(
    tmp_path: Path,
    bad_url: str,
    bad_snapshot: str,
) -> None:
    server_script = tmp_path / "fake_auth_mcp.py"
    server_script.write_text(FAKE_MCP_SERVER_CODE, encoding="utf-8")

    test_db = DB(tmp_path / "auth_guard.db")
    test_db.set_settings({"mode": "mcp"})
    local_hub = EventHub()

    async def _run() -> None:
        mcp = McpChromeDevToolsClient(
            command=[sys.executable, "-u", str(server_script), "line", bad_url, bad_snapshot],
            request_timeout=10.0,
        )
        ctrl = GoogleFlowController(db=test_db, hub=local_hub, mcp_client=mcp)
        try:
            with pytest.raises(FlowAuthRequiredError):
                await ctrl.inspect_flow_page()

            # Verify zero click / fill / bypass calls were sent to the browser
            eval_txt = await mcp.evaluate_script("() => 1")
            calls = json.loads(eval_txt)["calls"]
            tool_names_called = [c.get("tool") for c in calls if "tool" in c]
            assert "click" not in tool_names_called
            assert "fill" not in tool_names_called
            st = await ctrl.status()
            assert st["auth_required"] is True
        finally:
            await ctrl.close()

    asyncio.run(_run())


STRICT_V1_13_MCP_SERVER_CODE = r'''
import json
import sys

SCHEMAS = {
    "list_pages": {"type": "object", "properties": {}, "additionalProperties": False},
    "new_page": {
        "type": "object",
        "properties": {"url": {"type": "string"}, "background": {"type": "boolean"}, "timeout": {"type": "integer"}},
        "required": ["url"],
        "additionalProperties": False,
    },
    "select_page": {
        "type": "object",
        "properties": {"pageId": {"type": "number"}, "bringToFront": {"type": "boolean"}},
        "required": ["pageId"],
        "additionalProperties": False,
    },
    "navigate_page": {
        "type": "object",
        "properties": {"pageId": {"type": "number"}, "type": {"type": "string"}, "url": {"type": "string"}, "timeout": {"type": "integer"}},
        "required": ["pageId"],
        "additionalProperties": False,
    },
    "wait_for": {
        "type": "object",
        "properties": {"pageId": {"type": "number"}, "text": {"type": "array", "items": {"type": "string"}}, "timeout": {"type": "integer"}, "visible": {"type": "boolean"}},
        "required": ["pageId", "text"],
        "additionalProperties": False,
    },
    "take_snapshot": {
        "type": "object",
        "properties": {"pageId": {"type": "number"}, "verbose": {"type": "boolean"}, "filePath": {"type": "string"}},
        "required": ["pageId"],
        "additionalProperties": False,
    },
    "click": {
        "type": "object",
        "properties": {"pageId": {"type": "number"}, "uid": {"type": "string"}, "dblClick": {"type": "boolean"}},
        "required": ["pageId", "uid"],
        "additionalProperties": False,
    },
    "fill": {
        "type": "object",
        "properties": {"pageId": {"type": "number"}, "uid": {"type": "string"}, "value": {"type": "string"}},
        "required": ["pageId", "uid", "value"],
        "additionalProperties": False,
    },
    "upload_file": {
        "type": "object",
        "properties": {"pageId": {"type": "number"}, "uid": {"type": "string"}, "filePaths": {"type": "array", "items": {"type": "string"}}},
        "required": ["pageId", "uid", "filePaths"],
        "additionalProperties": False,
    },
    "evaluate_script": {
        "type": "object",
        "properties": {"pageId": {"type": "number"}, "function": {"type": "string"}, "args": {"type": "array"}},
        "required": ["pageId"],
        "additionalProperties": False,
    },
}

calls = []

def send(obj):
    sys.stdout.buffer.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()

def validate_args(tname, targs):
    sch = SCHEMAS.get(tname)
    if not sch:
        return f"Unknown tool {tname}"
    props = sch.get("properties", {})
    for req in sch.get("required", []):
        if req not in targs:
            return f"Missing required field {req} on {tname}"
    for k, v in targs.items():
        if k not in props:
            return f"Forbidden property {k} on {tname} (additionalProperties=false)"
        expected_type = props[k].get("type")
        if expected_type == "number" and not isinstance(v, (int, float)):
            return f"Field {k} must be number"
        if expected_type == "array" and not isinstance(v, list):
            return f"Field {k} must be array"
    return None

for raw_line in sys.stdin.buffer:
    line = raw_line.strip()
    if not line:
        continue
    msg = json.loads(line.decode("utf-8"))
    method = msg.get("method", "")
    req_id = msg.get("id")
    params = msg.get("params") or {}
    if req_id is None:
        continue
    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"protocolVersion": "2024-11-05", "serverInfo": {"name": "chrome_devtools", "version": "1.13.0"}, "capabilities": {"tools": {}}},
        })
    elif method == "tools/list":
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": [{"name": k, "inputSchema": v} for k, v in SCHEMAS.items()]},
        })
    elif method == "tools/call":
        tname = params.get("name")
        targs = params.get("arguments") or {}
        err = validate_args(tname, targs)
        if err:
            send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": err}})
            continue
        calls.append({"tool": tname, "args": targs})
        if tname == "list_pages":
            text = "## Pages\n1: https://labs.google/fx/tools/flow [selected]"
        elif tname == "take_snapshot":
            text = 'uid=1_0 RootWebArea "Flow" url="https://labs.google/fx/tools/flow"\n  uid=1_2 textbox "Generate a video"\n  uid=1_3 button "Generate"'
        elif tname == "evaluate_script":
            text = json.dumps({"calls": calls})
        else:
            text = f"ok:{tname}"
        send({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": text}]}})
'''


def test_mcp_client_v1_13_strict_pageid_filepaths_and_wait_array_schema(tmp_path: Path) -> None:
    server_script = tmp_path / "strict_v1_13_mcp.py"
    server_script.write_text(STRICT_V1_13_MCP_SERVER_CODE, encoding="utf-8")

    sample_upload = tmp_path / "ref_face.png"
    sample_upload.write_bytes(b"\x89PNG\r\n\x1a\n")

    async def _run() -> None:
        client = McpChromeDevToolsClient(
            command=[sys.executable, "-u", str(server_script)],
            request_timeout=10.0,
        )
        async with client:
            # Auto-resolves pageId=1 via list_pages on first page-scoped call
            snap_txt = await client.take_snapshot()
            assert "RootWebArea" in snap_txt

            await client.select_page(1)
            await client.fill("1_2", "Khu phố cổ Sài Gòn lúc chạng vạng")
            await client.upload_file("1_2", sample_upload)
            await client.click("1_3")
            await client.wait_for("Generate")
            eval_txt = await client.evaluate_script("() => document.title")

            recorded = json.loads(eval_txt)["calls"]
            by_tool = {c["tool"]: c["args"] for c in recorded}
            assert by_tool["take_snapshot"]["pageId"] == 1
            assert by_tool["select_page"]["pageId"] == 1
            assert by_tool["fill"]["pageId"] == 1
            assert by_tool["upload_file"]["pageId"] == 1
            assert isinstance(by_tool["upload_file"]["filePaths"], list)
            assert sample_upload.name in by_tool["upload_file"]["filePaths"][0]
            assert by_tool["click"]["pageId"] == 1
            assert by_tool["wait_for"]["pageId"] == 1
            assert by_tool["wait_for"]["text"] == ["Generate"]
            assert by_tool["evaluate_script"]["pageId"] == 1

    asyncio.run(_run())


def test_launch_debug_chrome_includes_anti_throttling_and_cache_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import studio.mcp_devtools as mcp_mod

    captured: dict[str, Any] = {}

    class _FakeProc:
        pid = 4242

    def _fake_popen(args: list[str], **kwargs: Any) -> _FakeProc:
        captured["args"] = list(args)
        captured["kwargs"] = dict(kwargs)
        return _FakeProc()

    monkeypatch.setattr(mcp_mod, "find_chrome_executable", lambda: "C:/FakeChrome/chrome.exe")
    monkeypatch.setattr(mcp_mod.subprocess, "Popen", _fake_popen)

    profile_dir = tmp_path / "chrome_prof"
    proc = mcp_mod.launch_debug_chrome(
        port=9333,
        profile_dir=profile_dir,
        visible=False,
        start_url="https://labs.google/fx/tools/flow",
    )
    assert proc.pid == 4242

    argv = captured["args"]
    assert argv[0] == "C:/FakeChrome/chrome.exe"
    assert "--remote-debugging-port=9333" in argv
    assert "--disable-background-timer-throttling" in argv
    assert "--disable-backgrounding-occluded-windows" in argv
    assert "--disable-renderer-backgrounding" in argv
    assert "--disable-blink-features=AutomationControlled" in argv
    assert "--hide-crash-restore-bubble" in argv
    assert "--disk-cache-size=268435456" in argv
    assert "--media-cache-size=134217728" in argv
    assert "--headless=new" in argv
    assert "https://labs.google/fx/tools/flow" in argv

    prefs = json.loads((profile_dir / "Default" / "Preferences").read_text(encoding="utf-8"))
    assert prefs["profile"]["exit_type"] == "Normal"
    assert prefs["profile"]["exited_cleanly"] is True


@pytest.mark.parametrize(
    ("scenario", "use_clip", "expected_fragment"),
    [
        ("dom_policy_toast", True, "violates content policy"),
        ("snapshot_quota_alert", False, "Daily quota exceeded"),
    ],
)
def test_google_flow_controller_fails_fast_on_policy_or_quota_alert(
    tmp_path: Path,
    scenario: str,
    use_clip: bool,
    expected_fragment: str,
) -> None:
    import time
    from studio.google_flow import FlowControllerError, GoogleFlowController

    class _FakeAlertMcpClient:
        def __init__(self) -> None:
            self.is_connected = True
            self.generated_clicked = False

        async def connect(self) -> dict[str, Any]:
            self.is_connected = True
            return {"serverInfo": {"name": "fake"}, "tools": []}

        async def close(self) -> None:
            self.is_connected = False

        async def list_pages(self) -> str:
            return json.dumps(
                [{"pageId": 1, "url": "https://labs.google/fx/tools/flow", "selected": True}]
            )

        async def select_page(self, page_id: int) -> None:
            return None

        async def new_page(self, url: str) -> None:
            return None

        async def take_snapshot(self) -> str:
            base = (
                'uid=1_0 RootWebArea "Flow - Google Labs"\n'
                ' uid=1_10 textbox "Prompt"\n'
                ' uid=1_20 button "Generate"\n'
            )
            if self.generated_clicked and scenario == "snapshot_quota_alert":
                return base + ' uid=1_99 alert "Daily quota exceeded - limit reached"\n'
            return base

        async def click(self, uid: str) -> None:
            if uid == "1_20":
                self.generated_clicked = True

        async def fill(self, uid: str, value: str) -> None:
            return None

        async def upload_file(self, uid: str, file_path: str) -> None:
            return None

        async def wait_for(self, text: str, timeout_ms: int = 10000) -> None:
            return None

        async def evaluate_script(self, function: str) -> str:
            if (
                self.generated_clicked
                and scenario == "dom_policy_toast"
                and "role=\"alert\"" in function
            ):
                return json.dumps(["Unable to generate: violates content policy."])
            if "role=\"alert\"" in function or "querySelectorAll" in function:
                return "[]"
            return "0"

    test_db = DB(tmp_path / f"flow_fail_fast_{scenario}.db")
    test_db.set_settings({"mode": "mcp"})
    local_hub = EventHub()
    ctrl = GoogleFlowController(db=test_db, hub=local_hub, mcp_client=_FakeAlertMcpClient())  # type: ignore[arg-type]

    async def _run() -> None:
        t0 = time.monotonic()
        try:
            with pytest.raises(FlowControllerError) as exc_info:
                if use_clip:
                    await ctrl.generate_clip(
                        "Cinematic rain shot",
                        tmp_path / "blocked.mp4",
                        aspect_ratio="16:9",
                        duration_sec=8,
                    )
                else:
                    await ctrl.generate_image(
                        "Hero portrait",
                        tmp_path / "blocked.png",
                        aspect_ratio="16:9",
                    )
        finally:
            await ctrl.close()
        elapsed = time.monotonic() - t0
        assert elapsed < 10.0, f"Expected fail-fast <10s, took {elapsed:.2f}s"
        assert expected_fragment.lower() in str(exc_info.value).lower()

    asyncio.run(_run())
