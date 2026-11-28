# MIGRATION GUIDE — LEGACY STORY BIBLES TO V4 PRODUCTION CONTRACTS

**Document:** `docs/remediation/MIGRATION_GUIDE.md`  
**Date:** 2026-11-21

---

## 1. Backward Compatibility Policy

Existing projects stored in SQLite (`data/flow_studio.db`) and legacy `story_bible.json` files (such as `output/the_last_wedding_gift/story_bible.json`) remain fully readable and importable without destructive database migrations.

---

## 2. Migrating a Legacy `story_bible.json` to `ProductionContract`

### Via CLI
Validate any legacy `story_bible.json` or V4 `production_contract.json` immediately:
```powershell
python main.py --validate-contract output/the_last_wedding_gift/story_bible.json
```
Exit code `0` indicates `PASS`; exit code `2` indicates `FAIL` or `REVIEW_REQUIRED` with full JSON diagnostics.

### Via Python API
```python
from studio.production_contract import import_legacy_story_bible, validate_contract, render_validation_report

contract = import_legacy_story_bible(
    "output/my_project/story_bible.json",
    target_duration_sec=240.0,  # Optional override; defaults to budget.minutes * 60
    fps_num=24,
    fps_den=1,
)
report = validate_contract(contract)
print(render_validation_report(report))

if report.valid:
    contract.save("output/my_project/production_contract.json")
```

### Via HTTP API
```http
POST /api/v4/contracts/validate
Content-Type: application/json

{
  "story_bible": { ... },
  "target_duration_sec": 240.0
}
```
Returns HTTP `200` if valid, or HTTP `422` with structured `QA_01`, `QA_02`, and `QA_03` diagnostics.

---

## 3. Running Independent Release Evaluation on Existing Films

### Via CLI
```powershell
python main.py --evaluate-release production_contract.json path/to/MASTER.mp4
```

### Via HTTP API & Dashboard
1. Trigger release evaluation:
   `POST /api/v3/films/{film_id}/evaluate-release` (alias `/api/v4/films/{film_id}/evaluate-release`)
2. Query persisted release state:
   `GET /api/v3/films/{film_id}/release-status` (also surfaced on `GET /api/film/{film_id}` and `GET /api/v3/films/{film_id}/overview`)
3. In the Web UI (`Làm phim`), click **Kiểm định QA** (`#fmRunReleaseQa`) to execute the 11-gate `ReleaseManager` and update the live `#fmReleaseQaBadge` indicator (`RELEASE_APPROVED`, `BLOCKED`, `FAILED`, `REVIEW_REQUIRED`).

---

## 4. Upgrading Custom Assembly Scripts to EDL Rendering

Legacy scripts calling `assemble_film_mp4(...)` continue to work unchanged. For new productions requiring strict frame-accurate duration conformance, dramatic pause protection, and EDL-aligned BGM/SRT, replace raw concatenation with:

```python
from studio.edl_engine import build_edl_from_contract, ShotMediaTimingInput, PauseSpan
from studio.postprod import assemble_from_edl

edl = build_edl_from_contract(contract, shot_timing_inputs)
if edl.feasibility.status == "PASS":
    result = assemble_from_edl(edl, contract, "master.mp4", srt_path="master.srt")
```
