# Flow Film Studio 3.0 — Backward Compatibility Report

**Branch:** `upgrade/v3.0`  
**Baseline Reference:** `main` @ `e2dc491ec65276431ad567f5f78ebd848f4c0c18` (`Flow Film Studio v1.0`)  
**Migration Scope:** Additive schema, REST API, pipeline, and UI preservation ensuring 100% continuity for existing v1.0 projects, scripts, series, and operators.

---

## 1. Legacy 5-Step Pipeline Preservation

All legacy v1.0 pipeline entrypoints, signatures, and step semantics remain intact:
- **5-Step Execution:** `FilmStudioService.run_pipeline` (`script -> refs -> frames -> clips -> render`) and `SeriesStudioService.run_series` in [studio/film_service.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/film_service.py) and [studio/series_service.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/series_service.py) execute unchanged when invoked via v1.0 REST endpoints (`/api/films/{id}/run`, `/api/series/{id}/run`).
- **Bi-Directional Stage/Status Mapping:** [studio/state_machine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/state_machine.py) maps all 10 V3 stages cleanly back to v1.0 steps (`stage_to_legacy_step`, `legacy_step_to_stages`) and statuses (`legacy_status_to_v3`, `v3_status_to_legacy`):
  - `stage_01_concept`, `stage_02_script`, `stage_03_breakdown` → `script`
  - `stage_04_world_bible` → `refs`
  - `stage_05_storyboard`, `stage_06_refs_frames` → `frames`
  - `stage_07_video_gen`, `stage_08_multimodal_qc` → `clips`
  - `stage_09_postprod`, `stage_10_final_master` → `render`
- **Additive Helper Signatures:** Additions to [studio/dramaturgy.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dramaturgy.py), [studio/postprod.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/postprod.py), [studio/google_flow.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/google_flow.py), and [studio/config.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/config.py) preserve existing v1.0 defaults (`drama_speed=1.05`, `music_mode="procedural"`, `cold_open=True`, `resolution="720p"`, `burn_subtitles=False`, `qc_asr_mode="acoustic"`, `parallel_workers=2`), multi-account failover for legacy calls (`allow_quota_rotation=True` default when called directly by legacy code vs `False` in V3), and legacy `LOUDNESS_PRESETS` (`podcast_legacy=-16.0`).
- **Baseline Media Asset Tolerance:** `probe_image_health` ([studio/preprod_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/preprod_engine.py)) and `detect_file_mime` ([studio/dependency_graph.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dependency_graph.py)) accept valid WebP images stored under `.png` filenames (matching existing v1.0 output `output/001_biet_truoc_gio_chay/`).

---

## 2. Legacy v1.0 REST API Preservation

Inspecting the mounted Starlette router (`create_app` in [studio/server.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/server.py)) confirms all **54** non-`/api/v3` routes (`GET /` + **53** legacy `/api/...` routes) are preserved alongside the **29** additive `/api/v3/...` routes:

- **State & Settings:** `GET /`, `GET /api/events`, `GET /api/media`, `POST /api/open`, `GET /api/state`, `GET /api/settings`, `PUT /api/settings`, `GET /api/logs`, `POST /api/logs/clear`, `GET /api/system/health`, `POST /api/system/clean-temp`
- **Google Flow / Accounts:** `GET /api/flow/status`, `POST /api/flow/launch-chrome`, `POST /api/flow/connect`, `POST /api/flow/inspect`, `GET/POST /api/accounts`, `PUT/DELETE /api/accounts/{acc_id}`, `POST /api/accounts/{acc_id}/launch`, `POST /api/accounts/{acc_id}/connect`
- **Films:** `GET/POST /api/films`, `POST /api/films/bulk`, `GET/DELETE /api/films/{film_id}`, `PUT /api/films/{film_id}/settings`, `PUT /api/films/{film_id}/characters/{char_id}`, `PUT /api/films/{film_id}/shots/{shot_id}`, `POST /api/films/{film_id}/shots/batch-regen`, `POST /api/films/{film_id}/upload-ref`, `POST /api/films/{film_id}/upload-bgm`, `POST /api/films/{film_id}/run`, `POST /api/films/{film_id}/stop`, `GET /api/films/{film_id}/srt`, `GET /api/films/{film_id}/video`
- **Queue & Series:** `GET /api/queue`, `POST /api/queue/enqueue|start|pause|clear`, `DELETE /api/queue/{qid}`, `GET/POST /api/series`, `GET/DELETE /api/series/{series_id}`, `PUT /api/series/{series_id}/settings`, `PUT /api/series/{series_id}/characters/{char_id}`, `PUT /api/series/{series_id}/episodes/{ep_num}`, `POST /api/series/{series_id}/upload-ref|upload-bgm|open-episode|run|stop`

---

## 3. Additive Database Migration on Baseline DB Copy

- **Baseline Backup Reference:** `backups/pre_v3_baseline/flow_studio_baseline.db` (`229,376` bytes, SHA-256 `0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79`).
- **Additive `V001_v3_foundation` Migration ([studio/migrations.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/migrations.py)):**
  - Takes an automatic pre-migration online SQLite backup (`sqlite3.Connection.backup()`) before altering schema.
  - Preserves all **7** v1.0 tables and row counts (`app_settings=1`, `films=1`, `flow_accounts=1`, `gen_quota_log=35`, `series=0`, `shots=12`, `studio_queue=0`) untouched.
  - Adds **18** V3 relational tables (`film_versions`, `acts`, `sequences`, `locations`, `scenes`, `characters`, `character_states`, `props`, `reference_assets`, `storyboard_assets`, `generation_jobs`, `generation_attempts`, `qc_reports`, `approval_records`, `render_jobs`, `artifact_manifest`, `stage_states`, `dependency_edges`) inside an atomic transaction tracked by `schema_migrations`.
  - Lossless rollback verified (`test_baseline_db_migration_preserves_all_legacy_data_and_creates_backup` and `test_migration_rollback_and_online_backup_restore` in [tests/test_v3_foundation.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_foundation.py)): `rollback_migration(target_version=0)` drops V3 tables cleanly (`current_version=0`) with zero loss of v1.0 rows and `PRAGMA integrity_check = ok`.

---

## 4. Legacy Web UI & Regression Suite Preservation

- **DOM, Palette & Syntax Compatibility:** [studio/web/index.html](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/web/index.html), [studio/web/style.css](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/web/style.css), and [studio/web/app.js](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/web/app.js) preserve all 4 legacy navigation views, legacy DOM IDs, Vietnamese UI copy, and all 8 dark-theme CSS hex palette tokens alongside the additive `#nav-btn-v3` (`#view-v3`) 10-workspace Studio 3.0 view.
- **Automated Legacy Verification:**
  - `node --check studio/web/app.js` exits `0`.
  - `tests/test_e2e_server.py::test_web_ui_html_css_palette_dom_ids_and_node_js_syntax` verifies all HTML DOM selectors, CSS palette colors, Vietnamese UI labels, and JS syntax.
  - All 6 pre-V3 / hardening test suites (`test_core_upgrades.py`, `test_dramaturgy_and_postprod.py`, `test_e2e_server.py`, `test_flow_hardening_5bugs.py`, `test_industrial_upgrades.py`, `test_mcp_and_flow.py` — 52 test cases total including baseline 46 + Flow 5-bug hardening) pass inside the final full-suite run (`101 passed in 544.31s (0:09:04)`) without modification on `upgrade/v3.0`. See [TEST_RESULTS.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/TEST_RESULTS.md) for the complete post-hotfix run results.
