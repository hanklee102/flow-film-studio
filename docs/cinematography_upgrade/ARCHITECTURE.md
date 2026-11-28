# Flow Film Studio — Cinematic Director Engine Architecture

## System Overview

The Cinematic Director Engine upgrades Flow Film Studio from flat, keyword-based camera string rotation (`CAMERA_MOVES[idx % len(CAMERA_MOVES)]`) into a modular, contract-aware, provider-aware, and QA-gated cinematography subsystem under `studio/cinematography/`.

> **P5 / P5.5 Harmonization Note:** Upgraded to **74 camera movements** (Categories A–G, 0 orphans), **13 canonical emotions (+66 synonyms)**, **4 style budgets**, and the **Steven Katz Staging & Anti-Zoom Engine** (`studio/cinematography/katz_staging.py`: FM-18-safe multi-char framing `dirty_ots`/`depth_two_shot`/`depth_three_shot`/`indirection`/`silent_master`, Static-First + Mobile Staging `35–45%`, Push/Zoom cap `<= 20%` & cooldown `>= 2`, Optical Coupling forbidding `>= 75mm` on Z-dolly, and `KATZ_SHOT_SIZES` `full_shot`/`two_shot`/`three_shot`).

```mermaid
flowchart TD
    SB["Approved Screenplay & ProductionContract"] --> DIR["CinematographyDirector (Auto / Manual / Hybrid)"]
    REG["Camera Movement Library (74 Specs, Cat A-G)"] --> DIR
    KATZ["Katz Staging & Anti-Zoom Engine (katz_staging.py)"] --> DIR
    BUD["VisualIntensityBudget (Restraint + <=20% Push/Zoom Cap)"] --> DIR
    CAP["ProviderCameraCapabilityProfile"] --> DIR
    DIR --> PLAN["CinematicShotPlan (Integer Frames + Hashes)"]
    PLAN --> CONT["SpatialContinuityEngine (180-deg / Triangular Axis, Eyelines, Costumes)"]
    PLAN --> COMP["13-Section / Compact Mode A Operational Muse Prompt Compiler"]
    PLAN --> EDL["EditDecisionList (J/L Cuts, Katz Overlap/Match Transitions, Ducking)"]
    PLAN --> INV["Selective Invalidation (Per-Shot Hash Diff)"]
    COMP --> GEN["Video Generation Provider (Muse 4-Acc Pool / Veo / Omni)"]
    GEN --> CVQA["OpenCV Farneback Optical-Flow QA"]
    CVQA --> CQA["CentralQAEngine (QA_06C_CINEMATOGRAPHY_MOTION)"]
    CQA --> REL["Independent ReleaseManager"]
```

## Core Modules

| Module | Responsibility |
|---|---|
| `studio/cinematography/movement_registry.py` | Typed registry of **74** structured camera movements across Categories A–G (0 orphans; non-push fallbacks never escalate into push/zoom). Explicitly classifies `rack_focus` as `LENS_FOCUS_OPERATION` and Category G moves as `EDIT_TRANSITION` (`prefer_in_editing=True`). |
| `studio/cinematography/katz_staging.py` | **P5 Steven Katz Staging & Anti-Zoom Engine**: FM-18-safe multi-char modes (`dirty_ots`, `depth_two_shot`/`depth_three_shot` patterns `A`/`I`/`L` & `Pos 1–10`, `indirection` `OFFSCREEN_DIALOGUE`, `silent_master` `full_shot`/`two_shot`/`three_shot`), `enforce_katz_optical_coupling()` (`>= 75mm` forbidden on Z-dolly), and `audit_fm18_multi_char_safety()`. |
| `studio/cinematography/provider_capabilities.py` | Provider capability profiles (`muse_video_default`, `muse_video_v2`, `google_veo_3_1`, `gemini_omni_1_2_flash`, `synthetic_local`), safe movement downgrade without silent provider switching, and Phase 10 12-movement preflight benchmark suite with `PaidProviderCallBlockedError` guard. |
| `studio/cinematography/shot_planner.py` | Typed Phase 5 `CinematicShotSpec` & `CinematicShotPlan` (including `katz_staging`, `visible_characters_v4`, `KATZ_SHOT_SIZES`), integer-frame duration budget verification, SHA-256 `cinematography_hash()`, and `compute_selective_invalidation()`. |
| `studio/cinematography/continuity.py` | `SpatialContinuityEngine` enforcing 180-degree / 3-char triangular camera axis, complementary dialogue & Katz withheld eyelines, screen direction, lighting consistency, costume continuity, and jump-cut prevention. |
| `studio/cinematography/director.py` | `VisualIntensityBudget` (Static-First `35–45%`, Push/Zoom cap `<= 20%`, cooldown `>= 2`), `CinematographyDirector` (13 emotion profiles + 66 synonyms, 4 style budgets, Katz multi-char staging), and read-only `build_last_wedding_gift_cinematic_plan()`. |
| `studio/cinematography/prompt_compiler.py` | Compiles any `CinematicShotSpec` into an explicit 13-section operational Muse AI prompt with specialized geometric templates (`dolly_zoom`, `whip_pan`, `crash_zoom`, `arc_shot`, `slow_push_in`, `rack_focus`, `locked_off_static`) and strict visible-only character reference isolation. |
| `studio/cinematography/qa.py` | Real OpenCV Farneback dense optical-flow camera motion estimator (`estimate_camera_motion_cv`), perimeter vs. subject masking, shake jitter detection, radial push/pull divergence, and honest `PASS`/`FAIL`/`REVIEW_REQUIRED`/`UNKNOWN` verdicts. |

## Pipeline Integration Points

- **EDL Engine (`studio/edl_engine.py`):** `apply_cinematography_plan_to_edl()` attaches structured camera/lens/continuity metadata, J-cut/L-cut audio offsets, music ducking cues, and edit-stage transitions (`whip_pan_transition`, `object_wipe`, `match_cut`, `motion_matched_cut`, `controlled_push_in`) and re-signs `edl_signature`.
- **Central QA & Release Gate (`studio/qa_engine.py`, `studio/release_manager.py`):** `QA_06C_CINEMATOGRAPHY_MOTION` blocks release whenever objective optical-flow checks fail or clips are unverified; subjective aesthetics trigger `REVIEW_REQUIRED` (never fake `PASS`).
- **Persistence, API & UI (`studio/film_service.py`, `studio/server.py`, `studio/web/app.js`):** Persistent `<film_dir>/cinematography_plan.json`, 5 Starlette `/api/v4/cinematography*` endpoints, and the integrated `#fmCinePanel` Cinematography Director Engine card in the Film Studio web UI.
