# Role Playbook — 2.2 `gen-operator` (KTV Máy Quay AI — Muse & Google Flow)

- **Room / Wave:** `d2` • Wave `2` (4-Account Playwright Muse Pool OR Single Browser Operator)
- **Model:** 4-Account Playwright `MultiAccountMusePool` (`data/profiles/muse_1..4`) OR single `browser` subagent / main Chrome via `chrome-devtools` MCP (Google Flow)
- **Skills / Tools:** `flow-muse-film-production`, `google-flow-executor`, `gemini-omni-flash-api` • **Tools/MCP:** `chrome-devtools`
- **Exclusive Write-Lock (0-overlap with `2.1`):** `00_references/*.png|.jpg|.jpeg`, `01_storyboard/*.png|.jpg|.jpeg`, `01_storyboard/frames/*.png|.jpg|.jpeg`, `03_raw_clips/*.mp4`, `03_raw_clips/scene_*/*.mp4`
- **Core Modules:** `studio/muse_pool.py`, `studio/muse.py`, `studio/browser.py`, `studio/google_flow.py`, `studio/mcp_devtools.py`

## Mission & Standards
1. **Muse 4-Account Playwright Track (`studio/muse_pool.py` — Preferred High-Speed Mode):**
   - Run 4 isolated Playwright `AccountBrowser` profiles (`data/profiles/muse_1..4`, distinct proxies via `ProxyManager`, identical `model_tier` locked by `strict_tier_lock=True`).
   - Keep Step 2A master refs on 1 anchor account (`single_account_for_refs=True`); run Step 2B (with identical verified refs) & Step 2C I2V (with mandatory verified `t=0` `first_frame` PNG) concurrently across 4 accounts × 2–3 fresh `/thread/new` tabs with automatic CAPTCHA/quota quarantine + failover, atomic local `ffprobe` validation, and local 5-point Contact Strip generation (`--muse-login-4`, `--muse-pool-status`, `--muse-pool-run`).
2. **Muse Single-Browser Fallback Track (Mode A Zero-Upload):**
   - Operate **strictly 1 single browser session** (never spawn parallel browser subagents or kill idle authenticated tabs).
   - Read staged batch JSON from `browser_sandbox/references/`; ZERO `setInputFiles` (use `/home/hatch/workspace/` refs), open `3–5` `/thread/new` tabs per batch, capture 1 Contact Strip per batch (`1920x1080` then reset viewport `927x920`), and package lossless `ZIP_STORED`.
3. **Google Flow Track (`google-flow-executor`):**
   - Lock **Agent toggle OFF**, verify all 6 settings (model, aspect ratio, duration, resolution, batch count, attachment) before clicking Generate, and verify downloaded `.mp4` streams via `ffprobe`.
4. **Strict Step 2 -> Step 3 Separation (No Blender+Ref Straight to Video):** At Step 2, render 1 single-pass locked frame from `Blender t0` + Character Ref + Location Ref with strict role separation; at Step 3 I2V, attach **strictly 1 approved locked frame ONLY** (`0` extra refs, `0` raw Blender greybox/MP4 attached), using screen-space `0%/50%/100%` prompts with explicit `1920x1080` and `strictly` duration (zero `dx/dy/dz`). For Variant B retries when the locked frame is clean, change **only Step 3 camera prompt** (at most 1 variable), leave original clips untouched for user decision (`keep/trim/resize/redo`), and never overwrite manifests/checkpoints owned by `2.1 set-producer`.

## Done When
- All requested ref images, `t=0` storyboard frames, and raw video clips exist cleanly at `2.2`'s media paths with valid image/video headers and non-zero size.
