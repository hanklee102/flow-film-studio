# Flow Film Studio 3.0 — Database Schema & Versioned Migration Specification

**Milestone:** Milestone 1 (Data Foundation)  
**Target Schema Version:** `V001_v3_foundation` (version `1`)  
**Primary Modules:** [studio/migrations.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/migrations.py), [studio/db.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/db.py), [studio/dependency_graph.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dependency_graph.py)

---

## 1. Migration Design Principles

1. **100% Additive & Backward Compatible:** All 7 pre-existing `v1.0` tables (`app_settings`, `series`, `films`, `shots`, `flow_accounts`, `gen_quota_log`, `studio_queue`) remain completely untouched in column structure and semantics. Every new V3 entity lives in one of 18 new relational tables linked via `FOREIGN KEY` constraints (`ON DELETE CASCADE` or `ON DELETE SET NULL`).
2. **Atomic Transactional DDL:** [studio/migrations.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/migrations.py) executes DDL statements individually inside explicit SQLite transactions (`BEGIN IMMEDIATE ... COMMIT` or `SAVEPOINT ... RELEASE SAVEPOINT` when already inside a transaction), avoiding `executescript()` implicit auto-commits so partial migration states cannot leak on failure.
3. **Pre-Migration Online Backup & Manifest:** Before applying pending migrations to an existing populated database (`films` table present), `DB._maybe_backup_before_migration()` and `migrate_database()` create a verified backup via `sqlite3.Connection.backup()`, run `PRAGMA wal_checkpoint(TRUNCATE)` and `PRAGMA integrity_check`, compute SHA-256 checksums, and write a companion `.manifest.json` using atomic `mkstemp + fsync + os.replace`.
4. **Checksum Verification & Lossless Rollback:** Applied versions are recorded in `schema_migrations(version, name, applied_at, checksum, rollback_sql)`. `rollback_migration(db_path, target_version=0)` takes a pre-rollback safety snapshot, executes `rollback_sql` in descending version order inside atomic transactions, and verifies `PRAGMA integrity_check` and `PRAGMA foreign_key_check`.

---

## 2. Migration Flow & Safety Architecture

```mermaid
flowchart TD
    A["Open DB / Call migrate_database()"] --> B{"Pending migrations?"}
    B -- "No" --> G["verify_schema_integrity()"]
    B -- "Yes" --> C{"Existing populated DB?"}
    C -- "Yes" --> D["backup_sqlite_db() via sqlite3.Connection.backup()"]
    D --> E["Verify integrity_check == 'ok' & write .manifest.json"]
    C -- "No (Fresh DB)" --> F["Apply V001_v3_foundation inside atomic transaction"]
    E --> F
    F --> H["Record version, SHA-256 checksum & rollback_sql in schema_migrations"]
    H --> G
```

---

## 3. Schema Inventory (`V001_v3_foundation`)

### 3.1 Migration Tracking Table

| Table | Purpose | Key Columns |
| --- | --- | --- |
| `schema_migrations` | Version registry, drift detection, rollback SQL | `version` (PK), `name`, `applied_at`, `checksum`, `rollback_sql` |

### 3.2 Preserved `v1.0` Legacy Tables (Unmodified)

`app_settings`, `series`, `films`, `shots`, `flow_accounts`, `gen_quota_log`, `studio_queue`

### 3.3 New V3 Tables (18 Entities)

| # | Table | Foreign Keys & Cascade | Purpose |
| --- | --- | --- | --- |
| 1 | `film_versions` | `film_id -> films(id) ON DELETE CASCADE` | Concept JSON, treatment JSON, script text, story QC JSON, active version flag, lock flag |
| 2 | `acts` | `film_id -> films(id) CASCADE`, `version_id -> film_versions(id) SET NULL` | Act-level structure (`act_num`, `dramatic_goal`, `turning_point`, `target_duration_sec`) |
| 3 | `sequences` | `film_id -> films(id) CASCADE`, `act_id -> acts(id) CASCADE` | Sequence grouping and pacing targets inside Acts |
| 4 | `locations` | `film_id -> films(id) CASCADE`, `series_id -> series(id) CASCADE` | Location bible, architecture, lighting variants JSON, default time of day |
| 5 | `scenes` | `film_id -> films(id) CASCADE`, `act_id`/`sequence_id`/`location_id` `SET NULL` | Scene breakdown, lighting mood, continuity notes, `dirty` tracking |
| 6 | `characters` | `film_id -> films(id) CASCADE`, `series_id -> series(id) CASCADE` | Full character bible (archetype, ghost/lie/want/need, arc, voice profile, identity lock, version) |
| 7 | `character_states` | `film_id`/`character_id`/`scene_id`/`shot_id` `CASCADE` | Per-scene / per-shot costume, hairstyle, physical & emotional continuity state |
| 8 | `props` | `film_id`/`series_id` `CASCADE`, `owner_character_id` `SET NULL` | Prop identity, material details, ownership, continuity rules |
| 9 | `reference_assets` | `film_id`/`series_id` `CASCADE` | Versioned face/costume/hair/voice/location/lighting/prop references, hash, `dirty` flag |
| 10 | `storyboard_assets` | `film_id`/`shot_id` `CASCADE`, `scene_id` `SET NULL` | Per-shot storyboard framing, start/end descriptions & paths, QC status, `dirty` flag |
| 11 | `generation_jobs` | `film_id`/`series_id`/`shot_id` `CASCADE`, `account_id` `SET NULL` | Idempotent (`idempotency_key` UNIQUE) generation jobs with retry tracking & provider/model metadata |
| 12 | `generation_attempts` | `job_id -> generation_jobs(id) CASCADE`, `account_id` `SET NULL` | Per-attempt prompt hash, latency, output path, content hash, download verification |
| 13 | `qc_reports` | `film_id`/`shot_id` `CASCADE`, `attempt_id` `SET NULL` | Story, storyboard, visual, speech, multimodal, and master QC verdicts & unverified check list |
| 14 | `approval_records` | `film_id -> films(id) CASCADE` | Explicit human artistic `APPROVED` / `REJECTED` / `EXCEPTION_OVERRIDE` audit trail |
| 15 | `render_jobs` | `film_id` `CASCADE`, `version_id` `SET NULL` | Idempotent post-production render jobs with platform LUFS targets, measured LUFS, card toggles |
| 16 | `artifact_manifest` | `film_id -> films(id) CASCADE` | SHA-256 artifact provenance (`unique_id`, `project_id`, `source_version`, `file_path`, `content_hash`, `generation_settings_json`, `validation_status`, `dependency_refs_json`) |
| 17 | `stage_states` | `film_id -> films(id) CASCADE` | Canonical 10-stage workflow status separating `technical_status` vs `approval_status` |
| 18 | `dependency_edges` | `film_id -> films(id) CASCADE` | Directed acyclic dependency graph (`source_type`, `source_id`, `target_type`, `target_id`, `relation`) |

---

## 4. Entity Relationship Overview

```mermaid
erDiagram
    films ||--o{ film_versions : "versions"
    films ||--o{ stage_states : "10 stages"
    films ||--o{ acts : "acts"
    acts ||--o{ sequences : "sequences"
    sequences ||--o{ scenes : "scenes"
    locations ||--o{ scenes : "settings"
    films ||--o{ shots : "legacy shots"
    films ||--o{ characters : "cast"
    characters ||--o{ character_states : "per-scene/shot states"
    scenes ||--o{ storyboard_assets : "storyboards"
    shots ||--o{ generation_jobs : "jobs"
    generation_jobs ||--o{ generation_attempts : "attempts"
    shots ||--o{ qc_reports : "QC reports"
    films ||--o{ approval_records : "human signoffs"
    films ||--o{ render_jobs : "renders"
    films ||--o{ artifact_manifest : "SHA-256 artifacts"
    films ||--o{ dependency_edges : "invalidation DAG"
```

---

## 5. Rollback Procedure for V001

Programmatic rollback from Python:

```python
from studio.migrations import rollback_migration

result = rollback_migration("data/flow_studio.db", target_version=0)
assert result["ok"] is True
assert result["current_version"] == 0
```

`V001_v3_foundation` stores reverse-dependency `DROP TABLE IF EXISTS` DDL in `schema_migrations.rollback_sql`. Rolling back to version `0` takes a pre-rollback online backup, drops only the 18 V3 tables in safe FK child-to-parent order, deletes the `V001` record from `schema_migrations`, and verifies `PRAGMA integrity_check == 'ok'` and `PRAGMA foreign_key_check == []` while leaving all 7 legacy tables and rows untouched.
