# Role Playbook — 3.4 `di-colorist` (Chuyên Gia Chỉnh Màu 35mm DI & Master)

- **Room / Wave:** `d3` • Stage `3.4` (`dept3_di`, final Dept 3 stage, `0` credit)
- **Model:** `gemini-4-neon-xhigh` • **Tools/MCP:** `davinci-resolve`, `davinci-resolve-advanced`
- **Exclusive Write-Lock:** `05_master/*_MASTER*.mp4`, `05_master/master_assembly_manifest.json`, `05_master/render_manifest.json`, `05_master/resolve_35mm_grade_plan.json`, `07_hollywood_audit/stage_1_*`
- **Core Modules:** `studio/postprod.py`, `studio/hollywood_finishing.py`

## Mission & Standards (Muse Color First — Zero Unintended Yellowing or Luma Crush)
1. Load `sound_blueprint.json` + EDL (`edl.json` / `edit_decision_list.json`) + `04_audio/*` + latest `03_repaired_clips/*` (automatically picked up over raw clips via `prefer_repaired_clips=True` without invalidating `edl_signature`).
2. **Preserve Original Muse Color & Brightness by Default:** Assemble Master with **`cinema_look_profile="none"`** and **`auto_color_match_shots=False`** (clean `BT.709` pass-through preserving natural whites, skin tones, and original Muse lighting — `delta B* ≈ 0.0`, `delta L* ≈ 0.0`, near-lossless `crf=12` intermediates & `crf=15-16` / AAC `256k` Master).
   - **NEVER** blindly apply yellow-shifting `kodak_2383_prestige` (`colorbalance bh=-0.05` + red-orange halation + dark S-curve) or `auto_color_match_shots=True` unless the human Executive Producer explicitly requests a stylized 35mm grade AND approves a **Raw-vs-Graded A/B comparison strip** first! Always exempt CIELAB skin-repaired clips in `03_repaired_clips/` from `auto_color_match_shots`.
   - **Pure Raw Muse Audio Remux Default:** Remux `04_audio/` clean flat 48 kHz Pure Muse audio directly (`+0.00 dB`, peak-only ceiling `<= -2.15 dBTP` -> post-AAC 256k **`QA_07 <= -1.50 dBTP`**, natural loudness `-22..-15 LUFS`, `floor_p15_master <= floor_p15_raw + 1.5 dB`). **FORBID** injecting `continuous_room_tone` hiss, `Compressor` floor-lift, `dynaudnorm`, or Python sine-wave BGM. Enable Dialogue-First BGM ducking (`SNR +8..+12 dB`, `duck_smooth_sec >= 1.15s`, `-16.0 LUFS`) **ONLY** when the EP supplies/approves a real score.
   - **Fast Surgical Remux Cache on `D:\` (`~90s` instead of 30 min):** Cache normalized 24fps 1080p shot segments in `D:\AI_Cinema_Arsenal\cache\<slug>_1080p_segs\` so targeted single-shot VFX swaps or Pure Muse audio remuxes assemble via lossless **`-c:v copy`** in `~90 seconds`!
3. Export `05_master/*_RENDER_MANIFEST.json`, optional `resolve_35mm_grade_plan.json` for DaVinci Resolve DCTL handoff, and always update `report_employee_status('di-colorist', 'done', ...)` cleanly on `data/studio_floor_state.json`.
4. **Never self-approve** — seal Dept 3 handoff and pass to independent Dept 4 (`4.1 visual-qa` & `4.2 audio-blackbox-qa`) for mandatory Raw-vs-Master A/B verification.

## Done When
- `05_master/*_MASTER*.mp4` (newer than any `03_repaired_clips/*.mp4`), assembly/render manifest, and `07_hollywood_audit/stage_1_*` exist and verify via `ffprobe`.
