# Flow Film Studio 3.0 — Implementation Log (Milestones 0–7)

**Repository:** `c:\Users\Admin\Desktop\clone app\flow_film_studio`  
**Active Branch:** `upgrade/v3.0`  
**Baseline Branch / Commit:** `main` @ `e2dc491ec65276431ad567f5f78ebd848f4c0c18`  
**Tracking Date:** 2026-11-19

---

## Commit Timeline Summary

| Milestone | Commit SHA | Timestamp | Summary | Files Changed |
| --- | --- | --- | --- | --- |
| Baseline (`v1.0`) | `e2dc491ec65276431ad567f5f78ebd848f4c0c18` | `2026-11-19 17:43:21 +0700` | `chore(baseline): Flow Film Studio v1.0 baseline before 3.0 upgrade` | 38 files (`+28,112`) |
| Milestone 0 (Docs) | `37728e1c7c8753cbc79255070514e683fd369a98` | `2026-11-19 17:47:06 +0700` | `docs(baseline): add pre-v3.0 baseline audit and rollback guide` | 2 files (`+356`) |
| Milestone 1 | `e5ba7d3dd0af8d5c4ca9345c8f75a75949da76cc` | `2026-11-19 18:22:59 +0700` | `feat(v3): milestone 1 data foundation, migrations, state machine, and dependency graph` | 8 files (`+5,154 / -154`) |
| Milestones 2–5 + Flow Hardening | `48fdaa0c526c67ce2b0c638433fa8abb2a792626` | `2026-11-19 19:09:50 +0700` | `feat(v3): milestones 2-5 story, preprod, generation/qc, postprod/master, and flow hardening` | 16 files (`+16,321 / -299`) |
| Milestone 6 | `62148464e3cf3b8b5b78131396fa2fad23278824` | `2026-11-19 20:06:01 +0700` | `feat(v3): milestone 6 pipeline integration, v3 api, recovery, and ui 3.0` | 8 files (`+7,845 / -21`) |
| Milestone 7 Hotfix 1 | `b73e32d3e10425759a7f7cd57cee3a9254248486` | `2026-11-19 20:34:32 +0700` | `fix(v3): align nocturnal interior lighting across story_engine and preprod_engine` | 2 files (`+55 / -14`) |
| Milestone 7 Hotfix 2 | `ba7d7f07503f1bf7cee44bdb3442bdc7b8e886bb` | `2026-11-19 20:48:04 +0700` | `fix(v3): allow natural <=1.6s outro audio fade at edges in master validator` | 1 file (`+3 / -2`) |
| Milestone 7 Acceptance & Docs | *(working tree uncommitted per coordinator instructions)* | `2026-11-19` | Acceptance E2E tests, QA/Security/Compatibility docs, Implementation Log, Rollback update, Final Upgrade Report | 8 files (`tests/test_v3_acceptance_e2e.py` + `docs/upgrade_3_0/*.md`) |

---

## Milestone 0 — Baseline Audit, Safe Backup & Git Checkpoint

**Commits:** `e2dc491ec65276431ad567f5f78ebd848f4c0c18` (`main`), `37728e1c7c8753cbc79255070514e683fd369a98` (`upgrade/v3.0`)

### Actions Executed
- Initialized Git repository with `.gitignore` excluding SQLite databases and WAL sidecars (`data/*.db`, `data/*.db-wal`, `data/*.db-shm`, `studio.db`), `data/chrome_profile/`, `data/profiles/`, `backups/`, `output/`, media binaries (`*.mp4`, `*.webm`, `*.mkv`, `*.mov`, `*.wav`, `*.mp3`, `*.png`, `*.jpg`, `*.jpeg`), secrets (`.env`, `*.key`, `*.pem`, `*secret*`), and caches.
- Created baseline commit `e2dc491e` on `main` (38 tracked files, 0 secrets/DBs/binaries) and switched to branch `upgrade/v3.0`.
- Performed online SQLite backup via `sqlite3.Connection.backup()` from `data/flow_studio.db` to `backups/pre_v3_baseline/flow_studio_baseline.db` (`229,376` bytes, `PRAGMA integrity_check = ok`, SHA-256 `0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79`, exact row match across all 7 tables: `app_settings=1`, `films=1`, `flow_accounts=1`, `gen_quota_log=35`, `series=0`, `shots=12`, `studio_queue=0`).
- Audited all v1.0 modules and verified `output/001_biet_truoc_gio_chay/` with FFprobe, Pillow, and `ffmpeg -v error`:
  - 12/12 start frames (`WEBP/RGB 1376x768` saved with `.png` extension) decoded cleanly (`rc=0`).
  - 12/12 Veo clips (`h264 640x360 24/1 yuv420p` + `aac 48000Hz stereo`) decoded cleanly (`rc=0`).
  - Master/hook MP4s (`biet_truoc_gio_chay_master.mp4 == _master_v3.mp4` @ `87.911s`, `1920x1080`, `24fps`; `_master_v2.mp4` @ `68.011s`; `_hook_3s.mp4` @ `3.000s`), `bgm.wav`, and 6 `sfx/*.wav` decoded cleanly (`rc=0`).
  - Confirmed `.mp4` absence in `PROJECT_TREE.txt` was caused strictly by the tree export filter, not missing files.

### Files Created
- [docs/upgrade_3_0/BASELINE_AUDIT.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/BASELINE_AUDIT.md)
- [docs/upgrade_3_0/ROLLBACK_GUIDE.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/ROLLBACK_GUIDE.md)

### Verification (Gate 0)
- `pytest -q`: `46 passed in 171.29s (0:02:51)` pre-docs; `46 passed in 167.91s (0:02:47)` verified by `@verifier` post-docs.
- `node --check studio/web/app.js`: exit `0`.

---

## Milestone 1 — Data Foundation, Migrations, State Machine & Dependency Graph

**Commit:** `e5ba7d3dd0af8d5c4ca9345c8f75a75949da76cc` (`upgrade/v3.0`)

### Files Added / Modified
| Type | Path | Purpose & Key Symbols |
| --- | --- | --- |
| NEW | [studio/migrations.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/migrations.py) | `schema_migrations` registry, atomic transactional `V001_v3_foundation` creating 18 relational V3 tables (`film_versions`, `acts`, `sequences`, `locations`, `scenes`, `characters`, `character_states`, `props`, `reference_assets`, `storyboard_assets`, `generation_jobs`, `generation_attempts`, `qc_reports`, `approval_records`, `render_jobs`, `artifact_manifest`, `stage_states`, `dependency_edges`), `backup_sqlite_db`, `migrate_database`, `rollback_migration`, `verify_schema_integrity`. |
| NEW | [studio/state_machine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/state_machine.py) | 10 canonical `V3_STAGES` (`stage_01_concept`..`stage_10_final_master`), 7 `V3_STATUSES` (`NOT_STARTED`, `IN_PROGRESS`, `BLOCKED`, `NEEDS_REVIEW`, `APPROVED`, `COMPLETED`, `FAILED`), `can_transition`, `validate_transition` (blocking automated `APPROVED` and enforcing `COMPLETED` vs human `APPROVED` separation), legacy 5-step <-> 10-stage mapping, and 3 `PIPELINE_MODE_CONFIGS` (`short_film`, `feature_film`, `series`). |
| NEW | [studio/dependency_graph.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dependency_graph.py) | `ArtifactManifest` SHA-256 provenance registry + magic-byte MIME detection (`detect_file_mime`), `verify_artifact_integrity`, cycle-checked `add_dependency`, `get_dependents`/`get_dependencies`, and selective `mark_dirty_downstream`. |
| EDIT | [studio/config.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/config.py) | Additive V3 defaults (`pipeline_mode`, `loudness_platform`, `loudness_target_lufs`, `include_title_card`, `include_narrative_cards`, `strict_v3_single_account`), `V3_STAGES`, `V3_STATUSES`, `V3_PIPELINE_MODES`, `LOUDNESS_PLATFORM_TARGETS`. Preserved all v1.0 defaults & selectors. |
| EDIT | [studio/db.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/db.py) | Pre-migration online backup (`_maybe_backup_before_migration`) + `apply_migrations` in `_init_schema`, `atomic_write_bytes`/`atomic_write_text`/`atomic_write_json`, `backup_to`/`restore_from`, `retry_on_db_lock`, and thread-safe CRUD across all 18 V3 tables while keeping all 7 legacy tables untouched. |
| NEW | [tests/test_v3_foundation.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_foundation.py) | 9 tests covering fresh & baseline DB copy migration, lossless rollback to v0, schema integrity, state machine transitions, SHA-256 manifest, selective invalidation DAG, atomic writes, and SQLite lock retry. |
| NEW DOC | [docs/upgrade_3_0/ARCHITECTURE_V3.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/ARCHITECTURE_V3.md) | 10-stage state machine, pipeline mode configs, and selective invalidation DAG architecture. |
| NEW DOC | [docs/upgrade_3_0/DATABASE_MIGRATIONS.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/DATABASE_MIGRATIONS.md) | Additive `V001_v3_foundation` 18-table ER schema, safety snapshot flow, and rollback spec. |

### Verification (Gate 1) & Observed Notes
- `pytest -q`: `55 passed in 169.17s (0:02:49)` (`46` legacy + `9` `test_v3_foundation.py`).
- Migrating a temp copy of `backups/pre_v3_baseline/flow_studio_baseline.db` verified `migrated_ver=1`, `v3_tables=18`, `integrity_ok=True`, preserved all legacy counts, and `rollback_migration(target_version=0)` cleanly returned `current_version=0`.
- During Milestone 1 testing, an intermittent Windows NTFS ULP sub-microsecond timing race (`now - st.st_mtime < 0.0`) was identified in untouched `studio/queue_service.py:144` (`clean_temp_cache(min_age_sec=0)`), later fixed in Milestone 4/Wave-2.

---

## Milestones 2–5 — Story Engine, Visual Pre-Production, Generation/QC, Post-Production/Master & Concurrent Flow Hardening

**Commit:** `48fdaa0c526c67ce2b0c638433fa8abb2a792626` (`upgrade/v3.0`)

### Milestone 2 — Story & Script Engine (Stages 01, 02, 03)
- **NEW** [studio/story_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/story_engine.py):
  - **Stage 01 (`ConceptDesigner`):** 12 mandatory fields (`CONCEPT_REQUIRED_FIELDS`), concept editing, and explicit human locking (`lock_concept` / `require_concept_locked`) persisted to `film_versions`, `approval_records`, and `stage_states`.
  - **Stage 02 (`ScriptDeveloper`):** Adaptive structure by `pipeline_mode` (`short_film` compact arc vs `feature_film` 3-act/sequences vs `series` episode bible/cliffhanger/recap), 11 `STORY_BEATS`, 13-field `CHARACTER_BIBLE_FIELDS` preserving `dramaturgy.cast_voices`, and 10-criteria `evaluate_story_qc` persisting to `qc_reports` with strict technical vs artistic separation (`single_score_auto_decision=False`, `needs_user_approval=True`).
  - **Stage 03 (`ScriptBreakdownEngine`):** Hierarchical `acts -> sequences -> scenes -> shots` persistence keeping legacy `shots` compatibility, all 19 `SHOT_V3_FIELDS`, dynamic non-8s `allocate_shot_durations(shots, model_max_sec=8.0, model_min_sec=2.0)`, and timeline duration totals.
- **EDIT** [studio/dramaturgy.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dramaturgy.py): Added `count_speech_words`, `estimate_speech_duration_sec`, `suggest_shot_camera_specs`, `adaptive_story_budget`, and `lint_vietnamese_dialogue_naturalness` (+323 additive lines, preserving all v1.0 signatures).
- **NEW** [tests/test_v3_story.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_story.py) (6 tests; `tests/test_v3_story.py + test_dramaturgy_and_postprod.py`: `21 passed in 22.97s`).

### Milestone 3 — Character & World Bible, Storyboard & Reference Registry (Stages 04, 05, 06)
- **NEW** [studio/preprod_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/preprod_engine.py):
  - **Stage 04 (`CharacterWorldManager`):** Identity/costume/face/hair/voice/prop/location locks, lighting variants, dynamic per-scene/per-shot `character_states` (costume, hairstyle, injury, emotion, lighting shifts), and selective `update_character_or_world` triggering `dependency_graph.mark_dirty_downstream`.
  - **Stage 05 (`StoryboardPlanner`, `evaluate_storyboard_qc`):** 13 `STORYBOARD_MANDATORY_FIELDS`, clean single-frame aspect-ratio (`16:9`/`9:16`) negative-rule prompt verification (forbidding gridlines/borders/baked text), 8-criteria `STORYBOARD_QC_CRITERIA`, and isolated single-shot edit (`edit_storyboard_shot`) & human approval (`approve_storyboard_shot`).
  - **Stage 06 (`ReferenceFrameRegistry`):** Versioned `reference_assets` + `artifact_manifest`, Pillow `verify()` + `load()` `probe_image_health` (format-agnostic to WebP bytes inside `.png` paths while rejecting missing/0-byte/truncated files), start/end frame planning, lighting consistency validation, and skip-if-approved-unchanged guard `needs_regeneration`.
- **NEW** [tests/test_v3_preprod.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_preprod.py) (8 tests; `test_v3_foundation.py + test_v3_preprod.py`: `17 passed in 9.80s`).

### Milestone 4 — Video Generation Tracking, Multimodal QC, Safe Compliance & Flow Hardening (Stages 07, 08)
- **NEW** [studio/generation_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/generation_engine.py): `MODEL_CAPABILITIES` (`veo_3_1`, `omni_1_2_flash`, `imagen_3`, `mock_veo`), pre-submission `validate_model_capability`, idempotent `GenerationJobRunner` (`idempotency_key` deduplication, `generation_attempts` prompt provenance, exponential backoff -> `NEEDS_REVIEW` on max retries, FFprobe `validate_clip_metadata`, SHA-256 `artifact_manifest` registration, and `allow_quota_rotation=False` halting as `BLOCKED` on `FlowQuotaLimitError` / `FlowAuthRequiredError`).
- **NEW** [studio/multimodal_qc.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/multimodal_qc.py):
  - `evaluate_visual_qc_v3`: preserves `evaluate_clip_motion_qc` as one signal and layers dense-frame `temporal_flicker`, `unwanted_deformation` (MAD spikes + FFmpeg scene cut detection), `black_frames` (`blackdetect`), `duration_match`, `resolution_aspect_match`, coarse `action_alignment`, and explicit `unverified_checks` when VLM semantic inspection is absent.
  - `evaluate_dialogue_qc_v3`: wraps `evaluate_clip_speech_qc` across 8 `DIALOGUE_CRITERIA` and explicitly populates `unverified_checks` with reasons when `faster_whisper` ASR (`qc_asr_mode != "faster_whisper"` or unavailable) or lip-sync verifier is absent.
  - `QCDecisionEngine`: outputs `PASS` | `WARN` | `FAIL` | `NEEDS_REVIEW`, hard-blocks `FAIL` clips from master assembly unless explicit human `approval_records` override exists via `grant_qc_override`, and persists to `qc_reports`.
- **EDIT** [studio/google_flow.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/google_flow.py) & **NEW** [tests/test_flow_hardening_5bugs.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_flow_hardening_5bugs.py):
  - Added `FlowQuotaLimitError` (`L61`) and `allow_quota_rotation: bool = True` (`L646`, `L1011`, `L1707`, `L1975`) so V3 runs pass `allow_quota_rotation=False` while keeping legacy failover tests working (`True`).
  - **Preserved Concurrent Flow Popover & Upload Hardening:** Explicitly preserved alongside Milestone 4 in commit `48fdaa0c`: `_read_video_popover_state` (`L2427`), `_evaluate_popover_mismatches` (`L2486`), `_configure_and_verify_video_popover` (`L2573`, 2x verification retry + cleanup close), `_upload_refs_to_flow` (`L3248`, up to 6 refs with per-file `+1` chip verification and 1x forced re-upload retry), and `_verify_pre_generate_guard` (`L3294`, chip-only guard ignoring avatar `<img>` tags and checking all 5 video popover settings before clicking Generate). Verified by 6 tests in [tests/test_flow_hardening_5bugs.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_flow_hardening_5bugs.py) covering all 5 Flow failure modes (`missing/dropped refs`, `wrong model`, `wrong x1..x4 outputs`, `unavailable resolution`, `Frames vs Ingredients conflict`).
- **EDIT** [studio/mcp_devtools.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/mcp_devtools.py): Updated `_mark_preferences_clean_exit(profile_dir)` (`L89`) to return `False` without rewriting when `lockfile`/`SingletonLock` exists or `Default/Preferences` already has `profile.exit_type == "Normal"` and `exited_cleanly is True`.
- **NEW** [tests/test_v3_gen_qc.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_gen_qc.py) (8 tests; `test_v3_gen_qc.py + test_mcp_and_flow.py`: `22 passed in 62.50s`).

### Milestone 5 — Post-Production Upgrades & Stage 10 Master Validation (Stages 09, 10)
- **EDIT** [studio/postprod.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/postprod.py): Added `LOUDNESS_PRESETS` (`youtube`: `-14.0`, `broadcast_ebu`: `-23.0`, `cinema`: `-24.0`, `podcast_legacy`: `-16.0`), `resolve_loudness_settings`, true 2-pass EBU R128 `loudnorm` (`print_format=json`), 24fps frame-accurate timeline alignment (`-video_track_timescale 90000`), `include_title_card` / `include_narrative_cards` opt-in/out controls, `validate_shot_qc_gate` (`QCGateError`), timeline `manifest_out_path` JSON export, and atomic temp-file + `os.replace()` output writes.
- **NEW** [studio/master_validator.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/master_validator.py): `validate_final_master` executing 16 real `ffprobe`/`ffmpeg` checks (`STAGE10_CHECK_NAMES`: `file_exists`, `file_size`, `ffprobe_streams`, `video_codec`, `resolution`, `fps`, `aspect_ratio`, `duration_positive`, `audio_stream`, `subtitle`, `scene_order`, `shot_coverage`, `duration_vs_plan`, `black_and_silence_defects` via `blackdetect`+`silencedetect`, `loudness_and_clipping` via `ebur128`+`volumedetect`, `full_decode` via `ffmpeg -v error -f null -`), returning `hard_gate_status` (`COMPLETED` | `FAILED`) and `requires_human_approval=True`.
- **NEW** [tests/test_v3_postprod_master.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_postprod_master.py) (4 tests; `test_v3_postprod_master.py + test_core_upgrades.py`: `7 passed in 22.13s`).

### Gate 2–5 Cross-Cutting Fixes Preserved in `48fdaa0c`
- **EDIT** [studio/queue_service.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/queue_service.py): Fixed the Windows NTFS ULP sub-microsecond timing race in `clean_temp_cache` (originally at `studio/queue_service.py:144`, shifted to [studio/queue_service.py#L178](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/queue_service.py#L178) after Milestone 6 additions): changed `if (now - st.st_mtime) < float(min_age_sec):` to `if float(min_age_sec) > 0.0 and (now - st.st_mtime) < float(min_age_sec):`.
- **EDIT** [.gitignore](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/.gitignore): Added `data/**/*.db*` and `data/pre_migration_backups/` after live `data/flow_studio.db` auto-migrated (`2026-11-19T11:30:52+00:00`, creating verified pre-v3 snapshot `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db` with baseline SHA-256 `03723682...b9a6b79`).
- **Verification (Gate 2–5):** `pytest -q` passed `87 passed in 277.69s (0:04:37)` (`0` failed, `0` skipped); `node --check studio/web/app.js` exited `0`; `SECRET_HITS: 0`.

---

## Milestone 6 — Pipeline Integration, V3 API, Series Continuity, Recovery & UI 3.0

**Commit:** `62148464e3cf3b8b5b78131396fa2fad23278824` (`upgrade/v3.0`)

### Files Modified / Added
| Type | Path | Purpose & Key Changes |
| --- | --- | --- |
| EDIT | [studio/film_service.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/film_service.py) | Preserved 100% legacy 5-step `run_pipeline`; added V3 10-stage orchestration (`get_v3_overview`, `set_pipeline_mode`, `update_concept_v3`, `lock_concept_v3`, `run_stage_v3`, `run_pipeline_v3`, `start_run_v3`, `record_character_state_v3`, `edit_storyboard_shot_v3`, `approve_record_v3`, `select_shot_take_v3`, `validate_master_v3`, `resume_film_v3`) using canonical `STAGE_SPECS` names (`stage_06_refs_frames`, `stage_08_multimodal_qc` + alias normalization), Stage 01 Concept Lock gate, Stage 08 `FAIL` master block, single-account `allow_quota_rotation=False`, configurable post-prod params, and Stage 10 hard gate (`COMPLETED` separate from `APPROVED`). |
| EDIT | [studio/series_service.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/series_service.py) | Extended `SeriesStudioService` in-place (zero duplicate modules) with `get_series_v3_overview`, `generate_episode_bible_v3`, `update_episode_bible_v3`, `sync_persistent_cast_v3`, `record_episode_character_state_v3`, `track_relationship_progression_v3`, `track_cliffhanger_v3`, and `validate_cross_episode_continuity_v3`. |
| EDIT | [studio/queue_service.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/queue_service.py) | Preserved `float(min_age_sec) > 0.0` NTFS fix (`L178`); added `DiskSpaceError`/`preflight_disk_space`, `recover_orphaned_jobs` (resetting stale `running`/`IN_PROGRESS` queue, film, series, `generation_jobs`, `generation_attempts`, `render_jobs`, `stage_states` & orphan `.tmp.mp4`), mid-job `waiting_network` pause & auto-resume, `cancel_job`, and idempotent `resume_job`. |
| EDIT | [studio/server.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/server.py) | Startup `recover_orphaned_jobs()`, strict `_validate_backup_path` (confined to `backups/` and `data/backups/`, rejecting `..`, symlinks, `.db` overwrite) + `_check_sqlite_integrity`, `_mask_v3_overview`, and 29 `/api/v3/...` endpoints under `_LocalOriginGuardMiddleware` (models, overview, pipeline-mode, stage/run, pipeline/run, stop, concept, concept/lock, character-states, storyboard, qc, approvals, select-take, validate-master, resume, backups/backup/recovery/restore/recover-orphans, queue cancel/resume, series V3 continuity). |
| EDIT | [studio/web/index.html](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/web/index.html), [studio/web/style.css](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/web/style.css), [studio/web/app.js](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/web/app.js) | Added `#nav-btn-v3` (`data-nav="v3"`) & `#view-v3` containing all 10 Studio 3.0 workspaces (`v3-ws-dashboard`, `v3-ws-story`, `v3-ws-bible`, `v3-ws-planner`, `v3-ws-storyboard`, `v3-ws-queue`, `v3-ws-qc`, `v3-ws-render`, `v3-ws-master`, `v3-ws-recovery`) bound 1:1 to `/api/v3/...`, while preserving all 4 legacy tabs, all legacy DOM IDs, Vietnamese labels, and all 8 palette hex codes (`335` HTML IDs vs `284` static `$(\"#id\")` selectors, `0` missing). |
| NEW | [tests/test_v3_api_recovery.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_api_recovery.py) | 11 isolated `tmp_path` tests covering 10-stage journey, malformed script, missing char/ref, storyboard mismatch, wrong/silent/short/static/drifted clips, network loss, crash mid-render & resume, DB lock retry, low disk preflight, Stage 10 corrupt master fail, max retry -> `NEEDS_REVIEW`, user cancel, and Host/Origin/CSRF + backup path-traversal guards. |

### Verification (Gate 6)
- Targeted Wave-3 run: `pytest -q tests/test_v3_api_recovery.py tests/test_e2e_server.py tests/test_industrial_upgrades.py` -> `25 passed in 298.59s (0:04:58)`.
- Full suite (`@verifier`): `pytest -q` -> `98 passed in 437.33s (0:07:17)` (`0` failed, `0` skipped); `node --check studio/web/app.js` exit `0`; `28` `/api/v3/...` calls matched `29` backend routes (`0` mismatches).

---

## Milestone 7 — Final Acceptance E2E, Bug Discovery Fixes, QA/Security Audits & Release Documentation

**Code Hotfix Commits:** `b73e32d3e10425759a7f7cd57cee3a9254248486` & `ba7d7f07503f1bf7cee44bdb3442bdc7b8e886bb` (`upgrade/v3.0`)  
**Acceptance & Documentation Files:** Uncommitted in working tree on `upgrade/v3.0` (awaiting coordinator commit sign-off).

### Real Bugs Discovered & Surgically Resolved During 2-Minute Mock E2E
Running the unpatched 2.0-minute `short_film` Mock E2E acceptance test uncovered two real integration defects not caught by earlier `0.5`-minute / `1.05x`-speed tests:
1. **Nocturnal Interior Lighting Conflict (Commit `b73e32d3e10425759a7f7cd57cee3a9254248486`):**
   - Scene 2 (`short_film`) paired `time_of_day="Đêm muộn"` (`night`) with `lighting_mood="Low-key moody overhead lamp with sharp rim contrast"`, causing `studio/preprod_engine.py`'s `_norm_lighting_bucket` to classify `"lamp"` as `"warm_interior"` and fail Stage 05 Storyboard QC on Shots 11–20.
   - Resolved in [studio/story_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/story_engine.py) (aligned nocturnal/dusk/series preset moods) and [studio/preprod_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/preprod_engine.py) (`_resolve_lighting_conflict` shared by `evaluate_storyboard_qc` and `validate_lighting_consistency`; `25 passed in 177.28s`).
2. **Dead-Code Edge-Silence Exemption at 1.0x Drama Speed (Commit `ba7d7f07503f1bf7cee44bdb3442bdc7b8e886bb`):**
   - `studio/master_validator.py:659` ran `silencedetect=n=-50dB:d=1.2` while `is_edge_sil` at `L695` checked `<= 0.6s`, making edge fade exemption unreachable dead code and failing Stage 10 Check #14 (`black_and_silence_defects`) on a natural `1.216s` trailing BGM fade-out (`132.684..133.9s`) at `drama_speed=1.0`.
   - Resolved in [studio/master_validator.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/master_validator.py) (`is_edge_sil` allows `<= 1.6s` edge fades gated by `total_silence < dur_val * 0.5`; `15 passed in 174.72s`).

### Milestone 7 Deliverables Authored (`tests/` & `docs/upgrade_3_0/`)
- **NEW** [tests/test_v3_acceptance_e2e.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_acceptance_e2e.py): 3 acceptance tests covering a full 2.0-minute (`30`-shot) Short Film Stage 01–10 Mock E2E journey with real FFprobe/FFmpeg verification, 2-episode Series Mode continuity/recap/cliffhanger validation, and the 8-vector Security/Reliability matrix.
- **NEW** [docs/upgrade_3_0/TEST_RESULTS.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/TEST_RESULTS.md): Verbatim pytest outputs (`46 -> 55 -> 87 -> 98 -> 101`), FFprobe metrics, and explicit unverified-offline disclosures.
- **NEW** [docs/upgrade_3_0/QUALITY_GATES.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/QUALITY_GATES.md): Complete Stage 01–10 quality gates, domain QC criteria, and `COMPLETED` vs `APPROVED` separation.
- **NEW** [docs/upgrade_3_0/SECURITY_REVIEW.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/SECURITY_REVIEW.md): Audit of all 8 security/reliability threat vectors, safe compliance (`allow_quota_rotation=False`, no CAPTCHA/auth bypass, conditional `Preferences` write), and secret masking.
- **NEW** [docs/upgrade_3_0/BACKWARD_COMPATIBILITY.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/BACKWARD_COMPATIBILITY.md): Legacy 5-step pipeline, 54 legacy REST routes, `V001_v3_foundation` baseline DB copy preservation, and UI DOM/palette verification.
- **EDIT** [docs/upgrade_3_0/ROLLBACK_GUIDE.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/ROLLBACK_GUIDE.md): Updated with all V3 commits (`e2dc491e`..`ba7d7f07`), `rollback_migration(target_version=0)`, and online SQLite backup restoration from `backups/pre_v3_baseline/flow_studio_baseline.db` and `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db`.
- **NEW** [docs/upgrade_3_0/IMPLEMENTATION_LOG.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/IMPLEMENTATION_LOG.md): This chronological Milestone 0–7 record.
- **NEW** [docs/upgrade_3_0/FINAL_UPGRADE_REPORT.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/FINAL_UPGRADE_REPORT.md): Comprehensive 9-section final delivery report honoring strict offline vs live-Flow honesty.

### Final Verification (`HEAD ba7d7f07`, 100% Offline Mock Mode)
- `pytest -q tests/test_v3_acceptance_e2e.py`: **`3 passed in 204.59s (0:03:24)`** (verbose `-v -s`: `3 passed in 209.34s (0:03:29)`).
- `pytest -q`: **`101 passed in 544.31s (0:09:04)`** (`52` pre-V3/Flow hardening + `49` V3 tests across 13 files; `0` failed, `0` skipped).
- `node --check studio/web/app.js`: exit `0`.
- **2-Min Mock Master FFprobe Output (`minutes=2.0`, 30 shots, YouTube `-14.0` LUFS):** `133.9s`, `5,435,875` bytes, `h264 1280x720 yuv420p 24/1 fps`, `aac 44100Hz ch=2`, `decode_returncode=0`, valid `.srt`, Stage 10 `16/16` checks (`COMPLETED` -> separate human `APPROVED`).

