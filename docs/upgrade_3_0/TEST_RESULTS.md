# Flow Film Studio 3.0 — Acceptance & Verification Test Results

**Repository:** `c:\Users\Admin\Desktop\clone app\flow_film_studio`  
**Branch:** `upgrade/v3.0` (`HEAD` at `ba7d7f07503f1bf7cee44bdb3442bdc7b8e886bb`)  
**Verification Mode:** 100% Offline Mock Mode (`mode="mock"`, ephemeral `tmp_path` isolation, 0 live Google Flow / Gemini / Imagen calls, 0 credits spent)

> [!IMPORTANT]
> **Mock Mode Scope Disclaimer:** All E2E, FFprobe, and FFmpeg checks reported below executed in deterministic **Mock Mode** (`mode="mock"`). **Mock Mode does NOT certify live Google Flow Web, Veo 3.1 / Omni 1.2 Flash, Imagen 3, or Chrome DevTools MCP runtime behavior.** See [Section 5 — Unverified Offline Scope](#5-explicit-list-of-what-was-not-verified-offline) for complete boundary disclosures.

---

## 1. Milestone Verification Progression

| Checkpoint | Command | Observed Result | Source |
| --- | --- | --- | --- |
| Baseline (`v1.0` @ `e2dc491e`) | `pytest -q` | `46 passed in 171.29s (0:02:51)` | [BASELINE_AUDIT.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/BASELINE_AUDIT.md) |
| Milestone 1 (`e5ba7d3d`) | `pytest -q` | `55 passed in 169.17s (0:02:49)` (`46` + `9`) | [IMPLEMENTATION_LOG.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/IMPLEMENTATION_LOG.md) |
| Milestones 2–5 (`48fdaa0c`) | `pytest -q` | `87 passed in 277.69s (0:04:37)` | [IMPLEMENTATION_LOG.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/IMPLEMENTATION_LOG.md) |
| Milestone 6 (`62148464`) | `pytest -q` | `98 passed in 437.33s (0:07:17)` | [IMPLEMENTATION_LOG.md](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/upgrade_3_0/IMPLEMENTATION_LOG.md) |
| **Milestone 7 Acceptance (`ba7d7f07`)** | `pytest -q tests/test_v3_acceptance_e2e.py` | **`3 passed in 204.59s (0:03:24)`** (`0` failed, `0` skipped) | This run |
| **Milestone 7 Full Suite (`ba7d7f07`)** | `pytest -q` | **`101 passed in 544.31s (0:09:04)`** (`0` failed, `0` skipped) | This run |
| **Frontend JS Syntax (`ba7d7f07`)** | `node --check studio/web/app.js` | **Exit code `0`** | This run |

---

## 2. Final Suite Breakdown (`101 Passed in 544.31s`)

`pytest --collect-only -q` collects **101 tests** across **13 test files** (`52` pre-V3 / Flow hardening + `49` V3 tests), all passing in `pytest -q` (`101 passed in 544.31s (0:09:04)`):

### Pre-V3 & Concurrent Flow Hardening Suites (`52 tests`)
| Test File | Collected Tests | Coverage Scope |
| --- | :---: | --- |
| [tests/test_core_upgrades.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_core_upgrades.py) | 3 | Multi-lighting scene plates, screen insert transitions, foley integration |
| [tests/test_dramaturgy_and_postprod.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_dramaturgy_and_postprod.py) | 15 | Story budget scaling, voice casting, Vietnamese address lint, 180-deg camera rules, procedural BGM ducking, broadcast cards, FFmpeg assembly & `.srt` |
| [tests/test_e2e_server.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_e2e_server.py) | 8 | Static imports, UI HTML/CSS palette & DOM IDs, legacy single/series E2E, live Uvicorn smoke, Origin/CSRF/API key masking |
| [tests/test_flow_hardening_5bugs.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_flow_hardening_5bugs.py) | 6 | Upload 6-ref verification, model mismatch block, output count guard, resolution availability guard, Frames vs Ingredients mode guard |
| [tests/test_industrial_upgrades.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_industrial_upgrades.py) | 6 | Crop modal confirm, speech QC, auto-retake & voiceprints, policy rewrite, accounts CRUD & health |
| [tests/test_mcp_and_flow.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_mcp_and_flow.py) | 14 | Chrome DevTools MCP framing/schema, auth/CAPTCHA fail-fast halt (no bypass), Chrome flags, quota/policy fail-fast |

### V3 Upgrade & Acceptance Suites (`49 tests`)
| Test File | Collected Tests | Coverage Scope |
| --- | :---: | --- |
| [tests/test_v3_foundation.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_foundation.py) | 9 | `V001_v3_foundation` fresh & baseline DB copy migration, lossless rollback, state machine, SHA-256 manifest, selective invalidation DAG, atomic writes, DB lock retry |
| [tests/test_v3_story.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_story.py) | 6 | Stage 01 Concept Lock gate, Stage 02 adaptive modes & 10-criteria Story QC, Stage 03 hierarchical breakdown & non-8s durations |
| [tests/test_v3_preprod.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_preprod.py) | 8 | Stage 04 dynamic `character_states` & locks, Stage 05 13 fields & Storyboard QC, Stage 06 skip-approved-unchanged & Pillow image health |
| [tests/test_v3_gen_qc.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_gen_qc.py) | 8 | Model capability enforcement, idempotency, backoff & `NEEDS_REVIEW`, `allow_quota_rotation=False` -> `BLOCKED`, `Preferences` guard, Visual/Dialogue QC + `QCDecisionEngine` |
| [tests/test_v3_postprod_master.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_postprod_master.py) | 4 | Loudness presets & 2-pass `loudnorm`, opt-out title/narrative cards, Stage 10 16-check pass & rejection checks |
| [tests/test_v3_api_recovery.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_api_recovery.py) | 11 | Full `/api/v3/...` 10-stage workflow, error/defect injection, crash mid-render & orphan recovery, network pause/resume, low-disk/DB-lock/cancel, Series V3 continuity, security guards |
| [tests/test_v3_acceptance_e2e.py](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_acceptance_e2e.py) | 3 | **Milestone 7 Acceptance:** 2-min Short Film full Stage 01–10 Mock E2E, Series Mode continuity/cliffhanger/recap acceptance, and 8-vector Security/Reliability matrix |

---

## 3. Milestone 7 Acceptance Verbatim Outputs

### Targeted Acceptance Command (`pytest -q tests/test_v3_acceptance_e2e.py`)
```text
...                                                                      [100%]
3 passed in 204.59s (0:03:24)
```

### Verbose Acceptance + Real FFprobe Output (`pytest -v -s tests/test_v3_acceptance_e2e.py`)
```text
tests/test_v3_acceptance_e2e.py::test_v3_acceptance_2min_short_film_full_journey_mock_e2e
[2MIN_MOCK_MASTER_FFPROBE] {"duration_sec": 133.9, "size_bytes": 5435875, "video_codec": "h264", "width": 1280, "height": 720, "pix_fmt": "yuv420p", "avg_frame_rate": "24/1", "audio_codec": "aac", "sample_rate": 44100, "channels": 2, "decode_returncode": 0, "decode_stderr": ""}
PASSED
tests/test_v3_acceptance_e2e.py::test_v3_acceptance_series_mode_continuity_recap_and_cliffhanger PASSED
tests/test_v3_acceptance_e2e.py::test_v3_acceptance_security_and_reliability_matrix PASSED

======================== 3 passed in 209.34s (0:03:29) ========================
```

### Full Regression Suite + JS Check (`pytest -q` + `node --check studio/web/app.js`)
```text
........................................................................ [ 71%]
.............................                                            [100%]
101 passed in 544.31s (0:09:04)
```
`node --check studio/web/app.js` → exit code `0`.

---

## 4. 2-Minute Short Film Mock Master FFprobe & Stage Summary (`minutes=2.0`)

Verified inside [test_v3_acceptance_2min_short_film_full_journey_mock_e2e](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_v3_acceptance_e2e.py) via Starlette `TestClient` `/api/v3/...` endpoints with `launch_chrome`/`connect_mcp` forbidden:

| Metric / Verification Item | Observed Value |
| --- | --- |
| Pipeline Mode & Planned Film | `short_film` (`compact_3beat`, `padded_three_act=False`), **30 shots** across 3 scenes, flexible durations (`3..15s`, non-uniform, `!= 8.0s` present) |
| Stage 01 Lock & Stage 02 Story QC | Stage 02 blocked (`409 CONCEPT_NOT_LOCKED`) until human lock; Story QC evaluated all **10 criteria** with `single_score_auto_decision=False`, `score=None`, `verdict="NEEDS_REVIEW"`; system actor blocked (`403`) |
| Stage 04–06 Continuity & Registry | Dynamic per-scene `character_states` verified across Scene 1 vs Scene 2; Stage 05 single-shot edit bumped shot version to `2` leaving neighbor at `1`; Stage 06 `needs_regeneration=False` on approved unchanged assets (`0` new `generate_image` calls on re-run) |
| Stage 07 Idempotency & Compliance | `allow_quota_rotation=False` asserted on every image & clip call; duplicate Stage 07 run produced `100%` deduplicated jobs (`0` additional `generate_clip` calls) |
| Stage 08 `unverified_checks` | With `faster_whisper` absent (`find_spec` mocked `None`), Stage 08 explicitly recorded `wrong_dialogue`, `pronunciation`, and `lip_synchronization` under `unverified_checks` (and non-mock check explicitly named `faster_whisper` in `unverified_details`) |
| Stage 09 Post-Production | `loudness_platform="youtube"`, `target_lufs=-14.0`, `two_pass_used=True`, `include_title_card=False`, `include_narrative_cards=False`, `title_card_duration_sec=0.0`, atomic `.mp4` swap with zero leftover `.tmp*` files, valid `render_manifest.json` & `.srt` (`>= 1` cue within duration) |
| Stage 10 Hard Gate vs Human Approval | `16 / 16` checks passed → `hard_gate_status="COMPLETED"`, `approval_status="PENDING_HUMAN_APPROVAL"`; system actor blocked (`403`); human director transition → `APPROVED` |
| **Master MP4 `ffprobe` & Decode Metrics** | `duration_sec=133.9`, `size_bytes=5435875`, `video_codec=h264`, `resolution=1280x720`, `pix_fmt=yuv420p`, `avg_frame_rate=24/1`, `audio_codec=aac`, `sample_rate=44100`, `channels=2`, `decode_returncode=0`, `decode_stderr=""` |

---

## 5. Explicit List of What Was NOT Verified Offline

1. **Live Google Flow Web Video Generation (`veo_3_1`, `omni_1_2_flash`):** No live Chrome automation (`chrome-devtools-mcp`) or real Google Flow submissions ran; live UI DOM drift on `labs.google/fx/tools/flow` and real Veo model latency/artifacts are **not** certified by Mock Mode.
2. **Live Google Imagen 3 Synthesis:** Mock Mode uses local Pillow/FFmpeg synthetic renders instead of live Imagen 3 image generation.
3. **Live VLM Visual Inspection & Lip-Sync Verifier:** `vlm_inspector=None` and `lip_sync_verifier=None` were unattached offline; semantic identity/prop/lip-sync accuracy on real AI-generated video remains unverified (explicitly logged in `unverified_checks`).
4. **Live `faster-whisper` ASR Benchmark on Real Speech:** Although `faster_whisper` is present in the local Python environment (while `imageio_ffmpeg` is absent; repo resolves Kdenlive `ffmpeg`/`ffprobe`), the acceptance test explicitly simulated `faster_whisper` absence to verify `unverified_checks` error transparency rather than benchmarking ASR accuracy on real generated Vietnamese Veo dialogue.
5. **Live Gemini API Story/Prompt Calls & Multi-Minute Feature Render:** Zero live Gemini API calls executed; `feature_film` 90-minute wall-clock FFmpeg rendering was not run end-to-end (covered structurally by Stage 02/03 breakdown tests).

---

## 6. Issues Caught & Fixed During Acceptance Testing

Executing the unpatched 2.0-minute Mock E2E acceptance test uncovered two real V3 integration bugs that earlier `0.5`-minute / `1.05x`-speed tests missed; both were surgically resolved before this final clean suite run:
1. **Commit `b73e32d` (`studio/story_engine.py`, `studio/preprod_engine.py`):** Scene 2 of 2.0-minute `short_film` paired `time_of_day="Đêm muộn"` (`night`) with `lighting_mood="Low-key moody overhead lamp with sharp rim contrast"`, causing `_norm_lighting_bucket` to bucket `"lamp"` as `"warm_interior"` and fail Stage 05 Storyboard QC on Shots 11–20. Fixed by aligning preset nocturnal lighting strings and `_resolve_lighting_conflict`.
2. **Commit `ba7d7f0` (`studio/master_validator.py`):** `is_edge_sil` checked `<= 0.6s` windows against `silencedetect=n=-50dB:d=1.2`, making the edge exemption unreachable dead code and failing Check #14 on the natural `1.216s` outro fade-out at `drama_speed=1.0`. Updated `is_edge_sil` to allow natural `<= 1.6s` edge fades gated by `total_silence < dur_val * 0.5`.
