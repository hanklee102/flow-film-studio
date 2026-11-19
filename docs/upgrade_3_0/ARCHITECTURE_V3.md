# Flow Film Studio 3.0 — Data Foundation & State Architecture

**Milestone:** Milestone 1 (Data Foundation)  
**Modules:** [studio/config.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/config.py), [studio/migrations.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/migrations.py), [studio/state_machine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/state_machine.py), [studio/dependency_graph.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dependency_graph.py), [studio/db.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/db.py)

---

## 1. Architectural Goals

Milestone 1 establishes the relational persistence, canonical workflow state machine, artifact provenance registry, selective dependency invalidation DAG, and crash/concurrency primitives required for Flow Film Studio 3.0 while maintaining 100% backward compatibility with the `v1.0` 5-step pipeline and existing SQLite databases.

---

## 2. Canonical 10-Stage State Machine (`studio/state_machine.py`)

### 2.1 Ordered Stages & Legacy 5-Step Mapping

| Order | V3 Stage ID | Title | Legacy 5-Step | Human Approval Supported |
| ---: | --- | --- | --- | --- |
| 1 | `stage_01_concept` | Concept & Story Design | `script` | Yes |
| 2 | `stage_02_script` | Script Development & Story QC | `script` | Yes |
| 3 | `stage_03_breakdown` | Script Breakdown | `script` | Yes |
| 4 | `stage_04_world_bible` | Character & World Bible | `refs` | Yes |
| 5 | `stage_05_storyboard` | Storyboard & Shot Design | `frames` | Yes |
| 6 | `stage_06_refs_frames` | Reference & Frame Generation | `frames` | Yes |
| 7 | `stage_07_video_gen` | Video & Dialogue Generation | `clips` | No (technical gate) |
| 8 | `stage_08_multimodal_qc` | Multimodal Quality Control | `clips` | Yes (review/override) |
| 9 | `stage_09_postprod` | Professional Post-Production | `render` | No (technical gate) |
| 10 | `stage_10_final_master` | Final Master Validation | `render` | Yes (final sign-off) |

### 2.2 Canonical Statuses & Transition Rules

The 7 canonical statuses are: `NOT_STARTED`, `IN_PROGRESS`, `BLOCKED`, `NEEDS_REVIEW`, `APPROVED`, `COMPLETED`, `FAILED`.

**Critical Separation — Technical `COMPLETED` vs Artistic `APPROVED`:**
- Automated actors (`actor in {"system", "pipeline", "auto", "worker", "bot"}`) are explicitly blocked from setting `APPROVED`; `evaluate_stage_outcome()` only returns `FAILED`, `NEEDS_REVIEW`, or `COMPLETED`.
- Direct jumps from `NOT_STARTED`, `IN_PROGRESS`, or `BLOCKED` into `APPROVED` are rejected by `can_transition()` and `validate_transition()`.
- Transitioning `FAILED -> APPROVED` requires an explicit human actor and `allow_override=True`, which records an `EXCEPTION_OVERRIDE` audit entry in `approval_records`.

```mermaid
stateDiagram-v2
    [*] --> NOT_STARTED
    NOT_STARTED --> IN_PROGRESS
    NOT_STARTED --> BLOCKED
    BLOCKED --> NOT_STARTED
    BLOCKED --> IN_PROGRESS
    BLOCKED --> FAILED
    IN_PROGRESS --> COMPLETED: "Technical gates pass"
    IN_PROGRESS --> NEEDS_REVIEW: "Human review / warnings"
    IN_PROGRESS --> FAILED: "Hard gate failure"
    IN_PROGRESS --> BLOCKED: "Paused / dependency dirty"
    COMPLETED --> APPROVED: "Human artistic sign-off"
    NEEDS_REVIEW --> APPROVED: "Human artistic sign-off"
    NEEDS_REVIEW --> IN_PROGRESS: "Revise / regenerate"
    NEEDS_REVIEW --> FAILED: "Human reject"
    FAILED --> IN_PROGRESS: "Retry"
    FAILED --> NEEDS_REVIEW: "Escalate for review"
    APPROVED --> NEEDS_REVIEW: "Upstream dependency invalidated"
    APPROVED --> IN_PROGRESS: "Explicit unlock / rerun"
```

---

## 3. Pipeline Mode Configurations (`short_film`, `feature_film`, `series`)

Defined in `PIPELINE_MODE_CONFIGS` via `PipelineModeConfig` and selected through `get_pipeline_mode_config(mode)` (default `pipeline_mode = "short_film"` in `studio/config.py`):

| Mode | Act Structure | `require_acts` / `require_sequences` | Arc & Continuity Rules |
| --- | --- | --- | --- |
| `short_film` | `compact_3beat` | `False` / `False` | Compact pacing (`0.25–15 min`), prioritizes hook & payoff, fast shot planning |
| `feature_film` | `three_act` | `True` / `True` | Full 3-act & sequence planning (`20–180 min`), character arcs, scene dependencies, sequence batching |
| `series` | `episodic_arc` | `True` / `False` | Series + Episode bibles, shared character identity vault, relationship progression, cliffhanger & recap tracking |

---

## 4. Artifact Provenance & Selective Invalidation DAG (`studio/dependency_graph.py`)

Every generated asset registered via `ArtifactManifest.register()` / `register_artifact()` records:
- `unique_id`, `project_id`, `source_version`, `file_path`, `content_hash` (streaming SHA-256), `created_at`, `generation_settings_json`, `validation_status`, and `dependency_refs_json`, plus magic-byte `mime_type` detection (`detect_file_mime()`).
- `verify_artifact_integrity()` recomputes SHA-256 from disk to detect missing or tampered outputs.

`add_dependency()` maintains a cycle-checked directed acyclic graph in `dependency_edges`. When an upstream entity changes (such as Character A's appearance or Location A's lighting), `mark_dirty_downstream()` performs a bounded BFS across explicit `dependency_edges` and direct FK children (`reference_assets`, `character_states`, `scenes`, `storyboard_assets`, `shots`, `artifact_manifest`, `stage_states`) and marks **only** affected downstream records dirty/stale while leaving unrelated assets (such as Character B or Scene 2) untouched.

```mermaid
flowchart LR
    CA["character: Nam"] --> RA["reference_asset: char_nam"]
    RA --> SBA["storyboard_asset: shot_01"]
    SBA --> FA["artifact: frame_01 (SHA-256)"]
    FA --> CLA["artifact: clip_01 (SHA-256)"]

    CB["character: Linh"] --> RB["reference_asset: char_linh"]
    RB --> SBB["storyboard_asset: shot_02"]
    SBB --> FB["artifact: frame_02 (SHA-256)"]
    FB --> CLB["artifact: clip_02 (SHA-256)"]
```

---

## 5. Reliability & Additive Config Primitives

- **Atomic File Writes (`studio/db.py`):** `atomic_write_bytes()`, `atomic_write_text()`, and `atomic_write_json()` write to a hidden temporary file inside the target directory, `flush()` + `os.fsync()`, and swap via `os.replace()`, cleaning up the temp file on failure.
- **Transient SQLite Lock Resilience (`studio/db.py`):** `retry_on_db_lock` / `run_with_db_lock_retry` retries only transient `sqlite3.OperationalError` lock/busy errors using exponential jittered backoff while propagating non-lock errors (`IntegrityError`, `KeyError`, `ValueError`) immediately.
- **Online Backup & Restore (`studio/db.py`):** `DB.backup_to()` and `DB.restore_from()` use `sqlite3.Connection.backup()` with `PRAGMA integrity_check` verification and pre-restore safety snapshots.
- **Additive Config Settings (`studio/config.py`):** Preserves 100% of `v1.0` `DEFAULT_SETTINGS` and `DEFAULT_FLOW_SELECTORS`, adding `pipeline_mode`, `loudness_platform`, `loudness_target_lufs`, `include_title_card`, `include_narrative_cards`, and `strict_v3_single_account`.
