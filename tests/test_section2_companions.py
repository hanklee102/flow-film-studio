"""Unit and integration tests for Sprint 3 Companion Engines: studio.asr, studio.upscale, studio.wikiref, studio.globe & Server REST routes."""

from __future__ import annotations

import math
import re
import subprocess
import wave
from pathlib import Path

import numpy as np
from PIL import Image
import pytest
from starlette.testclient import TestClient

from studio import asr, config as cfg, globe, upscale, wikiref
from studio.db import DB
from studio.postprod import find_ffmpeg
from studio.server import create_app


def _write_speech_burst_wav(path: Path, sr: int = 16000) -> Path:
    """Create a 3.0s WAV file with two distinct voice-like bursts separated by silence."""
    total_n = int(3.0 * sr)
    t = np.arange(total_n, dtype=np.float32) / float(sr)
    sig = np.zeros(total_n, dtype=np.float32)

    # Burst 1: 0.3s .. 1.2s
    m1 = (t >= 0.3) & (t <= 1.2)
    sig[m1] = 0.45 * np.sin(2.0 * math.pi * 180.0 * t[m1]) + 0.2 * np.sin(2.0 * math.pi * 360.0 * t[m1])

    # Burst 2: 1.8s .. 2.7s
    m2 = (t >= 1.8) & (t <= 2.7)
    sig[m2] = 0.45 * np.sin(2.0 * math.pi * 210.0 * t[m2]) + 0.2 * np.sin(2.0 * math.pi * 420.0 * t[m2])

    pcm16 = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return path


def _make_small_mp4(path: Path, duration_sec: float = 1.5) -> Path:
    ff = find_ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ff,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=320x180:rate=24:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=330:sample_rate=44100:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return path


# ---------------------------------------------------------------------------
# 1. studio/asr.py Tests
# ---------------------------------------------------------------------------


def test_asr_status_vad_fallback_and_cue_alignment(tmp_path: Path) -> None:
    st = asr.status()
    assert isinstance(st, dict)
    assert "sherpa_onnx_installed" in st
    assert "vad_ready" in st
    assert "zipformer" in asr.MODELS
    assert "whisper-tiny" in asr.MODELS
    assert "vad" in asr.MODELS

    wav_file = _write_speech_burst_wav(tmp_path / "bursts.wav")
    pcm, sr = asr.load_audio(wav_file)
    assert sr == 16000
    assert len(pcm) >= 40000

    segs = asr.vad_segments(pcm, max_speech=4.0, min_silence=0.25)
    assert len(segs) >= 2
    assert segs[0]["start"] < segs[0]["end"]

    tr = asr.transcribe(wav_file, lang="vi", model="auto")
    assert tr["duration"] >= 2.8
    assert isinstance(tr["segments"], list) and len(tr["segments"]) >= 2

    script = "Chào mừng quý vị đến với cố đô Huế. Nơi lưu giữ di sản ngàn năm."
    aligned = asr.apply_script(tr["segments"], script, lang="vi")
    assert len(aligned) == len(tr["segments"])
    assert any("Huế" in s["text"] for s in aligned)

    cues = asr.make_cues(aligned, max_sec=6.0, min_sec=1.5, lang="vi")
    assert len(cues) >= 2
    assert all((c["end"] - c["start"]) >= 1.49 for c in cues)

    text_cues = asr.cues_from_text_only(script, duration=8.0, lang="vi")
    assert len(text_cues) >= 2
    assert text_cues[-1]["end"] <= 8.0


# ---------------------------------------------------------------------------
# 2. studio/upscale.py Tests
# ---------------------------------------------------------------------------


def test_upscale_size_for_status_and_lanczos_fallback(tmp_path: Path) -> None:
    assert upscale.size_for("16:9", "1080p") == (1920, 1080)
    assert upscale.size_for("9:16", "1080p") == (1080, 1920)
    assert upscale.size_for("16:9", "1440p") == (2560, 1440)
    assert upscale.size_for((16, 9), "4k") == (3840, 2160)

    st = upscale.status()
    assert st["model_name"] == "realesr-animevideov3"
    assert "gpu_available" in st
    assert "ready" in st
    assert isinstance(upscale.check_gpu(), bool)

    src_mp4 = _make_small_mp4(tmp_path / "lowres.mp4", duration_sec=1.2)
    out_mp4 = tmp_path / "upscaled_640x360.mp4"
    res_path = upscale.upscale_segment(src_mp4, start=0.0, dur=1.0, W=640, H=360, blend=0.7, out_path=out_mp4)
    assert res_path.is_file() and res_path.stat().st_size > 2000

    ff = find_ffmpeg()
    probe = subprocess.run([ff, "-hide_banner", "-i", str(res_path)], capture_output=True, text=True)
    assert "640x360" in probe.stderr


# ---------------------------------------------------------------------------
# 3. studio/wikiref.py Tests
# ---------------------------------------------------------------------------


def test_wikiref_bad_title_filter_variants_colorfulness_download_and_credit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. BAD_TITLE_RE filters non-photographic titles
    for bad in ("File:Locator map of Vietnam.svg", "Coat of arms of Hue.png", "Official logo banner.jpg", "Chart diagram.png"):
        assert wikiref.BAD_TITLE_RE.search(bad) is not None
    assert wikiref.BAD_TITLE_RE.search("File:Sunrise over Ha Long Bay limestone karsts.jpg") is None

    # 2. Search variants with Vietnamese diacritic normalization
    vars_list = wikiref.variants("Chùa Cầu", dest="Hội An", search="Chùa Cầu Hội An cổ kính")
    assert "Chùa Cầu Hội An cổ kính" in vars_list
    assert "Chùa Cầu Hội An" in vars_list
    assert any("Chua Cau" in v for v in vars_list)

    # 3. Colorfulness metric & credit formatting
    sample_img = Image.new("RGB", (64, 64), color=(20, 180, 130))
    assert wikiref.colorfulness(sample_img) > 0.0

    attr = wikiref.credit(
        {
            "title": "File:Hoi An Ancient Town Lanterns.jpg",
            "author": "Nguyen Van A",
            "license": "CC-BY-SA 4.0",
        }
    )
    assert attr == "Hoi An Ancient Town Lanterns — Nguyen Van A, CC-BY-SA 4.0"

    # 4. Offline deterministic search & photo download
    def _fail_urlopen(*_a, **_kw):
        raise OSError("offline test mode")

    monkeypatch.setattr("urllib.request.urlopen", _fail_urlopen)

    items = wikiref.search_any(["Hội An", "Hoi An"], limit=4, enough=2)
    assert len(items) >= 2
    assert all(it["w"] >= 900 and it["h"] >= 500 for it in items)

    thumb_p = wikiref.fetch_thumb(items[0]["thumb"], tmp_path / "thumb.jpg")
    assert thumb_p.is_file() and thumb_p.stat().st_size > 1000

    dl_p = wikiref.download(items[0]["url"], tmp_path / "downloads")
    assert dl_p.is_file() and dl_p.stat().st_size > 1000


# ---------------------------------------------------------------------------
# 4. studio/globe.py Tests
# ---------------------------------------------------------------------------


def test_globe_dms_slerp_natural_earth_and_3d_render(tmp_path: Path) -> None:
    dms_str = globe._dms(21.0285, 105.8542)
    assert "21°01'" in dms_str and "N" in dms_str and "105°51'" in dms_str and "E" in dms_str

    p0 = np.array([1.0, 0.0, 0.0])
    p1 = np.array([0.0, 1.0, 0.0])
    mid = globe._slerp(p0, p1, 0.5)
    assert abs(float(np.linalg.norm(mid)) - 1.0) < 1e-6
    assert abs(float(mid[0]) - float(mid[1])) < 1e-6

    countries_data, all_land_rings = globe._load_topojson()
    if countries_data:
        vn_rings = globe._resolve_country_rings(["Việt Nam"], countries_data)
        assert len(vn_rings) >= 1

    png_out = globe.render_globe_png(
        tmp_path / "globe_preview.png",
        lat=21.0285,
        lon=105.8542,
        countries=["Việt Nam"],
        label="HÀ NỘI",
        W=640,
        H=360,
    )
    assert png_out.is_file() and png_out.stat().st_size > 2000

    mp4_out = globe.render_globe(
        tmp_path / "globe_orbit.mp4",
        lat=21.0285,
        lon=105.8542,
        countries=["Việt Nam"],
        label="HÀ NỘI",
        W=640,
        H=360,
        fps=12,
        duration=1.2,
    )
    assert mp4_out.is_file() and mp4_out.stat().st_size > 3000
    ff = find_ffmpeg()
    probe = subprocess.run([ff, "-hide_banner", "-i", str(mp4_out)], capture_output=True, text=True)
    assert "Video: h264" in probe.stderr
    assert "Audio: aac" in probe.stderr


# ---------------------------------------------------------------------------
# 5. Server Companion REST Endpoints Tests
# ---------------------------------------------------------------------------


def test_server_companion_routes_asr_upscale_and_wikiref(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = (tmp_path / "data").resolve()
    out_dir = (tmp_path / "output").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(upscale, "OUTPUT_DIR", out_dir)

    db = DB(data_dir / "companions_server.db")
    db.set_settings({"mode": "mock"})
    app = create_app(db=db)

    wav_file = _write_speech_burst_wav(out_dir / "sample_speech.wav")
    clip_file = _make_small_mp4(out_dir / "sample_clip.mp4", duration_sec=1.0)

    with TestClient(app) as client:
        r_asr_st = client.get("/api/asr/status")
        assert r_asr_st.status_code == 200 and r_asr_st.json()["ok"] is True

        r_asr_tr = client.post("/api/asr/transcribe", json={"path": str(wav_file), "lang": "vi"})
        assert r_asr_tr.status_code == 200 and r_asr_tr.json()["ok"] is True
        assert len(r_asr_tr.json()["segments"]) >= 2

        r_up_st = client.get("/api/upscale/status")
        assert r_up_st.status_code == 200 and r_up_st.json()["ok"] is True

        r_up_run = client.post(
            "/api/upscale/run",
            json={"src": str(clip_file), "start": 0.0, "dur": 1.0, "W": 640, "H": 360, "blend": 0.7},
        )
        assert r_up_run.status_code == 200 and r_up_run.json()["ok"] is True
        out_file = Path(r_up_run.json().get("output") or r_up_run.json().get("out_path"))
        assert out_file.is_file()

        r_wiki = client.get("/api/wikiref/search", params={"query": "Hội An", "limit": 3})
        assert r_wiki.status_code == 200 and r_wiki.json()["ok"] is True
        assert len(r_wiki.json()["items"]) >= 1
