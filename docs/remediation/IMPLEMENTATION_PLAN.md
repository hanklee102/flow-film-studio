# FLOW FILM STUDIO — SYSTEMIC REMEDIATION IMPLEMENTATION PLAN

**Document:** `docs/remediation/IMPLEMENTATION_PLAN.md`  
**Branch:** `remediation/systemic-v4`  
**Date:** 2026-11-21  
**Baseline:** Branched from `upgrade/v3.0` (`fb68458`) preserving all existing V1/V2/V3 functionality and leaving `audit/` and `output/the_last_wedding_gift/` strictly read-only.

---

## 1. Guiding Architectural Strategy

Instead of patching `THE_LAST_WEDDING_GIFT_MASTER.mp4` or hardcoding single-film fixes, this remediation introduces a clean, modular, frame-accurate **V4 Systemic Control Plane** layered cleanly onto the existing Flow Film Studio application (`studio/`):

- **Preserve Backward Compatibility:** Existing V1–V3 public APIs (`assemble_film_mp4`, `validate_final_master`, `FilmStudioService`, Starlette routes, SQLite schema) remain operational.
- **Close Every Bypass:** Both the new V4 production lifecycle AND the existing V3/legacy rendering & release endpoints route through the unified `CentralQAEngine` and `ReleaseManager`.
- **Integer Frame Math Everywhere:** All contracts, dialogue alignments, EDL items, and release tolerances operate in integer frames over rational timebases (`fps_num / fps_den`, e.g., `24/1` -> `240s = 5,760 frames`).
- **Editorial Safety First:** Dialogue is never silently deleted or truncated; intentional dramatic pauses and action beats are classified and protected; infeasible plans escalate to `REVIEW_REQUIRED`.

---

## 2. Incremental Module Delivery Plan

| Step | Phase | New / Modified Modules | Responsibility |
| :--- | :--- | :--- | :--- |
| **Step 1** | Phase 0 | `docs/remediation/EVIDENCE_RECONCILIATION.md` | Reconcile `audit/*` against real code & media (`VERIFIED`/`INFERRED`/`UNRESOLVED`). |
| **Step 2** | Phase 1 | `studio/production_contract.py` | Versioned `ProductionContract`, integer frame math, `QAPolicy`, legacy `story_bible.json` importer, invariant validator, pre-gen Markdown report. |
| **Step 3** | Phase 3 | `studio/artifact_registry.py` | Persistent SHA-256 `ArtifactRegistry`, FFprobe ingestion, strict `UNVERIFIED -> VERIFIED -> APPROVED` promotion gate, retry-safe non-duplication. |
| **Step 4** | Phase 4 | `studio/dialogue_timing.py` | `DialogueTimingRecord` manifest, WPM/punctuation/emotion timing estimator, impossible-shot detector, line-level ASR verifier with confidence -> `REVIEW_REQUIRED`. |
| **Step 5** | Phase 5 & 8 | `studio/edl_engine.py`, `studio/postprod.py` | Multi-track OTIO-compatible EDL (`picture`, `dialogue`, `room_tone`, `sfx`, `music`, `subtitles`), pause classification (`TECHNICAL_PADDING` vs `DRAMATIC_PAUSE`), controlled padding-only trim, signed EDL, `assemble_from_edl()`, EDL-driven BGM & SRT generation. |
| **Step 6** | Phase 6 | `studio/provider_adapters.py` | Standardized `MediaProviderAdapter` (`MuseProviderAdapter`, `GoogleFlowProviderAdapter`, `SyntheticLocalProviderAdapter`) + `SubagentReportVerifier` preventing false-success bypasses. |
| **Step 7** | Phase 7 | `studio/qa_engine.py`, `studio/master_validator.py` | 11-gate `CentralQAEngine` (`PASS`/`FAIL`/`REVIEW_REQUIRED`/`UNKNOWN`) using unified contract `QAPolicy`; fix `master_validator.py` 20% tolerance loophole. |
| **Step 8** | Phase 9 | `studio/release_manager.py` | Independent `ReleaseManager` verifying contract, screenplay hash, scenes, dialogue, streams, peaks, frame-based runtime tolerance (default 24 frames), and artifact hashes. |
| **Step 9** | Phase 2 | `studio/orchestrator.py` | Strict finite-state `ProductionOrchestrator` (`DRAFT` -> `RELEASE_APPROVED` + `FAILED`/`BLOCKED`/`REVIEW_REQUIRED`/`RETRY_PENDING`/`CANCELLED`), persistent checkpoints, idempotent resume, bounded retries. |
| **Step 10** | Phase 9 & 11 | `studio/film_service.py`, `studio/server.py`, `main.py`, `studio/web/index.html`, `studio/web/app.js` | Wire contract/orchestrator/QA/release manager into live service, Starlette API, CLI, and Web UI QA/Release status badge so all interfaces report identical release state. |
| **Step 11** | Phase 10 | `tests/test_systemic_remediation.py` | Deterministic offline synthetic regression suite covering all 19+ required test cases and all 10 Final Acceptance Challenge scenarios (zero paid API calls). |
| **Step 12** | Phase 11 | Controlled Dry-Run & `docs/remediation/*.md` | Execute non-destructive dry-run against `output/the_last_wedding_gift/story_bible.json` & historical artifacts; publish all 8 remediation docs. |

---

## 3. Protection Against Regressions

1. Never mutate `audit/` or `output/the_last_wedding_gift/`.
2. Never invoke live Muse AI / Gemini / Veo paid endpoints in automated tests; use `SyntheticLocalProviderAdapter` generating real FFmpeg test media in `tmp_path`.
3. Keep `assemble_film_mp4()` and all existing V3 Starlette endpoints backward-compatible.
4. Re-run both the new systemic regression suite (`tests/test_systemic_remediation.py`) and existing V3 test suites after wiring.
