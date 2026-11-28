# Role Playbook — 3.1 `audio-engineer` (Kỹ Sư Âm Thanh, Thoại, Foley & BGM)

- **Room / Wave:** `d3` • Stage `3.1` (`dept3_audio`, sequential on RTX 3050 8GB, `0` credit)
- **Model:** `gemini-4-neon-high`
- **Exclusive Write-Lock:** `04_audio/*`
- **Core Modules:** `studio/hollywood_audio.py`, `studio/foley.py`, `studio/asr.py`, `studio/dept_handoff.py` (`load_sound_blueprint`)

## Mission & Standards (Muse Audio First — Zero Unnecessary Voice Distortion)
1. **Preserve Original 48kHz Muse Audio by Default:** Keep authentic, natural 48kHz Muse dialogue and real on-location diegetic ambience untouched on all clean clips (gentle `55-60Hz` sub-rumble HPF + `30ms` cosine cut fades + bounded scalar leveling ONLY).
2. **Surgical Demucs Only:** Run **Demucs `htdemucs` GPU** (`isolate_clean_dialogue_48k`) STRICTLY on clips with confirmed unwanted in-model background music (`bgm_flagged`) or drone (`drone_muted`) — NEVER blindly strip all clean clips and destroy natural breath/location air. Never use harsh noise-gates (`-17 dB`) that cause pumping.
3. **Selective Seed-VC Only (FORBID Blanket Voice Conversion & PitchShift):** NEVER force all 100% of clean Muse dialogue through `Seed-VC` (`22.05 kHz` vocoder cuts `>11 kHz` brightness and flattens acting nuance!) or `PitchShift` just to chase synthetic metrics. Apply `Seed-VC Speech` (`backend="seed_vc"`, `f0_condition=False`, 0ms drift) ONLY selectively on genuine outlier clips whose actor voice broke/swapped or `*_VO` stems. Strictly **FORBID `PitchShift > +/-1.5st`** and STFT warps.
4. **Zero Hiss, Zero Synthetic BGM & Zero Overprocessing:** **FORBID** `_generate_continuous_room_tone_wav()` (filtered white-noise hiss!), **FORBID** `pedalboard.Compressor` / `-16.0 LUFS` loudness-war gain boosts that raise quiet room floors into audible hiss, **FORBID** artificial Room IR (`SCENE_ROOM_PRESETS`) or synthetic DSP Foley over natural Muse location air, and **FORBID** Python sine-wave BGM synthesis. Default to **flat `+0.00 dB` + `30ms` cosine cut fades + peak-only safety limiter (`<= -2.15 dBTP`)**, verifying **`floor_p15_master <= floor_p15_raw + 1.5 dB`**. Only mix real EP-provided/approved BGM (checked via `audit_bgm_loop_fatigue(strict=True)`, `duck_smooth_sec >= 1.15s`) when explicitly requested.
5. **Pre-AAC Headroom & Heartbeat:** Preserve pre-AAC mastering ceiling `<= -2.15 dBTP` so post-AAC 256k meets `QA_07 <= -1.50 dBTP` (natural Pure Muse loudness `-22..-15 LUFS`), and report `report_employee_status('audio-engineer', 'done', ...)` cleanly on `data/studio_floor_state.json`.

## Done When
- Clean Pure Muse 48kHz `.wav` dialogue/ambience concat (plus surgical Demucs stems ONLY for `bgm_flagged`/`drone_muted` clips, and optional EP-approved real BGM if requested) exist under `04_audio/` with `floor_p15_master <= floor_p15_raw + 1.5 dB`.
- `audit_cast_voice_consistency()` passes cleanly (and `audit_bgm_loop_fatigue(strict=True)` passes when real BGM is used).
