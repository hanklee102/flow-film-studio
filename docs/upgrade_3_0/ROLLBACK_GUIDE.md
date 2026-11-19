# Flow Film Studio — Pre-v3.0 Rollback & Recovery Guide

This guide provides the exact verified checkpoints and step-by-step procedures to restore Flow Film Studio cleanly back to its pre-3.0 baseline (`v1.0`).

---

## 1. Verified Baseline Checkpoints

| Checkpoint | Value |
| --- | --- |
| **Repository Path** | `c:\Users\Admin\Desktop\clone app\flow_film_studio` |
| **Baseline Git Branch** | `main` |
| **Baseline Git Commit SHA** | `e2dc491ec65276431ad567f5f78ebd848f4c0c18` |
| **Baseline Commit Message** | `chore(baseline): Flow Film Studio v1.0 baseline before 3.0 upgrade` |
| **Active Upgrade Branch** | `upgrade/v3.0` |
| **SQLite Backup Path** | `backups/pre_v3_baseline/flow_studio_baseline.db` |
| **SQLite Backup Size** | `229,376` bytes |
| **SQLite Backup SHA-256** | `0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79` |
| **Backup `PRAGMA integrity_check`** | `ok` |
| **Backup Table Row Counts** | `app_settings`: 1, `films`: 1, `flow_accounts`: 1, `gen_quota_log`: 35, `series`: 0, `shots`: 12, `studio_queue`: 0 |
| **Baseline `pytest -q`** | `46 passed in 171.29s (0:02:51)` |

> [!WARNING]
> **NEVER run `git clean -fdx`** inside this repository! The `-x` flag deletes gitignored directories, which would permanently destroy `data/flow_studio.db`, `data/chrome_profile/`, `backups/`, and `output/`.

---

## 2. Rolling Back Source Code via Git

### Option A — Non-destructive switch back to the untouched `main` baseline

Use this when you want to keep the `upgrade/v3.0` branch intact for inspection while running or testing v1.0:

```powershell
Set-Location "c:\Users\Admin\Desktop\clone app\flow_film_studio"

# 1. Stop any running Flow Film Studio Python/Uvicorn process first.
# 2. Discard uncommitted tracked changes (if desired) and switch to main:
git status --short
git checkout -- .
git switch main

# Verify you are exactly on the pre-3.0 baseline commit:
git rev-parse HEAD
# Expected: e2dc491ec65276431ad567f5f78ebd848f4c0c18
```

### Option B — Hard reset `upgrade/v3.0` back to the `main` baseline commit

Use this to abandon all code edits made on `upgrade/v3.0` while preserving untracked `data/`, `backups/`, and `output/`:

```powershell
Set-Location "c:\Users\Admin\Desktop\clone app\flow_film_studio"

git switch upgrade/v3.0
git reset --hard e2dc491ec65276431ad567f5f78ebd848f4c0c18

# Clean only untracked non-ignored files (NEVER pass -x):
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

## 3. Restoring `data/flow_studio.db` from SQLite Backup

> [!CAUTION]
> Always stop Flow Film Studio (and ensure no background worker or queue is writing to `data/flow_studio.db`) **before** restoring the database. Never use raw `Copy-Item`/`cp` if SQLite WAL sidecars (`-wal`, `-shm`) may be open.

### Step 1 — Verify backup integrity & SHA-256 checksum before restoring

```powershell
Set-Location "c:\Users\Admin\Desktop\clone app\flow_film_studio"

@'
import hashlib, sqlite3
from pathlib import Path

bak = Path("backups/pre_v3_baseline/flow_studio_baseline.db")
expected = "0372368223432f3e9c658a8a742f437bee623a15a46687edec15b8945b9a6b79"
actual = hashlib.sha256(bak.read_bytes()).hexdigest()
assert actual == expected, f"SHA-256 mismatch: {actual} != {expected}"

conn = sqlite3.connect(f"file:{bak.resolve().as_posix()}?mode=ro", uri=True)
ic = conn.execute("PRAGMA integrity_check").fetchone()[0]
conn.close()
assert ic == "ok", f"Integrity failed: {ic}"
print("Backup verified OK:", actual)
'@ | python -
```

### Step 2 — Snapshot current DB (safety net), then restore via `sqlite3.Connection.backup()`

```powershell
@'
import datetime, hashlib, sqlite3
from pathlib import Path

root = Path(r"c:\Users\Admin\Desktop\clone app\flow_film_studio")
live_db = root / "data" / "flow_studio.db"
bak_db = root / "backups" / "pre_v3_baseline" / "flow_studio_baseline.db"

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

---

## 4. Post-Rollback Verification Checklist

1. `git rev-parse HEAD` equals `e2dc491ec65276431ad567f5f78ebd848f4c0c18` (when on `main` or after resetting `upgrade/v3.0`).
2. `data/flow_studio.db` passes `PRAGMA integrity_check == 'ok'` and contains exact baseline row counts (`films=1`, `shots=12`, `flow_accounts=1`, `gen_quota_log=35`, `app_settings=1`, `series=0`, `studio_queue=0`).
3. `output/001_biet_truoc_gio_chay/` media renders (`03_thanh_pham/biet_truoc_gio_chay_master.mp4`, etc.) remain untouched on disk.
4. `pytest -q` passes (`46 passed`).
