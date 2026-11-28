"""Travel Dimension Studio Service (Destination Bibles, ~4s Shot Breakdowns, 3D Globe, & YouTube Packaging)."""

from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
from typing import Any

from .config import BASE_DIR, DATA_DIR, OUTPUT_DIR
from .db import DB, slugify
from .events import EventHub, hub as default_hub
from .google_flow import GoogleFlowController
from .postprod import (
    assemble_film_mp4,
    compose_bgm_wav,
    find_ffmpeg,
    render_chapter_header_png,
    render_globe_spin_mp4,
    render_large_destination_title_png,
    render_subscribe_callout_png,
    resolution_for_ratio,
)

# Coordinates dictionary for instant, accurate destination geolocation
POPULAR_DESTINATIONS: dict[str, tuple[float, float, str]] = {
    "hà nội": (21.0285, 105.8542, "Việt Nam"),
    "hanoi": (21.0285, 105.8542, "Việt Nam"),
    "sài gòn": (10.8231, 106.6297, "Việt Nam"),
    "tp hồ chí minh": (10.8231, 106.6297, "Việt Nam"),
    "ho chi minh": (10.8231, 106.6297, "Việt Nam"),
    "đà nẵng": (16.0544, 108.2022, "Việt Nam"),
    "hội an": (15.8801, 108.3380, "Việt Nam"),
    "huế": (16.4637, 107.5909, "Việt Nam"),
    "quảng bình": (17.4567, 106.2875, "Việt Nam"),
    "sơn đoòng": (17.4567, 106.2875, "Việt Nam"),
    "hà giang": (22.8233, 104.9836, "Việt Nam"),
    "sa pa": (22.3364, 103.8438, "Việt Nam"),
    "đà lạt": (11.9404, 108.4583, "Việt Nam"),
    "phú quốc": (10.2899, 103.9840, "Việt Nam"),
    "nha trang": (12.2388, 109.1967, "Việt Nam"),
    "kyoto": (35.0116, 135.7681, "Nhật Bản"),
    "tokyo": (35.6762, 139.6503, "Nhật Bản"),
    "seoul": (37.5665, 126.9780, "Hàn Quốc"),
    "bangkok": (13.7563, 100.5018, "Thái Lan"),
    "bali": (-8.4095, 115.1889, "Indonesia"),
    "paris": (48.8566, 2.3522, "Pháp"),
    "rome": (41.9028, 12.4964, "Ý"),
    "london": (51.5074, -0.1278, "Anh Quốc"),
    "iceland": (64.9631, -19.0208, "Iceland"),
    "new york": (40.7128, -74.0060, "Hoa Kỳ"),
    "switzerland": (46.8182, 8.2275, "Thụy Sĩ"),
    "cairo": (30.0444, 31.2357, "Ai Cập"),
}


def _resolve_coordinates(destination: str) -> tuple[float, float, str]:
    """Resolve latitude, longitude, and country from destination text."""
    low = (destination or "").strip().lower()
    for key, (lat, lon, country) in POPULAR_DESTINATIONS.items():
        if key in low:
            return (lat, lon, country)
    return (16.0544, 108.2022, "Việt Nam")


class TravelStudioService:
    """Orchestrates Travel & Cultural Documentary production."""

    def __init__(
        self,
        db: DB,
        flow: Any = None,
        postprod: Any = None,
        hub: EventHub | None = None,
        muse: Any = None,
    ) -> None:
        self.db = db
        self.flow = flow
        self.postprod = postprod
        self.hub = hub or (getattr(flow, "hub", None) if flow else default_hub)
        self.muse = muse
        self._lock = threading.RLock()
        self._ensure_table()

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

    async def _generate_clip(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str = "16:9",
        duration_sec: int = 4,
    ) -> Path:
        """Generate travel clip via Muse or Flow."""
        page = await self._open_muse()
        if page is not None and hasattr(page, "generate_clip"):
            return await page.generate_clip(
                prompt,
                out_path,
                aspect_ratio=aspect_ratio,
                duration_sec=duration_sec,
            )
        if hasattr(self.flow, "generate_clip"):
            return await self.flow.generate_clip(
                prompt=prompt,
                out_path=out_path,
                aspect_ratio=aspect_ratio,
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

    def _ensure_table(self) -> None:
        """Ensure travel_projects table exists in SQLite database."""
        conn = getattr(self.db, "_conn", None)
        if conn is not None:
            with self.db._lock if hasattr(self.db, "_lock") else self._lock:
                cur = conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS travel_projects (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        slug TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'idle',
                        step TEXT NOT NULL DEFAULT '',
                        progress REAL NOT NULL DEFAULT 0.0,
                        destination TEXT NOT NULL DEFAULT '',
                        bible_json TEXT NOT NULL DEFAULT '{}',
                        scenes_json TEXT NOT NULL DEFAULT '[]',
                        settings_json TEXT NOT NULL DEFAULT '{}',
                        final_video_path TEXT NOT NULL DEFAULT '',
                        globe_video_path TEXT NOT NULL DEFAULT '',
                        youtube_package_json TEXT NOT NULL DEFAULT '{}',
                        output_dir TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    """
                )
                conn.commit()

    # ------------------------------------------------------------------
    # CRUD Operations
    # ------------------------------------------------------------------

    def create_project(
        self,
        name: str,
        destination: str,
        duration_min: float = 3.0,
        style: str = "Cinematic 4K Documentary",
        voiceover_text: str = "",
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a new Travel Documentary project."""
        clean_name = (name or f"Hành Trình {destination}").strip()
        clean_dest = (destination or "Việt Nam").strip()
        slug = slugify(clean_name, fallback="travel")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")

        out_dir = OUTPUT_DIR / f"travel_{slug}_{int(datetime.now(timezone.utc).timestamp())}"
        out_dir.mkdir(parents=True, exist_ok=True)

        merged_settings = dict(settings or {})
        merged_settings.update(
            {
                "duration_min": float(duration_min or 3.0),
                "style": style or "Cinematic 4K Documentary",
                "voiceover_text": voiceover_text or "",
                "aspect_ratio": merged_settings.get("aspect_ratio", "16:9"),
                "include_globe": bool(merged_settings.get("include_globe", True)),
                "bgm_mood": merged_settings.get("bgm_mood", "uplifting"),
                "output_dir": str(out_dir),
            }
        )

        if hasattr(self.db, "create_travel_project"):
            row = self.db.create_travel_project(
                name=clean_name,
                destination=clean_dest,
                settings=merged_settings,
            )
            pid = int(row["id"])
            self._update_project(pid, output_dir=str(out_dir))
            return self.get_project(pid) or row

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            cur.execute(
                """
                INSERT INTO travel_projects (name, slug, status, destination, settings_json, output_dir, created_at, updated_at)
                VALUES (?, ?, 'idle', ?, ?, ?, ?, ?)
                """,
                (clean_name, slug, clean_dest, json.dumps(merged_settings, ensure_ascii=False), str(out_dir), now, now),
            )
            pid = int(cur.lastrowid)
            self.db._conn.commit()

        project = self.get_project(pid)
        assert project is not None
        self.hub.log(f"Đã tạo dự án Travel Studio '{clean_name}' (#{pid}) khám phá {clean_dest}.", level="info")
        return project

    def get_project(self, project_id: int) -> dict[str, Any] | None:
        """Fetch travel project by ID."""
        pid = int(project_id)
        if hasattr(self.db, "get_travel_project"):
            row = self.db.get_travel_project(pid)
            if row is not None:
                return self._enrich_project(row)
            return None

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            cur.execute("SELECT * FROM travel_projects WHERE id = ?", (pid,))
            raw = cur.fetchone()
            if not raw:
                return None
            cols = [col[0] for col in cur.description]
            row_dict = dict(zip(cols, raw))
            return self._enrich_project(row_dict)

    def list_projects(self) -> list[dict[str, Any]]:
        """List all travel projects."""
        if hasattr(self.db, "list_travel_projects"):
            rows = self.db.list_travel_projects()
            return [self._enrich_project(r) for r in rows]

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            cur.execute("SELECT * FROM travel_projects ORDER BY id DESC")
            rows = cur.fetchall()
            cols = [col[0] for col in cur.description]
            return [self._enrich_project(dict(zip(cols, r))) for r in rows]

    def delete_project(self, project_id: int) -> dict[str, Any]:
        """Delete travel project by ID."""
        pid = int(project_id)
        if hasattr(self.db, "delete_travel_project"):
            self.db.delete_travel_project(pid)
            return {"ok": True, "deleted_id": pid}

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            cur.execute("DELETE FROM travel_projects WHERE id = ?", (pid,))
            self.db._conn.commit()
            return {"ok": True, "deleted_id": pid}

    def _update_project(self, project_id: int, **fields: Any) -> None:
        """Internal helper to update fields on travel_projects."""
        pid = int(project_id)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        fields["updated_at"] = now

        if hasattr(self.db, "update_travel_project"):
            curr = self.db.get_travel_project(pid) or {}
            curr_settings = dict(curr.get("settings") or {})
            if "settings" in fields and isinstance(fields["settings"], dict):
                curr_settings.update(fields["settings"])
            for key in ("final_video_path", "globe_video_path", "output_dir", "youtube_package", "step", "progress"):
                if key in fields:
                    curr_settings[key] = fields[key]
            fields["settings"] = curr_settings
            self.db.update_travel_project(pid, **fields)

            conn = getattr(self.db, "_conn", None)
            if conn is not None:
                try:
                    with self.db._lock if hasattr(self.db, "_lock") else self._lock:
                        cur = conn.cursor()
                        extras = {}
                        for col in ("final_video_path", "globe_video_path", "output_dir", "step", "progress"):
                            if col in fields:
                                extras[col] = fields[col]
                        if "youtube_package" in fields:
                            extras["youtube_package_json"] = json.dumps(fields["youtube_package"], ensure_ascii=False)
                        elif "youtube_package_json" in fields:
                            val = fields["youtube_package_json"]
                            extras["youtube_package_json"] = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
                        if extras:
                            set_clause = ", ".join(f"{k} = ?" for k in extras)
                            cur.execute(f"UPDATE travel_projects SET {set_clause} WHERE id = ?", list(extras.values()) + [pid])
                            conn.commit()
                except Exception:
                    pass
            return

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            assignments = []
            values = []
            for k, v in fields.items():
                if isinstance(v, (dict, list)):
                    v = json.dumps(v, ensure_ascii=False)
                assignments.append(f"{k} = ?")
                values.append(v)
            values.append(pid)
            sql = f"UPDATE travel_projects SET {', '.join(assignments)} WHERE id = ?"
            cur.execute(sql, tuple(values))
            self.db._conn.commit()

    def _enrich_project(self, row: dict[str, Any]) -> dict[str, Any]:
        """Hydrate JSON columns on travel project dict."""
        out = dict(row)
        for col, target in (
            ("bible_json", "bible"),
            ("scenes_json", "scenes"),
            ("settings_json", "settings"),
            ("youtube_package_json", "youtube_package"),
        ):
            raw = out.get(col)
            if isinstance(raw, str) and raw.strip():
                try:
                    out[target] = json.loads(raw)
                except Exception:
                    out[target] = {} if "json" in col and "scenes" not in col else []
            elif isinstance(raw, (dict, list)):
                out[target] = raw
            else:
                if target not in out:
                    out[target] = {} if "json" in col and "scenes" not in col else []

        settings = out.get("settings") or {}
        for field in ("final_video_path", "globe_video_path", "output_dir", "youtube_package", "step", "progress"):
            if not out.get(field) and field in settings:
                out[field] = settings[field]

        out["scenes_count"] = len(out.get("scenes") or [])
        vpath = str(out.get("final_video_path") or "")
        out["has_video"] = bool(vpath and Path(vpath).is_file())
        return out

    # ------------------------------------------------------------------
    # Step 1: Destination Bible Generation
    # ------------------------------------------------------------------

    async def generate_travel_bible(self, project_id: int) -> dict[str, Any]:
        """Generate comprehensive destination bible (coordinates, chapters, culture, hook)."""
        project = self.get_project(project_id)
        if not project:
            raise KeyError(f"Không tìm thấy dự án travel #{project_id}")

        dest = project.get("destination", "Việt Nam")
        settings = project.get("settings") or {}
        duration_min = float(settings.get("duration_min") or 3.0)
        style = settings.get("style", "Cinematic 4K Documentary")
        vo_text = settings.get("voiceover_text", "")

        lat, lon, country = _resolve_coordinates(dest)

        prompt = f"""Bạn là đạo diễn phim tài liệu du lịch quốc tế và nhà địa lý học. Hãy lập Destination Travel Bible cho vùng đất: "{dest}".
Thời lượng dự kiến: {duration_min} phút.
Phong cách: {style}.
Định hướng nội dung / Giọng dẫn: {vo_text or 'Khám phá văn hóa bản địa, kỳ quan thiên nhiên và phong vị ẩm thực chân thực.'}

Hãy trả về DUY NHẤT 1 JSON object hợp lệ theo schema sau:
{{
  "destination": "{dest}",
  "country": "{country}",
  "coordinates": {{"lat": {lat}, "lon": {lon}}},
  "tagline": "Câu khẩu hiệu truyền cảm hứng sâu sắc về vùng đất",
  "narrative_hook": "Lời mở đầu lôi cuốn giữ chân khán giả trong 5 giây đầu",
  "historical_background": "Tóm lược lịch sử & địa lý độc đáo",
  "cultural_customs": "Phong tục tập quán bản địa đặc sắc",
  "best_season": "Mùa đẹp nhất để chiêm ngưỡng trọn vẹn cảnh sắc",
  "chapters": [
    {{"chapter_num": 1, "title": "Khởi Đầu Hành Trình", "focus": "Toàn cảnh & ấn tượng đầu tiên"}},
    {{"chapter_num": 2, "title": "Nhịp Sống Bản Địa", "focus": "Con người, phố xá & lao động thường nhật"}},
    {{"chapter_num": 3, "title": "Kỳ Quan Thiên Nhiên", "focus": "Cảnh quan kỳ vĩ & góc máy flycam"}},
    {{"chapter_num": 4, "title": "Hồn Cốt Văn Hóa & Ẩm Thực", "focus": "Di sản, đền đài & hương vị truyền thống"}},
    {{"chapter_num": 5, "title": "Lắng Đọng Hoàng Hôn", "focus": "Khoảnh khắc hoàng hôn & thông điệp kết thúc"}}
  ]
}}"""

        try:
            bible = await self._ask_json(prompt, schema_hint="travel_bible")
            if not isinstance(bible, dict) or "chapters" not in bible:
                raise ValueError("Model returned invalid bible structure")
        except Exception:
            # Deterministic fallback
            bible = {
                "destination": dest,
                "country": country,
                "coordinates": {"lat": lat, "lon": lon},
                "tagline": f"Nơi thời gian lắng đọng giữa lòng {dest}",
                "narrative_hook": f"Có những vùng đất chỉ cần đặt chân đến một lần, linh hồn bạn sẽ mãi mãi thuộc về nơi đó. Chào mừng đến với {dest}.",
                "historical_background": f"Vùng đất {dest} với bề dày hàng ngàn năm văn hiến và những dấu ấn địa lý đặc sắc của {country}.",
                "cultural_customs": "Sự nồng hậu của người dân địa phương và những phong tục truyền thống được gìn giữ qua nhiều thế hệ.",
                "best_season": "Mùa thu - đông với thời tiết mát mẻ và ánh sáng điện ảnh tuyệt mỹ.",
                "chapters": [
                    {"chapter_num": 1, "title": "Tiếng Gọi Nơi Hoang Sơ", "focus": "Toàn cảnh flycam & bình minh đầu tiên"},
                    {"chapter_num": 2, "title": "Nhịp Thở Phố Thị & Con Người", "focus": "Nụ cười người bản địa & phiên chợ sớm"},
                    {"chapter_num": 3, "title": "Kỳ Quan Thiên Nhiên Ẩn Giấu", "focus": "Núi non hùng vĩ & dòng sông uốn lượn"},
                    {"chapter_num": 4, "title": "Hương Vị Của Đất Mẹ", "focus": "Ẩm thực truyền thống & nghề thủ công tinh xảo"},
                    {"chapter_num": 5, "title": "Hoàng Hôn Khép Lại Chuyến Đi", "focus": "Bầu trời rực rỡ & lời hẹn ngày trở lại"},
                ],
            }

        self._update_project(project_id, bible_json=bible, step="bible", progress=20.0)
        self.hub.log(f"[Travel #{project_id}] Đã lập xong Travel Bible cho {dest} ({len(bible.get('chapters', []))} chương).", level="info")
        return bible

    # ------------------------------------------------------------------
    # Step 2: ~4s Cinematic Shot Breakdown
    # ------------------------------------------------------------------

    async def generate_scenes(self, project_id: int) -> list[dict[str, Any]]:
        """Break down travel documentary into crisp ~4-second shots across chapters."""
        project = self.get_project(project_id)
        if not project:
            raise KeyError(f"Không tìm thấy dự án travel #{project_id}")

        bible = project.get("bible") or await self.generate_travel_bible(project_id)
        dest = bible.get("destination", project.get("destination", "Việt Nam"))
        chapters = bible.get("chapters") or []
        settings = project.get("settings") or {}
        duration_min = float(settings.get("duration_min") or 3.0)
        style = settings.get("style", "Cinematic 4K Documentary")

        # Compute shot count: 4s per shot -> ~15 shots per minute
        total_shots = max(6, int(round((duration_min * 60.0) / 4.0)))
        shots_per_chap = max(2, total_shots // max(1, len(chapters)))

        prompt = f"""Bạn là đạo diễn hình ảnh (DOP) phim tài liệu National Geographic. Hãy chia kịch bản phân cảnh cho vùng đất: "{dest}".
Tổng số cảnh quay: {total_shots} shot (mỗi shot đúng 4 giây).
Phong cách: {style}.
Danh sách chương mục: {json.dumps(chapters, ensure_ascii=False)}

Hãy trả về DUY NHẤT 1 JSON object với mảng `scenes`:
{{
  "scenes": [
    {{
      "shot_num": 1,
      "chapter_num": 1,
      "chapter_title": "Tiêu đề chương",
      "shot_type": "drone aerial | street life | culture | nature | culinary | archival",
      "framing": "wide drone establishing | medium close-up | slow tracking shot | macro detail",
      "camera": "locked-off static scenic hold | high-altitude panoramic drift | smooth lateral gimbal track | orbital arc | slow pull-back",
      "duration_sec": 4.0,
      "action_prompt": "Mô tả hình ảnh hành động chân thực của con người hoặc cảnh quan",
      "visual_prompt": "Detailed English prompt for Google Flow Veo 4K video generation",
      "voiceover_line": "Lời dẫn truyền cảm của thuyết minh viên (tiếng Việt)"
    }}
  ]
}}"""

        try:
            raw = await self._ask_json(prompt, schema_hint="travel_scenes")
            scenes = raw.get("scenes") if isinstance(raw, dict) and isinstance(raw.get("scenes"), list) else []
            if not scenes:
                raise ValueError("Model returned empty scenes list")
        except Exception:
            # Deterministic fallback generator
            scenes = []
            shot_counter = 1
            for chap in chapters:
                c_num = chap.get("chapter_num", 1)
                c_title = chap.get("title", f"Chương {c_num}")
                shot_templates = [
                    ("drone aerial", "wide drone establishing", "high-altitude panoramic drift", f"Toàn cảnh flycam 4K từ trên cao bao quát vẻ đẹp kỳ vĩ của {dest}", f"Ultra-realistic cinematic 4K drone aerial view sweeping over the stunning landscape of {dest}, morning golden mist, breathtaking natural beauty, professional NatGeo documentary cinematography"),
                    ("nature", "slow tracking shot", "smooth lateral gimbal track", f"Cận cảnh dòng nước trong vắt và ánh nắng xuyên qua tán cây tại {dest}", f"Cinematic eye-level lateral tracking shot gliding past pristine nature of {dest}, golden hour sunlight rays filtering through lush greenery, hyper-detailed textures"),
                    ("street life", "medium close-up", "smooth gimbal track", f"Người dân bản địa {dest} nở nụ cười hiền hậu trong phiên chợ sớm", f"Heartwarming medium close-up of local inhabitants in {dest} going about their day, gentle warm smiles, authentic traditional clothing, natural soft lighting, deep cinematic depth of field"),
                    ("culture", "macro detail", "slow orbital arc", f"Bàn tay người nghệ nhân tỉ mỉ chạm khắc hoa văn truyền thống", f"Macro cinematic close-up of skilled artisan hands crafting heritage traditional art in {dest}, soft focused background, authentic cultural mastery, 35mm lens bokeh"),
                ]
                for stype, framing, camera, act_vn, p_en in shot_templates[:shots_per_chap]:
                    scenes.append(
                        {
                            "shot_num": shot_counter,
                            "chapter_num": c_num,
                            "chapter_title": c_title,
                            "shot_type": stype,
                            "framing": framing,
                            "camera": camera,
                            "duration_sec": 4.0,
                            "action_prompt": act_vn,
                            "visual_prompt": p_en,
                            "voiceover_line": f"Tại {dest}, từng nhịp thở của vùng đất mang theo câu chuyện ngàn đời.",
                            "status": "pending",
                        }
                    )
                    shot_counter += 1

        self._update_project(project_id, scenes_json=scenes, step="scenes", progress=40.0)
        self.hub.log(f"[Travel #{project_id}] Đã chia xong {len(scenes)} phân cảnh (~4s/shot) cho {dest}.", level="info")
        return scenes

    # ------------------------------------------------------------------
    # Step 3: Procedural 3D Globe Render
    # ------------------------------------------------------------------

    async def render_procedural_globe(self, project_id: int) -> Path:
        """Render high-tech 3D rotating globe highlighting destination coordinates."""
        project = self.get_project(project_id)
        if not project:
            raise KeyError(f"Không tìm thấy dự án travel #{project_id}")

        dest = project.get("destination", "Việt Nam")
        bible = project.get("bible") or {}
        coords = bible.get("coordinates") or {}
        lat = float(coords.get("lat", 21.0285))
        lon = float(coords.get("lon", 105.8542))

        out_dir = Path(project.get("output_dir") or (OUTPUT_DIR / f"travel_{project_id}"))
        out_dir.mkdir(parents=True, exist_ok=True)
        globe_mp4 = out_dir / "00_procedural_globe.mp4"

        self.hub.log(f"[Travel #{project_id}] Đang vẽ mô hình 3D địa cầu xoay định vị {dest} ({lat:.4f}, {lon:.4f})...", level="info")

        await asyncio.to_thread(
            render_globe_spin_mp4,
            destination=dest,
            lat=lat,
            lon=lon,
            duration_sec=4.0,
            fps=24,
            resolution="720p",
            out_path=globe_mp4,
        )

        self._update_project(project_id, globe_video_path=str(globe_mp4), step="globe", progress=55.0)
        self.hub.log(f"[Travel #{project_id}] Đã tạo xong video 3D quả địa cầu: {globe_mp4.name}.", level="info")
        return globe_mp4

    # ------------------------------------------------------------------
    # Step 4 & 5: Clips & Master Montage Pipeline
    # ------------------------------------------------------------------

    async def run_pipeline(
        self,
        project_id: int,
        step: str = "all",
        wait: bool = False,
    ) -> dict[str, Any]:
        """Execute the complete Travel Studio production pipeline."""
        pid = int(project_id)
        project = self.get_project(pid)
        if not project:
            raise KeyError(f"Không tìm thấy dự án travel #{pid}")

        self._update_project(pid, status="running", step=step)
        dest = project.get("destination", "Việt Nam")
        settings = project.get("settings") or {}
        out_dir = Path(project.get("output_dir") or (OUTPUT_DIR / f"travel_{pid}"))
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            # 1. Bible
            if step in ("all", "bible") or not project.get("bible"):
                bible = await self.generate_travel_bible(pid)
            else:
                bible = project["bible"]

            # 2. Scenes
            if step in ("all", "scenes") or not project.get("scenes"):
                scenes = await self.generate_scenes(pid)
            else:
                scenes = project["scenes"]

            # 3. Globe
            globe_path_str = project.get("globe_video_path")
            if (step in ("all", "globe") or not globe_path_str or not Path(globe_path_str).is_file()) and settings.get("include_globe", True):
                globe_path = await self.render_procedural_globe(pid)
            else:
                globe_path = Path(globe_path_str) if globe_path_str else None

            # 4. Clips
            if step in ("all", "clips", "master"):
                clips_dir = out_dir / "01_shot_clips"
                clips_dir.mkdir(parents=True, exist_ok=True)
                total_s = len(scenes)

                for idx, sc in enumerate(scenes):
                    snum = sc.get("shot_num", idx + 1)
                    clip_file = clips_dir / f"shot_{snum:03d}.mp4"
                    if not clip_file.is_file() or clip_file.stat().st_size < 1000:
                        vprompt = sc.get("visual_prompt", f"Cinematic shot of {dest}")
                        await self._generate_clip(
                            prompt=vprompt,
                            out_path=clip_file,
                            aspect_ratio=settings.get("aspect_ratio", "16:9"),
                            duration_sec=int(sc.get("duration_sec", 4.0)),
                        )
                    sc["clip_path"] = str(clip_file)
                    sc["status"] = "done"

                    cur_prog = 55.0 + 30.0 * ((idx + 1) / max(1, total_s))
                    self._update_project(pid, scenes_json=scenes, progress=round(cur_prog, 1))

            # 5. Master Montage Assembly
            if step in ("all", "master"):
                self.hub.log(f"[Travel #{pid}] Đang dựng phim tài liệu hoàn chỉnh cho {dest}...", level="info")
                final_mp4 = out_dir / f"travel_{slugify(dest)}_master.mp4"
                title_card_png = out_dir / "00_dest_title.png"

                # Generate documentary title card & subscribe callout
                await asyncio.to_thread(
                    render_large_destination_title_png,
                    destination=dest,
                    width=1280,
                    height=720,
                    out_path=title_card_png,
                    subtitle=bible.get("tagline", "Hành Trình Khám Phá Kỳ Quan Bản Nguyên"),
                    country=bible.get("country", "Việt Nam"),
                )

                sub_callout_png = out_dir / "99_subscribe_callout.png"
                await asyncio.to_thread(
                    render_subscribe_callout_png,
                    out_path=sub_callout_png,
                    channel_name=f"Hành Trình {dest}",
                    callout_text="Đăng ký kênh để đón xem những miền đất mới",
                    width=1280,
                    height=720,
                )

                # Collect clip segments
                shot_items = []
                # Include globe as first shot if available
                if globe_path and globe_path.is_file():
                    shot_items.append({"clip_path": globe_path, "duration_sec": 4.0, "lines": []})

                for sc in scenes:
                    cp = sc.get("clip_path")
                    if cp and Path(cp).is_file():
                        shot_items.append(
                            {
                                "clip_path": Path(cp),
                                "duration_sec": float(sc.get("duration_sec", 4.0)),
                                "lines": [{"speaker": "Thuyết Minh", "to": "Khán Giả", "text": sc.get("voiceover_line", "")}] if sc.get("voiceover_line") else [],
                            }
                        )

                if not shot_items:
                    # Fallback single demo clip
                    demo_clip = out_dir / "demo_shot.mp4"
                    await self._generate_clip(f"Stunning documentary view of {dest}", demo_clip, duration_sec=4)
                    shot_items.append({"clip_path": demo_clip, "duration_sec": 4.0, "lines": []})

                # Assemble final documentary MP4
                await asyncio.to_thread(
                    assemble_film_mp4,
                    shots_or_clips=shot_items,
                    out_path=final_mp4,
                    title=f"HÀNH TRÌNH {dest.upper()}",
                    subtitle=bible.get("tagline", ""),
                    aspect_ratio=settings.get("aspect_ratio", "16:9"),
                    bgm_mood=settings.get("bgm_mood", "uplifting"),
                    make_hook=False,
                )

                # Index into media library if available on DB
                if hasattr(self.db, "index_media_item"):
                    try:
                        self.db.index_media_item(
                            project_type="travel",
                            project_id=pid,
                            title=f"Phim Tài Liệu Du Lịch: {dest}",
                            media_type="video/mp4",
                            file_path=str(final_mp4),
                            duration_sec=len(shot_items) * 4.0,
                            resolution="1280x720",
                            file_size_bytes=final_mp4.stat().st_size if final_mp4.is_file() else 0,
                            thumbnail_path=str(title_card_png) if title_card_png.is_file() else "",
                        )
                    except Exception:
                        pass

                self._update_project(
                    pid,
                    final_video_path=str(final_mp4),
                    status="completed",
                    step="done",
                    progress=100.0,
                )
                self.hub.log(f"[Travel #{pid}] Hoàn tất xuất bản phim tài liệu '{final_mp4.name}'!", level="info")

            # Also generate YouTube packaging
            await self.export_youtube_package(pid)

            return self.get_project(pid) or {}

        except Exception as exc:
            self._update_project(pid, status="error")
            self.hub.log(f"[Travel #{pid}] Lỗi quy trình: {exc}", level="error")
            raise

    # ------------------------------------------------------------------
    # Step 6: YouTube Packaging Export (High CTR Titles, Chapters, Tags, Thumbnails)
    # ------------------------------------------------------------------

    async def export_youtube_package(self, project_id: int) -> dict[str, Any]:
        """Generate click-worthy YouTube title variations, timestamps, tags, & thumbnail prompts."""
        project = self.get_project(project_id)
        if not project:
            raise KeyError(f"Không tìm thấy dự án travel #{project_id}")

        dest = project.get("destination", "Việt Nam")
        bible = project.get("bible") or {}
        scenes = project.get("scenes") or []
        tagline = bible.get("tagline", f"Khám Phá Vẻ Đẹp Bí Ẩn Tại {dest}")

        # Compute chapter timestamps
        timestamps = ["00:00 - Giới Thiệu & Bản Đồ Tọa Độ (3D Globe)"]
        cur_sec = 4.0
        seen_chapters = set()
        for sc in scenes:
            cnum = sc.get("chapter_num", 1)
            ctitle = sc.get("chapter_title", f"Chương {cnum}")
            if cnum not in seen_chapters:
                seen_chapters.add(cnum)
                m, s = divmod(int(cur_sec), 60)
                timestamps.append(f"{m:02d}:{s:02d} - Chương {cnum}: {ctitle}")
            cur_sec += float(sc.get("duration_sec", 4.0))

        titles = [
            f"{dest} 4K: Vùng Đất Kỳ Bí Khiến Hàng Triệu Người Ngỡ Ngàng",
            f"Hành Trình Khám Phá {dest}: 5 Điều Chưa Từng Kể Về Miền Đất Này",
            f"Vẻ Đẹp Choáng Ngợp Của {dest} Qua Góc Nhìn Điện Ảnh 4K",
            f"Bí Mật Ẩn Giấu Sau Vẻ Đẹp Của {dest} | Phim Tài Liệu Bản Nguyên",
            f"A Journey Through {dest}: The Hidden Jewel of Culture and Nature (4K)",
        ]

        tags = [
            f"Du lịch {dest}",
            f"{dest} 4K",
            f"Khám phá {dest}",
            "Phim tài liệu du lịch",
            "Travel Dimension",
            "Kỳ quan thiên nhiên",
            "Văn hóa bản địa",
            "Cinematic travel video",
            f"Travel to {dest}",
        ]

        thumbnail_prompts = [
            f"Hyper-detailed YouTube thumbnail: Stunning cinematic 4K hero shot of {dest} with dramatic sunset lighting, lone traveler silhouette looking at vast breathtaking landscape, vibrant colors, award-winning photography, high contrast",
            f"Eye-catching YouTube thumbnail: Majestic drone panoramic perspective of {dest}, dramatic mountain ridges and ancient temples, golden sunbeam bursting through dramatic clouds, 8K wallpaper quality",
            f"Curiosity-inducing YouTube thumbnail: Intimate close-up of mysterious ancient landmark in {dest} glowing with warm lanterns at dusk, mysterious mist, ultra-photorealistic depth of field",
        ]

        desc_template = f"""{titles[0]}
{tagline}

Khám phá chiều không gian văn hóa và cảnh quan thiên nhiên kỳ vĩ của {dest}. Một hành trình bản nguyên đưa bạn qua những cung bậc cảm xúc chân thực nhất.

TIMESTAMPS // CHƯƠNG MỤC:
{chr(10).join(timestamps)}

#Travel #{slugify(dest)} #DuLich #KhamPha #4KDocumentary
"""

        package = {
            "titles": titles,
            "title_variations": titles,
            "timestamps": timestamps,
            "chapter_timestamps": timestamps,
            "tags": tags,
            "thumbnail_prompts": thumbnail_prompts,
            "full_description": desc_template,
        }

        self._update_project(project_id, youtube_package_json=package)
        return package
