# Flow Film Studio 3.0 — Final Upgrade Report

**Date:** 2026-11-19  
**Repository:** `c:\Users\Admin\Desktop\clone app\flow_film_studio`  
**Active Branch:** `upgrade/v3.0` (`HEAD` at `ba7d7f07503f1bf7cee44bdb3442bdc7b8e886bb`, plus uncommitted Milestone 7 acceptance test & release docs)  
**Baseline Branch / Commit:** `main` @ `e2dc491ec65276431ad567f5f78ebd848f4c0c18`  
**Offline Verification Status:** All **101** automated tests (`52` pre-V3/hardening + `49` V3/acceptance) and `node --check studio/web/app.js` pass in offline/Mock Mode (`mode="mock"`, 0 credits). **Live Google Flow Web, Veo 3.1 / Omni 1.2 Flash, Imagen 3, live VLM semantic inspection, and real Veo speech ASR benchmarks were NOT executed offline** — therefore this release is certified **offline/Mock-verified only** and **must NOT** be considered production-verified on live Google Flow.

> [!IMPORTANT]
> **Mock Mode Boundary (`fix.txt` L683 & L801):** Passing the 2-minute Short Film Mock E2E and all 101 `pytest` tests verifies Flow Film Studio 3.0's orchestration, relational database, quality gates, FFmpeg/FFprobe post-production, API security, crash recovery, and UI bindings in deterministic offline mode. **Mock Mode does NOT validate live Google Flow Web DOM interactions, Veo/Imagen generation output quality, or real Google account authentication/quota flows.**

---

## 1. Pre-Existing Features (`v1.0` Baseline)

The following `v1.0` capabilities existed prior to commit `e2dc491e` and remain intact and backward compatible (see [BASELINE_AUDIT.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/BASELINE_AUDIT.md) and [BACKWARD_COMPATIBILITY.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/BACKWARD_COMPATIBILITY.md)):

- **Local Launcher & Server (`main.py`, `run_studio.bat`, `studio/server.py`, `studio/events.py`):** Single-instance port scanning (`find_available_port`), Windows Chromium `--app=` window launch, headless `--no-ui` and `--mock` CLI flags, Starlette ASGI server with 54 legacy `/` and `/api/...` routes, SSE `/api/events` fanout (`EventHub`), `_LocalOriginGuardMiddleware` loopback/Origin/CSRF checks, `_validate_media_path` confinement to `OUTPUT_DIR`, and masked `gemini_api_key` responses.
- **5-Step Legacy Film & Series Pipelines (`studio/film_service.py`, `studio/series_service.py`):** Classic `("script", "refs", "frames", "clips", "render")` production flow (`run_pipeline`), multi-episode shared vault (`00_nhan_vat_dao_cu/`), cross-episode `voiceprints.json` blending, opening recap cards, and shared BGM harvesting.
- **Dramaturgy & Audio/Visual DSP (`studio/dramaturgy.py`, `studio/speech_qc.py`, `studio/visual_qc.py`, `studio/foley.py`, `studio/screen_inserts.py`):** Vietnamese pronoun casting (`cast_voices`, `clean_address_table`, `address_lint`), 180-degree scene side locks (`scene_sides`), YIN F0 + 24-band voiceprint cosine acoustic QC, 320px 5-frame motion L1 check, procedural NumPy stereo SFX, and Pillow/FFmpeg UI overlays.
- **Browser & Queue Infrastructure (`studio/mcp_devtools.py`, `studio/google_flow.py`, `studio/queue_service.py`, `studio/db.py`):** Chrome DevTools MCP stdio JSON-RPC 2.0 client (`Content-Length` & NDJSON framing, `127.0.0.1` debug binding), Google Flow/Gemini controller (`mock` / `gemini_api` / `mcp`), SQLite WAL persistence across 7 legacy tables (`app_settings`, `series`, `films`, `shots`, `flow_accounts`, `gen_quota_log`, `studio_queue`), `DiskGuard`, `NetWatch`, and `clean_temp_cache`.
- **Legacy Standalone Post-Production Scripts & Baseline Output:** [studio/assemble_v2.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/assemble_v2.py) and [studio/assemble_v3.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/assemble_v3.py) remain untouched as legacy scripts; pre-existing rendered project `output/001_biet_truoc_gio_chay/` (`88` files, `biet_truoc_gio_chay_master.mp4 == _master_v3.mp4` @ `87.911s`) remains untouched on disk.

---

## 2. Upgraded Features (`v1.0 -> v3.0`)

- **Database Engine & Config (`studio/db.py`, `studio/config.py`):**
  - `_init_schema()` now performs an automatic verified pre-migration online backup (`_maybe_backup_before_migration`) before executing `apply_migrations()`.
  - Added atomic file writes (`atomic_write_bytes`, `atomic_write_text`, `atomic_write_json` via temp file + `flush` + `os.fsync` + `os.replace`), transient SQLite lock/busy retries (`retry_on_db_lock` / `run_with_db_lock_retry`), `backup_to`/`restore_from`, and thread-safe CRUD for all 18 V3 relational tables.
  - Added additive V3 `DEFAULT_SETTINGS` (`pipeline_mode`, `loudness_platform`, `loudness_target_lufs`, `include_title_card`, `include_narrative_cards`, `strict_v3_single_account`) and `V3_STAGES`/`V3_STATUSES`/`V3_PIPELINE_MODES` while preserving 100% of `v1.0` defaults and selectors.
- **Dramaturgy & Dialogue Rules (`studio/dramaturgy.py`):**
  - Additive helpers: `count_speech_words`, `estimate_speech_duration_sec`, `suggest_shot_camera_specs`, `adaptive_story_budget`, and `lint_vietnamese_dialogue_naturalness` (+323 lines, zero breaking changes).
- **Google Flow & MCP Hardening (`studio/google_flow.py`, `studio/mcp_devtools.py`):**
  - Added `FlowQuotaLimitError` classification and `allow_quota_rotation: bool = True` parameter (`allow_quota_rotation=False` strictly enforced in V3 mode so quota/rate errors halt immediately as `BLOCKED` without rotating accounts).
  - Integrated concurrent 5-bug Flow popover/upload hardening (`_read_video_popover_state`, `_evaluate_popover_mismatches`, `_configure_and_verify_video_popover`, `_upload_refs_to_flow`, `_verify_pre_generate_guard`) verified by [tests/test_flow_hardening_5bugs.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_flow_hardening_5bugs.py).
  - Updated `_mark_preferences_clean_exit` in `studio/mcp_devtools.py` to skip rewriting `Default/Preferences` when Chrome `lockfile`/`SingletonLock` exists or the profile already has `exit_type == "Normal"` and `exited_cleanly is True`.
- **Post-Production Pipeline (`studio/postprod.py`):**
  - Replaced single-pass `-16 LUFS` loudnorm with true 2-pass EBU R128 `loudnorm` (`print_format=json` + linear pass 2) and configurable `LOUDNESS_PRESETS` (`youtube`: `-14.0`, `broadcast_ebu`: `-23.0`, `cinema`: `-24.0`, `podcast_legacy`: `-16.0`) via `resolve_loudness_settings`.
  - Made title cards (`include_title_card`) and narrative cards (`include_narrative_cards`) explicitly configurable instead of forced; added `validate_shot_qc_gate` (`QCGateError`), 24fps frame-accurate normalization (`-video_track_timescale 90000`), `manifest_out_path` JSON timeline export, and atomic temp-file + `os.replace()` writes for MP4/SRT/manifest.
- **Orchestration, Series, Queue & API (`studio/film_service.py`, `studio/series_service.py`, `studio/queue_service.py`, `studio/server.py`):**
  - `FilmStudioService`: Added full 10-stage V3 orchestration (`run_stage_v3`, `run_pipeline_v3`, `get_v3_overview`, `validate_master_v3`, `resume_film_v3`, etc.) alongside legacy `run_pipeline`.
  - `SeriesStudioService`: Extended in-place with V3 Episode Bibles, persistent cast sync, per-episode `character_states`, `track_relationship_progression_v3`, `track_cliffhanger_v3`, and `validate_cross_episode_continuity_v3`.
  - `StudioQueueService`: Fixed Windows NTFS sub-microsecond timestamp comparison bug in `clean_temp_cache` (`if float(min_age_sec) > 0.0 and (now - st.st_mtime) < float(min_age_sec):` at `L178`, originally `L144`); added `preflight_disk_space` (`DiskSpaceError`), `recover_orphaned_jobs`, mid-job `waiting_network` pause & auto-resume, `cancel_job`, and idempotent `resume_job`.
  - `studio/server.py`: Added 29 `/api/v3/...` endpoints under `_LocalOriginGuardMiddleware`, startup `recover_orphaned_jobs()`, strict `_validate_backup_path` (confined to `backups/` and `data/backups/`), and `_check_sqlite_integrity` prior to restore.
- **Web UI 3.0 (`studio/web/index.html`, `studio/web/style.css`, `studio/web/app.js`):**
  - Added `#nav-btn-v3` and `#view-v3` containing 10 Studio 3.0 workspaces matching the Chưởng Thiên Huyền Lục 3D theme while keeping all 4 legacy views, legacy DOM IDs, Vietnamese copy, and 8 mandatory hex colors intact (`28` `/api/v3/...` bindings, `0` missing DOM selectors).

---

## 3. Newly Added Features (`v3.0`)

1. **Versioned Migration Engine ([studio/migrations.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/migrations.py)):** `schema_migrations` registry, atomic transactional `V001_v3_foundation` adding 18 FK-linked V3 tables (`film_versions`, `acts`, `sequences`, `locations`, `scenes`, `characters`, `character_states`, `props`, `reference_assets`, `storyboard_assets`, `generation_jobs`, `generation_attempts`, `qc_reports`, `approval_records`, `render_jobs`, `artifact_manifest`, `stage_states`, `dependency_edges`), `migrate_database`, `rollback_migration`, `backup_sqlite_db`, and `verify_schema_integrity`.
2. **10-Stage State Machine ([studio/state_machine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/state_machine.py)):** Enforces `stage_01_concept`..`stage_10_final_master` × 7 statuses (`NOT_STARTED`, `IN_PROGRESS`, `BLOCKED`, `NEEDS_REVIEW`, `APPROVED`, `COMPLETED`, `FAILED`), blocks system actors from setting `APPROVED` (strict `COMPLETED` vs `APPROVED` separation), maps legacy 5 steps, and configures `short_film`, `feature_film`, and `series` modes (`PIPELINE_MODE_CONFIGS`).
3. **Artifact Manifest & Selective Invalidation DAG ([studio/dependency_graph.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dependency_graph.py)):** SHA-256 `ArtifactManifest` tracking `unique_id`, `project_id`, `source_version`, `file_path`, `content_hash`, `generation_settings_json`, `validation_status`, `dependency_refs_json`, magic-byte `detect_file_mime()`, and cycle-checked `mark_dirty_downstream` selective invalidation.
4. **Story & Script Engine — Stages 01–03 ([studio/story_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/story_engine.py)):** `ConceptDesigner` (12 mandatory fields + human lock gate blocking Stage 02+ until locked), `ScriptDeveloper` (adaptive short/feature/series arcs, 11 narrative beats, 13-field Character Bible, 10-criteria Story QC without single-score auto-approval), and `ScriptBreakdownEngine` (`acts -> sequences -> scenes -> shots` with 19 V3 shot fields and dynamic non-8s `allocate_shot_durations`).
5. **Visual Pre-Production Engine — Stages 04–06 ([studio/preprod_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/preprod_engine.py)):** `CharacterWorldManager` (locks + per-scene/per-shot `character_states` + selective dirty marking), `StoryboardPlanner` & `evaluate_storyboard_qc` (13 mandatory fields, negative no-grid/no-border/no-text prompt rules, 8 QC criteria, isolated single-shot edit/approval), and `ReferenceFrameRegistry` (versioned hashes, Pillow `probe_image_health` tolerant of WebP-in-`.png`, and skip-if-approved-unchanged `needs_regeneration`).
6. **Generation Engine — Stage 07 ([studio/generation_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/generation_engine.py)):** `MODEL_CAPABILITIES` contract (`veo_3_1`, `omni_1_2_flash`, `imagen_3`, `mock_veo`), pre-submission capability checks, `idempotency_key` deduplication, per-attempt prompt provenance, bounded backoff retries -> `NEEDS_REVIEW`, FFprobe stream verification, and `allow_quota_rotation=False` halt (`BLOCKED`).
7. **Multimodal QC Engine — Stage 08 ([studio/multimodal_qc.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/multimodal_qc.py)):** Layered 11-criteria Visual QC (`temporal_flicker`, `unwanted_deformation` via MAD + scene cuts, `blackdetect`, duration/geometry, coarse action alignment) + 8-criteria Dialogue QC, explicit `unverified_checks` reporting when VLM/ASR/lip-sync callbacks are absent, `QCDecisionEngine` (`PASS`/`WARN`/`FAIL`/`NEEDS_REVIEW`), and Stage 09 master gate blocking `FAIL` clips unless human `EXCEPTION_OVERRIDE` is logged in `approval_records`.
8. **Final Master Validator — Stage 10 ([studio/master_validator.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/master_validator.py)):** 16-check real `ffprobe`/`ffmpeg` gate (`STAGE10_CHECK_NAMES`: existence, size, streams, video codec, resolution, fps, aspect ratio, positive duration, audio stream, `.srt`/`.ass` subtitle cues, scene order, shot coverage, duration delta, `blackdetect`/`silencedetect` allowing `<=1.6s` edge fades, `ebur128`/`volumedetect` loudness & clipping, `ffmpeg -v error` full decode), outputting `COMPLETED` (`requires_human_approval=True`) separately from `APPROVED`.

---

## 4. Incomplete, Optional, or Unverified-Live Items

| Item | Current State | Impact / Boundary |
| --- | --- | --- |
| **Live Google Flow Web (`veo_3_1`, `omni_1_2_flash`) & Imagen 3** | Not executed during upgrade/acceptance | Live DOM stability on `labs.google/fx/tools/flow`, real video generation latency, and real Veo audio/video output remain unverified live. |
| **Live Chrome DevTools MCP (`chrome-devtools-mcp@latest`) & Auth/Quota Flows** | Only fake stdio MCP / `_SimulatedFlowMcp` tested | Real Chrome 9222 attachment and live Google account `FlowAuthRequiredError` / `FlowQuotaLimitError` pauses were not run on live accounts. |
| **VLM Semantic Visual Inspection & Lip-Sync Verifier** | Optional external callbacks (`vlm_inspector=None`, `lip_sync_verifier=None`) | Stage 08 cannot semantically verify face identity, wardrobe, prop consistency, or lip-sync from raw pixel DSP alone; these checks are truthfully logged in `unverified_checks`. |
| **Live `faster-whisper` ASR Benchmark on Real Speech** | Package installed locally; default `qc_asr_mode="acoustic"` | Acceptance tests explicitly simulated `faster_whisper` absence to verify `unverified_checks` honesty; actual Vietnamese Whisper transcription accuracy on live Veo speech clips was not benchmarked. |
| **Live Gemini API & 90-Min Feature FFmpeg Render** | Not executed live / full 90-min render | `gemini_api` live network generation and 90-minute wall-clock FFmpeg feature assembly were not executed (structural `feature_film` Stage 02/03 pacing & batching covered in unit tests). |
| **Packaging Manifest vs Environment Drift** | `requirements.txt` & `pyproject.toml` list `imageio-ffmpeg>=0.4.9` | Active Python env lacks `imageio_ffmpeg` (uses Kdenlive `ffmpeg.exe`/`ffprobe.exe`), while `faster_whisper`, `scipy`, and `cv2` are installed locally without being listed in `requirements.txt`. `APP_VERSION` in `studio/config.py:11` / `pyproject.toml:7` remains `"1.0.0"`. |
| **Legacy Standalone Scripts (`assemble_v2.py`, `assemble_v3.py`)** | Retained untouched from `v1.0` | Film-#1-specific scripts with 0 automated tests; superseded for general use by upgraded `studio/postprod.py` + `studio/master_validator.py`. |

---

## 5. Tests Actually Executed (Verbatim Counts & Metrics)

All tests below executed in **offline / Mock Mode (`mode="mock"`, 0 live Google Flow calls, 0 credits)** on branch `upgrade/v3.0` at final code commit `ba7d7f07503f1bf7cee44bdb3442bdc7b8e886bb` (see [TEST_RESULTS.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/TEST_RESULTS.md) for full breakdown):

| Check | Exact Command | Exact Observed Result |
| --- | --- | --- |
| Targeted Acceptance E2E | `pytest -q tests/test_v3_acceptance_e2e.py` | `3 passed in 204.59s (0:03:24)` (`0` failed, `0` skipped) |
| Verbose Acceptance E2E + FFprobe | `pytest -v -s tests/test_v3_acceptance_e2e.py` | `3 passed in 209.34s (0:03:29)` |
| **Full Regression + V3 Suite** | `pytest -q` | **`101 passed in 544.31s (0:09:04)`** (`52` pre-V3/hardening + `49` V3 across 13 files; `0` failed, `0` skipped) |
| Frontend JS Syntax | `node --check studio/web/app.js` | Exit code `0` |

### 2-Minute Short Film Mock E2E FFprobe & Stage Verification (`minutes=2.0`)
- **Journey Covered (`test_v3_acceptance_2min_short_film_full_journey_mock_e2e`):** Idea -> Stage 01 Concept Design & Lock (`409 CONCEPT_NOT_LOCKED` before lock) -> Stage 02 Script + 10-criteria Story QC (`single_score_auto_decision=False`, `score=None`, human approval) -> Stage 03 Breakdown (`30` shots across `3` scenes, flexible non-8s durations) -> Stage 04 World Bible + dynamic per-scene `character_states` -> Stage 05 Storyboard + isolated single-shot edit (`version=2`) & approval -> Stage 06 Ref/Frame Registry (`needs_regeneration=False`, `0` redundant `generate_image`) -> Stage 07 Video Gen (idempotency deduplication + `allow_quota_rotation=False`) -> Stage 08 Multimodal QC (`unverified_checks` explicitly recording `wrong_dialogue`, `pronunciation`, `lip_synchronization` when `faster_whisper` absent) -> Stage 09 Post-Production (`youtube` `-14.0` LUFS 2-pass `loudnorm`, `include_title_card=False`, `include_narrative_cards=False`, atomic swap, `render_manifest.json`) -> Stage 10 `validate_final_master` (`16/16` checks -> `COMPLETED`) -> separate Human Sign-Off (`APPROVED`; system actor blocked `403`).
- **Real `ffprobe` & `ffmpeg -v error` Metrics on Mock Master (`chiec_dong_ho_giua_con_mua_final.mp4`):**
  - `duration_sec`: `133.9` | `size_bytes`: `5,435,875`
  - `video_codec`: `h264` | `resolution`: `1280x720` | `pix_fmt`: `yuv420p` | `avg_frame_rate`: `24/1`
  - `audio_codec`: `aac` | `sample_rate`: `44100` | `channels`: `2`
  - `decode_returncode`: `0` (`decode_stderr`: `""`), accompanied by valid `.srt` cues.
- **Additional Acceptance Suites Verified:** `test_v3_acceptance_series_mode_continuity_recap_and_cliffhanger` (2-episode Series Mode continuity, persistent cast, relationship progression, recap, cliffhanger) and `test_v3_acceptance_security_and_reliability_matrix` (all 8 security/reliability threat vectors; see [SECURITY_REVIEW.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/SECURITY_REVIEW.md)).

---

## 6. Tests NOT Executed

1. **Live Google Flow Web Generation (`Veo 3.1`, `Omni 1.2 Flash`, `Imagen 3`):** Zero live submissions ran against `https://labs.google/fx/tools/flow`. Mock Mode synthesizes local media via Pillow/FFmpeg and **does NOT validate live Google Flow behavior**, DOM selectors under UI updates, upload drag-drop/crop timing on real Chrome, or remote download latency.
2. **Live Google Account Auth / CAPTCHA / Quota Flows:** No live browser sign-in, 2FA/CAPTCHA challenge (`FlowAuthRequiredError`), or real Google quota exhaustion (`FlowQuotaLimitError`) occurred against live Google servers.
3. **Live VLM Semantic Inspection & Live `faster-whisper` ASR Speech Accuracy:** No live VLM vision model evaluated character face/costume continuity on real AI-generated frames, and no live Whisper transcription benchmark ran against real generated Vietnamese speech audio.
4. **Live Gemini API Story Generation & Full-Length 90-Minute Feature Render:** No live `gemini_api` calls and no multi-hour 90-minute FFmpeg master encode were executed.

---

## 7. Residual Risks & Mitigations

| Risk | Severity | Mitigation |
| --- | --- | --- |
| **Live Google Flow Web UI / Selector Drift** | High (when live) | `flow_selectors` remain editable in UI/DB (`DEFAULT_FLOW_SELECTORS`); 5-bug popover/chip guard (`_verify_pre_generate_guard`) blocks generation before spending credits if model/resolution/mode/outputs/chips mismatch; run a 1-shot live smoke check with UID Inspector before batching. |
| **Offline VLM & Lip-Sync Absence** | Medium | `evaluate_visual_qc_v3` and `evaluate_dialogue_qc_v3` surface unverified checks openly in `unverified_checks` and UI Clip QC pills rather than faking passes; human review in `#v3-ws-qc` and `#v3-ws-master` remains required. |
| **Config Default vs Postprod Loudness Preset Mismatch (`youtube`)** | Low | [studio/config.py#L131-L160](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/config.py#L131-L160) defines `LOUDNESS_PLATFORM_TARGETS["youtube"] = -16.0` and `DEFAULT_SETTINGS["loudness_target_lufs"] = -16.0`, whereas [studio/postprod.py#L40-L45](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/postprod.py#L40-L45) defines `LOUDNESS_PRESETS["youtube"] = -14.0` (used by `/api/v3/models` and `resolve_loudness_settings(loudness_platform="youtube")`). Explicitly select `loudness_target_lufs=-14.0` (or clear `loudness_target_lufs`) in render options when targeting YouTube `-14 LUFS`. |
| **Runtime Package & Manifest Drift** | Low | Active Windows host supplies FFmpeg/FFprobe via Kdenlive while `imageio_ffmpeg` is missing and `faster_whisper`/`scipy`/`cv2` are present outside `requirements.txt`. Document environment setup or align `pyproject.toml`/`requirements.txt` in a follow-up packaging pass. |
| **Legacy Film #1 `.png`-Named WebP Assets** | Low | `probe_image_health` and `detect_file_mime` validate real magic bytes (accepting valid WebP inside `.png`), avoiding breakage for `output/001_biet_truoc_gio_chay/`. |

---

## 8. Operations Guide (Studio 3.0)

### 8.1 Launching Locally on Windows
- **Standard UI Launch (Chrome/Edge `--app` window on `127.0.0.1:8877`):** Double-click [run_studio.bat](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/run_studio.bat) or run `python main.py`.
- **Offline Mock Mode (Zero Credits / Zero Browser Automation):**
  ```powershell
  python main.py --mock
  ```
- **Headless Server Mode (API + Web UI served without auto-opening browser):**
  ```powershell
  python main.py --host 127.0.0.1 --port 8877 --no-ui --mock
  ```
  *(Note: `main.py` binds exclusively to loopback; `0.0.0.0` is normalized to `127.0.0.1` in `find_available_port`.)*

### 8.2 Operating Modes (`Mock` vs `Chrome DevTools MCP` vs `Gemini API`)
- **Mock Mode (`mode="mock"`):** Generates deterministic local images/clips via Pillow & FFmpeg for testing all 10 stages (`Stage 01 -> Stage 10`), Series Mode, UI workflows, and crash recovery offline.
- **Chrome DevTools MCP Mode (`mode="mcp"`):**
  1. Open **⚡ Google Flow · Chrome DevTools MCP** and click **1. Mở Chrome Đăng Nhập Google Flow** (launches Chrome with isolated `data/chrome_profile` bound strictly to `127.0.0.1:9222`). Sign in manually in the browser window; Studio never bypasses login or CAPTCHAs.
  2. Click **2. Kết Nối Chrome DevTools MCP** (`npx -y chrome-devtools-mcp@latest --browserUrl http://127.0.0.1:9222`).
  3. Click **3. Quét Snapshot Trang Flow (UID Inspector)** to verify live DOM selectors before generating.
- **Studio 3.0 10-Stage Workflow (`Studio 3.0 (10 Giai Đoạn)` tab):**
  - Select pipeline mode (`short_film`, `feature_film`, or `series`), design and explicitly **Lock Concept** (Stage 01) before Stages 02–10 run.
  - Review Story QC (Stage 02), Breakdown & flexible durations (Stage 03), Character/World Bible & per-scene `character_states` (Stage 04), Storyboard single-shot edits/approvals (Stage 05), Reference/Frame health (Stage 06), capability-checked Generation Queue (Stage 07, single-account V3 mode `allow_quota_rotation=False`), Multimodal Clip QC + `select-take` / `EXCEPTION_OVERRIDE` (Stage 08), Post-Production loudness/card toggles (Stage 09), and Stage 10 16-check Master Validation (`COMPLETED`) followed by separate human director sign-off (`APPROVED`).

### 8.3 Backup, Orphan Recovery & Restore
- **Automatic Startup Recovery:** `create_app()` invokes `queue_svc.recover_orphaned_jobs()` at boot to clear crashed `running`/`IN_PROGRESS` states and leftover `.tmp.mp4` files.
- **Online SQLite Backup/Restore via Studio 3.0 UI/API:** Open **Error & Recovery Center** (`#v3-ws-recovery`) or call `POST /api/v3/backup` and `POST /api/v3/recovery/restore` (strictly scoped to `backups/` and `data/backups/`, checking `PRAGMA integrity_check == 'ok'` before restoring and creating a safety snapshot in `data/pre_restore_backups/`).
- **Pre-Upgrade Verified Snapshots on Disk:** Both `backups/pre_v3_baseline/flow_studio_baseline.db` and `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db` preserve the exact `v1.0` DB state (`229,376` bytes, SHA-256 `0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79`).

---

## 9. Rollback Guide Summary & Pointer

Full verified rollback procedures are maintained in [docs/upgrade_3_0/ROLLBACK_GUIDE.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/ROLLBACK_GUIDE.md):
- **Code Rollback (`Git`):** Non-destructively switch to `v1.0` baseline via `git checkout main` (expected SHA `e2dc491ec65276431ad567f5f78ebd848f4c0c18`), or reset `upgrade/v3.0` to `e2dc491e` (or any V3 milestone commit `37728e1c`, `e5ba7d3d`, `48fdaa0c`, `62148464`, `b73e32d3`, `ba7d7f07`). **Never run `git clean -fdx`** (which would delete gitignored `data/`, `backups/`, and `output/`).
- **Schema Rollback (`V001 -> v0`):** While `studio/migrations.py` is checked out and the server is stopped, run `rollback_migration("data/flow_studio.db", target_version=0)` to drop the 18 V3 tables atomically while keeping all 7 legacy tables and rows intact.
- **Database Backup Restore (`sqlite3.Connection.backup()`):** Stop the server, verify SHA-256 `0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79` and `PRAGMA integrity_check == 'ok'`, snapshot the current DB, and restore online from `backups/pre_v3_baseline/flow_studio_baseline.db` or `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db`.
