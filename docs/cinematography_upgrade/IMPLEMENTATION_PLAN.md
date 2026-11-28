# Implementation Plan & Phase Traceability Matrix (Phases 1–16)

| Phase | Scope | Implemented Artifacts | Verification Status |
|---|---|---|---|
| **Phase 1** | Current system inspection | Audited `dramaturgy.py`, `preprod_engine.py`, `visual_qc.py`, `multimodal_qc.py`, `film_service.py`, `postprod.py`, `muse.py`, `server.py`, `web/app.js` | Verified |
| **Phase 2** | 61-movement structured camera library (Categories A–G) | `studio/cinematography/movement_registry.py`, `CAMERA_MOVEMENT_LIBRARY.md` | Verified (Offline Unit Test) |
| **Phase 3–4** | Auto/Manual Director, 8 emotion profiles & `VisualIntensityBudget` | `studio/cinematography/director.py` | Verified (Offline Unit Test) |
| **Phase 5** | Structured `CinematicShotSpec` & `CinematicShotPlan` | `studio/cinematography/shot_planner.py` | Verified (Offline Unit Test) |
| **Phase 6** | 13-section operational Muse AI prompt compiler | `studio/cinematography/prompt_compiler.py`, `BEFORE_AFTER_PROMPTS.md` | Verified (Offline Unit Test) |
| **Phase 7** | Speaker-aware cinematography & lip-sync isolation | `director.py`, `provider_capabilities.py`, `prompt_compiler.py`, `speaker_isolation.py` | Verified (Offline Unit Test) |
| **Phase 8** | Camera & spatial continuity engine | `studio/cinematography/continuity.py` | Verified (Offline Unit Test) |
| **Phase 9–10** | Provider capability profiles & 12-movement preflight benchmarks | `studio/cinematography/provider_capabilities.py`, `PROVIDER_BENCHMARK_REPORT.md` | Offline Synthetic Verified; Live Muse AI Requires User Approval |
| **Phase 11** | OpenCV Farneback optical-flow QA & `QA_06C_CINEMATOGRAPHY_MOTION` | `studio/cinematography/qa.py`, `studio/qa_engine.py`, `studio/release_manager.py` | Verified (Synthetic CV Clips) |
| **Phase 12** | EDL camera metadata, J/L cuts, edit transitions & ducking | `studio/edl_engine.py` (`apply_cinematography_plan_to_edl`) | Verified (Offline Unit Test) |
| **Phase 13** | Persistent UI Cinematography Director panel & V4 API | `studio/film_service.py`, `studio/server.py`, `studio/web/app.js` | Verified (Starlette `TestClient`) |
| **Phase 14** | Selective per-shot invalidation & non-destructive recovery | `compute_selective_invalidation()`, `override_shot_cinematography_v4()` | Verified (Starlette `TestClient`) |
| **Phase 15** | Revised 31-shot 240.0s cinematic plan for `THE LAST WEDDING GIFT` | `build_last_wedding_gift_cinematic_plan()`, `THE_LAST_WEDDING_GIFT_CINEMATIC_PLAN.md` | Verified (Read-Only Historical Input) |
| **Phase 16** | Full regression verification & documentation | `tests/test_cinematography_engine.py`, `docs/cinematography_upgrade/*` | Verified (72/72 Tests Passing) |
