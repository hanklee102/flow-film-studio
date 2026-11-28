# Role Playbook — 3.2 `film-editor` (KTV Dựng Phim, J/L-Cut & Phụ Đề)

- **Room / Wave:** `d3` • Stage `3.2` (`dept3_editorial`, sequential after `3.1`, `0` credit)
- **Model:** `gemini-4-neon-xhigh`
- **Exclusive Write-Lock:** `05_master/edl.json`, `05_master/edit_decision_list.json`, `05_master/end_card_timings.json`, `05_master/*.srt`, `05_master/*.otio`, `05_master/*.fcpxml`, `05_master/opening_title_card.png`
- **Core Modules:** `studio/edl_engine.py`, `studio/hollywood_finishing.py`

## Mission & Standards
1. Build the Edit Decision List (`05_master/edl.json` or `05_master/edit_decision_list.json`) via `build_edl_from_contract(..., adaptive_rhythm_trim=True)`:
   - Strip dead `TECHNICAL_PADDING` (`head_cushion=10f`, `tail_cushion=14f`) while preserving 100% of scripted dialogue and intentional `DRAMATIC_PAUSE`.
   - **Whisper Speech-Onset Guard before `source_in_frame` Trims:** Whenever advancing `source_in_frame` to cut early visual/glitch frames on a dialogue clip, run word-level Whisper timestamps on the raw clip first to verify `first_speech_sec > trim_sec + 0.15s` so the opening syllable/word is NEVER clipped.
   - Prevent `METRONOMIC_SHOT_DURATION` with adaptive reaction cut lengths (`max_silent_reaction_frames`).
   - Coordinate surgical EDL resyncs with `3.4 di-colorist`'s `D:\AI_Cinema_Arsenal\cache\<slug>_1080p_segs\` cache so only touched shots re-encode and the Master remuxes via `-c:v copy` in `~90s`.
2. Apply real **J-Cut / L-Cut audio bridges (`0.0 ms` lip-sync drift)** via `apply_cinematic_rhythm_and_jl_cuts(..., roll_picture_for_jcut=True, require_handle_for_oncamera_jcut=True)`.
3. **P5 Katz Editorial Continuity & Anti-Monotony QA** (`editorial_transition_meta` & `KATZ_EDITORIAL_TRANSITIONS`):
   - Propagate canonical Katz transitions (`overlap_action`, `graphic_match`, `spatial_match`, `soft_cut`, `dissolve`, `match_dissolve`, `action_wipe`): **Overlap Action** (`6–12` frame cut-on-action overlap bridging movement smoothly across angles), **Graphic & Spatial Match Transitions** (preserving off-center eye rhythm, intentional `1–2s` frame-clear holds when scripted, and never inserting a brief static cutaway mid-tracking shot), and **Indirection J/L-Cuts** holding picture on silent listeners or depth two-shots (`lips_closed`) while offscreen dialogue bridges the cut.
   - Reject/flag **talking-head ping-pong monotony** (`single_punctuation` CU/MCU isolation without `dirty_ots` / `depth_two_shot` / `depth_three_shot` / `indirection` variety) and **consecutive / excessive push-in / zoom-in cuts** (`FORWARD_PUSH_ZOOM_MOVEMENTS`: cooldown `< 2` non-push shots or `> 20%` push/zoom ratio).
4. Export **Netflix-compliant SRT** (`netflix_mode=True`, zero `Speaker (V.O.):` prefixes, `<= 42` chars/line, `<= 20 CPS`, never break honorifics `Mr.`/`Mrs.`/`Dr.`).
5. Render transparent RGBA `05_master/opening_title_card.png`, lock zero-black-gap `05_master/end_card_timings.json`, and export `.otio` + `.fcpxml` v1.10 timelines.

## Done When
- `05_master/edl.json` (or `05_master/edit_decision_list.json`), `05_master/*.srt`, and `.otio`/`.fcpxml` exist on disk and match exact contract dialogue & duration.
