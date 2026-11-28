"""Single Film A-Z Studio Pipeline Service (5 Resumable Stages + Cooperative Cancellation)."""

from __future__ import annotations

import asyncio
import copy
import inspect
import io
import json
from pathlib import Path
import re
import shutil
import threading
from typing import Any

from PIL import Image, ImageOps

from . import config as _cfg
from .config import BASE_DIR, DATA_DIR, OUTPUT_DIR

_ORIG_OUTPUT_DIR = OUTPUT_DIR


def _active_output_dir() -> Path:
    return OUTPUT_DIR if OUTPUT_DIR != _ORIG_OUTPUT_DIR else _cfg.OUTPUT_DIR
from .db import DB, slugify
from .dramaturgy import (
    address_lint,
    assign_cameras,
    build_director_review_prompt,
    build_film_plan_prompt,
    build_flow_frame_prompt,
    build_flow_veo_clip_prompt,
    build_missing_shots_prompt,
    build_policy_safe_rewrite_prompt,
    build_ref_prompt,
    build_scene_shots_prompt,
    cast_voices,
    clean_address_table,
    detect_scene_lighting_variants,
    normalize_accent,
    normalize_film_bible,
    normalize_scene_shots,
    pick_cold_open_shot,
    sanitize_shot_for_policy,
    scene_sides,
    slugify_vi,
    story_budget,
    story_lint,
)
from .dependency_graph import compute_file_sha256, register_artifact
from .events import EventHub
from .film_v4_mixin import FilmV4CinematographyMixin
from .generation_engine import MODEL_CAPABILITIES, GenerationJobRunner, validate_clip_metadata, validate_model_capability
from .google_flow import GoogleFlowController
from .master_validator import STAGE10_CHECK_NAMES, validate_final_master
from .multimodal_qc import (
    QCDecisionEngine,
    QCMasterGateError,
    can_include_in_master,
    filter_clips_for_master,
    grant_qc_override,
)
from .postprod import (
    LOUDNESS_PRESETS,
    assemble_film_mp4,
    compose_bgm_wav,
    export_srt,
    make_hook,
    resolve_loudness_settings,
)
from .preprod_engine import (
    CharacterWorldManager,
    ImageHealthError,
    ReferenceFrameRegistry,
    StoryboardPlanner,
    evaluate_storyboard_qc,
    probe_image_health,
)
from .state_machine import (
    STAGE_ORDER,
    STAGE_SPECS,
    compute_film_progress_from_stages,
    get_pipeline_mode_config,
    normalize_stage_name,
    normalize_status,
)
from .story_engine import (
    ConceptNotLockedError,
    approve_breakdown,
    approve_story_qc,
    breakdown_script,
    design_concept,
    develop_script,
    edit_concept,
    evaluate_story_qc,
    is_concept_locked,
    lock_concept,
    require_concept_locked,
)

try:
    from .speech_qc import evaluate_clip_speech_qc
except ImportError:  # pragma: no cover - populated when speech_qc lands
    evaluate_clip_speech_qc = None  # type: ignore[assignment]

try:
    from .visual_qc import evaluate_clip_motion_qc
except ImportError:  # pragma: no cover
    evaluate_clip_motion_qc = None  # type: ignore[assignment]


class _DualDict(dict):
    """Dict result usable both synchronously and with `await` in ASGI routes."""

    def __await__(self):
        async def _wrap() -> dict[str, Any]:
            return dict(self)

        return _wrap().__await__()


class _DualList(list):
    """List result usable both synchronously and with `await` in ASGI routes."""

    def __await__(self):
        async def _wrap() -> list[Any]:
            return list(self)

        return _wrap().__await__()


class PipelineStoppedError(Exception):
    """Raised internally when cooperative cancellation is triggered."""


PIPELINE_STEPS: tuple[str, ...] = ("script", "refs", "frames", "clips", "render")


def _parse_dialogue_text(raw_text: str, default_chars: list[str] | None = None) -> list[dict[str, str]]:
    """Parse multiline 'Speaker: lời thoại' text into structured line dicts."""
    lines: list[dict[str, str]] = []
    chars = list(default_chars or [])
    for idx, raw_ln in enumerate(str(raw_text or "").splitlines()):
        s = raw_ln.strip()
        if not s:
            continue
        speaker = ""
        text = s
        if ":" in s:
            head, tail = s.split(":", 1)
            if 1 <= len(head.strip()) <= 32 and tail.strip():
                speaker = head.strip()
                text = tail.strip()
        if not speaker and chars:
            speaker = chars[idx % len(chars)]
        listener = ""
        for ch in chars:
            if ch.strip().lower() != speaker.strip().lower():
                listener = ch
                break
        lines.append({"speaker": speaker, "to": listener, "text": text})
    return lines


class FilmStudioService(FilmV4CinematographyMixin):
    """Orchestrates Single Film (and Individual Episode) 5-stage AI production."""

    def __init__(
        self,
        db: DB,
        flow: Any = None,
        hub: EventHub | None = None,
        muse: Any = None,
    ) -> None:
        self.db = db
        self.flow = flow
        self.muse = muse
        self.hub = hub or (getattr(flow, "hub", None) if flow else None)
        self._lock = threading.RLock()
        self._tasks: dict[int, asyncio.Task[Any]] = {}
        self._threads: dict[int, threading.Thread] = {}
        self._stop_flags: dict[int, threading.Event] = {}

    async def _open_muse(self, account_id: int | None = None) -> Any:
        """Acquire active MusePage from muse controller or account browser."""
        if self.muse is not None:
            if hasattr(self.muse, "open_page"):
                return await self.muse.open_page(account_id)
            if hasattr(self.muse, "get_page"):
                return await self.muse.get_page(account_id)
            return self.muse
        if hasattr(self.flow, "open_muse"):
            return await self.flow.open_muse(account_id)
        try:
            from .muse import MusePage
            from .browser import AccountBrowser
            cfg = self.db.get_settings() if hasattr(self.db, "get_settings") else {}
            mode = cfg.get("mode", "mock")
            if mode == "mock":
                return MusePage(mock_mode=True, hub=self.hub)
            browser = AccountBrowser(account_id=account_id or 1)
            await browser.start()
            page = await browser.get_or_create_page()
            muse_page = MusePage(browser=browser, page=page, hub=self.hub, mock_mode=False)
            await muse_page.open()
            return muse_page
        except Exception:
            try:
                from .muse import MusePage
                return MusePage(mock_mode=True, hub=self.hub)
            except Exception:
                return None

    async def _ask(self, prompt: str, system: str = "") -> str:
        """Query Meta Muse via Playwright or fallback LLM, returning raw text reply."""
        page = await self._open_muse()
        if page is not None:
            if hasattr(page, "ask"):
                return await page.ask(prompt)
            if hasattr(page, "send") and hasattr(page, "wait_text_reply"):
                await page.send(prompt)
                return await page.wait_text_reply()
        if hasattr(self.flow, "ask"):
            return await self.flow.ask(prompt)
        if hasattr(self.flow, "generate_json"):
            import json
            res = await self.flow.generate_json(prompt)
            return json.dumps(res, ensure_ascii=False) if isinstance(res, (dict, list)) else str(res)
        return ""

    async def _ask_json(self, prompt: str, schema_hint: str = "") -> dict[str, Any]:
        """Query Meta Muse via Playwright or fallback LLM, returning parsed JSON."""
        page = await self._open_muse()
        if page is not None and hasattr(page, "ask_json"):
            return await page.ask_json(prompt, schema_hint=schema_hint)
        if hasattr(self.flow, "generate_json"):
            return await self.flow.generate_json(prompt, schema_hint=schema_hint)
        raw = await self._ask(prompt)
        import json, re
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                pass
        return {}

    async def _generate_image(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str = "16:9",
        ref_images: list[Path] | None = None,
    ) -> Path:
        """Generate static reference frame / concept image via Muse or Flow."""
        page = await self._open_muse()
        if page is not None and hasattr(page, "generate_image"):
            return await page.generate_image(prompt, out_path, aspect_ratio=aspect_ratio, ref_images=ref_images)
        if hasattr(self.flow, "generate_image"):
            return await self.flow.generate_image(prompt, out_path, aspect_ratio=aspect_ratio, ref_images=ref_images)
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (1280, 720), color=(20, 24, 30))
        draw = ImageDraw.Draw(img)
        draw.text((40, 40), f"Muse Reference: {prompt[:80]}", fill=(200, 220, 240))
        img.save(out_path)
        return out_path

    async def _generate_clip(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str = "16:9",
        first_frame: Path | None = None,
        ref_images: list[Path] | None = None,
        duration_sec: int = 5,
    ) -> Path:
        """Generate video clip with spoken dialogue / lip-sync via Muse or Flow."""
        page = await self._open_muse()
        if page is not None and hasattr(page, "generate_clip"):
            return await page.generate_clip(
                prompt,
                out_path,
                aspect_ratio=aspect_ratio,
                first_frame=first_frame,
                ref_images=ref_images,
                duration_sec=duration_sec,
            )
        if hasattr(self.flow, "generate_clip"):
            return await self.flow.generate_clip(
                prompt=prompt,
                out_path=out_path,
                aspect_ratio=aspect_ratio,
                first_frame=first_frame,
                ref_images=ref_images,
                duration_sec=duration_sec,
            )
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        from .postprod import find_ffmpeg
        ffmpeg = find_ffmpeg()
        import subprocess
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", f"color=c=0x1a2b3c:s=1280x720:d={duration_sec}:r=24", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(out_path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
        )
        return out_path

    # ------------------------------------------------------------------
    # State & CRUD Helpers
    # ------------------------------------------------------------------

    def is_running(self, film_id: int) -> bool:
        fid = int(film_id)
        with self._lock:
            task = self._tasks.get(fid)
            if task is not None and not task.done():
                return True
            th = self._threads.get(fid)
            if th is not None and th.is_alive():
                return True
        return False

    @staticmethod
    def _parse_bool(val: Any, default: bool = False) -> bool:
        if val is None:
            return default
        if isinstance(val, str):
            return val.strip().lower() not in ("false", "0", "off", "no", "")
        return bool(val)

    def _require_film(self, film_id: int) -> dict[str, Any]:
        film = self.db.get_film(int(film_id))
        if film is None:
            raise PipelineStoppedError(f"Dự án phim #{film_id} đã bị xóa hoặc không tồn tại.")
        return film

    def _normalize_film_settings(
        self,
        raw_settings: dict[str, Any] | None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        global_cfg = self.db.get_settings()
        src = dict(raw_settings or {})
        if extra:
            src.update({k: v for k, v in extra.items() if v is not None})

        style = str(
            src.get("visual_style")
            or src.get("style")
            or "Cinematic realistic Vietnamese drama, 35mm film lens"
        ).strip()
        accent_vi = normalize_accent(src.get("accent") or global_cfg.get("default_accent") or "nam")
        accent_code = {"Bắc": "bac", "Trung": "trung", "Nam": "nam"}[accent_vi]
        minutes = float(src.get("minutes") or src.get("episode_minutes") or 1.0)
        ratio = str(src.get("aspect_ratio") or global_cfg.get("default_ratio") or "16:9").strip()
        res_raw = str(src.get("resolution") or global_cfg.get("resolution") or "720p").strip().lower()
        resolution = "1080p" if res_raw == "1080p" else "720p"
        drama_speed = float(src.get("drama_speed") if src.get("drama_speed") is not None else global_cfg.get("drama_speed", 1.05))
        cold_open_raw = src.get("cold_open") if "cold_open" in src else src.get("make_hook")
        cold_open = self._parse_bool(cold_open_raw if cold_open_raw is not None else global_cfg.get("cold_open", True), True)
        burn_subtitles = self._parse_bool(
            src.get("burn_subtitles") if "burn_subtitles" in src else global_cfg.get("burn_subtitles", True),
            True,
        )
        tight_cut = self._parse_bool(
            src.get("tight_cut") if "tight_cut" in src else global_cfg.get("tight_cut", False),
            False,
        )
        speech_qc_enabled = self._parse_bool(
            src.get("speech_qc_enabled") if "speech_qc_enabled" in src else global_cfg.get("speech_qc_enabled", True),
            True,
        )
        raw_takes = src.get("max_clip_takes") if src.get("max_clip_takes") is not None else global_cfg.get("max_clip_takes")
        max_clip_takes = max(1, min(4, int(3 if raw_takes in (None, "") else raw_takes)))
        qc_asr_mode = str(src.get("qc_asr_mode") or global_cfg.get("qc_asr_mode") or "acoustic").strip().lower()
        if qc_asr_mode not in ("acoustic", "faster_whisper"):
            qc_asr_mode = "acoustic"
        raw_workers = src.get("parallel_workers") if src.get("parallel_workers") is not None else global_cfg.get("parallel_workers")
        parallel_workers = max(1, min(4, int(2 if raw_workers in (None, "") else raw_workers)))
        custom_bgm_path = str(src.get("custom_bgm_path") or "").strip()

        raw_pipeline_mode = str(src.get("pipeline_mode") or "short_film").strip().lower()
        pipeline_mode = get_pipeline_mode_config(raw_pipeline_mode, strict=False).mode
        pipeline_version = str(src.get("pipeline_version") or "legacy").strip().lower()
        if pipeline_version not in ("legacy", "v3"):
            pipeline_version = "legacy"
        video_model = str(src.get("video_model") or global_cfg.get("video_model") or "omni_1_2_flash").strip()
        image_model = str(src.get("image_model") or global_cfg.get("image_model") or "imagen_3").strip()
        include_title_card = self._parse_bool(
            src.get("include_title_card") if "include_title_card" in src else global_cfg.get("include_title_card", True),
            True,
        )
        include_narrative_cards = self._parse_bool(
            src.get("include_narrative_cards")
            if "include_narrative_cards" in src
            else global_cfg.get("include_narrative_cards", False),
            False,
        )
        loudness_platform = str(
            src.get("loudness_platform") or global_cfg.get("loudness_platform") or "youtube"
        ).strip().lower()
        if loudness_platform not in LOUDNESS_PRESETS:
            loudness_platform = "youtube"
        raw_lufs = src.get("loudness_target_lufs")
        if raw_lufs in (None, ""):
            raw_lufs = global_cfg.get("loudness_target_lufs")
        loudness_target_lufs = float(raw_lufs) if raw_lufs not in (None, "") else None
        raw_cine_style = str(
            src.get("cinematography_style") or global_cfg.get("cinematography_style") or "prestige_drama"
        ).strip().lower()
        if raw_cine_style not in ("prestige_drama", "thriller_tension", "intimate_indie", "epic_cinematic"):
            raw_cine_style = "prestige_drama"
        cine_provider = str(
            src.get("cinematography_provider") or global_cfg.get("cinematography_provider") or "muse_video_default"
        ).strip()
        allow_exp_cam = self._parse_bool(
            src.get("allow_experimental_camera")
            if "allow_experimental_camera" in src
            else global_cfg.get("allow_experimental_camera", False),
            False,
        )

        out = dict(src)
        out.update(
            {
                "idea": str(src.get("idea") or src.get("prompt") or "").strip(),
                "minutes": max(0.25, minutes),
                "shot_sec": int(src.get("shot_sec") or 8),
                "aspect_ratio": ratio if ratio in ("16:9", "9:16", "1:1") else "16:9",
                "resolution": resolution,
                "visual_style": style,
                "style": style,
                "accent": accent_code,
                "bgm_mood": str(src.get("bgm_mood") or "warm").strip().lower(),
                "music_mode": str(src.get("music_mode") or global_cfg.get("music_mode") or "procedural").strip().lower(),
                "custom_bgm_path": custom_bgm_path,
                "drama_speed": max(0.8, min(1.3, drama_speed)),
                "cold_open": cold_open,
                "make_hook": cold_open,
                "burn_subtitles": burn_subtitles,
                "tight_cut": tight_cut,
                "speech_qc_enabled": speech_qc_enabled,
                "max_clip_takes": max_clip_takes,
                "qc_asr_mode": qc_asr_mode,
                "parallel_workers": parallel_workers,
                "pipeline_mode": pipeline_mode,
                "pipeline_version": pipeline_version,
                "video_model": video_model,
                "image_model": image_model,
                "include_title_card": include_title_card,
                "include_narrative_cards": include_narrative_cards,
                "loudness_platform": loudness_platform,
                "loudness_target_lufs": loudness_target_lufs,
                "cinematography_style": raw_cine_style,
                "cinematography_provider": cine_provider,
                "allow_experimental_camera": allow_exp_cam,
            }
        )
        return out

    def _film_dir(self, film: dict[str, Any]) -> Path:
        raw_dir = str(film.get("output_dir") or "").strip()
        if raw_dir:
            p = Path(raw_dir)
            p.mkdir(parents=True, exist_ok=True)
            return p
        slug = str(film.get("slug") or slugify(film.get("name", "phim"), fallback="phim"))
        p = _active_output_dir() / f"{int(film['id']):03d}_{slug}"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _enrich_film(self, film: dict[str, Any], include_shots: bool = True) -> dict[str, Any]:
        fid = int(film["id"])
        out = copy.deepcopy(film)
        settings = out.get("settings") if isinstance(out.get("settings"), dict) else {}
        bible = out.get("bible") if isinstance(out.get("bible"), dict) else {}
        shots = self.db.get_shots(fid) if include_shots else []

        for pos, sh in enumerate(shots):
            sh.setdefault("shot_num", int(sh.get("shot_num") or (int(sh.get("idx", pos)) + 1)))
            sh.setdefault("veo_prompt", sh.get("clip_prompt") or "")
            sh.setdefault("clip_prompt", sh.get("veo_prompt") or "")
            sh.setdefault("location_name", sh.get("location") or "")
            sh.setdefault(
                "dialogue_text",
                " / ".join(f"{ln.get('speaker', '')}: {ln.get('text', '')}" for ln in (sh.get("lines") or []) if isinstance(ln, dict) and ln.get("text")),
            )

        out["idea"] = str(out.get("idea") or settings.get("idea") or bible.get("logline") or "")
        out["is_running"] = self.is_running(fid)
        out["shot_count"] = len(shots) if include_shots else int(out.get("shot_count") or len(self.db.get_shots(fid)))
        if include_shots:
            out["shots"] = shots
        out["address_table"] = bible.get("address_table") or []
        out["props"] = bible.get("props") or []
        out["locations"] = bible.get("locations") or []
        out["budget"] = bible.get("budget") or story_budget(float(settings.get("minutes") or 1.0))

        vpath = str(out.get("final_video_path") or "")
        spath = str(out.get("srt_path") or "")
        out["has_video"] = bool(vpath and Path(vpath).is_file())
        out["has_srt"] = bool(spath and Path(spath).is_file())
        dec_path = self._film_dir(film) / "release_decision.json"
        if dec_path.is_file():
            try:
                rel_dec = json.loads(dec_path.read_text(encoding="utf-8"))
                out["release_status"] = rel_dec.get("release_status") or "UNVALIDATED"
                out["release_approved"] = bool(rel_dec.get("approved"))
                out["release_blocking_reasons"] = list(rel_dec.get("blocking_reasons") or [])
            except Exception:
                out["release_status"] = "UNVALIDATED"
                out["release_approved"] = False
                out["release_blocking_reasons"] = []
        else:
            st_low = str(out.get("status") or "idle").lower()
            out["release_status"] = "BLOCKED" if st_low in ("error", "failed", "blocked") else "UNVALIDATED"
            out["release_approved"] = False
            out["release_blocking_reasons"] = [str(out.get("error"))] if out.get("error") else []
        return out

    def create(
        self,
        data_or_name: dict[str, Any] | str = "",
        settings: dict[str, Any] | None = None,
        *,
        series_id: int | None = None,
        episode_num: int | None = None,
        output_dir: Path | str | None = None,
        **extra: Any,
    ) -> _DualDict:
        """Create a new Single Film (or Series Episode Film) project."""
        if isinstance(data_or_name, dict):
            payload = dict(data_or_name)
            if extra:
                payload.update(extra)
            name = str(payload.get("name") or payload.get("title") or "").strip()
            nested_settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
            merged_in = {**payload, **nested_settings, **(settings or {})}
            series_id = series_id if series_id is not None else payload.get("series_id")
            episode_num = episode_num if episode_num is not None else payload.get("episode_num")
            output_dir = output_dir or payload.get("output_dir")
        else:
            name = str(data_or_name or extra.get("name") or "").strip()
            merged_in = {**(settings or {}), **extra}

        norm_settings = self._normalize_film_settings(merged_in)
        idea = norm_settings.get("idea", "")
        if not name:
            name = (idea[:42].strip() + ("…" if len(idea) > 42 else "")) if idea else "Phim Lẻ Mới"

        created = self.db.create_film(
            name=name,
            settings=norm_settings,
            series_id=int(series_id) if series_id is not None else None,
            episode_num=int(episode_num) if episode_num is not None else None,
        )
        fid = int(created["id"])
        slug = created["slug"]

        if output_dir:
            fdir = Path(output_dir)
        else:
            fdir = _active_output_dir() / f"{fid:03d}_{slug}"
        fdir.mkdir(parents=True, exist_ok=True)

        self.db.update_film(
            fid,
            output_dir=str(fdir),
            idea=idea,
            settings=norm_settings,
        )
        detail = self.get_detail(fid)
        assert detail is not None
        self.hub.log(f"Đã khởi tạo dự án phim '{name}' (#{fid}).", level="info", film_id=fid)
        self.hub.publish("film_created", {"film_id": fid, "film": detail})
        return _DualDict(detail)

    def get_detail(self, film_id: int) -> _DualDict | None:
        raw = self.db.get_film(int(film_id))
        if raw is None:
            return None
        return _DualDict(self._enrich_film(raw, include_shots=True))

    get = get_detail

    def list_all(self, include_episodes: bool = False) -> _DualList:
        rows = self.db.list_films(include_episodes=include_episodes)
        return _DualList(self._enrich_film(r, include_shots=False) for r in rows)

    def delete(self, film_id: int) -> _DualDict:
        fid = int(film_id)
        with self._lock:
            th = self._threads.get(fid)
        self.stop_run(fid)
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.5)
        self.db.delete_film(fid)
        self.hub.log(f"Đã xóa dự án phim #{fid}.", level="info", film_id=fid)
        self.hub.publish("film_deleted", {"film_id": fid})
        return _DualDict({"ok": True, "deleted_id": fid})

    def update_settings(self, film_id: int, patch: dict[str, Any]) -> _DualDict:
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Không tìm thấy phim #{fid}")

        patch_in = dict(patch or {})
        nested = patch_in.pop("settings", None)
        if isinstance(nested, dict):
            patch_in = {**nested, **patch_in}

        cur_settings = film.get("settings") if isinstance(film.get("settings"), dict) else {}
        merged = self._normalize_film_settings({**cur_settings, **patch_in})

        updates: dict[str, Any] = {
            "settings": merged,
            "idea": merged.get("idea") or film.get("idea") or "",
        }
        if "name" in patch_in and str(patch_in["name"]).strip():
            updates["name"] = str(patch_in["name"]).strip()

        # Keep voice accent lock synchronized if Story Bible already exists
        bible = film.get("bible") if isinstance(film.get("bible"), dict) else {}
        if bible.get("characters") and "accent" in patch_in:
            accent_vi = normalize_accent(merged.get("accent"))
            bible = copy.deepcopy(bible)
            bible["accent"] = accent_vi
            bible["characters"] = cast_voices(bible["characters"], accent=accent_vi)
            updates["bible"] = bible
            updates["cast"] = bible["characters"]

        self.db.update_film(fid, **updates)
        detail = self.get_detail(fid)
        assert detail is not None
        self.hub.publish("film_updated", {"film_id": fid, "film": detail})
        return _DualDict(detail)

    def update_character(self, film_id: int, char_id: str, patch: dict[str, Any]) -> _DualDict:
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Không tìm thấy phim #{fid}")

        bible = copy.deepcopy(film.get("bible") or {})
        refs = copy.deepcopy(film.get("refs") or [])
        target_key = str(char_id or "").strip().lower()
        target_slug = slugify_vi(target_key, "")

        def _match(item: dict[str, Any]) -> bool:
            cid = str(item.get("id") or "").strip().lower()
            cname = str(item.get("name") or "").strip().lower()
            return target_key in (cid, cname) or (bool(target_slug) and target_slug in (slugify_vi(cid, ""), slugify_vi(cname, "")))

        updated_char = False
        chars = list(bible.get("characters") or film.get("cast") or [])
        for idx, ch in enumerate(chars):
            if _match(ch):
                merged_ch = {**ch, **{k: v for k, v in (patch or {}).items() if k != "regenerate"}}
                chars[idx] = merged_ch
                updated_char = True
                break

        props = list(bible.get("props") or [])
        if not updated_char:
            for idx, pr in enumerate(props):
                if _match(pr):
                    props[idx] = {**pr, **{k: v for k, v in (patch or {}).items() if k != "regenerate"}}
                    updated_char = True
                    break

        accent_vi = normalize_accent(bible.get("accent") or film.get("settings", {}).get("accent") or "Nam")
        if chars:
            chars = cast_voices(chars, accent=accent_vi)
            bible["characters"] = chars
            bible["address_table"] = clean_address_table(bible.get("address_table"), chars)
        if props:
            bible["props"] = props

        style = bible.get("visual_style") or film.get("settings", {}).get("visual_style") or "Cinematic realistic"
        ratio = bible.get("aspect_ratio") or film.get("settings", {}).get("aspect_ratio") or "16:9"

        for r in refs:
            if _match(r):
                for k in ("name", "role", "appearance", "wardrobe", "description", "prompt", "image_path"):
                    if k in (patch or {}):
                        r[k] = patch[k]
                if "prompt" not in (patch or {}):
                    locs = bible.get("locations") or []
                    matched_obj = (
                        next((c for c in chars if _match(c)), None)
                        or next((p for p in props if _match(p)), None)
                        or next((l for l in locs if _match(l)), None)
                    )
                    if matched_obj:
                        r["prompt"] = build_ref_prompt(matched_obj, kind=r.get("kind", "character"), visual_style=style, aspect_ratio=ratio)

        # Refresh shot prompts so updated appearance/voice propagates to frames & Veo clips
        scenes_by_num = {int(s.get("scene_num") or 1): s for s in (bible.get("scenes") or [])}
        shots = self.db.get_shots(fid)
        for sh in shots:
            sc_obj = scenes_by_num.get(int(sh.get("scene_num") or 1))
            ordinal_slots = self._plan_shot_ref_slots(sh, bible, sc_obj, refs, max_refs=4)
            fp = build_flow_frame_prompt(sh, bible, sc_obj, ordinal_refs=ordinal_slots or None)
            vp = build_flow_veo_clip_prompt(sh, bible, sc_obj, ordinal_refs=ordinal_slots or None)
            self.db.update_shot(int(sh["id"]), frame_prompt=fp, clip_prompt=vp, veo_prompt=vp)

        self.db.update_film(fid, bible=bible, cast=chars, refs=refs)
        detail = self.get_detail(fid)
        assert detail is not None
        self.hub.publish("film_updated", {"film_id": fid, "film": detail})
        return _DualDict(detail)

    def set_ref_image(
        self,
        film_id: int,
        ref_id: str,
        filename: str,
        raw_bytes: bytes,
    ) -> _DualDict:
        """Validate, sanitize via Pillow, and attach a custom character/prop reference PNG."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Không tìm thấy phim #{fid}")
        if not raw_bytes or len(raw_bytes) > 30 * 1024 * 1024:
            raise ValueError("Kích thước ảnh tham chiếu phải từ 1 byte đến 30 MB.")

        try:
            with Image.open(io.BytesIO(raw_bytes)) as probe_im:
                w, h = probe_im.size
                if w <= 0 or h <= 0 or (w * h) > 64_000_000:
                    raise ValueError(f"Kích thước ảnh không hợp lệ ({w}x{h}).")
            with Image.open(io.BytesIO(raw_bytes)) as src_im:
                im = ImageOps.exif_transpose(src_im)
                if im.mode not in ("RGB", "RGBA"):
                    im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Không đọc được file ảnh tham chiếu '{filename}': {exc}") from exc

        settings = self._normalize_film_settings(film.get("settings"))
        shared_dir = settings.get("shared_refs_dir")
        refs_dir = Path(shared_dir) if shared_dir else (self._film_dir(film) / "00_nhan_vat_dao_cu")
        refs_dir.mkdir(parents=True, exist_ok=True)
        safe_rid = slugify_vi(ref_id or Path(filename or "ref").stem, fallback="ref")
        out_png = refs_dir / f"custom_{safe_rid}.png"
        im.save(out_png, format="PNG", optimize=True)

        bible = copy.deepcopy(film.get("bible") or {})
        refs = copy.deepcopy(film.get("refs") or [])
        cast_list = copy.deepcopy(film.get("cast") or bible.get("characters") or [])
        target_key = str(ref_id or "").strip().lower()
        target_slug = slugify_vi(target_key, "")

        def _matches(item: dict[str, Any]) -> bool:
            cid = str(item.get("id") or "").strip().lower()
            cname = str(item.get("name") or "").strip().lower()
            return target_key in (cid, cname) or (bool(target_slug) and target_slug in (slugify_vi(cid, ""), slugify_vi(cname, "")))

        matched_any = False
        for r in refs:
            if isinstance(r, dict) and _matches(r):
                r["image_path"] = str(out_png)
                matched_any = True
        for ch in cast_list:
            if isinstance(ch, dict) and _matches(ch):
                ch["image_path"] = str(out_png)
                matched_any = True
        for ch in bible.get("characters") or []:
            if isinstance(ch, dict) and _matches(ch):
                ch["image_path"] = str(out_png)
                matched_any = True
        for pr in bible.get("props") or []:
            if isinstance(pr, dict) and _matches(pr):
                pr["image_path"] = str(out_png)
                matched_any = True

        if not matched_any:
            refs.append(
                {
                    "id": safe_rid,
                    "kind": "character",
                    "name": ref_id or safe_rid,
                    "role": "Tham chiếu tùy chỉnh",
                    "image_path": str(out_png),
                    "prompt": f"Custom uploaded reference for {ref_id or safe_rid}",
                }
            )

        self.db.update_film(fid, bible=bible, cast=cast_list, refs=refs)
        detail = self.get_detail(fid)
        assert detail is not None
        self.hub.log(f"[Phim #{fid}] Đã tải ảnh tham chiếu tùy chỉnh cho '{ref_id}' ({out_png.name}).", level="info", film_id=fid)
        self.hub.publish("film_updated", {"film_id": fid, "film": detail})
        return _DualDict(detail)

    def set_custom_bgm(
        self,
        film_id: int,
        filename: str,
        raw_bytes: bytes,
    ) -> _DualDict:
        """Validate and attach a custom MP3/WAV/M4A/OGG background music track to the film."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Không tìm thấy phim #{fid}")

        ext = Path(str(filename or "")).suffix.lower()
        if ext not in {".mp3", ".wav", ".m4a", ".ogg"}:
            raise ValueError(f"Định dạng nhạc nền không hỗ trợ ('{ext or 'none'}'). Chỉ chấp nhận .mp3, .wav, .m4a, .ogg.")
        if not raw_bytes or len(raw_bytes) > 50 * 1024 * 1024:
            raise ValueError("Kích thước file nhạc nền phải từ 1 byte đến 50 MB.")

        master_dir = self._film_dir(film) / "03_thanh_pham"
        master_dir.mkdir(parents=True, exist_ok=True)
        out_bgm = master_dir / f"custom_bgm{ext}"
        out_bgm.write_bytes(raw_bytes)

        settings = self._normalize_film_settings(film.get("settings"))
        settings["custom_bgm_path"] = str(out_bgm)
        settings["music_mode"] = "custom"
        self.db.update_film(fid, settings=settings, bgm_path=str(out_bgm))
        detail = self.get_detail(fid)
        assert detail is not None
        self.hub.log(f"[Phim #{fid}] Đã gắn nhạc nền tùy chỉnh: {out_bgm.name}.", level="info", film_id=fid)
        self.hub.publish("film_updated", {"film_id": fid, "film": detail})
        return _DualDict(detail)

    def update_shot_item(self, film_id: int, shot_id: int, patch: dict[str, Any]) -> _DualDict:
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Không tìm thấy phim #{fid}")

        all_shots = self.db.get_shots(fid)
        target_shot = next((s for s in all_shots if int(s["id"]) == int(shot_id)), None)
        if target_shot is None:
            target_shot = next(
                (
                    s
                    for s in all_shots
                    if int(s.get("shot_num") or (int(s.get("idx", 0)) + 1)) == int(shot_id)
                ),
                None,
            )
        if target_shot is None:
            raise KeyError(f"Không tìm thấy shot #{shot_id} trong phim #{fid}")

        sid = int(target_shot["id"])
        data = dict(patch or {})
        regen = data.pop("regenerate", None)

        prev_action = str(target_shot.get("action") or "")
        prev_lines = copy.deepcopy(target_shot.get("lines") or [])
        prev_frame_prompt = str(target_shot.get("frame_prompt") or "")
        prev_clip_prompt = str(target_shot.get("clip_prompt") or target_shot.get("veo_prompt") or "")

        merged_shot = copy.deepcopy(target_shot)
        for key in ("action", "camera", "framing", "duration_sec", "is_hook", "sides", "characters", "scene_title", "location", "time_of_day"):
            if key in data and data[key] is not None:
                merged_shot[key] = data[key]

        if "camera_move" in data and data["camera_move"]:
            merged_shot["camera"] = data["camera_move"]
            merged_shot["camera_move"] = data["camera_move"]
        elif "camera" in data and data["camera"]:
            merged_shot["camera_move"] = data["camera"]

        if "lines" in data and isinstance(data["lines"], list):
            merged_shot["lines"] = data["lines"]
        elif "dialogue_text" in data or "dialogue" in data:
            raw_dlg = str(data.get("dialogue_text") if "dialogue_text" in data else data.get("dialogue", ""))
            merged_shot["lines"] = _parse_dialogue_text(raw_dlg, merged_shot.get("characters"))

        content_changed = (
            str(merged_shot.get("action") or "") != prev_action
            or (merged_shot.get("lines") or []) != prev_lines
        )
        visual_changed = (
            content_changed
            or str(merged_shot.get("framing") or "") != str(target_shot.get("framing") or "")
            or (merged_shot.get("sides") or {}) != (target_shot.get("sides") or {})
        )

        raw_bible = film.get("bible") if isinstance(film.get("bible"), dict) else {}
        f_settings = film.get("settings") if isinstance(film.get("settings"), dict) else {}
        bible = raw_bible if raw_bible else {
            "accent": normalize_accent(f_settings.get("accent") or "nam"),
            "visual_style": f_settings.get("visual_style") or "Cinematic realistic 35mm film",
            "aspect_ratio": f_settings.get("aspect_ratio") or "16:9",
            "characters": film.get("cast") or [],
            "props": [],
            "scenes": [],
        }
        scenes_by_num = {int(s.get("scene_num") or 1): s for s in (bible.get("scenes") or [])}
        sc_obj = scenes_by_num.get(int(merged_shot.get("scene_num") or 1))
        ordinal_slots = self._plan_shot_ref_slots(merged_shot, bible, sc_obj, film.get("refs"), max_refs=4)

        explicit_fp = data.get("frame_prompt")
        if (
            explicit_fp is not None
            and (not visual_changed or str(explicit_fp).strip() != prev_frame_prompt.strip())
        ):
            merged_shot["frame_prompt"] = str(explicit_fp)
        elif bible:
            merged_shot["frame_prompt"] = build_flow_frame_prompt(
                merged_shot, bible, sc_obj, ordinal_refs=ordinal_slots or None
            )

        explicit_clip_p = data.get("clip_prompt") if "clip_prompt" in data else data.get("veo_prompt")
        if (
            explicit_clip_p is not None
            and (not content_changed or str(explicit_clip_p).strip() != prev_clip_prompt.strip())
        ):
            merged_shot["clip_prompt"] = str(explicit_clip_p)
            merged_shot["veo_prompt"] = str(explicit_clip_p)
        elif bible:
            vp = build_flow_veo_clip_prompt(
                merged_shot, bible, sc_obj, ordinal_refs=ordinal_slots or None
            )
            merged_shot["clip_prompt"] = vp
            merged_shot["veo_prompt"] = vp

        lint_warnings = address_lint([merged_shot], bible.get("address_table"), bible.get("characters")) if bible else []
        merged_shot["lint_warnings"] = lint_warnings
        merged_shot["dialogue_text"] = " / ".join(
            f"{ln.get('speaker', '')}: {ln.get('text', '')}"
            for ln in (merged_shot.get("lines") or [])
            if isinstance(ln, dict) and ln.get("text")
        )

        saved_shot = self.db.update_shot(
            sid,
            action=merged_shot.get("action", ""),
            camera=merged_shot.get("camera", ""),
            camera_move=merged_shot.get("camera_move", merged_shot.get("camera", "")),
            framing=merged_shot.get("framing", ""),
            duration_sec=float(merged_shot.get("duration_sec") or 8.0),
            is_hook=bool(merged_shot.get("is_hook")),
            sides=merged_shot.get("sides") or {},
            characters=merged_shot.get("characters") or [],
            lines=merged_shot.get("lines") or [],
            frame_prompt=merged_shot.get("frame_prompt", ""),
            clip_prompt=merged_shot.get("clip_prompt", ""),
            veo_prompt=merged_shot.get("veo_prompt", ""),
            dialogue_text=merged_shot.get("dialogue_text", ""),
            lint_warnings=lint_warnings,
        )

        if regen:
            shot_num = int(saved_shot.get("shot_num") or (int(saved_shot.get("idx", 0)) + 1))
            step_cmd = f"frame:{shot_num}" if regen == "frame" else (f"clip:{shot_num}" if regen == "clip" else f"shot:{shot_num}")
            self.start_run(fid, step=step_cmd, force=True)

        detail = self.get_detail(fid)
        payload = {
            **saved_shot,
            "shot": saved_shot,
            "film": detail,
            "lint_warnings": lint_warnings,
        }
        self.hub.publish("shot_updated", {"film_id": fid, "shot_id": sid, "shot": saved_shot})
        return _DualDict(payload)

    def get_srt_path(self, film_id: int) -> Path | None:
        film = self.db.get_film(int(film_id))
        if not film:
            return None
        raw = str(film.get("srt_path") or "").strip()
        if raw and Path(raw).is_file():
            return Path(raw)
        fdir = self._film_dir(film) / "03_thanh_pham"
        for cand in sorted(fdir.glob("*.srt")):
            if cand.is_file():
                return cand
        return None

    def get_final_video_path(self, film_id: int) -> Path | None:
        film = self.db.get_film(int(film_id))
        if not film:
            return None
        raw = str(film.get("final_video_path") or "").strip()
        if raw and Path(raw).is_file():
            return Path(raw)
        fdir = self._film_dir(film) / "03_thanh_pham"
        for cand in sorted(fdir.glob("*master*.mp4")) + sorted(fdir.glob("*.mp4")):
            if cand.is_file():
                return cand
        return None

    # ------------------------------------------------------------------
    # Pipeline Orchestration & Cooperative Cancellation
    # ------------------------------------------------------------------

    def _check_stop(self, film_id: int, stop_event: threading.Event | None) -> None:
        if stop_event is not None and stop_event.is_set():
            raise PipelineStoppedError(f"Đã dừng tiến trình phim #{film_id} theo yêu cầu.")

    def stop_run(self, film_id: int) -> _DualDict:
        fid = int(film_id)
        with self._lock:
            ev = self._stop_flags.get(fid)
            if ev is not None:
                ev.set()
            task = self._tasks.get(fid)
            if task is not None and not task.done():
                task.cancel()

        film = self.db.get_film(fid)
        if film is not None and film.get("status") == "running":
            self.db.update_film(fid, status="stopped", error="")
        self.hub.log(f"Đã gửi tín hiệu dừng sản xuất phim #{fid}.", level="warn", film_id=fid)
        self.hub.publish("film_stopped", {"film_id": fid})
        return _DualDict({"ok": True, "film_id": fid, "status": "stopped"})

    def start_run(
        self,
        film_id: int,
        step: str = "all",
        *,
        force: bool = False,
    ) -> _DualDict:
        """Launch a resumable pipeline run in the background (compatible with live uvicorn & TestClient)."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Không tìm thấy phim #{fid}")

        if self.is_running(fid):
            return _DualDict({"ok": True, "film_id": fid, "step": step, "status": "running", "already_running": True})

        stop_ev = threading.Event()
        with self._lock:
            self._stop_flags[fid] = stop_ev

        self.db.update_film(fid, status="running", step=step, error="")
        self.hub.publish("film_status", {"film_id": fid, "status": "running", "step": step})

        def _spawn_thread_fallback() -> None:
            def _worker() -> None:
                try:
                    asyncio.run(self.run_pipeline(fid, step=step, force=force, external_stop=stop_ev))
                except Exception:
                    pass
                finally:
                    with self._lock:
                        self._threads.pop(fid, None)

            th = threading.Thread(target=_worker, name=f"film-run-{fid}", daemon=True)
            with self._lock:
                self._threads[fid] = th
            th.start()

        try:
            loop = asyncio.get_running_loop()

            async def _task_entry() -> None:
                try:
                    await self.run_pipeline(fid, step=step, force=force, external_stop=stop_ev)
                except asyncio.CancelledError:
                    # If cancelled because an ephemeral TestClient portal loop closed (not user stop_run), continue in daemon thread
                    if not stop_ev.is_set():
                        _spawn_thread_fallback()
                finally:
                    with self._lock:
                        self._tasks.pop(fid, None)

            task = loop.create_task(_task_entry())
            with self._lock:
                self._tasks[fid] = task
        except RuntimeError:
            _spawn_thread_fallback()

        return _DualDict({"ok": True, "film_id": fid, "step": step, "status": "running"})

    async def run_pipeline(
        self,
        film_id: int,
        step: str = "all",
        *,
        force: bool = False,
        external_stop: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Execute one or all pipeline stages asynchronously and persist results."""
        fid = int(film_id)
        stop_ev = external_stop
        if stop_ev is None:
            with self._lock:
                stop_ev = self._stop_flags.get(fid)
                if stop_ev is None:
                    stop_ev = threading.Event()
                    self._stop_flags[fid] = stop_ev

        req_step = str(step or "all").strip().lower()
        self.db.update_film(fid, status="running", step=req_step, error="")
        self.hub.log(f"Bắt đầu chạy pipeline phim #{fid} (bước: {req_step}).", level="info", film_id=fid)

        try:
            if req_step.startswith(("frame:", "clip:", "shot:")):
                kind, num_s = req_step.split(":", 1)
                target_num = int(num_s)
                if kind in ("frame", "shot"):
                    await self._stage_frames(fid, stop_ev, force=True, only_shot_num=target_num)
                if kind in ("clip", "shot"):
                    await self._stage_clips(fid, stop_ev, force=True, only_shot_num=target_num)
                final_status = "completed" if self.get_final_video_path(fid) else "ready"
                self.db.update_film(fid, status=final_status, step="done", progress=100.0)
                detail = self.get_detail(fid)
                assert detail is not None
                self.hub.publish("film_updated", {"film_id": fid, "film": detail})
                return dict(detail)

            if req_step == "all":
                stages = list(PIPELINE_STEPS)
            elif req_step in PIPELINE_STEPS:
                stages = [req_step]
            else:
                raise ValueError(f"Bước pipeline không hợp lệ: {req_step}")

            for st in stages:
                self._check_stop(fid, stop_ev)
                if st == "script":
                    existing_shots = self.db.get_shots(fid)
                    if req_step == "script" or force or not existing_shots:
                        await self._stage_script(fid, stop_ev)
                    else:
                        self.hub.log(f"Phim #{fid}: Đã có sẵn {len(existing_shots)} phân cảnh, giữ nguyên kịch bản.", level="info", film_id=fid)
                elif st == "refs":
                    if not self.db.get_shots(fid):
                        await self._stage_script(fid, stop_ev)
                    await self._stage_refs(fid, stop_ev, force=force or (req_step == "refs" and force))
                elif st == "frames":
                    if not self.db.get_shots(fid):
                        await self._stage_script(fid, stop_ev)
                    film_now = self.db.get_film(fid) or {}
                    if not film_now.get("refs"):
                        await self._stage_refs(fid, stop_ev, force=False)
                    await self._stage_frames(fid, stop_ev, force=force)
                elif st == "clips":
                    if not self.db.get_shots(fid):
                        await self._stage_script(fid, stop_ev)
                    film_now = self.db.get_film(fid) or {}
                    if not film_now.get("refs"):
                        await self._stage_refs(fid, stop_ev, force=False)
                    await self._stage_frames(fid, stop_ev, force=False)
                    await self._stage_clips(fid, stop_ev, force=force)
                elif st == "render":
                    shots_now = self.db.get_shots(fid)
                    if not shots_now:
                        await self._stage_script(fid, stop_ev)
                        await self._stage_refs(fid, stop_ev, force=False)
                        await self._stage_frames(fid, stop_ev, force=False)
                        await self._stage_clips(fid, stop_ev, force=False)
                    elif any(
                        not (
                            (s.get("clip_path") and Path(s["clip_path"]).is_file())
                            or (s.get("frame_path") and Path(s["frame_path"]).is_file())
                        )
                        for s in shots_now
                    ):
                        await self._stage_frames(fid, stop_ev, force=False)
                    await self._stage_render(fid, stop_ev)

            done_status = "completed" if ("render" in stages or self.get_final_video_path(fid)) else "ready"
            self.db.update_film(fid, status=done_status, step="done", progress=100.0, error="")
            detail = self.get_detail(fid)
            assert detail is not None
            self.hub.log(f"Hoàn tất bước '{req_step}' cho phim '{detail['name']}' (#{fid})!", level="info", film_id=fid)
            self.hub.publish("film_completed", {"film_id": fid, "step": req_step, "film": detail})
            return dict(detail)

        except PipelineStoppedError as stop_exc:
            self.db.update_film(fid, status="stopped", error="")
            self.hub.log(str(stop_exc), level="warn", film_id=fid)
            self.hub.publish("film_stopped", {"film_id": fid})
            return dict(self.get_detail(fid) or {})
        except asyncio.CancelledError:
            if stop_ev.is_set():
                self.db.update_film(fid, status="stopped", error="")
                self.hub.publish("film_stopped", {"film_id": fid})
            raise
        except Exception as exc:
            err_msg = str(exc)
            self.db.update_film(fid, status="error", error=err_msg)
            self.hub.log(f"Lỗi sản xuất phim #{fid}: {err_msg}", level="error", film_id=fid)
            self.hub.publish("film_error", {"film_id": fid, "error": err_msg})
            raise

    # ------------------------------------------------------------------
    # Stage 1: Story Bible, Pronoun Table, 180° Storyboard & Director Lint
    # ------------------------------------------------------------------

    @staticmethod
    def _format_dialogue_text(lines: list[dict[str, Any]] | None) -> str:
        return " / ".join(
            f"{ln.get('speaker', '')}: {ln.get('text', '')}"
            for ln in (lines or [])
            if isinstance(ln, dict) and str(ln.get("text") or "").strip()
        )

    @staticmethod
    def _plan_shot_ref_slots(
        sh: dict[str, Any],
        bible: dict[str, Any] | None = None,
        scene: dict[str, Any] | None = None,
        ref_records: list[dict[str, Any]] | None = None,
        *,
        max_refs: int = 4,
        require_existing_files: bool = False,
    ) -> list[dict[str, Any]]:
        """Order [Primary Character, Empty Scene Plate, Secondary Char / Props] for 1-to-1 Ordinal Binding."""
        bible_data = bible or {}
        records_by_key: dict[str, dict[str, Any]] = {}
        for r in ref_records or []:
            if not isinstance(r, dict):
                continue
            rid = str(r.get("id") or "").strip()
            rname = str(r.get("name") or "").strip()
            if rid:
                records_by_key[rid] = r
                records_by_key[rid.lower()] = r
                records_by_key[slugify_vi(rid, "")] = r
            if rname:
                records_by_key[rname.lower()] = r
                records_by_key[slugify_vi(rname, "")] = r

        chars_by_key: dict[str, dict[str, Any]] = {}
        for c in bible_data.get("characters") or []:
            if not isinstance(c, dict):
                continue
            for k in (c.get("id"), c.get("name")):
                ks = str(k or "").strip()
                if ks:
                    chars_by_key[ks.lower()] = c
                    chars_by_key[slugify_vi(ks, "")] = c

        props_by_key: dict[str, dict[str, Any]] = {}
        for p in bible_data.get("props") or []:
            if not isinstance(p, dict):
                continue
            for k in (p.get("id"), p.get("name")):
                ks = str(k or "").strip()
                if ks:
                    props_by_key[ks.lower()] = p
                    props_by_key[slugify_vi(ks, "")] = p

        locs_by_key: dict[str, dict[str, Any]] = {}
        for loc in bible_data.get("locations") or []:
            if not isinstance(loc, dict):
                continue
            for k in (loc.get("id"), loc.get("name")):
                ks = str(k or "").strip()
                if ks:
                    locs_by_key[ks.lower()] = loc
                    locs_by_key[slugify_vi(ks, "")] = loc

        def _make_slot(kind: str, key: Any) -> dict[str, Any] | None:
            ks = str(key or "").strip()
            if not ks:
                return None
            rec = records_by_key.get(ks) or records_by_key.get(ks.lower()) or records_by_key.get(slugify_vi(ks, ""))
            if rec and str(rec.get("kind") or "").lower() in ("character", "prop", "scene"):
                kind = str(rec.get("kind") or kind).lower()
            img_path = str((rec or {}).get("image_path") or "").strip()
            if require_existing_files and (not img_path or not Path(img_path).is_file()):
                return None

            if kind == "scene":
                obj = locs_by_key.get(ks.lower()) or locs_by_key.get(slugify_vi(ks, "")) or {}
                name = str((rec or {}).get("name") or obj.get("name") or ks)
                desc = str((rec or {}).get("description") or obj.get("description") or "")
                slot_id = str((rec or {}).get("id") or obj.get("id") or ks)
            elif kind == "prop":
                obj = props_by_key.get(ks.lower()) or props_by_key.get(slugify_vi(ks, "")) or {}
                name = str((rec or {}).get("name") or obj.get("name") or ks)
                desc = str((rec or {}).get("description") or obj.get("description") or "")
                slot_id = str((rec or {}).get("id") or obj.get("id") or ks)
            else:
                obj = chars_by_key.get(ks.lower()) or chars_by_key.get(slugify_vi(ks, "")) or {}
                name = str((rec or {}).get("name") or obj.get("name") or ks)
                app = str((rec or {}).get("appearance") or obj.get("appearance") or "").strip()
                wrd = str((rec or {}).get("wardrobe") or obj.get("wardrobe") or "").strip()
                desc = ", ".join(x for x in (app, f"wearing {wrd}" if wrd else "") if x)
                slot_id = str((rec or {}).get("id") or obj.get("id") or ks)

            return {
                "id": slot_id,
                "kind": kind,
                "name": name,
                "desc": desc,
                "image_path": img_path,
            }

        char_slots: list[dict[str, Any]] = []
        prop_slots: list[dict[str, Any]] = []
        scene_slots: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        def _append_unique(target: list[dict[str, Any]], slot: dict[str, Any] | None) -> None:
            if not slot:
                return
            dedup_key = f"{slot['kind']}:{slot['id'].lower()}"
            if dedup_key in seen_ids:
                return
            seen_ids.add(dedup_key)
            target.append(slot)

        # P5.5 F-C3: Respect visible_characters_v4 & katz_staging (NEVER attach offscreen speaker face ref on Katz Indirection!)
        ks = sh.get("katz_staging") if isinstance(sh.get("katz_staging"), dict) else {}
        has_vis_v4 = "visible_characters_v4" in sh and isinstance(sh.get("visible_characters_v4"), list)
        vis_v4 = [str(c).strip() for c in (sh.get("visible_characters_v4") or []) if str(c).strip()]
        is_indirection = (
            str(ks.get("mode") or "").strip().lower() == "indirection"
            or str(ks.get("indirection_mode") or "").strip().lower() not in {"", "none"}
        )
        offscreen_spk = str(ks.get("active_speaker_id") or "").strip() if is_indirection else ""

        def _char_ref_keys(val: Any) -> set[str]:
            raw = str(val or "").strip()
            if not raw:
                return set()
            keys = {raw.lower(), slugify_vi(raw, "")}
            for c_obj in (bible or {}).get("characters") or []:
                if not isinstance(c_obj, dict):
                    continue
                cid = str(c_obj.get("id") or "").strip()
                cnm = str(c_obj.get("name") or "").strip()
                c_keys = {k for k in (cid.lower(), cnm.lower(), slugify_vi(cid, ""), slugify_vi(cnm, "")) if k}
                if keys & c_keys:
                    keys.update(c_keys)
            return {k for k in keys if k}

        allowed_char_keys: set[str] | None = None
        if has_vis_v4:
            allowed_char_keys = set()
            for vc in vis_v4:
                allowed_char_keys.update(_char_ref_keys(vc))
        elif is_indirection and isinstance(ks.get("visible_characters"), list):
            allowed_char_keys = set()
            for vc in ks.get("visible_characters") or []:
                allowed_char_keys.update(_char_ref_keys(vc))
        excluded_offscreen_keys = _char_ref_keys(offscreen_spk) if offscreen_spk else set()

        def _char_slot_allowed(slot_or_name: Any) -> bool:
            if isinstance(slot_or_name, dict):
                cand_keys = _char_ref_keys(slot_or_name.get("id")) | _char_ref_keys(slot_or_name.get("name"))
            else:
                cand_keys = _char_ref_keys(slot_or_name)
            if excluded_offscreen_keys and (cand_keys & excluded_offscreen_keys):
                return False
            if allowed_char_keys is not None:
                return bool(cand_keys & allowed_char_keys)
            return True

        for pid in sh.get("prop_ids") or []:
            _append_unique(prop_slots, _make_slot("prop", pid))

        for rid in sh.get("refs") or []:
            slot = _make_slot("character", rid)
            if slot:
                if slot["kind"] == "prop":
                    _append_unique(prop_slots, slot)
                elif slot["kind"] == "scene":
                    _append_unique(scene_slots, slot)
                elif _char_slot_allowed(slot):
                    _append_unique(char_slots, slot)

        char_candidates = (
            vis_v4
            if has_vis_v4
            else (list(ks.get("visible_characters") or []) if (is_indirection and isinstance(ks.get("visible_characters"), list)) else (sh.get("characters") or []))
        )
        for cname in char_candidates:
            if not _char_slot_allowed(cname):
                continue
            _append_unique(char_slots, _make_slot("character", cname))

        loc_id = (scene or {}).get("location_id") or sh.get("location_id")
        if loc_id:
            _append_unique(scene_slots, _make_slot("scene", loc_id))

        is_insert = "insert" in f"{sh.get('beat_type', '')} {sh.get('framing', '')}".lower()
        if is_insert:
            ordered = prop_slots + scene_slots + char_slots
        else:
            # Put Primary Character first, Empty Scene Plate second, Secondary Characters & Props next
            ordered: list[dict[str, Any]] = []
            if char_slots:
                ordered.append(char_slots[0])
            if scene_slots:
                ordered.append(scene_slots[0])
            ordered.extend(char_slots[1:])
            ordered.extend(prop_slots)
            ordered.extend(scene_slots[1:])

        return ordered[: max(1, int(max_refs or 4))]

    @staticmethod
    def _collect_shot_refs(
        sh: dict[str, Any],
        ref_map: dict[str, Path],
        *,
        max_refs: int = 4,
        scene: dict[str, Any] | None = None,
    ) -> list[Path]:
        prop_paths: list[Path] = []
        char_paths: list[Path] = []
        scene_paths: list[Path] = []
        seen: set[Path] = set()

        def _lookup(key: Any) -> Path | None:
            ks = str(key or "").strip()
            if not ks:
                return None
            return ref_map.get(ks) or ref_map.get(ks.lower()) or ref_map.get(slugify_vi(ks, ""))

        ks = sh.get("katz_staging") if isinstance(sh.get("katz_staging"), dict) else {}
        has_vis_v4 = "visible_characters_v4" in sh and isinstance(sh.get("visible_characters_v4"), list)
        vis_v4 = [str(c).strip() for c in (sh.get("visible_characters_v4") or []) if str(c).strip()]
        is_indirection = (
            str(ks.get("mode") or "").strip().lower() == "indirection"
            or str(ks.get("indirection_mode") or "").strip().lower() not in {"", "none"}
        )
        offscreen_spk = str(ks.get("active_speaker_id") or "").strip() if is_indirection else ""
        allowed_raw = (
            vis_v4
            if has_vis_v4
            else (list(ks.get("visible_characters") or []) if (is_indirection and isinstance(ks.get("visible_characters"), list)) else None)
        )
        allowed_keys = (
            {k for c in allowed_raw for k in (str(c).strip().lower(), slugify_vi(str(c), "")) if k}
            if allowed_raw is not None
            else None
        )
        excluded_offscreen_paths = {
            rp for rp in (_lookup(offscreen_spk),) if rp is not None
        }
        allowed_paths = (
            {rp for c in (allowed_raw or []) for rp in (_lookup(c),) if rp is not None}
            if allowed_raw is not None
            else None
        )

        for pid in sh.get("prop_ids") or []:
            rp = _lookup(pid)
            if rp and rp not in seen:
                prop_paths.append(rp)
                seen.add(rp)

        for rid in sh.get("refs") or []:
            rp = _lookup(rid)
            if rp and rp not in seen:
                if rp in excluded_offscreen_paths:
                    continue
                if allowed_paths is not None and allowed_keys is not None:
                    r_keys = {str(rid).strip().lower(), slugify_vi(str(rid), "")}
                    if rp not in allowed_paths and not (r_keys & allowed_keys):
                        # Only skip if it resolves to an excluded character ref (keep scene/prop refs if any)
                        if any(_lookup(c) == rp for c in (sh.get("characters") or [])):
                            continue
                char_paths.append(rp)
                seen.add(rp)

        char_src = allowed_raw if allowed_raw is not None else (sh.get("characters") or [])
        for cname in char_src:
            rp = _lookup(cname)
            if rp and rp not in seen and rp not in excluded_offscreen_paths:
                char_paths.append(rp)
                seen.add(rp)

        loc_id = (scene or {}).get("location_id") or sh.get("location_id")
        if loc_id:
            rp = _lookup(loc_id)
            if rp and rp not in seen:
                scene_paths.append(rp)
                seen.add(rp)

        is_insert = "insert" in f"{sh.get('beat_type', '')} {sh.get('framing', '')}".lower()
        if is_insert:
            ordered = prop_paths + scene_paths + char_paths
        else:
            ordered = (char_paths[:1] + scene_paths[:1] + char_paths[1:] + prop_paths + scene_paths[1:])
        return ordered[: max(1, int(max_refs or 4))]

    async def _stage_script(self, film_id: int, stop_ev: threading.Event) -> None:
        self._check_stop(film_id, stop_ev)
        film = self._require_film(film_id)
        settings = self._normalize_film_settings(film.get("settings"))
        idea = str(film.get("idea") or settings.get("idea") or film.get("name") or "Câu chuyện điện ảnh Việt Nam").strip()
        series_ctx = settings.get("series_ctx")

        self.db.update_film(film_id, step="script", progress=6.0)
        self.hub.log(f"[Bước 1/5] Đang lập Story Bible & Bảng xưng hô cho '{film['name']}'...", level="info", film_id=film_id)
        self.hub.publish("film_progress", {"film_id": film_id, "step": "script", "progress": 6.0})

        plan_prompt = build_film_plan_prompt(idea, settings, series_ctx=series_ctx)
        raw_bible = await self._ask_json(plan_prompt, schema_hint="film_bible")
        bible = normalize_film_bible(raw_bible, idea=idea, settings=settings, series_ctx=series_ctx)

        all_shots: list[dict[str, Any]] = []
        prior_summaries: list[str] = []
        recent_lines: list[str] = []
        active_props_desc = [
            f"{p.get('id')}: {p.get('name')} ({p.get('description', '')})"
            for p in (bible.get("props") or [])
            if isinstance(p, dict)
        ]
        scenes = bible.get("scenes") or []

        for s_idx, sc in enumerate(scenes):
            self._check_stop(film_id, stop_ev)
            target_n = int(sc.get("target_shots") or 4)
            sc_prompt = build_scene_shots_prompt(
                bible,
                sc,
                target_shots=target_n,
                prior_scenes_summary=" | ".join(prior_summaries[-8:]),
                recent_lines=recent_lines[-25:],
                active_props=active_props_desc,
            )
            raw_sc_shots = await self._ask_json(sc_prompt, schema_hint="scene_shots")
            got_items = list(raw_sc_shots.get("shots") or []) if isinstance(raw_sc_shots, dict) else (list(raw_sc_shots) if isinstance(raw_sc_shots, list) else [])

            if len(got_items) < target_n:
                missing_prompt = build_missing_shots_prompt(
                    bible,
                    sc,
                    got_items,
                    missing_count=target_n - len(got_items),
                    start_shot_num=len(all_shots) + len(got_items) + 1,
                )
                try:
                    raw_missing = await self._ask_json(missing_prompt, schema_hint="scene_shots")
                    extra_items = list(raw_missing.get("shots") or []) if isinstance(raw_missing, dict) else (list(raw_missing) if isinstance(raw_missing, list) else [])
                    if extra_items:
                        got_items.extend(extra_items[: target_n - len(got_items)])
                except Exception as retry_exc:
                    self.hub.log(f"[Bước 1/5] Bỏ qua lượt bổ sung shot thiếu ở Cảnh {sc['scene_num']}: {retry_exc}", level="warn", film_id=film_id)

            norm_sc_shots = normalize_scene_shots(
                got_items,
                bible,
                sc,
                target_shots=target_n,
                start_shot_num=len(all_shots) + 1,
            )
            all_shots.extend(norm_sc_shots)
            for sh in norm_sc_shots:
                for ln in sh.get("lines") or []:
                    if isinstance(ln, dict) and str(ln.get("text") or "").strip():
                        recent_lines.append(
                            f"Cảnh {sc['scene_num']} Shot {sh['shot_num']} ({ln.get('speaker', '')} -> {ln.get('to', '')}): {ln.get('text', '')}"
                        )
            prior_summaries.append(f"Cảnh {sc['scene_num']}: {sc.get('summary', '')}")

            prog = 8.0 + 10.0 * ((s_idx + 1) / max(1, len(scenes)))
            self.db.update_film(film_id, step="script", progress=round(prog, 1))
            self.hub.publish("film_progress", {"film_id": film_id, "step": "script", "progress": round(prog, 1)})

        # Global camera variety & continuity lint + mandatory Director Review pass
        all_shots = assign_cameras(all_shots)
        scenes_map = {int(s["scene_num"]): s for s in scenes}
        for sh in all_shots:
            sc_obj = scenes_map.get(int(sh.get("scene_num") or 1))
            sh["frame_prompt"] = build_flow_frame_prompt(sh, bible, sc_obj)
            sh["veo_prompt"] = build_flow_veo_clip_prompt(sh, bible, sc_obj)
            sh["clip_prompt"] = sh["veo_prompt"]
            sh["dialogue_text"] = self._format_dialogue_text(sh.get("lines"))

        lint_report = story_lint(bible, all_shots, bible.get("characters"))
        review_prompt = build_director_review_prompt(bible, all_shots, lint_report)
        review_json = await self._ask_json(review_prompt, schema_hint="director_review")
        reviewed_hook_num = None
        if isinstance(review_json, dict):
            raw_hook = review_json.get("hook_shot_num")
            if raw_hook is not None:
                try:
                    cand_hook = int(raw_hook)
                    if 1 <= cand_hook <= len(all_shots):
                        reviewed_hook_num = cand_hook
                except (TypeError, ValueError):
                    pass

            if isinstance(review_json.get("fixes"), list) and review_json["fixes"]:
                fixes_by_num = {
                    int(fx["shot_num"]): fx
                    for fx in review_json["fixes"]
                    if isinstance(fx, dict) and fx.get("shot_num") is not None
                }
                for sh in all_shots:
                    fx = fixes_by_num.get(int(sh["shot_num"]))
                    if not fx:
                        continue
                    if fx.get("camera"):
                        sh["camera"] = str(fx["camera"])
                        sh["camera_move"] = str(fx["camera"])
                    if fx.get("framing"):
                        sh["framing"] = str(fx["framing"])
                    if fx.get("beat_type"):
                        sh["beat_type"] = str(fx["beat_type"])
                    if fx.get("action"):
                        sh["action"] = str(fx["action"])
                    if fx.get("emotion"):
                        sh["emotion"] = str(fx["emotion"])
                    if isinstance(fx.get("lines"), list):
                        clean_fx_lines: list[dict[str, str]] = []
                        sc_chars = list(sh.get("characters") or [])
                        for ln in fx["lines"]:
                            if isinstance(ln, dict) and str(ln.get("text") or "").strip():
                                spk = str(ln.get("speaker") or (sc_chars[0] if sc_chars else "")).strip()
                                to = str(ln.get("to") or ln.get("listener") or (sc_chars[1] if len(sc_chars) > 1 and sc_chars[0] == spk else (sc_chars[0] if sc_chars else ""))).strip()
                                clean_fx_lines.append({"speaker": spk, "to": to, "text": str(ln["text"]).strip()})
                        sh["lines"] = clean_fx_lines

                all_shots = assign_cameras(all_shots)

        # Build initial reference descriptors (preserving shared series refs if already injected)
        existing_refs = {str(r.get("id")): r for r in (film.get("refs") or []) if isinstance(r, dict) and r.get("id")}
        style = bible.get("visual_style") or settings["visual_style"]
        ratio = bible.get("aspect_ratio") or settings["aspect_ratio"]
        ref_records: list[dict[str, Any]] = []

        for ch in bible.get("characters") or []:
            cid = str(ch["id"])
            prev = existing_refs.get(cid, {})
            ref_records.append(
                {
                    "id": cid,
                    "kind": "character",
                    "name": ch["name"],
                    "role": ch.get("role", ""),
                    "voice_brief": ch.get("voice_brief", ""),
                    "appearance": ch.get("appearance", ""),
                    "wardrobe": ch.get("wardrobe", ""),
                    "prompt": prev.get("prompt") or build_ref_prompt(ch, kind="character", visual_style=style, aspect_ratio=ratio),
                    "image_path": prev.get("image_path", ""),
                }
            )
        for pr in bible.get("props") or []:
            pid = str(pr["id"])
            prev = existing_refs.get(pid, {})
            ref_records.append(
                {
                    "id": pid,
                    "kind": "prop",
                    "name": pr["name"],
                    "role": "Đạo cụ định danh",
                    "description": pr.get("description", ""),
                    "prompt": prev.get("prompt") or build_ref_prompt(pr, kind="prop", visual_style=style, aspect_ratio=ratio),
                    "image_path": prev.get("image_path", ""),
                }
            )
        for loc in bible.get("locations") or []:
            lid = str(loc["id"])
            prev = existing_refs.get(lid, {})
            ref_records.append(
                {
                    "id": lid,
                    "kind": "scene",
                    "name": loc["name"],
                    "role": "Bối cảnh rỗng (Empty Scene Plate)",
                    "description": loc.get("description", ""),
                    "prompt": prev.get("prompt") or build_ref_prompt(loc, kind="scene", visual_style=style, aspect_ratio=ratio),
                    "image_path": prev.get("image_path", ""),
                }
            )
        # Multi-Lighting Scene Plates: keep exact room geometry while capturing contrasting lighting moods
        for lv in detect_scene_lighting_variants(bible):
            lvid = str(lv["id"])
            prev = existing_refs.get(lvid, {})
            ref_records.append(
                {
                    "id": lvid,
                    "kind": "scene",
                    "name": lv["name"],
                    "role": f"Biến thể ánh sáng ({lv.get('lighting_variant', '')})",
                    "description": lv.get("description", ""),
                    "lighting_variant": lv.get("lighting_variant", ""),
                    "prompt": prev.get("prompt")
                    or build_ref_prompt(
                        lv,
                        kind="scene",
                        visual_style=style,
                        aspect_ratio=ratio,
                        lighting_variant=str(lv.get("lighting_variant") or ""),
                    ),
                    "image_path": prev.get("image_path", ""),
                }
            )

        address_lint(all_shots, bible.get("address_table"), bible.get("characters"), auto_fix=True)

        fdir = self._film_dir(film)
        cine_style = str(
            settings.get("cinematography_style") or bible.get("cinematography_style") or "prestige_drama"
        ).strip().lower()
        cine_provider = str(
            settings.get("cinematography_provider") or settings.get("provider") or "muse_video_default"
        ).strip()
        cine_allow_exp = bool(settings.get("allow_experimental_camera", False))
        try:
            all_shots, cine_result = self.apply_cinematography_plan_to_shots_v4(
                all_shots,
                bible,
                scenes_map,
                provider=cine_provider,
                cinematography_style=cine_style,
                allow_experimental=cine_allow_exp,
                production_id=f"film_{film_id}",
            )
            plan_payload = cine_result.get("plan")
            if isinstance(plan_payload, dict):
                self._write_cinematography_plan_files(film, plan_payload)
            bible["cinematography_style"] = str(cine_result.get("cinematography_style") or cine_style)
            bible["cinematography_summary"] = {
                "cinematography_style": str(cine_result.get("cinematography_style") or cine_style),
                "provider": str(cine_result.get("provider") or cine_provider),
                "total_shots": int(cine_result.get("total_shots") or len(all_shots)),
                "distinct_movements": list(cine_result.get("distinct_movements") or []),
                "distinct_movement_count": int(cine_result.get("distinct_movement_count") or 0),
                "camera_fit_counts": dict(cine_result.get("camera_fit_counts") or {}),
                "auto_downgraded_shots": list(cine_result.get("auto_downgraded_shots") or []),
                "continuity_status": str(cine_result.get("continuity_status") or "PASS"),
                "continuity_error_count": int(cine_result.get("continuity_error_count") or 0),
            }
        except Exception as cine_exc:
            self.hub.log(
                f"[Bước 1/5] Bỏ qua V4 Cinematography enrichment (fallback an toàn): {cine_exc}",
                level="warn",
                film_id=film_id,
            )

        for sh in all_shots:
            sc_obj = scenes_map.get(int(sh.get("scene_num") or 1))
            ordinal_slots = self._plan_shot_ref_slots(sh, bible, sc_obj, ref_records, max_refs=4)
            sh["dialogue_text"] = self._format_dialogue_text(sh.get("lines"))
            sh["frame_prompt"] = build_flow_frame_prompt(
                sh, bible, sc_obj, ordinal_refs=ordinal_slots or None
            )
            sh["veo_prompt"] = build_flow_veo_clip_prompt(
                sh, bible, sc_obj, ordinal_refs=ordinal_slots or None
            )
            sh["clip_prompt"] = sh["veo_prompt"]

        lint_report = story_lint(bible, all_shots, bible.get("characters"))

        hook_num = reviewed_hook_num if reviewed_hook_num is not None else lint_report.get("hook_shot_num")
        if hook_num is None:
            picked = pick_cold_open_shot(all_shots)
            hook_num = picked["shot_num"] if picked else 1
        bible["hook_shot_num"] = hook_num
        bible["lint_report"] = {
            "ok": lint_report["ok"],
            "issues": lint_report["issues"],
            "hook_shot_num": hook_num,
        }

        for sh in all_shots:
            sh["is_hook"] = int(sh["shot_num"]) == int(hook_num)

        (fdir / "story_bible.json").write_text(
            __import__("json").dumps(bible, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        self.db.upsert_shots(film_id, all_shots)
        self.db.update_film(
            film_id,
            bible=bible,
            cast=bible.get("characters") or [],
            refs=ref_records,
            step="script",
            progress=20.0,
        )
        detail = self.get_detail(film_id)
        self.hub.log(
            f"[Bước 1/5] Đã sinh {len(all_shots)} shot ({len(scenes)} cảnh), khóa giọng {bible['accent']} & {len(bible['address_table'])} quy tắc xưng hô.",
            level="info",
            film_id=film_id,
        )
        self.hub.publish("film_updated", {"film_id": film_id, "film": detail})

    # ------------------------------------------------------------------
    # Stage 2: Character & Prop Ingredients Vault (00_nhan_vat_dao_cu)
    # ------------------------------------------------------------------

    async def _stage_refs(self, film_id: int, stop_ev: threading.Event, *, force: bool = False) -> None:
        self._check_stop(film_id, stop_ev)
        film = self._require_film(film_id)
        settings = self._normalize_film_settings(film.get("settings"))
        bible = film.get("bible") or {}
        refs = copy.deepcopy(film.get("refs") or [])

        shared_dir = settings.get("shared_refs_dir")
        refs_dir = Path(shared_dir) if shared_dir else (self._film_dir(film) / "00_nhan_vat_dao_cu")
        refs_dir.mkdir(parents=True, exist_ok=True)

        ratio = str(bible.get("aspect_ratio") or settings["aspect_ratio"])
        self.db.update_film(film_id, step="refs", progress=22.0)
        self.hub.log(f"[Bước 2/5] Chuẩn bị ảnh tham chiếu Nhân vật & Đạo cụ ({len(refs)} mục)...", level="info", film_id=film_id)

        for idx, ref in enumerate(refs):
            self._check_stop(film_id, stop_ev)
            rid = slugify_vi(ref.get("id") or ref.get("name") or f"ref_{idx + 1}")
            kind = str(ref.get("kind") or "character").lower()
            prefix = "scene" if kind == "scene" else ("prop" if kind == "prop" else "char")
            existing_p = str(ref.get("image_path") or "").strip()
            target_png = Path(existing_p) if existing_p else (refs_dir / f"{prefix}_{rid}.png")

            if not force and target_png.is_file() and target_png.stat().st_size > 0:
                ref["image_path"] = str(target_png)
            else:
                out_png = refs_dir / f"{prefix}_{rid}.png"
                saved = await self._generate_image(
                    str(ref.get("prompt") or ref.get("name") or rid),
                    out_png,
                    aspect_ratio=ratio,
                    ref_images=None,
                )
                ref["image_path"] = str(saved)

            prog = 22.0 + 18.0 * ((idx + 1) / max(1, len(refs)))
            self.db.update_film(film_id, refs=refs, step="refs", progress=round(prog, 1))
            self.hub.publish("film_progress", {"film_id": film_id, "step": "refs", "progress": round(prog, 1)})

        # Sync image_path onto cast entries as well for convenient UI display
        cast_list = copy.deepcopy(film.get("cast") or bible.get("characters") or [])
        ref_by_id = {str(r["id"]): r.get("image_path", "") for r in refs if r.get("id")}
        for ch in cast_list:
            if ch.get("id") in ref_by_id:
                ch["image_path"] = ref_by_id[ch["id"]]
        if bible.get("characters"):
            bible = copy.deepcopy(bible)
            bible["characters"] = cast_list

        self.db.update_film(film_id, refs=refs, cast=cast_list, bible=bible, step="refs", progress=40.0)
        self.hub.publish("film_updated", {"film_id": film_id, "film": self.get_detail(film_id)})

    # ------------------------------------------------------------------
    # Stage 3: Opening Keyframes with 180° Side Lock (01_khung_hinh_dau)
    # ------------------------------------------------------------------

    async def _stage_frames(
        self,
        film_id: int,
        stop_ev: threading.Event,
        *,
        force: bool = False,
        only_shot_num: int | None = None,
    ) -> None:
        self._check_stop(film_id, stop_ev)
        film = self._require_film(film_id)
        settings = self._normalize_film_settings(film.get("settings"))
        bible = film.get("bible") or {}
        ratio = str(bible.get("aspect_ratio") or settings["aspect_ratio"])

        frames_dir = self._film_dir(film) / "01_khung_hinh_dau"
        frames_dir.mkdir(parents=True, exist_ok=True)

        ref_map: dict[str, Path] = {}
        for r in film.get("refs") or []:
            ip = str(r.get("image_path") or "").strip()
            if ip and Path(ip).is_file():
                ref_map[str(r.get("id"))] = Path(ip)
                ref_map[str(r.get("name", "")).strip().lower()] = Path(ip)

        shots = self.db.get_shots(film_id)
        self.db.update_film(film_id, step="frames", progress=42.0)
        self.hub.log(f"[Bước 3/5] Vẽ khung hình mở đầu Imagen cho {len(shots)} shot...", level="info", film_id=film_id)

        pending: list[tuple[dict[str, Any], int, Path]] = []
        for idx, sh in enumerate(shots):
            self._check_stop(film_id, stop_ev)
            shot_num = int(sh.get("shot_num") or (int(sh.get("idx", idx)) + 1))
            if only_shot_num is not None and shot_num != only_shot_num:
                continue
            cur_fp = str(sh.get("frame_path") or "").strip()
            out_fp = frames_dir / f"shot_{shot_num:02d}_frame.png"
            if not force and cur_fp and Path(cur_fp).is_file() and Path(cur_fp).stat().st_size > 0:
                continue
            pending.append((sh, shot_num, out_fp))

        workers = int(settings.get("parallel_workers") or 1)
        total_pending = max(1, len(pending))
        done_count = 0
        progress_lock = asyncio.Lock()
        scenes_by_num = {int(s.get("scene_num") or 1): s for s in (bible.get("scenes") or [])}
        film_refs = list(film.get("refs") or [])
        max_refs = max(1, min(6, int(self.db.get_settings().get("max_ingredients") or 4)))

        async def _run_frame_job(sh: dict[str, Any], shot_num: int, out_fp: Path) -> None:
            nonlocal done_count
            self._check_stop(film_id, stop_ev)
            sc_obj = scenes_by_num.get(int(sh.get("scene_num") or 1))
            runtime_slots = self._plan_shot_ref_slots(
                sh, bible, sc_obj, film_refs, max_refs=max_refs, require_existing_files=True
            )
            shot_refs = (
                [Path(s["image_path"]) for s in runtime_slots]
                if runtime_slots
                else self._collect_shot_refs(sh, ref_map, max_refs=max_refs, scene=sc_obj)
            )
            frame_prompt = str(sh.get("frame_prompt") or "").strip()
            if runtime_slots and (not frame_prompt or "use the " not in frame_prompt.lower()):
                frame_prompt = build_flow_frame_prompt(
                    sh, bible, sc_obj, ordinal_refs=runtime_slots
                )
            elif not frame_prompt:
                frame_prompt = str(sh.get("action") or f"Shot {shot_num}")
            saved_fp = await self._generate_image(
                frame_prompt,
                out_fp,
                aspect_ratio=ratio,
                ref_images=shot_refs or None,
            )
            updated_sh = self.db.update_shot(int(sh["id"]), frame_path=str(saved_fp), status="frame_ready", error="")
            async with progress_lock:
                done_count += 1
                prog = 42.0 + 23.0 * (done_count / total_pending)
                self.db.update_film(film_id, step="frames", progress=round(prog, 1))
            self.hub.publish("shot_updated", {"film_id": film_id, "shot_id": int(sh["id"]), "shot": updated_sh})
            self.hub.publish("film_progress", {"film_id": film_id, "step": "frames", "progress": round(prog, 1)})

        if only_shot_num is None and workers > 1 and len(pending) > 1:
            sem = asyncio.Semaphore(workers)

            async def _bounded_frame(item: tuple[dict[str, Any], int, Path]) -> None:
                async with sem:
                    await _run_frame_job(*item)

            await asyncio.gather(*(_bounded_frame(it) for it in pending))
        else:
            for item in pending:
                await _run_frame_job(*item)

        self.db.update_film(film_id, step="frames", progress=65.0)

    # ------------------------------------------------------------------
    # Stage 4: Veo 8s Spoken Dialogue Clips + Speech/Voice QC + Auto-Retake
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_speaker_meta(sh: dict[str, Any], bible: dict[str, Any]) -> tuple[str, str]:
        """Return (speaker_name, expected_gender) for the primary speaker of `sh`."""
        lines = [ln for ln in (sh.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
        if not lines:
            return ("", "")
        raw_spk = str(lines[0].get("speaker") or "").strip()
        if not raw_spk:
            return ("", "")
        spk_low = raw_spk.lower()
        spk_slug = slugify_vi(spk_low, "")
        for ch in bible.get("characters") or []:
            if not isinstance(ch, dict):
                continue
            cname = str(ch.get("name") or "").strip()
            cid = str(ch.get("id") or "").strip()
            if (
                spk_low in (cname.lower(), cid.lower())
                or (spk_slug and spk_slug in (slugify_vi(cname, ""), slugify_vi(cid, "")))
            ):
                gender = str(ch.get("gender") or "").strip().lower()
                return (cname or raw_spk, gender if gender in ("male", "female") else "")
        return (raw_spk, "")

    @staticmethod
    def _evaluate_speech_qc(
        clip_path: Path,
        expected_lines: list[dict[str, Any]] | None,
        *,
        expected_gender: str = "",
        speaker_name: str = "",
        character_voiceprints: dict[str, list[float]] | None = None,
        asr_mode: str = "acoustic",
        is_mock: bool = False,
    ) -> dict[str, Any]:
        fn = evaluate_clip_speech_qc
        if fn is None:
            from .speech_qc import evaluate_clip_speech_qc as _late_qc
            fn = _late_qc
        return fn(
            clip_path,
            expected_lines,
            expected_gender=expected_gender,
            speaker_name=speaker_name,
            character_voiceprints=character_voiceprints,
            asr_mode=asr_mode,
            is_mock=is_mock,
        )

    async def _stage_clips(
        self,
        film_id: int,
        stop_ev: threading.Event,
        *,
        force: bool = False,
        only_shot_num: int | None = None,
    ) -> None:
        self._check_stop(film_id, stop_ev)
        film = self._require_film(film_id)
        settings = self._normalize_film_settings(film.get("settings"))
        bible = film.get("bible") or {}
        ratio = str(bible.get("aspect_ratio") or settings["aspect_ratio"])

        clips_dir = self._film_dir(film) / "02_clip_thoai_veo"
        clips_dir.mkdir(parents=True, exist_ok=True)

        ref_map: dict[str, Path] = {}
        for r in film.get("refs") or []:
            ip = str(r.get("image_path") or "").strip()
            if ip and Path(ip).is_file():
                ref_map[str(r.get("id"))] = Path(ip)
                ref_map[str(r.get("name", "")).strip().lower()] = Path(ip)

        shots = self.db.get_shots(film_id)
        self.db.update_film(film_id, step="clips", progress=66.0)
        self.hub.log(f"[Bước 4/5] Quay video thoại tiếng Việt Veo cho {len(shots)} shot...", level="info", film_id=film_id)

        raw_series_vps = settings.get("series_voiceprints") if isinstance(settings.get("series_voiceprints"), dict) else {}
        raw_film_vps = film.get("voiceprints") if isinstance(film.get("voiceprints"), dict) else {}
        raw_vps = {**raw_series_vps, **raw_film_vps}
        character_voiceprints: dict[str, list[float]] = {
            str(k): [float(x) for x in v]
            for k, v in raw_vps.items()
            if isinstance(v, (list, tuple)) and v
        }
        vp_lock = asyncio.Lock()

        is_mock = str(self.db.get_settings().get("mode") or "").strip().lower() == "mock"
        qc_enabled = bool(settings.get("speech_qc_enabled", True))
        max_takes = max(1, int(settings.get("max_clip_takes") or 3))
        asr_mode = str(settings.get("qc_asr_mode") or "acoustic")

        pending: list[tuple[dict[str, Any], int, Path]] = []
        for idx, sh in enumerate(shots):
            self._check_stop(film_id, stop_ev)
            shot_num = int(sh.get("shot_num") or (int(sh.get("idx", idx)) + 1))
            if only_shot_num is not None and shot_num != only_shot_num:
                continue
            cur_cp = str(sh.get("clip_path") or "").strip()
            out_cp = clips_dir / f"shot_{shot_num:02d}_clip.mp4"
            if not force and cur_cp and Path(cur_cp).is_file() and Path(cur_cp).stat().st_size > 0:
                continue
            pending.append((sh, shot_num, out_cp))

        workers = int(settings.get("parallel_workers") or 1)
        total_pending = max(1, len(pending))
        done_count = 0
        progress_lock = asyncio.Lock()
        global_settings = self.db.get_settings()
        ref_mode = str(global_settings.get("video_ref_mode") or "ingredients").strip().lower()
        max_refs = max(1, min(6, int(global_settings.get("max_ingredients") or 4)))
        scenes_by_num = {int(s.get("scene_num") or 1): s for s in (bible.get("scenes") or [])}
        film_refs = list(film.get("refs") or [])

        async def _run_clip_job(sh: dict[str, Any], shot_num: int, out_cp: Path) -> None:
            nonlocal done_count
            self._check_stop(film_id, stop_ev)
            sc_obj = scenes_by_num.get(int(sh.get("scene_num") or 1))
            first_frame = Path(sh["frame_path"]) if sh.get("frame_path") and Path(sh["frame_path"]).is_file() else None
            runtime_slots = self._plan_shot_ref_slots(
                sh, bible, sc_obj, film_refs, max_refs=max_refs, require_existing_files=True
            )
            shot_refs = (
                [Path(s["image_path"]) for s in runtime_slots]
                if runtime_slots
                else self._collect_shot_refs(sh, ref_map, max_refs=max_refs, scene=sc_obj)
            )

            # Prefer Ingredients-to-Video in 'auto' mode whenever shot_refs exist so Flow
            # reuses project assets reliably without hitting local upload_file path limits.
            prefer_frame_mode = (ref_mode == "frames") or (ref_mode == "auto" and not shot_refs)
            if prefer_frame_mode and first_frame is not None:
                shot_use_first = True
                shot_first_frame: Path | None = first_frame
                shot_upload_refs: list[Path] | None = None
                effective_ordinal: list[dict[str, Any]] = [{"kind": "frame", "name": f"Shot {shot_num}"}]
            elif shot_refs:
                shot_use_first = False
                shot_first_frame = None
                shot_upload_refs = shot_refs
                effective_ordinal = runtime_slots
            elif first_frame is not None:
                shot_use_first = True
                shot_first_frame = first_frame
                shot_upload_refs = None
                effective_ordinal = [{"kind": "frame", "name": f"Shot {shot_num}"}]
            else:
                shot_use_first = False
                shot_first_frame = None
                shot_upload_refs = None
                effective_ordinal = []

            raw_clip_p = str(sh.get("clip_prompt") or "").strip()
            raw_veo_p = str(sh.get("veo_prompt") or "").strip()
            if not raw_clip_p or raw_clip_p == raw_veo_p:
                base_prompt = build_flow_veo_clip_prompt(
                    sh,
                    bible,
                    sc_obj,
                    ordinal_refs=effective_ordinal or None,
                    use_first_frame=shot_use_first,
                )
            else:
                base_prompt = raw_clip_p

            dur_sec = int(round(float(sh.get("duration_sec") or 8)))
            spk_name, spk_gender = self._resolve_speaker_meta(sh, bible)

            best_rank: tuple[int, float] = (-1, -1.0)
            best_path: Path | None = None
            best_qc: dict[str, Any] = {"passed": True, "qa_score": 100.0, "reason": "skipped", "stray_speech": False}

            last_motion_failed = False
            for take_idx in range(1, max_takes + 1):
                self._check_stop(film_id, stop_ev)
                use_temp = max_takes > 1 or qc_enabled
                cand_cp = (clips_dir / f"shot_{shot_num:02d}_take_{take_idx}.mp4") if use_temp else out_cp
                if take_idx == 1:
                    attempt_prompt = base_prompt
                elif last_motion_failed:
                    attempt_prompt = (
                        f"{base_prompt} [TAKE {take_idx} LIVING PERFORMANCE LOCK]: "
                        f"Preserve planned camera geometry (NEVER inject unscripted zoom or push-in); "
                        f"emphasize clear natural living actor performance (breathing, eye blinks, head turn, hand movement, posture shift); NEVER freeze like a still photo."
                    )
                else:
                    gender_hint = f"{spk_gender} " if spk_gender else ""
                    attempt_prompt = (
                        f"{base_prompt} [TAKE {take_idx} VOICE CLARITY LOCK]: "
                        f"Ensure clear, audible {gender_hint}Vietnamese spoken dialogue on screen with crisp lip-sync from start."
                    )

                saved_cp = Path(
                    await self._generate_clip(
                        attempt_prompt,
                        cand_cp,
                        aspect_ratio=ratio,
                        first_frame=shot_first_frame,
                        ref_images=shot_upload_refs,
                        duration_sec=dur_sec,
                    )
                )

                if qc_enabled:
                    async with vp_lock:
                        vp_snap = {k: list(v) for k, v in character_voiceprints.items()}
                    qc = await asyncio.to_thread(
                        self._evaluate_speech_qc,
                        saved_cp,
                        sh.get("lines") or [],
                        expected_gender=spk_gender,
                        speaker_name=spk_name,
                        character_voiceprints=vp_snap,
                        asr_mode=asr_mode,
                        is_mock=is_mock,
                    )
                    if not is_mock and evaluate_clip_motion_qc is not None:
                        ks_sh = sh.get("katz_staging") if isinstance(sh.get("katz_staging"), dict) else {}
                        sh_move_hint = str(sh.get("movement_id") or sh.get("camera") or sh.get("camera_movement") or "").strip() or None
                        vqc = await asyncio.to_thread(
                            evaluate_clip_motion_qc,
                            saved_cp,
                            expected_duration_sec=float(dur_sec),
                            movement_id=sh_move_hint,
                            mobile_staging=bool(ks_sh.get("mobile_staging", False)),
                        )
                        qc["motion_delta"] = vqc.get("motion_delta", 0.0)
                        qc["visual_status"] = vqc.get("status", "ok")
                        if not vqc.get("passed", True):
                            last_motion_failed = True
                            qc["passed"] = False
                            qc["qa_score"] = min(float(qc.get("qa_score") or 100.0), 40.0)
                            qc["reason"] = f"{qc.get('reason', '')} | {vqc.get('reason', 'static_risk')}".strip(" |")
                        else:
                            last_motion_failed = False
                else:
                    qc = {"passed": True, "qa_score": 100.0, "reason": "qc_disabled", "stray_speech": False, "voiceprint": []}

                rank = (1 if qc.get("passed") else 0, float(qc.get("qa_score") or 0.0))
                if rank > best_rank or best_path is None:
                    best_rank = rank
                    best_path = saved_cp
                    best_qc = dict(qc)

                if qc.get("passed"):
                    break
                if take_idx < max_takes:
                    self.hub.log(
                        f"[QC Auto-Retake] Cảnh #{shot_num} chưa đạt ({qc.get('reason', 'fail')}, {qc.get('qa_score', 0)}đ) — tự động quay lại lần {take_idx + 1}/{max_takes}...",
                        level="warn",
                        film_id=film_id,
                    )

            assert best_path is not None
            if best_path.resolve() != out_cp.resolve():
                shutil.copy2(best_path, out_cp)
            for leftover in clips_dir.glob(f"shot_{shot_num:02d}_take_*.mp4"):
                try:
                    if leftover.resolve() != out_cp.resolve():
                        leftover.unlink(missing_ok=True)
                except OSError:
                    pass

            if best_qc.get("passed") and spk_name and best_qc.get("voiceprint"):
                async with vp_lock:
                    character_voiceprints.setdefault(spk_name, [float(x) for x in best_qc["voiceprint"]])

            updated_sh = self.db.update_shot(
                int(sh["id"]),
                clip_path=str(out_cp),
                qc=best_qc,
                status="done",
                error="",
            )
            async with progress_lock:
                done_count += 1
                prog = 66.0 + 22.0 * (done_count / total_pending)
                self.db.update_film(film_id, step="clips", progress=round(prog, 1))
            self.hub.publish("shot_updated", {"film_id": film_id, "shot_id": int(sh["id"]), "shot": updated_sh})
            self.hub.publish("film_progress", {"film_id": film_id, "step": "clips", "progress": round(prog, 1)})

        if only_shot_num is None and workers > 1 and len(pending) > 1:
            sem = asyncio.Semaphore(workers)

            async def _bounded_clip(item: tuple[dict[str, Any], int, Path]) -> None:
                async with sem:
                    await _run_clip_job(*item)

            await asyncio.gather(*(_bounded_clip(it) for it in pending))
        else:
            for item in pending:
                await _run_clip_job(*item)

        self.db.update_film(film_id, voiceprints=character_voiceprints, step="clips", progress=88.0)

    async def batch_regenerate_shots(
        self,
        film_id: int,
        shot_ids: list[int],
        stage: str = "clips",
        ai_rewrite: bool = False,
    ) -> _DualDict:
        """Selectively rewrite (policy-safe) and/or regenerate frames/clips for chosen shots."""
        fid = int(film_id)
        film = self.db.get_film(fid)
        if film is None:
            raise KeyError(f"Không tìm thấy phim #{fid}")

        wanted = {int(x) for x in (shot_ids or []) if x is not None}
        all_shots = self.db.get_shots(fid)
        targets = [
            sh
            for idx, sh in enumerate(all_shots)
            if int(sh["id"]) in wanted or int(sh.get("shot_num") or (int(sh.get("idx", idx)) + 1)) in wanted
        ]
        if not targets:
            raise ValueError("Chưa chọn cảnh hợp lệ để tạo lại.")

        req_stage = str(stage or "clips").strip().lower()
        stop_ev = threading.Event()
        with self._lock:
            self._stop_flags[fid] = stop_ev

        self.db.update_film(fid, status="running", step="batch_regen", error="")
        self.hub.publish("film_progress", {"film_id": fid, "step": "batch_regen", "progress": 50.0})

        try:
            bible = film.get("bible") if isinstance(film.get("bible"), dict) else {}
            if ai_rewrite:
                scenes_by_num = {int(s.get("scene_num") or 1): s for s in (bible.get("scenes") or []) if isinstance(s, dict)}
                for sh in targets:
                    self._check_stop(fid, stop_ev)
                    shot_num = int(sh.get("shot_num") or (int(sh.get("idx", 0)) + 1))
                    rewritten: dict[str, Any] | None = None
                    try:
                        rw_prompt = build_policy_safe_rewrite_prompt(sh, bible, str(sh.get("error") or ""))
                        cand = await self._ask_json(rw_prompt, schema_hint="shot_rewrite")
                        if isinstance(cand, dict) and str(cand.get("action") or "").strip():
                            merged = {**sh, **cand}
                            if not isinstance(cand.get("lines"), list):
                                merged["lines"] = sh.get("lines") or []
                            rewritten = sanitize_shot_for_policy(merged, bible)
                    except Exception:
                        rewritten = None

                    if rewritten is None:
                        rewritten = sanitize_shot_for_policy(sh, bible)

                    sc_obj = scenes_by_num.get(int(rewritten.get("scene_num") or 1))
                    ordinal_slots = self._plan_shot_ref_slots(rewritten, bible, sc_obj, film.get("refs"), max_refs=4)
                    fp = build_flow_frame_prompt(rewritten, bible, sc_obj, ordinal_refs=ordinal_slots or None)
                    vp = build_flow_veo_clip_prompt(rewritten, bible, sc_obj, ordinal_refs=ordinal_slots or None)
                    updated_sh = self.db.update_shot(
                        int(sh["id"]),
                        beat_type=rewritten.get("beat_type", sh.get("beat_type", "dialogue")),
                        camera=rewritten.get("camera", sh.get("camera", "")),
                        camera_move=rewritten.get("camera_move", rewritten.get("camera", "")),
                        framing=rewritten.get("framing", sh.get("framing", "")),
                        action=rewritten.get("action", ""),
                        emotion=rewritten.get("emotion", ""),
                        lines=rewritten.get("lines") or [],
                        dialogue_text=rewritten.get("dialogue_text", ""),
                        frame_prompt=fp,
                        clip_prompt=vp,
                        veo_prompt=vp,
                        error="",
                    )
                    self.hub.publish("shot_updated", {"film_id": fid, "shot_id": int(sh["id"]), "shot": updated_sh})
                self.hub.log(f"[Phim #{fid}] Đã AI viết lại {len(targets)} cảnh theo chuẩn an toàn.", level="info", film_id=fid)

            for sh in targets:
                self._check_stop(fid, stop_ev)
                shot_num = int(sh.get("shot_num") or (int(sh.get("idx", 0)) + 1))
                if req_stage in ("frames", "both", "all"):
                    await self._stage_frames(fid, stop_ev, force=True, only_shot_num=shot_num)
                if req_stage in ("clips", "both", "all"):
                    await self._stage_clips(fid, stop_ev, force=True, only_shot_num=shot_num)

            done_status = "completed" if self.get_final_video_path(fid) else "ready"
            self.db.update_film(fid, status=done_status, step="done", progress=100.0, error="")
            detail = self.get_detail(fid)
            assert detail is not None
            self.hub.log(f"[Phim #{fid}] Hoàn tất tạo lại {len(targets)} cảnh đã chọn ({req_stage}).", level="info", film_id=fid)
            self.hub.publish("film_updated", {"film_id": fid, "film": detail})
            return _DualDict(detail)

        except PipelineStoppedError:
            self.db.update_film(fid, status="stopped", error="")
            self.hub.publish("film_stopped", {"film_id": fid})
            detail = self.get_detail(fid)
            return _DualDict(detail or {"ok": False, "status": "stopped"})
        except Exception as exc:
            self.db.update_film(fid, status="error", error=str(exc))
            self.hub.publish("film_error", {"film_id": fid, "error": str(exc)})
            raise

    # ------------------------------------------------------------------
    # Stage 5: FFmpeg + Pillow + NumPy Post-Production Assembly (03_thanh_pham)
    # ------------------------------------------------------------------

    async def _stage_render(self, film_id: int, stop_ev: threading.Event) -> None:
        self._check_stop(film_id, stop_ev)
        film = self._require_film(film_id)
        settings = self._normalize_film_settings(film.get("settings"))
        bible = film.get("bible") or {}
        shots = self.db.get_shots(film_id)

        fdir = self._film_dir(film)
        master_dir = fdir / "03_thanh_pham"
        master_dir.mkdir(parents=True, exist_ok=True)
        slug = str(film.get("slug") or slugify(film.get("name", "phim"), fallback="phim"))

        final_mp4 = master_dir / f"{slug}_master.mp4"
        final_srt = master_dir / f"{slug}_master.srt"
        hook_mp4 = master_dir / f"{slug}_hook_3s.mp4"

        self.db.update_film(film_id, step="render", progress=90.0)
        self.hub.log(f"[Bước 5/5] Đang dựng phim thành phẩm MP4 + nhạc nền BGM + phụ đề .SRT...", level="info", film_id=film_id)
        self.hub.publish("film_progress", {"film_id": film_id, "step": "render", "progress": 90.0})

        ratio = str(bible.get("aspect_ratio") or settings["aspect_ratio"])
        resolution = str(settings.get("resolution") or "720p")
        cold_open = bool(settings.get("cold_open", True))
        burn_subtitles = bool(settings.get("burn_subtitles", True))
        tight_cut = bool(settings.get("tight_cut", False))
        drama_speed = float(settings.get("drama_speed") or 1.05)
        bgm_mood = str(bible.get("bgm_mood") or settings.get("bgm_mood") or "warm")
        music_mode = str(settings.get("music_mode") or "procedural")
        hook_shot_num = bible.get("hook_shot_num")

        recap_path_str = str(film.get("recap_path") or settings.get("recap_path") or "").strip()
        recap_clip = Path(recap_path_str) if recap_path_str and Path(recap_path_str).is_file() else None
        next_episode = settings.get("next_episode") if isinstance(settings.get("next_episode"), dict) else None
        series_title = str(bible.get("series_title") or settings.get("series_title") or "")
        ep_num = film.get("episode_num") or bible.get("episode_num")
        ep_title = str(settings.get("episode_title") or bible.get("title") or film.get("name") or "")

        saved_hook_str = ""
        if cold_open and len(shots) >= 2:
            picked = pick_cold_open_shot(shots)
            hook_sh = next(
                (s for s in shots if hook_shot_num and int(s.get("shot_num") or (int(s.get("idx", 0)) + 1)) == int(hook_shot_num)),
                picked["shot"] if picked else shots[-1],
            )
            if hook_sh.get("clip_path") and Path(hook_sh["clip_path"]).is_file():
                hook_kwargs: dict[str, Any] = {"duration_sec": 3.0, "aspect_ratio": ratio}
                if "resolution" in inspect.signature(make_hook).parameters:
                    hook_kwargs["resolution"] = resolution
                await asyncio.to_thread(
                    make_hook,
                    Path(hook_sh["clip_path"]),
                    hook_mp4,
                    **hook_kwargs,
                )
                saved_hook_str = str(hook_mp4)

        custom_bgm = str(settings.get("custom_bgm_path") or "").strip()
        bgm_wav_arg: Path | None = None
        saved_bgm_str = ""
        if music_mode in ("none", "off", "mute"):
            bgm_wav_arg = None
            saved_bgm_str = ""
        elif custom_bgm and Path(custom_bgm).is_file():
            bgm_wav_arg = Path(custom_bgm)
            saved_bgm_str = custom_bgm
        else:
            bgm_out = master_dir / f"{slug}_bgm.wav"
            est_dur = sum(float(s.get("duration_sec") or 8.0) for s in shots) + 8.0
            await asyncio.to_thread(compose_bgm_wav, bgm_out, duration_sec=est_dur, mood=bgm_mood)
            bgm_wav_arg = bgm_out
            saved_bgm_str = str(bgm_out)

        assemble_sig = inspect.signature(assemble_film_mp4).parameters
        assemble_kwargs: dict[str, Any] = {
            "title": str(bible.get("title") or film["name"]),
            "subtitle": str(bible.get("logline") or "")[:110],
            "series_title": series_title,
            "episode_num": int(ep_num) if ep_num is not None else None,
            "episode_title": ep_title,
            "aspect_ratio": ratio,
            "make_hook": cold_open,
            "hook_shot_num": int(hook_shot_num) if hook_shot_num is not None else None,
            "recap_clip": recap_clip,
            "next_episode": next_episode,
            "bgm_mood": bgm_mood,
            "music_mode": music_mode,
            "drama_speed": drama_speed,
            "srt_path": final_srt,
            "characters": bible.get("characters") or film.get("cast") or [],
        }
        if "bgm_wav_path" in assemble_sig and bgm_wav_arg is not None:
            assemble_kwargs["bgm_wav_path"] = bgm_wav_arg
        if "resolution" in assemble_sig:
            assemble_kwargs["resolution"] = resolution
        if "burn_subtitles" in assemble_sig:
            assemble_kwargs["burn_subtitles"] = burn_subtitles
        if "tight_cut" in assemble_sig:
            assemble_kwargs["tight_cut"] = tight_cut
        if "work_dir" in assemble_sig:
            assemble_kwargs["work_dir"] = fdir / "_render_work"
        if "allow_ken_burns_fallback" in assemble_sig:
            assemble_kwargs["allow_ken_burns_fallback"] = bool(settings.get("allow_ken_burns_fallback", False))
        if "include_title_card" in assemble_sig:
            assemble_kwargs["include_title_card"] = bool(settings.get("include_title_card", True))
        if "include_narrative_cards" in assemble_sig:
            assemble_kwargs["include_narrative_cards"] = bool(settings.get("include_narrative_cards", False))
        if "loudness_platform" in assemble_sig and settings.get("loudness_platform"):
            assemble_kwargs["loudness_platform"] = str(settings["loudness_platform"])
        if "loudness_target_lufs" in assemble_sig and settings.get("loudness_target_lufs") is not None:
            assemble_kwargs["loudness_target_lufs"] = float(settings["loudness_target_lufs"])

        await asyncio.to_thread(
            assemble_film_mp4,
            shots,
            final_mp4,
            **assemble_kwargs,
        )

        self.db.update_film(
            film_id,
            final_video_path=str(final_mp4),
            srt_path=str(final_srt),
            hook_path=saved_hook_str,
            bgm_path=saved_bgm_str,
            step="render",
            progress=100.0,
        )
        self.hub.publish("film_progress", {"film_id": film_id, "step": "render", "progress": 100.0})

    # ------------------------------------------------------------------
    # V3 10-Stage Orchestration, Gate Enforcement & Crash Resume
    # ------------------------------------------------------------------

    @staticmethod
    def _v3_normalize_stage(stage_key: str) -> str:
        raw = str(stage_key or "").strip()
        aliases = {
            "stage_06_assets": "stage_06_refs_frames",
            "stage_6_assets": "stage_06_refs_frames",
            "stage_08_qc": "stage_08_multimodal_qc",
            "stage_8_qc": "stage_08_multimodal_qc",
        }
        return normalize_stage_name(aliases.get(raw.lower(), raw))

    @staticmethod
    def _v3_ordered_stage_names() -> list[str]:
        return sorted(STAGE_ORDER.keys(), key=lambda k: int(STAGE_ORDER[k]))

    @staticmethod
    def _v3_dims_for_settings(settings: dict[str, Any]) -> tuple[int, int]:
        ratio = str(settings.get("aspect_ratio") or "16:9").strip()
        is_1080 = str(settings.get("resolution") or "720p").strip().lower() == "1080p"
        if ratio == "9:16":
            return (1080, 1920) if is_1080 else (720, 1280)
        if ratio == "1:1":
            return (1080, 1080) if is_1080 else (720, 720)
        return (1920, 1080) if is_1080 else (1280, 720)

    def _v3_sync_stage(
        self,
        film_id: int,
        stage_name: str,
        target_status: str,
        *,
        actor: str = "system",
        reason: str = "",
        allow_override: bool = False,
        blocked_reason: str = "",
        error_message: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.db.ensure_film_stage_states(film_id)
        try:
            res = self.db.transition_stage_state(
                film_id,
                stage_name,
                target_status,
                actor=actor,
                reason=reason,
                allow_override=allow_override,
                blocked_reason=blocked_reason,
                error_message=error_message,
                metadata=metadata,
            )
            self.hub.publish(
                "v3_stage_updated",
                {"film_id": film_id, "stage_name": stage_name, "status": target_status},
            )
            return res
        except Exception:
            cur = self.db.get_stage_state(film_id, stage_name) or {}
            merged_meta = dict(cur.get("metadata") or {})
            if metadata:
                merged_meta.update(metadata)
            return self.db.upsert_stage_state(
                film_id,
                stage_name,
                status=target_status,
                blocked_reason=blocked_reason,
                error_message=error_message or reason,
                metadata=merged_meta,
            )

    def get_v3_overview(self, film_id: int) -> _DualDict:
        """Return complete V3 10-stage overview, graph artifacts, QC reports & approvals."""
        fid = int(film_id)
        film = self._require_film(fid)
        self.db.ensure_film_stage_states(fid)
        enriched = self._enrich_film(film, include_shots=True)
        settings = dict(enriched.get("settings") or {})
        mode_cfg = get_pipeline_mode_config(str(settings.get("pipeline_mode") or "short_film"), strict=False)

        raw_stages = self.db.list_stage_states(fid, auto_init=True)
        by_name = {str(s["stage_name"]): dict(s) for s in raw_stages}
        ordered_stages: list[dict[str, Any]] = []
        for s_name in self._v3_ordered_stage_names():
            st = dict(by_name.get(s_name) or {"film_id": fid, "stage_name": s_name, "status": "NOT_STARTED"})
            spec = STAGE_SPECS.get(s_name)
            st["spec"] = spec.to_dict() if spec is not None else {}
            ordered_stages.append(st)

        gen_jobs = self.db.list_generation_jobs(film_id=fid)
        attempts_by_shot: dict[int, list[dict[str, Any]]] = {}
        jobs_by_shot: dict[int, list[dict[str, Any]]] = {}
        for job in gen_jobs:
            sid = job.get("shot_id")
            if sid is not None:
                s_id = int(sid)
                atts = self.db.list_generation_attempts(int(job["id"]))
                job_copy = dict(job)
                job_copy["attempts"] = atts
                jobs_by_shot.setdefault(s_id, []).append(job_copy)
                attempts_by_shot.setdefault(s_id, []).extend(atts)

        qc_reports = self.db.list_qc_reports(fid)
        qc_by_shot: dict[int, list[dict[str, Any]]] = {}
        master_reports: list[dict[str, Any]] = []
        for rep in qc_reports:
            if str(rep.get("stage_name") or "") == "stage_10_final_master":
                master_reports.append(rep)
            if rep.get("shot_id") is not None:
                qc_by_shot.setdefault(int(rep["shot_id"]), []).append(rep)

        shots_v3: list[dict[str, Any]] = []
        for sh in enriched.get("shots") or []:
            sh_copy = dict(sh)
            s_id = int(sh_copy["id"])
            elig_info = can_include_in_master(self.db, fid, s_id, allow_missing_report=True)
            sh_copy["master_eligible"] = bool(elig_info.get("allowed"))
            sh_copy["master_gate_reason"] = str(elig_info.get("reason") or "")
            sh_copy["generation_jobs"] = jobs_by_shot.get(s_id, [])
            sh_copy["attempts"] = attempts_by_shot.get(s_id, [])
            sh_copy["qc_reports"] = qc_by_shot.get(s_id, [])
            shots_v3.append(sh_copy)

        render_jobs = self.db.list_render_jobs(fid)
        latest_validation = None
        if render_jobs and isinstance(render_jobs[-1].get("master_qc"), dict) and render_jobs[-1]["master_qc"]:
            latest_validation = render_jobs[-1]["master_qc"]
        elif master_reports:
            latest_validation = master_reports[-1]

        return _DualDict(
            {
                "ok": True,
                "film": enriched,
                "pipeline_mode": mode_cfg.mode,
                "mode_config": mode_cfg.to_dict(),
                "concept_locked": bool(is_concept_locked(self.db, fid)),
                "active_version": self.db.get_active_film_version(fid),
                "versions": self.db.list_film_versions(fid),
                "stage_states": ordered_stages,
                "progress_v3": compute_film_progress_from_stages(ordered_stages),
                "acts": self.db.list_acts(fid),
                "sequences": self.db.list_sequences(fid),
                "scenes": self.db.list_scenes(fid),
                "shots": shots_v3,
                "characters": self.db.list_characters(film_id=fid),
                "character_states": self.db.list_character_states(fid),
                "locations": self.db.list_locations(film_id=fid),
                "props": self.db.list_props(film_id=fid),
                "reference_assets": self.db.list_reference_assets(film_id=fid),
                "storyboard_assets": self.db.list_storyboard_assets(fid),
                "generation_jobs": gen_jobs,
                "qc_reports": qc_reports,
                "approval_records": self.db.list_approval_records(fid),
                "render_jobs": render_jobs,
                "artifact_manifests": self.db.list_artifact_manifests(film_id=fid),
                "master_validation": latest_validation,
                "release_status": self.get_release_status_v4(fid),
                "loudness_presets": dict(LOUDNESS_PRESETS),
                "models": {k: vars(v) for k, v in MODEL_CAPABILITIES.items()},
            }
        )

    def set_pipeline_mode(
        self,
        film_id: int,
        mode: str,
        *,
        settings_patch: dict[str, Any] | None = None,
    ) -> _DualDict:
        """Select V3 pipeline mode (short_film / feature_film / series_episode)."""
        fid = int(film_id)
        film = self._require_film(fid)
        mode_cfg = get_pipeline_mode_config(mode, strict=True)
        patch = dict(settings_patch or {})
        patch["pipeline_mode"] = mode_cfg.mode
        patch["pipeline_version"] = "v3"
        updated = self.update_settings(fid, patch)
        active = self.db.get_active_film_version(fid)
        if active is not None:
            self.db.update_film_version(int(active["id"]), pipeline_mode=mode_cfg.mode)
        self.hub.publish("film_updated", {"film_id": fid, "pipeline_mode": mode_cfg.mode})
        return _DualDict(
            {
                "ok": True,
                "film_id": fid,
                "pipeline_mode": mode_cfg.mode,
                "mode_config": mode_cfg.to_dict(),
                "film": dict(updated),
            }
        )

    def update_concept_v3(self, film_id: int, payload: dict[str, Any] | None = None) -> _DualDict:
        """Draft or edit Stage 01 Concept & optionally lock it with a human director actor."""
        fid = int(film_id)
        film = self._require_film(fid)
        self.db.ensure_film_stage_states(fid)
        body = dict(payload or {})
        actor = str(body.pop("actor", "director") or "director").strip() or "director"
        reason = str(body.pop("reason", "Concept updated by director") or "Concept updated by director").strip()
        lock_now = self._parse_bool(body.pop("lock", False), False)
        regenerate = self._parse_bool(body.pop("regenerate", False), False)
        edit_only = self._parse_bool(body.pop("edit_only", False), False)

        settings = dict(film.get("settings") or {})
        cfg_patch: dict[str, Any] = {"pipeline_version": "v3"}
        for key in (
            "pipeline_mode",
            "visual_style",
            "aspect_ratio",
            "resolution",
            "video_model",
            "image_model",
            "include_title_card",
            "include_narrative_cards",
            "loudness_platform",
            "loudness_target_lufs",
        ):
            if key in body and body[key] is not None:
                cfg_patch[key] = body[key]
        if body.get("idea"):
            cfg_patch["idea"] = str(body["idea"]).strip()
        if body.get("duration_min") is not None:
            cfg_patch["minutes"] = float(body["duration_min"])
        elif body.get("minutes") is not None:
            cfg_patch["minutes"] = float(body["minutes"])
        self.update_settings(fid, cfg_patch)

        film = self._require_film(fid)
        settings = dict(film.get("settings") or {})
        active = self.db.get_active_film_version(fid)

        if active is None or regenerate or (body.get("idea") and not edit_only):
            idea_txt = str(body.get("idea") or settings.get("idea") or film.get("name") or "").strip()
            mode_val = str(body.get("pipeline_mode") or settings.get("pipeline_mode") or "short_film")
            dur_val = float(body.get("duration_min") or body.get("minutes") or settings.get("minutes") or 2.0)
            explicit_overrides = dict(body.get("overrides") or {})
            reserved = {
                "idea",
                "genre",
                "duration_min",
                "minutes",
                "audience",
                "visual_style",
                "complexity",
                "language",
                "region",
                "accent",
                "pipeline_mode",
                "title",
                "overrides",
                "aspect_ratio",
                "resolution",
                "video_model",
                "image_model",
                "include_title_card",
                "include_narrative_cards",
                "loudness_platform",
                "loudness_target_lufs",
            }
            for k, v in body.items():
                if k not in reserved and v is not None:
                    explicit_overrides[k] = v
            design_concept(
                idea_txt,
                genre=str(body.get("genre") or settings.get("genre") or "Chính kịch điện ảnh"),
                duration_min=dur_val,
                audience=str(body.get("audience") or settings.get("audience") or "Khán giả trưởng thành (16+)"),
                visual_style=str(body.get("visual_style") or settings.get("visual_style") or ""),
                complexity=str(body.get("complexity") or settings.get("complexity") or "medium"),
                language=str(body.get("language") or settings.get("language") or "vi"),
                region=str(body.get("region") or settings.get("region") or ""),
                accent=str(body.get("accent") or settings.get("accent") or ""),
                pipeline_mode=mode_val,
                title=str(body.get("title") or film.get("name") or ""),
                overrides=explicit_overrides or None,
                db=self.db,
                film_id=fid,
                series_id=film.get("series_id"),
                episode_num=film.get("episode_num"),
            )
        else:
            edit_concept(self.db, fid, body, actor=actor, reason=reason)

        if lock_now:
            lock_concept(self.db, fid, actor=actor, reason=reason)

        version_row = self.db.get_active_film_version(fid)
        return _DualDict(
            {
                "ok": True,
                "film_id": fid,
                "concept_locked": bool(is_concept_locked(self.db, fid)),
                "concept": version_row,
            }
        )

    def lock_concept_v3(
        self,
        film_id: int,
        *,
        actor: str = "director",
        reason: str = "Director approved and locked story concept",
        version_id: int | None = None,
    ) -> _DualDict:
        """Explicitly lock Stage 01 Concept before any automated production stage."""
        fid = int(film_id)
        self._require_film(fid)
        self.db.ensure_film_stage_states(fid)
        res = lock_concept(self.db, fid, actor=actor, reason=reason, version_id=version_id)
        film = self._require_film(fid)
        settings = dict(film.get("settings") or {})
        settings["pipeline_version"] = "v3"
        self.db.update_film(fid, settings=settings)
        self.hub.publish("v3_stage_updated", {"film_id": fid, "stage_name": "stage_01_concept", "status": "APPROVED"})
        return _DualDict(
            {
                "ok": True,
                "film_id": fid,
                "concept_locked": True,
                "version": self.db.get_active_film_version(fid),
                "result": res,
            }
        )

    def record_character_state_v3(
        self,
        film_id: int,
        character_id: int,
        **fields: Any,
    ) -> _DualDict:
        """Create or update a scene/shot character state & mark dependent assets dirty."""
        fid = int(film_id)
        self._require_film(fid)
        mgr = CharacterWorldManager(self.db)
        allowed = {
            "scene_id",
            "shot_id",
            "costume",
            "hairstyle",
            "physical_state",
            "emotional_state",
            "injury_state",
            "expression",
            "lighting_condition",
            "props_carried",
            "continuity_notes",
            "mark_downstream_dirty",
        }
        kwargs = {k: v for k, v in fields.items() if k in allowed}
        extra = {k: v for k, v in fields.items() if k not in allowed}
        state = mgr.set_character_state(fid, int(character_id), **kwargs, **extra)
        return _DualDict({"ok": True, "film_id": fid, "character_state": state})

    def edit_storyboard_shot_v3(
        self,
        film_id: int,
        shot_id: int,
        patch: dict[str, Any],
    ) -> _DualDict:
        """Edit storyboard plan/framing for a shot and mark downstream artifacts dirty."""
        fid = int(film_id)
        self._require_film(fid)
        body = dict(patch or {})
        mark_dirty = self._parse_bool(body.pop("mark_downstream_dirty", True), True)
        planner = StoryboardPlanner(self.db)
        updated = planner.edit_storyboard_shot(
            fid,
            shot_id=int(shot_id),
            mark_downstream_dirty=mark_dirty,
            **body,
        )
        sb_obj = updated.get("storyboard") if isinstance(updated, dict) and "storyboard" in updated else updated
        # Keep continuity_reqs expected_camera_angle / expected_camera_level aligned when director updates angle
        if isinstance(sb_obj, dict) and sb_obj.get("id"):
            sb_upd: dict[str, Any] = {}
            if "camera_angle" in body or "camera_level" in body:
                creq = dict(sb_obj.get("continuity_reqs") or {})
                shot_patch: dict[str, Any] = {}
                if "camera_angle" in body and body["camera_angle"]:
                    creq["expected_camera_angle"] = str(body["camera_angle"])
                    shot_patch["camera_angle"] = str(body["camera_angle"])
                if "camera_level" in body and body["camera_level"]:
                    creq["expected_camera_level"] = str(body["camera_level"])
                    shot_patch["camera_level"] = str(body["camera_level"])
                if shot_patch:
                    self.db.update_shot(int(shot_id), **shot_patch)
                sb_upd["continuity_reqs"] = creq
            if sb_upd:
                sb_obj = self.db.update_storyboard_asset(int(sb_obj["id"]), **sb_upd)
                if isinstance(updated, dict) and "storyboard" in updated:
                    updated["storyboard"] = sb_obj
        return _DualDict({"ok": True, "film_id": fid, "shot_id": int(shot_id), **(updated if isinstance(updated, dict) else {"storyboard": sb_obj})})

    def approve_record_v3(
        self,
        film_id: int,
        *,
        stage_name: str,
        decision: str = "APPROVED",
        actor: str = "director",
        reason: str = "",
        shot_id: int | None = None,
        ref_id: int | None = None,
        storyboard_id: int | None = None,
        allow_override: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> _DualDict:
        """Record an explicit human director approval or QC exception override."""
        fid = int(film_id)
        self._require_film(fid)
        self.db.ensure_film_stage_states(fid)
        clean_actor = str(actor or "").strip()
        if not clean_actor or clean_actor.lower() in ("system", "auto", "pipeline", "worker", "bot"):
            raise PermissionError("Human actor is required for approvals or overrides (system actors are forbidden).")

        stage = self._v3_normalize_stage(stage_name)
        dec = str(decision or "APPROVED").strip().upper() or "APPROVED"
        clean_reason = str(reason or "").strip()

        if ref_id is not None:
            reg = ReferenceFrameRegistry(self.db)
            res = reg.approve_reference(fid, int(ref_id), actor=clean_actor, reason=clean_reason or "Approved ref")
            return _DualDict({"ok": True, "film_id": fid, "stage_name": stage, "result": res})

        if shot_id is not None and (stage == "stage_08_multimodal_qc" or dec == "EXCEPTION_OVERRIDE" or allow_override):
            if not clean_reason:
                raise ValueError("Approval/override reason is required when overriding a shot QC block.")
            rec = grant_qc_override(
                self.db,
                fid,
                int(shot_id),
                actor=clean_actor,
                reason=clean_reason,
                decision=dec if dec != "APPROVED" else "EXCEPTION_OVERRIDE",
                metadata=metadata,
            )
            shots = self.db.get_shots(fid)
            all_ok = all(bool(can_include_in_master(self.db, fid, int(s["id"]), allow_missing_report=True).get("allowed")) for s in shots)
            if all_ok:
                self._v3_sync_stage(
                    fid,
                    "stage_08_multimodal_qc",
                    "APPROVED",
                    actor=clean_actor,
                    reason=clean_reason,
                    allow_override=True,
                )
            return _DualDict({"ok": True, "film_id": fid, "stage_name": "stage_08_multimodal_qc", "approval": rec})

        if storyboard_id is not None or (stage == "stage_05_storyboard" and shot_id is not None):
            res = StoryboardPlanner(self.db).approve_storyboard_shot(
                fid,
                storyboard_id=storyboard_id,
                shot_id=shot_id,
                actor=clean_actor,
                reason=clean_reason or "Approved storyboard shot",
                allow_override=allow_override,
            )
            return _DualDict({"ok": True, "film_id": fid, "stage_name": "stage_05_storyboard", "result": res})

        if stage == "stage_01_concept":
            return self.lock_concept_v3(fid, actor=clean_actor, reason=clean_reason or "Director approved concept")
        if stage == "stage_02_script":
            res = approve_story_qc(self.db, fid, actor=clean_actor, reason=clean_reason or "Director approved script")
            return _DualDict({"ok": True, "film_id": fid, "stage_name": stage, "result": res})
        if stage == "stage_03_breakdown":
            res = approve_breakdown(self.db, fid, actor=clean_actor, reason=clean_reason or "Director approved breakdown")
            return _DualDict({"ok": True, "film_id": fid, "stage_name": stage, "result": res})
        if stage == "stage_04_world_bible":
            res = CharacterWorldManager(self.db).approve_stage(
                fid, actor=clean_actor, reason=clean_reason or "Director approved world bible"
            )
            return _DualDict({"ok": True, "film_id": fid, "stage_name": stage, "result": res})

        cur = self.db.get_stage_state(fid, stage) or {"status": "NOT_STARTED"}
        cur_status = normalize_status(cur.get("status"))
        if stage == "stage_10_final_master" and cur_status != "COMPLETED" and not allow_override:
            raise ValueError(
                f"Stage 10 hard gate must be COMPLETED via validate_final_master before human approval (current={cur_status})."
            )
        if allow_override and not clean_reason:
            raise ValueError("Reason is required when overriding a failed or incomplete stage.")

        rec = self.db.create_approval_record(
            fid,
            stage,
            dec,
            actor=clean_actor,
            reason=clean_reason,
            target_type="stage",
            target_id=fid,
            metadata=metadata or {},
        )
        updated_stage = self.db.transition_stage_state(
            fid,
            stage,
            "APPROVED",
            actor=clean_actor,
            reason=clean_reason or f"Approved {stage}",
            allow_override=allow_override,
        )
        return _DualDict(
            {
                "ok": True,
                "film_id": fid,
                "stage_name": stage,
                "approval": rec,
                "stage_state": updated_stage,
            }
        )

    def select_shot_take_v3(
        self,
        film_id: int,
        shot_id: int,
        *,
        attempt_id: int | None = None,
        job_id: int | None = None,
        clip_path: str | None = None,
        actor: str = "director",
        reason: str = "Selected preferred take",
    ) -> _DualDict:
        """Select a specific generated take/attempt as the active clip for a shot."""
        fid = int(film_id)
        sid = int(shot_id)
        film = self._require_film(fid)
        shot = self.db.get_shot(sid)
        if shot is None or int(shot["film_id"]) != fid:
            raise KeyError(f"Không tìm thấy shot #{sid} thuộc phim #{fid}")

        chosen_attempt: dict[str, Any] | None = None
        if attempt_id is not None:
            att = self.db.get_generation_attempt(int(attempt_id))
            if att is not None:
                chosen_attempt = att
        elif job_id is not None:
            atts = self.db.list_generation_attempts(int(job_id))
            ok_atts = [a for a in atts if str(a.get("status") or "").upper() in ("COMPLETED", "SUCCEEDED", "PASS") and a.get("output_path")]
            if ok_atts:
                chosen_attempt = ok_atts[-1]

        resolved_path: Path | None = None
        if chosen_attempt and chosen_attempt.get("output_path"):
            resolved_path = Path(str(chosen_attempt["output_path"]))
        elif clip_path:
            candidate = Path(str(clip_path)).resolve()
            fdir = self._film_dir(film).resolve()
            if fdir not in candidate.parents and candidate != fdir:
                raise PermissionError("Clip path must reside inside the film output directory.")
            resolved_path = candidate

        if resolved_path is None or not resolved_path.is_file():
            raise FileNotFoundError("Selected take clip file was not found on disk.")

        meta = validate_clip_metadata(resolved_path, require_audio=False)
        if not meta.get("valid", meta.get("ok", False)):
            raise ValueError(f"Selected take clip failed metadata health check: {meta.get('error') or meta.get('errors')}")

        updated_shot = self.db.update_shot(sid, clip_path=str(resolved_path), status="clip_ready", error="")
        rec = self.db.create_approval_record(
            fid,
            "stage_07_video_gen",
            "TAKE_SELECTED",
            actor=str(actor or "director"),
            reason=str(reason or "Selected preferred take"),
            target_type="shot",
            target_id=sid,
            metadata={
                "shot_id": sid,
                "attempt_id": chosen_attempt["id"] if chosen_attempt else None,
                "clip_path": str(resolved_path),
            },
        )
        # Invalidate downstream master postprod/validation if already rendered
        for downstream in ("stage_09_postprod", "stage_10_final_master"):
            st = self.db.get_stage_state(fid, downstream)
            if st and str(st.get("status") or "").upper() in ("COMPLETED", "APPROVED"):
                self._v3_sync_stage(
                    fid,
                    downstream,
                    "NEEDS_REVIEW",
                    actor="system",
                    reason=f"Shot #{sid} active take changed; master needs re-render & validation.",
                )

        return _DualDict(
            {
                "ok": True,
                "film_id": fid,
                "shot_id": sid,
                "clip_path": str(resolved_path),
                "shot": updated_shot,
                "approval": rec,
            }
        )

    async def validate_master_v3(
        self,
        film_id: int,
        *,
        master_path: str | Path | None = None,
        srt_path: str | Path | None = None,
        loudness_platform: str | None = None,
        loudness_target_lufs: float | None = None,
        manifest_path: str | Path | None = None,
    ) -> _DualDict:
        """Execute Stage 10 hard-gate validation; COMPLETED only on pass, human APPROVED stays separate."""
        fid = int(film_id)
        film = self._require_film(fid)
        require_concept_locked(self.db, fid)
        self.db.ensure_film_stage_states(fid)
        self._v3_sync_stage(fid, "stage_10_final_master", "IN_PROGRESS", reason="Running Stage 10 final master validator")

        settings = dict(film.get("settings") or {})
        fdir = self._film_dir(film)
        target_master = Path(master_path) if master_path else Path(str(film.get("final_video_path") or ""))
        target_srt = Path(srt_path) if srt_path else (Path(str(film.get("srt_path"))) if film.get("srt_path") else None)
        resolved_manifest = Path(manifest_path) if manifest_path else (fdir / "05_xuat_phim" / "render_manifest.json")

        exp_w, exp_h = self._v3_dims_for_settings(settings)
        loud_cfg = resolve_loudness_settings(
            loudness_platform=loudness_platform or settings.get("loudness_platform"),
            loudness_target_lufs=loudness_target_lufs if loudness_target_lufs is not None else settings.get("loudness_target_lufs"),
        )
        shots = self.db.get_shots(fid)
        shots_sum = sum(float(s.get("duration_sec") or 8.0) for s in shots) if shots else 0.0
        expected_dur_sec: float | None = shots_sum if shots else None
        if shots and resolved_manifest.is_file():
            try:
                m_data = json.loads(resolved_manifest.read_text(encoding="utf-8"))
                pacing = m_data.get("narrative_pacing") if isinstance(m_data, dict) else None
                if isinstance(pacing, dict):
                    recap = float(pacing.get("recap_duration_sec") or 0.0)
                    hook = float(pacing.get("hook_duration_sec") or 0.0)
                    title_card = float(pacing.get("title_card_duration_sec") or 0.0)
                    next_ep = float(pacing.get("next_episode_card_duration_sec") or 0.0)
                    raw_cards = pacing.get("narrative_cards_injected") or []
                    narrative_cards = (
                        sum(
                            float(c.get("duration_sec") or 0.0)
                            for c in raw_cards
                            if isinstance(c, dict)
                        )
                        if isinstance(raw_cards, list)
                        else 0.0
                    )
                    playback_speed = float(pacing.get("playback_speed") or 1.0)
                    expected_dur_sec = (
                        shots_sum + recap + hook + title_card + next_ep + narrative_cards
                    ) / max(0.5, playback_speed)
            except Exception:
                pass
        expected_plan = {
            "shot_count": len(shots),
            "shots": [
                {"shot_num": int(s.get("shot_num") or (i + 1)), "duration_sec": float(s.get("duration_sec") or 8.0)}
                for i, s in enumerate(shots)
            ],
            "expected_duration_sec": expected_dur_sec,
        }

        report = await asyncio.to_thread(
            validate_final_master,
            target_master,
            expected_plan=expected_plan,
            srt_path=target_srt,
            expected_width=exp_w,
            expected_height=exp_h,
            expected_aspect_ratio=str(settings.get("aspect_ratio") or "16:9"),
            target_lufs=float(loud_cfg["target_lufs"]),
            check_black_silence=True,
            check_decode=True,
            manifest_path=resolved_manifest if resolved_manifest.is_file() else None,
        )

        passed = bool(report.get("passed"))
        verdict = "PASS" if passed else "FAIL"
        failures = [str(f) for f in (report.get("failures") or [])]

        self.db.create_qc_report(
            fid,
            stage_name="stage_10_final_master",
            qc_domain="master",
            verdict=verdict,
            technical_passed=passed,
            score=100.0 if passed else 0.0,
            summary="; ".join(failures) if failures else f"Stage 10 master passed ({report.get('passed_count')}/{report.get('check_count')})",
            checks=report.get("checks") or {},
            failure_reasons=failures,
        )

        render_jobs = self.db.list_render_jobs(fid)
        if render_jobs:
            latest_rj = render_jobs[-1]
            measured_lufs = None
            if isinstance(report.get("metrics"), dict) and report["metrics"].get("integrated_lufs") is not None:
                measured_lufs = float(report["metrics"]["integrated_lufs"])
            self.db.update_render_job(
                int(latest_rj["id"]),
                master_qc=report,
                measured_lufs=measured_lufs,
                status="COMPLETED" if passed else "FAILED",
                error_message="; ".join(failures),
            )

        if passed:
            # Stage 10 transitions to COMPLETED only (NEVER auto-APPROVED; human approval is separate).
            self._v3_sync_stage(
                fid,
                "stage_10_final_master",
                "COMPLETED",
                actor="system",
                reason="Stage 10 final master passed all hard technical gates; awaiting human approval.",
                metadata={"hard_gate_status": "COMPLETED", "requires_human_approval": True},
            )
            self.db.update_film(
                fid,
                status="completed",
                step="stage_10_final_master",
                progress=100.0,
                error="",
            )
            self.hub.publish("film_status", {"film_id": fid, "status": "completed", "step": "stage_10_final_master"})
        else:
            err_txt = "; ".join(failures) or "Stage 10 final master validation failed"
            self._v3_sync_stage(
                fid,
                "stage_10_final_master",
                "FAILED",
                actor="system",
                reason=err_txt,
                error_message=err_txt,
                metadata={"hard_gate_status": "FAILED", "failures": failures},
            )
            self.db.update_film(
                fid,
                status="error",
                step="stage_10_final_master",
                error=err_txt,
            )
            self.hub.publish("film_status", {"film_id": fid, "status": "error", "step": "stage_10_final_master", "error": err_txt})

        return _DualDict(
            {
                "ok": passed,
                "film_id": fid,
                "passed": passed,
                "hard_gate_status": "COMPLETED" if passed else "FAILED",
                "approval_status": "PENDING_HUMAN_APPROVAL",
                "stage_status": "COMPLETED" if passed else "FAILED",
                "report": report,
            }
        )

    async def run_stage_v3(
        self,
        film_id: int,
        stage_key: str,
        *,
        options: dict[str, Any] | None = None,
        stop_ev: threading.Event | None = None,
    ) -> _DualDict:
        """Run a single V3 pipeline stage (01..10) with strict Concept Lock & Master QC gates."""
        fid = int(film_id)
        self._require_film(fid)
        self.db.ensure_film_stage_states(fid)
        stage = self._v3_normalize_stage(stage_key)
        opts = dict(options or {})

        if stage != "stage_01_concept":
            require_concept_locked(self.db, fid)

        handlers = {
            "stage_01_concept": self._v3_stage_01,
            "stage_02_script": self._v3_stage_02,
            "stage_03_breakdown": self._v3_stage_03,
            "stage_04_world_bible": self._v3_stage_04,
            "stage_05_storyboard": self._v3_stage_05,
            "stage_06_refs_frames": self._v3_stage_06,
            "stage_07_video_gen": self._v3_stage_07,
            "stage_08_multimodal_qc": self._v3_stage_08,
            "stage_09_postprod": self._v3_stage_09,
            "stage_10_final_master": self._v3_stage_10,
        }
        handler = handlers.get(stage)
        if handler is None:
            raise ValueError(f"Unsupported V3 stage: {stage_key}")

        self._check_stop(fid, stop_ev)
        result = await handler(fid, opts, stop_ev)
        return _DualDict(result)

    async def run_pipeline_v3(
        self,
        film_id: int,
        *,
        from_stage: str | None = None,
        to_stage: str | None = None,
        resume: bool = False,
        options: dict[str, Any] | None = None,
        external_stop: threading.Event | None = None,
    ) -> _DualDict:
        """Execute V3 stages (02..10 after Concept Lock) with gate enforcement & resume."""
        fid = int(film_id)
        self._require_film(fid)
        self.db.ensure_film_stage_states(fid)

        # Enforce Stage 01 Concept Lock strictly before any automated downstream execution.
        require_concept_locked(self.db, fid)

        stop_ev = external_stop
        if stop_ev is None:
            with self._lock:
                stop_ev = self._stop_flags.get(fid)
                if stop_ev is None:
                    stop_ev = threading.Event()
                    self._stop_flags[fid] = stop_ev
        else:
            stop_ev.clear()

        opts = dict(options or {})
        stage_list = self._v3_ordered_stage_names()
        start_name = self._v3_normalize_stage(from_stage) if from_stage else "stage_02_script"
        end_name = self._v3_normalize_stage(to_stage) if to_stage else "stage_10_final_master"
        start_idx = stage_list.index(start_name)
        end_idx = stage_list.index(end_name)
        if start_idx > end_idx:
            raise ValueError(f"Invalid V3 stage range: {start_name} -> {end_name}")

        self.db.update_film(fid, status="running", step=start_name, error="")
        self.hub.publish("film_status", {"film_id": fid, "status": "running", "step": start_name})

        results: dict[str, Any] = {}
        try:
            for idx in range(start_idx, end_idx + 1):
                s_name = stage_list[idx]
                self._check_stop(fid, stop_ev)
                if s_name == "stage_01_concept":
                    continue
                if resume and not opts.get("force"):
                    cur_st = self.db.get_stage_state(fid, s_name)
                    if cur_st and str(cur_st.get("status") or "").upper() in ("COMPLETED", "APPROVED"):
                        results[s_name] = {"ok": True, "skipped": True, "status": cur_st.get("status")}
                        continue

                self.db.update_film(fid, step=s_name)
                stage_res = await self.run_stage_v3(fid, s_name, options=opts, stop_ev=stop_ev)
                results[s_name] = dict(stage_res)

                stage_status = str(stage_res.get("stage_status") or "").upper()
                if s_name in ("stage_02_script", "stage_03_breakdown", "stage_05_storyboard", "stage_06_refs_frames") and stage_status == "FAILED":
                    err_msg = str(stage_res.get("error") or f"Stage {s_name} failed")
                    self.db.update_film(fid, status="error", step=s_name, error=err_msg)
                    return _DualDict({"ok": False, "status": "error", "failed_stage": s_name, "error": err_msg, "results": results})

                if s_name == "stage_07_video_gen" and stage_status in ("FAILED", "NEEDS_REVIEW", "BLOCKED"):
                    err_msg = str(stage_res.get("error") or f"Stage 07 ended with {stage_status}")
                    film_st = "needs_review" if stage_status == "NEEDS_REVIEW" else "error"
                    self.db.update_film(fid, status=film_st, step=s_name, error=err_msg)
                    return _DualDict({"ok": False, "status": film_st, "failed_stage": s_name, "error": err_msg, "results": results})

                if s_name == "stage_08_multimodal_qc" and not stage_res.get("all_eligible", True):
                    blocked = stage_res.get("blocked_shots") or []
                    err_msg = f"Stage 08 QC blocked {len(blocked)} shot(s) from master assembly"
                    film_st = "needs_review" if stage_status == "NEEDS_REVIEW" else "error"
                    self.db.update_film(fid, status=film_st, step=s_name, error=err_msg)
                    return _DualDict(
                        {
                            "ok": False,
                            "status": film_st,
                            "blocked_stage": "stage_08_multimodal_qc",
                            "blocked_shots": blocked,
                            "error": err_msg,
                            "results": results,
                        }
                    )

                if s_name == "stage_10_final_master" and not stage_res.get("passed", False):
                    err_msg = "; ".join((stage_res.get("report") or {}).get("failures") or []) or "Stage 10 validation failed"
                    return _DualDict({"ok": False, "status": "error", "failed_stage": s_name, "error": err_msg, "results": results})

            final_film = self._require_film(fid)
            return _DualDict(
                {
                    "ok": final_film.get("status") == "completed",
                    "film_id": fid,
                    "status": final_film.get("status"),
                    "results": results,
                }
            )
        except PipelineStoppedError as exc:
            self.db.update_film(fid, status="stopped", error="")
            return _DualDict({"ok": False, "film_id": fid, "status": "stopped", "error": str(exc), "results": results})
        except (ConceptNotLockedError, QCMasterGateError):
            raise
        except Exception as exc:
            self.db.update_film(fid, status="error", error=str(exc))
            self.hub.publish("film_status", {"film_id": fid, "status": "error", "error": str(exc)})
            return _DualDict({"ok": False, "film_id": fid, "status": "error", "error": str(exc), "results": results})

    async def resume_film_v3(self, film_id: int, *, options: dict[str, Any] | None = None) -> _DualDict:
        """Idempotently resume an interrupted or partially completed V3 film from earliest incomplete stage."""
        return await self.run_pipeline_v3(film_id, resume=True, options=options)

    def start_run_v3(
        self,
        film_id: int,
        *,
        stage_key: str | None = None,
        resume: bool = False,
        options: dict[str, Any] | None = None,
    ) -> _DualDict:
        """Launch a background V3 pipeline or single-stage run safely."""
        fid = int(film_id)
        self._require_film(fid)
        require_concept_locked(self.db, fid)
        if self.is_running(fid):
            return _DualDict({"ok": True, "film_id": fid, "status": "running", "already_running": True})

        stop_ev = threading.Event()
        with self._lock:
            self._stop_flags[fid] = stop_ev

        step_label = stage_key or "stage_02_script"
        self.db.update_film(fid, status="running", step=step_label, error="")

        async def _entry() -> None:
            if stage_key:
                await self.run_stage_v3(fid, stage_key, options=options, stop_ev=stop_ev)
            else:
                await self.run_pipeline_v3(fid, resume=resume, options=options, external_stop=stop_ev)

        def _spawn_thread_fallback() -> None:
            def _worker() -> None:
                try:
                    asyncio.run(_entry())
                except Exception:
                    pass
                finally:
                    with self._lock:
                        self._threads.pop(fid, None)

            th = threading.Thread(target=_worker, name=f"film-v3-{fid}", daemon=True)
            with self._lock:
                self._threads[fid] = th
            th.start()

        try:
            loop = asyncio.get_running_loop()

            async def _task_wrap() -> None:
                try:
                    await _entry()
                except asyncio.CancelledError:
                    if not stop_ev.is_set():
                        _spawn_thread_fallback()
                finally:
                    with self._lock:
                        self._tasks.pop(fid, None)

            task = loop.create_task(_task_wrap())
            with self._lock:
                self._tasks[fid] = task
        except RuntimeError:
            _spawn_thread_fallback()

        return _DualDict({"ok": True, "film_id": fid, "status": "running", "step": step_label})

    # -- Individual V3 stage implementations --

    async def _v3_stage_01(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        return dict(self.update_concept_v3(fid, opts))

    async def _v3_stage_02(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        film = self._require_film(fid)
        settings = dict(film.get("settings") or {})
        self._v3_sync_stage(fid, "stage_02_script", "IN_PROGRESS", reason="Developing V3 structured script")

        active_ver = self.db.get_active_film_version(fid)
        concept = dict((active_ver or {}).get("concept") or {})
        if not concept:
            raise ConceptNotLockedError("Active concept is missing.")

        series_ctx = opts.get("series_context")
        if series_ctx is None and film.get("series_id") is not None:
            series = self.db.get_series(int(film["series_id"]))
            if series:
                series_ctx = {
                    "series_id": int(series["id"]),
                    "series_title": series.get("name"),
                    "series_bible": series.get("bible") or {},
                    "episode_num": film.get("episode_num"),
                }

        script = await asyncio.to_thread(
            develop_script,
            concept,
            characters=opts.get("characters"),
            locations=opts.get("locations"),
            props=opts.get("props"),
            address_table=opts.get("address_table"),
            series_context=series_ctx,
            db=self.db,
            film_id=fid,
            enforce_concept_lock=True,
        )
        qc = await asyncio.to_thread(evaluate_story_qc, script, db=self.db, film_id=fid)
        bible_payload = dict(script)
        bible_payload["title"] = bible_payload.get("title") or film.get("name")
        bible_payload["logline"] = bible_payload.get("logline") or concept.get("logline") or ""
        bible_payload["visual_style"] = settings.get("visual_style") or concept.get("visual_style") or ""
        self.db.update_film(fid, bible=bible_payload, cast=bible_payload.get("characters") or [], progress=20.0)

        qc_ok = bool(qc.get("technical_passed", qc.get("objective_passed", True)))
        st_row = self.db.get_stage_state(fid, "stage_02_script") or {}
        st_status = str(st_row.get("status") or ("NEEDS_REVIEW" if qc_ok else "FAILED"))
        return {
            "ok": qc_ok,
            "stage_name": "stage_02_script",
            "stage_status": st_status,
            "script": script,
            "story_qc": qc,
        }

    async def _v3_stage_03(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        film = self._require_film(fid)
        settings = dict(film.get("settings") or {})
        self._v3_sync_stage(fid, "stage_03_breakdown", "IN_PROGRESS", reason="Breaking down script into Acts/Scenes/Shots")

        st2 = self.db.get_stage_state(fid, "stage_02_script")
        if st2 and str(st2.get("status") or "").upper() == "FAILED":
            msg = "Stage 02 script failed validation; fix script before breakdown."
            self._v3_sync_stage(fid, "stage_03_breakdown", "FAILED", error_message=msg, reason=msg)
            raise ValueError(msg)

        script = dict(opts.get("script") or film.get("bible") or {})
        if not script or not (script.get("scenes") or script.get("shots")):
            msg = "Missing structured script scenes/shots for Stage 03 breakdown."
            self._v3_sync_stage(fid, "stage_03_breakdown", "FAILED", error_message=msg, reason=msg)
            raise ValueError(msg)

        model_name = str(opts.get("video_model") or settings.get("video_model") or "omni_1_2_flash")
        cap = MODEL_CAPABILITIES.get(model_name)
        model_max = float(opts.get("model_max_sec") or (cap.max_duration_sec if cap else 8.0) or 8.0)
        model_min = float(opts.get("model_min_sec") or (cap.min_duration_sec if cap else 3.0) or 3.0)
        if model_name == "veo_3_1":
            model_max = min(model_max, 8.0)

        bd = await asyncio.to_thread(
            breakdown_script,
            script,
            model_max_sec=model_max,
            model_min_sec=model_min,
            db=self.db,
            film_id=fid,
            require_concept_lock=True,
        )
        self.db.update_film(fid, progress=30.0)
        st_row = self.db.get_stage_state(fid, "stage_03_breakdown") or {}
        return {
            "ok": True,
            "stage_name": "stage_03_breakdown",
            "stage_status": str(st_row.get("status") or "COMPLETED"),
            "breakdown": bd,
        }

    async def _v3_stage_04(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        film = self._require_film(fid)
        self._v3_sync_stage(fid, "stage_04_world_bible", "IN_PROGRESS", reason="Building character & world bible")
        mgr = CharacterWorldManager(self.db)
        boot = await asyncio.to_thread(mgr.bootstrap_from_film_bible, fid, film.get("bible"))

        # Sync persistent series character definitions & prior episode states if linked to a series
        series_id = film.get("series_id")
        if series_id is not None:
            series_chars = self.db.list_characters(series_id=int(series_id))
            film_chars = {str(c.get("name") or "").strip().lower(): c for c in self.db.list_characters(film_id=fid)}
            for sc in series_chars:
                cname = str(sc.get("name") or "").strip().lower()
                if cname and cname not in film_chars:
                    self.db.create_character(
                        str(sc["name"]),
                        film_id=fid,
                        series_id=int(series_id),
                        role=sc.get("role", "supporting"),
                        gender=sc.get("gender", ""),
                        age_desc=sc.get("age_desc", ""),
                        appearance=sc.get("appearance", ""),
                        wardrobe=sc.get("wardrobe", ""),
                        voice_profile=sc.get("voice_profile"),
                        metadata=sc.get("metadata"),
                    )

        done_res = mgr.complete_stage(fid, actor="system")
        self.db.update_film(fid, progress=40.0)
        return {
            "ok": True,
            "stage_name": "stage_04_world_bible",
            "stage_status": str(done_res.get("status") or "COMPLETED"),
            "bootstrap": boot,
        }

    async def _v3_stage_05(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        self._require_film(fid)
        self._v3_sync_stage(fid, "stage_05_storyboard", "IN_PROGRESS", reason="Planning shot storyboards")
        shots = self.db.get_shots(fid)
        if not shots:
            msg = "No shots available for Stage 05 storyboard."
            self._v3_sync_stage(fid, "stage_05_storyboard", "FAILED", error_message=msg, reason=msg)
            raise ValueError(msg)

        planner = StoryboardPlanner(self.db)
        plan_res = await asyncio.to_thread(
            planner.design_storyboard,
            fid,
            overwrite=bool(opts.get("overwrite", True)),
            run_qc=False,
        )
        for sb in self.db.list_storyboard_assets(fid):
            ca = str(sb.get("camera_angle") or "").strip()
            if "_" in ca:
                norm_ca = ca.replace("_", "-")
                creq = dict(sb.get("continuity_reqs") or {})
                if creq.get("expected_camera_angle"):
                    creq["expected_camera_angle"] = str(creq["expected_camera_angle"]).replace("_", "-")
                self.db.update_shot(int(sb["shot_id"]), camera_angle=norm_ca)
                self.db.update_storyboard_asset(int(sb["id"]), camera_angle=norm_ca, continuity_reqs=creq)
        sb_qc = await asyncio.to_thread(evaluate_storyboard_qc, self.db, fid, persist_report=True)
        if sb_qc.get("passed"):
            self._v3_sync_stage(fid, "stage_05_storyboard", "COMPLETED", reason="Storyboard QC passed")
        else:
            self._v3_sync_stage(
                fid,
                "stage_05_storyboard",
                "FAILED",
                error_message=str(sb_qc.get("summary") or "Storyboard QC failed"),
            )
        self.db.update_film(fid, progress=50.0)
        st_row = self.db.get_stage_state(fid, "stage_05_storyboard") or {}
        return {
            "ok": bool(sb_qc.get("passed")),
            "stage_name": "stage_05_storyboard",
            "stage_status": str(st_row.get("status") or ("COMPLETED" if sb_qc.get("passed") else "FAILED")),
            "storyboard": plan_res,
            "storyboard_qc": sb_qc,
        }

    async def _v3_stage_06(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        film = self._require_film(fid)
        settings = dict(film.get("settings") or {})
        fdir = self._film_dir(film)
        refs_dir = fdir / "v3_refs"
        frames_dir = fdir / "v3_frames"
        refs_dir.mkdir(parents=True, exist_ok=True)
        frames_dir.mkdir(parents=True, exist_ok=True)

        self._v3_sync_stage(fid, "stage_06_refs_frames", "IN_PROGRESS", reason="Validating/generating reference sheets & keyframes")

        image_model = str(opts.get("image_model") or settings.get("image_model") or "imagen_3")
        ratio = str(settings.get("aspect_ratio") or "16:9")
        validate_model_capability(image_model, target_type="image", aspect_ratio=ratio)

        reg = ReferenceFrameRegistry(self.db)
        runner = GenerationJobRunner(
            self.db,
            self.flow,
            max_attempts=int(opts.get("max_attempts") or 3),
        )

        # Fail fast if any existing reference asset fails health validation and regeneration is disabled,
        # or regenerate corrupted/dirty references cleanly.
        existing_refs = self.db.list_reference_assets(film_id=fid)
        for ra in existing_refs:
            fp = str(ra.get("file_path") or "").strip()
            if fp and not probe_image_health(fp).get("ok"):
                if opts.get("strict_refs") or opts.get("skip_regeneration"):
                    self.db.update_reference_asset(int(ra["id"]), status="FAILED", dirty=1)
                    self._v3_sync_stage(
                        fid,
                        "stage_06_refs_frames",
                        "FAILED",
                        error_message=f"Corrupted reference asset #{ra['id']}: {fp}",
                    )
                    raise ImageHealthError(f"Corrupted reference image detected: {fp}")
                self.db.update_reference_asset(int(ra["id"]), dirty=1)

        chars = self.db.list_characters(film_id=fid)
        locs = self.db.list_locations(film_id=fid)
        props = self.db.list_props(film_id=fid)
        existing_by_key = {(str(r["entity_type"]), int(r["entity_id"]), str(r.get("variant_label") or "default")): r for r in self.db.list_reference_assets(film_id=fid)}

        async def _ensure_entity_ref(entity_type: str, entity: dict[str, Any], prompt: str) -> dict[str, Any]:
            eid = int(entity["id"])
            key = (entity_type, eid, "default")
            cur = existing_by_key.get(key)
            cur_fp = str((cur or {}).get("file_path") or entity.get("ref_path") or "").strip()
            if cur_fp:
                probe = probe_image_health(cur_fp)
                if not probe.get("ok") and (opts.get("strict_refs") or opts.get("skip_regeneration")):
                    self._v3_sync_stage(fid, "stage_06_refs_frames", "FAILED", error_message=f"Corrupted {entity_type} ref: {cur_fp}")
                    raise ImageHealthError(f"Corrupted {entity_type} reference file: {cur_fp}")
                if cur and probe.get("ok") and not int(cur.get("dirty") or 0):
                    return cur

            out_fp = refs_dir / f"{entity_type}_{eid}_default.png"
            job_res = await runner.run_job(
                film_id=fid,
                stage_name="stage_06_refs_frames",
                target_type="reference",
                target_id=eid,
                model_name=image_model,
                prompt_text=prompt,
                out_path=out_fp,
                aspect_ratio=ratio,
                rerun_existing=bool(cur and int(cur.get("dirty") or 0)),
            )
            if not job_res.get("ok"):
                err = str(job_res.get("error_message") or "Reference generation failed")
                self._v3_sync_stage(fid, "stage_06_refs_frames", "FAILED", error_message=err)
                raise ImageHealthError(err)
            return reg.register_reference(
                fid,
                entity_type=entity_type,
                entity_id=eid,
                variant_label="default",
                file_path=str(job_res.get("result_path") or out_fp),
                prompt_text=prompt,
                settings={"aspect_ratio": ratio, "image_model": image_model},
                validate_image=True,
            )

        for ch in chars:
            self._check_stop(fid, stop_ev)
            p = f"Character design sheet for {ch['name']}, {ch.get('appearance','')}, {ch.get('wardrobe','')}, {settings.get('visual_style','')}"
            ref_row = await _ensure_entity_ref("character", ch, p)
            if ref_row.get("file_path"):
                self.db.update_character(int(ch["id"]), ref_path=str(ref_row["file_path"]))

        for loc in locs:
            self._check_stop(fid, stop_ev)
            p = f"Establishing location concept art for {loc['name']}, {loc.get('visual_desc','')}, {loc.get('lighting','')}, {settings.get('visual_style','')}"
            await _ensure_entity_ref("location", loc, p)

        for pr in props:
            self._check_stop(fid, stop_ev)
            p = f"Hero prop design sheet for {pr['name']}, {pr.get('visual_desc','')}, {settings.get('visual_style','')}"
            await _ensure_entity_ref("prop", pr, p)

        # Storyboard mismatch / QC check & shot keyframe generation
        shots = self.db.get_shots(fid)
        sb_rows = {int(s["shot_id"]): s for s in self.db.list_storyboard_assets(fid) if s.get("shot_id") is not None}
        for sh in shots:
            self._check_stop(fid, stop_ev)
            sid = int(sh["id"])
            sb = sb_rows.get(sid)
            if sb is not None:
                if str(sb.get("status") or "").upper() == "FAILED":
                    msg = f"Storyboard asset for shot #{sid} is marked FAILED."
                    self._v3_sync_stage(fid, "stage_06_refs_frames", "BLOCKED", blocked_reason=msg, reason=msg)
                    raise RuntimeError(msg)
                sb_qc = evaluate_storyboard_qc(self.db, fid, storyboard_id=int(sb["id"]), persist_report=False)
                if str(sb_qc.get("verdict") or "").upper() == "FAIL":
                    msg = f"Storyboard mismatch on shot #{sid}: {sb_qc.get('summary','')}"
                    self._v3_sync_stage(fid, "stage_06_refs_frames", "BLOCKED", blocked_reason=msg, reason=msg)
                    raise RuntimeError(msg)

            mapped = reg.map_shot_to_references(fid, sid, require_healthy_files=True)
            ref_paths = [str(r["file_path"]) for r in (mapped.get("references") or []) if r.get("file_path")]
            out_frame = frames_dir / f"shot_{int(sh.get('shot_num') or sid):03d}_start.png"
            f_prompt = str(sh.get("frame_prompt") or sh.get("action") or f"Keyframe for shot {sid}")
            frame_res = await runner.run_job(
                film_id=fid,
                shot_id=sid,
                stage_name="stage_06_refs_frames",
                target_type="frame",
                target_id=sid,
                model_name=image_model,
                prompt_text=f_prompt,
                out_path=out_frame,
                aspect_ratio=ratio,
                ref_images=ref_paths or None,
                rerun_existing=bool(sb and int(sb.get("dirty") or 0)),
            )
            if not frame_res.get("ok"):
                err = str(frame_res.get("error_message") or f"Keyframe generation failed for shot #{sid}")
                self._v3_sync_stage(fid, "stage_06_refs_frames", "FAILED", error_message=err)
                raise ImageHealthError(err)

            saved_frame = str(frame_res.get("result_path") or out_frame)
            reg.register_shot_frame(
                fid,
                sid,
                frame_role="start_frame",
                file_path=saved_frame,
                prompt_text=f_prompt,
                storyboard_id=int(sb["id"]) if sb else None,
            )
            self.db.update_shot(sid, frame_path=saved_frame, status="frame_ready")
            if sb and int(sb.get("dirty") or 0):
                self.db.update_storyboard_asset(int(sb["id"]), dirty=0)

        lighting = reg.validate_lighting_consistency(fid, check_pixels=False, persist_report=True)
        self._v3_sync_stage(fid, "stage_06_refs_frames", "COMPLETED", reason="All Stage 06 refs & keyframes verified")
        self.db.update_film(fid, progress=65.0)
        return {
            "ok": True,
            "stage_name": "stage_06_refs_frames",
            "stage_status": "COMPLETED",
            "lighting_report": lighting,
        }

    async def _v3_stage_07(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        film = self._require_film(fid)
        settings = dict(film.get("settings") or {})
        fdir = self._film_dir(film)
        clips_dir = fdir / "v3_clips"
        clips_dir.mkdir(parents=True, exist_ok=True)

        self._v3_sync_stage(fid, "stage_07_video_gen", "IN_PROGRESS", reason="Generating video clips via GenerationJobRunner")
        video_model = str(opts.get("video_model") or settings.get("video_model") or "omni_1_2_flash")
        ratio = str(settings.get("aspect_ratio") or "16:9")
        max_attempts = int(opts.get("max_attempts") or settings.get("max_clip_takes") or 3)

        reg = ReferenceFrameRegistry(self.db)
        runner = GenerationJobRunner(self.db, self.flow, max_attempts=max_attempts)
        shots = self.db.get_shots(fid)
        if not shots:
            msg = "No shots found for Stage 07 video generation."
            self._v3_sync_stage(fid, "stage_07_video_gen", "FAILED", error_message=msg)
            raise ValueError(msg)

        sb_rows = {int(s["shot_id"]): s for s in self.db.list_storyboard_assets(fid) if s.get("shot_id") is not None}
        shot_results: list[dict[str, Any]] = []
        needs_review_shots: list[int] = []
        failed_shots: list[int] = []

        for sh in shots:
            self._check_stop(fid, stop_ev)
            sid = int(sh["id"])
            shot_num = int(sh.get("shot_num") or sid)
            dur = float(sh.get("duration_sec") or 8.0)

            sb = sb_rows.get(sid)
            if sb is not None:
                if str(sb.get("status") or "").upper() == "FAILED":
                    msg = f"Storyboard mismatch/failure on shot #{sid}; blocking Stage 07."
                    self._v3_sync_stage(fid, "stage_07_video_gen", "BLOCKED", blocked_reason=msg, reason=msg)
                    raise RuntimeError(msg)
                if int(sb.get("dirty") or 0) == 1:
                    msg = f"Storyboard shot #{sid} is dirty; regenerate Stage 06 frames before Stage 07."
                    self._v3_sync_stage(fid, "stage_07_video_gen", "BLOCKED", blocked_reason=msg, reason=msg)
                    raise RuntimeError(msg)
                if sb.get("aspect_ratio") and str(sb["aspect_ratio"]) != ratio:
                    msg = f"Storyboard aspect ratio mismatch ({sb['aspect_ratio']} != {ratio}) on shot #{sid}."
                    self._v3_sync_stage(fid, "stage_07_video_gen", "BLOCKED", blocked_reason=msg, reason=msg)
                    raise RuntimeError(msg)

            mapped = reg.map_shot_to_references(fid, sid, require_healthy_files=True)
            ref_paths = [str(r["file_path"]) for r in (mapped.get("references") or []) if r.get("file_path")]
            for rp in ref_paths:
                if not probe_image_health(rp).get("ok"):
                    self._v3_sync_stage(fid, "stage_07_video_gen", "FAILED", error_message=f"Corrupted ref image {rp}")
                    raise ImageHealthError(f"Corrupted reference image on shot #{sid}: {rp}")

            first_frame = sh.get("frame_path") or None
            if first_frame and not probe_image_health(str(first_frame)).get("ok"):
                self._v3_sync_stage(fid, "stage_07_video_gen", "FAILED", error_message=f"Corrupted start frame {first_frame}")
                raise ImageHealthError(f"Corrupted start frame on shot #{sid}: {first_frame}")

            # Validate model capability up front before job dispatch
            validate_model_capability(
                video_model,
                target_type="clip",
                duration_sec=int(round(dur)),
                ref_count=len(ref_paths),
                has_first_frame=first_frame is not None,
                aspect_ratio=ratio,
            )

            out_clip = clips_dir / f"shot_{shot_num:03d}.mp4"
            prompt_txt = str(sh.get("clip_prompt") or sh.get("veo_prompt") or sh.get("action") or f"Shot {shot_num}")
            job_res = await runner.run_job(
                film_id=fid,
                series_id=film.get("series_id"),
                shot_id=sid,
                stage_name="stage_07_video_gen",
                target_type="clip",
                target_id=sid,
                model_name=video_model,
                prompt_text=prompt_txt,
                out_path=out_clip,
                aspect_ratio=ratio,
                duration_sec=int(round(dur)),
                first_frame=first_frame,
                ref_images=ref_paths or None,
                require_native_audio=bool(sh.get("lines")),
                max_attempts=max_attempts,
                rerun_existing=bool(opts.get("force")),
            )
            shot_results.append({"shot_id": sid, **job_res})

            if job_res.get("ok"):
                self.db.update_shot(
                    sid,
                    clip_path=str(job_res.get("result_path") or out_clip),
                    status="clip_ready",
                    error="",
                )
            else:
                attempts_cnt = len(job_res.get("attempts") or [])
                exhausted = attempts_cnt >= max_attempts or str(job_res.get("status") or "").upper() == "NEEDS_REVIEW"
                err_msg = str(job_res.get("error_message") or "Generation failed")
                if exhausted:
                    needs_review_shots.append(sid)
                    self.db.update_shot(sid, status="needs_review", qc_status="NEEDS_REVIEW", qc_notes=err_msg, error=err_msg)
                    self.db.create_qc_report(
                        fid,
                        shot_id=sid,
                        stage_name="stage_07_video_gen",
                        qc_domain="generation",
                        verdict="NEEDS_REVIEW",
                        technical_passed=False,
                        score=0.0,
                        summary=f"Max retries ({attempts_cnt}/{max_attempts}) exhausted: {err_msg}",
                        failure_reasons=[err_msg],
                    )
                else:
                    failed_shots.append(sid)
                    self.db.update_shot(sid, status="error", qc_status="FAIL", error=err_msg)

        if needs_review_shots:
            msg = f"Shot(s) {needs_review_shots} hit max retries and require human review (NEEDS_REVIEW)."
            self._v3_sync_stage(fid, "stage_07_video_gen", "NEEDS_REVIEW", reason=msg, error_message=msg)
            return {
                "ok": False,
                "stage_name": "stage_07_video_gen",
                "stage_status": "NEEDS_REVIEW",
                "needs_review_shots": needs_review_shots,
                "error": msg,
                "jobs": shot_results,
            }
        if failed_shots:
            msg = f"Shot(s) {failed_shots} failed video generation."
            self._v3_sync_stage(fid, "stage_07_video_gen", "FAILED", error_message=msg, reason=msg)
            return {
                "ok": False,
                "stage_name": "stage_07_video_gen",
                "stage_status": "FAILED",
                "failed_shots": failed_shots,
                "error": msg,
                "jobs": shot_results,
            }

        self._v3_sync_stage(fid, "stage_07_video_gen", "COMPLETED", reason="All Stage 07 clips generated & verified")
        self.db.update_film(fid, progress=80.0)
        return {
            "ok": True,
            "stage_name": "stage_07_video_gen",
            "stage_status": "COMPLETED",
            "jobs": shot_results,
        }

    async def _v3_stage_08(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        film = self._require_film(fid)
        settings = dict(film.get("settings") or {})
        global_cfg = self.db.get_settings()
        is_mock = str(opts.get("mode") or global_cfg.get("mode") or getattr(self.flow, "mode", "mcp")).lower() == "mock"
        exp_w, exp_h = self._v3_dims_for_settings(settings)
        ratio = str(settings.get("aspect_ratio") or "16:9")
        asr_mode = str(settings.get("qc_asr_mode") or "acoustic")

        self._v3_sync_stage(fid, "stage_08_multimodal_qc", "IN_PROGRESS", reason="Running Stage 08 multimodal QC")

        qc_engine = QCDecisionEngine(self.db)
        reg = ReferenceFrameRegistry(self.db)
        shots = self.db.get_shots(fid)
        if not shots:
            msg = "No shots available for Stage 08 QC."
            self._v3_sync_stage(fid, "stage_08_multimodal_qc", "FAILED", error_message=msg)
            raise ValueError(msg)

        gen_jobs_by_shot: dict[int, list[dict[str, Any]]] = {}
        for j in self.db.list_generation_jobs(film_id=fid):
            if j.get("shot_id") is not None:
                gen_jobs_by_shot.setdefault(int(j["shot_id"]), []).append(j)

        reports: list[dict[str, Any]] = []
        blocked_shots: list[dict[str, Any]] = []
        any_needs_review = False

        for sh in shots:
            self._check_stop(fid, stop_ev)
            sid = int(sh["id"])
            clip_path = str(sh.get("clip_path") or "").strip()
            s_jobs = gen_jobs_by_shot.get(sid, [])
            attempt_id = None
            retries_exhausted = False
            if s_jobs:
                last_job = s_jobs[-1]
                atts = self.db.list_generation_attempts(int(last_job["id"]))
                if atts:
                    attempt_id = int(atts[-1]["id"])
                    if len(atts) >= int(last_job.get("max_attempts") or 3):
                        retries_exhausted = True

            mapped = reg.map_shot_to_references(fid, sid, require_healthy_files=False)
            ref_imgs = [r["file_path"] for r in (mapped.get("references") or []) if r.get("file_path")]

            res = await asyncio.to_thread(
                qc_engine.evaluate_and_record,
                film_id=fid,
                shot_id=sid,
                attempt_id=attempt_id,
                clip_path=clip_path,
                expected_lines=sh.get("lines") or [],
                expected_duration_sec=float(sh.get("duration_sec") or 8.0),
                expected_width=exp_w,
                expected_height=exp_h,
                expected_aspect_ratio=ratio,
                expected_action=str(sh.get("action") or ""),
                expected_camera_movement=str(sh.get("camera_movement") or ""),
                asr_mode=asr_mode,
                reference_images=ref_imgs or None,
                retries_exhausted=retries_exhausted or bool(opts.get("retries_exhausted", False)),
                require_all_verified=bool(opts.get("require_all_verified", False)),
                is_mock=is_mock,
                sync_stage_state=False,
            )
            verdict = str(res.get("verdict") or "FAIL").upper()
            self.db.update_shot(sid, qc_status=verdict, qc_notes=str(res.get("summary") or ""))
            reports.append({"shot_id": sid, **res})

            elig_info = can_include_in_master(self.db, fid, sid, allow_missing_report=False)
            eligible = bool(elig_info.get("allowed"))
            elig_reason = str(elig_info.get("reason") or "")
            if not eligible:
                if verdict == "NEEDS_REVIEW":
                    any_needs_review = True
                blocked_shots.append({"shot_id": sid, "verdict": verdict, "reason": elig_reason})

        all_eligible = len(blocked_shots) == 0
        if all_eligible:
            self._v3_sync_stage(fid, "stage_08_multimodal_qc", "COMPLETED", reason="All shots passed Stage 08 QC or have director overrides")
            stage_status = "COMPLETED"
        elif any_needs_review:
            msg = f"Shot(s) {[b['shot_id'] for b in blocked_shots]} flagged NEEDS_REVIEW"
            self._v3_sync_stage(fid, "stage_08_multimodal_qc", "NEEDS_REVIEW", reason=msg, error_message=msg)
            stage_status = "NEEDS_REVIEW"
        else:
            msg = f"Shot(s) {[b['shot_id'] for b in blocked_shots]} failed Stage 08 QC and are blocked from master"
            self._v3_sync_stage(fid, "stage_08_multimodal_qc", "FAILED", error_message=msg, reason=msg)
            stage_status = "FAILED"

        self.db.update_film(fid, progress=86.0)
        return {
            "ok": all_eligible,
            "stage_name": "stage_08_multimodal_qc",
            "stage_status": stage_status,
            "all_eligible": all_eligible,
            "blocked_shots": blocked_shots,
            "reports": reports,
        }

    async def _v3_stage_09(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        film = self._require_film(fid)
        settings = dict(film.get("settings") or {})
        bible = dict(film.get("bible") or {})
        shots = self.db.get_shots(fid)

        self._v3_sync_stage(fid, "stage_09_postprod", "IN_PROGRESS", reason="Checking Stage 08 QC gate & assembling master")

        try:
            gate_res = filter_clips_for_master(
                self.db,
                fid,
                shots,
                raise_on_blocked=True,
                allow_missing_report=bool(opts.get("allow_missing_qc_report", False)),
            )
            overridden_ids = {int(o.get("shot_id") or 0) for o in (gate_res.get("overridden_shots") or [])}
            eligible_shots: list[dict[str, Any]] = []
            for sh in (gate_res.get("allowed_shots") or []):
                sh_copy = dict(sh)
                if int(sh_copy.get("id") or 0) in overridden_ids:
                    sh_copy["qc_override_approved"] = True
                eligible_shots.append(sh_copy)
        except QCMasterGateError as exc:
            self._v3_sync_stage(
                fid,
                "stage_09_postprod",
                "BLOCKED",
                blocked_reason=str(exc),
                error_message=str(exc),
                reason="Stage 08 QC FAIL clip blocked master assembly",
            )
            raise

        fdir = self._film_dir(film)
        master_dir = fdir / "05_xuat_phim"
        master_dir.mkdir(parents=True, exist_ok=True)
        slug = str(film.get("slug") or slugify(film["name"], fallback="phim"))
        final_mp4 = master_dir / f"{slug}_final.mp4"
        final_srt = master_dir / f"{slug}.srt"
        manifest_path = master_dir / "render_manifest.json"

        loud_platform = str(opts.get("loudness_platform") or settings.get("loudness_platform") or "youtube")
        loud_target = opts["loudness_target_lufs"] if "loudness_target_lufs" in opts else settings.get("loudness_target_lufs")
        include_title_card = bool(opts["include_title_card"] if "include_title_card" in opts else settings.get("include_title_card", True))
        include_narrative_cards = bool(
            opts["include_narrative_cards"] if "include_narrative_cards" in opts else settings.get("include_narrative_cards", False)
        )
        loud_cfg = resolve_loudness_settings(loudness_platform=loud_platform, loudness_target_lufs=loud_target)

        rj = self.db.create_render_job(
            fid,
            status="IN_PROGRESS",
            output_path=str(final_mp4),
            subtitle_path=str(final_srt),
            resolution=str(settings.get("resolution") or "720p"),
            loudness_platform=loud_cfg["platform"],
            loudness_target_lufs=loud_cfg["target_lufs"],
            include_title_card=include_title_card,
            include_narrative_cards=include_narrative_cards,
            settings={
                "loudness_platform": loud_cfg["platform"],
                "loudness_target_lufs": loud_cfg["target_lufs"],
                "include_title_card": include_title_card,
                "include_narrative_cards": include_narrative_cards,
            },
        )

        try:
            drama_speed = float(settings.get("drama_speed") or 1.05)
            await asyncio.to_thread(export_srt, eligible_shots, final_srt, speed=drama_speed)

            bgm_mood = str(settings.get("bgm_mood") or "warm")
            music_mode = str(settings.get("music_mode") or "procedural").lower()
            custom_bgm = str(settings.get("custom_bgm_path") or "").strip()
            bgm_wav_arg: Path | None = None
            saved_bgm_str = ""
            if music_mode != "none":
                if custom_bgm and Path(custom_bgm).is_file():
                    bgm_wav_arg = Path(custom_bgm)
                    saved_bgm_str = custom_bgm
                else:
                    bgm_out = master_dir / f"{slug}_bgm.wav"
                    est_dur = sum(float(s.get("duration_sec") or 8.0) for s in eligible_shots) + 8.0
                    await asyncio.to_thread(compose_bgm_wav, bgm_out, duration_sec=est_dur, mood=bgm_mood)
                    bgm_wav_arg = bgm_out
                    saved_bgm_str = str(bgm_out)

            saved_hook_str = ""
            cold_open = bool(settings.get("cold_open", True))
            hook_info = pick_cold_open_shot(eligible_shots) if cold_open else None
            hook_shot_num = (
                int(hook_info["shot_num"])
                if isinstance(hook_info, dict) and hook_info.get("shot_num") is not None
                else (int(hook_info) if hook_info is not None else None)
            )
            if cold_open and eligible_shots:
                hook_mp4 = master_dir / f"{slug}_hook.mp4"
                hook_src = (
                    str((hook_info.get("shot") or {}).get("clip_path") or "")
                    if isinstance(hook_info, dict)
                    else ""
                ) or next(
                    (
                        str(s.get("clip_path") or "")
                        for s in eligible_shots
                        if int(s.get("shot_num") or 0) == int(hook_shot_num or 0) and s.get("clip_path")
                    ),
                    str(eligible_shots[0].get("clip_path") or ""),
                )
                if hook_src and Path(hook_src).is_file():
                    try:
                        await asyncio.to_thread(
                            make_hook,
                            Path(hook_src),
                            hook_mp4,
                            aspect_ratio=str(settings.get("aspect_ratio") or "16:9"),
                            resolution=str(settings.get("resolution") or "720p"),
                        )
                        if hook_mp4.is_file():
                            saved_hook_str = str(hook_mp4)
                    except Exception:
                        saved_hook_str = ""

            expected_plan = {
                "shot_count": len(eligible_shots),
                "shots": [
                    {"shot_num": int(s.get("shot_num") or (i + 1)), "duration_sec": float(s.get("duration_sec") or 8.0)}
                    for i, s in enumerate(eligible_shots)
                ],
                "expected_duration_sec": sum(float(s.get("duration_sec") or 8.0) for s in eligible_shots),
            }

            series_title = ""
            ep_title = ""
            ep_num = film.get("episode_num")
            if film.get("series_id") is not None:
                ser = self.db.get_series(int(film["series_id"]))
                if ser:
                    series_title = str(ser.get("name") or "")
                    ep_title = str(film.get("name") or "")

            assemble_sig = inspect.signature(assemble_film_mp4).parameters
            assemble_kwargs: dict[str, Any] = {
                "title": str(bible.get("title") or film["name"]),
                "subtitle": str(bible.get("logline") or "")[:110],
                "series_title": series_title,
                "episode_num": int(ep_num) if ep_num is not None else None,
                "episode_title": ep_title,
                "aspect_ratio": str(settings.get("aspect_ratio") or "16:9"),
                "make_hook": cold_open,
                "hook_shot_num": int(hook_shot_num) if hook_shot_num is not None else None,
                "bgm_mood": bgm_mood,
                "music_mode": music_mode,
                "drama_speed": drama_speed,
                "srt_path": final_srt,
                "characters": bible.get("characters") or film.get("cast") or [],
            }
            if bgm_wav_arg is not None and "bgm_wav_path" in assemble_sig:
                assemble_kwargs["bgm_wav_path"] = bgm_wav_arg
            if "resolution" in assemble_sig:
                assemble_kwargs["resolution"] = str(settings.get("resolution") or "720p")
            if "burn_subtitles" in assemble_sig:
                assemble_kwargs["burn_subtitles"] = bool(settings.get("burn_subtitles", True))
            if "tight_cut" in assemble_sig:
                assemble_kwargs["tight_cut"] = bool(settings.get("tight_cut", False))
            if "work_dir" in assemble_sig:
                assemble_kwargs["work_dir"] = fdir / "_render_work"
            if "allow_ken_burns_fallback" in assemble_sig:
                assemble_kwargs["allow_ken_burns_fallback"] = bool(settings.get("allow_ken_burns_fallback", False))
            if "include_title_card" in assemble_sig:
                assemble_kwargs["include_title_card"] = include_title_card
            if "include_narrative_cards" in assemble_sig:
                assemble_kwargs["include_narrative_cards"] = include_narrative_cards
            if "loudness_platform" in assemble_sig:
                assemble_kwargs["loudness_platform"] = loud_cfg["platform"]
            if "loudness_target_lufs" in assemble_sig:
                assemble_kwargs["loudness_target_lufs"] = float(loud_cfg["target_lufs"])
            if "manifest_out_path" in assemble_sig:
                assemble_kwargs["manifest_out_path"] = manifest_path
            if "expected_plan" in assemble_sig:
                assemble_kwargs["expected_plan"] = expected_plan

            await asyncio.to_thread(assemble_film_mp4, eligible_shots, final_mp4, **assemble_kwargs)

            self.db.update_render_job(
                int(rj["id"]),
                status="COMPLETED",
                output_path=str(final_mp4),
                subtitle_path=str(final_srt),
                hook_path=saved_hook_str,
                bgm_path=saved_bgm_str,
            )
            register_artifact(
                self.db,
                project_id=fid,
                film_id=fid,
                artifact_type="master_video",
                file_path=str(final_mp4),
                generation_settings={
                    "loudness": loud_cfg,
                    "include_title_card": include_title_card,
                    "include_narrative_cards": include_narrative_cards,
                },
            )
            self.db.update_film(
                fid,
                final_video_path=str(final_mp4),
                srt_path=str(final_srt),
                hook_path=saved_hook_str,
                bgm_path=saved_bgm_str,
                step="stage_09_postprod",
                progress=95.0,
            )
            self._v3_sync_stage(fid, "stage_09_postprod", "COMPLETED", reason="Stage 09 master assembly & render manifest written")
            return {
                "ok": True,
                "stage_name": "stage_09_postprod",
                "stage_status": "COMPLETED",
                "render_job_id": int(rj["id"]),
                "final_video_path": str(final_mp4),
                "srt_path": str(final_srt),
                "manifest_path": str(manifest_path),
            }
        except Exception as exc:
            self.db.update_render_job(int(rj["id"]), status="FAILED", error_message=str(exc))
            self._v3_sync_stage(fid, "stage_09_postprod", "FAILED", error_message=str(exc), reason=str(exc))
            raise

    async def _v3_stage_10(self, fid: int, opts: dict[str, Any], stop_ev: threading.Event | None) -> dict[str, Any]:
        return dict(
            await self.validate_master_v3(
                fid,
                master_path=opts.get("master_path"),
                srt_path=opts.get("srt_path"),
                loudness_platform=opts.get("loudness_platform"),
                loudness_target_lufs=opts.get("loudness_target_lufs"),
                manifest_path=opts.get("manifest_path"),
            )
        )
