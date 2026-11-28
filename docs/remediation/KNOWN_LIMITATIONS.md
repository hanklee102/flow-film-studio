# KNOWN LIMITATIONS & SYSTEM BOUNDARIES

**Document:** `docs/remediation/KNOWN_LIMITATIONS.md`  
**Date:** 2026-11-21

---

## 1. Generative AI Non-Determinism (Explicit Honesty Boundary)

1. **Visual Identity & Continuity Cannot Be Guaranteed 100% Deterministically:**  
   External generative video models (Muse AI, Google Veo/Omni) do not guarantee identical facial geometry, wardrobe details, or prop geometry across independent generation batches. Consequently, `QA_06_VISUAL_CONTINUITY` is explicitly marked `subjective=True` and routes uncertain or unscored shots to **`REVIEW_REQUIRED`** for human artistic sign-off rather than fabricating false certainty.
2. **Remote Provider Duration Quantization & Opaque Hyperparameters:**  
   Muse AI (`https://muse.ai/`) quantizes outputs into coarse duration buckets (`6s`, `8s`, `10s`) and does not expose diffusion seeds, CFG scales, or exact backend model identifiers in its web UI. The `ArtifactRegistry` records `model_id=None` for Muse AI rather than fabricating settings, and the EDL engine decouples raw clip duration from timeline duration.

---

## 2. ASR & Alignment Precision Limits

1. **Lightweight Local Whisper (`tiny`/`base` int8) Phonetic Drift:**  
   Local CPU `faster-whisper` models occasionally misspell proper nouns (e.g., `"Ethan owns"` -> `"Ethan Owens"`, `"Vanessa"` -> `"for Nessa"`). `studio/dialogue_timing.py` mitigates this via text normalization and per-line similarity + confidence bands (`< 0.65` confidence or `< 0.90` similarity -> `REVIEW_REQUIRED`), but high-stakes final dialogue QA still benefits from a larger Whisper model (`small`/`medium`) or forced-alignment tooling (`whisperx`) when GPU resources are available.
2. **Automatic Pause Classification Needs Speech/Action Metadata:**  
   While `edl_engine.py` strictly protects all explicitly annotated `DRAMATIC_PAUSE`, `ACTION_BEAT`, and `SCENE_TRANSITION` spans, automated acoustic silence detection alone cannot infer whether an unannotated silent span is an intentional dramatic beat vs. technical padding. By design, when no speech boundaries or pause annotations are supplied, `_compute_protected_bounds()` conservatively preserves the full clip (`[0, raw_frames]`) rather than guessing and cutting editorial content.

---

## 3. Live Cloud Browser Automation Scope

1. **Live Muse AI Video Generation Not Invoked During Automated Tests:**  
   Per non-negotiable engineering principles, no paid model calls or live Muse AI webview generation runs were executed during remediation testing. `MuseProviderAdapter` wraps the live browser hook cleanly, while offline CI and regression verification use `SyntheticLocalProviderAdapter` generating real FFmpeg H.264/AAC test clips.
2. **Pre-Existing Baseline Test Failures on `upgrade/v3.0`:**  
   Two pre-existing tests in `tests/test_v3_foundation.py` (`test_config_preserves_legacy_defaults_and_adds_v3_settings` and `test_baseline_db_migration_preserves_all_legacy_data_and_creates_backup`) were already failing before this remediation due to earlier uncommitted MuseStudio changes (`DEFAULT_SETTINGS['mode'] = 'rotate'` and extended `flow_accounts` columns). Those files were intentionally not reverted to avoid breaking MuseStudio's multi-account rotation workflow.
3. **Interactive Headless Browser DOM Verification of `#fmReleaseQaBadge`:**  
   Server API responses (`/api/v3/films/{id}/release-status`, `/api/v3/films/{id}/evaluate-release`, `/api/film/{id}`) and `studio/web/app.js` rendering logic (`#fmReleaseQaBadge`, `#fmReleaseBlockingMsg`, `#fmRunReleaseQa`) were verified via Starlette `TestClient` and static inspection; live Playwright DOM rendering of the updated badge was not executed in this offline pass.
