# Flow Film Studio 3.0 — Quality Gates & Decision Engine

**Branch:** `upgrade/v3.0`  
**Audit Scope:** Stage 01–10 quality gates, domain QC engines, hard blocks, exception overrides, and strict separation between technical completion (`COMPLETED`) and human artistic approval (`APPROVED`).

---

## 1. Core Architectural Principle: Technical Gate vs. Artistic Approval

Flow Film Studio 3.0 enforces a strict separation across [studio/state_machine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/state_machine.py) and every stage engine:

1. **Automated checks may never self-approve art or final delivery.** `_SYSTEM_ACTORS` (`auto`, `bot`, `pipeline`, `system`, `worker`) are rejected (`PermissionError` → HTTP `403` on `/api/v3/films/{id}/approvals`, `InvalidTransitionError` → HTTP `400` on `/api/v3/films/{id}/concept/lock`) whenever they attempt to transition a stage to `APPROVED`.
2. **Stage statuses (`V3_STATUSES`):** `NOT_STARTED`, `IN_PROGRESS`, `BLOCKED`, `NEEDS_REVIEW`, `APPROVED`, `COMPLETED`, `FAILED`.
3. **No single opaque numeric pass score:** Story QC explicitly outputs `single_score_auto_decision = False` and `score = None` so technical rule compliance never silently certifies creative/narrative merit.

---

## 2. Stage-by-Stage Gate Matrix (Stages 01–10)

| Stage | Module / Gate Function | Automated Technical Outcome | Human Gate / Approval Requirement |
| --- | --- | --- | --- |
| `stage_01_concept` | `ConceptDesigner` ([studio/story_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/story_engine.py)) | Validates 12 mandatory `CONCEPT_REQUIRED_FIELDS` | Explicit human lock via `POST /api/v3/films/{id}/concept/lock` → `APPROVED`. Stages 02+ block with HTTP `409` (`CONCEPT_NOT_LOCKED`) until locked. |
| `stage_02_script` | `ScriptDeveloper`, `evaluate_story_qc` ([studio/story_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/story_engine.py)) | Evaluates 10 `STORY_QC_CRITERIA`; always leaves `verdict = "NEEDS_REVIEW"`, `artistic_approved = False`, `requires_human_approval = True` | Human director grants `APPROVED` via `POST /api/v3/films/{id}/approvals`. |
| `stage_03_breakdown` | `ScriptBreakdownEngine`, `allocate_shot_durations` ([studio/story_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/story_engine.py)) | Enforces hierarchy (`acts -> sequences -> scenes -> shots`), 19 `SHOT_V3_FIELDS`, dynamic non-8s durations within `MODEL_CAPABILITIES` bounds, and `timeline_totals` reconciliation | Supports human review/approval (`supports_human_approval=True`). |
| `stage_04_world_bible` | `CharacterWorldManager` ([studio/preprod_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/preprod_engine.py)) | Validates character identity/costume/voice fields, location lighting variants, per-scene/shot `character_states`, and DAG dirty propagation | Locks character identity/costume/face/hair/voice references + human stage approval. |
| `stage_05_storyboard` | `StoryboardPlanner`, `evaluate_storyboard_qc` ([studio/preprod_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/preprod_engine.py)) | Checks 13 `STORYBOARD_MANDATORY_FIELDS`, clean single-frame `16:9`/`9:16` prompt rules (no gridlines/borders/baked text), and 8 `STORYBOARD_QC_CRITERIA` (`FAILED` on violations) | Per-shot editing (`PUT /api/v3/films/{id}/storyboard/{shot_id}`, isolated `version` increment) + human per-shot / stage `APPROVED`. |
| `stage_06_refs_frames` | `ReferenceFrameRegistry`, `probe_image_health` ([studio/preprod_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/preprod_engine.py)) | Pillow `verify()` + `load()` magic-byte check (supports WebP payloads inside `.png`; rejects 0-byte/truncated/corrupt), lighting consistency, SHA-256 `artifact_manifest`, and skip-approved-unchanged guard (`needs_regeneration`) | Optional per-ref human `APPROVED` via `approvals` (`ref_id`), locking asset from redundant regeneration when prompt/settings/input hashes match. |
| `stage_07_video_gen` | `GenerationJobRunner`, `validate_model_capability`, `probe_media_streams` ([studio/generation_engine.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/generation_engine.py)) | Pre-submission model validation (`veo_3_1`, `omni_1_2_flash`, `imagen_3`, `mock_veo`), `idempotency_key` deduplication, FFprobe `validate_clip_metadata`, `allow_quota_rotation=False` (`BLOCKED` on auth/quota), bounded retries → `NEEDS_REVIEW` | `supports_human_approval=False`; failed/exhausted jobs surface as `NEEDS_REVIEW` or `BLOCKED` for operator intervention. |
| `stage_08_multimodal_qc` | `evaluate_visual_qc_v3`, `evaluate_dialogue_qc_v3`, `QCDecisionEngine` ([studio/multimodal_qc.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/multimodal_qc.py)) | Evaluates 11 visual + 8 dialogue criteria; emits `PASS` \| `WARN` \| `FAIL` \| `NEEDS_REVIEW` plus explicit `unverified_checks` | Hard-blocks `FAIL` clips from Stage 09 unless human actor records `EXCEPTION_OVERRIDE` via `grant_qc_override` (`/approvals`). |
| `stage_09_postprod` | `validate_shot_qc_gate`, `assemble_film_mp4` ([studio/postprod.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/postprod.py)) | Pre-render QC gate (`QCGateError`), scene order & shot coverage validation, configurable 2-pass `loudnorm` (`LOUDNESS_PRESETS`), opt-in/out title/narrative cards, atomic `.tmp.mp4` swap, and `render_manifest.json` | `supports_human_approval=False`; hands off rendered master + manifest + `.srt` directly to Stage 10. |
| `stage_10_final_master` | `validate_final_master` ([studio/master_validator.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/master_validator.py)) | 16 real `ffprobe`/`ffmpeg` checks (`STAGE10_CHECK_NAMES`); all 16 pass → `COMPLETED` (never `APPROVED`); any check fail → `FAILED` (blocks completion & approval) | Strict human approval gate (`PENDING_HUMAN_APPROVAL` → director grants `APPROVED`). |

---

## 3. Domain QC Specifications

### 3.1 Stage 02 Story QC (`STORY_QC_CRITERIA` — 10 Criteria)
`evaluate_story_qc` evaluates:
1. `causal_logic`
2. `character_consistency`
3. `motivation`
4. `conflict`
5. `pacing`
6. `duration_match`
7. `internal_contradictions`
8. `setup_payoff_balance`
9. `twist_logic`
10. `natural_vietnamese_dialogue`

- Structural/causal checks flag missing setup/payoff links, contradictory character/timeline states, pacing/duration imbalances, or unnatural Vietnamese dialogue (`lint_vietnamese_dialogue_naturalness` in [studio/dramaturgy.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dramaturgy.py)).
- Regardless of `technical_passed=True`, `evaluate_story_qc` returns `verdict="NEEDS_REVIEW"`, `score=None`, `single_score_auto_decision=False`, and `requires_human_approval=True` so a human reviewer explicitly signs off before downstream breakdown/pre-production.

### 3.2 Stage 05 Storyboard QC (`STORYBOARD_QC_CRITERIA` — 8 Criteria)
`evaluate_storyboard_qc` validates every storyboard shot across:
`character_match`, `location_match`, `camera_angle`, `composition`, `props`, `movement_direction`, `continuity`, `script_alignment`.

- Enforces single-frame prompt hygiene via `check_storyboard_prompt_rules` (forbids multi-panel grids, borders, and baked subtitle/caption text; enforces target `16:9`/`9:16` framing).
- Verifies shot framing, lighting/time-of-day compatibility, active `character_states` (costume/injury/lighting shifts from Stage 04), and prop presence.
- Editing a single shot via `PUT /api/v3/films/{id}/storyboard/{shot_id}` updates and increments `version` solely on the edited shot without resetting untouched shots.

### 3.3 Stage 08 Multimodal Visual & Dialogue QC (`studio/multimodal_qc.py`)

#### Visual QC (`VISUAL_CRITERIA` — 11 Criteria)
`character_identity`, `facial_stability`, `costume_consistency`, `object_consistency`, `scene_continuity`, `motion_quality`, `temporal_flicker`, `unwanted_deformation`, `camera_movement`, `shot_composition`, `action_alignment`.
- Preserves legacy `evaluate_clip_motion_qc` signals (`min_motion_delta=10.0`, `min_step_delta=5.0`, `num_samples=5`) while adding dense-frame temporal flicker measurement, MAD-spike + FFmpeg `scdet` unwanted deformation/jump-cut detection, `blackdetect`, duration alignment, and target resolution/aspect-ratio checks.
- **Explicit unverified reporting:** When no `vlm_inspector` semantic callback is supplied (or `is_mock=True` deterministic synthetic frames are used), semantic checks (`character_identity`, `facial_stability`, `costume_consistency`, `object_consistency`, etc.) are explicitly listed in `unverified_checks` + `unverified_details` instead of pretending to pass.

#### Dialogue / Audio QC (`DIALOGUE_CRITERIA` — 8 Criteria)
`missing_dialogue`, `wrong_dialogue`, `stray_speech`, `speaker_identity`, `pronunciation`, `voice_consistency`, `dialogue_timing`, `lip_synchronization`.
- Wraps `evaluate_clip_speech_qc` ([studio/speech_qc.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/speech_qc.py)) for mute/silence detection, gender F0 range validation, stray-speech checks, and speaker voiceprint consistency.
- **Zero-falsification guarantee on ASR/lip-sync:** When `asr_mode != "faster_whisper"`, when `importlib.util.find_spec("faster_whisper")` returns `None`, when no `asr_transcriber` exists, or when no `lip_sync_verifier` is provided (`is_mock=True` included), `wrong_dialogue`, `pronunciation`, and `lip_synchronization` are explicitly recorded under `unverified_checks` with human-readable reasons in `unverified_details`.

#### `QCDecisionEngine` Outcomes & Master Block
- `QCDecisionEngine.decide(visual_report, dialogue_report, *, retries_exhausted=False, require_all_verified=False, subjective_review_required=False)` outputs:
  - `PASS`: All verified checks pass and no unverified/subjective hold applies (or `WARN` allowed when non-blocking unverified checks exist).
  - `WARN`: Non-critical warnings or unverified optional semantic/ASR checks under `require_all_verified=False`; eligible for assembly with warnings surfaced in Stage 08 overview.
  - `FAIL`: Hard defect detected (e.g., missing/truncated audio, stray speech, duration mismatch, static freeze, unwanted cut/flicker, wrong resolution/aspect ratio, black frames). Hard-blocked from Stage 09 (`can_include_in_master` returns `False`; Stage 09 raises `QCGateError`).
  - `NEEDS_REVIEW`: Triggered when `retries_exhausted=True`, `subjective_review_required=True`, or `require_all_verified=True` encounters `unverified_checks`.
- **Exception Override (`grant_qc_override`):** A `FAIL` clip can enter Stage 09 master assembly **only** when an authorized human actor records an `EXCEPTION_OVERRIDE` with a written reason (`POST /api/v3/films/{id}/approvals` with `shot_id`), persisted in `approval_records`.

---

## 4. Stage 10 Master Validation Hard Gate (16 Checks)

`validate_final_master` ([studio/master_validator.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/master_validator.py)) executes 16 concrete `ffprobe` / `ffmpeg` / manifest checks (`STAGE10_CHECK_NAMES`):

| # | Check Name | What It Verifies |
| --- | --- | --- |
| 1 | `file_exists` | Final master file exists on disk |
| 2 | `file_size` | Non-zero / non-trivial MP4 byte size |
| 3 | `ffprobe_streams` | Container readable via `ffprobe -show_format -show_streams` |
| 4 | `video_codec` | Video stream codec present (expected `h264`) |
| 5 | `resolution` | Exact `width x height` match against film config (e.g., `1280x720`) |
| 6 | `fps` | Normalized timeline frame rate (`24fps` within tolerance) |
| 7 | `aspect_ratio` | Pixel/display aspect ratio matches target (`16:9` / `9:16`) |
| 8 | `duration_positive` | Positive media duration (`duration > 0`) |
| 9 | `audio_stream` | Valid audio stream (`aac`, expected channels/sample rate) |
| 10 | `subtitle` | Valid `.srt` companion file with timecode cues within duration |
| 11 | `scene_order` | Render manifest confirms strictly monotonic scene order |
| 12 | `shot_coverage` | Render manifest confirms 100% expected shot coverage |
| 13 | `duration_vs_plan` | Actual rendered duration within configured tolerance of Stage 03/09 plan |
| 14 | `black_and_silence_defects` | FFmpeg `blackdetect=d=0.45:pix_th=0.10` + `silencedetect=n=-50dB:d=1.2` reject mid-film gaps/defects and dead tails while allowing natural edge fade-in/out `<= 1.6s` when `total_silence < 50%` |
| 15 | `loudness_and_clipping` | FFmpeg `ebur128` integrated loudness vs target LUFS (`youtube=-14.0`, `broadcast_ebu=-23.0`, `cinema=-24.0`, `podcast_legacy=-16.0`) and `volumedetect` clipping check |
| 16 | `full_decode` | Full-file `ffmpeg -v error -f null -` decode returns exit code `0` with no stream errors |

### `COMPLETED` vs. `APPROVED` Separation
- Passing all 16 checks transitions `stage_10_final_master` to **`COMPLETED`** (`hard_gate_status = "COMPLETED"`, `approval_status = "PENDING_HUMAN_APPROVAL"`, `requires_human_approval = True`).
- Failing any check transitions `stage_10_final_master` to **`FAILED`**, blocking completion and rejecting approval attempts.
- Only an explicit human approval request (`POST /api/v3/films/{id}/approvals`, non-system actor) transitions `stage_10_final_master` from `COMPLETED` to **`APPROVED`**.
