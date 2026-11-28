# Migration & Usage Guide — Cinematic Director Engine

## Backward Compatibility

- All existing film projects, legacy `story_bible.json` files, SQLite tables, and historical outputs (`output/the_last_wedding_gift/*`, `audit/*`) remain 100% intact and readable.
- Cinematography plans are stored side-by-side per project at `<film_dir>/cinematography_plan.json` without mutating legacy database columns or historical artifacts.

## Python API Quickstart

```python
from studio.cinematography import (
    CinematographyDirector,
    VisualIntensityBudget,
    compile_cinematic_muse_prompt,
    evaluate_clip_camera_motion,
)

# 1. Direct a film with restrained visual intensity budget
director = CinematographyDirector(
    provider="muse_video_default",
    cinematography_style="prestige_drama",
    budget=VisualIntensityBudget(max_aggressive_per_scene=1, max_aggressive_per_film=2),
    allow_experimental=False,
)
plan = director.direct_film(
    production_id="my_short_film",
    fps=24,
    target_duration_frames=5760,
    shot_inputs=[...],
)

# 2. Compile 13-section operational Muse AI prompt for Shot 1
compiled = compile_cinematic_muse_prompt(
    plan.shots[0],
    fps=plan.fps,
    character_registry={"ETHAN": {"appearance": "33yo man in bespoke black tuxedo"}},
    all_film_character_ids=["ETHAN", "VANESSA"],
)
print(compiled.full_prompt)

# 3. Verify generated video clip via OpenCV Farneback optical-flow QA
qa_result = evaluate_clip_camera_motion(
    "path/to/shot_01.mp4",
    expected_movement_id=plan.shots[0].camera_movement.movement_id,
    shot_id=plan.shots[0].shot_id,
)
print(qa_result.status, qa_result.measured_metrics)
```

## HTTP API Endpoints (`/api/v4/cinematography*`)

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/v4/cinematography/movements` | Returns all **74** movements, 7 categories, extended shot sizes (9 canonical + P5 Katz `full_shot`/`two_shot`/`three_shot`), camera levels, 13 emotion profiles (+66 synonyms), 4 style profiles, and provider capability profiles. |
| `GET` | `/api/v4/films/{film_id}/cinematography` | Loads (or auto-initializes) persistent `cinematography_plan.json` with live 13-section prompt previews. |
| `POST` | `/api/v4/films/{film_id}/cinematography/auto-direct` | Re-runs Auto Director on unlocked shots while preserving any shot with `camera_locked=true`. |
| `PUT` | `/api/v4/films/{film_id}/cinematography/shots/{shot_id}` | Saves a manual shot override, logs a `PromptVersionRecord`, re-validates continuity, returns live prompt preview + `selective_invalidation`. |
| `POST` | `/api/v4/films/{film_id}/cinematography/preflight` | Runs 5-pillar YouMind/Muse preflight & batch-readiness benchmark (character/scene refs, single-speaker/silent-listener lip-sync, camera reliability, strict audio policy, duration compliance). Blocks live paid calls unless `allow_paid_calls=true`. |
| `GET` | `/api/v4/films/{film_id}/cinematography/prompt-versions` | Lists persisted `PromptVersionRecord` history (template version, ref SHA-256 hashes, model identity, params, QA outcomes) and A/B experiments from `ArtifactRegistry`. |
| `POST` | `/api/v4/films/{film_id}/cinematography/shots/{shot_id}/quality-fallback` | Proposes (and optionally applies with selective invalidation) simpler camera framing or EDL editing alternatives (`controlled_push_in`, `reaction_insert`, `whip_pan_transition`). |
| `POST` | `/api/v4/films/{film_id}/cinematography/shots/{shot_id}/ab-test` | Runs controlled single-variable A/B prompt testing, preserving BOTH Variant A and Variant B prompt versions & artifacts in `ArtifactRegistry` and recording `IMPROVED`/`REGRESSED`/`NEUTRAL`. |
| `POST` | `/api/v4/cinematography/prompt-preview` | Compiles a live 13-section operational Muse prompt from any `CinematicShotSpec` payload without disk writes. |

## Web UI Controls (`#fmCinePanel`)

Open any Film project in Flow Film Studio to access the **Cinematography Director Engine** panel directly above the shot list:
1. Switch between **Auto Director**, **Manual Director**, and **Hybrid (Auto + Locked)**.
2. Choose any of the **74 camera movements**, **Shot Size** (including P5 Katz `full_shot`/`two_shot`/`three_shot`), **Camera Level**, **Motion Intensity**, and **Duration (frames)** (optical coupling & Push/Zoom `<= 20%` caps are enforced automatically).
3. Toggle **Lock Camera** to protect hero shots from Auto Direct overwrites.
4. Inspect the real-time **Lip-Sync Risk & Continuity badge** and **Live 13-Section Muse Prompt Preview**.
5. Click **Save Override & Preview** or **Selective Regenerate Shot** to update and invalidate ONLY that single shot without touching unrelated approved shots.
