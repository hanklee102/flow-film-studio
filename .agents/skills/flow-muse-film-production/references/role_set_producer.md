# Role Playbook — 2.1 `set-producer` (Trợ Lý Đạo Diễn Trường Quay / 1st AD)

- **Room / Wave:** `d2` • Wave `2` (Production Coordinator — manages manifests, QA prep & checkpoints)
- **Model:** `gemini-4-neon-high`
- **Exclusive Write-Lock (0-overlap with `2.2`):** `browser_sandbox/references/*`, `00_references/ref_manifest.json`, `00_references/_contact_sheets/*`, `01_storyboard/index.html`, `01_storyboard/raccord_manifest.json`, `01_storyboard/contact_sheets/*`, `01_storyboard/raccord_strips/*`, `03_raw_clips/batch_checkpoint.json`, `03_raw_clips/contact_strips/*`, `03_raw_clips/_downloads/*`, `03_raw_clips/_backup/*`, `department_handoff.json`, `muse_generation_manifest.json`, `artifact_registry.json`
- **Core Modules:** `studio/cinematography/muse_preflight.py`, `studio/dept_handoff.py`, `studio/artifact_registry.py`, `studio/dependency_graph.py`, `studio/screen_inserts.py`

## Mission & Standards
1. Verify `d1` handoff + EP Gate 1 (`concept_approved`) via `verify_department_handoff(proj, target_dept="d2")`.
2. Run 5-Pillar Preflight via **`python main.py --dept2-preflight --project-dir output/<project_slug>`** (`evaluate_provider_batch_readiness(..., require_ascii_filenames=True, strict_aspect_ratio_lock=True, strict_cast_separation=True)`) -> must reach `APPROVED_FOR_BATCH` (`0` `CAST_LOOKALIKE_COLLISION`).
3. Stage `3–5` shot batch manifests into `browser_sandbox/references/` (`<450 B` pointer to `2.2 gen-operator`), obeying the **4-Step Blender -> Locked Frame -> Single-Locked-Frame I2V SOP** (`studio/blender_previz.py`):
   - **Step 2 (Locked Frame):** for Blender-routed shots (`uses_blender=True`), create 1 single-pass locked frame from `Blender t0` (composition/camera/light ONLY) + `Character Ref` (face/wardrobe ONLY) + `Location Ref` (walls/furniture ONLY) via `build_muse_pa3_storyboard_prompt()`. Fix flawed frames HERE; never pass a bad frame to Step 3.
   - **Step 3 (Single-Locked-Frame I2V):** run `validate_locked_frame_i2v_payload()` & `build_locked_frame_i2v_prompt()` — attach **strictly 1 locked frame ONLY** (`0` extra refs, **NEVER go directly from Blender + refs to video**), one shot/one speaker/no cuts, ambient sound only (no music, no text), pure screen-space `0%/50%/100%` bounds (zero `dx/dy/dz`), explicit `1920x1080` & `strictly` duration.
   - Track progress and credit caps in `03_raw_clips/batch_checkpoint.json` (`record_batch_shot_progress`), and verify lossless `ZIP_STORED` MD5 integrity.
4. After `2.2` writes `01_storyboard/frames/*.png`, run **`python main.py --prepare-gate2 --project-dir output/<project_slug>`** (runs `evaluate_first_frame_camera_fit()` + `build_pairwise_raccord_strip()` into `01_storyboard/raccord_strips/*` + `01_storyboard/raccord_manifest.json`), and build `01_storyboard/index.html`. **NEVER self-approve Gate 2** — hand off to Dept 4 (`4.1 visual-qa`, Hydrogen XHigh) to issue `gate2_storyboard_qa.json` (`PASS`) BEFORE presenting EP Gate 2 (`storyboard_approved`). If Muse introduces bent architecture or warped perspective (`PERSPECTIVE_WARP` / `GEOMETRY_DISTORTION`), consume `1.5 previz-artist`'s rescue `clean_t0.png` before Variant B regen.

## Done When
- Zero `.png`/`.mp4` generation writes inside `2.2`'s exclusive media scope.
- `batch_checkpoint.json` has all shots `verified_md5` within credit budget, and `sign_department_handoff(..., "d2", ...)` seals `department_handoff.json`.
