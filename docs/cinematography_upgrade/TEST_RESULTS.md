# Evidence-Based Test Results

## Automated Regression Suite Summary

Executed on `Windows / Python 3.12.10 / pytest 9.1.1 / OpenCV / FFmpeg 8.0.1` with **zero paid AI provider calls**:

```powershell
python -m pytest tests/test_youmind_muse_integration.py tests/test_cinematography_engine.py tests/test_speaker_isolation_lipsync.py tests/test_systemic_remediation.py tests/test_dramaturgy_and_postprod.py tests/test_v3_postprod_master.py tests/test_core_upgrades.py tests/test_all_ui_endpoints.py -v --tb=short
```

| Test Suite | Passed | Failed | Runtime Scope |
|---|---:|---:|---|
| `tests/test_youmind_muse_integration.py` | **8** | 0 | Character/costume/scene ref preflight, single-speaker & silent-listener lip-sync preflight, controlled single-variable A/B testing (preserving both variants), strict audio policy + OpenCV burned-in subtitle detection + `QA_06D_STRICT_AUDIO_POLICY` ReleaseManager block, persistent prompt versioning (`ArtifactRegistry`), 5-pillar provider batch-readiness benchmark, quality-based fallbacks + EDL routing, end-to-end Starlette API |
| `tests/test_cinematography_engine.py` | **17** | 0 | All 61 movements, provider downgrades, Auto Director & intensity budget, 180°/eyeline/costume continuity, 13-section Muse prompts (7 signature moves), OpenCV Farneback optical-flow QA, 12-movement offline benchmark + paid call block, EDL J/L-cuts & ReleaseManager rejection, Starlette API persistence & selective invalidation, revised 31-shot `THE LAST WEDDING GIFT` 240.0s plan |
| `tests/test_speaker_isolation_lipsync.py` | **10** | 0 | Single-speaker isolation, dual-mouth OpenCV detection, off-screen external audio, uncertain evidence `REVIEW_REQUIRED`, single-shot recovery |
| `tests/test_systemic_remediation.py` | **19** | 0 | ProductionContract math, EDL frame-accurate assembly, 11 QA gates, ReleaseManager cloud-bypass guard, historical `THE LAST WEDDING GIFT` defect blocking |
| `tests/test_dramaturgy_and_postprod.py` | **15** | 0 | Legacy dramaturgy, 180° side locking, BGM ducking, FFmpeg assembly backward compatibility |
| `tests/test_v3_postprod_master.py` | **4** | 0 | Loudness presets, Stage 10 master validator |
| `tests/test_core_upgrades.py` | **3** | 0 | Multi-lighting scene plates, screen insert transitions |
| `tests/test_all_ui_endpoints.py` | **4** | 0 | Existing web UI API compatibility |
| **TOTAL** | **80** | **0** | **62.63s — 100% PASS** |

## Scope Boundary: Offline Verified vs. Live Provider Verification Required

- **Verified Offline (100% deterministic, 0 paid calls):**
  - Camera movement registry semantics (`rack_focus` = `LENS_FOCUS_OPERATION`, Category G = `EDIT_TRANSITION`).
  - Provider capability resolution, conservative downgrading, and `PaidProviderCallBlockedError` guardrail.
  - Auto Director emotion heuristics, `VisualIntensityBudget` restraint, and automatic jump-cut avoidance.
  - Spatial continuity validation (180° axis, opposing eyelines, lighting & costume locks).
  - 13-section operational Muse prompt compilation & visible-only character reference enforcement.
  - OpenCV Farneback dense optical-flow measurement on synthetic static, push-in, pull-back, pan, shake, and rack-focus videos.
  - EDL metadata & transition integration, `QA_06C_CINEMATOGRAPHY_MOTION`, and `ReleaseManager` rejection of defective clips.
  - Starlette API persistence (`cinematography_plan.json`), locked camera protection, and single-shot selective invalidation.
  - Revised 31-shot 240.0s (`5760f`) plan for `THE LAST WEDDING GIFT` with `0` continuity errors.
- **Requires Explicit User Approval for Live Paid Provider Tests:**
  - Real Muse AI / Google Veo / Gemini Omni visual adherence to complex moves (`dolly_zoom`, `crash_zoom`, `arc_shot`, `partial_orbit`, `crane_up`) and subjective aesthetic review.
