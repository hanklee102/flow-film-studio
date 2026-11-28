# Role Playbook — Legacy Alias `qa-inspector` (Split into `4.1 visual-qa` + `4.2 audio-blackbox-qa`)

> **Notice (14-Staff Architecture `5+2+4+3`):** The former single `4.1 qa-inspector` role has been split into **two specialized, 0-overlap, 100% READ-ONLY cross-variant QA inspectors** (both running `gemini-4-hydrogen-xhigh`):
>
> 1. **`4.1 visual-qa`** — [`role_visual_qa.md`](role_visual_qa.md): Gate 2 Storyboard / Raccord / Perspective QA (`06_qa_reports/gate2_storyboard_qa.json`), Gate 4 Atomic 5-point Clip QC (`06_qa_reports/gate4_atomic_qc.json`), Blender Previz adherence & Muse geometry rescue routing (`PERSPECTIVE_WARP` / `GEOMETRY_DISTORTION` -> `1.5 previz-artist`), Stage 2 Visual QA (`07_hollywood_audit/stage_2_*`), and `master_keyframe_strip.png` inspection.
> 2. **`4.2 audio-blackbox-qa`** — [`role_audio_blackbox_qa.md`](role_audio_blackbox_qa.md): Direct Master MP4 Whisper ASR 100% dialogue, `QA_06G` cast voice consistency, `QA_07` post-AAC `<= -1.50 dBTP`, `QA_12` Black-Box `rea-video` audit (`06_qa_reports/blackbox_audit_report.json`), full-duration audio listen (`45–60s` chunks + `stems/vocals.wav`), Stage 4 Hollywood chain (`07_hollywood_audit/stage_4_*`), and `release_decision.json` / Inspection Pack for human-only EP `RELEASE_APPROVED`.
>
> **Backwards Compatibility:** `studio/dept_handoff.py` retains `LEGACY_EMPLOYEE_ALIASES = {"qa-inspector": "visual-qa"}` so legacy callers, heartbeats, and tests resolve seamlessly while still blocking all automated actors from signing human EP gates (`reject_automated_actor=True`).
