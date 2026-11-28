"""Thread-safe SQLite WAL storage layer for Flow Film Studio."""

from __future__ import annotations

from contextlib import contextmanager
import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import functools
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
from typing import Any, Callable, Iterator, TypeVar
import uuid

from . import config as cfg_mod
from .config import (
    DB_PATH,
    DEFAULT_FLOW_SELECTORS,
    DEFAULT_SETTINGS,
    V3_PIPELINE_MODES,
    V3_STAGES,
)
from .migrations import (
    apply_migrations,
    backup_sqlite_db,
    has_pending_migrations,
    verify_schema_integrity,
)
from .state_machine import (
    STAGE_ORDER,
    normalize_stage_name,
    normalize_status,
    validate_transition,
)

_T = TypeVar("_T")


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


def atomic_write_bytes(target_path: Path | str, data: bytes) -> Path:
    """Atomically write bytes via temp file in same directory + fsync + os.replace."""
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def atomic_write_text(
    target_path: Path | str,
    text: str,
    encoding: str = "utf-8",
) -> Path:
    """Atomically write text via temp file in same directory + fsync + os.replace."""
    return atomic_write_bytes(target_path, text.encode(encoding))


def atomic_write_json(target_path: Path | str, payload: Any, *, indent: int = 2) -> Path:
    """Atomically serialize JSON payload via temp file + fsync + os.replace."""
    content = json.dumps(payload, ensure_ascii=False, indent=indent) + "\n"
    return atomic_write_text(target_path, content, encoding="utf-8")


def is_transient_sqlite_lock_error(exc: BaseException) -> bool:
    """Return True if exc is a transient SQLite lock/busy OperationalError."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return ("locked" in msg) or ("busy" in msg)


def run_with_db_lock_retry(
    fn: Callable[[], _T],
    *,
    max_attempts: int = 6,
    base_delay_sec: float = 0.02,
    max_delay_sec: float = 0.5,
    jitter_ratio: float = 0.25,
) -> _T:
    """Execute fn, retrying transient SQLite lock/busy errors with exponential jittered backoff."""
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            if attempt + 1 >= attempts or not is_transient_sqlite_lock_error(exc):
                raise
            delay = min(float(max_delay_sec), float(base_delay_sec) * (2**attempt))
            jitter = random.uniform(0.0, delay * max(0.0, float(jitter_ratio)))
            time.sleep(delay + jitter)
    raise RuntimeError("Unreachable retry loop exit")


def retry_on_db_lock(
    max_attempts: int = 6,
    base_delay_sec: float = 0.02,
    max_delay_sec: float = 0.5,
    jitter_ratio: float = 0.25,
) -> Callable[[Callable[..., _T]], Callable[..., _T]]:
    """Decorator adding transient SQLite lock retry with exponential jittered backoff."""

    def _decorator(fn: Callable[..., _T]) -> Callable[..., _T]:
        @functools.wraps(fn)
        def _wrapper(*args: Any, **kwargs: Any) -> _T:
            return run_with_db_lock_retry(
                lambda: fn(*args, **kwargs),
                max_attempts=max_attempts,
                base_delay_sec=base_delay_sec,
                max_delay_sec=max_delay_sec,
                jitter_ratio=jitter_ratio,
            )

        return _wrapper

    return _decorator


@dataclass(frozen=True)
class _V3TableSpec:
    table: str
    scalar_cols: frozenset[str]
    json_pairs: tuple[tuple[str, str, Any], ...] = ()
    bool_cols: frozenset[str] = frozenset()
    has_extra: bool = False
    has_updated_at: bool = True
    pk: str = "id"


_V3_SPECS: dict[str, _V3TableSpec] = {
    "film_versions": _V3TableSpec(
        table="film_versions",
        scalar_cols=frozenset(
            {
                "film_id",
                "version_num",
                "label",
                "pipeline_mode",
                "script_text",
                "is_active",
                "locked",
                "notes",
            }
        ),
        json_pairs=(
            ("concept_json", "concept", {}),
            ("treatment_json", "treatment", {}),
            ("story_qc_json", "story_qc", {}),
        ),
        bool_cols=frozenset({"is_active", "locked"}),
        has_extra=True,
    ),
    "acts": _V3TableSpec(
        table="acts",
        scalar_cols=frozenset(
            {
                "film_id",
                "version_id",
                "act_num",
                "title",
                "summary",
                "dramatic_goal",
                "turning_point",
                "target_duration_sec",
            }
        ),
        has_extra=True,
    ),
    "sequences": _V3TableSpec(
        table="sequences",
        scalar_cols=frozenset(
            {
                "film_id",
                "act_id",
                "sequence_num",
                "title",
                "summary",
                "pacing_note",
                "target_duration_sec",
            }
        ),
        has_extra=True,
    ),
    "locations": _V3TableSpec(
        table="locations",
        scalar_cols=frozenset(
            {
                "film_id",
                "series_id",
                "location_key",
                "name",
                "description",
                "architecture_style",
                "color_palette",
                "time_of_day_default",
                "version",
                "content_hash",
            }
        ),
        json_pairs=(("lighting_variants_json", "lighting_variants", []),),
        has_extra=True,
    ),
    "scenes": _V3TableSpec(
        table="scenes",
        scalar_cols=frozenset(
            {
                "film_id",
                "act_id",
                "sequence_id",
                "scene_num",
                "title",
                "location_id",
                "location_name",
                "time_of_day",
                "lighting_mood",
                "color_palette",
                "summary",
                "emotional_arc",
                "target_duration_sec",
                "continuity_notes",
                "dirty",
                "dirty_reason",
            }
        ),
        bool_cols=frozenset({"dirty"}),
        has_extra=True,
    ),
    "characters": _V3TableSpec(
        table="characters",
        scalar_cols=frozenset(
            {
                "film_id",
                "series_id",
                "char_key",
                "name",
                "role",
                "archetype",
                "gender",
                "age",
                "physical_appearance",
                "costume_default",
                "hairstyle_default",
                "personality",
                "ghost",
                "lie",
                "want",
                "need",
                "character_arc",
                "identity_locked",
                "version",
                "content_hash",
            }
        ),
        json_pairs=(
            ("relationships_json", "relationships", []),
            ("voice_profile_json", "voice_profile", {}),
        ),
        bool_cols=frozenset({"identity_locked"}),
        has_extra=True,
    ),
    "character_states": _V3TableSpec(
        table="character_states",
        scalar_cols=frozenset(
            {
                "film_id",
                "character_id",
                "scene_id",
                "shot_id",
                "costume",
                "hairstyle",
                "physical_state",
                "emotional_state",
                "continuity_notes",
                "version",
                "dirty",
                "dirty_reason",
            }
        ),
        json_pairs=(("props_carried_json", "props_carried", []),),
        bool_cols=frozenset({"dirty"}),
        has_extra=True,
    ),
    "props": _V3TableSpec(
        table="props",
        scalar_cols=frozenset(
            {
                "film_id",
                "series_id",
                "prop_key",
                "name",
                "description",
                "material_details",
                "owner_character_id",
                "continuity_rules",
                "version",
                "content_hash",
            }
        ),
        has_extra=True,
    ),
    "reference_assets": _V3TableSpec(
        table="reference_assets",
        scalar_cols=frozenset(
            {
                "film_id",
                "series_id",
                "entity_type",
                "entity_id",
                "ref_key",
                "variant_label",
                "file_path",
                "mime_type",
                "content_hash",
                "prompt_text",
                "prompt_version",
                "asset_version",
                "status",
                "approved",
                "dirty",
                "dirty_reason",
            }
        ),
        bool_cols=frozenset({"approved", "dirty"}),
        has_extra=True,
    ),
    "storyboard_assets": _V3TableSpec(
        table="storyboard_assets",
        scalar_cols=frozenset(
            {
                "film_id",
                "scene_id",
                "shot_id",
                "shot_order",
                "shot_description",
                "shot_type",
                "camera_level",
                "camera_angle",
                "lens",
                "camera_movement",
                "composition",
                "subject_position",
                "movement_direction",
                "lighting",
                "color_tone",
                "start_frame_desc",
                "end_frame_desc",
                "start_frame_path",
                "end_frame_path",
                "qc_status",
                "qc_notes",
                "approved",
                "dirty",
                "dirty_reason",
                "version",
            }
        ),
        json_pairs=(
            ("dialogue_timing_json", "dialogue_timing", []),
            ("sound_cues_json", "sound_cues", []),
            ("continuity_reqs_json", "continuity_reqs", {}),
        ),
        bool_cols=frozenset({"approved", "dirty"}),
        has_extra=True,
    ),
    "generation_jobs": _V3TableSpec(
        table="generation_jobs",
        scalar_cols=frozenset(
            {
                "job_uid",
                "idempotency_key",
                "film_id",
                "series_id",
                "shot_id",
                "stage_name",
                "target_type",
                "target_id",
                "provider",
                "model_name",
                "account_id",
                "status",
                "attempt_count",
                "max_attempts",
                "prompt_text",
                "result_path",
                "error_code",
                "error_message",
                "started_at",
                "finished_at",
            }
        ),
        json_pairs=(("settings_json", "settings", {}),),
    ),
    "generation_attempts": _V3TableSpec(
        table="generation_attempts",
        scalar_cols=frozenset(
            {
                "job_id",
                "attempt_num",
                "status",
                "prompt_text",
                "prompt_hash",
                "model_name",
                "account_id",
                "output_path",
                "content_hash",
                "duration_ms",
                "download_verified",
                "error_code",
                "error_message",
                "finished_at",
            }
        ),
        json_pairs=(("metadata_json", "metadata", {}),),
        bool_cols=frozenset({"download_verified"}),
        has_updated_at=False,
    ),
    "qc_reports": _V3TableSpec(
        table="qc_reports",
        scalar_cols=frozenset(
            {
                "film_id",
                "shot_id",
                "attempt_id",
                "stage_name",
                "qc_domain",
                "verdict",
                "technical_passed",
                "score",
                "summary",
                "is_selected",
            }
        ),
        json_pairs=(
            ("checks_json", "checks", {}),
            ("failure_reasons_json", "failure_reasons", []),
            ("unverified_checks_json", "unverified_checks", []),
        ),
        bool_cols=frozenset({"technical_passed", "is_selected"}),
        has_updated_at=False,
    ),
    "approval_records": _V3TableSpec(
        table="approval_records",
        scalar_cols=frozenset(
            {
                "film_id",
                "stage_name",
                "target_type",
                "target_id",
                "decision",
                "actor",
                "reason",
                "source_version",
            }
        ),
        json_pairs=(("metadata_json", "metadata", {}),),
        has_updated_at=False,
    ),
    "render_jobs": _V3TableSpec(
        table="render_jobs",
        scalar_cols=frozenset(
            {
                "render_uid",
                "idempotency_key",
                "film_id",
                "version_id",
                "status",
                "resolution",
                "loudness_platform",
                "loudness_target_lufs",
                "measured_lufs",
                "include_title_card",
                "include_narrative_cards",
                "output_path",
                "subtitle_path",
                "bgm_path",
                "hook_path",
                "error_message",
                "finished_at",
            }
        ),
        json_pairs=(
            ("master_qc_json", "master_qc", {}),
            ("settings_json", "settings", {}),
        ),
        bool_cols=frozenset({"include_title_card", "include_narrative_cards"}),
    ),
    "artifact_manifest": _V3TableSpec(
        table="artifact_manifest",
        pk="unique_id",
        scalar_cols=frozenset(
            {
                "unique_id",
                "project_id",
                "project_type",
                "film_id",
                "artifact_type",
                "source_version",
                "file_path",
                "file_size",
                "mime_type",
                "content_hash",
                "validation_status",
                "dirty",
                "dirty_reason",
                "superseded_by",
            }
        ),
        json_pairs=(
            ("generation_settings_json", "generation_settings", {}),
            ("dependency_refs_json", "dependency_refs", []),
        ),
        bool_cols=frozenset({"dirty"}),
    ),
    "stage_states": _V3TableSpec(
        table="stage_states",
        scalar_cols=frozenset(
            {
                "film_id",
                "stage_name",
                "stage_order",
                "status",
                "technical_status",
                "approval_status",
                "dirty",
                "dirty_reason",
                "blocked_reason",
                "error_message",
                "completed_at",
                "approved_at",
                "approved_by",
            }
        ),
        json_pairs=(("metadata_json", "metadata", {}),),
        bool_cols=frozenset({"dirty"}),
    ),
    "dependency_edges": _V3TableSpec(
        table="dependency_edges",
        scalar_cols=frozenset(
            {
                "film_id",
                "source_type",
                "source_id",
                "target_type",
                "target_id",
                "relation",
            }
        ),
        json_pairs=(("metadata_json", "metadata", {}),),
        has_updated_at=False,
    ),
}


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

_TRAVEL_JSON_PAIRS: tuple[tuple[str, str, Any], ...] = (
    ("bible_json", "bible", {}),
    ("scenes_json", "scenes", []),
    ("settings_json", "settings", {}),
)

_TRAVEL_SCALAR_COLS: frozenset[str] = frozenset(
    {
        "name",
        "slug",
        "status",
        "destination",
    }
)

_SPECIALTY_JSON_PAIRS: tuple[tuple[str, str, Any], ...] = (
    ("script_json", "script", {}),
    ("settings_json", "settings", {}),
)

_SPECIALTY_SCALAR_COLS: frozenset[str] = frozenset(
    {
        "name",
        "genre",
        "status",
    }
)

_PROXY_SCALAR_COLS: frozenset[str] = frozenset(
    {
        "host",
        "port",
        "protocol",
        "username",
        "password",
        "status",
        "latency_ms",
        "fail_count",
        "assigned_account_id",
    }
)

_MEDIA_LIB_SCALAR_COLS: frozenset[str] = frozenset(
    {
        "project_type",
        "project_id",
        "title",
        "media_type",
        "file_path",
        "duration_sec",
        "resolution",
        "file_size_bytes",
        "thumbnail_path",
    }
)


class DB:
    """Thread-safe SQLite database with WAL mode, versioned migrations, and JSON helpers."""

    def __init__(self, path: Path | str = DB_PATH, *, busy_timeout_ms: int = 5000) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._busy_timeout_ms = max(0, int(busy_timeout_ms))
        self._init_schema()

    @property
    def _conn(self) -> sqlite3.Connection:
        """Compatibility property for legacy direct connection access."""
        return self._connect_and_configure()

    def _connect_and_configure(self) -> sqlite3.Connection:
        timeout_sec = 30.0 if self._busy_timeout_ms >= 5000 else max(0.05, self._busy_timeout_ms / 1000.0)
        conn = sqlite3.connect(str(self.path), timeout=timeout_sec)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute(f"PRAGMA busy_timeout={self._busy_timeout_ms};")
            return conn
        except Exception:
            conn.close()
            raise

    @contextmanager
    def _session(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = run_with_db_lock_retry(self._connect_and_configure)
            try:
                yield conn
                if write:
                    conn.commit()
            except Exception:
                if write:
                    conn.rollback()
                raise
            finally:
                conn.close()

    def _run_session(
        self,
        write: bool,
        fn: Callable[[sqlite3.Connection], _T],
    ) -> _T:
        def _once() -> _T:
            with self._session(write=write) as conn:
                return fn(conn)

        return run_with_db_lock_retry(_once)

    def _maybe_backup_before_migration(self) -> None:
        """Take an online safety backup if upgrading an existing populated pre-migration DB."""
        if not self.path.is_file() or self.path.stat().st_size == 0:
            return
        try:
            if not has_pending_migrations(self.path):
                return
            ro_conn = sqlite3.connect(f"file:{self.path.resolve().as_posix()}?mode=ro", uri=True, timeout=5.0)
            try:
                has_films = (
                    ro_conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='films'"
                    ).fetchone()
                    is not None
                )
            finally:
                ro_conn.close()
            if has_films:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                bak_dir = self.path.parent / "pre_migration_backups"
                backup_sqlite_db(
                    self.path,
                    bak_dir / f"{self.path.stem}_pre_v3_{stamp}.db",
                    write_manifest=True,
                )
        except Exception:
            # Never silently swallow if backup actually failed on pending migration?
            # Re-raise only if DB isn't empty/transient; if locked, let retry handle init.
            raise

    def _init_schema(self) -> None:
        with self._lock:
            run_with_db_lock_retry(self._maybe_backup_before_migration)
            def _apply_init(conn: sqlite3.Connection) -> None:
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

                    CREATE TABLE IF NOT EXISTS travel_projects (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        slug TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'idle',
                        destination TEXT NOT NULL DEFAULT '',
                        bible_json TEXT NOT NULL DEFAULT '{}',
                        scenes_json TEXT NOT NULL DEFAULT '[]',
                        settings_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_travel_status
                        ON travel_projects(status, id DESC);

                    CREATE TABLE IF NOT EXISTS specialty_projects (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        genre TEXT NOT NULL DEFAULT 'war',
                        status TEXT NOT NULL DEFAULT 'idle',
                        script_json TEXT NOT NULL DEFAULT '{}',
                        settings_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_specialty_genre
                        ON specialty_projects(genre, id DESC);

                    CREATE TABLE IF NOT EXISTS proxies (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        host TEXT NOT NULL,
                        port INTEGER NOT NULL,
                        protocol TEXT NOT NULL DEFAULT 'http',
                        username TEXT NOT NULL DEFAULT '',
                        password TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'active',
                        latency_ms REAL NOT NULL DEFAULT 0.0,
                        fail_count INTEGER NOT NULL DEFAULT 0,
                        assigned_account_id INTEGER,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_proxies_status
                        ON proxies(status, latency_ms ASC);

                    CREATE TABLE IF NOT EXISTS media_library (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        project_type TEXT NOT NULL DEFAULT 'film',
                        project_id INTEGER NOT NULL DEFAULT 0,
                        title TEXT NOT NULL DEFAULT '',
                        media_type TEXT NOT NULL DEFAULT 'video',
                        file_path TEXT NOT NULL DEFAULT '',
                        duration_sec REAL NOT NULL DEFAULT 0.0,
                        resolution TEXT NOT NULL DEFAULT '',
                        file_size_bytes INTEGER NOT NULL DEFAULT 0,
                        thumbnail_path TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_media_proj
                        ON media_library(project_type, project_id, id DESC);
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
                apply_migrations(conn)

                # Ensure all Muse Studio columns exist on flow_accounts
                cur_schema = conn.cursor()
                existing_flow_cols = {
                    row[1] for row in cur_schema.execute("PRAGMA table_info(flow_accounts)").fetchall()
                }
                needed_flow_cols = [
                    ("email", "TEXT DEFAULT ''"),
                    ("password", "TEXT DEFAULT ''"),
                    ("img_threads", "INTEGER DEFAULT 5"),
                    ("vid_threads", "INTEGER DEFAULT 5"),
                    ("proxy_id", "INTEGER"),
                    ("cookie_status", "TEXT DEFAULT 'unknown'"),
                    ("cookie_count", "INTEGER DEFAULT 0"),
                    ("cookie_checked_at", "REAL"),
                    ("viewer_id", "TEXT"),
                    ("quota_percent", "REAL"),
                    ("quota_reset", "TEXT"),
                    ("quota_text", "TEXT"),
                    ("quota_checked_at", "REAL"),
                    ("quota_exhausted", "INTEGER DEFAULT 0"),
                    ("stats_done", "INTEGER DEFAULT 0"),
                    ("stats_error", "INTEGER DEFAULT 0"),
                    ("profile_path", "TEXT DEFAULT ''"),
                    ("cookies_json", "TEXT DEFAULT '[]'"),
                ]
                for col_name, col_type in needed_flow_cols:
                    if col_name not in existing_flow_cols:
                        cur_schema.execute(f"ALTER TABLE flow_accounts ADD COLUMN {col_name} {col_type}")

            self._run_session(True, _apply_init)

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

    def _hydrate_travel_project(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        return self._hydrate_row(row, _TRAVEL_JSON_PAIRS)

    def _hydrate_specialty_project(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        return self._hydrate_row(row, _SPECIALTY_JSON_PAIRS)

    @staticmethod
    def _hydrate_proxy(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["latency_ms"] = float(d.get("latency_ms") or 0.0)
        d["fail_count"] = int(d.get("fail_count") or 0)
        d["port"] = int(d.get("port") or 8080)
        return d

    @staticmethod
    def _hydrate_media_item(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["duration_sec"] = float(d.get("duration_sec") or 0.0)
        d["file_size_bytes"] = int(d.get("file_size_bytes") or 0)
        d["project_id"] = int(d.get("project_id") or 0)
        return d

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
                if "pipeline_mode" in current:
                    pm = str(current.get("pipeline_mode") or "short_film").strip().lower()
                    current["pipeline_mode"] = pm if pm in V3_PIPELINE_MODES else "short_film"
                if "loudness_platform" in current:
                    lp = str(current.get("loudness_platform") or "youtube").strip().lower()
                    current["loudness_platform"] = lp or "youtube"
                if "loudness_target_lufs" in current:
                    try:
                        lufs = float(current["loudness_target_lufs"])
                        current["loudness_target_lufs"] = max(-36.0, min(-5.0, lufs))
                    except (TypeError, ValueError):
                        current["loudness_target_lufs"] = -16.0
                if "include_title_card" in current:
                    current["include_title_card"] = bool(current["include_title_card"])
                if "include_narrative_cards" in current:
                    current["include_narrative_cards"] = bool(current["include_narrative_cards"])
                if "strict_v3_single_account" in current:
                    current["strict_v3_single_account"] = bool(current["strict_v3_single_account"])

            now = _utc_now()
            def _save_settings(conn: sqlite3.Connection) -> None:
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

            self._run_session(True, _save_settings)
            return current

    # ------------------------------------------------------------------
    # Films CRUD
    # ------------------------------------------------------------------

    @retry_on_db_lock()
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
            self._ensure_film_stage_states_unlocked(conn, film_id, now=now)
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

    @retry_on_db_lock()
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

    @retry_on_db_lock()
    def delete_film(self, film_id: int) -> None:
        fid = int(film_id)
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM shots WHERE film_id = ?", (fid,))
            conn.execute("DELETE FROM films WHERE id = ?", (fid,))

    # ------------------------------------------------------------------
    # Shots CRUD
    # ------------------------------------------------------------------

    @retry_on_db_lock()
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

    @retry_on_db_lock()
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

    @retry_on_db_lock()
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
            c4 = conn.execute(
                "UPDATE travel_projects SET status = 'stopped', updated_at = ? WHERE status = 'running'",
                (now,),
            )
            c5 = conn.execute(
                "UPDATE specialty_projects SET status = 'stopped', updated_at = ? WHERE status = 'running'",
                (now,),
            )
            return int((c1.rowcount or 0) + (c2.rowcount or 0) + (c3.rowcount or 0) + (c4.rowcount or 0) + (c5.rowcount or 0))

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

        # Full Muse Studio UI fields
        email = str(raw.get("email") or "")
        password = str(raw.get("password") or "")
        note = str(raw.get("notes") or raw.get("note") or "")
        img_threads = int(raw.get("img_threads") or 5)
        vid_threads = int(raw.get("vid_threads") or 5)
        proxy_id = raw.get("proxy_id")
        cookie_status = str(raw.get("cookie_status") or "unknown")
        cookie_count = int(raw.get("cookie_count") or 0)
        cookie_checked_at = raw.get("cookie_checked_at")
        quota_percent = raw.get("quota_percent")
        quota_reset = raw.get("quota_reset")
        quota_text = raw.get("quota_text")
        quota_checked_at = raw.get("quota_checked_at")
        quota_exhausted = int(raw.get("quota_exhausted") or 0)
        stats_done = int(raw.get("stats_done") or used)
        stats_error = int(raw.get("stats_error") or 0)
        profile_path = str(raw.get("profile_path") or prof_dir)

        return {
            "id": int(raw["id"]),
            "stt": int(raw.get("stt") or raw["id"]),
            "name": str(raw.get("name") or f"Tài khoản #{raw['id']}"),
            "email": email,
            "password": password,
            "note": note,
            "profile_slug": slug,
            "profile_dir": str(prof_dir),
            "profile_path": profile_path,
            "debug_port": int(raw.get("debug_port") or 9222),
            "proxy_server": str(raw.get("proxy_server") or ""),
            "proxy_id": proxy_id,
            "daily_limit": daily_limit,
            "used_24h": used,
            "remaining_24h": max(0, daily_limit - used),
            "enabled": bool(raw.get("enabled", 1)),
            "offscreen": bool(raw.get("offscreen", 0)),
            "img_threads": img_threads,
            "vid_threads": vid_threads,
            "cookie_status": cookie_status,
            "cookie_count": cookie_count,
            "cookie_checked_at": cookie_checked_at,
            "viewer_id": raw.get("viewer_id"),
            "quota_percent": quota_percent,
            "quota_reset": quota_reset,
            "quota_text": quota_text,
            "quota_checked_at": quota_checked_at,
            "quota_exhausted": quota_exhausted,
            "stats_done": stats_done,
            "stats_error": stats_error,
            "notes": note,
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
        notes = str(src.get("notes") or src.get("note") or "").strip()
        email = str(src.get("email") or "").strip()
        password = str(src.get("password") or "").strip()
        img_threads = int(src.get("img_threads") or 5)
        vid_threads = int(src.get("vid_threads") or 5)
        proxy_id = src.get("proxy_id")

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
                    enabled, offscreen, notes, email, password, img_threads,
                    vid_threads, proxy_id, cookie_status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?, ?)
                """,
                (
                    name, slug, debug_port, proxy_server, daily_limit,
                    enabled, offscreen, notes, email, password, img_threads,
                    vid_threads, proxy_id, now, now
                ),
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
            if "note" in fields and fields["note"] is not None:
                updates["notes"] = str(fields["note"]).strip()
            if "email" in fields and fields["email"] is not None:
                updates["email"] = str(fields["email"]).strip()
            if "password" in fields and fields["password"] is not None:
                updates["password"] = str(fields["password"]).strip()
            if "img_threads" in fields and fields["img_threads"] is not None:
                try:
                    updates["img_threads"] = max(0, min(50, int(fields["img_threads"])))
                except (TypeError, ValueError):
                    pass
            if "vid_threads" in fields and fields["vid_threads"] is not None:
                try:
                    updates["vid_threads"] = max(0, min(50, int(fields["vid_threads"])))
                except (TypeError, ValueError):
                    pass
            if "proxy_id" in fields:
                pid = fields["proxy_id"]
                updates["proxy_id"] = int(pid) if pid not in (None, "") else None
            if "cookie_status" in fields and fields["cookie_status"] is not None:
                updates["cookie_status"] = str(fields["cookie_status"]).strip()
            if "cookie_count" in fields and fields["cookie_count"] is not None:
                updates["cookie_count"] = max(0, int(fields["cookie_count"]))
            if "cookie_checked_at" in fields and fields["cookie_checked_at"] is not None:
                updates["cookie_checked_at"] = float(fields["cookie_checked_at"])
            if "quota_percent" in fields and fields["quota_percent"] is not None:
                updates["quota_percent"] = float(fields["quota_percent"])
            if "quota_reset" in fields:
                updates["quota_reset"] = str(fields["quota_reset"] or "")
            if "quota_text" in fields:
                updates["quota_text"] = str(fields["quota_text"] or "")
            if "quota_checked_at" in fields and fields["quota_checked_at"] is not None:
                updates["quota_checked_at"] = float(fields["quota_checked_at"])
            if "quota_exhausted" in fields and fields["quota_exhausted"] is not None:
                updates["quota_exhausted"] = 1 if bool(fields["quota_exhausted"]) else 0
            if "stats_done" in fields and fields["stats_done"] is not None:
                updates["stats_done"] = max(0, int(fields["stats_done"]))
            if "stats_error" in fields and fields["stats_error"] is not None:
                updates["stats_error"] = max(0, int(fields["stats_error"]))
            if "profile_path" in fields and fields["profile_path"] is not None:
                updates["profile_path"] = str(fields["profile_path"]).strip()
            if "cookies_json" in fields and fields["cookies_json"] is not None:
                updates["cookies_json"] = str(fields["cookies_json"])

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

    @retry_on_db_lock()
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

    @retry_on_db_lock()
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

    @retry_on_db_lock()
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

    # ------------------------------------------------------------------
    # Travel Projects CRUD
    # ------------------------------------------------------------------

    @retry_on_db_lock()
    def create_travel_project(
        self,
        name: str,
        destination: str = "",
        bible: dict[str, Any] | None = None,
        scenes: list[dict[str, Any]] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip() or "Hành trình mới"
        slug = slugify(clean_name, fallback="travel")
        now = _utc_now()
        bible_dict = copy.deepcopy(bible) if isinstance(bible, dict) else {}
        scenes_list = copy.deepcopy(scenes) if isinstance(scenes, list) else []
        settings_dict = copy.deepcopy(settings) if isinstance(settings, dict) else {}
        with self._session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO travel_projects (
                    name, slug, status, destination,
                    bible_json, scenes_json, settings_json,
                    created_at, updated_at
                )
                VALUES (?, ?, 'idle', ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_name,
                    slug,
                    destination.strip(),
                    json_dumps(bible_dict, {}),
                    json_dumps(scenes_list, []),
                    json_dumps(settings_dict, {}),
                    now,
                    now,
                ),
            )
            pid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM travel_projects WHERE id = ?", (pid,)).fetchone()
            project = self._hydrate_travel_project(row)
            assert project is not None
            return project

    def get_travel_project(self, project_id: int) -> dict[str, Any] | None:
        with self._session(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM travel_projects WHERE id = ?", (int(project_id),)
            ).fetchone()
        return self._hydrate_travel_project(row)

    def list_travel_projects(self) -> list[dict[str, Any]]:
        with self._session(write=False) as conn:
            rows = conn.execute(
                "SELECT * FROM travel_projects ORDER BY id DESC"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = self._hydrate_travel_project(r)
            if item is not None:
                out.append(item)
        return out

    @retry_on_db_lock()
    def update_travel_project(self, project_id: int, **fields: Any) -> dict[str, Any]:
        pid = int(project_id)
        with self._session(write=True) as conn:
            raw_row = conn.execute(
                "SELECT * FROM travel_projects WHERE id = ?", (pid,)
            ).fetchone()
            if raw_row is None:
                raise KeyError(f"Travel project {project_id} not found")

            col_updates: dict[str, Any] = {}
            for k, v in fields.items():
                if k in ("id", "created_at", "updated_at"):
                    continue
                if k in ("bible", "bible_json"):
                    col_updates["bible_json"] = json_dumps(v, {})
                elif k in ("scenes", "scenes_json"):
                    col_updates["scenes_json"] = json_dumps(v, [])
                elif k in ("settings", "settings_json"):
                    col_updates["settings_json"] = json_dumps(v, {})
                elif k in _TRAVEL_SCALAR_COLS:
                    col_updates[k] = v

            col_updates["updated_at"] = _utc_now()
            assignments = ", ".join(f"{col} = ?" for col in col_updates)
            params = list(col_updates.values()) + [pid]
            conn.execute(f"UPDATE travel_projects SET {assignments} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM travel_projects WHERE id = ?", (pid,)).fetchone()
            updated = self._hydrate_travel_project(row)
            assert updated is not None
            return updated

    @retry_on_db_lock()
    def delete_travel_project(self, project_id: int) -> None:
        pid = int(project_id)
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM travel_projects WHERE id = ?", (pid,))

    # ------------------------------------------------------------------
    # Specialty Projects CRUD (War / Farm / Affiliate)
    # ------------------------------------------------------------------

    @retry_on_db_lock()
    def create_specialty_project(
        self,
        name: str,
        genre: str = "war",
        script: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip() or f"Dự án {genre}"
        now = _utc_now()
        script_dict = copy.deepcopy(script) if isinstance(script, dict) else {}
        settings_dict = copy.deepcopy(settings) if isinstance(settings, dict) else {}
        with self._session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO specialty_projects (
                    name, genre, status,
                    script_json, settings_json,
                    created_at, updated_at
                )
                VALUES (?, ?, 'idle', ?, ?, ?, ?)
                """,
                (
                    clean_name,
                    genre.strip().lower(),
                    json_dumps(script_dict, {}),
                    json_dumps(settings_dict, {}),
                    now,
                    now,
                ),
            )
            pid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM specialty_projects WHERE id = ?", (pid,)).fetchone()
            project = self._hydrate_specialty_project(row)
            assert project is not None
            return project

    def get_specialty_project(self, project_id: int) -> dict[str, Any] | None:
        with self._session(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM specialty_projects WHERE id = ?", (int(project_id),)
            ).fetchone()
        return self._hydrate_specialty_project(row)

    def list_specialty_projects(self, genre: str | None = None) -> list[dict[str, Any]]:
        with self._session(write=False) as conn:
            if genre:
                rows = conn.execute(
                    "SELECT * FROM specialty_projects WHERE genre = ? ORDER BY id DESC",
                    (str(genre).strip().lower(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM specialty_projects ORDER BY id DESC"
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = self._hydrate_specialty_project(r)
            if item is not None:
                out.append(item)
        return out

    @retry_on_db_lock()
    def update_specialty_project(self, project_id: int, **fields: Any) -> dict[str, Any]:
        pid = int(project_id)
        with self._session(write=True) as conn:
            raw_row = conn.execute(
                "SELECT * FROM specialty_projects WHERE id = ?", (pid,)
            ).fetchone()
            if raw_row is None:
                raise KeyError(f"Specialty project {project_id} not found")

            col_updates: dict[str, Any] = {}
            for k, v in fields.items():
                if k in ("id", "created_at", "updated_at"):
                    continue
                if k in ("script", "script_json"):
                    col_updates["script_json"] = json_dumps(v, {})
                elif k in ("settings", "settings_json"):
                    col_updates["settings_json"] = json_dumps(v, {})
                elif k in _SPECIALTY_SCALAR_COLS:
                    col_updates[k] = v

            col_updates["updated_at"] = _utc_now()
            assignments = ", ".join(f"{col} = ?" for col in col_updates)
            params = list(col_updates.values()) + [pid]
            conn.execute(f"UPDATE specialty_projects SET {assignments} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM specialty_projects WHERE id = ?", (pid,)).fetchone()
            updated = self._hydrate_specialty_project(row)
            assert updated is not None
            return updated

    @retry_on_db_lock()
    def delete_specialty_project(self, project_id: int) -> None:
        pid = int(project_id)
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM specialty_projects WHERE id = ?", (pid,))

    # ------------------------------------------------------------------
    # Proxies CRUD
    # ------------------------------------------------------------------

    @retry_on_db_lock()
    def create_proxy(
        self,
        host: str,
        port: int,
        protocol: str = "http",
        username: str = "",
        password: str = "",
        assigned_account_id: int | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        now = _utc_now()
        status = kwargs.get("status", "active")
        with self._session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO proxies (
                    host, port, protocol, username, password,
                    status, latency_ms, fail_count, assigned_account_id,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0.0, 0, ?, ?, ?)
                """,
                (
                    str(host).strip(),
                    int(port),
                    str(protocol).strip().lower() or "http",
                    str(username or "").strip(),
                    str(password or "").strip(),
                    status,
                    int(assigned_account_id) if assigned_account_id is not None else None,
                    now,
                    now,
                ),
            )
            proxy_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM proxies WHERE id = ?", (proxy_id,)).fetchone()
            proxy = self._hydrate_proxy(row)
            assert proxy is not None
            return proxy

    def get_proxy(self, proxy_id: int) -> dict[str, Any] | None:
        with self._session(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM proxies WHERE id = ?", (int(proxy_id),)
            ).fetchone()
        return self._hydrate_proxy(row)

    def list_proxies(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._session(write=False) as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM proxies WHERE status = ? ORDER BY id DESC",
                    (str(status).strip(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM proxies ORDER BY id DESC"
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            p = self._hydrate_proxy(r)
            if p is not None:
                out.append(p)
        return out

    @retry_on_db_lock()
    def update_proxy(self, proxy_id: int, **fields: Any) -> dict[str, Any]:
        pid = int(proxy_id)
        with self._session(write=True) as conn:
            raw_row = conn.execute(
                "SELECT * FROM proxies WHERE id = ?", (pid,)
            ).fetchone()
            if raw_row is None:
                raise KeyError(f"Proxy {proxy_id} not found")

            col_updates: dict[str, Any] = {}
            for k, v in fields.items():
                if k in ("id", "created_at", "updated_at"):
                    continue
                if k in _PROXY_SCALAR_COLS:
                    if k == "port":
                        col_updates[k] = int(v)
                    elif k == "latency_ms":
                        col_updates[k] = float(v)
                    elif k == "fail_count":
                        col_updates[k] = int(v)
                    elif k == "assigned_account_id":
                        col_updates[k] = int(v) if v is not None else None
                    else:
                        col_updates[k] = v

            col_updates["updated_at"] = _utc_now()
            assignments = ", ".join(f"{col} = ?" for col in col_updates)
            params = list(col_updates.values()) + [pid]
            conn.execute(f"UPDATE proxies SET {assignments} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM proxies WHERE id = ?", (pid,)).fetchone()
            updated = self._hydrate_proxy(row)
            assert updated is not None
            return updated

    @retry_on_db_lock()
    def delete_proxy(self, proxy_id: int) -> None:
        pid = int(proxy_id)
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM proxies WHERE id = ?", (pid,))

    @retry_on_db_lock()
    def log_proxy_result(self, proxy_id: int, success: bool, latency_ms: float = 0.0) -> dict[str, Any]:
        pid = int(proxy_id)
        now = _utc_now()
        with self._session(write=True) as conn:
            raw_row = conn.execute(
                "SELECT * FROM proxies WHERE id = ?", (pid,)
            ).fetchone()
            if raw_row is None:
                raise KeyError(f"Proxy {proxy_id} not found")

            fail_count = int(raw_row["fail_count"] or 0)
            if success:
                fail_count = 0
                status = "active"
            else:
                fail_count += 1
                status = "error" if fail_count >= 3 else str(raw_row["status"] or "active")

            conn.execute(
                """
                UPDATE proxies
                SET latency_ms = ?, fail_count = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (float(latency_ms), fail_count, status, now, pid),
            )
            row = conn.execute("SELECT * FROM proxies WHERE id = ?", (pid,)).fetchone()
            updated = self._hydrate_proxy(row)
            assert updated is not None
            return updated

    # ------------------------------------------------------------------
    # Media Library CRUD
    # ------------------------------------------------------------------

    @retry_on_db_lock()
    def index_media_item(
        self,
        project_type: str,
        project_id: int,
        title: str,
        media_type: str,
        file_path: str,
        duration_sec: float = 0.0,
        resolution: str = "",
        file_size_bytes: int = 0,
        thumbnail_path: str = "",
    ) -> dict[str, Any]:
        now = _utc_now()
        resolved_path = str(file_path or "").strip()
        sz = int(file_size_bytes or 0)
        if sz <= 0 and resolved_path and Path(resolved_path).is_file():
            try:
                sz = Path(resolved_path).stat().st_size
            except OSError:
                sz = 0

        with self._session(write=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO media_library (
                    project_type, project_id, title, media_type,
                    file_path, duration_sec, resolution, file_size_bytes,
                    thumbnail_path, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(project_type or "film").strip(),
                    int(project_id or 0),
                    str(title or (Path(resolved_path).name if resolved_path else "Untitled")).strip(),
                    str(media_type or "video").strip().lower(),
                    resolved_path,
                    float(duration_sec or 0.0),
                    str(resolution or "").strip(),
                    sz,
                    str(thumbnail_path or "").strip(),
                    now,
                ),
            )
            item_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM media_library WHERE id = ?", (item_id,)).fetchone()
            item = self._hydrate_media_item(row)
            assert item is not None
            return item

    def get_media_item(self, item_id: int) -> dict[str, Any] | None:
        with self._session(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM media_library WHERE id = ?", (int(item_id),)
            ).fetchone()
        return self._hydrate_media_item(row)

    def list_media_library(
        self,
        project_type: str | None = None,
        project_id: int | None = None,
        media_type: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_type is not None:
            clauses.append("project_type = ?")
            params.append(str(project_type).strip())
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(int(project_id))
        if media_type is not None:
            clauses.append("media_type = ?")
            params.append(str(media_type).strip().lower())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"SELECT * FROM media_library {where_sql} ORDER BY id DESC"

        with self._session(write=False) as conn:
            rows = conn.execute(query, params).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = self._hydrate_media_item(r)
            if item is not None:
                out.append(item)
        return out

    @retry_on_db_lock()
    def delete_media_item(self, item_id: int) -> None:
        iid = int(item_id)
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM media_library WHERE id = ?", (iid,))

    # ------------------------------------------------------------------
    # Safe Online SQLite Backup, Restore & Integrity Verification
    # ------------------------------------------------------------------

    def backup_to(self, dest_path: Path | str, *, write_manifest: bool = True) -> dict[str, Any]:
        """Create a verified online SQLite backup via sqlite3.Connection.backup()."""
        with self._lock:
            return backup_sqlite_db(self.path, dest_path, write_manifest=write_manifest)

    def restore_from(
        self,
        backup_path: Path | str,
        *,
        migrate: bool = False,
        create_safety_backup: bool = True,
    ) -> dict[str, Any]:
        """Restore this database from a verified SQLite backup via online backup API."""
        bak = Path(backup_path)
        if not bak.is_file():
            raise FileNotFoundError(f"Backup file does not exist: {bak}")

        with self._lock:
            bak_chk = sqlite3.connect(f"file:{bak.resolve().as_posix()}?mode=ro", uri=True, timeout=30.0)
            try:
                ic = str(bak_chk.execute("PRAGMA integrity_check;").fetchone()[0])
                if ic != "ok":
                    raise ValueError(f"Backup integrity check failed: {ic}")
            finally:
                bak_chk.close()

            safety_info: dict[str, Any] | None = None
            if create_safety_backup and self.path.is_file() and self.path.stat().st_size > 0:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                safety_dir = self.path.parent / "pre_restore_backups"
                safety_info = backup_sqlite_db(
                    self.path,
                    safety_dir / f"{self.path.stem}_pre_restore_{stamp}.db",
                    write_manifest=True,
                )

            src = sqlite3.connect(f"file:{bak.resolve().as_posix()}?mode=ro", uri=True, timeout=30.0)
            dst = sqlite3.connect(str(self.path), timeout=30.0)
            try:
                with dst:
                    src.backup(dst, pages=100, sleep=0.05)
                dst.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            finally:
                dst.close()
                src.close()

            if migrate:
                self._init_schema()

            integrity = verify_schema_integrity(self.path)
            return {
                "ok": bool(integrity["ok"]),
                "restored_from": str(bak.resolve()),
                "safety_backup": safety_info,
                "integrity": integrity,
            }

    def verify_integrity(self) -> dict[str, Any]:
        """Verify SQLite integrity, foreign keys, and V3 schema tables."""
        with self._lock:
            return verify_schema_integrity(self.path)

    # ------------------------------------------------------------------
    # Generic V3 Table Hydration & Persistence Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _hydrate_v3_row(row: sqlite3.Row | None, spec: _V3TableSpec) -> dict[str, Any] | None:
        if row is None:
            return None
        raw = dict(row)
        out: dict[str, Any] = {}
        if spec.has_extra:
            extra = json_loads(raw.pop("extra_json", "{}"), {})
            if isinstance(extra, dict):
                out.update(extra)
        out.update(raw)
        for bcol in spec.bool_cols:
            if bcol in out:
                out[bcol] = bool(out[bcol])
        for col_name, short_name, default_val in spec.json_pairs:
            parsed = json_loads(raw.get(col_name, ""), default_val)
            out[short_name] = parsed
            out[col_name] = json_dumps(parsed, default_val)
        return out

    @staticmethod
    def _split_v3_fields(
        fields: dict[str, Any],
        spec: _V3TableSpec,
        *,
        existing_extra: dict[str, Any] | None = None,
        allow_pk_write: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        col_values: dict[str, Any] = {}
        extra = dict(existing_extra or {})
        short_to_col = {short: (col, default) for col, short, default in spec.json_pairs}
        col_to_default = {col: default for col, _, default in spec.json_pairs}
        skip_keys = {"created_at", "updated_at", "extra_json"}
        if not allow_pk_write:
            skip_keys.add(spec.pk)

        for key, val in (fields or {}).items():
            if key in skip_keys:
                continue
            if key in short_to_col:
                col_name, default_val = short_to_col[key]
                col_values[col_name] = json_dumps(val, default_val)
            elif key in col_to_default:
                col_values[key] = json_dumps(val, col_to_default[key])
            elif key in spec.scalar_cols or (allow_pk_write and key == spec.pk):
                if key in spec.bool_cols:
                    col_values[key] = 1 if val else 0
                else:
                    col_values[key] = val
            elif spec.has_extra:
                extra[key] = val

        return col_values, extra

    def _v3_insert_unlocked(
        self,
        conn: sqlite3.Connection,
        table_key: str,
        fields: dict[str, Any],
        *,
        defaults: dict[str, Any] | None = None,
        allow_pk_write: bool = False,
    ) -> dict[str, Any]:
        spec = _V3_SPECS[table_key]
        merged: dict[str, Any] = dict(defaults or {})
        merged.update(fields or {})
        now = _utc_now()
        col_values, extra = self._split_v3_fields(
            merged, spec, existing_extra={}, allow_pk_write=allow_pk_write
        )
        for col_name, _, default_val in spec.json_pairs:
            col_values.setdefault(col_name, json_dumps(default_val, default_val))
        if spec.has_extra:
            col_values["extra_json"] = json_dumps(extra, {})
        col_values["created_at"] = str(merged.get("created_at") or now)
        if spec.has_updated_at:
            col_values["updated_at"] = str(merged.get("updated_at") or now)

        cols_sql = ", ".join(col_values.keys())
        placeholders = ", ".join("?" for _ in col_values)
        cur = conn.execute(
            f"INSERT INTO {spec.table} ({cols_sql}) VALUES ({placeholders})",
            list(col_values.values()),
        )
        pk_val = col_values.get(spec.pk) if allow_pk_write and spec.pk in col_values else int(cur.lastrowid)
        row = conn.execute(f"SELECT * FROM {spec.table} WHERE {spec.pk} = ?", (pk_val,)).fetchone()
        hydrated = self._hydrate_v3_row(row, spec)
        assert hydrated is not None
        return hydrated

    def _v3_get_unlocked(
        self,
        conn: sqlite3.Connection,
        table_key: str,
        pk_val: Any,
    ) -> dict[str, Any] | None:
        spec = _V3_SPECS[table_key]
        row = conn.execute(f"SELECT * FROM {spec.table} WHERE {spec.pk} = ?", (pk_val,)).fetchone()
        return self._hydrate_v3_row(row, spec)

    def _v3_list_unlocked(
        self,
        conn: sqlite3.Connection,
        table_key: str,
        *,
        filters: dict[str, Any] | None = None,
        order_by: str = "id ASC",
    ) -> list[dict[str, Any]]:
        spec = _V3_SPECS[table_key]
        clauses: list[str] = []
        params: list[Any] = []
        for col, val in (filters or {}).items():
            if val is None:
                continue
            clauses.append(f"{col} = ?")
            params.append(1 if (col in spec.bool_cols and isinstance(val, bool)) else val)
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM {spec.table}{where_sql} ORDER BY {order_by}",
            params,
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = self._hydrate_v3_row(r, spec)
            if item is not None:
                out.append(item)
        return out

    def _v3_update_unlocked(
        self,
        conn: sqlite3.Connection,
        table_key: str,
        pk_val: Any,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        spec = _V3_SPECS[table_key]
        raw_row = conn.execute(f"SELECT * FROM {spec.table} WHERE {spec.pk} = ?", (pk_val,)).fetchone()
        if raw_row is None:
            raise KeyError(f"{spec.table} record {pk_val!r} not found")
        existing_extra = json_loads(raw_row["extra_json"], {}) if spec.has_extra else {}
        col_updates, new_extra = self._split_v3_fields(
            fields, spec, existing_extra=existing_extra, allow_pk_write=False
        )
        if spec.has_extra:
            col_updates["extra_json"] = json_dumps(new_extra, {})
        if spec.has_updated_at:
            col_updates["updated_at"] = _utc_now()
        if col_updates:
            assigns = ", ".join(f"{col} = ?" for col in col_updates)
            conn.execute(
                f"UPDATE {spec.table} SET {assigns} WHERE {spec.pk} = ?",
                list(col_updates.values()) + [pk_val],
            )
        row = conn.execute(f"SELECT * FROM {spec.table} WHERE {spec.pk} = ?", (pk_val,)).fetchone()
        updated = self._hydrate_v3_row(row, spec)
        assert updated is not None
        return updated

    def _v3_delete_unlocked(self, conn: sqlite3.Connection, table_key: str, pk_val: Any) -> None:
        spec = _V3_SPECS[table_key]
        conn.execute(f"DELETE FROM {spec.table} WHERE {spec.pk} = ?", (pk_val,))

    def _v3_insert(self, table_key: str, fields: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return self._run_session(True, lambda c: self._v3_insert_unlocked(c, table_key, fields, **kwargs))

    def _v3_get(self, table_key: str, pk_val: Any) -> dict[str, Any] | None:
        return self._run_session(False, lambda c: self._v3_get_unlocked(c, table_key, pk_val))

    def _v3_list(
        self,
        table_key: str,
        *,
        filters: dict[str, Any] | None = None,
        order_by: str = "id ASC",
    ) -> list[dict[str, Any]]:
        return self._run_session(
            False,
            lambda c: self._v3_list_unlocked(c, table_key, filters=filters, order_by=order_by),
        )

    def _v3_update(self, table_key: str, pk_val: Any, fields: dict[str, Any]) -> dict[str, Any]:
        return self._run_session(True, lambda c: self._v3_update_unlocked(c, table_key, pk_val, fields))

    def _v3_delete(self, table_key: str, pk_val: Any) -> None:
        self._run_session(True, lambda c: self._v3_delete_unlocked(c, table_key, pk_val))

    # ------------------------------------------------------------------
    # 1. Stage States (10 canonical V3 stages)
    # ------------------------------------------------------------------

    def _ensure_film_stage_states_unlocked(
        self,
        conn: sqlite3.Connection,
        film_id: int,
        *,
        now: str | None = None,
    ) -> list[dict[str, Any]]:
        fid = int(film_id)
        ts = now or _utc_now()
        for st_name in V3_STAGES:
            conn.execute(
                """
                INSERT OR IGNORE INTO stage_states (
                    film_id, stage_name, stage_order, status, technical_status,
                    approval_status, dirty, dirty_reason, blocked_reason, error_message,
                    completed_at, approved_at, approved_by, metadata_json, created_at, updated_at
                )
                VALUES (?, ?, ?, 'NOT_STARTED', 'NOT_STARTED', 'PENDING', 0, '', '', '', '', '', '', '{}', ?, ?)
                """,
                (fid, st_name, STAGE_ORDER[st_name], ts, ts),
            )
        return self._v3_list_unlocked(
            conn, "stage_states", filters={"film_id": fid}, order_by="stage_order ASC, id ASC"
        )

    def ensure_film_stage_states(self, film_id: int) -> list[dict[str, Any]]:
        """Seed missing canonical 10-stage state rows for film_id and return ordered list."""
        return self._run_session(True, lambda c: self._ensure_film_stage_states_unlocked(c, film_id))

    def list_stage_states(self, film_id: int, *, auto_init: bool = False) -> list[dict[str, Any]]:
        fid = int(film_id)
        if auto_init:
            return self.ensure_film_stage_states(fid)
        return self._v3_list(
            "stage_states", filters={"film_id": fid}, order_by="stage_order ASC, id ASC"
        )

    def get_stage_state(self, film_id: int, stage_name: str) -> dict[str, Any] | None:
        fid = int(film_id)
        st = normalize_stage_name(stage_name)

        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute(
                "SELECT * FROM stage_states WHERE film_id = ? AND stage_name = ?",
                (fid, st),
            ).fetchone()
            return self._hydrate_v3_row(row, _V3_SPECS["stage_states"])

        return self._run_session(False, _op)

    def upsert_stage_state(self, film_id: int, stage_name: str, **fields: Any) -> dict[str, Any]:
        fid = int(film_id)
        st = normalize_stage_name(stage_name)
        if "status" in fields and fields["status"] is not None:
            fields["status"] = normalize_status(str(fields["status"]))

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            self._ensure_film_stage_states_unlocked(conn, fid)
            row = conn.execute(
                "SELECT * FROM stage_states WHERE film_id = ? AND stage_name = ?",
                (fid, st),
            ).fetchone()
            assert row is not None
            return self._v3_update_unlocked(conn, "stage_states", int(row["id"]), fields)

        return self._run_session(True, _op)

    def transition_stage_state(
        self,
        film_id: int,
        stage_name: str,
        target_status: str,
        *,
        actor: str = "human",
        reason: str = "",
        allow_override: bool = False,
        blocked_reason: str = "",
        error_message: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate and apply a V3 stage state transition, recording approval audit if APPROVED."""
        fid = int(film_id)
        st = normalize_stage_name(stage_name)

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            self._ensure_film_stage_states_unlocked(conn, fid)
            row = conn.execute(
                "SELECT * FROM stage_states WHERE film_id = ? AND stage_name = ?",
                (fid, st),
            ).fetchone()
            assert row is not None
            cur_status = str(row["status"])
            dst = validate_transition(
                cur_status,
                target_status,
                allow_override=allow_override,
                actor=actor,
                reason=reason,
            )
            now = _utc_now()
            updates: dict[str, Any] = {
                "status": dst,
                "blocked_reason": blocked_reason if dst == "BLOCKED" else "",
                "error_message": error_message if dst == "FAILED" else "",
            }
            if metadata is not None:
                merged_meta = json_loads(row["metadata_json"], {})
                merged_meta.update(metadata)
                updates["metadata"] = merged_meta

            if dst == "COMPLETED":
                updates["technical_status"] = "COMPLETED"
                updates["completed_at"] = now
                updates["dirty"] = False
                updates["dirty_reason"] = ""
            elif dst == "FAILED":
                updates["technical_status"] = "FAILED"
            elif dst == "IN_PROGRESS":
                updates["technical_status"] = "IN_PROGRESS"
            elif dst == "NOT_STARTED":
                updates["technical_status"] = "NOT_STARTED"
                updates["approval_status"] = "PENDING"
                updates["completed_at"] = ""
                updates["approved_at"] = ""
                updates["approved_by"] = ""
                updates["dirty"] = False
                updates["dirty_reason"] = ""
            elif dst == "NEEDS_REVIEW":
                if str(row["technical_status"]) == "NOT_STARTED":
                    updates["technical_status"] = "COMPLETED"
                    updates["completed_at"] = now
                updates["approval_status"] = "NEEDS_REVIEW"
            elif dst == "APPROVED":
                updates["approval_status"] = "APPROVED"
                updates["approved_at"] = now
                updates["approved_by"] = actor
                updates["dirty"] = False
                updates["dirty_reason"] = ""
                if not str(row["completed_at"]):
                    updates["completed_at"] = now
                    updates["technical_status"] = "COMPLETED"
                decision = "EXCEPTION_OVERRIDE" if cur_status == "FAILED" else "APPROVED"
                self._v3_insert_unlocked(
                    conn,
                    "approval_records",
                    {
                        "film_id": fid,
                        "stage_name": st,
                        "target_type": "stage",
                        "target_id": int(row["id"]),
                        "decision": decision,
                        "actor": actor,
                        "reason": reason,
                        "metadata": metadata or {},
                    },
                )

            return self._v3_update_unlocked(conn, "stage_states", int(row["id"]), updates)

        return self._run_session(True, _op)

    # ------------------------------------------------------------------
    # 2. Film Versions
    # ------------------------------------------------------------------

    def create_film_version(self, film_id: int, **fields: Any) -> dict[str, Any]:
        fid = int(film_id)

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            if "version_num" not in fields or fields["version_num"] is None:
                max_row = conn.execute(
                    "SELECT COALESCE(MAX(version_num), 0) AS m FROM film_versions WHERE film_id = ?",
                    (fid,),
                ).fetchone()
                vnum = (int(max_row["m"]) if max_row else 0) + 1
            else:
                vnum = int(fields["version_num"])
            is_active = bool(fields.get("is_active", True))
            if is_active:
                conn.execute("UPDATE film_versions SET is_active = 0 WHERE film_id = ?", (fid,))
            payload = dict(fields)
            payload["film_id"] = fid
            payload["version_num"] = vnum
            payload.setdefault("label", f"v{vnum}")
            payload["is_active"] = is_active
            return self._v3_insert_unlocked(conn, "film_versions", payload)

        return self._run_session(True, _op)

    def get_film_version(self, version_id: int) -> dict[str, Any] | None:
        return self._v3_get("film_versions", int(version_id))

    def get_active_film_version(self, film_id: int) -> dict[str, Any] | None:
        fid = int(film_id)

        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute(
                "SELECT * FROM film_versions WHERE film_id = ? ORDER BY is_active DESC, version_num DESC LIMIT 1",
                (fid,),
            ).fetchone()
            return self._hydrate_v3_row(row, _V3_SPECS["film_versions"])

        return self._run_session(False, _op)

    def list_film_versions(self, film_id: int) -> list[dict[str, Any]]:
        return self._v3_list(
            "film_versions", filters={"film_id": int(film_id)}, order_by="version_num ASC, id ASC"
        )

    def update_film_version(self, version_id: int, **fields: Any) -> dict[str, Any]:
        vid = int(version_id)

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            if fields.get("is_active"):
                existing = self._v3_get_unlocked(conn, "film_versions", vid)
                if existing is None:
                    raise KeyError(f"film_versions record {vid} not found")
                conn.execute(
                    "UPDATE film_versions SET is_active = 0 WHERE film_id = ?",
                    (int(existing["film_id"]),),
                )
            return self._v3_update_unlocked(conn, "film_versions", vid, fields)

        return self._run_session(True, _op)

    # ------------------------------------------------------------------
    # 3. Acts, 4. Sequences, 5. Scenes
    # ------------------------------------------------------------------

    def create_act(self, film_id: int, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        payload["film_id"] = int(film_id)
        return self._v3_insert("acts", payload)

    def get_act(self, act_id: int) -> dict[str, Any] | None:
        return self._v3_get("acts", int(act_id))

    def list_acts(self, film_id: int) -> list[dict[str, Any]]:
        return self._v3_list("acts", filters={"film_id": int(film_id)}, order_by="act_num ASC, id ASC")

    def update_act(self, act_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("acts", int(act_id), fields)

    def delete_act(self, act_id: int) -> None:
        self._v3_delete("acts", int(act_id))

    def create_sequence(self, film_id: int, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        payload["film_id"] = int(film_id)
        return self._v3_insert("sequences", payload)

    def get_sequence(self, sequence_id: int) -> dict[str, Any] | None:
        return self._v3_get("sequences", int(sequence_id))

    def list_sequences(self, film_id: int, act_id: int | None = None) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {"film_id": int(film_id)}
        if act_id is not None:
            filters["act_id"] = int(act_id)
        return self._v3_list("sequences", filters=filters, order_by="sequence_num ASC, id ASC")

    def update_sequence(self, sequence_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("sequences", int(sequence_id), fields)

    def delete_sequence(self, sequence_id: int) -> None:
        self._v3_delete("sequences", int(sequence_id))

    def create_scene(self, film_id: int, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        payload["film_id"] = int(film_id)
        return self._v3_insert("scenes", payload)

    def upsert_scene(self, film_id: int, scene_num: int, **fields: Any) -> dict[str, Any]:
        fid = int(film_id)
        snum = int(scene_num)

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            row = conn.execute(
                "SELECT id FROM scenes WHERE film_id = ? AND scene_num = ?",
                (fid, snum),
            ).fetchone()
            payload = dict(fields)
            payload["film_id"] = fid
            payload["scene_num"] = snum
            if row is not None:
                return self._v3_update_unlocked(conn, "scenes", int(row["id"]), payload)
            return self._v3_insert_unlocked(conn, "scenes", payload)

        return self._run_session(True, _op)

    def get_scene(self, scene_id: int) -> dict[str, Any] | None:
        return self._v3_get("scenes", int(scene_id))

    def list_scenes(self, film_id: int) -> list[dict[str, Any]]:
        return self._v3_list("scenes", filters={"film_id": int(film_id)}, order_by="scene_num ASC, id ASC")

    def update_scene(self, scene_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("scenes", int(scene_id), fields)

    def delete_scene(self, scene_id: int) -> None:
        self._v3_delete("scenes", int(scene_id))

    # ------------------------------------------------------------------
    # 6. Characters, 7. Character States, 8. Locations, 9. Props
    # ------------------------------------------------------------------

    def create_character(
        self,
        name: str,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        payload = dict(fields)
        payload["name"] = str(name).strip() or "Character"
        if film_id is not None:
            payload["film_id"] = int(film_id)
        if series_id is not None:
            payload["series_id"] = int(series_id)
        payload.setdefault("char_key", slugify(payload["name"], fallback="char"))
        return self._v3_insert("characters", payload)

    def get_character(self, character_id: int) -> dict[str, Any] | None:
        return self._v3_get("characters", int(character_id))

    def list_characters(
        self,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {}
        if film_id is not None:
            filters["film_id"] = int(film_id)
        if series_id is not None:
            filters["series_id"] = int(series_id)
        return self._v3_list("characters", filters=filters, order_by="id ASC")

    def update_character(self, character_id: int, **fields: Any) -> dict[str, Any]:
        cid = int(character_id)

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            existing = self._v3_get_unlocked(conn, "characters", cid)
            if existing is None:
                raise KeyError(f"characters record {cid} not found")
            payload = dict(fields)
            identity_keys = {
                "name",
                "physical_appearance",
                "costume_default",
                "hairstyle_default",
                "voice_profile",
                "voice_profile_json",
            }
            if "version" not in payload and any(k in payload for k in identity_keys):
                payload["version"] = int(existing.get("version") or 1) + 1
            return self._v3_update_unlocked(conn, "characters", cid, payload)

        return self._run_session(True, _op)

    def delete_character(self, character_id: int) -> None:
        self._v3_delete("characters", int(character_id))

    def create_character_state(self, film_id: int, character_id: int, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        payload["film_id"] = int(film_id)
        payload["character_id"] = int(character_id)
        return self._v3_insert("character_states", payload)

    def get_character_state(self, state_id: int) -> dict[str, Any] | None:
        return self._v3_get("character_states", int(state_id))

    def list_character_states(
        self,
        film_id: int,
        *,
        character_id: int | None = None,
        scene_id: int | None = None,
        shot_id: int | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {"film_id": int(film_id)}
        if character_id is not None:
            filters["character_id"] = int(character_id)
        if scene_id is not None:
            filters["scene_id"] = int(scene_id)
        if shot_id is not None:
            filters["shot_id"] = int(shot_id)
        return self._v3_list("character_states", filters=filters, order_by="id ASC")

    def update_character_state(self, state_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("character_states", int(state_id), fields)

    def delete_character_state(self, state_id: int) -> None:
        self._v3_delete("character_states", int(state_id))

    def create_location(
        self,
        name: str,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        payload = dict(fields)
        payload["name"] = str(name).strip() or "Location"
        if film_id is not None:
            payload["film_id"] = int(film_id)
        if series_id is not None:
            payload["series_id"] = int(series_id)
        payload.setdefault("location_key", slugify(payload["name"], fallback="loc"))
        return self._v3_insert("locations", payload)

    def get_location(self, location_id: int) -> dict[str, Any] | None:
        return self._v3_get("locations", int(location_id))

    def list_locations(
        self,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {}
        if film_id is not None:
            filters["film_id"] = int(film_id)
        if series_id is not None:
            filters["series_id"] = int(series_id)
        return self._v3_list("locations", filters=filters, order_by="id ASC")

    def update_location(self, location_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("locations", int(location_id), fields)

    def delete_location(self, location_id: int) -> None:
        self._v3_delete("locations", int(location_id))

    def create_prop(
        self,
        name: str,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        payload = dict(fields)
        payload["name"] = str(name).strip() or "Prop"
        if film_id is not None:
            payload["film_id"] = int(film_id)
        if series_id is not None:
            payload["series_id"] = int(series_id)
        payload.setdefault("prop_key", slugify(payload["name"], fallback="prop"))
        return self._v3_insert("props", payload)

    def get_prop(self, prop_id: int) -> dict[str, Any] | None:
        return self._v3_get("props", int(prop_id))

    def list_props(
        self,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {}
        if film_id is not None:
            filters["film_id"] = int(film_id)
        if series_id is not None:
            filters["series_id"] = int(series_id)
        return self._v3_list("props", filters=filters, order_by="id ASC")

    def update_prop(self, prop_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("props", int(prop_id), fields)

    def delete_prop(self, prop_id: int) -> None:
        self._v3_delete("props", int(prop_id))

    # ------------------------------------------------------------------
    # 10. Reference Assets & 11. Storyboard Assets
    # ------------------------------------------------------------------

    def create_reference_asset(self, entity_type: str, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        payload["entity_type"] = str(entity_type).strip() or "character"
        return self._v3_insert("reference_assets", payload)

    def get_reference_asset(self, ref_id: int) -> dict[str, Any] | None:
        return self._v3_get("reference_assets", int(ref_id))

    def list_reference_assets(
        self,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
        entity_type: str | None = None,
        entity_id: int | None = None,
        dirty_only: bool = False,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {}
        if film_id is not None:
            filters["film_id"] = int(film_id)
        if series_id is not None:
            filters["series_id"] = int(series_id)
        if entity_type is not None:
            filters["entity_type"] = str(entity_type)
        if entity_id is not None:
            filters["entity_id"] = int(entity_id)
        if dirty_only:
            filters["dirty"] = 1
        return self._v3_list("reference_assets", filters=filters, order_by="id ASC")

    def update_reference_asset(self, ref_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("reference_assets", int(ref_id), fields)

    def delete_reference_asset(self, ref_id: int) -> None:
        self._v3_delete("reference_assets", int(ref_id))

    def create_storyboard_asset(self, film_id: int, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        payload["film_id"] = int(film_id)
        return self._v3_insert("storyboard_assets", payload)

    def get_storyboard_asset(self, sb_id: int) -> dict[str, Any] | None:
        return self._v3_get("storyboard_assets", int(sb_id))

    def list_storyboard_assets(
        self,
        film_id: int,
        *,
        scene_id: int | None = None,
        shot_id: int | None = None,
        dirty_only: bool = False,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {"film_id": int(film_id)}
        if scene_id is not None:
            filters["scene_id"] = int(scene_id)
        if shot_id is not None:
            filters["shot_id"] = int(shot_id)
        if dirty_only:
            filters["dirty"] = 1
        return self._v3_list("storyboard_assets", filters=filters, order_by="shot_order ASC, id ASC")

    def update_storyboard_asset(self, sb_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("storyboard_assets", int(sb_id), fields)

    def delete_storyboard_asset(self, sb_id: int) -> None:
        self._v3_delete("storyboard_assets", int(sb_id))

    # ------------------------------------------------------------------
    # 12. Generation Jobs & 13. Generation Attempts
    # ------------------------------------------------------------------

    def create_generation_job(self, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        idem = str(payload.get("idempotency_key") or "").strip()

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            if idem:
                existing = conn.execute(
                    "SELECT * FROM generation_jobs WHERE idempotency_key = ?",
                    (idem,),
                ).fetchone()
                if existing is not None:
                    res = self._hydrate_v3_row(existing, _V3_SPECS["generation_jobs"])
                    assert res is not None
                    return res
            else:
                payload.pop("idempotency_key", None)
            payload.setdefault("job_uid", f"job_{uuid.uuid4().hex[:16]}")
            return self._v3_insert_unlocked(conn, "generation_jobs", payload)

        return self._run_session(True, _op)

    def get_generation_job(self, job_id: int) -> dict[str, Any] | None:
        return self._v3_get("generation_jobs", int(job_id))

    def get_generation_job_by_key(self, idempotency_key: str) -> dict[str, Any] | None:
        def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute(
                "SELECT * FROM generation_jobs WHERE idempotency_key = ?",
                (str(idempotency_key),),
            ).fetchone()
            return self._hydrate_v3_row(row, _V3_SPECS["generation_jobs"])

        return self._run_session(False, _op)

    def list_generation_jobs(
        self,
        *,
        film_id: int | None = None,
        series_id: int | None = None,
        shot_id: int | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {}
        if film_id is not None:
            filters["film_id"] = int(film_id)
        if series_id is not None:
            filters["series_id"] = int(series_id)
        if shot_id is not None:
            filters["shot_id"] = int(shot_id)
        if status is not None:
            filters["status"] = str(status)
        return self._v3_list("generation_jobs", filters=filters, order_by="id ASC")

    def update_generation_job(self, job_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("generation_jobs", int(job_id), fields)

    def create_generation_attempt(self, job_id: int, **fields: Any) -> dict[str, Any]:
        jid = int(job_id)

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            payload = dict(fields)
            payload["job_id"] = jid
            if "attempt_num" not in payload or payload["attempt_num"] is None:
                max_row = conn.execute(
                    "SELECT COALESCE(MAX(attempt_num), 0) AS m FROM generation_attempts WHERE job_id = ?",
                    (jid,),
                ).fetchone()
                payload["attempt_num"] = (int(max_row["m"]) if max_row else 0) + 1
            attempt = self._v3_insert_unlocked(conn, "generation_attempts", payload)
            conn.execute(
                "UPDATE generation_jobs SET attempt_count = MAX(attempt_count, ?), updated_at = ? WHERE id = ?",
                (int(attempt["attempt_num"]), _utc_now(), jid),
            )
            return attempt

        return self._run_session(True, _op)

    def get_generation_attempt(self, attempt_id: int) -> dict[str, Any] | None:
        return self._v3_get("generation_attempts", int(attempt_id))

    def list_generation_attempts(self, job_id: int) -> list[dict[str, Any]]:
        return self._v3_list(
            "generation_attempts", filters={"job_id": int(job_id)}, order_by="attempt_num ASC, id ASC"
        )

    def update_generation_attempt(self, attempt_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("generation_attempts", int(attempt_id), fields)

    # ------------------------------------------------------------------
    # 14. QC Reports & 15. Approval Records
    # ------------------------------------------------------------------

    def create_qc_report(self, film_id: int, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        payload["film_id"] = int(film_id)
        return self._v3_insert("qc_reports", payload)

    def get_qc_report(self, report_id: int) -> dict[str, Any] | None:
        return self._v3_get("qc_reports", int(report_id))

    def list_qc_reports(
        self,
        film_id: int,
        *,
        shot_id: int | None = None,
        stage_name: str | None = None,
        qc_domain: str | None = None,
        verdict: str | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {"film_id": int(film_id)}
        if shot_id is not None:
            filters["shot_id"] = int(shot_id)
        if stage_name is not None:
            filters["stage_name"] = str(stage_name)
        if qc_domain is not None:
            filters["qc_domain"] = str(qc_domain)
        if verdict is not None:
            filters["verdict"] = str(verdict)
        return self._v3_list("qc_reports", filters=filters, order_by="id ASC")

    def create_approval_record(
        self,
        film_id: int,
        stage_name: str,
        decision: str,
        **fields: Any,
    ) -> dict[str, Any]:
        payload = dict(fields)
        payload["film_id"] = int(film_id)
        payload["stage_name"] = normalize_stage_name(stage_name)
        payload["decision"] = str(decision).strip().upper()
        return self._v3_insert("approval_records", payload)

    def list_approval_records(
        self,
        film_id: int,
        *,
        stage_name: str | None = None,
        target_type: str | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {"film_id": int(film_id)}
        if stage_name is not None:
            filters["stage_name"] = normalize_stage_name(stage_name)
        if target_type is not None:
            filters["target_type"] = str(target_type)
        return self._v3_list("approval_records", filters=filters, order_by="id ASC")

    # ------------------------------------------------------------------
    # 16. Render Jobs
    # ------------------------------------------------------------------

    def create_render_job(self, film_id: int, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        payload["film_id"] = int(film_id)
        idem = str(payload.get("idempotency_key") or "").strip()

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            if idem:
                existing = conn.execute(
                    "SELECT * FROM render_jobs WHERE idempotency_key = ?",
                    (idem,),
                ).fetchone()
                if existing is not None:
                    res = self._hydrate_v3_row(existing, _V3_SPECS["render_jobs"])
                    assert res is not None
                    return res
            else:
                payload.pop("idempotency_key", None)
            payload.setdefault("render_uid", f"rnd_{uuid.uuid4().hex[:16]}")
            return self._v3_insert_unlocked(conn, "render_jobs", payload)

        return self._run_session(True, _op)

    def get_render_job(self, render_id: int) -> dict[str, Any] | None:
        return self._v3_get("render_jobs", int(render_id))

    def list_render_jobs(self, film_id: int) -> list[dict[str, Any]]:
        return self._v3_list("render_jobs", filters={"film_id": int(film_id)}, order_by="id ASC")

    def update_render_job(self, render_id: int, **fields: Any) -> dict[str, Any]:
        return self._v3_update("render_jobs", int(render_id), fields)

    # ------------------------------------------------------------------
    # 17. Artifact Manifest
    # ------------------------------------------------------------------

    def upsert_artifact_manifest(self, **fields: Any) -> dict[str, Any]:
        payload = dict(fields)
        uid = str(payload.get("unique_id") or "").strip() or f"art_{uuid.uuid4().hex[:16]}"
        payload["unique_id"] = uid

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            existing = conn.execute(
                "SELECT unique_id FROM artifact_manifest WHERE unique_id = ?",
                (uid,),
            ).fetchone()
            if existing is not None:
                return self._v3_update_unlocked(conn, "artifact_manifest", uid, payload)
            return self._v3_insert_unlocked(
                conn, "artifact_manifest", payload, allow_pk_write=True
            )

        return self._run_session(True, _op)

    def get_artifact_manifest(self, unique_id: str) -> dict[str, Any] | None:
        return self._v3_get("artifact_manifest", str(unique_id))

    def list_artifact_manifests(
        self,
        *,
        project_id: int | None = None,
        project_type: str | None = None,
        film_id: int | None = None,
        artifact_type: str | None = None,
        dirty_only: bool = False,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {}
        if project_id is not None:
            filters["project_id"] = int(project_id)
        if project_type is not None:
            filters["project_type"] = str(project_type)
        if film_id is not None:
            filters["film_id"] = int(film_id)
        if artifact_type is not None:
            filters["artifact_type"] = str(artifact_type)
        if dirty_only:
            filters["dirty"] = 1
        return self._v3_list("artifact_manifest", filters=filters, order_by="id ASC")

    def update_artifact_manifest(self, unique_id: str, **fields: Any) -> dict[str, Any]:
        return self._v3_update("artifact_manifest", str(unique_id), fields)

    # ------------------------------------------------------------------
    # 18. Dependency Edges
    # ------------------------------------------------------------------

    def upsert_dependency_edge(
        self,
        film_id: int,
        source_type: str,
        source_id: str | int,
        target_type: str,
        target_id: str | int,
        *,
        relation: str = "depends_on",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fid = int(film_id)
        st = str(source_type).strip()
        sid = str(source_id).strip()
        tt = str(target_type).strip()
        tid = str(target_id).strip()
        rel = str(relation or "depends_on").strip() or "depends_on"
        meta_str = json_dumps(metadata or {}, {})
        now = _utc_now()

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            conn.execute(
                """
                INSERT INTO dependency_edges (
                    film_id, source_type, source_id, target_type, target_id,
                    relation, metadata_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(film_id, source_type, source_id, target_type, target_id, relation)
                DO UPDATE SET metadata_json = excluded.metadata_json
                """,
                (fid, st, sid, tt, tid, rel, meta_str, now),
            )
            row = conn.execute(
                """
                SELECT * FROM dependency_edges
                WHERE film_id = ? AND source_type = ? AND source_id = ?
                  AND target_type = ? AND target_id = ? AND relation = ?
                """,
                (fid, st, sid, tt, tid, rel),
            ).fetchone()
            hydrated = self._hydrate_v3_row(row, _V3_SPECS["dependency_edges"])
            assert hydrated is not None
            return hydrated

        return self._run_session(True, _op)

    def list_dependency_edges(
        self,
        film_id: int,
        *,
        source_type: str | None = None,
        source_id: str | int | None = None,
        target_type: str | None = None,
        target_id: str | int | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {"film_id": int(film_id)}
        if source_type is not None:
            filters["source_type"] = str(source_type)
        if source_id is not None:
            filters["source_id"] = str(source_id)
        if target_type is not None:
            filters["target_type"] = str(target_type)
        if target_id is not None:
            filters["target_id"] = str(target_id)
        return self._v3_list("dependency_edges", filters=filters, order_by="id ASC")

    def delete_dependency_edge(self, edge_id: int) -> None:
        self._v3_delete("dependency_edges", int(edge_id))
