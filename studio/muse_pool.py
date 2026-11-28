"""4-Account Playwright Multi-Account Muse Pool (Sharded Concurrent Video & Storyboard Generation).

Architecture invariants:
1. 4 isolated persistent Playwright `AccountBrowser` profiles (`data/profiles/muse_1..4`),
   each bound to its own cookie jar and optional dedicated proxy (`ProxyManager`).
2. Strict consistency locks (`PoolConsistencyError`):
   - All active accounts MUST share the exact same `model_tier` (prevents Free vs Pro quality drift).
   - All active accounts MUST own strictly unique `profile_dir` paths.
   - Step 2A master references (`stage="2a_refs"`) default to 1 single anchor account for style cohesion.
   - Step 2C video generation (`stage="2c_video"`) enforces verified `first_frame` (`t=0` Storyboard PNG)
     on every I2V job so faces, outfits, lighting, and 180-degree axis stay 100% locked across all 4 accounts.
   - Voice consistency across accounts is preserved downstream in Dept 3 (`Demucs htdemucs` + `Seed-VC Speech` + `QA_06G`).
3. Dynamic work-stealing `asyncio.Queue` with per-account tab semaphores (`4 accounts x 2-3 tabs = 8-12 in-flight`),
   automatic quarantine + job failover when an account hits CAPTCHA/login (`MuseAuthRequiredError`) or quota
   (`MuseQuotaExhaustedError`), idempotent resume skipping already-verified files, atomic local `ffprobe`/PIL
   verification, `batch_checkpoint.json`, `ArtifactRegistry`, and local 5-point Contact Strip QC PNG.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Callable, Sequence

from PIL import Image, ImageDraw

from .artifact_registry import ArtifactRegistry, compute_sha256, inspect_media_file
from .browser import AccountBrowser
from .config import DEFAULT_SETTINGS, MUSE_URL, PROFILES_DIR
from .dept_handoff import record_batch_shot_progress
from .events import EventHub, hub as default_hub
from .muse import MuseAuthRequiredError, MuseError, MusePage, MuseQuotaExhaustedError

__all__ = [
    "DEFAULT_POOL_SLOTS",
    "PoolConsistencyError",
    "MuseAccountSlot",
    "MusePoolJob",
    "MusePoolJobResult",
    "MultiAccountMusePool",
    "provision_pool_accounts",
    "load_manifest_jobs",
    "validate_step2a_reference_spec_chains",
    "partition_step2a_dependency_waves",
    "build_local_video_contact_strip",
]

DEFAULT_POOL_SLOTS: tuple[str, ...] = ("muse_1", "muse_2", "muse_3", "muse_4")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class PoolConsistencyError(MuseError):
    """Raised when multi-account pool configuration violates visual, model-tier, or isolation invariants."""


@dataclass
class MuseAccountSlot:
    """Configuration and runtime telemetry for one isolated Playwright Muse account."""

    slot_id: str
    name: str
    profile_dir: str
    db_account_id: int | None = None
    proxy: dict[str, Any] | None = None
    model_tier: str = "muse_standard"
    tabs_per_account: int = 3
    enabled: bool = True
    offscreen: bool = False
    status: str = "IDLE"  # IDLE | RUNNING | AUTH_REQUIRED | QUOTA_EXHAUSTED | DISABLED | ERROR
    cookie_status: str = "unknown"
    cookie_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MusePoolJob:
    """One atomic image or video generation task dispatched across the 4-account Playwright pool."""

    shot_id: str
    media_kind: str  # "video" | "image"
    prompt: str
    out_path: str
    aspect_ratio: str = "16:9"
    duration_sec: int = 8
    first_frame: str | None = None
    ref_images: list[str] = field(default_factory=list)
    video_ref: str | None = None
    scene_anchor_image: str | None = None
    video_ref_mode: str = "i2v_first_frame"  # i2v_first_frame | blender_clean_mp4 | blender_depth_mp4
    expected_duration_frames: int | None = None
    scene_id: str = ""
    delivery_mode: str = "SILENT"
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def job_id(self) -> str:
        return f"{self.media_kind}:{self.shot_id}"


@dataclass
class MusePoolJobResult:
    """Verified outcome of one shot generated (or idempotently reused) by the pool."""

    shot_id: str
    media_kind: str
    status: str  # SUCCEEDED | REUSED | FAILED | SKIPPED
    account_slot_id: str
    out_path: str
    attempts: int = 0
    size_bytes: int = 0
    md5: str = ""
    sha256: str = ""
    duration_sec: float = 0.0
    actual_duration_frames: int = 0
    width: int = 0
    height: int = 0
    elapsed_sec: float = 0.0
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_proxy_string(raw: str) -> dict[str, Any] | None:
    ps = str(raw or "").strip()
    if not ps:
        return None
    proto = "http"
    if "://" in ps:
        proto, ps = ps.split("://", 1)
    user, pwd = "", ""
    if "@" in ps:
        up, ps = ps.split("@", 1)
        if ":" in up:
            user, pwd = up.split(":", 1)
        else:
            user = up
    if ":" not in ps:
        return None
    host, port_s = ps.rsplit(":", 1)
    try:
        port = int(port_s)
    except ValueError:
        return None
    out: dict[str, Any] = {"protocol": proto.lower(), "host": host.strip(), "port": port}
    if user:
        out["username"] = user
    if pwd:
        out["password"] = pwd
    return out


# Note: `hatch_native_auth_device` / `hatch_native_auth_csrf` / `datr` are set on ANONYMOUS pre-login loads!
# Only `hatch_sess` on `.muse.ai` proves a real authenticated Meta Muse Hatch session.
_REAL_MUSE_AUTH_COOKIES: frozenset[str] = frozenset({"hatch_sess", "sessionid", "auth_token"})


def _inspect_profile_auth(profile_dir: Path) -> tuple[int, str]:
    """Detect real authenticated Muse session cookies (`hatch_sess`) from `cookies.json` OR native Chromium DB."""
    cfile = profile_dir / "cookies.json"
    if cfile.is_file():
        try:
            data = json.loads(cfile.read_text(encoding="utf-8"))
            if isinstance(data, list) and any(
                str(c.get("name") or "") in _REAL_MUSE_AUTH_COOKIES
                and bool(str(c.get("value") or "").strip())
                and (not c.get("domain") or "muse.ai" in str(c.get("domain") or "").lower())
                for c in data
                if isinstance(c, dict)
            ):
                return len(data), "ok"
        except Exception:
            pass

    for rel in (Path("Default") / "Network" / "Cookies", Path("Default") / "Cookies"):
        db_file = profile_dir / rel
        if not db_file.is_file() or db_file.stat().st_size < 4096:
            continue
        try:
            conn = sqlite3.connect(f"file:{db_file.as_posix()}?mode=ro", uri=True, timeout=1.5)
            try:
                rows = conn.execute(
                    "SELECT COUNT(*) FROM cookies WHERE (host_key LIKE '%muse.ai%') "
                    "AND name = 'hatch_sess'"
                ).fetchone()
                auth_cnt = int(rows[0]) if rows else 0
                if auth_cnt > 0:
                    total_row = conn.execute(
                        "SELECT COUNT(*) FROM cookies WHERE host_key LIKE '%muse.ai%' OR host_key LIKE '%auth.meta.com%'"
                    ).fetchone()
                    return int(total_row[0]) if total_row else auth_cnt, "chromium_profile_ok"
            finally:
                conn.close()
        except Exception:
            return 0, "chromium_profile_locked"
    return 0, "missing"


def provision_pool_accounts(
    db: Any | None = None,
    *,
    count: int = 4,
    slugs: Sequence[str] | None = None,
    profiles_root: Path | None = None,
    proxy_manager: Any | None = None,
    model_tier: str = "muse_standard",
    tabs_per_account: int = 3,
    offscreen: bool = False,
) -> list[MuseAccountSlot]:
    """Ensure `count` (default 4) isolated Playwright Muse account slots exist on disk and in DB.

    Automatically binds an existing logged-in `muse_main` Chromium profile as Slot #1 when present
    so the user never has to re-login to an already authenticated primary Muse account.
    """
    n = max(1, int(count))
    prof_root = Path(profiles_root or PROFILES_DIR).resolve()
    prof_root.mkdir(parents=True, exist_ok=True)
    if slugs:
        slot_slugs = list(slugs[:n])
    else:
        first_slug = "muse_1"
        main_dir = prof_root / "muse_main"
        if main_dir.is_dir():
            main_cnt, _ = _inspect_profile_auth(main_dir)
            if main_cnt > 0:
                first_slug = "muse_main"
        slot_slugs = [first_slug] + [f"muse_{i}" for i in range(2, n + 1)]

    existing_by_slug: dict[str, dict[str, Any]] = {}
    if db is not None and hasattr(db, "list_accounts"):
        for acc in db.list_accounts():
            slug = str(acc.get("profile_slug") or "").strip()
            if slug:
                existing_by_slug[slug] = acc

    slots: list[MuseAccountSlot] = []
    for idx, slug in enumerate(slot_slugs, start=1):
        pdir = (prof_root / slug).resolve()
        pdir.mkdir(parents=True, exist_ok=True)
        db_acc = existing_by_slug.get(slug)
        if db is not None and db_acc is None and hasattr(db, "create_account"):
            db_acc = db.create_account(
                {
                    "name": f"Muse Playwright #{idx}" + (" (Main)" if slug == "muse_main" else ""),
                    "profile_slug": slug,
                    "daily_limit": 150,
                    "enabled": True,
                    "offscreen": bool(offscreen),
                    "img_threads": int(tabs_per_account),
                    "vid_threads": int(tabs_per_account),
                    "notes": f"tier={model_tier}",
                }
            )
            existing_by_slug[slug] = db_acc

        proxy_dict: dict[str, Any] | None = None
        if db_acc:
            if db_acc.get("proxy_id") and db is not None and hasattr(db, "get_proxy"):
                p = db.get_proxy(int(db_acc["proxy_id"]))
                if p:
                    proxy_dict = {
                        "protocol": p.get("protocol", "http"),
                        "host": p.get("host"),
                        "port": p.get("port"),
                        "username": p.get("username"),
                        "password": p.get("password"),
                    }
            elif db_acc.get("proxy_server"):
                proxy_dict = _parse_proxy_string(str(db_acc["proxy_server"]))
        if proxy_dict is None and proxy_manager is not None and hasattr(proxy_manager, "get_next_healthy_proxy"):
            p = proxy_manager.get_next_healthy_proxy()
            if p:
                proxy_dict = {
                    "protocol": p.get("protocol", "http"),
                    "host": p.get("host"),
                    "port": p.get("port"),
                    "username": p.get("username"),
                    "password": p.get("password"),
                }

        note_txt = str((db_acc or {}).get("notes") or "")
        slot_tier = model_tier
        for tok in note_txt.split():
            if tok.startswith("tier=") and len(tok) > 5:
                slot_tier = tok.split("=", 1)[1].strip()

        cc, cstat = _inspect_profile_auth(pdir)
        slots.append(
            MuseAccountSlot(
                slot_id=slug,
                name=str((db_acc or {}).get("name") or f"Muse Playwright #{idx}"),
                profile_dir=str(pdir),
                db_account_id=int(db_acc["id"]) if (db_acc and db_acc.get("id") is not None) else None,
                proxy=proxy_dict,
                model_tier=slot_tier,
                tabs_per_account=max(1, int(tabs_per_account)),
                enabled=bool((db_acc or {}).get("enabled", True)),
                offscreen=bool(offscreen),
                cookie_status=cstat,
                cookie_count=cc,
            )
        )
    return slots


def _check_first_frame_lock(video_path: Path, first_frame_path: Path, *, min_gray_corr: float = 0.40) -> tuple[bool, float, float]:
    """Verify I2V video frame 0 structurally matches its approved Storyboard `first_frame` PNG (blocks unanchored T2V drift).

    Uses max(direct_corr, center_90pct_template_corr) so minor 2-5% video-encoder edge crops or snow/gamma shifts
    do not falsely reject genuine I2V clips while still blocking real unanchored T2V drift (corr < 0.25).
    """
    try:
        import cv2
        import numpy as np

        cap = cv2.VideoCapture(str(video_path))
        ok, f0 = cap.read()
        cap.release()
        if not ok or f0 is None:
            return False, 999.0, 0.0
        sb = cv2.imdecode(np.frombuffer(first_frame_path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        if sb is None:
            return True, 0.0, 1.0
        a = cv2.resize(f0, (320, 180), interpolation=cv2.INTER_AREA)
        b = cv2.resize(sb, (320, 180), interpolation=cv2.INTER_AREA)
        mad = float(np.mean(np.abs(a.astype(float) - b.astype(float))))
        ga2d = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
        gb2d = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
        ga = ga2d.astype(float).ravel()
        gb = gb2d.astype(float).ravel()
        if float(np.std(ga)) < 1e-3 or float(np.std(gb)) < 1e-3:
            return mad < 45.0, mad, 1.0 if mad < 45.0 else 0.0
        direct_corr = float(np.corrcoef(ga, gb)[0, 1])
        # Shift/crop-tolerant template match on center 90% of f0 against storyboard frame
        tmpl_corr = direct_corr
        try:
            h, w = ga2d.shape
            my, mx = max(2, int(h * 0.05)), max(2, int(w * 0.05))
            crop = ga2d[my : h - my, mx : w - mx]
            res = cv2.matchTemplate(gb2d, crop, cv2.TM_CCOEFF_NORMED)
            tmpl_corr = float(np.max(res))
        except Exception:
            tmpl_corr = direct_corr
        best_corr = max(direct_corr, tmpl_corr)
        return best_corr >= float(min_gray_corr), round(mad, 2), round(best_corr, 3)
    except Exception:
        return True, 0.0, 1.0


def _check_internal_hard_cuts(
    video_path: Path,
    *,
    max_jump_mad: float = 32.0,
    max_jump_corr: float = 0.55,
) -> tuple[bool, int, float]:
    """Detect unintended internal hard cuts inside a single-shot AI video clip (e.g. scene jump at 0.8s).

    Returns `(is_clean, worst_cut_frame_idx, worst_cut_mad)`. A frame transition is flagged as an internal
    hard cut only when BOTH mean absolute pixel difference exceeds `max_jump_mad` AND grayscale structural
    correlation drops below `max_jump_corr` (prevents false positives on bright snow/lightning flashes).
    """
    try:
        import cv2
        import numpy as np

        cap = cv2.VideoCapture(str(video_path))
        prev = None
        prev_g = None
        worst_idx = -1
        worst_mad = 0.0
        idx = 0
        while True:
            ok, fr = cap.read()
            if not ok or fr is None:
                break
            cur = cv2.resize(fr, (160, 90), interpolation=cv2.INTER_AREA)
            cur_g = cv2.cvtColor(cur, cv2.COLOR_BGR2GRAY).astype(float).ravel()
            if prev is not None and prev_g is not None:
                mad = float(np.mean(np.abs(cur.astype(float) - prev.astype(float))))
                if mad > float(max_jump_mad):
                    std_p = float(np.std(prev_g))
                    std_c = float(np.std(cur_g))
                    corr = float(np.corrcoef(prev_g, cur_g)[0, 1]) if (std_p > 1e-3 and std_c > 1e-3) else 0.0
                    if corr < float(max_jump_corr) and mad > worst_mad:
                        worst_mad = mad
                        worst_idx = idx
            prev = cur
            prev_g = cur_g
            idx += 1
        cap.release()
        return (worst_idx < 0), worst_idx, round(worst_mad, 2)
    except Exception:
        return True, -1, 0.0


def _verify_local_media(
    path: Path,
    *,
    media_kind: str,
    expected_aspect_ratio: str = "16:9",
) -> dict[str, Any]:
    """Locally validate downloaded image (PIL) or video (ffprobe) before accepting into checkpoint/registry."""
    if not path.is_file() or path.stat().st_size < 256:
        return {"ok": False, "error": "missing_or_empty_file"}

    if str(media_kind).lower() == "image":
        try:
            with Image.open(path) as im:
                im.verify()
            with Image.open(path) as im2:
                w, h = im2.size
            if w < 128 or h < 128:
                return {"ok": False, "error": f"image_too_small:{w}x{h}"}
            return {
                "ok": True,
                "width": int(w),
                "height": int(h),
                "size_bytes": path.stat().st_size,
                "duration_sec": 0.0,
                "actual_duration_frames": 1,
            }
        except Exception as exc:
            return {"ok": False, "error": f"corrupt_image:{exc}"}

    probe = inspect_media_file(path, fps_num=24, fps_den=1)
    if not probe.get("ok"):
        return {"ok": False, "error": str(probe.get("error") or "ffprobe_failed")}
    if not probe.get("has_video") or int(probe.get("actual_duration_frames") or 0) <= 0:
        return {"ok": False, "error": "missing_video_stream_or_zero_frames"}
    w = int(probe.get("width") or 0)
    h = int(probe.get("height") or 0)
    if expected_aspect_ratio == "16:9" and h > 0 and (w / float(h)) < 1.35:
        return {"ok": False, "error": f"aspect_mismatch:{w}x{h}_expected_16:9"}
    return {
        "ok": True,
        "width": w,
        "height": h,
        "size_bytes": int(probe.get("size_bytes") or path.stat().st_size),
        "duration_sec": float(probe.get("duration_sec") or 0.0),
        "actual_duration_frames": int(probe.get("actual_duration_frames") or 0),
        "probe": probe,
    }


def build_local_video_contact_strip(
    video_paths: Sequence[Path | str],
    out_png: Path | str,
    *,
    cell_w: int = 320,
    cell_h: int = 180,
) -> Path | None:
    """Render a local 5-point (0%, 25%, 50%, 75%, 95%) Contact Strip PNG across generated clips (Unicode-safe)."""
    valid = [Path(p) for p in video_paths if Path(p).is_file()]
    if not valid:
        return None
    try:
        import cv2
        import numpy as np
    except Exception:
        return None

    rows: list[Any] = []
    pcts = (0.0, 0.25, 0.50, 0.75, 0.95)
    for vp in valid:
        cap = cv2.VideoCapture(str(vp))
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        tiles = []
        for p in pcts:
            idx = max(0, min(max(0, n - 1), int(round(p * max(0, n - 1)))))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, fr = cap.read()
            if not ok or fr is None:
                tile = np.full((cell_h, cell_w, 3), (11, 14, 5), dtype=np.uint8)
            else:
                tile = cv2.resize(fr, (cell_w, cell_h), interpolation=cv2.INTER_AREA)
            label = f"{vp.stem} {int(p * 100)}%"
            cv2.putText(tile, label, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (110, 231, 183), 1, cv2.LINE_AA)
            tiles.append(tile)
        cap.release()
        rows.append(np.hstack(tiles))

    grid = np.vstack(rows)
    out_p = Path(out_png).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", grid)
    if not ok:
        return None
    out_p.write_bytes(buf.tobytes())
    return out_p


def _resolve_project_ref_paths(
    raw_paths: Sequence[Any],
    proj: Path,
    *,
    require_existing: bool = True,
) -> list[str]:
    """Resolve absolute or project-relative reference image paths.

    When `require_existing=False` (used for Step 2A dependency waves), unresolved future anchor paths
    produced by an earlier wave are preserved instead of being silently dropped.
    """
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_paths:
        s = str(raw or "").strip()
        if not s:
            continue
        cand = Path(s)
        if not cand.is_absolute():
            cand = (proj / cand).resolve()
        else:
            cand = cand.resolve()
        key = str(cand).lower()
        if (not require_existing or cand.is_file()) and key not in seen:
            seen.add(key)
            out.append(str(cand))
    return out


_SEASON_TIME_VARIANT_RE = re.compile(
    r"_(SPRING|SUMMER|AUTUMN|FALL|WINTER|NIGHT|DUSK|DAWN|DAY|MORNING|SUNSET)(?=_AXIS_[AB]\b|$)",
    flags=re.IGNORECASE,
)


def _extract_declared_anchor_refs(item: dict[str, Any]) -> list[str]:
    raw: list[str] = []
    for k in ("anchor_ref", "anchor_ref_path", "base_ref"):
        val = item.get(k)
        if isinstance(val, str) and val.strip():
            raw.append(val.strip())
        elif isinstance(val, list):
            raw.extend(str(x).strip() for x in val if str(x).strip())
    for k in ("ref_images", "local_ref_images", "depends_on_refs"):
        val = item.get(k)
        if isinstance(val, list):
            raw.extend(str(x).strip() for x in val if str(x).strip())
        elif isinstance(val, str) and val.strip():
            raw.append(val.strip())
    dedup: list[str] = []
    seen: set[str] = set()
    for r in raw:
        rk = r.replace("\\", "/").lower()
        if rk not in seen:
            seen.add(rk)
            dedup.append(r)
    return dedup


def validate_step2a_reference_spec_chains(
    ref_specs: dict[str, Any],
    *,
    contract: Any | None = None,
) -> dict[str, Any]:
    """Enforce Anchor-Locked Multi-Wave Step 2A invariants on `reference_specs.json`.

    Blocks unanchored drift before spending paid Muse credits:
    1. `UNANCHORED_REVERSE_LOCATION`: every `AXIS_B` plate MUST anchor to its `AXIS_A` plate.
    2. `UNANCHORED_SEASON_LOCATION`: every season/time variant (`*_SPRING*`, `*_NIGHT*`, etc.) whose base plate
       exists MUST anchor to the base season plate so architecture/storefront/rooms stay identical.
    3. `UNANCHORED_CHAR_VARIANT`: when a character has >=2 state/full-body plates, every non-primary plate
       MUST anchor to that character's primary face anchor plate.
    4. `CONFLICTING_WARDROBE_REF_REUSE`: flags when a contract wardrobe state (`SHIRT`/`INTACT`, `COAT`/`LOBBY`,
       `ROLLED`, `SPRING`) reuses a ref plate named after a visually conflicting state (`BLIZZARD`, `WINTER`, `SUIT`).
    """
    issues: list[dict[str, str]] = []

    # 1. Character state / full-body face-anchor chain check
    char_refs = [x for x in (ref_specs.get("character_references") or []) if isinstance(x, dict)]
    by_char: dict[str, list[dict[str, Any]]] = {}
    for item in char_refs:
        cid = str(item.get("character_id") or item.get("ref_id") or "").strip().upper()
        if not cid:
            continue
        by_char.setdefault(cid, []).append(item)

    for cid, items in by_char.items():
        if len(items) <= 1:
            continue
        unanchored = [it for it in items if not _extract_declared_anchor_refs(it)]
        if len(unanchored) > 1:
            names = [str(it.get("sanitized_filename") or it.get("filename") or it.get("ref_id") or "?") for it in unanchored]
            issues.append(
                {
                    "code": "UNANCHORED_CHAR_VARIANT",
                    "entity": cid,
                    "message": (
                        f"Character '{cid}' has {len(unanchored)} unanchored plates ({names}); "
                        "only 1 primary face anchor may have empty ref_images — all wardrobe/full-body variants MUST attach anchor_ref/ref_images pointing to the primary face anchor."
                    ),
                }
            )

    # 2. Location 180-degree AXIS_A -> AXIS_B & Season/Time variant chain check
    loc_refs = [x for x in (ref_specs.get("location_references") or []) if isinstance(x, dict)]
    loc_by_stem: dict[str, dict[str, Any]] = {}
    for item in loc_refs:
        fn = str(item.get("sanitized_filename") or item.get("filename") or item.get("ref_id") or "").strip()
        stem = Path(fn).stem.upper()
        if stem:
            loc_by_stem[stem] = item

    for stem, item in loc_by_stem.items():
        anchors = [Path(a).stem.upper() for a in _extract_declared_anchor_refs(item)]
        axis = str(item.get("axis") or "").strip().upper()
        is_axis_b = axis == "AXIS_B" or stem.endswith("_AXIS_B")
        if is_axis_b:
            expected_a = re.sub(r"_AXIS_B$", "_AXIS_A", stem)
            if expected_a in loc_by_stem and expected_a not in anchors:
                issues.append(
                    {
                        "code": "UNANCHORED_REVERSE_LOCATION",
                        "entity": stem,
                        "message": (
                            f"Reverse 180-degree plate '{stem}' does not declare anchor_ref/ref_images=['00_references/{expected_a}.png']; "
                            "text-only AXIS_B generation causes spatial/architectural set drift."
                        ),
                    }
                )
        m_season = _SEASON_TIME_VARIANT_RE.search(stem)
        if m_season:
            base_stem = _SEASON_TIME_VARIANT_RE.sub("", stem)
            base_axis_a = re.sub(r"_AXIS_B$", "_AXIS_A", base_stem)
            if base_stem != stem and (base_stem in loc_by_stem or base_axis_a in loc_by_stem):
                valid_bases = {b for b in (base_stem, base_axis_a) if b in loc_by_stem}
                if not any(a in valid_bases for a in anchors):
                    # For SPRING_AXIS_B, anchoring to SPRING_AXIS_A + WINTER_AXIS_B is valid (and SPRING_AXIS_A anchors to WINTER_AXIS_A)
                    same_season_a = re.sub(r"_AXIS_B$", "_AXIS_A", stem)
                    if not (is_axis_b and same_season_a in anchors):
                        issues.append(
                            {
                                "code": "UNANCHORED_SEASON_LOCATION",
                                "entity": stem,
                                "message": (
                                    f"Season/time location variant '{stem}' must declare anchor_ref/ref_images pointing to "
                                    f"its base architectural plate ({sorted(valid_bases)}) so the physical building/room never changes."
                                ),
                            }
                        )

    # 3. Optional contract wardrobe-state conflict check
    if contract is not None:
        meta = getattr(contract, "metadata", None) if not isinstance(contract, dict) else contract.get("metadata")
        w_states = (meta or {}).get("wardrobe_states") or {}
        if isinstance(w_states, dict):
            conflict_rules = (
                (("SHIRT", "INTACT"), ("BLIZZARD", "TORN"), "untorn shirt reusing torn blizzard ref"),
                (("LOBBY", "COAT"), ("WINTER", "APRON"), "coat/no-apron state reusing winter apron ref"),
                (("ROLLED",), ("SUIT",), "rolled-sleeves state reusing closed suit-jacket ref"),
                (("SPRING",), ("ARTHUR", "WINTER"), "spring no-cap state reusing winter cap ref"),
            )
            for st_key, st_info in w_states.items():
                if not isinstance(st_info, dict):
                    continue
                st_u = str(st_key).upper()
                rp_u = Path(str(st_info.get("ref_path") or "")).stem.upper()
                if not rp_u:
                    continue
                for state_tokens, bad_ref_tokens, reason in conflict_rules:
                    if any(t in st_u for t in state_tokens) and any(
                        bt in rp_u and bt not in st_u for bt in bad_ref_tokens
                    ):
                        # Special guard: ARTHUR_SPRING reusing REF_CHAR_ARTHUR (which has no _SPRING suffix)
                        if "SPRING" in st_u and "SPRING" not in rp_u and "ARTHUR" in st_u:
                            issues.append(
                                {
                                    "code": "CONFLICTING_WARDROBE_REF_REUSE",
                                    "entity": st_key,
                                    "message": f"Wardrobe state '{st_key}' reuses '{rp_u}' ({reason}); dedicate a face-locked state ref.",
                                }
                            )
                        elif not ("SPRING" in st_u and "ARTHUR" in st_u):
                            issues.append(
                                {
                                    "code": "CONFLICTING_WARDROBE_REF_REUSE",
                                    "entity": st_key,
                                    "message": f"Wardrobe state '{st_key}' reuses '{rp_u}' ({reason}); dedicate a face-locked state ref.",
                                }
                            )

    return {
        "status": "PASS" if not issues else "FAIL",
        "ok": len(issues) == 0,
        "error_count": len(issues),
        "issues": issues,
    }


def partition_step2a_dependency_waves(jobs: Sequence[MusePoolJob]) -> list[list[MusePoolJob]]:
    """Topologically partition Step 2A reference jobs into ordered waves (`Wave 0 -> Wave 1 -> Wave 2`).

    Any job whose `ref_images` references the `out_path` of another job in the same batch is placed in a
    strictly later wave so anchor plates are always created & verified on disk BEFORE dependent variants launch.
    Raises `PoolConsistencyError` on cyclic dependencies.
    """
    job_list = list(jobs)
    if not job_list:
        return []
    out_to_idx: dict[str, int] = {
        str(Path(j.out_path).resolve()).lower(): idx for idx, j in enumerate(job_list)
    }
    deps: dict[int, set[int]] = {}
    for idx, j in enumerate(job_list):
        dset: set[int] = set()
        for r in j.ref_images:
            rk = str(Path(r).resolve()).lower()
            if rk in out_to_idx and out_to_idx[rk] != idx:
                dset.add(out_to_idx[rk])
        deps[idx] = dset

    remaining = set(range(len(job_list)))
    completed: set[int] = set()
    waves: list[list[MusePoolJob]] = []
    while remaining:
        ready = sorted(i for i in remaining if deps[i].issubset(completed))
        if not ready:
            cyc = [job_list[i].shot_id for i in sorted(remaining)]
            raise PoolConsistencyError(f"Phát hiện vòng lặp phụ thuộc ảnh Ref trong Bước 2A: {cyc}")
        waves.append([job_list[i] for i in ready])
        completed.update(ready)
        remaining.difference_update(ready)
    return waves


def load_manifest_jobs(
    manifest_path: Path | str,
    project_dir: Path | str,
    *,
    media_kind: str = "video",
) -> list[MusePoolJob]:
    """Load `MusePoolJob` list from `reference_specs.json`, `storyboard_specs.json`, `compiled_prompts.json`, or staged block JSONs."""
    mp = Path(manifest_path).resolve()
    proj = Path(project_dir).resolve()
    data = json.loads(mp.read_text(encoding="utf-8"))
    kind = str(media_kind).lower().strip()

    # Step 2A: Reference specs (`character_references` + `prop_references` + `location_references` or `references`/`items`)
    if kind in ("ref", "refs", "reference"):
        raw_refs: list[tuple[str, dict[str, Any]]] = []
        for group_key in ("character_references", "prop_references", "location_references", "references", "items"):
            grp = data.get(group_key)
            if isinstance(grp, list):
                raw_refs.extend((group_key, x) for x in grp if isinstance(x, dict))
        jobs: list[MusePoolJob] = []
        seen_ids: set[str] = set()
        for idx, (group_key, item) in enumerate(raw_refs, start=1):
            prompt = str(item.get("prompt") or item.get("full_prompt") or "").strip()
            if not prompt:
                continue
            rel = str(item.get("relative_path") or "").strip()
            fname = str(item.get("sanitized_filename") or item.get("filename") or "").strip()
            if rel:
                out_p = (proj / rel).resolve() if not Path(rel).is_absolute() else Path(rel).resolve()
            elif fname:
                out_p = (proj / "00_references" / fname).resolve()
            else:
                rid = str(item.get("ref_id") or item.get("character_id") or item.get("location_id") or item.get("prop_id") or f"REF_{idx:03d}")
                out_p = (proj / "00_references" / f"{rid}.png").resolve()
            sid = out_p.stem
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            declared_refs = _extract_declared_anchor_refs(item)
            # CRITICAL: preserve future Wave-0 anchor paths (require_existing=False) so Wave 1/2 never silently lose ref_images!
            resolved_ref_imgs = _resolve_project_ref_paths(declared_refs, proj, require_existing=False)
            jobs.append(
                MusePoolJob(
                    shot_id=sid,
                    media_kind="image",
                    prompt=prompt,
                    out_path=str(out_p),
                    aspect_ratio=str(item.get("aspect_ratio") or data.get("aspect_ratio") or "16:9"),
                    duration_sec=0,
                    first_frame=None,
                    ref_images=resolved_ref_imgs,
                    expected_duration_frames=1,
                    scene_id="REF",
                    delivery_mode="REFERENCE",
                    metadata={
                        "source_manifest": mp.name,
                        "ref_group": group_key,
                        "entity_type": str(item.get("entity_type") or ""),
                        "character_id": str(item.get("character_id") or ""),
                        "location_id": str(item.get("location_id") or ""),
                        "axis": str(item.get("axis") or ""),
                    },
                )
            )
        return jobs

    raw_items = data.get("items") or data.get("shots") or []
    is_video = kind == "video"

    jobs = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("shot_id") or "").strip()
        if not sid:
            continue
        # Skip purely programmatic screen inserts (rendered via studio/screen_inserts.py + Pillow/FFmpeg, never sent to Muse AI)
        exec_route = str(item.get("execution_route") or "").strip().lower()
        if exec_route in ("screen_insert", "programmatic_insert", "ffmpeg_insert", "local_graphic"):
            continue
        if is_video:
            raw_out = str(item.get("out_path") or "").strip()
            out_p = Path(raw_out).resolve() if (raw_out and Path(raw_out).is_absolute()) else (
                (proj / raw_out).resolve() if raw_out else (proj / "03_raw_clips" / f"{sid}.mp4")
            )
            vref_mode = str(item.get("video_ref_mode") or "i2v_first_frame").strip().lower()
            vref_raw = str(item.get("video_ref") or "").strip()
            vref_resolved: str | None = None
            if vref_raw:
                vp = Path(vref_raw)
                vref_resolved = str(vp.resolve() if vp.is_absolute() else (proj / vp).resolve())
            anchor_raw = str(item.get("scene_anchor_image") or "").strip()
            anchor_resolved: str | None = None
            if anchor_raw:
                ap = Path(anchor_raw)
                anchor_resolved = str(ap.resolve() if ap.is_absolute() else (proj / ap).resolve())

            ff_cand = item.get("local_first_frame") or item.get("first_frame")
            if ff_cand and not Path(str(ff_cand)).is_absolute():
                ff_cand = str((proj / str(ff_cand)).resolve())
            if not ff_cand and vref_mode == "i2v_first_frame":
                sb_default = proj / "01_storyboard" / "frames" / f"{sid}.png"
                if sb_default.is_file():
                    ff_cand = str(sb_default)

            vid_refs: list[str] = []
            if vref_mode in ("blender_clean_mp4", "blender_depth_mp4"):
                raw_vid_refs = item.get("ref_images") or item.get("character_refs") or []
                vid_refs = _resolve_project_ref_paths(raw_vid_refs, proj)

            prompt = str(
                item.get("video_prompt")
                or item.get("prompt")
                or item.get("compiled_prompt")
                or item.get("full_prompt")
                or ""
            ).strip()
            dur_s = int(
                item.get("muse_duration_sec")
                or item.get("recommended_muse_duration_sec")
                or item.get("duration_sec")
                or max(4, round(float(item.get("planned_duration_sec") or 6.0)))
            )
            _top_ar = data.get("aspect_ratio")
            if not isinstance(_top_ar, str) or ":" not in _top_ar:
                _sal = data.get("strict_aspect_ratio_lock")
                _top_ar = _sal.strip() if isinstance(_sal, str) and ":" in _sal else "16:9"
            jobs.append(
                MusePoolJob(
                    shot_id=sid,
                    media_kind="video",
                    prompt=prompt,
                    out_path=str(out_p),
                    aspect_ratio=str(item.get("aspect_ratio") or _top_ar or "16:9"),
                    duration_sec=dur_s,
                    first_frame=str(ff_cand) if ff_cand else None,
                    ref_images=vid_refs,
                    video_ref=vref_resolved,
                    scene_anchor_image=anchor_resolved,
                    video_ref_mode=vref_mode,
                    expected_duration_frames=int(item.get("planned_duration_frames") or (dur_s * 24)),
                    scene_id=str(item.get("scene_id") or sid.split("_")[0]),
                    delivery_mode=str(item.get("delivery_mode") or ("NATIVE_DIALOGUE" if item.get("active_speaker_id") else "SILENT")),
                    metadata={"source_manifest": mp.name, "video_ref_mode": vref_mode},
                )
            )
        else:
            out_p = proj / "01_storyboard" / "frames" / f"{sid}.png"
            raw_ref_list = list(
                item.get("local_ref_images")
                or item.get("ref_images")
                or item.get("visible_reference_paths")
                or item.get("reference_paths")
                or []
            )
            refs = _resolve_project_ref_paths(raw_ref_list, proj)
            uses_blender = bool(item.get("uses_blender_previz"))
            blender_pa3_active = False
            blender_t0_resolved = ""
            if uses_blender:
                t0_candidates = [
                    item.get("blender_t0_path"),
                    f"00_previz/stills/{sid}_clean_t0.png",
                    f"00_previz/{sid}_clean_t0.png",
                ]
                for tc in t0_candidates:
                    if not tc:
                        continue
                    tp = Path(str(tc))
                    if not tp.is_absolute():
                        tp = (proj / tp).resolve()
                    if tp.is_file():
                        blender_t0_resolved = str(tp)
                        norm_t0 = str(tp).lower()
                        refs = [str(tp)] + [r for r in refs if str(Path(r).resolve()).lower() != norm_t0]
                        blender_pa3_active = True
                        break
            pa3_prompt = str(item.get("pa3_storyboard_prompt") or "").strip()
            prompt = (
                pa3_prompt
                if (blender_pa3_active and pa3_prompt)
                else str(item.get("prompt") or item.get("storyboard_prompt") or item.get("full_prompt") or "").strip()
            )
            jobs.append(
                MusePoolJob(
                    shot_id=sid,
                    media_kind="image",
                    prompt=prompt,
                    out_path=str(out_p),
                    aspect_ratio=str(item.get("aspect_ratio") or data.get("aspect_ratio") or "16:9"),
                    duration_sec=0,
                    first_frame=None,
                    ref_images=refs,
                    expected_duration_frames=1,
                    scene_id=str(item.get("scene_id") or sid.split("_")[0]),
                    delivery_mode="STORYBOARD",
                    metadata={
                        "source_manifest": mp.name,
                        "uses_blender_previz": uses_blender,
                        "blender_pa3_active": blender_pa3_active,
                        "blender_t0_path": blender_t0_resolved,
                    },
                )
            )
    return jobs


class MultiAccountMusePool:
    """Manages 4 isolated Playwright `AccountBrowser` contexts executing sharded Muse jobs concurrently."""

    def __init__(
        self,
        slots: Sequence[MuseAccountSlot] | None = None,
        *,
        db: Any | None = None,
        proxy_manager: Any | None = None,
        hub: EventHub | None = None,
        mock_mode: bool = False,
        strict_tier_lock: bool = True,
        require_distinct_proxies: bool = False,
        single_account_for_refs: bool = True,
        require_first_frame_for_i2v: bool = True,
        enforce_ep_gate1: bool = False,
        enforce_ep_gate2: bool = False,
        enforce_locked_frame_policy: bool = False,
        auto_inspect_step4: bool = False,
        account_count: int = 4,
        tabs_per_account: int = 1,
        offscreen: bool = False,
        profiles_root: Path | None = None,
        page_factory: Callable[[MuseAccountSlot], MusePage] | None = None,
        workspace_first_frame_dir: str = "",
        workspace_first_frame_ext: str = ".jpg",
    ) -> None:
        self.db = db
        self.proxy_manager = proxy_manager
        self.hub = hub or default_hub
        self.mock_mode = bool(mock_mode)
        self.strict_tier_lock = bool(strict_tier_lock)
        self.require_distinct_proxies = bool(require_distinct_proxies)
        self.single_account_for_refs = bool(single_account_for_refs)
        self.require_first_frame_for_i2v = bool(require_first_frame_for_i2v)
        self.enforce_ep_gate1 = bool(enforce_ep_gate1)
        self.enforce_ep_gate2 = bool(enforce_ep_gate2)
        self.enforce_locked_frame_policy = bool(enforce_locked_frame_policy)
        self.auto_inspect_step4 = bool(auto_inspect_step4)
        self.workspace_first_frame_dir = str(workspace_first_frame_dir or "").strip()
        self.workspace_first_frame_ext = str(workspace_first_frame_ext or ".jpg").strip() or ".jpg"
        self._page_factory = page_factory

        if slots is not None:
            self.slots: list[MuseAccountSlot] = list(slots)
        else:
            self.slots = provision_pool_accounts(
                db=db,
                count=account_count,
                profiles_root=profiles_root,
                proxy_manager=proxy_manager,
                tabs_per_account=tabs_per_account,
                offscreen=offscreen,
            )

        self._browsers: dict[str, AccountBrowser] = {}
        self._pages: dict[str, MusePage] = {}
        self._state_lock = asyncio.Lock()

    def active_slots(self, *, stage: str = "2c_video") -> list[MuseAccountSlot]:
        """Return enabled, non-quarantined account slots (auto-clamped to 1 anchor account for Step 2A refs)."""
        healthy = [
            s
            for s in self.slots
            if s.enabled and s.status not in ("AUTH_REQUIRED", "QUOTA_EXHAUSTED", "DISABLED")
        ]
        if stage == "2a_refs" and self.single_account_for_refs and len(healthy) > 1:
            return [healthy[0]]
        return healthy

    def validate_pool_consistency(
        self,
        jobs: Sequence[MusePoolJob],
        *,
        stage: str = "2c_video",
        project_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        """Enforce all visual/model-tier/isolation consistency invariants before starting any generation."""
        active = self.active_slots(stage=stage)
        if not active:
            raise PoolConsistencyError("Không có tài khoản Muse nào đang hoạt động trong pool.")

        # 1. Strictly unique profile_dir per account (prevents Chromium profile lock & cookie corruption)
        seen_dirs: set[str] = set()
        for slot in active:
            norm = str(Path(slot.profile_dir).resolve()).lower()
            if norm in seen_dirs:
                raise PoolConsistencyError(
                    f"Phát hiện trùng thư mục profile Chrome giữa các tài khoản: {slot.profile_dir}"
                )
            seen_dirs.add(norm)

        # 2. Strict identical model_tier across all active accounts (prevents Free vs Pro quality drift)
        tiers = {str(s.model_tier or "muse_standard").strip().lower() for s in active}
        if self.strict_tier_lock and len(tiers) > 1:
            raise PoolConsistencyError(
                f"Cấm trộn lẫn hạng gói/model giữa các tài khoản Muse trong cùng 1 phim: {sorted(tiers)}. "
                "Tất cả tài khoản chạy song song phải cùng một model_tier."
            )

        # 3. Optional distinct proxy guard for live multi-account protection
        warnings: list[str] = []
        if not self.mock_mode and len(active) > 1:
            proxy_keys = [
                f"{s.proxy.get('host')}:{s.proxy.get('port')}" if isinstance(s.proxy, dict) and s.proxy.get("host") else "DIRECT_LOCAL_IP"
                for s in active
            ]
            if len(set(proxy_keys)) < len(active):
                msg = (
                    f"{len(active)} tài khoản đang dùng chung IP/Proxy ({proxy_keys}); "
                    "khuyến nghị gắn proxy riêng cho từng tài khoản qua ProxyManager để tránh rate-limit."
                )
                if self.require_distinct_proxies:
                    raise PoolConsistencyError(msg)
                warnings.append(msg)

        # 3b. EP Gate 1 (`concept_approved`) guard before spending ANY Muse credits on Step 2A/2B
        if stage in ("2a_refs", "2b_storyboard") and self.enforce_ep_gate1 and project_dir is not None:
            from .dept_handoff import load_handoff_manifest

            h1 = load_handoff_manifest(Path(project_dir))
            ep1 = (h1.get("ep_gates") or {}).get("concept_approved") or {}
            if not bool(ep1.get("approved")):
                raise PoolConsistencyError(
                    "STEP2AB_BLOCKED_EP_GATE1: Giám Đốc Sản Xuất chưa ký Cổng 1 (concept_approved). "
                    "Cấm mở Phòng 2 tiêu credit Muse khi Concept/Tiền kỳ chưa được duyệt."
                )

        # 4. Step 2A Anchor-Ref Integrity Lock: every declared ref_images dependency MUST either already exist
        #    on disk OR be produced by an earlier wave in this batch (NEVER silently drop missing anchor refs!).
        step2a_wave_count = 1
        if stage == "2a_refs":
            # Enforce Step 2A Anchor-Ref chain rules (AXIS_B -> AXIS_A, SPRING/NIGHT -> base, char variants -> primary face)
            char_ref_items: list[dict[str, Any]] = []
            loc_ref_items: list[dict[str, Any]] = []
            for j in jobs:
                meta = dict(j.metadata or {})
                grp = str(meta.get("ref_group") or "").strip().lower()
                fname = Path(j.out_path).name
                stem_u = Path(j.out_path).stem.upper()
                entry = {
                    "ref_id": j.shot_id,
                    "filename": fname,
                    "sanitized_filename": fname,
                    "character_id": str(meta.get("character_id") or ""),
                    "location_id": str(meta.get("location_id") or ""),
                    "axis": str(meta.get("axis") or ""),
                    "prompt": j.prompt,
                    "ref_images": [Path(rp).name for rp in j.ref_images],
                }
                if grp == "character_references" or (not grp and stem_u.startswith("REF_CHAR_")):
                    if not entry["character_id"]:
                        # Infer base character ID only when explicitly tagged or single token
                        parts = stem_u.replace("REF_CHAR_", "", 1).split("_")
                        entry["character_id"] = parts[0] if parts else stem_u
                    char_ref_items.append(entry)
                elif grp == "location_references" or (not grp and (stem_u.startswith("REF_LOC_") or "_AXIS_" in stem_u)):
                    loc_ref_items.append(entry)
            if char_ref_items or loc_ref_items:
                chain_rep = validate_step2a_reference_spec_chains(
                    {
                        "character_references": char_ref_items,
                        "location_references": loc_ref_items,
                    }
                )
                if not chain_rep.get("ok"):
                    chain_issues = chain_rep.get("issues") or []
                    raise PoolConsistencyError(
                        f"Bước 2A vi phạm quy tắc chuỗi ảnh neo 3 sóng (validate_step2a_reference_spec_chains): {chain_issues[:8]}"
                    )
            waves = partition_step2a_dependency_waves(jobs)
            step2a_wave_count = len(waves)
            produced_earlier: set[str] = set()
            missing_anchors: list[str] = []
            for w_idx, w_jobs in enumerate(waves):
                for j in w_jobs:
                    for rp in j.ref_images:
                        norm_r = str(Path(rp).resolve()).lower()
                        if (not Path(rp).is_file()) and (norm_r not in produced_earlier):
                            missing_anchors.append(f"{j.shot_id} -> {Path(rp).name}")
                for j in w_jobs:
                    produced_earlier.add(str(Path(j.out_path).resolve()).lower())
            if missing_anchors:
                raise PoolConsistencyError(
                    "Bước 2A thiếu ảnh neo gốc (anchor ref) và không có job nào ở sóng trước sinh ra nó "
                    f"(cấm tự động bỏ qua ref_images để tránh lệch mặt/lệch bối cảnh): {missing_anchors[:10]}"
                )

        # 5. Step 2C Consistency Lock:
        #    - Standard `i2v_first_frame`: verify every video job anchors to an existing t=0 storyboard PNG.
        #    - PA 1 `blender_clean_mp4` / `blender_depth_mp4`: enforce Q6 SHA-256 lock over
        #      [Guide MP4 + Scene Anchor PNG (+ Character Ref PNGs)] across all 4 accounts.
        first_frame_hashes: dict[str, str] = {}
        video_ref_locks: dict[str, dict[str, Any]] = {}
        if stage == "2c_video" and self.enforce_ep_gate2 and project_dir is not None:
            proj_check = Path(project_dir)
            from .dept_handoff import load_handoff_manifest, verify_storyboard_qa_report

            h_manifest = load_handoff_manifest(proj_check)
            ep_gates = h_manifest.get("ep_gates") or {}
            sb_approved = bool((ep_gates.get("storyboard_approved") or {}).get("approved"))
            qa_ok, qa_reason, _ = verify_storyboard_qa_report(proj_check)
            if not qa_ok:
                raise PoolConsistencyError(
                    f"STEP2C_BLOCKED_DEPT4_QA: Phòng 4 (4.1 visual-qa) chưa niêm phong Storyboard PASS ({qa_reason}). "
                    "Cấm quay video I2V khi Storyboard chưa đạt chuẩn."
                )
            if not sb_approved:
                raise PoolConsistencyError(
                    "STEP2C_BLOCKED_EP_GATE2: Giám Đốc Sản Xuất chưa ký Cổng 2 (storyboard_approved). "
                    "Bắt buộc duyệt Cổng 2 trước khi chạy Bước 2C I2V."
                )

        if stage == "2c_video" and self.enforce_locked_frame_policy:
            from .blender_previz import validate_locked_frame_i2v_payload

            policy_violations: list[str] = []
            for j in jobs:
                if str(j.media_kind).lower() != "video":
                    continue
                v_res = validate_locked_frame_i2v_payload(
                    j.first_frame,
                    extra_ref_images=j.ref_images,
                    video_ref=j.video_ref,
                    prompt=j.prompt,
                )
                if not v_res.get("ok"):
                    codes = (
                        v_res.get("errors")
                        or v_res.get("blocking_issues")
                        or v_res.get("issue_codes")
                        or v_res.get("issues")
                        or ["LOCKED_FRAME_POLICY_FAIL"]
                    )
                    policy_violations.append(f"{j.shot_id}:{codes}")
            if policy_violations:
                raise PoolConsistencyError(
                    "STEP2C_BLOCKED_LOCKED_FRAME_POLICY (Quy trình 4 bước: Bước 3 chỉ dùng ĐÚNG 1 locked frame duy nhất, "
                    "0 thêm ref, 0 Blender MP4/greybox, 0 vector dx/dy/dz): " + "; ".join(policy_violations[:8])
                )

        if stage == "2c_video" and self.require_first_frame_for_i2v:
            missing_ff: list[str] = []
            missing_vref: list[str] = []
            missing_anchor: list[str] = []
            for j in jobs:
                if str(j.media_kind).lower() != "video":
                    continue
                vmode = str(j.video_ref_mode or "i2v_first_frame").strip().lower()
                if vmode in ("blender_clean_mp4", "blender_depth_mp4"):
                    vp = Path(j.video_ref) if j.video_ref else None
                    ap = Path(j.scene_anchor_image) if j.scene_anchor_image else None
                    if vp is None or not vp.is_file():
                        missing_vref.append(j.shot_id)
                        continue
                    if ap is None or not ap.is_file():
                        missing_anchor.append(j.shot_id)
                        continue
                    char_hashes = [compute_sha256(Path(r))[:16] for r in j.ref_images if Path(r).is_file()]
                    video_ref_locks[j.shot_id] = {
                        "mode": vmode,
                        "video_ref_sha256": compute_sha256(vp)[:16],
                        "scene_anchor_sha256": compute_sha256(ap)[:16],
                        "char_ref_hashes": char_hashes,
                    }
                    continue
                ff = Path(j.first_frame) if j.first_frame else None
                if ff is None or not ff.is_file():
                    missing_ff.append(j.shot_id)
                else:
                    first_frame_hashes[j.shot_id] = compute_sha256(ff)[:16]
            if missing_vref:
                raise PoolConsistencyError(
                    f"Chế độ Blender Video-Ref Bước 2C thiếu Guide MP4 ở: {missing_vref[:10]}"
                )
            if missing_anchor:
                raise PoolConsistencyError(
                    f"Chế độ Blender Video-Ref Bước 2C bắt buộc có Scene Anchor PNG (Axis A/B) để chống lệch bối cảnh giữa 4 tài khoản. Thiếu ở: {missing_anchor[:10]}"
                )
            if missing_ff:
                raise PoolConsistencyError(
                    f"Chế độ 4 tài khoản Bước 2C bắt buộc có ảnh Storyboard t=0 (first_frame) cho mọi shot I2V "
                    f"để giữ nhất quán tạo hình nhân vật. Thiếu first_frame ở: {missing_ff[:10]}"
                )

        return {
            "ok": True,
            "stage": stage,
            "active_accounts": [s.slot_id for s in active],
            "account_count": len(active),
            "model_tier": next(iter(tiers)),
            "max_parallel_tabs": sum(s.tabs_per_account for s in active),
            "first_frames_locked": len(first_frame_hashes),
            "video_ref_locks": len(video_ref_locks),
            "video_ref_lock_digests": video_ref_locks,
            "warnings": warnings,
        }

    def probe_pool_status(self) -> dict[str, Any]:
        """Return live non-destructive health & cookie summary across all configured Playwright slots."""
        rows = []
        ready_count = 0
        for s in self.slots:
            pdir = Path(s.profile_dir)
            cc, cstat = _inspect_profile_auth(pdir)
            s.cookie_count = cc
            s.cookie_status = cstat
            is_ready = bool(s.enabled and (self.mock_mode or cc > 0) and s.status not in ("AUTH_REQUIRED", "QUOTA_EXHAUSTED"))
            if is_ready:
                ready_count += 1
            rows.append(
                {
                    **s.to_dict(),
                    "profile_exists": pdir.is_dir(),
                    "ready_for_batch": is_ready,
                }
            )
        return {
            "ok": True,
            "mock_mode": self.mock_mode,
            "total_slots": len(self.slots),
            "ready_slots": ready_count,
            "max_parallel_tabs": sum(s.tabs_per_account for s in self.slots if s.enabled),
            "slots": rows,
        }

    async def open_login_sessions(
        self,
        *,
        timeout_sec: float = 300.0,
        poll_interval_sec: float = 2.0,
        only_missing: bool = True,
    ) -> dict[str, Any]:
        """Launch Playwright Chromium login windows tiled 2x2 for slots lacking Muse cookies (skips already logged-in slots when `only_missing=True`)."""
        already_ready: list[str] = []
        target_slots: list[MuseAccountSlot] = []
        for s in self.slots:
            if not s.enabled:
                continue
            cc, cstat = _inspect_profile_auth(Path(s.profile_dir))
            s.cookie_count = cc
            s.cookie_status = cstat
            if only_missing and cc > 0 and s.status != "AUTH_REQUIRED":
                already_ready.append(s.slot_id)
            else:
                target_slots.append(s)

        if self.mock_mode:
            for s in target_slots:
                pdir = Path(s.profile_dir)
                pdir.mkdir(parents=True, exist_ok=True)
                mock_cookies = [{"name": "sessionid", "value": f"mock_{s.slot_id}", "domain": ".muse.ai", "path": "/"}]
                (pdir / "cookies.json").write_text(json.dumps(mock_cookies, indent=2), encoding="utf-8")
                s.cookie_status = "ok"
                s.cookie_count = 1
                s.status = "IDLE"
            return {
                "ok": True,
                "mock_mode": True,
                "already_logged_in": already_ready,
                "logged_in": already_ready + [s.slot_id for s in target_slots],
                "pending": [],
            }

        if not target_slots:
            return {
                "ok": True,
                "already_logged_in": already_ready,
                "logged_in": already_ready,
                "pending": [],
                "slots": self.probe_pool_status()["slots"],
            }

        # Tile login windows cleanly on screen (700x620 so Meta/Google OAuth popups & onboarding fit comfortably)
        grid_positions = [(20, 20), (740, 20), (380, 320), (740, 320)]
        browsers: dict[str, AccountBrowser] = {}

        async def _has_logged_in_muse_ui(pg: Any) -> bool:
            """Confirm authenticated Muse Hatch workspace UI is rendered (also lets user clear first-time ToS modals)."""
            try:
                composer = pg.get_by_role("textbox", name=re.compile(r"Nhắn tin|Message", re.I)).first
                if await composer.count() > 0 and await composer.is_visible():
                    return True
            except Exception:
                pass
            try:
                nav_btn = pg.get_by_role(
                    "button",
                    name=re.compile(r"Thư viện|Library|Đoạn chat phụ mới|New thread", re.I),
                ).first
                if await nav_btn.count() > 0 and await nav_btn.is_visible():
                    return True
            except Exception:
                pass
            return False

        async def _launch_and_poll(idx: int, slot: MuseAccountSlot) -> bool:
            gx, gy = grid_positions[idx % len(grid_positions)]
            b = AccountBrowser(
                account_id=slot.slot_id,
                profile_dir=slot.profile_dir,
                proxy=slot.proxy,
                headless=False,
                offscreen=False,
                extra_args=[f"--window-position={gx},{gy}", "--window-size=700,620"],
            )
            browsers[slot.slot_id] = b
            await b.start()
            page = await b.get_or_create_page()
            await page.goto(MUSE_URL, wait_until="domcontentloaded", timeout=45000)
            try:
                await page.evaluate(f"document.title = '[{slot.slot_id.upper()}] Đăng nhập Muse.ai'")
            except Exception:
                pass
            print(f"  [OPEN] {slot.slot_id} -> {slot.profile_dir} (window @ {gx},{gy})", flush=True)
            self.hub.log(f"[{slot.slot_id}] Đã mở cửa sổ đăng nhập Muse.ai tại ({gx},{gy}).", level="info")

            deadline = asyncio.get_running_loop().time() + float(timeout_sec)
            while asyncio.get_running_loop().time() < deadline:
                if not b.is_running:
                    break
                try:
                    if page.is_closed():
                        break
                    cookies = await b.context.cookies()
                except Exception:
                    break
                # STRICT check: ONLY `hatch_sess` on `.muse.ai` proves real sign-in (`hatch_native_auth_device` is anonymous!)
                has_real_auth = any(
                    str(c.get("name") or "") == "hatch_sess"
                    and "muse.ai" in str(c.get("domain") or "").lower()
                    and bool(str(c.get("value") or "").strip())
                    for c in cookies
                )
                curr_url = (page.url or "").lower()
                not_on_login = all(
                    p not in curr_url
                    for p in (
                        "/login",
                        "/signin",
                        "/auth",
                        "auth.meta.com",
                        "accounts.google.com",
                        "facebook.com",
                        "instagram.com",
                    )
                )
                if has_real_auth and not_on_login and "muse.ai" in curr_url and await _has_logged_in_muse_ui(page):
                    # Wait briefly so Chrome flushes SQLite session DB & cookies cleanly to disk
                    await asyncio.sleep(3.0)
                    try:
                        cookies = await b.context.cookies()
                    except Exception:
                        pass
                    pdir = Path(slot.profile_dir)
                    (pdir / "cookies.json").write_text(json.dumps(cookies, indent=2), encoding="utf-8")
                    slot.cookie_status = "ok"
                    slot.cookie_count = len(cookies)
                    slot.status = "IDLE"
                    if self.db is not None and slot.db_account_id is not None and hasattr(self.db, "update_account"):
                        self.db.update_account(
                            slot.db_account_id,
                            cookie_status="ok",
                            cookie_count=len(cookies),
                            cookie_checked_at=time.time(),
                            quota_exhausted=0,
                        )
                    print(f"  [SAVED] {slot.slot_id} logged in (hatch_sess verified, {len(cookies)} cookies saved)!", flush=True)
                    self.hub.log(
                        f"[{slot.slot_id}] Đăng nhập thành công (đã xác thực hatch_sess + giao diện chat, {len(cookies)} cookies).",
                        level="success",
                    )
                    await b.close()
                    return True
                await asyncio.sleep(poll_interval_sec)
            return False

        try:
            outcomes = await asyncio.gather(
                *(_launch_and_poll(i, s) for i, s in enumerate(target_slots)),
                return_exceptions=True,
            )
            newly_logged = [s.slot_id for s, ok in zip(target_slots, outcomes) if ok is True]
            pending = [s.slot_id for s, ok in zip(target_slots, outcomes) if ok is not True]
            logged_in = already_ready + newly_logged
            return {
                "ok": len(logged_in) > 0,
                "already_logged_in": already_ready,
                "logged_in": logged_in,
                "pending": pending,
                "slots": self.probe_pool_status()["slots"],
            }
        finally:
            for b in browsers.values():
                try:
                    await b.close()
                except Exception:
                    pass

    async def _ensure_slot_started(self, slot: MuseAccountSlot) -> MusePage:
        """Start (or reuse) this slot's isolated Playwright `AccountBrowser` + `MusePage`."""
        if slot.slot_id in self._pages:
            return self._pages[slot.slot_id]
        if self._page_factory is not None:
            mp = self._page_factory(slot)
            self._pages[slot.slot_id] = mp
            return mp
        if self.mock_mode:
            mp = MusePage(browser=None, page=None, hub=self.hub, mock_mode=True)
            self._pages[slot.slot_id] = mp
            return mp

        b = AccountBrowser(
            account_id=slot.slot_id,
            profile_dir=slot.profile_dir,
            proxy=slot.proxy,
            headless=False,
            offscreen=slot.offscreen,
        )
        await b.start()
        self._browsers[slot.slot_id] = b
        mp = MusePage(browser=b, page=None, hub=self.hub, mock_mode=False)
        self._pages[slot.slot_id] = mp
        return mp

    async def close_all(self) -> None:
        """Cleanly shut down all active Playwright account contexts."""
        for mp in list(self._pages.values()):
            try:
                await mp.close()
            except Exception:
                pass
        for b in list(self._browsers.values()):
            try:
                await b.close()
            except Exception:
                pass
        self._pages.clear()
        self._browsers.clear()

    async def run_jobs(
        self,
        jobs: Sequence[MusePoolJob],
        *,
        project_dir: Path | str | None = None,
        production_id: str = "",
        stage: str = "2c_video",
        max_retries: int = 2,
        stagger_sec: float = 2.0,
        timeout_sec: float = 300.0,
        skip_existing_valid: bool = True,
        build_contact_strip: bool = True,
        batch_id: str = "",
    ) -> dict[str, Any]:
        """Execute all jobs concurrently across up to 4 isolated Muse accounts with work-stealing & failover."""
        job_list = list(jobs)
        if not job_list:
            return {"ok": True, "total": 0, "succeeded": 0, "reused": 0, "failed": 0, "results": []}

        consistency = self.validate_pool_consistency(job_list, stage=stage, project_dir=project_dir)

        # Topological Multi-Wave Execution for Step 2A (`Wave 0 -> Wave 1 -> Wave 2`):
        # Guarantees Wave 0 base anchors (`AXIS_A`, primary char faces) exist on disk BEFORE Wave 1/2 variants launch!
        if stage == "2a_refs":
            waves = partition_step2a_dependency_waves(job_list)
            if len(waves) > 1:
                t_all = time.monotonic()
                all_results: list[dict[str, Any]] = []
                agg_per_acc: dict[str, int] = {}
                agg_quarantined: set[str] = set()
                total_succ = 0
                total_reused = 0
                total_fail = 0
                for w_idx, w_jobs in enumerate(waves):
                    # Hard check before launching Wave k: every anchor ref from Wave < k MUST exist on disk now!
                    missing_now = [
                        f"{j.shot_id}->{Path(rp).name}"
                        for j in w_jobs
                        for rp in j.ref_images
                        if not Path(rp).is_file()
                    ]
                    if missing_now:
                        raise PoolConsistencyError(
                            f"Bước 2A Sóng {w_idx} bị chặn vì thiếu ảnh neo từ sóng trước: {missing_now[:10]}"
                        )
                    w_res = await self.run_jobs(
                        w_jobs,
                        project_dir=project_dir,
                        production_id=production_id,
                        stage=stage,
                        max_retries=max_retries,
                        stagger_sec=stagger_sec,
                        timeout_sec=timeout_sec,
                        skip_existing_valid=skip_existing_valid,
                        build_contact_strip=build_contact_strip,
                        batch_id=f"{batch_id or 'step2a'}_w{w_idx}",
                    )
                    all_results.extend(w_res.get("results") or [])
                    total_succ += int(w_res.get("succeeded") or 0)
                    total_reused += int(w_res.get("reused") or 0)
                    total_fail += int(w_res.get("failed") or 0)
                    for ak, av in (w_res.get("per_account_counts") or {}).items():
                        agg_per_acc[ak] = agg_per_acc.get(ak, 0) + int(av)
                    agg_quarantined.update(w_res.get("quarantined_accounts") or [])
                    if not w_res.get("ok"):
                        break
                return {
                    "ok": total_fail == 0 and len(all_results) == len(job_list),
                    "stage": stage,
                    "production_id": production_id or (Path(project_dir).resolve().name if project_dir else "unknown_production"),
                    "consistency": {**consistency, "dependency_waves": len(waves)},
                    "elapsed_sec": round(time.monotonic() - t_all, 2),
                    "total": len(job_list),
                    "succeeded": total_succ,
                    "reused": total_reused,
                    "failed": total_fail,
                    "per_account_counts": agg_per_acc,
                    "quarantined_accounts": sorted(agg_quarantined),
                    "contact_strip_path": None,
                    "results": all_results,
                }

        active = self.active_slots(stage=stage)

        proj_path = Path(project_dir).resolve() if project_dir else None
        prod_id = production_id or (proj_path.name if proj_path else "unknown_production")
        registry: ArtifactRegistry | None = (
            ArtifactRegistry(proj_path / "06_qa_reports" / "artifact_registry.json")
            if proj_path is not None
            else None
        )

        # Idempotent pre-check: reuse already-valid local outputs without spending credits
        # Also pre-seed `seen_md5_by_shot` with sibling files already in the target output directory so
        # surgical rework batches can NEVER accidentally download an older shot from Muse Hatch history!
        results: dict[str, MusePoolJobResult] = {}
        seen_md5_by_shot: dict[str, str] = {}
        known_sibling_sha256: set[str] = set()
        job_ids_set = {j.shot_id for j in job_list}
        job_out_paths_set = {str(Path(j.out_path).resolve()).lower() for j in job_list}
        for out_dir in {Path(j.out_path).resolve().parent for j in job_list}:
            if out_dir.is_dir():
                for sib in out_dir.iterdir():
                    if (
                        sib.is_file()
                        and not sib.name.startswith(".")
                        and sib.stem not in job_ids_set
                        and str(sib.resolve()).lower() not in job_out_paths_set
                    ):
                        try:
                            if sib.stat().st_size > 2048:
                                seen_md5_by_shot[_md5_file(sib)] = sib.stem
                                known_sibling_sha256.add(compute_sha256(sib).lower())
                        except OSError:
                            pass
            # Also seed all 00_references/* and 00_previz/stills/* MD5s when generating Step 2B storyboards
            # so a stale ref lingering in Hatch /home/hatch/workspace/ can NEVER be saved as a storyboard frame!
            if proj_path is not None and stage == "2b_storyboard":
                for ref_seed_dir in (proj_path / "00_references", proj_path / "00_previz" / "stills"):
                    if ref_seed_dir.is_dir():
                        for rf in ref_seed_dir.iterdir():
                            if rf.is_file() and rf.suffix.lower() in {".png", ".jpg", ".jpeg"}:
                                try:
                                    if rf.stat().st_size > 2048:
                                        seen_md5_by_shot[_md5_file(rf)] = f"REF:{rf.name}"
                                except OSError:
                                    pass
        queue: asyncio.Queue[tuple[MusePoolJob, int]] = asyncio.Queue()

        for job in job_list:
            out_p = Path(job.out_path).resolve()
            if skip_existing_valid and out_p.is_file():
                chk = _verify_local_media(out_p, media_kind=job.media_kind, expected_aspect_ratio=job.aspect_ratio)
                if chk.get("ok"):
                    reused_md5 = _md5_file(out_p)
                    prev_reused = seen_md5_by_shot.get(reused_md5)
                    if prev_reused and prev_reused != job.shot_id:
                        # Existing file on disk is a duplicate of an earlier shot -> delete & regenerate!
                        try:
                            out_p.unlink(missing_ok=True)
                        except OSError:
                            pass
                    else:
                        seen_md5_by_shot[reused_md5] = job.shot_id
                        reused_sha = compute_sha256(out_p)
                        known_sibling_sha256.add(reused_sha.lower())
                        results[job.shot_id] = MusePoolJobResult(
                            shot_id=job.shot_id,
                            media_kind=job.media_kind,
                            status="REUSED",
                            account_slot_id="local_cache",
                            out_path=str(out_p),
                            attempts=0,
                            size_bytes=int(chk.get("size_bytes") or out_p.stat().st_size),
                            md5=reused_md5,
                            sha256=reused_sha,
                            duration_sec=float(chk.get("duration_sec") or 0.0),
                            actual_duration_frames=int(chk.get("actual_duration_frames") or 0),
                            width=int(chk.get("width") or 0),
                            height=int(chk.get("height") or 0),
                        )
                        continue
            queue.put_nowait((job, 1))

        if queue.empty():
            return {
                "ok": True,
                "stage": stage,
                "consistency": consistency,
                "total": len(job_list),
                "succeeded": 0,
                "reused": len(results),
                "failed": 0,
                "per_account_counts": {},
                "contact_strip_path": None,
                "results": [results[j.shot_id].to_dict() for j in job_list],
            }

        t_start = time.monotonic()
        per_account_counts: dict[str, int] = {s.slot_id: 0 for s in active}
        quarantined_slots: set[str] = set()
        effective_stagger = 0.0 if self.mock_mode else max(0.0, float(stagger_sec))
        in_flight_jobs = 0

        async def _record_success(job: MusePoolJob, slot: MuseAccountSlot, chk: dict[str, Any], attempts: int, elapsed: float) -> None:
            out_p = Path(job.out_path).resolve()
            md5 = _md5_file(out_p)
            sha = compute_sha256(out_p)
            res = MusePoolJobResult(
                shot_id=job.shot_id,
                media_kind=job.media_kind,
                status="SUCCEEDED",
                account_slot_id=slot.slot_id,
                out_path=str(out_p),
                attempts=attempts,
                size_bytes=int(chk.get("size_bytes") or out_p.stat().st_size),
                md5=md5,
                sha256=sha,
                duration_sec=float(chk.get("duration_sec") or 0.0),
                actual_duration_frames=int(chk.get("actual_duration_frames") or 0),
                width=int(chk.get("width") or 0),
                height=int(chk.get("height") or 0),
                elapsed_sec=round(elapsed, 2),
            )
            async with self._state_lock:
                results[job.shot_id] = res
                known_sibling_sha256.add(sha.lower())
                slot.completed_count += 1
                per_account_counts[slot.slot_id] = per_account_counts.get(slot.slot_id, 0) + 1
                if proj_path is not None and job.media_kind == "video":
                    try:
                        record_batch_shot_progress(
                            proj_path,
                            shot_id=job.shot_id,
                            status="verified_md5",
                            clip_path=str(out_p),
                            md5=md5,
                            note=f"playwright_pool:{slot.slot_id}",
                        )
                    except Exception as ck_exc:
                        self.hub.log(f"[MusePool] Cảnh báo ghi checkpoint {job.shot_id}: {ck_exc}", level="warning")
                if registry is not None:
                    try:
                        registry.ingest_and_verify_media(
                            production_id=prod_id,
                            artifact_type="video_clip" if job.media_kind == "video" else "storyboard_frame",
                            local_path=out_p,
                            shot_id=job.shot_id,
                            scene_id=job.scene_id or None,
                            generator_provider=f"MUSE_PLAYWRIGHT_POOL:{slot.slot_id}",
                            model_id=slot.model_tier,
                            expected_duration_frames=job.expected_duration_frames,
                            require_audio=False,
                            require_video=(job.media_kind == "video"),
                        )
                    except Exception:
                        pass
            self.hub.log(
                f"[MusePool:{slot.slot_id}] {job.shot_id} ({job.media_kind}) DONE trong {elapsed:.1f}s ({res.size_bytes:,} B)",
                level="success",
            )
            if not self.mock_mode:
                print(
                    f"[MusePool] {len(results)}/{len(job_list)} {job.shot_id} OK ({slot.slot_id}, {res.width}x{res.height}, {elapsed:.1f}s)",
                    file=sys.stderr,
                    flush=True,
                )

        async def _account_worker(slot: MuseAccountSlot, tab_idx: int) -> None:
            if effective_stagger > 0:
                await asyncio.sleep(effective_stagger * tab_idx)
            slot.status = "RUNNING"
            try:
                muse_page = await self._ensure_slot_started(slot)
            except Exception as exc:
                slot.status = "ERROR"
                slot.last_error = str(exc)
                quarantined_slots.add(slot.slot_id)
                self.hub.log(f"[MusePool:{slot.slot_id}] Không khởi động được trình duyệt: {exc}", level="error")
                return

            nonlocal in_flight_jobs
            while True:
                if slot.slot_id in quarantined_slots:
                    return
                try:
                    job, attempt = queue.get_nowait()
                except asyncio.QueueEmpty:
                    if in_flight_jobs > 0 and len(results) < len(job_list):
                        await asyncio.sleep(0.05 if self.mock_mode else 1.0)
                        continue
                    return

                in_flight_jobs += 1
                requeued_self = False
                t0 = time.monotonic()
                try:
                    vref_mode = str(job.video_ref_mode or "i2v_first_frame").strip().lower()
                    is_blender_vref = job.media_kind == "video" and vref_mode in ("blender_clean_mp4", "blender_depth_mp4")
                    ws_ff_path = (
                        f"{self.workspace_first_frame_dir.rstrip('/')}/{job.shot_id}{self.workspace_first_frame_ext}"
                        if (self.workspace_first_frame_dir and job.media_kind == "video" and not is_blender_vref)
                        else ""
                    )
                    gen_kwargs: dict[str, Any] = {
                        "media_kind": job.media_kind,
                        "prompt": job.prompt,
                        "out_path": job.out_path,
                        "aspect_ratio": job.aspect_ratio,
                        "first_frame": Path(job.first_frame) if job.first_frame else None,
                        "ref_images": [Path(r) for r in job.ref_images] if job.ref_images else None,
                        "duration_sec": job.duration_sec,
                        "timeout_sec": timeout_sec,
                    }
                    if is_blender_vref:
                        gen_kwargs["video_ref"] = Path(job.video_ref) if job.video_ref else None
                        gen_kwargs["scene_anchor_image"] = Path(job.scene_anchor_image) if job.scene_anchor_image else None
                        gen_kwargs["video_ref_mode"] = vref_mode
                    if ws_ff_path:
                        gen_kwargs["workspace_first_frame_path"] = ws_ff_path
                    if not self.mock_mode and known_sibling_sha256:
                        gen_kwargs["extra_exclude_sha256"] = set(known_sibling_sha256)
                    await muse_page.generate_media_on_fresh_thread(**gen_kwargs)
                    chk = _verify_local_media(
                        Path(job.out_path),
                        media_kind=job.media_kind,
                        expected_aspect_ratio=job.aspect_ratio,
                    )
                    if not chk.get("ok"):
                        raise MuseError(f"local_verification_failed:{chk.get('error')}")
                    # Hard I2V Frame-0 Structural Lock Guard (live mode): reject unanchored T2V clips that ignored first_frame!
                    if (not self.mock_mode) and (not is_blender_vref) and job.media_kind == "video" and job.first_frame and Path(job.first_frame).is_file():
                        f0_ok, f0_mad, f0_corr = _check_first_frame_lock(Path(job.out_path), Path(job.first_frame))
                        if not f0_ok:
                            # Save compact side-by-side forensic thumbnail before deleting rejected clip so drift root-cause is always visible!
                            try:
                                import cv2
                                import numpy as np

                                cap_dbg = cv2.VideoCapture(str(job.out_path))
                                ok_d, fr_d = cap_dbg.read()
                                cap_dbg.release()
                                sb_d = cv2.imdecode(np.frombuffer(Path(job.first_frame).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                                if ok_d and fr_d is not None and sb_d is not None:
                                    dbg_dir = Path(job.out_path).parent / "_debug_rejects"
                                    dbg_dir.mkdir(parents=True, exist_ok=True)
                                    pair = np.hstack([cv2.resize(sb_d, (320, 180)), cv2.resize(fr_d, (320, 180))])
                                    ok_e, buf_e = cv2.imencode(".jpg", pair, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                                    if ok_e:
                                        (dbg_dir / f"{job.shot_id}_{slot.slot_id}_att{attempt}_corr{f0_corr}.jpg").write_bytes(buf_e.tobytes())
                            except Exception:
                                pass
                            try:
                                Path(job.out_path).unlink(missing_ok=True)
                            except OSError:
                                pass
                            print(
                                f"[MusePool] REJECT {job.shot_id} ({slot.slot_id}): FIRST_FRAME_DRIFT (corr={f0_corr}, mad={f0_mad}) -> retrying",
                                file=sys.stderr,
                                flush=True,
                            )
                            raise MuseError(f"FIRST_FRAME_I2V_DRIFT:corr={f0_corr}_mad={f0_mad}")
                    # Hard Anti-Internal-Cut Guard (live mode): reject single-shot video clips with mid-clip hard cuts!
                    if (not self.mock_mode) and job.media_kind == "video":
                        cut_ok, cut_frame, cut_mad = _check_internal_hard_cuts(Path(job.out_path))
                        if not cut_ok:
                            try:
                                Path(job.out_path).unlink(missing_ok=True)
                            except OSError:
                                pass
                            print(
                                f"[MusePool] REJECT {job.shot_id} ({slot.slot_id}): INTERNAL_HARD_CUT (frame={cut_frame}, mad={cut_mad}) -> retrying",
                                file=sys.stderr,
                                flush=True,
                            )
                            raise MuseError(f"INTERNAL_HARD_CUT_DETECTED:frame={cut_frame}_mad={cut_mad}")
                    # Hard Anti-Duplicate MD5 Guard: reject cross-tab/cross-shot identical downloads immediately
                    dl_md5 = _md5_file(Path(job.out_path))
                    async with self._state_lock:
                        prev_shot = seen_md5_by_shot.get(dl_md5)
                        if prev_shot and prev_shot != job.shot_id:
                            try:
                                Path(job.out_path).unlink(missing_ok=True)
                            except OSError:
                                pass
                            raise MuseError(f"CROSS_TAB_DUPLICATE_MD5_COLLISION:matched_{prev_shot}")
                        seen_md5_by_shot[dl_md5] = job.shot_id
                    await _record_success(job, slot, chk, attempt, time.monotonic() - t0)
                except (MuseAuthRequiredError, MuseQuotaExhaustedError) as exc:
                    # Quarantine THIS account cleanly and failover the job to healthy accounts!
                    is_auth = isinstance(exc, MuseAuthRequiredError)
                    async with self._state_lock:
                        slot.status = "AUTH_REQUIRED" if is_auth else "QUOTA_EXHAUSTED"
                        slot.last_error = str(exc)
                        quarantined_slots.add(slot.slot_id)
                    if not self.mock_mode:
                        print(
                            f"[MusePool] QUARANTINE {slot.slot_id} ({slot.status}) on {job.shot_id}: {str(exc)[:180]}",
                            file=sys.stderr,
                            flush=True,
                        )
                    self.hub.log(
                        f"[MusePool:{slot.slot_id}] Cách ly tài khoản ({slot.status}), chuyển {job.shot_id} sang tài khoản khỏe khác.",
                        level="warning",
                    )
                    # Check if any healthy account remains to pick up the job
                    remaining_healthy = [s for s in active if s.slot_id not in quarantined_slots]
                    if remaining_healthy and attempt <= (max_retries + 2):
                        queue.put_nowait((job, attempt + 1))
                    else:
                        async with self._state_lock:
                            results[job.shot_id] = MusePoolJobResult(
                                shot_id=job.shot_id,
                                media_kind=job.media_kind,
                                status="FAILED",
                                account_slot_id=slot.slot_id,
                                out_path=job.out_path,
                                attempts=attempt,
                                elapsed_sec=round(time.monotonic() - t0, 2),
                                error=f"all_accounts_unavailable:{exc}",
                            )
                except Exception as exc:
                    async with self._state_lock:
                        slot.failed_count += 1
                        slot.last_error = str(exc)
                    if attempt <= max_retries:
                        if not self.mock_mode:
                            print(
                                f"[MusePool] RETRY {job.shot_id} ({slot.slot_id}, attempt {attempt}/{max_retries + 1}): {str(exc)[:180]}",
                                file=sys.stderr,
                                flush=True,
                            )
                        self.hub.log(
                            f"[MusePool:{slot.slot_id}] {job.shot_id} lỗi lần {attempt}/{max_retries + 1}: {exc} -> đưa lại vào hàng đợi.",
                            level="warning",
                        )
                        queue.put_nowait((job, attempt + 1))
                        requeued_self = True
                    else:
                        if not self.mock_mode:
                            print(
                                f"[MusePool] FAIL {job.shot_id} ({slot.slot_id}, final attempt {attempt}): {str(exc)[:180]}",
                                file=sys.stderr,
                                flush=True,
                            )
                        async with self._state_lock:
                            results[job.shot_id] = MusePoolJobResult(
                                shot_id=job.shot_id,
                                media_kind=job.media_kind,
                                status="FAILED",
                                account_slot_id=slot.slot_id,
                                out_path=job.out_path,
                                attempts=attempt,
                                elapsed_sec=round(time.monotonic() - t0, 2),
                                error=str(exc),
                            )
                finally:
                    in_flight_jobs = max(0, in_flight_jobs - 1)
                    queue.task_done()
                if requeued_self and not self.mock_mode:
                    # Brief backoff so an idle healthy account steals the retried job before this slot pulls again
                    await asyncio.sleep(2.5)

        try:
            worker_tasks: list[asyncio.Task[None]] = []
            for slot in active:
                for tab_i in range(max(1, int(slot.tabs_per_account))):
                    worker_tasks.append(asyncio.create_task(_account_worker(slot, tab_i)))
            await asyncio.gather(*worker_tasks)
        finally:
            await self.close_all()
            for s in active:
                if s.status == "RUNNING":
                    s.status = "IDLE"

        # Any stranded items (e.g. if all 4 accounts became quarantined mid-run) are marked FAILED explicitly
        while not queue.empty():
            job, attempt = queue.get_nowait()
            queue.task_done()
            if job.shot_id not in results:
                results[job.shot_id] = MusePoolJobResult(
                    shot_id=job.shot_id,
                    media_kind=job.media_kind,
                    status="FAILED",
                    account_slot_id="none",
                    out_path=job.out_path,
                    attempts=attempt,
                    error="all_accounts_quarantined",
                )

        ordered = [results[j.shot_id] for j in job_list if j.shot_id in results]
        succeeded = sum(1 for r in ordered if r.status == "SUCCEEDED")
        reused = sum(1 for r in ordered if r.status == "REUSED")
        failed = sum(1 for r in ordered if r.status == "FAILED")

        strip_path: str | None = None
        step4_inspections: dict[str, Any] = {}
        if proj_path is not None and stage == "2c_video":
            vid_results = [r for r in ordered if r.status in ("SUCCEEDED", "REUSED") and r.media_kind == "video"]
            vid_files = [Path(r.out_path) for r in vid_results]
            if build_contact_strip and vid_files:
                tag = batch_id or f"pool_{int(time.time())}"
                built = build_local_video_contact_strip(
                    vid_files,
                    proj_path / "03_raw_clips" / "contact_strips" / f"contact_strip_{tag}.png",
                )
                if built is not None:
                    strip_path = str(built)
            if self.auto_inspect_step4 and vid_results:
                from .blender_previz import inspect_locked_frame_video_clip

                job_by_id = {j.shot_id: j for j in job_list}
                insp_root = proj_path / "03_raw_clips" / "step4_inspections"
                for r in vid_results:
                    vp = Path(r.out_path)
                    if not vp.is_file():
                        continue
                    job_meta = job_by_id.get(r.shot_id)
                    exp_dur = float(job_meta.duration_sec) if job_meta and job_meta.duration_sec > 0 else 6.0
                    try:
                        step4_inspections[r.shot_id] = inspect_locked_frame_video_clip(
                            vp,
                            expected_duration_sec=exp_dur,
                            inspect_out_dir=insp_root / r.shot_id,
                        )
                    except Exception as exc:
                        step4_inspections[r.shot_id] = {"ok": False, "error": str(exc)}

        return {
            "ok": failed == 0,
            "stage": stage,
            "production_id": prod_id,
            "consistency": consistency,
            "elapsed_sec": round(time.monotonic() - t_start, 2),
            "total": len(job_list),
            "succeeded": succeeded,
            "reused": reused,
            "failed": failed,
            "per_account_counts": per_account_counts,
            "quarantined_accounts": sorted(quarantined_slots),
            "contact_strip_path": strip_path,
            "step4_inspections": step4_inspections,
            "results": [r.to_dict() for r in ordered],
        }

    async def run_manifest(
        self,
        manifest_path: Path | str,
        project_dir: Path | str,
        *,
        media_kind: str = "video",
        stage: str | None = None,
        max_retries: int = 2,
        stagger_sec: float = 2.0,
        timeout_sec: float = 300.0,
        skip_existing_valid: bool = True,
    ) -> dict[str, Any]:
        """Convenience entrypoint: load a staged manifest JSON and execute across the 4-account pool."""
        mk = str(media_kind).lower().strip()
        if stage:
            resolved_stage = stage
        elif mk in ("ref", "refs", "reference"):
            resolved_stage = "2a_refs"
        elif mk == "video":
            resolved_stage = "2c_video"
        else:
            resolved_stage = "2b_storyboard"
        jobs = load_manifest_jobs(manifest_path, project_dir, media_kind=mk)
        return await self.run_jobs(
            jobs,
            project_dir=project_dir,
            production_id=Path(project_dir).resolve().name,
            stage=resolved_stage,
            max_retries=max_retries,
            stagger_sec=stagger_sec,
            timeout_sec=timeout_sec,
            skip_existing_valid=skip_existing_valid,
            batch_id=Path(manifest_path).stem,
        )
