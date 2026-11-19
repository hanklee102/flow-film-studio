"""Multi-Episode Series Studio Service (Shared Cast/Prop Vault, Continuity Injection, Recap & Cliffhangers)."""

from __future__ import annotations

import asyncio
import copy
import inspect
import io
import json
from pathlib import Path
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
    build_ref_prompt,
    build_series_plan_prompt,
    cast_voices,
    clean_address_table,
    normalize_accent,
    normalize_series_bible,
    slugify_vi,
)
from .events import EventHub
from .film_service import FilmStudioService, PipelineStoppedError, _DualDict, _DualList
from .google_flow import GoogleFlowController
from .postprod import extract_recap_clip


class SeriesStudioService:
    """Orchestrates Multi-Episode Series production sharing 100% consistent cast, props, voices & pronouns."""

    def __init__(
        self,
        db: DB,
        flow: GoogleFlowController,
        film_service: FilmStudioService,
        hub: EventHub,
    ) -> None:
        self.db = db
        self.flow = flow
        self.film_service = film_service
        self.hub = hub
        self._lock = threading.RLock()
        self._tasks: dict[int, asyncio.Task[Any]] = {}
        self._threads: dict[int, threading.Thread] = {}
        self._stop_flags: dict[int, threading.Event] = {}

    # ------------------------------------------------------------------
    # State & Directory Helpers
    # ------------------------------------------------------------------

    def is_running(self, series_id: int) -> bool:
        sid = int(series_id)
        with self._lock:
            task = self._tasks.get(sid)
            if task is not None and not task.done():
                return True
            th = self._threads.get(sid)
            if th is not None and th.is_alive():
                return True
        return False

    def _series_dir(self, series: dict[str, Any]) -> Path:
        raw_dir = str(series.get("output_dir") or "").strip()
        if raw_dir:
            p = Path(raw_dir)
            p.mkdir(parents=True, exist_ok=True)
            return p
        slug = str(series.get("slug") or slugify(series.get("name", "series"), fallback="series"))
        cand = _active_output_dir() / slug
        cand.mkdir(parents=True, exist_ok=True)
        return cand

    def _shared_vault_dir(self, series: dict[str, Any]) -> Path:
        vault = self._series_dir(series) / "00_nhan_vat_dao_cu"
        vault.mkdir(parents=True, exist_ok=True)
        return vault

    @staticmethod
    def _parse_bool(val: Any, default: bool = False) -> bool:
        if val is None:
            return default
        if isinstance(val, str):
            return val.strip().lower() not in ("false", "0", "off", "no", "")
        return bool(val)

    def _normalize_series_settings(
        self,
        raw_settings: dict[str, Any] | None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        global_cfg = self.db.get_settings()
        src = dict(raw_settings or {})
        if extra:
            src.update({k: v for k, v in extra.items() if v is not None})

        ep_count = max(1, min(30, int(src.get("episode_count") or 2)))
        ep_minutes = max(0.25, float(src.get("episode_minutes") or src.get("minutes") or 1.0))
        ratio = str(src.get("aspect_ratio") or global_cfg.get("default_ratio") or "16:9").strip()
        res_raw = str(src.get("resolution") or global_cfg.get("resolution") or "720p").strip().lower()
        resolution = "1080p" if res_raw == "1080p" else "720p"
        style = str(
            src.get("visual_style")
            or src.get("style")
            or "Cinematic realistic Vietnamese drama, 35mm anamorphic"
        ).strip()
        accent_vi = normalize_accent(src.get("accent") or global_cfg.get("default_accent") or "nam")
        accent_code = {"Bắc": "bac", "Trung": "trung", "Nam": "nam"}[accent_vi]
        drama_speed = float(src.get("drama_speed") if src.get("drama_speed") is not None else global_cfg.get("drama_speed", 1.05))

        custom_eps = (
            src.get("custom_episodes")
            or src.get("custom_synopses")
            or src.get("episode_synopses")
            or src.get("episode_outlines")
            or []
        )

        cold_open_val = src.get("cold_open")
        if cold_open_val is None:
            cold_open_val = global_cfg.get("cold_open", True)
        cold_open = self._parse_bool(cold_open_val, True)
        burn_subtitles = self._parse_bool(
            src.get("burn_subtitles") if "burn_subtitles" in src else global_cfg.get("burn_subtitles", False),
            False,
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
        shared_music = self._parse_bool(src.get("shared_music"), True)
        custom_bgm_path = str(src.get("custom_bgm_path") or "").strip()
        shared_bgm_path = str(src.get("shared_bgm_path") or "").strip()

        out = dict(src)
        out.update(
            {
                "idea": str(src.get("idea") or src.get("prompt") or "").strip(),
                "episode_count": ep_count,
                "episode_minutes": ep_minutes,
                "minutes": ep_minutes,
                "aspect_ratio": ratio if ratio in ("16:9", "9:16", "1:1") else "16:9",
                "resolution": resolution,
                "visual_style": style,
                "style": style,
                "accent": accent_code,
                "bgm_mood": str(src.get("bgm_mood") or "tense").strip().lower(),
                "music_mode": str(src.get("music_mode") or global_cfg.get("music_mode") or "procedural").strip().lower(),
                "shared_music": shared_music,
                "custom_bgm_path": custom_bgm_path,
                "shared_bgm_path": shared_bgm_path,
                "drama_speed": max(0.8, min(1.3, drama_speed)),
                "cold_open": cold_open,
                "burn_subtitles": burn_subtitles,
                "tight_cut": tight_cut,
                "speech_qc_enabled": speech_qc_enabled,
                "max_clip_takes": max_clip_takes,
                "qc_asr_mode": qc_asr_mode,
                "parallel_workers": parallel_workers,
                "custom_episodes": custom_eps if isinstance(custom_eps, list) else [],
            }
        )
        return out

    def _enrich_series(self, series: dict[str, Any]) -> dict[str, Any]:
        sid = int(series["id"])
        out = copy.deepcopy(series)
        settings = out.get("settings") if isinstance(out.get("settings"), dict) else {}
        bible = out.get("bible") if isinstance(out.get("bible"), dict) else {}
        sdir = self._series_dir(out)
        vault_dir = sdir / "00_nhan_vat_dao_cu"

        episodes = copy.deepcopy(out.get("episodes") or bible.get("episodes") or [])
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            fid = ep.get("film_id")
            if fid:
                f_row = self.db.get_film(int(fid))
                if f_row:
                    ep["status"] = f_row.get("status") or ep.get("status") or "idle"
                    ep["progress"] = f_row.get("progress", 0.0)
                    ep["final_video_path"] = f_row.get("final_video_path", "")
                    ep["video_path"] = f_row.get("final_video_path", "")
                    ep["srt_path"] = f_row.get("srt_path", "")
                    ep["recap_path"] = f_row.get("recap_path", "")
                    ep["has_video"] = bool(ep["final_video_path"] and Path(ep["final_video_path"]).is_file())
                    ep["has_srt"] = bool(ep["srt_path"] and Path(ep["srt_path"]).is_file())
                else:
                    ep["film_id"] = None
                    ep["has_video"] = False
                    ep["has_srt"] = False
            else:
                ep.setdefault("has_video", False)
                ep.setdefault("has_srt", False)

        out["episodes"] = episodes
        out["episode_count"] = int(settings.get("episode_count") or len(episodes) or 2)
        out["idea"] = str(out.get("idea") or settings.get("idea") or bible.get("logline") or "")
        out["central_question"] = str(bible.get("central_question") or bible.get("overarching_question") or "")
        out["address_table"] = bible.get("address_table") or []
        out["props"] = bible.get("props") or []
        out["locations"] = bible.get("locations") or []
        out["shared_vault_dir"] = str(vault_dir)
        out["is_running"] = self.is_running(sid)
        return out

    # ------------------------------------------------------------------
    # CRUD Endpoints
    # ------------------------------------------------------------------

    def create(
        self,
        data_or_name: dict[str, Any] | str = "",
        settings: dict[str, Any] | None = None,
        **extra: Any,
    ) -> _DualDict:
        """Create a Multi-Episode Series project with shared reference vault."""
        if isinstance(data_or_name, dict):
            payload = dict(data_or_name)
            if extra:
                payload.update(extra)
            name = str(payload.get("name") or payload.get("title") or "").strip()
            nested = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
            merged_in = {**payload, **nested, **(settings or {})}
        else:
            name = str(data_or_name or extra.get("name") or "").strip()
            merged_in = {**(settings or {}), **extra}

        norm_settings = self._normalize_series_settings(merged_in)
        idea = norm_settings.get("idea", "")
        if not name:
            name = (idea[:42].strip() + ("…" if len(idea) > 42 else "")) if idea else "Phim Bộ Mới"

        created = self.db.create_series(name=name, settings=norm_settings)
        sid = int(created["id"])
        base_slug = created["slug"]

        # Prefer output/<series_slug>/ (falling back to <series_slug>_<id> only if another series already owns that folder)
        out_root = _active_output_dir()
        sdir = out_root / base_slug
        existing_others = [
            s for s in self.db.list_series() if int(s["id"]) != sid and str(s.get("output_dir") or "") == str(sdir)
        ]
        if existing_others:
            sdir = out_root / f"{base_slug}_{sid}"
        (sdir / "00_nhan_vat_dao_cu").mkdir(parents=True, exist_ok=True)

        # Initialize initial episode placeholders so UI renders Episode cards right away
        ep_count = int(norm_settings["episode_count"])
        custom_eps = norm_settings.get("custom_episodes") or []
        initial_eps: list[dict[str, Any]] = []
        for ep_no in range(1, ep_count + 1):
            custom_syn = ""
            if ep_no - 1 < len(custom_eps):
                item = custom_eps[ep_no - 1]
                custom_syn = str(item.get("synopsis") or item.get("summary") or item if isinstance(item, dict) else item).strip()
            initial_eps.append(
                {
                    "episode_num": ep_no,
                    "title": f"Tập {ep_no}",
                    "synopsis": custom_syn or f"Chờ lập Kinh Thánh Bộ Phim cho Tập {ep_no}...",
                    "summary": custom_syn or f"Chờ lập Kinh Thánh Bộ Phim cho Tập {ep_no}...",
                    "hook": "",
                    "status": "pending",
                    "film_id": None,
                }
            )

        self.db.update_series(
            sid,
            output_dir=str(sdir),
            idea=idea,
            settings=norm_settings,
            episodes=initial_eps,
        )
        detail = self.get_detail(sid)
        assert detail is not None
        self.hub.log(f"Đã tạo dự án Phim Bộ '{name}' (#{sid}, {ep_count} tập).", level="info", series_id=sid)
        self.hub.publish("series_created", {"series_id": sid, "series": detail})
        return _DualDict(detail)

    def get_detail(self, series_id: int) -> _DualDict | None:
        raw = self.db.get_series(int(series_id))
        if raw is None:
            return None
        return _DualDict(self._enrich_series(raw))

    get = get_detail

    def list_all(self) -> _DualList:
        rows = self.db.list_series()
        return _DualList(self._enrich_series(r) for r in rows)

    def delete(self, series_id: int) -> _DualDict:
        sid = int(series_id)
        with self._lock:
            th = self._threads.get(sid)
        self.stop_run(sid)
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.5)
        series = self.db.get_series(sid)
        if series:
            for ep in series.get("episodes") or []:
                if isinstance(ep, dict) and ep.get("film_id"):
                    self.film_service.stop_run(int(ep["film_id"]))
        self.db.delete_series(sid)
        self.hub.log(f"Đã xóa dự án Phim Bộ #{sid}.", level="info", series_id=sid)
        self.hub.publish("series_deleted", {"series_id": sid})
        return _DualDict({"ok": True, "deleted_id": sid})

    def update_settings(self, series_id: int, patch: dict[str, Any]) -> _DualDict:
        sid = int(series_id)
        series = self.db.get_series(sid)
        if series is None:
            raise KeyError(f"Không tìm thấy phim bộ #{sid}")

        patch_in = dict(patch or {})
        nested = patch_in.pop("settings", None)
        if isinstance(nested, dict):
            patch_in = {**nested, **patch_in}

        cur_settings = series.get("settings") if isinstance(series.get("settings"), dict) else {}
        merged = self._normalize_series_settings({**cur_settings, **patch_in})

        updates: dict[str, Any] = {
            "settings": merged,
            "idea": merged.get("idea") or series.get("idea") or "",
        }
        if "name" in patch_in and str(patch_in["name"]).strip():
            updates["name"] = str(patch_in["name"]).strip()

        # Resize episodes list if episode_count increased/decreased before production
        eps = copy.deepcopy(series.get("episodes") or [])
        target_n = int(merged["episode_count"])
        if len(eps) < target_n:
            for ep_no in range(len(eps) + 1, target_n + 1):
                eps.append(
                    {
                        "episode_num": ep_no,
                        "title": f"Tập {ep_no}",
                        "synopsis": f"Diễn biến Tập {ep_no}",
                        "summary": f"Diễn biến Tập {ep_no}",
                        "hook": "",
                        "status": "pending",
                        "film_id": None,
                    }
                )
            updates["episodes"] = eps

        self.db.update_series(sid, **updates)
        detail = self.get_detail(sid)
        assert detail is not None
        self.hub.publish("series_updated", {"series_id": sid, "series": detail})
        return _DualDict(detail)

    def update_character(self, series_id: int, char_id: str, patch: dict[str, Any]) -> _DualDict:
        sid = int(series_id)
        series = self.db.get_series(sid)
        if series is None:
            raise KeyError(f"Không tìm thấy phim bộ #{sid}")

        bible = copy.deepcopy(series.get("bible") or {})
        refs = copy.deepcopy(series.get("refs") or [])
        target_key = str(char_id or "").strip().lower()
        target_slug = slugify_vi(target_key, "")

        def _match(item: dict[str, Any]) -> bool:
            cid = str(item.get("id") or "").strip().lower()
            cname = str(item.get("name") or "").strip().lower()
            return target_key in (cid, cname) or (bool(target_slug) and target_slug in (slugify_vi(cid, ""), slugify_vi(cname, "")))

        chars = list(bible.get("characters") or series.get("cast") or [])
        matched = False
        for idx, ch in enumerate(chars):
            if _match(ch):
                chars[idx] = {**ch, **{k: v for k, v in (patch or {}).items() if k != "regenerate"}}
                matched = True
                break

        props = list(bible.get("props") or [])
        if not matched:
            for idx, pr in enumerate(props):
                if _match(pr):
                    props[idx] = {**pr, **{k: v for k, v in (patch or {}).items() if k != "regenerate"}}
                    break

        accent_vi = normalize_accent(bible.get("accent") or series.get("settings", {}).get("accent") or "Nam")
        if chars:
            chars = cast_voices(chars, accent=accent_vi)
            bible["characters"] = chars
            bible["address_table"] = clean_address_table(bible.get("address_table"), chars)
        if props:
            bible["props"] = props

        style = bible.get("visual_style") or series.get("settings", {}).get("visual_style") or "Cinematic realistic"
        ratio = bible.get("aspect_ratio") or series.get("settings", {}).get("aspect_ratio") or "16:9"
        for r in refs:
            if _match(r):
                for k in ("name", "role", "appearance", "wardrobe", "description", "prompt", "image_path"):
                    if k in (patch or {}):
                        r[k] = patch[k]
                if "prompt" not in (patch or {}):
                    locs = bible.get("locations") or []
                    obj = (
                        next((c for c in chars if _match(c)), None)
                        or next((p for p in props if _match(p)), None)
                        or next((l for l in locs if _match(l)), None)
                    )
                    if obj:
                        r["prompt"] = build_ref_prompt(obj, kind=r.get("kind", "character"), visual_style=style, aspect_ratio=ratio)

        self.db.update_series(sid, bible=bible, cast=chars, refs=refs)

        # Propagate updated character/prop metadata to already-created episode films
        for ep in series.get("episodes") or []:
            if isinstance(ep, dict) and ep.get("film_id"):
                try:
                    self.film_service.update_character(int(ep["film_id"]), char_id, patch)
                except Exception as exc:
                    self.hub.log(
                        f"[Phim Bộ #{sid}] Không đồng bộ được chỉnh sửa nhân vật '{char_id}' sang tập {ep.get('episode_num')}: {exc}",
                        level="warn",
                        series_id=sid,
                    )

        detail = self.get_detail(sid)
        assert detail is not None
        self.hub.publish("series_updated", {"series_id": sid, "series": detail})
        return _DualDict(detail)

    def set_ref_image(
        self,
        series_id: int,
        ref_id: str,
        filename: str,
        raw_bytes: bytes,
    ) -> _DualDict:
        """Validate, sanitize via Pillow, save shared PNG into 00_nhan_vat_dao_cu/, and sync existing episodes."""
        sid = int(series_id)
        series = self.db.get_series(sid)
        if series is None:
            raise KeyError(f"Không tìm thấy phim bộ #{sid}")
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

        vault_dir = self._shared_vault_dir(series)
        safe_rid = slugify_vi(ref_id or Path(filename or "ref").stem, fallback="ref")
        out_png = vault_dir / f"custom_{safe_rid}.png"
        im.save(out_png, format="PNG", optimize=True)

        bible = copy.deepcopy(series.get("bible") or {})
        refs = copy.deepcopy(series.get("refs") or [])
        cast_list = copy.deepcopy(series.get("cast") or bible.get("characters") or [])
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
                    "role": "Tham chiếu chung tùy chỉnh",
                    "image_path": str(out_png),
                    "prompt": f"Custom uploaded reference for {ref_id or safe_rid}",
                }
            )

        self.db.update_series(sid, bible=bible, cast=cast_list, refs=refs)

        for ep in series.get("episodes") or []:
            if isinstance(ep, dict) and ep.get("film_id"):
                try:
                    self.film_service.set_ref_image(int(ep["film_id"]), ref_id, filename, raw_bytes)
                except Exception as exc:
                    self.hub.log(
                        f"[Phim Bộ #{sid}] Không đồng bộ ảnh tham chiếu '{ref_id}' sang tập {ep.get('episode_num')}: {exc}",
                        level="warn",
                        series_id=sid,
                    )

        detail = self.get_detail(sid)
        assert detail is not None
        self.hub.log(f"[Phim Bộ #{sid}] Đã gắn ảnh tham chiếu chung cho '{ref_id}' ({out_png.name}).", level="info", series_id=sid)
        self.hub.publish("series_updated", {"series_id": sid, "series": detail})
        return _DualDict(detail)

    def set_custom_bgm(
        self,
        series_id: int,
        filename: str,
        raw_bytes: bytes,
    ) -> _DualDict:
        """Validate and attach a custom theme music audio file shared across all episodes."""
        sid = int(series_id)
        series = self.db.get_series(sid)
        if series is None:
            raise KeyError(f"Không tìm thấy phim bộ #{sid}")

        ext = Path(str(filename or "")).suffix.lower()
        if ext not in {".mp3", ".wav", ".m4a", ".ogg"}:
            raise ValueError(f"Định dạng nhạc nền không hỗ trợ ('{ext or 'none'}'). Chỉ chấp nhận .mp3, .wav, .m4a, .ogg.")
        if not raw_bytes or len(raw_bytes) > 50 * 1024 * 1024:
            raise ValueError("Kích thước file nhạc nền phải từ 1 byte đến 50 MB.")

        vault_dir = self._shared_vault_dir(series)
        out_bgm = vault_dir / f"custom_series_bgm{ext}"
        out_bgm.write_bytes(raw_bytes)

        settings = self._normalize_series_settings(series.get("settings"))
        settings["custom_bgm_path"] = str(out_bgm)
        settings["shared_bgm_path"] = str(out_bgm)
        settings["music_mode"] = "custom"
        self.db.update_series(sid, settings=settings)

        for ep in series.get("episodes") or []:
            if isinstance(ep, dict) and ep.get("film_id") and self.db.get_film(int(ep["film_id"])):
                try:
                    self.film_service.update_settings(
                        int(ep["film_id"]),
                        {"custom_bgm_path": str(out_bgm), "music_mode": "custom"},
                    )
                except Exception as exc:
                    self.hub.log(
                        f"[Phim Bộ #{sid}] Không đồng bộ nhạc nền sang tập {ep.get('episode_num')}: {exc}",
                        level="warn",
                        series_id=sid,
                    )

        detail = self.get_detail(sid)
        assert detail is not None
        self.hub.log(f"[Phim Bộ #{sid}] Đã gắn nhạc chủ đề chung: {out_bgm.name}.", level="info", series_id=sid)
        self.hub.publish("series_updated", {"series_id": sid, "series": detail})
        return _DualDict(detail)

    def update_episode(self, series_id: int, episode_num: int, patch: dict[str, Any]) -> _DualDict:
        sid = int(series_id)
        ep_no = int(episode_num)
        series = self.db.get_series(sid)
        if series is None:
            raise KeyError(f"Không tìm thấy phim bộ #{sid}")

        episodes = copy.deepcopy(series.get("episodes") or [])
        bible = copy.deepcopy(series.get("bible") or {})
        data = dict(patch or {})

        updated_ep: dict[str, Any] | None = None
        for ep in episodes:
            if isinstance(ep, dict) and int(ep.get("episode_num") or 0) == ep_no:
                for key in ("title", "synopsis", "summary", "hook", "turning_point", "status"):
                    if key in data and data[key] is not None:
                        ep[key] = str(data[key])
                if "synopsis" in data and "summary" not in data:
                    ep["summary"] = str(data["synopsis"])
                elif "summary" in data and "synopsis" not in data:
                    ep["synopsis"] = str(data["summary"])
                updated_ep = ep
                break

        if updated_ep is None:
            syn = str(data.get("synopsis") or data.get("summary") or f"Diễn biến Tập {ep_no}")
            updated_ep = {
                "episode_num": ep_no,
                "title": str(data.get("title") or f"Tập {ep_no}"),
                "synopsis": syn,
                "summary": syn,
                "hook": str(data.get("hook") or ""),
                "turning_point": str(data.get("turning_point") or syn),
                "status": "pending",
                "film_id": None,
            }
            episodes.append(updated_ep)

        if isinstance(bible.get("episodes"), list):
            for bep in bible["episodes"]:
                if isinstance(bep, dict) and int(bep.get("episode_num") or 0) == ep_no:
                    bep.update({k: updated_ep[k] for k in ("title", "synopsis", "summary", "hook", "turning_point") if k in updated_ep})

        self.db.update_series(sid, episodes=episodes, bible=bible)

        if updated_ep.get("film_id"):
            fid = int(updated_ep["film_id"])
            if self.db.get_film(fid):
                self.film_service.update_settings(
                    fid,
                    {
                        "name": f"{series['name']} — Tập {ep_no}: {updated_ep['title']}",
                        "episode_title": updated_ep["title"],
                        "idea": f"{updated_ep['synopsis']} (Kết tập: {updated_ep.get('hook', '')})",
                    },
                )

        detail = self.get_detail(sid)
        assert detail is not None
        self.hub.publish("series_updated", {"series_id": sid, "series": detail})
        return _DualDict(detail)

    # ------------------------------------------------------------------
    # Episode Film Provisioning & Continuity Context Injection
    # ------------------------------------------------------------------

    def _collect_prior_summaries(self, series: dict[str, Any], episode_num: int) -> list[str]:
        summaries: list[str] = []
        for ep in series.get("episodes") or []:
            if not isinstance(ep, dict):
                continue
            en = int(ep.get("episode_num") or 0)
            if 1 <= en < episode_num:
                detail_txt = str(ep.get("synopsis") or ep.get("summary") or "")
                fid = ep.get("film_id")
                if fid:
                    prev_film = self.db.get_film(int(fid))
                    if prev_film and isinstance(prev_film.get("bible"), dict):
                        fb = prev_film["bible"]
                        sc_bits = [str(s.get("summary") or "") for s in (fb.get("scenes") or []) if s.get("summary")]
                        if sc_bits:
                            detail_txt = " ".join(sc_bits)
                hook_txt = str(ep.get("hook") or "")
                summaries.append(
                    f"- Tập {en} ({ep.get('title', '')}): {detail_txt}"
                    + (f" [Cliffhanger cuối Tập {en}: {hook_txt}]" if hook_txt else "")
                )
        return summaries

    def _resolve_shared_bgm_path(self, series: dict[str, Any], settings: dict[str, Any]) -> str:
        """Resolve an existing shared theme BGM file on disk (custom upload, shared Ep 1 theme, or completed Ep 1 audio)."""
        music_mode = str(settings.get("music_mode") or "procedural").strip().lower()
        if music_mode in ("none", "off", "mute"):
            return ""
        for key in ("custom_bgm_path", "shared_bgm_path"):
            p = str(settings.get(key) or "").strip()
            if p and Path(p).is_file() and Path(p).stat().st_size > 0:
                return p
        if not settings.get("shared_music", True):
            return ""
        for ep in series.get("episodes") or []:
            if isinstance(ep, dict) and ep.get("film_id"):
                ep_film = self.db.get_film(int(ep["film_id"]))
                if ep_film:
                    harvested = self._harvest_shared_music(int(series["id"]), ep_film)
                    if harvested:
                        return harvested
        return ""

    def _harvest_shared_music(self, series_id: int, ep_film: dict[str, Any] | None) -> str:
        """Promote Episode 1's generated BGM into 00_nhan_vat_dao_cu/series_theme_bgm.* so later episodes reuse it."""
        if not ep_film:
            return ""
        series = self.db.get_series(int(series_id))
        if series is None:
            return ""
        settings = self._normalize_series_settings(series.get("settings"))
        if not settings.get("shared_music", True):
            return ""
        if str(settings.get("music_mode") or "").lower() in ("none", "off", "mute"):
            return ""

        for key in ("custom_bgm_path", "shared_bgm_path"):
            cur = str(settings.get(key) or "").strip()
            if cur and Path(cur).is_file() and Path(cur).stat().st_size > 0:
                return cur

        cand_str = str(ep_film.get("bgm_path") or (ep_film.get("settings") or {}).get("custom_bgm_path") or "").strip()
        if not cand_str or not Path(cand_str).is_file() or Path(cand_str).stat().st_size == 0:
            return ""

        src_bgm = Path(cand_str)
        vault_dir = self._shared_vault_dir(series)
        dst_bgm = vault_dir / f"series_theme_bgm{src_bgm.suffix or '.wav'}"
        if src_bgm.resolve() != dst_bgm.resolve():
            shutil.copy2(src_bgm, dst_bgm)

        settings["shared_bgm_path"] = str(dst_bgm)
        self.db.update_series(int(series_id), settings=settings)
        return str(dst_bgm)

    @staticmethod
    def _normalize_voiceprint_map(raw: Any) -> dict[str, list[float]]:
        out: dict[str, list[float]] = {}
        if not isinstance(raw, dict):
            return out
        for name, vec in raw.items():
            key = str(name or "").strip()
            if not key or not isinstance(vec, (list, tuple)) or not vec:
                continue
            nums: list[float] = []
            for x in vec:
                try:
                    nums.append(float(x))
                except (TypeError, ValueError):
                    nums = []
                    break
            if nums:
                out[key] = nums
        return out

    def _load_series_voiceprints(self, series: dict[str, Any]) -> dict[str, list[float]]:
        """Load cross-episode character voiceprint anchors from 00_nhan_vat_dao_cu/voiceprints.json."""
        vp_path = self._shared_vault_dir(series) / "voiceprints.json"
        if not vp_path.is_file():
            return {}
        try:
            data = json.loads(vp_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return self._normalize_voiceprint_map(data)

    def _merge_series_voiceprints(self, series_id: int, ep_voiceprints: Any) -> dict[str, list[float]]:
        """Persist & blend episode voiceprint anchors into 00_nhan_vat_dao_cu/voiceprints.json."""
        series = self.db.get_series(int(series_id))
        if series is None:
            return {}
        existing = self._load_series_voiceprints(series)
        incoming = self._normalize_voiceprint_map(ep_voiceprints)
        if not incoming:
            return existing

        merged = dict(existing)
        changed = False
        for char_name, vec in incoming.items():
            prev = merged.get(char_name)
            if prev and len(prev) == len(vec):
                # Keep early episode anchor dominant while smoothing across clean takes
                blended = [round((0.65 * a) + (0.35 * b), 6) for a, b in zip(prev, vec)]
                if blended != prev:
                    merged[char_name] = blended
                    changed = True
            elif prev != vec:
                merged[char_name] = list(vec)
                changed = True

        if changed or not (self._shared_vault_dir(series) / "voiceprints.json").is_file():
            vault_dir = self._shared_vault_dir(series)
            vault_dir.mkdir(parents=True, exist_ok=True)
            (vault_dir / "voiceprints.json").write_text(
                json.dumps(merged, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return merged

    def ensure_episode_film(
        self,
        series_id: int,
        episode_num: int | dict[str, Any] = 1,
    ) -> _DualDict:
        """Ensure Episode `episode_num` has a linked Film row configured with shared vault & continuity."""
        sid = int(series_id)
        if isinstance(episode_num, dict):
            ep_no = int(episode_num.get("episode_num") or episode_num.get("ep_num") or episode_num.get("episode") or 1)
        else:
            ep_no = max(1, int(episode_num or 1))

        series = self.db.get_series(sid)
        if series is None:
            raise KeyError(f"Không tìm thấy phim bộ #{sid}")

        settings = self._normalize_series_settings(series.get("settings"))
        stored_bible = series.get("bible") if isinstance(series.get("bible"), dict) and series.get("bible") else None
        effective_bible = stored_bible or normalize_series_bible(
            {}, idea=settings.get("idea", ""), settings={**settings, "name": series["name"]}
        )

        episodes = copy.deepcopy(series.get("episodes") or effective_bible.get("episodes") or [])
        ep_obj = next((e for e in episodes if isinstance(e, dict) and int(e.get("episode_num") or 0) == ep_no), None)
        if ep_obj is None:
            ep_obj = {
                "episode_num": ep_no,
                "title": f"Tập {ep_no}",
                "synopsis": f"Diễn biến Tập {ep_no} của {series['name']}",
                "summary": f"Diễn biến Tập {ep_no} của {series['name']}",
                "hook": "",
                "status": "pending",
                "film_id": None,
            }
            episodes.append(ep_obj)

        total_eps = max(len(episodes), int(settings.get("episode_count") or len(episodes) or 1))
        next_ep_obj = next((e for e in episodes if isinstance(e, dict) and int(e.get("episode_num") or 0) == ep_no + 1), None)
        next_card_meta: dict[str, Any] | None = None
        if ep_no < total_eps:
            next_card_meta = {
                "episode_num": ep_no + 1,
                "title": str((next_ep_obj or {}).get("title") or f"Tập {ep_no + 1}"),
                "hook": str(ep_obj.get("hook") or (next_ep_obj or {}).get("synopsis") or ""),
            }

        sdir = self._series_dir(series)
        vault_dir = self._shared_vault_dir(series)
        ep_dir = sdir / f"tap_{ep_no:02d}"
        ep_dir.mkdir(parents=True, exist_ok=True)

        prior_summaries = self._collect_prior_summaries(series, ep_no)
        series_ctx = {
            "series_id": sid,
            "series_bible": effective_bible,
            "episode_num": ep_no,
            "prior_summaries": prior_summaries,
        }

        ep_idea = (
            f"Tập {ep_no} ({ep_obj.get('title', '')}): {ep_obj.get('synopsis', '')}. "
            f"Kết tập bằng cliffhanger: {ep_obj.get('hook', '')}"
        ).strip()

        shared_bgm = self._resolve_shared_bgm_path(series, settings)
        ep_music_mode = "custom" if shared_bgm else settings["music_mode"]
        series_voiceprints = self._load_series_voiceprints(series)

        ep_film_settings: dict[str, Any] = {
            "idea": ep_idea,
            "minutes": float(settings.get("episode_minutes") or 1.0),
            "aspect_ratio": settings["aspect_ratio"],
            "resolution": settings["resolution"],
            "visual_style": settings["visual_style"],
            "style": settings["visual_style"],
            "accent": settings["accent"],
            "bgm_mood": effective_bible.get("bgm_mood") or settings["bgm_mood"],
            "music_mode": ep_music_mode,
            "drama_speed": settings["drama_speed"],
            "cold_open": settings["cold_open"],
            "burn_subtitles": settings["burn_subtitles"],
            "tight_cut": settings["tight_cut"],
            "speech_qc_enabled": settings["speech_qc_enabled"],
            "max_clip_takes": settings["max_clip_takes"],
            "qc_asr_mode": settings["qc_asr_mode"],
            "parallel_workers": settings["parallel_workers"],
            "series_voiceprints": series_voiceprints,
            "series_id": sid,
            "series_title": effective_bible.get("title") or series["name"],
            "episode_num": ep_no,
            "episode_title": ep_obj.get("title") or f"Tập {ep_no}",
            "shared_refs_dir": str(vault_dir),
            "series_ctx": series_ctx,
            "next_episode": next_card_meta,
        }
        if shared_bgm:
            ep_film_settings["custom_bgm_path"] = shared_bgm

        existing_fid = ep_obj.get("film_id")
        film_row = self.db.get_film(int(existing_fid)) if existing_fid else None
        if film_row is None:
            for cand in self.db.list_films(include_episodes=True):
                if cand.get("series_id") == sid and cand.get("episode_num") == ep_no:
                    film_row = cand
                    break

        film_name = f"{series['name']} — Tập {ep_no}: {ep_obj.get('title') or f'Tập {ep_no}'}"
        shared_refs = copy.deepcopy(series.get("refs") or [])
        shared_cast = copy.deepcopy(series.get("cast") or (stored_bible or {}).get("characters") or [])

        if film_row is None:
            created_film = self.film_service.create(
                name=film_name,
                settings=ep_film_settings,
                series_id=sid,
                episode_num=ep_no,
                output_dir=ep_dir,
            )
            fid = int(created_film["id"])
            if shared_refs or shared_cast:
                self.db.update_film(fid, refs=shared_refs, cast=shared_cast)
        else:
            fid = int(film_row["id"])
            cur_f_settings = film_row.get("settings") or {}
            merged_f_settings = {**cur_f_settings, **ep_film_settings}
            # Preserve an existing episode-level custom BGM unless series explicitly enforces one
            if not shared_bgm and cur_f_settings.get("custom_bgm_path"):
                merged_f_settings["custom_bgm_path"] = cur_f_settings["custom_bgm_path"]
            has_shots = bool(self.db.get_shots(fid))
            upd_fields: dict[str, Any] = {
                "name": film_name,
                "output_dir": str(ep_dir),
                "settings": merged_f_settings,
            }
            if not has_shots and not str(film_row.get("idea") or "").strip():
                upd_fields["idea"] = ep_idea
            elif not has_shots:
                upd_fields["idea"] = ep_idea
            if shared_refs:
                upd_fields["refs"] = shared_refs
            if shared_cast:
                upd_fields["cast"] = shared_cast
            self.db.update_film(fid, **upd_fields)

        ep_obj["film_id"] = fid
        self.db.update_series(sid, episodes=episodes)
        film_detail = self.film_service.get_detail(fid)
        return _DualDict(
            {
                "ok": True,
                "series_id": sid,
                "episode_num": ep_no,
                "film_id": fid,
                "id": fid,
                "film": film_detail,
            }
        )

    # ------------------------------------------------------------------
    # Multi-Episode Pipeline Orchestration
    # ------------------------------------------------------------------

    def _check_stop(self, series_id: int, stop_ev: threading.Event | None) -> None:
        if stop_ev is not None and stop_ev.is_set():
            raise PipelineStoppedError(f"Đã dừng sản xuất Phim Bộ #{series_id} theo yêu cầu.")

    def stop_run(self, series_id: int) -> _DualDict:
        sid = int(series_id)
        with self._lock:
            ev = self._stop_flags.get(sid)
            if ev is not None:
                ev.set()
            task = self._tasks.get(sid)
            if task is not None and not task.done():
                task.cancel()

        series = self.db.get_series(sid)
        if series:
            for ep in series.get("episodes") or []:
                if isinstance(ep, dict) and ep.get("film_id"):
                    self.film_service.stop_run(int(ep["film_id"]))
            if series.get("status") == "running":
                self.db.update_series(sid, status="stopped", error="")

        self.hub.log(f"Đã gửi tín hiệu dừng sản xuất Phim Bộ #{sid}.", level="warn", series_id=sid)
        self.hub.publish("series_stopped", {"series_id": sid})
        return _DualDict({"ok": True, "series_id": sid, "status": "stopped"})

    def start_run(
        self,
        series_id: int,
        step: str = "all",
        *,
        force: bool = False,
    ) -> _DualDict:
        """Start asynchronous Series production ('all' | 'bible' | 'refs' | 'episodes' | 'episode:N')."""
        sid = int(series_id)
        series = self.db.get_series(sid)
        if series is None:
            raise KeyError(f"Không tìm thấy phim bộ #{sid}")

        if self.is_running(sid):
            return _DualDict({"ok": True, "series_id": sid, "step": step, "status": "running", "already_running": True})

        stop_ev = threading.Event()
        with self._lock:
            self._stop_flags[sid] = stop_ev

        self.db.update_series(sid, status="running", step=step, error="")
        self.hub.publish("series_status", {"series_id": sid, "status": "running", "step": step})

        def _spawn_thread_fallback() -> None:
            def _worker() -> None:
                try:
                    asyncio.run(self.run_pipeline(sid, step=step, force=force, external_stop=stop_ev))
                except Exception:
                    pass
                finally:
                    with self._lock:
                        self._threads.pop(sid, None)

            th = threading.Thread(target=_worker, name=f"series-run-{sid}", daemon=True)
            with self._lock:
                self._threads[sid] = th
            th.start()

        try:
            loop = asyncio.get_running_loop()

            async def _task_entry() -> None:
                try:
                    await self.run_pipeline(sid, step=step, force=force, external_stop=stop_ev)
                except asyncio.CancelledError:
                    if not stop_ev.is_set():
                        _spawn_thread_fallback()
                finally:
                    with self._lock:
                        self._tasks.pop(sid, None)

            task = loop.create_task(_task_entry())
            with self._lock:
                self._tasks[sid] = task
        except RuntimeError:
            _spawn_thread_fallback()

        return _DualDict({"ok": True, "series_id": sid, "step": step, "status": "running"})

    async def run_pipeline(
        self,
        series_id: int,
        step: str = "all",
        *,
        force: bool = False,
        external_stop: threading.Event | None = None,
    ) -> dict[str, Any]:
        sid = int(series_id)
        stop_ev = external_stop
        if stop_ev is None:
            with self._lock:
                stop_ev = self._stop_flags.get(sid)
                if stop_ev is None:
                    stop_ev = threading.Event()
                    self._stop_flags[sid] = stop_ev

        req_step = str(step or "all").strip().lower()
        self.db.update_series(sid, status="running", step=req_step, error="")
        self.hub.log(f"Bắt đầu sản xuất Phim Bộ #{sid} (bước: {req_step})...", level="info", series_id=sid)

        try:
            if req_step == "bible":
                await self._stage_series_bible(sid, stop_ev, force=True)
            elif req_step == "refs":
                cur = self.db.get_series(sid) or {}
                if not cur.get("bible"):
                    await self._stage_series_bible(sid, stop_ev, force=False)
                await self._stage_shared_refs(sid, stop_ev, force=force)
            elif req_step.startswith("episode:"):
                ep_num = int(req_step.split(":", 1)[1])
                cur = self.db.get_series(sid) or {}
                if not cur.get("bible"):
                    await self._stage_series_bible(sid, stop_ev, force=False)
                cur = self.db.get_series(sid) or {}
                if not cur.get("refs") or any(not (r.get("image_path") and Path(r["image_path"]).is_file()) for r in cur.get("refs", [])):
                    await self._stage_shared_refs(sid, stop_ev, force=False)
                await self._run_single_episode(sid, ep_num, stop_ev, force=force)
            elif req_step in ("all", "episodes"):
                cur = self.db.get_series(sid) or {}
                if req_step == "all" and (force or not cur.get("bible")):
                    await self._stage_series_bible(sid, stop_ev, force=force)
                elif not cur.get("bible"):
                    await self._stage_series_bible(sid, stop_ev, force=False)

                await self._stage_shared_refs(sid, stop_ev, force=force)

                cur = self.db.get_series(sid) or {}
                eps = cur.get("episodes") or []
                total_eps = len(eps)
                for idx, ep in enumerate(eps):
                    self._check_stop(sid, stop_ev)
                    ep_no = int(ep.get("episode_num") or (idx + 1))
                    if not force and isinstance(ep, dict) and ep.get("film_id"):
                        ep_film = self.db.get_film(int(ep["film_id"]))
                        if (
                            ep_film
                            and ep_film.get("status") == "completed"
                            and ep_film.get("final_video_path")
                            and Path(ep_film["final_video_path"]).is_file()
                            and Path(ep_film["final_video_path"]).stat().st_size > 0
                        ):
                            self._harvest_shared_music(sid, ep_film)
                            self._merge_series_voiceprints(sid, ep_film.get("voiceprints"))
                            self.hub.log(f"[Phim Bộ #{sid}] Tập {ep_no} đã hoàn thành — bỏ qua khi chạy tiếp.", level="info", series_id=sid)
                            continue
                    base_prog = 25.0 + 75.0 * (idx / max(1, total_eps))
                    self.db.update_series(sid, step=f"episode:{ep_no}", progress=round(base_prog, 1))
                    self.hub.publish(
                        "series_progress",
                        {"series_id": sid, "step": f"episode:{ep_no}", "episode_num": ep_no, "progress": round(base_prog, 1)},
                    )
                    await self._run_single_episode(sid, ep_no, stop_ev, force=force)
            else:
                raise ValueError(f"Bước sản xuất phim bộ không hợp lệ: {req_step}")

            cur = self.db.get_series(sid) or {}
            eps_now = self._enrich_series(cur).get("episodes") or []
            all_eps_done = bool(eps_now) and all(ep.get("has_video") for ep in eps_now)
            final_status = "completed" if all_eps_done else "ready"
            self.db.update_series(sid, status=final_status, step="done", progress=100.0, error="")
            detail = self.get_detail(sid)
            assert detail is not None
            self.hub.log(f"Hoàn tất bước '{req_step}' cho Phim Bộ '{detail['name']}' (#{sid})!", level="info", series_id=sid)
            self.hub.publish("series_completed", {"series_id": sid, "step": req_step, "series": detail})
            return dict(detail)

        except PipelineStoppedError as stop_exc:
            self.db.update_series(sid, status="stopped", error="")
            self.hub.log(str(stop_exc), level="warn", series_id=sid)
            self.hub.publish("series_stopped", {"series_id": sid})
            return dict(self.get_detail(sid) or {})
        except asyncio.CancelledError:
            if stop_ev.is_set():
                self.db.update_series(sid, status="stopped", error="")
                self.hub.publish("series_stopped", {"series_id": sid})
            raise
        except Exception as exc:
            err_msg = str(exc)
            self.db.update_series(sid, status="error", error=err_msg)
            self.hub.log(f"Lỗi sản xuất Phim Bộ #{sid}: {err_msg}", level="error", series_id=sid)
            self.hub.publish("series_error", {"series_id": sid, "error": err_msg})
            raise

    async def _stage_series_bible(self, series_id: int, stop_ev: threading.Event, *, force: bool = False) -> None:
        self._check_stop(series_id, stop_ev)
        series = self.db.get_series(series_id)
        assert series is not None
        settings = self._normalize_series_settings(series.get("settings"))
        idea = str(series.get("idea") or settings.get("idea") or series["name"]).strip()

        self.db.update_series(series_id, step="bible", progress=5.0)
        self.hub.log(f"[Phim Bộ #{series_id}] Đang lập Kinh Thánh Phim Bộ ({settings['episode_count']} tập)...", level="info", series_id=series_id)

        prompt = build_series_plan_prompt(idea, {**settings, "name": series["name"]})
        raw_bible = await self.flow.generate_json(prompt, schema_hint="series_bible")
        bible = normalize_series_bible(raw_bible, idea=idea, settings={**settings, "name": series["name"]})

        # Preserve any already-linked episode film_ids
        prev_film_ids = {
            int(e["episode_num"]): e.get("film_id")
            for e in (series.get("episodes") or [])
            if isinstance(e, dict) and e.get("episode_num") is not None and e.get("film_id")
        }
        for ep in bible["episodes"]:
            en = int(ep["episode_num"])
            if en in prev_film_ids:
                ep["film_id"] = prev_film_ids[en]

        style = bible.get("visual_style") or settings["visual_style"]
        ratio = bible.get("aspect_ratio") or settings["aspect_ratio"]
        existing_refs = {str(r.get("id")): r for r in (series.get("refs") or []) if isinstance(r, dict) and r.get("id")}
        refs: list[dict[str, Any]] = []

        for ch in bible.get("characters") or []:
            cid = str(ch["id"])
            prev = existing_refs.get(cid, {})
            refs.append(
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
            refs.append(
                {
                    "id": pid,
                    "kind": "prop",
                    "name": pr["name"],
                    "role": "Đạo cụ dùng chung",
                    "description": pr.get("description", ""),
                    "prompt": prev.get("prompt") or build_ref_prompt(pr, kind="prop", visual_style=style, aspect_ratio=ratio),
                    "image_path": prev.get("image_path", ""),
                }
            )
        for loc in bible.get("locations") or []:
            lid = str(loc["id"])
            prev = existing_refs.get(lid, {})
            refs.append(
                {
                    "id": lid,
                    "kind": "scene",
                    "name": loc["name"],
                    "role": "Bối cảnh rỗng dùng chung (Empty Scene Plate)",
                    "description": loc.get("description", ""),
                    "prompt": prev.get("prompt") or build_ref_prompt(loc, kind="scene", visual_style=style, aspect_ratio=ratio),
                    "image_path": prev.get("image_path", ""),
                }
            )

        sdir = self._series_dir(series)
        (sdir / "series_bible.json").write_text(json.dumps(bible, ensure_ascii=False, indent=2), encoding="utf-8")

        self.db.update_series(
            series_id,
            bible=bible,
            cast=bible.get("characters") or [],
            episodes=bible["episodes"],
            refs=refs,
            step="bible",
            progress=12.0,
        )
        self.hub.publish("series_updated", {"series_id": series_id, "series": self.get_detail(series_id)})

    async def _stage_shared_refs(self, series_id: int, stop_ev: threading.Event, *, force: bool = False) -> None:
        self._check_stop(series_id, stop_ev)
        series = self.db.get_series(series_id)
        assert series is not None
        settings = self._normalize_series_settings(series.get("settings"))
        bible = copy.deepcopy(series.get("bible") or {})
        refs = copy.deepcopy(series.get("refs") or [])
        vault_dir = self._shared_vault_dir(series)
        ratio = str(bible.get("aspect_ratio") or settings["aspect_ratio"])

        self.db.update_series(series_id, step="refs", progress=14.0)
        self.hub.log(
            f"[Phim Bộ #{series_id}] Đang tạo kho Nhân vật & Đạo cụ dùng chung tại {vault_dir.name} ({len(refs)} mục)...",
            level="info",
            series_id=series_id,
        )

        for idx, ref in enumerate(refs):
            self._check_stop(series_id, stop_ev)
            rid = slugify_vi(ref.get("id") or ref.get("name") or f"ref_{idx + 1}")
            kind = str(ref.get("kind") or "character").lower()
            prefix = "scene" if kind == "scene" else ("prop" if kind == "prop" else "char")
            cur_p = str(ref.get("image_path") or "").strip()
            out_png = vault_dir / f"{prefix}_{rid}.png"

            if not force and cur_p and Path(cur_p).is_file() and Path(cur_p).stat().st_size > 0:
                ref["image_path"] = cur_p
            elif not force and out_png.is_file() and out_png.stat().st_size > 0:
                ref["image_path"] = str(out_png)
            else:
                saved = await self.flow.generate_image(
                    str(ref.get("prompt") or ref.get("name") or rid),
                    out_png,
                    aspect_ratio=ratio,
                    ref_images=None,
                )
                ref["image_path"] = str(saved)

            prog = 14.0 + 11.0 * ((idx + 1) / max(1, len(refs)))
            self.db.update_series(series_id, refs=refs, step="refs", progress=round(prog, 1))

        ref_by_id = {str(r["id"]): r.get("image_path", "") for r in refs if r.get("id")}
        cast_list = copy.deepcopy(series.get("cast") or bible.get("characters") or [])
        for ch in cast_list:
            if ch.get("id") in ref_by_id:
                ch["image_path"] = ref_by_id[ch["id"]]
        if bible.get("characters"):
            bible["characters"] = cast_list

        self.db.update_series(series_id, refs=refs, cast=cast_list, bible=bible, step="refs", progress=25.0)
        self.hub.publish("series_updated", {"series_id": series_id, "series": self.get_detail(series_id)})

    async def _run_single_episode(
        self,
        series_id: int,
        episode_num: int,
        stop_ev: threading.Event,
        *,
        force: bool = False,
    ) -> None:
        self._check_stop(series_id, stop_ev)
        provisioned = self.ensure_episode_film(series_id, episode_num)
        fid = int(provisioned["film_id"])

        series = self.db.get_series(series_id)
        assert series is not None
        settings = self._normalize_series_settings(series.get("settings"))
        ratio = settings["aspect_ratio"]

        # For Episode >= 2: stitch "Tập trước…" recap clip from Episode N-1's spoken second-half climax clips (never final_video_path!)
        recap_path_str = ""
        if episode_num >= 2:
            ep_film = self.db.get_film(fid)
            assert ep_film is not None
            recap_dst = Path(ep_film["output_dir"]) / "03_thanh_pham" / f"recap_tap_{episode_num - 1:02d}.mp4"
            if not force and recap_dst.is_file() and recap_dst.stat().st_size > 0:
                recap_path_str = str(recap_dst)
                self.db.update_film(fid, recap_path=recap_path_str)
            else:
                prev_ep = next(
                    (e for e in (series.get("episodes") or []) if isinstance(e, dict) and int(e.get("episode_num") or 0) == episode_num - 1),
                    None,
                )
                if prev_ep and prev_ep.get("film_id"):
                    prev_fid = int(prev_ep["film_id"])
                    prev_shots = self.db.get_shots(prev_fid)
                    valid_shots = [
                        s for s in prev_shots
                        if s.get("clip_path") and Path(s["clip_path"]).is_file()
                    ]
                    half_idx = len(valid_shots) // 2
                    second_half = valid_shots[half_idx:] if valid_shots else []
                    spoken_second_half = [
                        Path(s["clip_path"])
                        for s in second_half
                        if any(isinstance(ln, dict) and str(ln.get("text") or "").strip() for ln in (s.get("lines") or []))
                    ]
                    spoken_any = [
                        Path(s["clip_path"])
                        for s in valid_shots
                        if any(isinstance(ln, dict) and str(ln.get("text") or "").strip() for ln in (s.get("lines") or []))
                    ]
                    chosen_clips = (spoken_second_half or spoken_any or [Path(s["clip_path"]) for s in valid_shots])[-3:]

                    if chosen_clips:
                        try:
                            recap_kwargs: dict[str, Any] = {
                                "max_duration_sec": 4.5,
                                "aspect_ratio": ratio,
                                "recap_label": "Tập trước…",
                            }
                            if "resolution" in inspect.signature(extract_recap_clip).parameters:
                                recap_kwargs["resolution"] = settings["resolution"]
                            saved_recap = await asyncio.to_thread(
                                extract_recap_clip,
                                chosen_clips,
                                recap_dst,
                                **recap_kwargs,
                            )
                            recap_path_str = str(saved_recap)
                            self.db.update_film(fid, recap_path=recap_path_str)
                        except Exception as recap_exc:
                            self.hub.log(f"Bỏ qua recap Tập {episode_num}: {recap_exc}", level="warn", series_id=series_id)

        self.hub.log(f"[Phim Bộ #{series_id}] Đang sản xuất Tập {episode_num} (film #{fid})...", level="info", series_id=series_id, film_id=fid)
        await self.film_service.run_pipeline(fid, step="all", force=force, external_stop=stop_ev)

        ep_film_done = self.db.get_film(fid)
        if ep_film_done:
            self._harvest_shared_music(series_id, ep_film_done)
            self._merge_series_voiceprints(series_id, ep_film_done.get("voiceprints"))

        # Update episode status in series row
        latest_series = self.db.get_series(series_id)
        if latest_series and ep_film_done:
            eps = copy.deepcopy(latest_series.get("episodes") or [])
            for ep in eps:
                if isinstance(ep, dict) and int(ep.get("episode_num") or 0) == episode_num:
                    ep["status"] = ep_film_done.get("status", "completed")
                    ep["film_id"] = fid
                    ep["final_video_path"] = ep_film_done.get("final_video_path", "")
                    ep["srt_path"] = ep_film_done.get("srt_path", "")
                    ep["recap_path"] = ep_film_done.get("recap_path", recap_path_str)
            self.db.update_series(series_id, episodes=eps)
            self.hub.publish("series_updated", {"series_id": series_id, "series": self.get_detail(series_id)})
