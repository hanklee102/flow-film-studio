# Provider Camera Capability Profiles & 12-Movement Preflight Benchmark Report

> **Verification Scope Notice:** All benchmark runs below executed in deterministic **`OFFLINE_SYNTHETIC`** mode (`paid_calls_executed = 0`). Real Muse AI / Veo movement adherence requires explicit user approval (`allow_paid_calls=True`).

## Provider Capability Profiles

| Provider ID | Display Name | Verification Status | Max Duration | Optical Zoom | 360° Orbit | Rack Focus | Multi-Face Dialogue Motion |
|---|---|---|---:|---|---|---|---|
| `muse_video_default` | Muse AI Video (Standard Browser Pipeline) | `OFFLINE_PROFILE_ONLY` | 10.0s | `False` | `False` | `True` | `False` |
| `muse_video_v2` | Muse AI Video v2 (Enhanced Motion Control) | `OFFLINE_PROFILE_ONLY` | 10.0s | `True` | `False` | `True` | `False` |
| `google_veo_3_1` | Google Veo 3.1 | `OFFLINE_PROFILE_ONLY` | 8.0s | `True` | `False` | `True` | `False` |
| `gemini_omni_1_2_flash` | Gemini Omni 1.2 Flash | `OFFLINE_PROFILE_ONLY` | 10.0s | `True` | `False` | `True` | `False` |
| `synthetic_local` | Offline Synthetic CV Test Driver | `SYNTHETIC_TEST_DRIVER` | 15.0s | `True` | `False` | `True` | `False` |

## Offline Synthetic 12-Movement Benchmark (`muse_video_default`)

- **Total Cases:** 12
- **PASS:** 4 | **REVIEW_REQUIRED (subjective):** 8 | **FAIL:** 0
- **Downgraded by Provider Profile:** 1
- **Paid Provider Calls Executed:** 0

| Case ID | Requested Movement | Resolved Movement | Reliability | Stage | Downgraded | Optical Flow Class | Radial Div | Jitter | QA Status |
|---|---|---|---|---|---|---|---:|---:|---|
| `BM_01_SLOW_PUSH_IN` | `slow_push_in` | `slow_push_in` | `RELIABLE` | `VIDEO_GENERATION` | `False` | `push_in` | 0.9545 | 0.5718 | **PASS** |
| `BM_02_DOLLY_OUT` | `dolly_out` | `dolly_out` | `RELIABLE` | `VIDEO_GENERATION` | `False` | `pull_back` | -0.9531 | 0.5486 | **PASS** |
| `BM_03_CRASH_ZOOM` | `crash_zoom` | `crash_zoom` | `EXPERIMENTAL` | `VIDEO_GENERATION` | `False` | `push_in` | 0.9229 | 0.5104 | **REVIEW_REQUIRED** |
| `BM_04_DOLLY_ZOOM` | `dolly_zoom` | `dolly_zoom` | `EXPERIMENTAL` | `VIDEO_GENERATION` | `False` | `push_in` | 0.9545 | 0.5718 | **REVIEW_REQUIRED** |
| `BM_05_WHIP_PAN` | `whip_pan` | `whip_pan` | `PREFER_EDITING` | `POST_PRODUCTION_EDIT` | `False` | `pan_right` | 0.0004 | 0.5723 | **REVIEW_REQUIRED** |
| `BM_06_PARTIAL_ORBIT` | `partial_orbit` | `partial_orbit` | `EXPERIMENTAL` | `VIDEO_GENERATION` | `False` | `pan_right` | 0.0004 | 0.2563 | **REVIEW_REQUIRED** |
| `BM_07_ORBIT_180` | `orbit_180` | `partial_orbit` | `EXPERIMENTAL` | `VIDEO_GENERATION` | `True` | `pan_right` | 0.0004 | 0.2563 | **REVIEW_REQUIRED** |
| `BM_08_ARC_SHOT` | `arc_shot` | `arc_shot` | `EXPERIMENTAL` | `VIDEO_GENERATION` | `False` | `pan_right` | 0.0004 | 0.2563 | **REVIEW_REQUIRED** |
| `BM_09_TRACKING_FOLLOW` | `tracking_follow` | `tracking_follow` | `RELIABLE` | `VIDEO_GENERATION` | `False` | `push_in` | 0.9545 | 0.5718 | **PASS** |
| `BM_10_CRANE_UP` | `crane_up` | `crane_up` | `EXPERIMENTAL` | `VIDEO_GENERATION` | `False` | `tilt_up` | -0.0 | 0.4326 | **REVIEW_REQUIRED** |
| `BM_11_RACK_FOCUS` | `rack_focus` | `rack_focus` | `RELIABLE` | `LENS_FOCUS` | `False` | `static` | -0.0001 | 0.0016 | **REVIEW_REQUIRED** |
| `BM_12_LOCKED_OFF_STATIC` | `locked_off_static` | `locked_off_static` | `RELIABLE` | `VIDEO_GENERATION` | `False` | `static` | -0.0001 | 0.0004 | **PASS** |