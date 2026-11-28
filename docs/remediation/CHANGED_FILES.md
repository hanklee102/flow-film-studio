# CHANGED & ADDED FILES REGISTER

**Document:** `docs/remediation/CHANGED_FILES.md`  
**Branch:** `remediation/systemic-v4`  
**Date:** 2026-11-21

---

## 1. New Core Systemic Modules

| File | Phase | Purpose |
| :--- | :--- | :--- |
| [`studio/production_contract.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/production_contract.py) | Phase 1 | Versioned `ProductionContract`, integer frame math, unified `QAPolicy`, legacy `story_bible.json` importer, invariant validation, pre-gen Markdown report. |
| [`studio/artifact_registry.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/artifact_registry.py) | Phase 3 | Persistent SHA-256 `ArtifactRegistry`, uniform FFprobe media verification, `UNVERIFIED -> VERIFIED -> APPROVED` promotion barrier, duplicate-approval prevention. |
| [`studio/dialogue_timing.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/dialogue_timing.py) | Phase 4 | Stable dialogue timing manifest, WPM/punctuation/emotion estimator, impossible-shot pre-gen blocker, per-line ASR verifier (missing/duplicate/order/confidence -> `REVIEW_REQUIRED`). |
| [`studio/edl_engine.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/edl_engine.py) | Phase 5 & 8 | 6-track OTIO-compatible signed `EditDecisionList`, pause classification (`TECHNICAL_PADDING` vs `DRAMATIC_PAUSE`), controlled padding-only trim, EDL-driven SRT generator & validator. |
| [`studio/provider_adapters.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/provider_adapters.py) | Phase 6 | Replaceable `MediaProviderAdapter` (`MuseProviderAdapter`, `GoogleFlowProviderAdapter`, `SyntheticLocalProviderAdapter`), silent-switch guard, `verify_cloud_subagent_report()`. |
| [`studio/qa_engine.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/qa_engine.py) | Phase 7 | 11-gate `CentralQAEngine` (`PASS`/`FAIL`/`REVIEW_REQUIRED`/`UNKNOWN`), FFmpeg EBU R128 loudness & true-peak probe, objective vs subjective failure separation. |
| [`studio/release_manager.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/release_manager.py) | Phase 9 | Independent `ReleaseManager` sole authority for `RELEASE_APPROVED`, frame-based runtime tolerances, screenplay/scene/shot/hash verification, `ReleaseBlockedError`. |
| [`studio/orchestrator.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/orchestrator.py) | Phase 2 | Strict FSM `ProductionOrchestrator`, atomic `production_checkpoint.json` persistence, transition audit log, bounded retries, idempotent crash resume. |

---

## 2. Modified Existing Application Files

| File | Summary of Changes | Backward Compatibility |
| :--- | :--- | :--- |
| [`studio/postprod.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/postprod.py) | Added `assemble_from_edl()` rendering frame-accurately from signed EDL with EDL-sized ducked BGM, 2-pass EBU R128 loudnorm, and EDL-aligned SRT. | 100% preserved (`assemble_film_mp4` signature & behavior untouched). |
| [`studio/master_validator.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/master_validator.py) | Closed the 20% duration tolerance loophole (line 624: old `max(2.5, 20%)` allowed 48s error on 240s films); added frame-based `duration_tolerance_frames` support. | 100% preserved (`test_v3_postprod_master.py` 4/4 pass). |
| [`studio/film_service.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/film_service.py) | Added `get_production_contract_v4`, `validate_contract_v4`, `get_release_status_v4`, `evaluate_release_v4`; enriched `_enrich_film()` and `get_v3_overview()` with canonical `release_status`; added missing `import json`. | 100% preserved. |
| [`studio/server.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/server.py) | Added `/api/v3/films/{id}/release-status`, `/api/v3/films/{id}/evaluate-release`, `/api/v4/films/{id}/release-status`, `/api/v4/films/{id}/evaluate-release`, `/api/v4/contracts/validate`. | 100% preserved. |
| [`main.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/main.py) | Added `--validate-contract <JSON_PATH>` and `--evaluate-release <CONTRACT_JSON> <MASTER_MP4>` CLI modes sharing identical ReleaseManager logic. | 100% preserved. |
| [`studio/web/app.js`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/studio/web/app.js) | Wired live `#fmReleaseQaBadge`, blocking reason banner `#fmReleaseBlockingMsg`, and `#fmRunReleaseQa` button calling `/api/v3/films/{id}/evaluate-release` in `renderFilmHead()`. | 100% preserved. |

---

## 3. Automated Tests & Remediation Documentation

| File | Purpose |
| :--- | :--- |
| [`tests/test_systemic_remediation.py`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/tests/test_systemic_remediation.py) | 19 comprehensive deterministic offline regression & Final Acceptance tests (zero paid API calls). |
| [`docs/remediation/EVIDENCE_RECONCILIATION.md`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/remediation/EVIDENCE_RECONCILIATION.md) | Phase 0 reconciliation of `audit/*` vs codebase and media ground truth. |
| [`docs/remediation/IMPLEMENTATION_PLAN.md`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/remediation/IMPLEMENTATION_PLAN.md) | Concrete 12-step implementation blueprint. |
| [`docs/remediation/ARCHITECTURE.md`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/remediation/ARCHITECTURE.md) | Full V4 systemic architecture & invariants. |
| [`docs/remediation/CHANGED_FILES.md`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/remediation/CHANGED_FILES.md) | Complete manifest of added/modified files. |
| [`docs/remediation/TEST_RESULTS.md`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/remediation/TEST_RESULTS.md) | Exact baseline, post-remediation, and controlled dry-run test logs & rerun commands. |
| [`docs/remediation/MIGRATION_GUIDE.md`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/remediation/MIGRATION_GUIDE.md) | Guide for migrating legacy `story_bible.json` projects into V4 contracts & EDLs. |
| [`docs/remediation/KNOWN_LIMITATIONS.md`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/remediation/KNOWN_LIMITATIONS.md) | Honest accounting of remaining system & generative AI boundaries. |
| [`docs/remediation/RELEASE_READINESS.md`](file:///c:/Users/Admin/Desktop/clone%20app/flow_film_studio/docs/remediation/RELEASE_READINESS.md) | Final Acceptance Challenge checklist & release readiness verdict. |

---

## 4. Untouched Historical Evidence Verification

- `audit/*`: **0 files modified or deleted** (read-only preserved).
- `output/the_last_wedding_gift/*`: **0 files modified or overwritten** (SHA-256 verified identical before and after controlled dry-run).
- `C:\Users\Admin\Downloads\THE_LAST_WEDDING_GIFT_MASTER.mp4` & `THE_LAST_WEDDING_GIFT_31_CLIPS.zip`: **0 bytes modified**.
