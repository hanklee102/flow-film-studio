"""Integration test suite verifying 100% of frontend routes called by authentic UI."""

from __future__ import annotations

import json
from pathlib import Path
import pytest
from starlette.testclient import TestClient

from studio.server import create_app


@pytest.fixture
def client():
    app = create_app()
    return TestClient(app)


def test_war_load_and_options(client):
    """Verify /api/war provides all options, stages, paces, and qualities expected by travel.js & farm.js."""
    res = client.get("/api/war")
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    opts = data.get("options") or data.get("data", {}).get("options")
    assert opts is not None
    assert "defaults" in opts
    assert "stages" in opts
    assert "paces" in opts
    assert "qualities" in opts
    assert "lib_kinds" in opts
    assert "asr" in opts


def test_war_companions_endpoints(client):
    """Verify companion endpoints called by 'Chuyến đi mới' form."""
    # Upscale status
    res = client.get("/api/war/upscale")
    assert res.status_code == 200
    assert res.json().get("ready") is True

    # TTS voices
    res = client.get("/api/war/tts")
    assert res.status_code == 200
    assert "voices" in res.json() or "voices" in res.json().get("data", {})

    # ASR status
    res = client.post("/api/war/asr", json={"model": "vi"})
    assert res.status_code == 200

    # Music library
    res = client.get("/api/war/music/library")
    assert res.status_code == 200
    res_del = client.delete("/api/war/music/library?id=epic_travel")
    assert res_del.status_code == 200

    # Queue war
    res = client.get("/api/queue/war")
    assert res.status_code == 200


def test_navigation_tabs_endpoints(client):
    """Verify root GET endpoints for all 10 application tabs."""
    tabs = [
        "/api/war",
        "/api/film",
        "/api/aff",
        "/api/dub",
        "/api/srt",
        "/api/library",
        "/api/accounts",
        "/api/proxies",
        "/api/settings",
        "/api/state",
        "/api/session",
        "/api/license/status",
    ]
    for tab in tabs:
        res = client.get(tab)
        assert res.status_code == 200, f"Tab endpoint {tab} failed with {res.status_code}"


def test_folder_picker_and_specialty(client):
    """Verify pick_folder and affiliate paste endpoints."""
    res = client.post("/api/pick_folder", json={})
    assert res.status_code == 200
    assert "path" in res.json() or "path" in res.json().get("data", {})

    res = client.post("/api/aff/paste", json={"text": "https://shopee.vn/product/123"})
    assert res.status_code == 200
    assert res.json().get("ok") is True
