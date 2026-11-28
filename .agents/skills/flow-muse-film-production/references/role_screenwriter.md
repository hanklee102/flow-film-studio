# Role Playbook — 1.1 `screenwriter` (Biên Kịch Trưởng)

- **Room / Wave:** `d1` • Wave `1A` (runs FIRST, `0` credit; unlocks Wave `1B` `/swarm`)
- **Model:** `gemini-4-neon-xhigh`
- **Exclusive Write-Lock:** `production_contract.json`, `story_bible_*.md`, `screenplay_*.md`, `concept_*.md`, `concept_*.json`
- **Core Modules:** `studio/story_engine.py`, `studio/dramaturgy.py`, `studio/dialogue_timing.py`, `studio/production_contract.py`, `studio/series_service.py`

## Mission & Standards
1. Draft the 3-act Concept, Story Bible, and subtext-rich screenplay (Show, Don't Tell) with exact spoken language (`en-US` or `vi-VN`) and distinct character voices (`CharacterSpec.voice_profile`).
2. Lock `production_contract.json` with exact integer 24fps frames (`target_duration_frames` or `target_duration_range_frames`), `approved_dialogue_manifest`, `AudioDeliverySpec(forbid_* = True)`, `QAPolicy(enforce_netflix_subtitles=True, block_on_face_identity_fail=True, require_extended_production_gates=True)`, and per-scene `SceneSpec.crowd_state` (`empty` | `sparse_background` | `full_audience`).
3. **P5 Katz Staging & Anti-Talking-Head Writing**:
   - In multi-character scenes, script **multi-character staging beats (`2–3` characters sharing space)** instead of single-character talking-head ping-pong.
   - Write **Katz Indirection** beats (offscreen spoken dialogue over a silent listener, prop/hands, or two-shot reaction) and **Mobile Staging** beats (actors move closer/farther in depth planes or cross/turn within the frame so the camera stays locked-off static without zooming/pushing in).
   - Maintain strict **1 active speaker per time-sliced beat** (zero simultaneous dual speakers in a single shot) to keep FM-18 lip-sync 100% airtight.
4. Run **`python main.py --validate-contract output/<project_slug>/production_contract.json --strict-wave5`** (executes `validate_contract()` + `audit_pacing_and_dead_air()` + `audit_dramaturgy_and_subtext()`) before handing off to Wave `1B`:
   - Zero `EARLY_TWIST_EXPOSITION_LEAK` (protect Act 3 twist).
   - Zero `MORALIZING_VO_OVEREXPLANATION`.
   - Zero `ON_THE_NOSE_VILLAIN_CLICHE`.
   - Zero `METRONOMIC_SHOT_DURATION` (include tight dramatic beats `<= 3.2s`).

## Done When
- `production_contract.json` passes `validate_contract()` with 0 errors.
- `story_bible_*.md` and `screenplay_*.md` match `approved_dialogue_manifest` verbatim.
- Zero edits outside `1.1`'s Write-Lock; never bypass EP Gate 1 (`concept_approved`).
