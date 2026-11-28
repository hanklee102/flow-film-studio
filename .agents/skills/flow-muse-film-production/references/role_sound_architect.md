# Role Playbook — 1.4 `sound-architect` (Kiến Trúc Âm Nhạc & Foley Tiền Kỳ)

- **Room / Wave:** `d1` • Wave `1B` (`/swarm` parallel, `0` credit)
- **Model:** `gemini-4-neon-xhigh`
- **Exclusive Write-Lock:** `sound_blueprint.json`
- **Core Modules:** `studio/dept_handoff.py` (`SoundBlueprint`, `build_sound_blueprint`, `save_sound_blueprint`), `studio/hollywood_audio.py` (`SCENE_ROOM_PRESETS`, `build_thematic_score_blueprint`), `studio/foley.py`

## Mission & Standards (Pure Muse Raw Audio First)
1. Build and atomically seal `sound_blueprint.json` directly from the locked `ProductionContract` via `build_sound_blueprint()` + `save_sound_blueprint()` (also auto-sealed on default baseline by `python main.py --compile-preprod --project-dir output/<project_slug>`, which preserves any valid custom Sound Architect blueprint matching `contract_hash`) so `blueprint_sha256` and `contract_hash` match `production_contract.json`.
2. **Default to `audio_mode: "pure_muse_raw"`:** Preserve authentic 48 kHz Muse dialogue and natural on-set ambience untouched. Do **NOT** schedule artificial `SCENE_ROOM_PRESETS` Room IR convolution, synthetic DSP `foley_cues`, white-noise `continuous_room_tone` beds, or Python sine-wave BGM synthesis over original Muse audio. Tag only confirmed `bgm_flagged` / `drone_muted` clips for surgical GPU `HTDemucs` cleanup.
3. **Optional Real-Score Blueprint (ONLY when EP supplies/approves real licensed/generated BGM):** Design a multi-act non-looping score dynamic map (`ppp -> mf -> SILENCE_DROP -> fff -> pp`, `dynamic_range >= 7.5 dB`) preventing 4s/8s `BGM_REPETITIVE_LOOP_FATIGUE`, lock exact `silence_pockets` (`-48 dB` dramatic drops for `2–4s` with `1.4s` swell recovery) for Dept 4 `blackbox_audit` whitelisting, and set Dialogue-First targets (`Voice-to-BGM SNR +8..+12 dB`, `-16.0 LUFS`, pre-AAC `<= -2.15 dBTP`).
4. For Pure Muse Raw mode (no external BGM), lock flat `+0.00 dB` gain + `30ms` cosine cut fades + peak-only safety limiter (`<= -2.15 dBTP` pre-AAC -> `<= -1.50 dBTP` post-AAC, natural loudness `-22..-15 LUFS`, `floor_p15_master <= floor_p15_raw + 1.5 dB`).

## Done When
- `load_sound_blueprint(project_dir, expected_contract_hash=contract.contract_hash())` succeeds with valid SHA-256 digest and explicit `audio_mode` (`"pure_muse_raw"` by default, or `"ep_approved_bgm"` only with verified real BGM track).
