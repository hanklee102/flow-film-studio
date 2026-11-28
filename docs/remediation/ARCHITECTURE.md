# FLOW FILM STUDIO — V4 SYSTEMIC REMEDIATION ARCHITECTURE

**Document:** `docs/remediation/ARCHITECTURE.md`  
**Branch:** `remediation/systemic-v4`  
**Date:** 2026-11-21

---

## 1. High-Level Control Plane Architecture

The remediated Flow Film Studio introduces a unified, frame-accurate **V4 Systemic Control Plane** that governs every stage from screenplay lock through final release sign-off, ensuring that **no cloud browser subagent, natural-language prompt, or legacy endpoint can bypass validation or release a non-compliant master**.

```mermaid
flowchart TD
    Contract["Phase 1: ProductionContract<br/>studio/production_contract.py<br/>Integer frames (5760f @ 24/1 fps) · SHA-256 screenplay lock · QAPolicy"]
    Orchestrator["Phase 2: ProductionOrchestrator<br/>studio/orchestrator.py<br/>Strict FSM · Atomic Checkpoints · Idempotent Resume"]
    Dialogue["Phase 4: DialogueTiming<br/>studio/dialogue_timing.py<br/>Line IDs · WPM Feasibility · Per-line ASR Verifier"]
    Adapters["Phase 6: ProviderAdapters<br/>studio/provider_adapters.py<br/>Muse · GoogleFlow · SyntheticLocal · SubagentClaimVerifier"]
    Registry["Phase 3: ArtifactRegistry<br/>studio/artifact_registry.py<br/>SHA-256 · FFprobe Ingest · UNVERIFIED -> VERIFIED -> APPROVED"]
    EDL["Phase 5 & 8: EDL Engine + PostProd<br/>studio/edl_engine.py · studio/postprod.py<br/>6 Tracks · Pause Classification · Signed EDL · EDL-driven BGM & SRT"]
    QA["Phase 7: CentralQAEngine<br/>studio/qa_engine.py<br/>11 Policy-Driven Gates (PASS / FAIL / REVIEW_REQUIRED / UNKNOWN)"]
    Release["Phase 9: ReleaseManager<br/>studio/release_manager.py<br/>Sole Authority for RELEASE_APPROVED (24-frame default tolerance)"]

    subgraph Surfaces ["Unified Application Surfaces (Identical Release State)"]
        API["Starlette HTTP API (studio/server.py)"]
        CLI["CLI Entrypoint (main.py)"]
        UI["Web Dashboard (#fmReleaseQaBadge in studio/web/app.js)"]
    end

    Contract --> Orchestrator
    Contract --> Dialogue
    Orchestrator --> Adapters
    Adapters --> Registry
    Registry --> EDL
    Dialogue --> EDL
    EDL --> QA
    Registry --> QA
    QA --> Release
    Release --> Orchestrator
    Release --> API
    Release --> CLI
    API --> UI
```

---

## 2. Core Architectural Invariants

1. **Rational & Integer Frame Time Base:**  
   All contract budgets, dialogue speaking estimates, EDL cut points, subtitle cue bounds, and release runtime tolerances are represented as integer frame counts over rational `fps_num / fps_den` (`24/1` -> `240s = 5,760 frames`). Floating-point equality comparisons on media boundaries are eliminated.
2. **Strict Finite-State Machine (`ProductionOrchestrator`):**  
   `DRAFT -> SCRIPT_APPROVED -> PLAN_VALIDATED -> ASSETS_GENERATING -> ASSETS_VALIDATED -> TIMELINE_READY -> RENDERING -> MASTER_VALIDATING -> RELEASE_APPROVED` with recovery/control states (`FAILED`, `BLOCKED`, `REVIEW_REQUIRED`, `RETRY_PENDING`, `CANCELLED`). Arbitrary state jumps raise `IllegalStateTransitionError`. Every transition is persisted atomically to `production_checkpoint.json` with triggering component, artifact references, and validation evidence.
3. **Artifact Promotion Barrier (`ArtifactRegistry`):**  
   Every generated file (local or remote Muse AI) enters as `UNVERIFIED`, undergoes local SHA-256 hashing and real `ffprobe` stream inspection (`VERIFIED` or `REJECTED`), and can only enter an EDL after explicit `promote_artifact()` (`APPROVED`). Retries increment `generation_attempt` and are prevented from overwriting or duplicating `APPROVED` artifacts.
4. **Dialogue-First Timing & Editorial Protection (`dialogue_timing.py`, `edl_engine.py`):**  
   - Impossible shot allocations are flagged prior to paid generation (`analyze_dialogue_feasibility()`).
   - Approved screenplay text is hash-locked (`screenplay_hash`); unauthorized edits fail `QA_02`.
   - Non-speech spans are classified into `TECHNICAL_PADDING` (trimmable within `EditorialConstraints.max_technical_pad_trim_frames`) vs. protected `DRAMATIC_PAUSE`, `ACTION_BEAT`, and `SCENE_TRANSITION`.
   - When protected dialogue + dramatic beats exceed the target frame budget, the EDL engine emits `REVIEW_REQUIRED` rather than silently deleting dialogue or pauses.
5. **Signed Multi-Track EDL Rendering (`assemble_from_edl()`):**  
   - 6 independent tracks: `picture`, `dialogue`, `room_tone`, `sfx`, `music`, `subtitles`.
   - FFmpeg trims strictly by EDL `[source_in_frame, source_out_frame)` and never uses a global `-t` cutoff to hide planning defects.
   - Music duration is derived strictly from `edl.total_duration_frames`, mixed under speech, and mastered with measured two-pass EBU R128 `loudnorm`.
   - Subtitles are generated directly from the EDL subtitle track and verified for monotonicity, runtime bounds, and full dialogue coverage.
6. **Zero Cloud Bypass (`verify_cloud_subagent_report()`, `ReleaseManager`):**  
   - Cloud browser subagent outputs are treated as untrusted claims.
   - Only `ReleaseManager` can emit `RELEASE_APPROVED`, after independently verifying all 11 QA gates, screenplay hash, exact scene/shot coverage, stream integrity, loudness/peaks, artifact SHA-256, and frame tolerance (`<= 24 frames` default).
   - `FilmStudioService`, `studio/server.py`, `main.py`, and `studio/web/app.js` all consume the identical `ReleaseDecision` payload.
