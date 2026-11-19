# Flow Film Studio — Rollback & Recovery Guide (v3.0 -> v1.0 Baseline & Checkpoints)

This guide provides exact, verified checkpoints and step-by-step procedures to roll back Flow Film Studio 3.0 on branch `upgrade/v3.0` either to an earlier V3 milestone commit or cleanly back to the pre-3.0 `v1.0` baseline (`main`), as well as reversing the `V001_v3_foundation` SQLite schema migration or restoring from verified online SQLite backups.

---

## 1. Verified Git & Database Checkpoints

| Checkpoint | Value |
| --- | --- |
| **Repository Path** | `c:\Users\Admin\Desktop\clone app\flow_film_studio` |
| **Baseline Git Branch** | `main` |
| **Baseline Git Commit (`v1.0`)** | `e2dc491ec65276431ad567f5f78ebd848f4c0c18` (`chore(baseline): Flow Film Studio v1.0 baseline before 3.0 upgrade`) |
| **Milestone 0 Docs Commit** | `37728e1c7c8753cbc79255070514e683fd369a98` (`docs(baseline): add pre-v3.0 baseline audit and rollback guide`) |
| **Milestone 1 Foundation Commit** | `e5ba7d3dd0af8d5c4ca9345c8f75a75949da76cc` (`feat(v3): milestone 1 data foundation, migrations, state machine, and dependency graph`) |
| **Milestones 2–5 + Flow Hardening Commit** | `48fdaa0c526c67ce2b0c638433fa8abb2a792626` (`feat(v3): milestones 2-5 story, preprod, generation/qc, postprod/master, and flow hardening`) |
| **Milestone 6 Integration & UI 3.0 Commit** | `62148464e3cf3b8b5b78131396fa2fad23278824` (`feat(v3): milestone 6 pipeline integration, v3 api, recovery, and ui 3.0`) |
| **Milestone 7 Hotfix — Nocturnal Lighting** | `b73e32d3e10425759a7f7cd57cee3a9254248486` (`fix(v3): align nocturnal interior lighting across story_engine and preprod_engine`) |
| **Milestone 7 Hotfix — Outro Fade Edge Silence** | `ba7d7f07503f1bf7cee44bdb3442bdc7b8e886bb` (`fix(v3): allow natural <=1.6s outro audio fade at edges in master validator`) |
| **Active Upgrade Branch** | `upgrade/v3.0` |
| **Pre-V3 Baseline Backup Path** | `backups/pre_v3_baseline/flow_studio_baseline.db` (`229,376` bytes, `PRAGMA integrity_check = ok`) |
| **Pre-V3 Baseline Backup SHA-256** | `0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79` |
| **Auto Pre-Migration Backup Path** | `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db` (`229,376` bytes, `PRAGMA integrity_check = ok`) |
| **Auto Pre-Migration Backup SHA-256** | `0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79` (verified via `.manifest.json`) |
| **Backup Table Row Counts (`v1.0`)** | `app_settings`: 1, `films`: 1, `flow_accounts`: 1, `gen_quota_log`: 35, `series`: 0, `shots`: 12, `studio_queue`: 0 |
| **Live Migrated `data/flow_studio.db`** | `483,328` bytes, `schema_migrations`: `[(1, 'V001_v3_foundation', '2026-11-19T11:30:52+00:00')]`, `PRAGMA integrity_check = ok` |
| **Baseline `pytest -q` (`v1.0`)** | `46 passed in 171.29s (0:02:51)` (verified `46 passed in 167.91s` post-Milestone 0 docs) |

> [!WARNING]
> **NEVER run `git clean -fdx`** inside this repository! The `-x` flag removes gitignored directories and files, which would permanently destroy `data/flow_studio.db`, `data/pre_migration_backups/`, `data/chrome_profile/`, `backups/`, and `output/`.

---

## 2. Rolling Back Source Code via Git

> [!IMPORTANT]
> Stop any running Flow Film Studio Python/Uvicorn process (`main.py`) and close active background workers before checking out or resetting code.

### Option A — Non-destructive switch back to untouched `main` (`v1.0` baseline)

Use this to run or inspect the `v1.0` baseline while keeping all `upgrade/v3.0` commits intact on the upgrade branch:

```powershell
Set-Location "c:\Users\Admin\Desktop\clone app\flow_film_studio"

git status --short
git checkout main

# Verify HEAD matches the exact v1.0 baseline commit:
git rev-parse HEAD
# Expected: e2dc491ec65276431ad567f5f78ebd848f4c0c18
```

If you have uncommitted local edits in your working tree that you intentionally want to discard before switching, run `git checkout -- .` before `git checkout main`.

### Option B — Hard reset `upgrade/v3.0` to `v1.0` baseline (or any earlier V3 milestone commit)

Use this to roll `upgrade/v3.0` back to `e2dc491ec65276431ad567f5f78ebd848f4c0c18` (or a specific V3 checkpoint such as `62148464e3cf3b8b5b78131396fa2fad23278824`, `48fdaa0c526c67ce2b0c638433fa8abb2a792626`, or `e5ba7d3dd0af8d5c4ca9345c8f75a75949da76cc`) while preserving gitignored `data/`, `backups/`, and `output/`:

```powershell
Set-Location "c:\Users\Admin\Desktop\clone app\flow_film_studio"

git checkout upgrade/v3.0

# Roll back completely to v1.0 baseline:
git reset --hard e2dc491ec65276431ad567f5f78ebd848f4c0c18

# Or roll back only to an intermediate V3 checkpoint (example: Milestone 6 integration):
# git reset --hard 62148464e3cf3b8b5b78131396fa2fad23278824

# Remove only untracked non-ignored files if needed (NEVER pass -x):
git clean -fd

# Verify clean working tree and baseline tests:
git status --short
pytest -q
```

### Option C — Restore individual source files without full branch rollback

```powershell
git restore --source=e2dc491ec65276431ad567f5f78ebd848f4c0c18 -- <relative/path/to/file.py>
```

---

## 3. Rolling Back V3 Database Schema Migration (`V001_v3_foundation` -> Version `0`)

Because `data/flow_studio.db` was migrated to schema version `1` (`V001_v3_foundation`) via `studio/migrations.py`, switching code back to `v1.0` can either:
1. Keep the migrated DB cleanly (note: `V001_v3_foundation` is additive-only and preserves all 7 `v1.0` tables), **or**
2. Roll back the schema cleanly in-place to version `0` using `rollback_migration(target_version=0)` (while `studio/migrations.py` is still checked out before `git checkout main`!).

> [!CAUTION]
> Execute `rollback_migration` **before** switching Git back to `main` (`e2dc491e`), because `studio/migrations.py` was added in Milestone 1 (`e5ba7d3d`). Stop any running `main.py` / Uvicorn server before modifying `data/flow_studio.db`.

`rollback_migration("data/flow_studio.db", target_version=0)` automatically creates a verified pre-rollback online backup in `data/pre_rollback_backups/`, executes the stored reverse-dependency `DROP TABLE IF EXISTS` statements from `schema_migrations.rollback_sql` in atomic transactions (removing only the 18 V3 tables while keeping all 7 legacy tables and rows untouched), deletes the `V001` record from `schema_migrations`, and verifies `PRAGMA integrity_check == "ok"` and `PRAGMA foreign_key_check == []`.

```powershell
Set-Location "c:\Users\Admin\Desktop\clone app\flow_film_studio"

@'
from studio.migrations import rollback_migration, verify_schema_integrity

res = rollback_migration("data/flow_studio.db", target_version=0, create_safety_backup=True)
assert res["ok"] is True, res
assert res["current_version"] == 0, res
print("Rolled back versions:", res["rolled_back_versions"])
print("Safety backup:", res["safety_backup"]["backup_path"])

chk = verify_schema_integrity("data/flow_studio.db")
assert chk["ok"] is True and chk["current_version"] == 0
print("Legacy table counts:", chk["table_counts"])
'@ | python -
```

---

## 4. Restoring `data/flow_studio.db` from Online SQLite Backups

> [!CAUTION]
> Always stop Flow Film Studio (and ensure no background worker or queue is writing to `data/flow_studio.db`) **before** restoring the database. Never use raw `Copy-Item`/`cp` while SQLite WAL sidecars (`-wal`, `-shm`) exist or may be open; always use `sqlite3.Connection.backup()`.

Two verified `v1.0` baseline snapshots are available on disk, both with SHA-256 `0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79`:
1. **Manual Milestone 0 baseline backup:** `backups/pre_v3_baseline/flow_studio_baseline.db`
2. **Automatic Milestone 1 pre-migration backup:** `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db` (paired with `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db.manifest.json`)

### Step 1 — Verify backup integrity & SHA-256 checksum before restoring

```powershell
Set-Location "c:\Users\Admin\Desktop\clone app\flow_film_studio"

@'
import hashlib, sqlite3
from pathlib import Path

candidates = [
    Path("backups/pre_v3_baseline/flow_studio_baseline.db"),
    Path("data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db"),
]
expected = "0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79"

for bak in candidates:
    if not bak.is_file():
        print("Not present:", bak)
        continue
    actual = hashlib.sha256(bak.read_bytes()).hexdigest()
    assert actual == expected, f"SHA-256 mismatch for {bak}: {actual} != {expected}"
    conn = sqlite3.connect(f"file:{bak.resolve().as_posix()}?mode=ro", uri=True)
    ic = conn.execute("PRAGMA integrity_check").fetchone()[0]
    conn.close()
    assert ic == "ok", f"Integrity failed for {bak}: {ic}"
    print("Backup verified OK:", bak, actual)
'@ | python -
```

### Step 2 — Snapshot current DB (safety net), then restore via `sqlite3.Connection.backup()`

To restore from `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db` instead of `backups/pre_v3_baseline/flow_studio_baseline.db`, simply switch `bak_db` below.

```powershell
@'
import datetime, hashlib, sqlite3
from pathlib import Path

root = Path(r"c:\Users\Admin\Desktop\clone app\flow_film_studio")
live_db = root / "data" / "flow_studio.db"
bak_db = root / "backups" / "pre_v3_baseline" / "flow_studio_baseline.db"
# Alternative identical pre-migration snapshot:
# bak_db = root / "data" / "pre_migration_backups" / "flow_studio_pre_v3_20261119T113052Z.db"

# 1. Verify baseline backup SHA-256
expected_sha = "0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79"
assert hashlib.sha256(bak_db.read_bytes()).hexdigest() == expected_sha, "Backup checksum mismatch!"

# 2. Save safety snapshot of current pre-rollback live DB
ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
pre_rb = root / "backups" / f"pre_rollback_{ts}.db"
if live_db.exists():
    cur_src = sqlite3.connect(f"file:{live_db.as_posix()}?mode=ro", uri=True)
    cur_dst = sqlite3.connect(str(pre_rb))
    with cur_dst:
        cur_src.backup(cur_dst)
    cur_dst.close()
    cur_src.close()
    print("Saved current DB snapshot to:", pre_rb)

# 3. Restore via SQLite online backup API
src = sqlite3.connect(f"file:{bak_db.as_posix()}?mode=ro", uri=True)
dst = sqlite3.connect(str(live_db))
try:
    with dst:
        src.backup(dst, pages=100, sleep=0.05)
    dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
finally:
    dst.close()
    src.close()

# 4. Verify restored DB integrity & exact baseline table counts
chk = sqlite3.connect(f"file:{live_db.as_posix()}?mode=ro", uri=True)
assert chk.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
expected_counts = {
    "app_settings": 1,
    "films": 1,
    "flow_accounts": 1,
    "gen_quota_log": 35,
    "series": 0,
    "shots": 12,
    "studio_queue": 0,
}
for tbl, exp_cnt in expected_counts.items():
    got = chk.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0]
    assert got == exp_cnt, f"Row count mismatch on {tbl}: got {got}, expected {exp_cnt}"
    print(f"  {tbl}: {got} rows [OK]")
chk.close()
print("Database successfully restored to pre-v3.0 baseline.")
'@ | python -
```

### Step 3 — V3 Runtime Backup & Restore via `DB.restore_from()` or Studio 3.0 API (Staying on v3.0)

If you are staying on `v3.0` and only restoring a V3 snapshot (without downgrading code):
- **Via Python:** `DB("data/flow_studio.db").restore_from(backup_path, migrate=True, create_safety_backup=True)` validates `PRAGMA integrity_check == 'ok'`, snapshots the current DB to `data/pre_restore_backups/`, restores online via `sqlite3.Connection.backup()`, checkpoints WAL, and re-runs `verify_schema_integrity()`.
- **Via V3 API / UI Error & Recovery Center:** `POST /api/v3/backup` and `POST /api/v3/recovery/restore` operate strictly inside `backups/` or `data/backups/` (path traversal outside those directories is rejected with HTTP 403, and corrupt backups fail HTTP 400 before modifying the DB). Note that restoring `data/pre_migration_backups/flow_studio_pre_v3_20261119T113052Z.db` must be done via Step 2 above because `data/pre_migration_backups/` is outside the `backups/` / `data/backups/` API directory allowlist.

---

## 5. Post-Rollback Verification Checklist

1. `git rev-parse HEAD` equals `e2dc491ec65276431ad567f5f78ebd848f4c0c18` (when rolling all the way back to `main` / `v1.0`).
2. `data/flow_studio.db` passes `PRAGMA integrity_check == 'ok'` and contains exact baseline row counts (`films=1`, `shots=12`, `flow_accounts=1`, `gen_quota_log=35`, `app_settings=1`, `series=0`, `studio_queue=0`) with zero V3 tables if restored from baseline backup or rolled back via `rollback_migration(target_version=0)`.
3. `output/001_biet_truoc_gio_chay/` media renders (`03_thanh_pham/biet_truoc_gio_chay_master.mp4`, etc.) and `data/chrome_profile/` remain untouched on disk.
4. `pytest -q` passes (`46 passed` when rolled back to `e2dc491ec65276431ad567f5f78ebd848f4c0c18`).

