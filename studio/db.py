"""Thread-safe SQLite WAL storage layer for Flow Film Studio."""

from __future__ import annotations

from contextlib import contextmanager
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
import unicodedata
from typing import Any, Iterator

from . import config as cfg_mod
from .config import DB_PATH, DEFAULT_FLOW_SELECTORS, DEFAULT_SETTINGS


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(text: str, fallback: str = "project") -> str:
    """Convert Vietnamese/Unicode title into a clean ASCII slug."""
    raw = (text or "").strip().replace("đ", "d").replace("Đ", "D")
    norm = unicodedata.normalize("NFKD", raw)
    ascii_str = "".join(ch for ch in norm if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", ascii_str).strip("_").lower()
    return slug[:64] or fallback


def json_dumps(value: Any, default: Any = None) -> str:
    """Serialize Python object or validate existing JSON string."""
    if value is None:
        value = {} if default is None else default
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            try:
                json.loads(stripped)
                return stripped
            except json.JSONDecodeError:
                pass
    return json.dumps(value, ensure_ascii=False)


def json_loads(raw: Any, default: Any) -> Any:
    """Deserialize JSON text safely, falling back to a deep copy of default."""
    if raw is None or raw == "":
        return copy.deepcopy(default)
    if isinstance(raw, (dict, list)):
        return copy.deepcopy(raw)
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return copy.deepcopy(default)
    return copy.deepcopy(default)


_FILM_JSON_PAIRS: tuple[tuple[str, str, Any], ...] = (
    ("settings_json", "settings", {}),
    ("bible_json", "bible", {}),
    ("cast_json", "cast", []),
    ("refs_json", "refs", []),
)

_SHOT_JSON_PAIRS: tuple[tuple[str, str, Any], ...] = (
    ("lines_json", "lines", []),
    ("refs_json", "refs", []),
    ("characters_json", "characters", []),
    ("sides_json", "sides", {}),
)

_SERIES_JSON_PAIRS: tuple[tuple[str, str, Any], ...] = (
    ("settings_json", "settings", {}),
    ("bible_json", "bible", {}),
    ("cast_json", "cast", []),
    ("episodes_json", "episodes", []),
    ("refs_json", "refs", []),
)

_FILM_SCALAR_COLS: frozenset[str] = frozenset(
    {
        "name",
        "slug",
        "series_id",
        "episode_num",
        "status",
        "step",
        "progress",
        "error",
        "output_dir",
        "final_video_path",
        "srt_path",
        "recap_path",
        "hook_path",
        "bgm_path",
    }
)

_SHOT_SCALAR_COLS: frozenset[str] = frozenset(
    {
        "idx",
        "scene_num",
        "scene_title",
        "location",
        "time_of_day",
        "duration_sec",
        "camera",
        "framing",
        "action",
        "emotion",
        "frame_prompt",
        "clip_prompt",
        "frame_path",
        "clip_path",
        "status",
        "error",
        "is_hook",
    }
)

_SERIES_SCALAR_COLS: frozenset[str] = frozenset(
    {
        "name",
        "slug",
        "status",
        "step",
        "progress",
        "error",
        "output_dir",
    }
)


class DB:
    """Thread-safe SQLite database with WAL mode and JSON column helpers."""

    def __init__(self, path: Path | str = DB_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _session(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA foreign_keys=ON;")
                conn.execute("PRAGMA busy_timeout=5000;")
                yield conn
                if write:
                    conn.commit()
            except Exception:
                if write:
                    conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._session(write=True) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS series (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    slug TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'idle',
                    step TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0.0,
                    error TEXT NOT NULL DEFAULT '',
                    output_dir TEXT NOT NULL DEFAULT '',
                    settings_json TEXT NOT NULL DEFAULT '{}',
                    bible_json TEXT NOT NULL DEFAULT '{}',
                    cast_json TEXT NOT NULL DEFAULT '[]',
                    episodes_json TEXT NOT NULL DEFAULT '[]',
                    refs_json TEXT NOT NULL DEFAULT '[]',
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS films (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    slug TEXT NOT NULL DEFAULT '',
                    series_id INTEGER,
                    episode_num INTEGER,
                    status TEXT NOT NULL DEFAULT 'idle',
                    step TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0.0,
                    error TEXT NOT NULL DEFAULT '',
                    output_dir TEXT NOT NULL DEFAULT '',
                    final_video_path TEXT NOT NULL DEFAULT '',
                    srt_path TEXT NOT NULL DEFAULT '',
                    recap_path TEXT NOT NULL DEFAULT '',
                    hook_path TEXT NOT NULL DEFAULT '',
                    bgm_path TEXT NOT NULL DEFAULT '',
                    settings_json TEXT NOT NULL DEFAULT '{}',
                    bible_json TEXT NOT NULL DEFAULT '{}',
                    cast_json TEXT NOT NULL DEFAULT '[]',
                    refs_json TEXT NOT NULL DEFAULT '[]',
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_films_series
                    ON films(series_id, episode_num);

                CREATE TABLE IF NOT EXISTS shots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    film_id INTEGER NOT NULL,
                    idx INTEGER NOT NULL DEFAULT 0,
                    scene_num INTEGER NOT NULL DEFAULT 1,
                    scene_title TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    time_of_day TEXT NOT NULL DEFAULT '',
                    duration_sec REAL NOT NULL DEFAULT 8.0,
                    camera TEXT NOT NULL DEFAULT '',
                    framing TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL DEFAULT '',
                    emotion TEXT NOT NULL DEFAULT '',
                    frame_prompt TEXT NOT NULL DEFAULT '',
                    clip_prompt TEXT NOT NULL DEFAULT '',
                    frame_path TEXT NOT NULL DEFAULT '',
                    clip_path TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    error TEXT NOT NULL DEFAULT '',
                    is_hook INTEGER NOT NULL DEFAULT 0,
                    lines_json TEXT NOT NULL DEFAULT '[]',
                    refs_json TEXT NOT NULL DEFAULT '[]',
                    characters_json TEXT NOT NULL DEFAULT '[]',
                    sides_json TEXT NOT NULL DEFAULT '{}',
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_shots_film_idx
                    ON shots(film_id, idx);

                CREATE TABLE IF NOT EXISTS flow_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    profile_slug TEXT NOT NULL UNIQUE,
                    debug_port INTEGER NOT NULL,
                    proxy_server TEXT NOT NULL DEFAULT '',
                    daily_limit INTEGER NOT NULL DEFAULT 150,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    offscreen INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS gen_quota_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'clip',
                    status TEXT NOT NULL DEFAULT 'ok',
                    created_ts REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (account_id) REFERENCES flow_accounts(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_quota_acc_ts
                    ON gen_quota_log(account_id, created_ts);

                CREATE TABLE IF NOT EXISTS studio_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_type TEXT NOT NULL DEFAULT 'film',
                    project_id INTEGER NOT NULL,
                    step TEXT NOT NULL DEFAULT 'all',
                    priority INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'queued',
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_queue_status_prio
                    ON studio_queue(status, priority DESC, id ASC);
                """
            )
            acc_cnt_row = conn.execute("SELECT COUNT(*) AS cnt FROM flow_accounts").fetchone()
            if acc_cnt_row is None or int(acc_cnt_row["cnt"]) == 0:
                now = _utc_now()
                conn.execute(
                    """
                    INSERT INTO flow_accounts (
                        name, profile_slug, debug_port, proxy_server, daily_limit,
                        enabled, offscreen, notes, created_at, updated_at
                    )
                    VALUES (?, 'default', 9222, '', 150, 1, 0, '', ?, ?)
                    """,
                    ("Tài khoản chính #1", now, now),
                )

    def close(self) -> None:
        """No-op compatibility method; connections close cleanly after each operation."""
        return None

    # ------------------------------------------------------------------
    # Row hydration & normalization helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _hydrate_row(
        row: sqlite3.Row | None,
        json_pairs: tuple[tuple[str, str, Any], ...],
    ) -> dict[str, Any] | None:
        if row is None:
            return None
        raw = dict(row)
        extra = json_loads(raw.pop("extra_json", "{}"), {})
        out: dict[str, Any] = {}
        if isinstance(extra, dict):
            out.update(extra)
        out.update(raw)
        for col_name, short_name, default_val in json_pairs:
            raw_json = raw.get(col_name, "")
            parsed = json_loads(raw_json, default_val)
            out[short_name] = parsed
            out[col_name] = json_dumps(parsed, default_val)
        return out

    def _hydrate_film(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        data = self._hydrate_row(row, _FILM_JSON_PAIRS)
        if data is None:
            return None
        if not data.get("video_path") and data.get("final_video_path"):
            data["video_path"] = data["final_video_path"]
        return data

    def _hydrate_shot(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        data = self._hydrate_row(row, _SHOT_JSON_PAIRS)
        if data is None:
            return None
        data["is_hook"] = bool(data.get("is_hook", 0))
        return data

    def _hydrate_series(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        return self._hydrate_row(row, _SERIES_JSON_PAIRS)

    @staticmethod
    def _split_updates(
        fields: dict[str, Any],
        scalar_cols: frozenset[str],
        json_pairs: tuple[tuple[str, str, Any], ...],
        existing_extra: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        col_updates: dict[str, Any] = {}
        extra = dict(existing_extra or {})

        short_to_col = {short: (col, default) for col, short, default in json_pairs}
        col_to_default = {col: default for col, _, default in json_pairs}

        for key, val in fields.items():
            if key in ("id", "created_at", "updated_at", "film_id"):
                continue
            if key == "video_path" and "final_video_path" in scalar_cols:
                col_updates["final_video_path"] = val or ""
                extra["video_path"] = val or ""
                continue
            if key in short_to_col:
                col_name, default_val = short_to_col[key]
                col_updates[col_name] = json_dumps(val, default_val)
            elif key in col_to_default:
                col_updates[key] = json_dumps(val, col_to_default[key])
            elif key in scalar_cols:
                if key == "is_hook":
                    col_updates[key] = 1 if val else 0
                else:
                    col_updates[key] = val
            else:
                extra[key] = val

        return col_updates, extra

    # ------------------------------------------------------------------
    # Global Studio Settings
    # ------------------------------------------------------------------

    def get_settings(self) -> dict[str, Any]:
        """Return merged global studio settings."""
        merged = copy.deepcopy(DEFAULT_SETTINGS)
        with self._session(write=False) as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'global'"
            ).fetchone()
        if row:
            saved = json_loads(row["value_json"], {})
            if isinstance(saved, dict):
                saved_selectors = saved.get("flow_selectors")
                merged.update(saved)
                selectors = copy.deepcopy(DEFAULT_FLOW_SELECTORS)
                if isinstance(saved_selectors, dict):
                    selectors.update(
                        {str(k): str(v) for k, v in saved_selectors.items() if v is not None}
                    )
                merged["flow_selectors"] = selectors
        return merged

    def set_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Merge patch into global studio settings and persist."""
        with self._lock:
            current = self.get_settings()
            if isinstance(patch, dict):
                selectors_patch = patch.get("flow_selectors")
                for k, v in patch.items():
                    if k == "flow_selectors":
                        continue
                    current[k] = v
                if isinstance(selectors_patch, dict):
                    merged_sel = copy.deepcopy(current.get("flow_selectors") or DEFAULT_FLOW_SELECTORS)
                    for sk, sv in selectors_patch.items():
                        if sv is not None:
                            merged_sel[str(sk)] = str(sv)
                    current["flow_selectors"] = merged_sel
                if "chrome_debug_port" in current:
                    try:
                        current["chrome_debug_port"] = int(current["chrome_debug_port"])
                    except (TypeError, ValueError):
                        current["chrome_debug_port"] = 9222
                if "drama_speed" in current:
                    try:
                        current["drama_speed"] = float(current["drama_speed"])
                    except (TypeError, ValueError):
                        current["drama_speed"] = 1.05
                if "resolution" in current:
                    res = str(current.get("resolution") or "720p").strip().lower()
                    current["resolution"] = "1080p" if res == "1080p" else "720p"
                if "burn_subtitles" in current:
                    current["burn_subtitles"] = bool(current["burn_subtitles"])
                if "tight_cut" in current:
                    current["tight_cut"] = bool(current["tight_cut"])
                if "speech_qc_enabled" in current:
                    current["speech_qc_enabled"] = bool(current["speech_qc_enabled"])
                if "max_clip_takes" in current:
                    try:
                        current["max_clip_takes"] = max(1, min(4, int(current["max_clip_takes"])))
                    except (TypeError, ValueError):
                        current["max_clip_takes"] = 3
                if "qc_asr_mode" in current:
                    asr_m = str(current.get("qc_asr_mode") or "acoustic").strip().lower()
                    current["qc_asr_mode"] = "faster_whisper" if asr_m == "faster_whisper" else "acoustic"
                if "parallel_workers" in current:
                    try:
                        current["parallel_workers"] = max(1, min(4, int(current["parallel_workers"])))
                    except (TypeError, ValueError):
                        current["parallel_workers"] = 2

            now = _utc_now()
            with self._session(write=True) as conn:
                conn.execute(
                    """
                    INSERT INTO app_settings (key, value_json, updated_at)
                    VALUES ('global', ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (json_dumps(current, {}), now),
                )
                if isinstance(patch, dict) and "chrome_debug_port" in patch:
                    conn.execute(
                        "UPDATE flow_accounts SET debug_port = ?, updated_at = ? WHERE profile_slug = 'default'",
                        (int(current.get("chrome_debug_port") or 9222), now),
                    )
            return current

    # ------------------------------------------------------------------
    # Films CRUD
    # ------------------------------------------------------------------

    def create_film(
        self,
        name: str,
        settings: dict[str, Any] | None = None,
        series_id: int | None = None,
        episode_num: int | None = None,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip() or "Phim mới"
        slug = slugify(clean_name, fallback="phim")
        now = _utc_now()
        settings_dict = copy.deepcopy(settings) if isinstance(settings, dict) else {}
        with self._session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO films (
                    name, slug, series_id, episode_num, status, step, progress,
                    settings_json, bible_json, cast_json, refs_json, extra_json,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'idle', '', 0.0, ?, '{}', '[]', '[]', '{}', ?, ?)
                """,
                (
                    clean_name,
                    slug,
                    series_id,
                    episode_num,
                    json_dumps(settings_dict, {}),
                    now,
                    now,
                ),
            )
            film_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM films WHERE id = ?", (film_id,)).fetchone()
            film = self._hydrate_film(row)
            assert film is not None
            return film

    def get_film(self, film_id: int) -> dict[str, Any] | None:
        with self._session(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM films WHERE id = ?", (int(film_id),)
            ).fetchone()
        return self._hydrate_film(row)

    def list_films(self, include_episodes: bool = False) -> list[dict[str, Any]]:
        with self._session(write=False) as conn:
            if include_episodes:
                rows = conn.execute(
                    "SELECT * FROM films ORDER BY id DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM films WHERE series_id IS NULL ORDER BY id DESC"
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = self._hydrate_film(r)
            if item is not None:
                out.append(item)
        return out

    def update_film(self, film_id: int, **fields: Any) -> dict[str, Any]:
        fid = int(film_id)
        with self._session(write=True) as conn:
            raw_row = conn.execute(
                "SELECT * FROM films WHERE id = ?", (fid,)
            ).fetchone()
            if raw_row is None:
                raise KeyError(f"Film {film_id} not found")

            existing_extra = json_loads(raw_row["extra_json"], {})
            col_updates, new_extra = self._split_updates(
                fields, _FILM_SCALAR_COLS, _FILM_JSON_PAIRS, existing_extra
            )
            col_updates["extra_json"] = json_dumps(new_extra, {})
            col_updates["updated_at"] = _utc_now()

            assignments = ", ".join(f"{col} = ?" for col in col_updates)
            params = list(col_updates.values()) + [fid]
            conn.execute(f"UPDATE films SET {assignments} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM films WHERE id = ?", (fid,)).fetchone()
            updated = self._hydrate_film(row)
            assert updated is not None
            return updated

    def delete_film(self, film_id: int) -> None:
        fid = int(film_id)
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM shots WHERE film_id = ?", (fid,))
            conn.execute("DELETE FROM films WHERE id = ?", (fid,))

    # ------------------------------------------------------------------
    # Shots CRUD
    # ------------------------------------------------------------------

    def upsert_shots(self, film_id: int, shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
        fid = int(film_id)
        now = _utc_now()
        with self._session(write=True) as conn:
            existing_rows = conn.execute(
                "SELECT * FROM shots WHERE film_id = ? ORDER BY idx ASC, id ASC",
                (fid,),
            ).fetchall()
            by_id = {int(r["id"]): r for r in existing_rows}
            by_idx = {int(r["idx"]): r for r in existing_rows}

            kept_ids: set[int] = set()
            for pos, raw_shot in enumerate(shots or []):
                shot_in = dict(raw_shot)
                explicit_id = shot_in.get("id")
                idx_val = shot_in.get(
                    "idx",
                    shot_in.get("shot_index", shot_in.get("shot_num", pos)),
                )
                try:
                    idx_int = int(idx_val)
                except (TypeError, ValueError):
                    idx_int = pos
                shot_in["idx"] = idx_int

                target_row: sqlite3.Row | None = None
                if explicit_id is not None:
                    try:
                        target_row = by_id.get(int(explicit_id))
                    except (TypeError, ValueError):
                        target_row = None
                if target_row is None and idx_int in by_idx and int(by_idx[idx_int]["id"]) not in kept_ids:
                    target_row = by_idx[idx_int]

                if target_row is not None:
                    sid = int(target_row["id"])
                    existing_extra = json_loads(target_row["extra_json"], {})
                    col_updates, new_extra = self._split_updates(
                        shot_in, _SHOT_SCALAR_COLS, _SHOT_JSON_PAIRS, existing_extra
                    )
                    col_updates["extra_json"] = json_dumps(new_extra, {})
                    col_updates["updated_at"] = now
                    assignments = ", ".join(f"{c} = ?" for c in col_updates)
                    conn.execute(
                        f"UPDATE shots SET {assignments} WHERE id = ?",
                        list(col_updates.values()) + [sid],
                    )
                    kept_ids.add(sid)
                else:
                    col_updates, new_extra = self._split_updates(
                        shot_in, _SHOT_SCALAR_COLS, _SHOT_JSON_PAIRS, {}
                    )
                    col_updates.setdefault("idx", idx_int)
                    col_updates.setdefault("scene_num", 1)
                    col_updates.setdefault("duration_sec", 8.0)
                    col_updates.setdefault("status", "pending")
                    col_updates["film_id"] = fid
                    col_updates["extra_json"] = json_dumps(new_extra, {})
                    col_updates["created_at"] = now
                    col_updates["updated_at"] = now
                    cols_sql = ", ".join(col_updates.keys())
                    placeholders = ", ".join("?" for _ in col_updates)
                    cur = conn.execute(
                        f"INSERT INTO shots ({cols_sql}) VALUES ({placeholders})",
                        list(col_updates.values()),
                    )
                    kept_ids.add(int(cur.lastrowid))

            for old_id in by_id:
                if old_id not in kept_ids:
                    conn.execute("DELETE FROM shots WHERE id = ?", (old_id,))

            rows = conn.execute(
                "SELECT * FROM shots WHERE film_id = ? ORDER BY idx ASC, id ASC",
                (fid,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                hydrated = self._hydrate_shot(r)
                if hydrated is not None:
                    out.append(hydrated)
            return out

    def get_shots(self, film_id: int) -> list[dict[str, Any]]:
        with self._session(write=False) as conn:
            rows = conn.execute(
                "SELECT * FROM shots WHERE film_id = ? ORDER BY idx ASC, id ASC",
                (int(film_id),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            hydrated = self._hydrate_shot(r)
            if hydrated is not None:
                out.append(hydrated)
        return out

    def get_shot(self, shot_id: int) -> dict[str, Any] | None:
        with self._session(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM shots WHERE id = ?", (int(shot_id),)
            ).fetchone()
        return self._hydrate_shot(row)

    def update_shot(self, shot_id: int, **fields: Any) -> dict[str, Any]:
        sid = int(shot_id)
        with self._session(write=True) as conn:
            raw_row = conn.execute(
                "SELECT * FROM shots WHERE id = ?", (sid,)
            ).fetchone()
            if raw_row is None:
                raise KeyError(f"Shot {shot_id} not found")

            existing_extra = json_loads(raw_row["extra_json"], {})
            col_updates, new_extra = self._split_updates(
                fields, _SHOT_SCALAR_COLS, _SHOT_JSON_PAIRS, existing_extra
            )
            col_updates["extra_json"] = json_dumps(new_extra, {})
            col_updates["updated_at"] = _utc_now()

            assignments = ", ".join(f"{col} = ?" for col in col_updates)
            params = list(col_updates.values()) + [sid]
            conn.execute(f"UPDATE shots SET {assignments} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM shots WHERE id = ?", (sid,)).fetchone()
            updated = self._hydrate_shot(row)
            assert updated is not None
            return updated

    # ------------------------------------------------------------------
    # Series CRUD
    # ------------------------------------------------------------------

    def create_series(
        self,
        name: str,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip() or "Phim bộ mới"
        slug = slugify(clean_name, fallback="series")
        now = _utc_now()
        settings_dict = copy.deepcopy(settings) if isinstance(settings, dict) else {}
        with self._session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO series (
                    name, slug, status, step, progress,
                    settings_json, bible_json, cast_json, episodes_json, refs_json, extra_json,
                    created_at, updated_at
                )
                VALUES (?, ?, 'idle', '', 0.0, ?, '{}', '[]', '[]', '[]', '{}', ?, ?)
                """,
                (clean_name, slug, json_dumps(settings_dict, {}), now, now),
            )
            series_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM series WHERE id = ?", (series_id,)).fetchone()
            series = self._hydrate_series(row)
            assert series is not None
            return series

    def get_series(self, series_id: int) -> dict[str, Any] | None:
        with self._session(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM series WHERE id = ?", (int(series_id),)
            ).fetchone()
        return self._hydrate_series(row)

    def list_series(self) -> list[dict[str, Any]]:
        with self._session(write=False) as conn:
            rows = conn.execute(
                "SELECT * FROM series ORDER BY id DESC"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = self._hydrate_series(r)
            if item is not None:
                out.append(item)
        return out

    def update_series(self, series_id: int, **fields: Any) -> dict[str, Any]:
        sid = int(series_id)
        with self._session(write=True) as conn:
            raw_row = conn.execute(
                "SELECT * FROM series WHERE id = ?", (sid,)
            ).fetchone()
            if raw_row is None:
                raise KeyError(f"Series {series_id} not found")

            existing_extra = json_loads(raw_row["extra_json"], {})
            col_updates, new_extra = self._split_updates(
                fields, _SERIES_SCALAR_COLS, _SERIES_JSON_PAIRS, existing_extra
            )
            col_updates["extra_json"] = json_dumps(new_extra, {})
            col_updates["updated_at"] = _utc_now()

            assignments = ", ".join(f"{col} = ?" for col in col_updates)
            params = list(col_updates.values()) + [sid]
            conn.execute(f"UPDATE series SET {assignments} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM series WHERE id = ?", (sid,)).fetchone()
            updated = self._hydrate_series(row)
            assert updated is not None
            return updated

    def delete_series(self, series_id: int) -> None:
        sid = int(series_id)
        with self._session(write=True) as conn:
            ep_rows = conn.execute(
                "SELECT id FROM films WHERE series_id = ?", (sid,)
            ).fetchall()
            for ep in ep_rows:
                fid = int(ep["id"])
                conn.execute("DELETE FROM shots WHERE film_id = ?", (fid,))
            conn.execute("DELETE FROM films WHERE series_id = ?", (sid,))
            conn.execute("DELETE FROM series WHERE id = ?", (sid,))

    def reset_stale_runs(self) -> int:
        """Reset orphaned 'running' films/series/queue rows left behind after a crash or restart."""
        now = _utc_now()
        with self._session(write=True) as conn:
            c1 = conn.execute(
                "UPDATE films SET status = 'stopped', step = 'interrupted', updated_at = ? WHERE status = 'running'",
                (now,),
            )
            c2 = conn.execute(
                "UPDATE series SET status = 'stopped', step = 'interrupted', updated_at = ? WHERE status = 'running'",
                (now,),
            )
            c3 = conn.execute(
                "UPDATE studio_queue SET status = 'queued', updated_at = ? WHERE status IN ('running', 'waiting_network')",
                (now,),
            )
            return int((c1.rowcount or 0) + (c2.rowcount or 0) + (c3.rowcount or 0))

    # ------------------------------------------------------------------
    # Multi-Profile Flow Accounts & 24h Quota Log
    # ------------------------------------------------------------------

    @staticmethod
    def _hydrate_account(row: sqlite3.Row, used_24h: int) -> dict[str, Any]:
        raw = dict(row)
        slug = str(raw.get("profile_slug") or "default")
        if slug == "default":
            prof_dir = Path(cfg_mod.CHROME_PROFILE_DIR)
        else:
            prof_dir = Path(cfg_mod.DATA_DIR) / "profiles" / slug
        daily_limit = max(1, int(raw.get("daily_limit") or 150))
        used = max(0, int(used_24h))
        return {
            "id": int(raw["id"]),
            "name": str(raw.get("name") or f"Tài khoản #{raw['id']}"),
            "profile_slug": slug,
            "profile_dir": str(prof_dir),
            "debug_port": int(raw.get("debug_port") or 9222),
            "proxy_server": str(raw.get("proxy_server") or ""),
            "daily_limit": daily_limit,
            "used_24h": used,
            "remaining_24h": max(0, daily_limit - used),
            "enabled": bool(raw.get("enabled", 1)),
            "offscreen": bool(raw.get("offscreen", 0)),
            "notes": str(raw.get("notes") or ""),
            "created_at": str(raw.get("created_at") or ""),
            "updated_at": str(raw.get("updated_at") or ""),
        }

    def _ensure_default_account_unlocked(self, conn: sqlite3.Connection) -> None:
        cnt_row = conn.execute("SELECT COUNT(*) AS cnt FROM flow_accounts").fetchone()
        if cnt_row is None or int(cnt_row["cnt"]) == 0:
            now = _utc_now()
            conn.execute(
                """
                INSERT INTO flow_accounts (
                    name, profile_slug, debug_port, proxy_server, daily_limit,
                    enabled, offscreen, notes, created_at, updated_at
                )
                VALUES (?, 'default', 9222, '', 150, 1, 0, '', ?, ?)
                """,
                ("Tài khoản chính #1", now, now),
            )

    def list_accounts(self) -> list[dict[str, Any]]:
        cutoff = time.time() - 86400.0
        with self._session(write=True) as conn:
            self._ensure_default_account_unlocked(conn)
            rows = conn.execute("SELECT * FROM flow_accounts ORDER BY id ASC").fetchall()
            usage_rows = conn.execute(
                """
                SELECT account_id, COUNT(*) AS cnt
                FROM gen_quota_log
                WHERE created_ts >= ? AND status = 'ok'
                GROUP BY account_id
                """,
                (cutoff,),
            ).fetchall()
        usage_map = {int(r["account_id"]): int(r["cnt"]) for r in usage_rows}
        return [self._hydrate_account(r, usage_map.get(int(r["id"]), 0)) for r in rows]

    def get_account(self, account_id: int) -> dict[str, Any] | None:
        aid = int(account_id)
        cutoff = time.time() - 86400.0
        with self._session(write=False) as conn:
            row = conn.execute("SELECT * FROM flow_accounts WHERE id = ?", (aid,)).fetchone()
            if row is None:
                return None
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM gen_quota_log WHERE account_id = ? AND created_ts >= ? AND status = 'ok'",
                (aid, cutoff),
            ).fetchone()
        used = int(cnt_row["cnt"]) if cnt_row else 0
        return self._hydrate_account(row, used)

    def create_account(self, data: dict[str, Any] | None = None) -> dict[str, Any]:
        src = dict(data or {})
        name = str(src.get("name") or "").strip()
        proxy_server = str(src.get("proxy_server") or "").strip()
        try:
            daily_limit = max(1, int(src.get("daily_limit") or 150))
        except (TypeError, ValueError):
            daily_limit = 150
        enabled = 1 if bool(src.get("enabled", True)) else 0
        offscreen = 1 if bool(src.get("offscreen", False)) else 0
        notes = str(src.get("notes") or "").strip()

        with self._session(write=True) as conn:
            self._ensure_default_account_unlocked(conn)
            existing = conn.execute("SELECT profile_slug, debug_port FROM flow_accounts").fetchall()
            used_ports = {int(r["debug_port"]) for r in existing}
            used_slugs = {str(r["profile_slug"]) for r in existing}

            raw_port = src.get("debug_port")
            if raw_port:
                try:
                    debug_port = max(1024, min(65535, int(raw_port)))
                except (TypeError, ValueError):
                    debug_port = 9223
            else:
                debug_port = 9223
                while debug_port in used_ports:
                    debug_port += 1

            idx = len(existing) + 1
            if not name:
                name = f"Tài khoản phụ #{idx}"

            raw_slug = str(src.get("profile_slug") or "").strip()
            base_slug = slugify(raw_slug or name, fallback=f"acc_{idx}")
            slug = base_slug
            suffix = 2
            while slug in used_slugs:
                slug = f"{base_slug[:56]}_{suffix}"
                suffix += 1

            now = _utc_now()
            cur = conn.execute(
                """
                INSERT INTO flow_accounts (
                    name, profile_slug, debug_port, proxy_server, daily_limit,
                    enabled, offscreen, notes, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, slug, debug_port, proxy_server, daily_limit, enabled, offscreen, notes, now, now),
            )
            aid = int(cur.lastrowid)
        acc = self.get_account(aid)
        assert acc is not None
        return acc

    def update_account(self, account_id: int, **fields: Any) -> dict[str, Any]:
        aid = int(account_id)
        with self._session(write=True) as conn:
            row = conn.execute("SELECT * FROM flow_accounts WHERE id = ?", (aid,)).fetchone()
            if row is None:
                raise KeyError(f"Không tìm thấy tài khoản #{account_id}")
            updates: dict[str, Any] = {}
            if "name" in fields and fields["name"] is not None:
                updates["name"] = str(fields["name"]).strip() or str(row["name"])
            if "debug_port" in fields and fields["debug_port"] is not None:
                updates["debug_port"] = max(1024, min(65535, int(fields["debug_port"])))
            if "proxy_server" in fields and fields["proxy_server"] is not None:
                updates["proxy_server"] = str(fields["proxy_server"]).strip()
            if "daily_limit" in fields and fields["daily_limit"] is not None:
                updates["daily_limit"] = max(1, int(fields["daily_limit"]))
            if "enabled" in fields and fields["enabled"] is not None:
                updates["enabled"] = 1 if bool(fields["enabled"]) else 0
            if "offscreen" in fields and fields["offscreen"] is not None:
                updates["offscreen"] = 1 if bool(fields["offscreen"]) else 0
            if "notes" in fields and fields["notes"] is not None:
                updates["notes"] = str(fields["notes"]).strip()

            if updates:
                updates["updated_at"] = _utc_now()
                assigns = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(
                    f"UPDATE flow_accounts SET {assigns} WHERE id = ?",
                    list(updates.values()) + [aid],
                )
        updated = self.get_account(aid)
        assert updated is not None
        return updated

    def delete_account(self, account_id: int) -> None:
        aid = int(account_id)
        with self._session(write=True) as conn:
            row = conn.execute("SELECT * FROM flow_accounts WHERE id = ?", (aid,)).fetchone()
            if row is None:
                raise KeyError(f"Không tìm thấy tài khoản #{account_id}")
            cnt_row = conn.execute("SELECT COUNT(*) AS cnt FROM flow_accounts").fetchone()
            total = int(cnt_row["cnt"]) if cnt_row else 0
            if total <= 1 or str(row["profile_slug"]) == "default":
                raise ValueError("Không thể xóa tài khoản mặc định hoặc tài khoản cuối cùng.")
            conn.execute("DELETE FROM flow_accounts WHERE id = ?", (aid,))
            self._ensure_default_account_unlocked(conn)

    def record_gen_usage(self, account_id: int, kind: str = "clip", status: str = "ok") -> None:
        aid = int(account_id)
        now = _utc_now()
        now_ts = time.time()
        with self._session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO gen_quota_log (account_id, kind, status, created_ts, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (aid, str(kind or "clip"), str(status or "ok"), now_ts, now),
            )

    # ------------------------------------------------------------------
    # Overnight Studio Queue CRUD
    # ------------------------------------------------------------------

    def list_queue_items(self) -> list[dict[str, Any]]:
        with self._session(write=False) as conn:
            rows = conn.execute(
                "SELECT * FROM studio_queue ORDER BY priority DESC, id ASC"
            ).fetchall()
            film_names = {
                int(r["id"]): str(r["name"])
                for r in conn.execute("SELECT id, name FROM films").fetchall()
            }
            series_names = {
                int(r["id"]): str(r["name"])
                for r in conn.execute("SELECT id, name FROM series").fetchall()
            }
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            ptype = str(d.get("project_type") or "film")
            pid = int(d.get("project_id") or 0)
            d["id"] = int(d["id"])
            d["project_id"] = pid
            d["priority"] = int(d.get("priority") or 0)
            d["project_name"] = (
                series_names.get(pid, f"Phim bộ #{pid}")
                if ptype == "series"
                else film_names.get(pid, f"Phim #{pid}")
            )
            out.append(d)
        return out

    def enqueue_item(
        self,
        project_type: str,
        project_id: int,
        step: str = "all",
        priority: int = 0,
    ) -> dict[str, Any]:
        ptype = "series" if str(project_type).strip().lower() == "series" else "film"
        pid = int(project_id)
        clean_step = str(step or "all").strip() or "all"
        prio = int(priority or 0)
        now = _utc_now()
        with self._session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO studio_queue (
                    project_type, project_id, step, priority, status, error, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'queued', '', ?, ?)
                """,
                (ptype, pid, clean_step, prio, now, now),
            )
            qid = int(cur.lastrowid)
        items = self.list_queue_items()
        for item in items:
            if int(item["id"]) == qid:
                return item
        return {"id": qid, "project_type": ptype, "project_id": pid, "step": clean_step, "priority": prio, "status": "queued", "error": ""}

    def update_queue_item(self, qid: int, **fields: Any) -> dict[str, Any] | None:
        item_id = int(qid)
        with self._session(write=True) as conn:
            row = conn.execute("SELECT * FROM studio_queue WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                return None
            updates: dict[str, Any] = {}
            for key in ("status", "error", "step", "priority"):
                if key in fields and fields[key] is not None:
                    updates[key] = int(fields[key]) if key == "priority" else str(fields[key])
            if updates:
                updates["updated_at"] = _utc_now()
                assigns = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(
                    f"UPDATE studio_queue SET {assigns} WHERE id = ?",
                    list(updates.values()) + [item_id],
                )
        for item in self.list_queue_items():
            if int(item["id"]) == item_id:
                return item
        return None

    def delete_queue_item(self, qid: int) -> None:
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM studio_queue WHERE id = ?", (int(qid),))

    def clear_finished_queue_items(self) -> int:
        with self._session(write=True) as conn:
            cur = conn.execute(
                "DELETE FROM studio_queue WHERE status IN ('completed', 'error', 'cancelled')"
            )
            return int(cur.rowcount or 0)
