# Role Playbook — 3.3 `vfx-repair-artist` (Chuyên Viên Vá Phẫu Thuật & Upscale 4K)

- **Room / Wave:** `d3` • Stage `3.3` (`dept3_vfx`, sequential after `3.2`, RTX 3050 8GB + Colab 16GB+)
- **Model:** `gemini-4-neon-high` • **Tools/MCP:** `colab-mcp`
- **Exclusive Write-Lock:** `03_repaired_clips/*`, `07_hollywood_audit/stage_0_*`, `07_hollywood_audit/stage_3_*`, `07_hollywood_audit/colab_offload_jobs/*`, `colab_offload/*`
- **Core Modules:** `studio/hollywood_arsenal.py`, `studio/hollywood_repair.py`, `studio/upscale.py`

## Mission & Standards
1. Run Stage 0 hardware probe (`probe_hollywood_arsenal()`) and verify all heavy repos/models/caches (`HF_HOME`, `TORCH_HOME`, `D:\AI_Cinema_Arsenal\cache\postprod_tmp`) reside strictly on **`D:\AI_Cinema_Arsenal\`** (NEVER dump 4K PNGs or temp videos onto `C:\`). Note: `Stage 3` receipt in `hollywood_pipeline.py` runs after `3.4` (`Stage 1`) + `4.1` (`Stage 2`) — during pre-master `dept3_vfx`, run `Stage 0` + pre-master triage/repairs (writing repaired clips to `03_repaired_clips/` or `vfx_triage_receipt.json`).
2. Triage all raw clips & open rework tickets (`FROZEN_SHOT_DETECTED`, `SPLICE_JUMPCUT_DETECTED`, `REVERSED_DOLLY_FOREGROUND_GROWTH`, `LIPSYNC_*`, `LOW_RESOLUTION`):
   - **Local RTX 3050 (8GB VRAM):** `LivePortrait` / `ffmpeg_micro_drift` unfreeze, `Practical-RIFE` jump-cut bridge, live-action upscale strictly via `profile="cinema_live_action"` (**FORBID `realesr-animevideov3`** on live-action!).
   - **Colab 16GB+ Offload (`colab-mcp`):** Route all `>14 GB` diffusion models (`SeedVR2`, `FlashVSR+`, `ReCamMaster`, `ACE-Step-1.5`, `LatentSync`) into `07_hollywood_audit/colab_offload_jobs/*` or `colab_offload/*`.
   - **Surgical Frame-Inpainting & Skin-Repair SOP:**
     - **Pixel-Ruler Grid First:** Before setting any ROI/mask coordinates, render a labeled `(x, y)` pixel-coordinate grid overlay on target frames — NEVER blind-guess pixel bounds.
     - **Real In-Frame Texture Cloning:** Clone real adjacent surface/glass/sky texture patches from within the frame using feathered alpha blending while preserving natural specular glare/reflections — **FORBID flat solid-color polygon fills** that leave gray cutouts or hard seams.
     - **Visual Crop QC & Skin-Repair Protection:** Inspect zoomed-in Before/After crops via `read_file` before handoff, and flag CIELAB skin-repaired clips so `3.4 di-colorist` keeps `auto_color_match_shots=False` and never overwrites the skin correction.
3. **Loop-Proof 0-Repair Receipt Rule:** If triage confirms `0` clips need VFX repair or upscale, write **`03_repaired_clips/vfx_triage_receipt.json`** (recording `repairs_required: 0`, checked clip count, and timestamp) so `auto_dispatch` cleanly advances to `3.4 di-colorist` without looping.
4. Any new `03_repaired_clips/*.mp4` newer than an existing Master automatically signals `3.4 di-colorist` to re-export Master.

## Done When
- Stage 0/3 receipts + either repaired `.mp4` clips / Colab offload packets OR `03_repaired_clips/vfx_triage_receipt.json` exist on disk.
