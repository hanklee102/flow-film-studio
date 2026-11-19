"""Versioned SQLite migration framework, safe online backups, and V3 foundation schema."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

LEGACY_TABLES: tuple[str, ...] = (
    "app_settings",
    "series",
    "films",
    "shots",
    "flow_accounts",
    "gen_quota_log",
    "studio_queue",
)

V3_TABLES: tuple[str, ...] = (
    "film_versions",
    "acts",
    "sequences",
    "locations",
    "scenes",
    "characters",
    "character_states",
    "props",
    "reference_assets",
    "storyboard_assets",
    "generation_jobs",
    "generation_attempts",
    "qc_reports",
    "approval_records",
    "render_jobs",
    "artifact_manifest",
    "stage_states",
    "dependency_edges",
)


class MigrationError(RuntimeError):
    """Raised when applying, verifying, or rolling back a database migration fails."""


@dataclass(frozen=True)
class Migration:
    """Immutable definition of one versioned SQLite migration."""

    version: int
    name: str
    up_sql: str
    rollback_sql: str

    @property
    def checksum(self) -> str:
        normalized = "\n".join(line.strip() for line in self.up_sql.strip().splitlines() if line.strip())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(target_path: Path, payload: Any) -> Path:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target_path.parent),
        prefix=f".{target_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target_path


def _split_sql_statements(sql_text: str) -> list[str]:
    """Split a SQL script into complete executable statements."""
    statements: list[str] = []
    buf: list[str] = []
    for raw_line in sql_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buf.append(raw_line)
        candidate = "\n".join(buf).strip()
        if sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buf.clear()
    leftover = "\n".join(buf).strip()
    if leftover:
        statements.append(leftover)
    return statements


def _exec_atomic_statements(conn: sqlite3.Connection, statements: list[str], extra_fn: Any = None) -> None:
    """Execute DDL/DML statements atomically using a transaction or SAVEPOINT."""
    use_savepoint = conn.in_transaction
    sp_name = "v3_mig_sp"
    if use_savepoint:
        conn.execute(f"SAVEPOINT {sp_name};")
    else:
        conn.execute("BEGIN IMMEDIATE;")
    try:
        for stmt in statements:
            conn.execute(stmt)
        if extra_fn is not None:
            extra_fn(conn)
        if use_savepoint:
            conn.execute(f"RELEASE SAVEPOINT {sp_name};")
        else:
            conn.commit()
    except Exception:
        if use_savepoint:
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name};")
            conn.execute(f"RELEASE SAVEPOINT {sp_name};")
        else:
            conn.rollback()
        raise


_SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    checksum TEXT NOT NULL,
    rollback_sql TEXT NOT NULL
);
"""


_V001_UP_SQL = """
CREATE TABLE IF NOT EXISTS film_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    version_num INTEGER NOT NULL DEFAULT 1,
    label TEXT NOT NULL DEFAULT 'v1',
    pipeline_mode TEXT NOT NULL DEFAULT 'short_film',
    concept_json TEXT NOT NULL DEFAULT '{}',
    treatment_json TEXT NOT NULL DEFAULT '{}',
    script_text TEXT NOT NULL DEFAULT '',
    story_qc_json TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 1,
    locked INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    UNIQUE (film_id, version_num)
);
CREATE INDEX IF NOT EXISTS idx_film_versions_film
    ON film_versions(film_id, is_active);

CREATE TABLE IF NOT EXISTS acts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    version_id INTEGER,
    act_num INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    dramatic_goal TEXT NOT NULL DEFAULT '',
    turning_point TEXT NOT NULL DEFAULT '',
    target_duration_sec REAL NOT NULL DEFAULT 0.0,
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (version_id) REFERENCES film_versions(id) ON DELETE SET NULL,
    UNIQUE (film_id, act_num)
);
CREATE INDEX IF NOT EXISTS idx_acts_film
    ON acts(film_id, act_num);

CREATE TABLE IF NOT EXISTS sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    act_id INTEGER,
    sequence_num INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    pacing_note TEXT NOT NULL DEFAULT '',
    target_duration_sec REAL NOT NULL DEFAULT 0.0,
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (act_id) REFERENCES acts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sequences_film
    ON sequences(film_id, sequence_num);
CREATE INDEX IF NOT EXISTS idx_sequences_act
    ON sequences(act_id);

CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER,
    series_id INTEGER,
    location_key TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    architecture_style TEXT NOT NULL DEFAULT '',
    lighting_variants_json TEXT NOT NULL DEFAULT '[]',
    color_palette TEXT NOT NULL DEFAULT '',
    time_of_day_default TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    content_hash TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (series_id) REFERENCES series(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_locations_film
    ON locations(film_id, location_key);
CREATE INDEX IF NOT EXISTS idx_locations_series
    ON locations(series_id, location_key);

CREATE TABLE IF NOT EXISTS scenes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    act_id INTEGER,
    sequence_id INTEGER,
    scene_num INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL DEFAULT '',
    location_id INTEGER,
    location_name TEXT NOT NULL DEFAULT '',
    time_of_day TEXT NOT NULL DEFAULT '',
    lighting_mood TEXT NOT NULL DEFAULT '',
    color_palette TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    emotional_arc TEXT NOT NULL DEFAULT '',
    target_duration_sec REAL NOT NULL DEFAULT 0.0,
    continuity_notes TEXT NOT NULL DEFAULT '',
    dirty INTEGER NOT NULL DEFAULT 0,
    dirty_reason TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (act_id) REFERENCES acts(id) ON DELETE SET NULL,
    FOREIGN KEY (sequence_id) REFERENCES sequences(id) ON DELETE SET NULL,
    FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE SET NULL,
    UNIQUE (film_id, scene_num)
);
CREATE INDEX IF NOT EXISTS idx_scenes_film
    ON scenes(film_id, scene_num);
CREATE INDEX IF NOT EXISTS idx_scenes_location
    ON scenes(location_id);

CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER,
    series_id INTEGER,
    char_key TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    archetype TEXT NOT NULL DEFAULT '',
    gender TEXT NOT NULL DEFAULT '',
    age INTEGER,
    physical_appearance TEXT NOT NULL DEFAULT '',
    costume_default TEXT NOT NULL DEFAULT '',
    hairstyle_default TEXT NOT NULL DEFAULT '',
    personality TEXT NOT NULL DEFAULT '',
    ghost TEXT NOT NULL DEFAULT '',
    lie TEXT NOT NULL DEFAULT '',
    want TEXT NOT NULL DEFAULT '',
    need TEXT NOT NULL DEFAULT '',
    character_arc TEXT NOT NULL DEFAULT '',
    relationships_json TEXT NOT NULL DEFAULT '[]',
    voice_profile_json TEXT NOT NULL DEFAULT '{}',
    identity_locked INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    content_hash TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (series_id) REFERENCES series(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_characters_film
    ON characters(film_id, char_key);
CREATE INDEX IF NOT EXISTS idx_characters_series
    ON characters(series_id, char_key);

CREATE TABLE IF NOT EXISTS character_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    character_id INTEGER NOT NULL,
    scene_id INTEGER,
    shot_id INTEGER,
    costume TEXT NOT NULL DEFAULT '',
    hairstyle TEXT NOT NULL DEFAULT '',
    physical_state TEXT NOT NULL DEFAULT '',
    emotional_state TEXT NOT NULL DEFAULT '',
    props_carried_json TEXT NOT NULL DEFAULT '[]',
    continuity_notes TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    dirty INTEGER NOT NULL DEFAULT 0,
    dirty_reason TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE,
    FOREIGN KEY (scene_id) REFERENCES scenes(id) ON DELETE CASCADE,
    FOREIGN KEY (shot_id) REFERENCES shots(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_char_states_char
    ON character_states(character_id, scene_id);
CREATE INDEX IF NOT EXISTS idx_char_states_film
    ON character_states(film_id, shot_id);

CREATE TABLE IF NOT EXISTS props (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER,
    series_id INTEGER,
    prop_key TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    material_details TEXT NOT NULL DEFAULT '',
    owner_character_id INTEGER,
    continuity_rules TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    content_hash TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (series_id) REFERENCES series(id) ON DELETE CASCADE,
    FOREIGN KEY (owner_character_id) REFERENCES characters(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_props_film
    ON props(film_id, prop_key);
CREATE INDEX IF NOT EXISTS idx_props_series
    ON props(series_id, prop_key);

CREATE TABLE IF NOT EXISTS reference_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER,
    series_id INTEGER,
    entity_type TEXT NOT NULL,
    entity_id INTEGER,
    ref_key TEXT NOT NULL DEFAULT '',
    variant_label TEXT NOT NULL DEFAULT 'default',
    file_path TEXT NOT NULL DEFAULT '',
    mime_type TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL DEFAULT '',
    prompt_text TEXT NOT NULL DEFAULT '',
    prompt_version INTEGER NOT NULL DEFAULT 1,
    asset_version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'NOT_STARTED',
    approved INTEGER NOT NULL DEFAULT 0,
    dirty INTEGER NOT NULL DEFAULT 0,
    dirty_reason TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (series_id) REFERENCES series(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_ref_assets_film
    ON reference_assets(film_id, entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_ref_assets_series
    ON reference_assets(series_id, ref_key);
CREATE INDEX IF NOT EXISTS idx_ref_assets_dirty
    ON reference_assets(film_id, dirty);

CREATE TABLE IF NOT EXISTS storyboard_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    scene_id INTEGER,
    shot_id INTEGER,
    shot_order INTEGER NOT NULL DEFAULT 0,
    shot_description TEXT NOT NULL DEFAULT '',
    shot_type TEXT NOT NULL DEFAULT '',
    camera_level TEXT NOT NULL DEFAULT '',
    camera_angle TEXT NOT NULL DEFAULT '',
    lens TEXT NOT NULL DEFAULT '',
    camera_movement TEXT NOT NULL DEFAULT '',
    composition TEXT NOT NULL DEFAULT '',
    subject_position TEXT NOT NULL DEFAULT '',
    movement_direction TEXT NOT NULL DEFAULT '',
    lighting TEXT NOT NULL DEFAULT '',
    color_tone TEXT NOT NULL DEFAULT '',
    start_frame_desc TEXT NOT NULL DEFAULT '',
    end_frame_desc TEXT NOT NULL DEFAULT '',
    start_frame_path TEXT NOT NULL DEFAULT '',
    end_frame_path TEXT NOT NULL DEFAULT '',
    dialogue_timing_json TEXT NOT NULL DEFAULT '[]',
    sound_cues_json TEXT NOT NULL DEFAULT '[]',
    continuity_reqs_json TEXT NOT NULL DEFAULT '{}',
    qc_status TEXT NOT NULL DEFAULT 'NOT_STARTED',
    qc_notes TEXT NOT NULL DEFAULT '',
    approved INTEGER NOT NULL DEFAULT 0,
    dirty INTEGER NOT NULL DEFAULT 0,
    dirty_reason TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (scene_id) REFERENCES scenes(id) ON DELETE SET NULL,
    FOREIGN KEY (shot_id) REFERENCES shots(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_storyboard_film_order
    ON storyboard_assets(film_id, shot_order);
CREATE INDEX IF NOT EXISTS idx_storyboard_shot
    ON storyboard_assets(shot_id);
CREATE INDEX IF NOT EXISTS idx_storyboard_dirty
    ON storyboard_assets(film_id, dirty);

CREATE TABLE IF NOT EXISTS generation_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_uid TEXT NOT NULL UNIQUE,
    idempotency_key TEXT UNIQUE,
    film_id INTEGER,
    series_id INTEGER,
    shot_id INTEGER,
    stage_name TEXT NOT NULL DEFAULT 'stage_07_video_gen',
    target_type TEXT NOT NULL DEFAULT 'clip',
    target_id INTEGER,
    provider TEXT NOT NULL DEFAULT 'google_flow',
    model_name TEXT NOT NULL DEFAULT '',
    account_id INTEGER,
    status TEXT NOT NULL DEFAULT 'NOT_STARTED',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    prompt_text TEXT NOT NULL DEFAULT '',
    settings_json TEXT NOT NULL DEFAULT '{}',
    result_path TEXT NOT NULL DEFAULT '',
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (series_id) REFERENCES series(id) ON DELETE CASCADE,
    FOREIGN KEY (shot_id) REFERENCES shots(id) ON DELETE CASCADE,
    FOREIGN KEY (account_id) REFERENCES flow_accounts(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_gen_jobs_film
    ON generation_jobs(film_id, status);
CREATE INDEX IF NOT EXISTS idx_gen_jobs_shot
    ON generation_jobs(shot_id, target_type);

CREATE TABLE IF NOT EXISTS generation_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL,
    attempt_num INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'IN_PROGRESS',
    prompt_text TEXT NOT NULL DEFAULT '',
    prompt_hash TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    account_id INTEGER,
    output_path TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    download_verified INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (job_id) REFERENCES generation_jobs(id) ON DELETE CASCADE,
    FOREIGN KEY (account_id) REFERENCES flow_accounts(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_gen_attempts_job
    ON generation_attempts(job_id, attempt_num);

CREATE TABLE IF NOT EXISTS qc_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    shot_id INTEGER,
    attempt_id INTEGER,
    stage_name TEXT NOT NULL DEFAULT 'stage_08_multimodal_qc',
    qc_domain TEXT NOT NULL DEFAULT 'multimodal',
    verdict TEXT NOT NULL DEFAULT 'NEEDS_REVIEW',
    technical_passed INTEGER NOT NULL DEFAULT 0,
    score REAL,
    checks_json TEXT NOT NULL DEFAULT '{}',
    failure_reasons_json TEXT NOT NULL DEFAULT '[]',
    unverified_checks_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    is_selected INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (shot_id) REFERENCES shots(id) ON DELETE CASCADE,
    FOREIGN KEY (attempt_id) REFERENCES generation_attempts(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_qc_reports_film
    ON qc_reports(film_id, stage_name, verdict);
CREATE INDEX IF NOT EXISTS idx_qc_reports_shot
    ON qc_reports(shot_id, qc_domain);

CREATE TABLE IF NOT EXISTS approval_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    stage_name TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT 'stage',
    target_id INTEGER,
    decision TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'user',
    reason TEXT NOT NULL DEFAULT '',
    source_version INTEGER NOT NULL DEFAULT 1,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_approvals_film_stage
    ON approval_records(film_id, stage_name, target_type);

CREATE TABLE IF NOT EXISTS render_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    render_uid TEXT NOT NULL UNIQUE,
    idempotency_key TEXT UNIQUE,
    film_id INTEGER NOT NULL,
    version_id INTEGER,
    status TEXT NOT NULL DEFAULT 'NOT_STARTED',
    resolution TEXT NOT NULL DEFAULT '720p',
    loudness_platform TEXT NOT NULL DEFAULT 'youtube',
    loudness_target_lufs REAL NOT NULL DEFAULT -16.0,
    measured_lufs REAL,
    include_title_card INTEGER NOT NULL DEFAULT 1,
    include_narrative_cards INTEGER NOT NULL DEFAULT 0,
    output_path TEXT NOT NULL DEFAULT '',
    subtitle_path TEXT NOT NULL DEFAULT '',
    bgm_path TEXT NOT NULL DEFAULT '',
    hook_path TEXT NOT NULL DEFAULT '',
    master_qc_json TEXT NOT NULL DEFAULT '{}',
    settings_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    FOREIGN KEY (version_id) REFERENCES film_versions(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_render_jobs_film
    ON render_jobs(film_id, status);

CREATE TABLE IF NOT EXISTS artifact_manifest (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unique_id TEXT NOT NULL UNIQUE,
    project_id INTEGER NOT NULL,
    project_type TEXT NOT NULL DEFAULT 'film',
    film_id INTEGER,
    artifact_type TEXT NOT NULL DEFAULT 'generic',
    source_version INTEGER NOT NULL DEFAULT 1,
    file_path TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    mime_type TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    generation_settings_json TEXT NOT NULL DEFAULT '{}',
    validation_status TEXT NOT NULL DEFAULT 'PENDING',
    dependency_refs_json TEXT NOT NULL DEFAULT '[]',
    dirty INTEGER NOT NULL DEFAULT 0,
    dirty_reason TEXT NOT NULL DEFAULT '',
    superseded_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_manifest_project
    ON artifact_manifest(project_type, project_id, artifact_type);
CREATE INDEX IF NOT EXISTS idx_manifest_hash
    ON artifact_manifest(content_hash);
CREATE INDEX IF NOT EXISTS idx_manifest_dirty
    ON artifact_manifest(project_id, dirty);

CREATE TABLE IF NOT EXISTS stage_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    stage_name TEXT NOT NULL,
    stage_order INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'NOT_STARTED',
    technical_status TEXT NOT NULL DEFAULT 'NOT_STARTED',
    approval_status TEXT NOT NULL DEFAULT 'PENDING',
    dirty INTEGER NOT NULL DEFAULT 0,
    dirty_reason TEXT NOT NULL DEFAULT '',
    blocked_reason TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    completed_at TEXT NOT NULL DEFAULT '',
    approved_at TEXT NOT NULL DEFAULT '',
    approved_by TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    UNIQUE (film_id, stage_name)
);
CREATE INDEX IF NOT EXISTS idx_stage_states_film
    ON stage_states(film_id, stage_order);

CREATE TABLE IF NOT EXISTS dependency_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    film_id INTEGER NOT NULL,
    source_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    relation TEXT NOT NULL DEFAULT 'depends_on',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (film_id) REFERENCES films(id) ON DELETE CASCADE,
    UNIQUE (film_id, source_type, source_id, target_type, target_id, relation)
);
CREATE INDEX IF NOT EXISTS idx_dep_source
    ON dependency_edges(film_id, source_type, source_id);
CREATE INDEX IF NOT EXISTS idx_dep_target
    ON dependency_edges(film_id, target_type, target_id);
"""

_V001_ROLLBACK_SQL = """
DROP TABLE IF EXISTS dependency_edges;
DROP TABLE IF EXISTS stage_states;
DROP TABLE IF EXISTS artifact_manifest;
DROP TABLE IF EXISTS render_jobs;
DROP TABLE IF EXISTS approval_records;
DROP TABLE IF EXISTS qc_reports;
DROP TABLE IF EXISTS generation_attempts;
DROP TABLE IF EXISTS generation_jobs;
DROP TABLE IF EXISTS storyboard_assets;
DROP TABLE IF EXISTS reference_assets;
DROP TABLE IF EXISTS props;
DROP TABLE IF EXISTS character_states;
DROP TABLE IF EXISTS characters;
DROP TABLE IF EXISTS scenes;
DROP TABLE IF EXISTS locations;
DROP TABLE IF EXISTS sequences;
DROP TABLE IF EXISTS acts;
DROP TABLE IF EXISTS film_versions;
"""

MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="V001_v3_foundation",
        up_sql=_V001_UP_SQL,
        rollback_sql=_V001_ROLLBACK_SQL,
    ),
)


def _open_conn(db_path: Path | str, *, read_only: bool = False) -> sqlite3.Connection:
    path = Path(db_path)
    if read_only:
        uri = f"file:{path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _list_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(r[0]) for r in rows]


def get_applied_migrations(db_path_or_conn: Path | str | sqlite3.Connection) -> list[dict[str, Any]]:
    """Return applied migrations ordered by ascending version."""
    owns_conn = not isinstance(db_path_or_conn, sqlite3.Connection)
    conn = _open_conn(db_path_or_conn, read_only=True) if owns_conn else db_path_or_conn
    try:
        tables = set(_list_tables(conn))
        if "schema_migrations" not in tables:
            return []
        rows = conn.execute(
            "SELECT version, name, applied_at, checksum, rollback_sql FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
        return [
            {
                "version": int(r[0]),
                "name": str(r[1]),
                "applied_at": str(r[2]),
                "checksum": str(r[3]),
                "rollback_sql": str(r[4]),
            }
            for r in rows
        ]
    finally:
        if owns_conn:
            conn.close()


def get_schema_version(db_path_or_conn: Path | str | sqlite3.Connection) -> int:
    """Return highest applied schema migration version, or 0 if none applied."""
    applied = get_applied_migrations(db_path_or_conn)
    if not applied:
        return 0
    return max(int(row["version"]) for row in applied)


def backup_sqlite_db(
    src_path: Path | str,
    backup_path: Path | str,
    *,
    pages: int = 100,
    sleep: float = 0.05,
    write_manifest: bool = True,
) -> dict[str, Any]:
    """Create an online SQLite backup via sqlite3.Connection.backup() and verify integrity."""
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError(f"Source SQLite DB does not exist: {src}")
    dst = Path(backup_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    src_conn = _open_conn(src, read_only=True)
    dst_conn = sqlite3.connect(str(dst), timeout=30.0)
    try:
        with dst_conn:
            src_conn.backup(dst_conn, pages=pages, sleep=sleep)
        dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        dst_conn.close()
        src_conn.close()

    chk = _open_conn(dst, read_only=True)
    try:
        ic_row = chk.execute("PRAGMA integrity_check;").fetchone()
        integrity = str(ic_row[0]) if ic_row else "unknown"
        if integrity != "ok":
            raise MigrationError(f"Backup integrity check failed for {dst}: {integrity}")
        counts: dict[str, int] = {}
        for tbl in _list_tables(chk):
            cnt_row = chk.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()
            counts[tbl] = int(cnt_row[0]) if cnt_row else 0
    finally:
        chk.close()

    sha256 = _file_sha256(dst)
    size_bytes = dst.stat().st_size
    manifest = {
        "source_path": str(src.resolve()),
        "backup_path": str(dst.resolve()),
        "size_bytes": size_bytes,
        "sha256": sha256,
        "integrity_check": integrity,
        "table_counts": counts,
        "created_at": _utc_now(),
    }
    if write_manifest:
        manifest_path = dst.with_name(dst.name + ".manifest.json")
        _atomic_write_json(manifest_path, manifest)
        manifest["manifest_path"] = str(manifest_path.resolve())
    return manifest


def apply_migrations(
    conn_or_path: sqlite3.Connection | Path | str,
    *,
    target_version: int | None = None,
    verify_checksums: bool = True,
) -> list[dict[str, Any]]:
    """Apply pending versioned migrations in ascending order inside atomic transactions."""
    owns_conn = not isinstance(conn_or_path, sqlite3.Connection)
    conn = _open_conn(conn_or_path, read_only=False) if owns_conn else conn_or_path
    try:
        conn.execute("PRAGMA foreign_keys=ON;")
        _exec_atomic_statements(conn, _split_sql_statements(_SCHEMA_MIGRATIONS_DDL))

        rows = conn.execute(
            "SELECT version, name, checksum FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
        applied_map = {
            int(r[0]): {"version": int(r[0]), "name": str(r[1]), "checksum": str(r[2])}
            for r in rows
        }

        if verify_checksums:
            for mig in MIGRATIONS:
                existing = applied_map.get(mig.version)
                if existing and str(existing["checksum"]) != mig.checksum:
                    raise MigrationError(
                        f"Checksum mismatch for already-applied migration V{mig.version:03d} ({mig.name}): "
                        f"db={existing['checksum']} != code={mig.checksum}"
                    )

        applied_now: list[dict[str, Any]] = []
        for mig in sorted(MIGRATIONS, key=lambda m: m.version):
            if target_version is not None and mig.version > int(target_version):
                continue
            if mig.version in applied_map:
                continue

            stmts = _split_sql_statements(mig.up_sql)
            now = _utc_now()

            def _record_mig(c: sqlite3.Connection, m: Migration = mig, ts: str = now) -> None:
                c.execute(
                    """
                    INSERT INTO schema_migrations (version, name, applied_at, checksum, rollback_sql)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (m.version, m.name, ts, m.checksum, m.rollback_sql.strip()),
                )

            _exec_atomic_statements(conn, stmts, extra_fn=_record_mig)
            applied_now.append(
                {
                    "version": mig.version,
                    "name": mig.name,
                    "checksum": mig.checksum,
                    "applied_at": now,
                }
            )
        return applied_now
    finally:
        if owns_conn:
            conn.close()


def has_pending_migrations(db_path: Path | str, *, target_version: int | None = None) -> bool:
    """Return True if db_path exists and has unapplied migrations."""
    path = Path(db_path)
    if not path.is_file() or path.stat().st_size == 0:
        return True
    conn = _open_conn(path, read_only=True)
    try:
        applied = {m["version"] for m in get_applied_migrations(conn)}
    finally:
        conn.close()
    for mig in MIGRATIONS:
        if target_version is not None and mig.version > int(target_version):
            continue
        if mig.version not in applied:
            return True
    return False


def verify_schema_integrity(db_path_or_conn: Path | str | sqlite3.Connection) -> dict[str, Any]:
    """Verify SQLite structural integrity, foreign key consistency, and V3 tables."""
    owns_conn = not isinstance(db_path_or_conn, sqlite3.Connection)
    conn = _open_conn(db_path_or_conn, read_only=True) if owns_conn else db_path_or_conn
    try:
        conn.execute("PRAGMA foreign_keys=ON;")
        ic_row = conn.execute("PRAGMA integrity_check;").fetchone()
        integrity = str(ic_row[0]) if ic_row else "unknown"

        fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
        fk_violations = [tuple(r) for r in fk_rows]

        tables = set(_list_tables(conn))
        current_version = get_schema_version(conn)

        legacy_missing = [t for t in LEGACY_TABLES if t not in tables]
        v3_present = [t for t in V3_TABLES if t in tables]
        v3_missing = [t for t in V3_TABLES if t not in tables]

        counts: dict[str, int] = {}
        for tbl in sorted(tables):
            cnt_row = conn.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()
            counts[tbl] = int(cnt_row[0]) if cnt_row else 0

        v3_required_ok = True if current_version == 0 else (len(v3_missing) == 0)
        ok = (
            integrity == "ok"
            and len(fk_violations) == 0
            and len(legacy_missing) == 0
            and v3_required_ok
        )
        return {
            "ok": ok,
            "integrity_check": integrity,
            "foreign_key_violations": fk_violations,
            "current_version": current_version,
            "legacy_tables_ok": len(legacy_missing) == 0,
            "legacy_tables_missing": legacy_missing,
            "v3_tables_present": v3_present,
            "v3_tables_missing": v3_missing,
            "table_counts": counts,
        }
    finally:
        if owns_conn:
            conn.close()


def migrate_database(
    db_path: Path | str,
    *,
    backup_dir: Path | str | None = None,
    target_version: int | None = None,
    create_backup: bool = True,
) -> dict[str, Any]:
    """Safely back up an existing SQLite DB via online backup, apply migrations, and verify integrity."""
    path = Path(db_path)
    backup_info: dict[str, Any] | None = None

    if create_backup and path.is_file() and path.stat().st_size > 0 and has_pending_migrations(path, target_version=target_version):
        dest_dir = Path(backup_dir) if backup_dir is not None else (path.parent / "pre_migration_backups")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        cur_ver = get_schema_version(path)
        bak_file = dest_dir / f"{path.stem}_pre_v{cur_ver + 1:03d}_{stamp}.db"
        backup_info = backup_sqlite_db(path, bak_file, write_manifest=True)

    applied = apply_migrations(path, target_version=target_version)
    integrity = verify_schema_integrity(path)
    if not integrity["ok"]:
        raise MigrationError(f"Post-migration integrity verification failed: {integrity}")

    return {
        "db_path": str(path.resolve()),
        "applied": applied,
        "current_version": integrity["current_version"],
        "backup": backup_info,
        "integrity": integrity,
    }


def rollback_migration(
    db_path: Path | str,
    target_version: int = 0,
    *,
    backup_dir: Path | str | None = None,
    create_safety_backup: bool = True,
) -> dict[str, Any]:
    """Roll back applied migrations down to target_version using stored rollback_sql."""
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"Database not found for rollback: {path}")

    target_v = max(0, int(target_version))
    conn = _open_conn(path, read_only=False)
    try:
        tables = set(_list_tables(conn))
        if "schema_migrations" not in tables:
            integrity = verify_schema_integrity(conn)
            return {
                "ok": integrity["ok"],
                "rolled_back_versions": [],
                "current_version": 0,
                "safety_backup": None,
                "integrity": integrity,
            }

        to_rollback = conn.execute(
            "SELECT version, name, rollback_sql FROM schema_migrations WHERE version > ? ORDER BY version DESC",
            (target_v,),
        ).fetchall()
    finally:
        conn.close()

    if not to_rollback:
        integrity = verify_schema_integrity(path)
        return {
            "ok": integrity["ok"],
            "rolled_back_versions": [],
            "current_version": integrity["current_version"],
            "safety_backup": None,
            "integrity": integrity,
        }

    safety_backup: dict[str, Any] | None = None
    if create_safety_backup:
        dest_dir = Path(backup_dir) if backup_dir is not None else (path.parent / "pre_rollback_backups")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safety_backup = backup_sqlite_db(
            path,
            dest_dir / f"{path.stem}_pre_rollback_to_v{target_v:03d}_{stamp}.db",
            write_manifest=True,
        )

    rolled_back: list[dict[str, Any]] = []
    conn = _open_conn(path, read_only=False)
    try:
        for row in to_rollback:
            ver = int(row["version"])
            name = str(row["name"])
            rb_sql = str(row["rollback_sql"] or "").strip()
            if not rb_sql:
                # Fallback to registered code rollback SQL if empty
                for mig in MIGRATIONS:
                    if mig.version == ver:
                        rb_sql = mig.rollback_sql.strip()
                        break
            if not rb_sql:
                raise MigrationError(f"Migration V{ver:03d} ({name}) has no rollback_sql")

            stmts = _split_sql_statements(rb_sql)

            def _delete_mig_row(c: sqlite3.Connection, v: int = ver) -> None:
                c.execute("DELETE FROM schema_migrations WHERE version = ?", (v,))

            _exec_atomic_statements(conn, stmts, extra_fn=_delete_mig_row)
            rolled_back.append({"version": ver, "name": name})
    finally:
        conn.close()

    integrity = verify_schema_integrity(path)
    if not integrity["ok"]:
        raise MigrationError(f"Post-rollback integrity check failed: {integrity}")

    return {
        "ok": True,
        "rolled_back_versions": rolled_back,
        "current_version": integrity["current_version"],
        "safety_backup": safety_backup,
        "integrity": integrity,
    }
