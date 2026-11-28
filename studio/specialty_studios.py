"""Specialty Documentary & E-Commerce Studios (War Chronicles, Countryside Farming, & Affiliate Reviews)."""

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
    render_scene_lower_third_png,
    render_title_card_png,
)

GENRE_METADATA: dict[str, dict[str, str]] = {
    "war": {
        "label": "Chiến Sử & Trận Đánh Lịch Sử",
        "bgm_mood": "tense",
        "default_style": "Dramatic 4K Historical Documentary, gritty 35mm film grain, cinematic martial lighting",
        "voice_tone": "Hào hùng, trang nghiêm, xúc động, đanh thép",
    },
    "farm": {
        "label": "Đời Sống Nông Thôn & Ẩm Thực Đồng Quê",
        "bgm_mood": "warm",
        "default_style": "Peaceful rural countryside documentary, soft golden sunlight, hyper-detailed natural textures, 4K",
        "voice_tone": "Mộc mạc, bình dị, lắng đọng, thư thái (ASMR đồng quê)",
    },
    "affiliate": {
        "label": "Review Sản Phẩm & Tiếp Thị Shopee/TikTok",
        "bgm_mood": "uplifting",
        "default_style": "High-energy modern commercial, crisp studio lighting, 4K product macro shots, punchy vibrant colors",
        "voice_tone": "Sôi động, thuyết phục, lôi cuốn, tạo sự tin tưởng tuyệt đối",
    },
}


class SpecialtyStudioService:
    """Orchestrates Specialty Studios for War Chronicles, Countryside Farming, & Affiliate E-Commerce."""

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
        duration_sec: int = 6,
    ) -> Path:
        """Generate specialty clip via Muse or Flow."""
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
        """Ensure specialty_projects table exists in SQLite database."""
        conn = getattr(self.db, "_conn", None)
        if conn is not None:
            with self.db._lock if hasattr(self.db, "_lock") else self._lock:
                cur = conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS specialty_projects (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        slug TEXT NOT NULL DEFAULT '',
                        genre TEXT NOT NULL DEFAULT 'war',
                        status TEXT NOT NULL DEFAULT 'idle',
                        step TEXT NOT NULL DEFAULT '',
                        progress REAL NOT NULL DEFAULT 0.0,
                        topic TEXT NOT NULL DEFAULT '',
                        script_json TEXT NOT NULL DEFAULT '{}',
                        scenes_json TEXT NOT NULL DEFAULT '[]',
                        settings_json TEXT NOT NULL DEFAULT '{}',
                        final_video_path TEXT NOT NULL DEFAULT '',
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
        genre: str,
        name: str,
        topic: str,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a new Specialty Project (war, farm, or affiliate)."""
        clean_genre = str(genre or "war").strip().lower()
        if clean_genre not in GENRE_METADATA:
            clean_genre = "war"

        genre_info = GENRE_METADATA[clean_genre]
        clean_name = (name or f"{genre_info['label']}: {topic[:30]}").strip()
        slug = slugify(clean_name, fallback=clean_genre)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")

        merged_settings = dict(settings or {})
        merged_settings.setdefault("genre", clean_genre)
        merged_settings.setdefault("style", genre_info["default_style"])
        merged_settings.setdefault("bgm_mood", genre_info["bgm_mood"])
        merged_settings.setdefault("aspect_ratio", "9:16" if clean_genre == "affiliate" else "16:9")
        merged_settings.setdefault("duration_sec", 60.0 if clean_genre == "affiliate" else 120.0)

        out_dir = OUTPUT_DIR / f"spec_{clean_genre}_{slug}_{int(datetime.now(timezone.utc).timestamp())}"
        out_dir.mkdir(parents=True, exist_ok=True)

        merged_settings["output_dir"] = str(out_dir)
        merged_settings["topic"] = topic

        if hasattr(self.db, "create_specialty_project"):
            row = self.db.create_specialty_project(
                name=clean_name,
                genre=clean_genre,
                settings=merged_settings,
            )
            pid = int(row["id"])
            self._update_project(pid, output_dir=str(out_dir), topic=topic)
            return self.get_project(pid) or row

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            cur.execute(
                """
                INSERT INTO specialty_projects (name, slug, genre, status, topic, settings_json, output_dir, created_at, updated_at)
                VALUES (?, ?, ?, 'idle', ?, ?, ?, ?, ?)
                """,
                (clean_name, slug, clean_genre, topic, json.dumps(merged_settings, ensure_ascii=False), str(out_dir), now, now),
            )
            pid = int(cur.lastrowid)
            self.db._conn.commit()

        project = self.get_project(pid)
        assert project is not None
        self.hub.log(f"Đã tạo dự án {genre_info['label']} '{clean_name}' (#{pid}).", level="info")
        return project

    def get_project(self, project_id: int) -> dict[str, Any] | None:
        """Fetch specialty project by ID."""
        pid = int(project_id)
        if hasattr(self.db, "get_specialty_project"):
            row = self.db.get_specialty_project(pid)
            if row is not None:
                return self._enrich_project(row)
            return None

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            cur.execute("SELECT * FROM specialty_projects WHERE id = ?", (pid,))
            raw = cur.fetchone()
            if not raw:
                return None
            cols = [col[0] for col in cur.description]
            row_dict = dict(zip(cols, raw))
            return self._enrich_project(row_dict)

    def list_projects(self, genre: str | None = None) -> list[dict[str, Any]]:
        """List specialty projects, optionally filtered by genre."""
        clean_genre = str(genre).strip().lower() if genre else None

        if hasattr(self.db, "list_specialty_projects"):
            rows = self.db.list_specialty_projects(genre=clean_genre) if "genre" in self.db.list_specialty_projects.__code__.co_varnames else self.db.list_specialty_projects()
            enriched = [self._enrich_project(r) for r in rows]
            if clean_genre:
                enriched = [r for r in enriched if r.get("genre") == clean_genre]
            return enriched

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            if clean_genre:
                cur.execute("SELECT * FROM specialty_projects WHERE genre = ? ORDER BY id DESC", (clean_genre,))
            else:
                cur.execute("SELECT * FROM specialty_projects ORDER BY id DESC")
            rows = cur.fetchall()
            cols = [col[0] for col in cur.description]
            return [self._enrich_project(dict(zip(cols, r))) for r in rows]

    def delete_project(self, project_id: int) -> dict[str, Any]:
        """Delete specialty project by ID."""
        pid = int(project_id)
        if hasattr(self.db, "delete_specialty_project"):
            self.db.delete_specialty_project(pid)
            return {"ok": True, "deleted_id": pid}

        with self.db._lock if hasattr(self.db, "_lock") else self._lock:
            cur = self.db._conn.cursor()
            cur.execute("DELETE FROM specialty_projects WHERE id = ?", (pid,))
            self.db._conn.commit()
            return {"ok": True, "deleted_id": pid}

    def _update_project(self, project_id: int, **fields: Any) -> None:
        """Internal helper to update fields on specialty_projects."""
        pid = int(project_id)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        fields["updated_at"] = now

        if hasattr(self.db, "update_specialty_project"):
            curr = self.db.get_specialty_project(pid) or {}
            curr_settings = dict(curr.get("settings") or {})
            if "settings" in fields and isinstance(fields["settings"], dict):
                curr_settings.update(fields["settings"])
            for key in ("final_video_path", "output_dir", "topic", "step", "progress"):
                if key in fields:
                    curr_settings[key] = fields[key]
            fields["settings"] = curr_settings
            self.db.update_specialty_project(pid, **fields)

            conn = getattr(self.db, "_conn", None)
            if conn is not None:
                try:
                    with self.db._lock if hasattr(self.db, "_lock") else self._lock:
                        cur = conn.cursor()
                        extras = {}
                        for col in ("final_video_path", "output_dir", "topic", "step", "progress"):
                            if col in fields:
                                extras[col] = fields[col]
                        if extras:
                            set_clause = ", ".join(f"{k} = ?" for k in extras)
                            cur.execute(f"UPDATE specialty_projects SET {set_clause} WHERE id = ?", list(extras.values()) + [pid])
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
            sql = f"UPDATE specialty_projects SET {', '.join(assignments)} WHERE id = ?"
            cur.execute(sql, tuple(values))
            self.db._conn.commit()

    def _enrich_project(self, row: dict[str, Any]) -> dict[str, Any]:
        """Hydrate JSON columns on specialty project dict."""
        out = dict(row)
        for col, target in (
            ("script_json", "script"),
            ("scenes_json", "scenes"),
            ("settings_json", "settings"),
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

        genre = out.get("genre", "war")
        out["genre_label"] = GENRE_METADATA.get(genre, {}).get("label", genre.upper())

        settings = out.get("settings") or {}
        for field in ("final_video_path", "output_dir", "topic", "step", "progress"):
            if not out.get(field) and field in settings:
                out[field] = settings[field]

        out["scenes_count"] = len(out.get("scenes") or [])
        vpath = str(out.get("final_video_path") or "")
        out["has_video"] = bool(vpath and Path(vpath).is_file())
        return out

    # ------------------------------------------------------------------
    # Step 1: Genre-Specific Script & Breakdown Generation
    # ------------------------------------------------------------------

    async def generate_script(self, project_id: int) -> dict[str, Any]:
        """Generate high-converting, genre-specific script with visual shots breakdown."""
        project = self.get_project(project_id)
        if not project:
            raise KeyError(f"Không tìm thấy dự án specialty #{project_id}")

        genre = project.get("genre", "war")
        name = project.get("name", "")
        topic = project.get("topic", name)
        settings = project.get("settings") or {}
        duration_sec = float(settings.get("duration_sec", 120.0))
        target_shots = max(4, min(12, int(duration_sec // 8.0)))

        genre_rules = {
            "war": (
                "Phim tài liệu Chiến Sử & Trận Đánh Lịch Sử. "
                "Cấu trúc: Mở đầu bối cảnh lịch sử -> Chiến lược & Bày binh bố trận -> Đột phá kịch tính & Bước ngoặt -> Ý nghĩa lịch sử & Tưởng niệm. "
                "Tông giọng: Hào sảng, bi tráng, tôn vinh lòng quả cảm anh hùng."
            ),
            "farm": (
                "Phim tài liệu Đời Sống Nông Thôn & Ẩm Thực Đồng Quê. "
                "Cấu trúc: Bình minh thức giấc trên đồng -> Thu hoạch nông sản tươi sạch -> Nhóm bếp củi nấu món ăn quê -> Bữa cơm đầm ấm & Chiều tà. "
                "Tông giọng: Mộc mạc, yên ả, chữa lành, giàu âm thanh thiên nhiên ASMR."
            ),
            "affiliate": (
                "Video Review Sản Phẩm Tiếp Thị Liên Kết (Shopee/TikTok Shop). "
                "Cấu trúc: Hook 3s giật gân đánh trúng nỗi đau -> Bóc hộp & Thử nghiệm thực tế -> Giải pháp vượt trội & Ưu đãi đặc quyền -> Kêu gọi bấm giỏ hàng góc trái. "
                "Tông giọng: Sôi nổi, cuốn hút, kích thích chốt đơn ngay lập tức."
            ),
        }

        prompt = f"""Bạn là chuyên gia sáng tạo nội dung hàng đầu. Hãy viết kịch bản chi tiết cho dự án: "{name}".
Chủ đề trọng tâm: {topic}.
Thể loại chuyên biệt: {genre.upper()} — {genre_rules.get(genre, '')}
Tổng thời lượng: {duration_sec:.0f} giây.
Số cảnh quay yêu cầu: {target_shots} shot.

Trả về DUY NHẤT 1 JSON object hợp lệ theo schema sau:
{{
  "title": "{name}",
  "genre": "{genre}",
  "logline": "Tóm tắt 1 câu nổi bật",
  "hook": "Câu mở đầu giữ chân 100% người xem trong 3 giây",
  "narration_script": "Toàn văn kịch bản lời bình tiếng Việt hoàn chỉnh",
  "shots": [
    {{
      "shot_num": 1,
      "framing": "wide establishing | full shot | medium two-shot | close-up | slow motion | macro product",
      "camera": "locked-off static | aerial sweep | static macro | smooth lateral track | subtle rack focus | slow pull-back",
      "duration_sec": 8.0,
      "action_description": "Mô tả hành động và chi tiết trực quan",
      "veo_prompt": "Detailed English prompt for Google Flow Veo 4K generation",
      "voiceover_line": "Câu lời bình tương ứng của shot này",
      "overlay_badge": "Chữ chú thích trên màn hình (ngày tháng trận đánh, tên nguyên liệu, hoặc giá ưu đãi)"
    }}
  ]
}}"""

        try:
            script_data = await self._ask_json(prompt, schema_hint=f"{genre}_script")
            if not isinstance(script_data, dict) or "shots" not in script_data:
                raise ValueError("Model returned invalid specialty script structure")
        except Exception:
            # Deterministic fallback generators
            if genre == "war":
                shots = [
                    {"shot_num": 1, "framing": "wide dramatic establishing", "camera": "slow aerial sweep", "duration_sec": 8.0, "action_description": f"Sông núi mịt mù khói lửa, đại quân dàn trận uy nghiêm trước trận đánh {topic}", "veo_prompt": f"Epic cinematic historical battlefield documentary of {topic}, dramatic smoke, atmospheric misty mountain valley, ancient warriors assembled, 4K film", "voiceover_line": f"Những trang sử hào hùng nhất của dân tộc luôn được khắc ghi bằng máu và lòng quả cảm phi thường tại {topic}.", "overlay_badge": "THÁNG LỊCH SỬ // ĐẠI CHIẾN"},
                    {"shot_num": 2, "framing": "medium close-up", "camera": "locked-off static", "duration_sec": 8.0, "action_description": "Tướng quân chỉ huy rút gươm lệnh, ánh mắt kiên định ngời sáng ý chí quyết tử", "veo_prompt": "Heroic close-up of Vietnamese historical military commander holding sword, intense determined eyes, ancient leather armor, cinematic rim light", "voiceover_line": "Thời khắc quyết định đã điểm, từng mũi tiến công bí mật áp sát phòng tuyến quân thù.", "overlay_badge": "CHIẾN THUẬT PHỤC KÍCH"},
                    {"shot_num": 3, "framing": "wide dynamic action", "camera": "handheld charge", "duration_sec": 8.0, "action_description": "Đoàn quân bất ngờ đột kích dữ dội, cờ bay phấp phới phá tan thế trận đối phương", "veo_prompt": "Dramatic battlefield breakthrough, fearless warriors charging forward, flags fluttering in wind, cinematic slow motion dust and sparks", "voiceover_line": "Tiếng hò reo vang dội đất trời, giáng một đòn chí mạng làm rung chuyển toàn bộ cục diện chiến trường.", "overlay_badge": "BƯỚC NGOẶT ĐẠI THẮNG"},
                    {"shot_num": 4, "framing": "wide sunset panoramic", "camera": "slow pull-back", "duration_sec": 8.0, "action_description": "Hoàng hôn buông xuống chiến trường đã thanh bình, cờ đỏ bay trên đỉnh núi non hùng vĩ", "veo_prompt": "Stunning tranquil sunset over historical mountain pass, triumphant flag flying peacefully, golden rays illuminating the land, respectful remembrance", "voiceover_line": "Ngàn năm trôi qua, khí phách anh dũng năm ấy vẫn bất tử cùng non sông gấm vóc.", "overlay_badge": "KHÍ PHÁCH MUÔN ĐỜI"},
                ]
            elif genre == "farm":
                shots = [
                    {"shot_num": 1, "framing": "wide sunrise establishing", "camera": "locked-off static", "duration_sec": 8.0, "action_description": f"Bình minh tỏa nắng vàng ươm trên vườn tược xanh ngát tại miền quê {topic}", "veo_prompt": f"Peaceful Vietnamese countryside homestead at dawn, gentle morning fog, dew on vibrant vegetables, warm golden hour sunlight, hyper-detailed 4K", "voiceover_line": "Sáng sớm ở miền quê, khi giọt sương mai còn đọng trên kẽ lá, một ngày mới mộc mạc lại bắt đầu.", "overlay_badge": "BÌNH MINH ĐỒNG QUÊ"},
                    {"shot_num": 2, "framing": "close-up hands", "camera": "macro tracking", "duration_sec": 8.0, "action_description": "Bàn tay thoăn thoắt thu hoạch những chùm quả chín mọng và rau xanh tươi non", "veo_prompt": "Macro close-up of rustic hands gently harvesting fresh ripe organic vegetables, earthy textures, natural soft lighting, ASMR farm feeling", "voiceover_line": "Những thức quà thuần khiết của đất mẹ được vun vén bằng tất cả tấm lòng người làm nông.", "overlay_badge": "NÔNG SẢN TỰ NHIÊN"},
                    {"shot_num": 3, "framing": "medium hearth", "camera": "static cozy", "duration_sec": 8.0, "action_description": "Khói bếp củi nghi ngút, niêu đất sôi lục bục với hương thơm đậm đà vị quê", "veo_prompt": "Cozy rustic kitchen hearth with crackling firewood, steaming traditional clay pot, comforting authentic Vietnamese countryside cooking, warm amber glow", "voiceover_line": "Mùi khói rơm bếp củi và hương vị thân quen khiến lòng người luôn muốn tìm về chốn bình yên.", "overlay_badge": "BẾP LỬA QUÊ NHÀ"},
                    {"shot_num": 4, "framing": "medium family gathering", "camera": "gentle slow pan", "duration_sec": 8.0, "action_description": "Mâm cơm đơn sơ dưới hiên nhà râm mát, tiếng cười nói giòn tan ấm áp", "veo_prompt": "Simple delicious countryside meal served on veranda, bamboo mat, fresh dishes, wholesome heartwarming village lifestyle, gentle evening light", "voiceover_line": "Hạnh phúc đơn sơ đôi khi chỉ là bữa cơm nhà vẹn tròn nghĩa tình đồng nội.", "overlay_badge": "VẸN TRÒN NGHĨA TÌNH"},
                ]
            else: # affiliate
                shots = [
                    {"shot_num": 1, "framing": "tight macro hook", "camera": "rapid snap zoom", "duration_sec": 6.0, "action_description": f"Khoảnh khắc đập hộp bất ngờ sản phẩm {topic} với chất liệu cao cấp vượt ngoài mong đợi", "veo_prompt": f"Stunning high-energy commercial unboxing of {topic}, luxury modern packaging, hands revealing pristine sleek product, ultra-crisp studio lighting, 4K macro", "voiceover_line": f"Ai bảo đồ giá rẻ thì không xịn? Mọi người nhìn tận mắt em này đi, chất lượng thực sự quá bất ngờ!", "overlay_badge": "HOT TREND 2026 // BÓC HỘP"},
                    {"shot_num": 2, "framing": "macro feature demonstration", "camera": "smooth 360 rotation", "duration_sec": 6.0, "action_description": "Trực tiếp kiểm chứng tính năng then chốt, giải quyết triệt để vấn đề người dùng gặp phải", "veo_prompt": f"Hyper-detailed dynamic demonstration of key features for {topic}, satisfying smooth functionality, ultra-sharp detail, high-end tech commercial vibe", "voiceover_line": "Điểm ăn tiền nhất chính là tính năng độc quyền này, dùng cực kỳ mượt mà và tiện lợi.", "overlay_badge": "TÍNH NĂNG ĐỈNH CAO"},
                    {"shot_num": 3, "framing": "split comparison before after", "camera": "side-by-side slide", "duration_sec": 6.0, "action_description": "So sánh trước và sau khi sử dụng, hiệu quả rõ rệt ngay tức thì", "veo_prompt": f"Side-by-side visual contrast demonstrating remarkable effectiveness of {topic}, vivid colorful proof, clean professional graphics", "voiceover_line": "Hiệu quả rõ rệt trông thấy ngay sau lần dùng đầu tiên, tiết kiệm đến 80% thời gian cho bạn.", "overlay_badge": "HIỆU QUẢ VƯỢT TRỘI"},
                    {"shot_num": 4, "framing": "product hero with voucher badge", "camera": "slow heroic tilt up", "duration_sec": 6.0, "action_description": "Sản phẩm đặt trang trọng với voucher giảm sốc, ngón tay trỏ xuống góc trái kêu gọi mua", "veo_prompt": f"Hero product shot of {topic} with floating golden discount badge, glowing energetic neon sparkles, clear call-to-action point gesture, retail perfection", "voiceover_line": "Hôm nay đang có voucher giảm sốc 50% chỉ còn trong hôm nay, bấm ngay giỏ hàng góc trái bên dưới để săn deal nha!", "overlay_badge": "GIẢM 50% // BẤM GIỎ HÀNG"},
                ]

            script_data = {
                "title": name,
                "genre": genre,
                "logline": f"Tác phẩm {GENRE_METADATA[genre]['label']}: {topic}",
                "hook": shots[0]["voiceover_line"],
                "narration_script": " ".join(s["voiceover_line"] for s in shots),
                "shots": shots,
            }

        scenes = script_data.get("shots") or []
        self._update_project(
            project_id,
            script_json=script_data,
            scenes_json=scenes,
            step="script",
            progress=35.0,
        )
        self.hub.log(f"[{genre.upper()} #{project_id}] Đã lập xong kịch bản chuyên biệt ({len(scenes)} phân cảnh).", level="info")
        return script_data

    # ------------------------------------------------------------------
    # Step 2: Full Specialty Pipeline Execution
    # ------------------------------------------------------------------

    async def run_pipeline(
        self,
        project_id: int,
        step: str = "all",
        wait: bool = False,
    ) -> dict[str, Any]:
        """Execute specialty studio production pipeline (script -> clips -> master assembly)."""
        pid = int(project_id)
        project = self.get_project(pid)
        if not project:
            raise KeyError(f"Không tìm thấy dự án specialty #{pid}")

        self._update_project(pid, status="running", step=step)
        genre = project.get("genre", "war")
        name = project.get("name", "Specialty")
        settings = project.get("settings") or {}
        out_dir = Path(project.get("output_dir") or (OUTPUT_DIR / f"spec_{genre}_{pid}"))
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            # 1. Script
            if step in ("all", "script") or not project.get("script"):
                script_data = await self.generate_script(pid)
            else:
                script_data = project["script"]

            scenes = script_data.get("shots") or project.get("scenes") or []

            # 2. Clips
            if step in ("all", "clips", "master"):
                clips_dir = out_dir / "01_clips"
                clips_dir.mkdir(parents=True, exist_ok=True)
                total_s = len(scenes)

                for idx, sc in enumerate(scenes):
                    snum = sc.get("shot_num", idx + 1)
                    clip_file = clips_dir / f"shot_{snum:03d}.mp4"
                    if not clip_file.is_file() or clip_file.stat().st_size < 1000:
                        vprompt = sc.get("veo_prompt") or sc.get("action_description") or f"Cinematic {genre} scene"
                        dur_sec = int(sc.get("duration_sec", 6.0 if genre == "affiliate" else 8.0))
                        await self._generate_clip(
                            prompt=vprompt,
                            out_path=clip_file,
                            aspect_ratio=settings.get("aspect_ratio", "9:16" if genre == "affiliate" else "16:9"),
                            duration_sec=dur_sec,
                        )
                    sc["clip_path"] = str(clip_file)
                    sc["status"] = "done"

                    cur_prog = 35.0 + 45.0 * ((idx + 1) / max(1, total_s))
                    self._update_project(pid, scenes_json=scenes, progress=round(cur_prog, 1))

            # 3. Master Montage Assembly
            if step in ("all", "master"):
                self.hub.log(f"[{genre.upper()} #{pid}] Đang dựng video thành phẩm...", level="info")
                final_mp4 = out_dir / f"{genre}_{slugify(name)}_master.mp4"
                title_card_png = out_dir / "00_title.png"

                w, h = (720, 1280) if genre == "affiliate" else (1280, 720)

                await asyncio.to_thread(
                    render_title_card_png,
                    out_path=title_card_png,
                    title=name,
                    subtitle=script_data.get("logline", ""),
                    aspect_ratio="9:16" if genre == "affiliate" else "16:9",
                    size=(w, h),
                )

                shot_items = []
                for sc in scenes:
                    cp = sc.get("clip_path")
                    if cp and Path(cp).is_file():
                        shot_items.append(
                            {
                                "clip_path": Path(cp),
                                "duration_sec": float(sc.get("duration_sec", 6.0 if genre == "affiliate" else 8.0)),
                                "lines": [{"speaker": "Thuyết Minh", "to": "Khán Giả", "text": sc.get("voiceover_line", "")}] if sc.get("voiceover_line") else [],
                            }
                        )

                if not shot_items:
                    demo_clip = out_dir / "demo_shot.mp4"
                    await self._generate_clip(f"Demo scene of {name}", demo_clip, duration_sec=4)
                    shot_items.append({"clip_path": demo_clip, "duration_sec": 4.0, "lines": []})

                await asyncio.to_thread(
                    assemble_film_mp4,
                    shots_or_clips=shot_items,
                    out_path=final_mp4,
                    title=name,
                    subtitle=script_data.get("logline", ""),
                    aspect_ratio="9:16" if genre == "affiliate" else "16:9",
                    bgm_mood=settings.get("bgm_mood", GENRE_METADATA.get(genre, {}).get("bgm_mood", "warm")),
                    make_hook=True if genre == "affiliate" else False,
                )

                # Index into media library if available
                if hasattr(self.db, "index_media_item"):
                    try:
                        self.db.index_media_item(
                            project_type=f"specialty_{genre}",
                            project_id=pid,
                            title=f"{GENRE_METADATA.get(genre, {}).get('label', genre)}: {name}",
                            media_type="video/mp4",
                            file_path=str(final_mp4),
                            duration_sec=sum(s["duration_sec"] for s in shot_items),
                            resolution=f"{w}x{h}",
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
                self.hub.log(f"[{genre.upper()} #{pid}] Hoàn tất xuất bản video: '{final_mp4.name}'!", level="info")

            return self.get_project(pid) or {}

        except Exception as exc:
            self._update_project(pid, status="error")
            self.hub.log(f"[{genre.upper()} #{pid}] Lỗi quy trình: {exc}", level="error")
            raise
