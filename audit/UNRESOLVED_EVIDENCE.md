# UNRESOLVED EVIDENCE & INVESTIGATION LIMITS
## Forensic Accounting of Available, Inferred, and Inaccessible Pipeline Evidence
**Audit Authority:** Flow Film Studio Forensic Investigation Division  
**Standard:** Strict Adherence to Provable Evidence (Zero Fabrication)  

---

## 1. Evidence Availability Breakdown

| Category | Specific Evidence Item | Status | Verification Source | Confidence Level |
| :--- | :--- | :--- | :--- | :--- |
| **Final Video** | `THE_LAST_WEDDING_GIFT_MASTER.mp4` | **ACCESSIBLE** | Local File (`141,636,337` bytes, Downloads) | **CONFIRMED** |
| **Clips Archive**| `THE_LAST_WEDDING_GIFT_31_CLIPS.zip` | **ACCESSIBLE** | Local File (`79,597,354` bytes, Downloads) | **CONFIRMED** |
| **Extracted Clips**| 31 Individual Shot MP4s (`01_shot.mp4`..`31_shot.mp4`)| **ACCESSIBLE** | Extracted into `audit/clips/` | **CONFIRMED** |
| **Story Bible** | `story_bible.json` | **ACCESSIBLE** | `output/the_last_wedding_gift/story_bible.json` | **CONFIRMED** |
| **Manifest** | `generation_manifest.json` | **ACCESSIBLE** | `output/the_last_wedding_gift/generation_manifest.json` | **CONFIRMED** |
| **Reference Cards**| 7 PNG Reference Sheets | **ACCESSIBLE** | `output/the_last_wedding_gift/00_nhan_vat_dao_cu/*.png` | **CONFIRMED** |
| **Audio Assets** | Procedural BGM WAV (`43,747,244` bytes) | **ACCESSIBLE** | `output/the_last_wedding_gift/03_thanh_pham/bgm...wav` | **CONFIRMED** |
| **Subtitles** | Master SubRip Subtitle (`the_last_wedding_gift.srt`)| **ACCESSIBLE** | `output/the_last_wedding_gift/03_thanh_pham/the...srt` | **CONFIRMED** |
| **Assembly Logs**| Cloud FFmpeg Assembly Stderr & Stdin | **ACCESSIBLE** | Transcript logs (Step 613, 622) | **CONFIRMED** |
| **ASR Speech** | Word-level speech transcript & timestamps | **RECONSTRUCTED**| Faster-Whisper local ASR (`transcription_analysis.json`)| **CONFIRMED** |
| **Visual Metrics**| Keyframe brightness, contrast, sharpness | **RECONSTRUCTED**| OpenCV frame extraction (`visual_audit.json`) | **CONFIRMED** |
| **Diffusion Seed**| Random Seeds for Muse Video Generation | **INACCESSIBLE**| Remote Muse AI cloud backend (Not exposed in web UI) | **UNKNOWN** |
| **Model Config** | Temperature, CFG Scale, Guidance Weight | **INACCESSIBLE**| Remote Muse AI cloud backend (Proprietary black-box) | **UNKNOWN** |
| **Raw Latents** | Internal Latent Diffusion Frame Tensors | **INACCESSIBLE**| Ephemeral GPU VRAM on Muse AI cloud servers | **UNKNOWN** |
| **Local Master** | Rendered `THE_LAST_WEDDING_GIFT_MASTER_LOCAL.mp4` | **NOT GENERATED**| `assemble_master.py` was created but not executed | **CONFIRMED** |

---

## 2. Analysis of Inaccessible Evidence & Impact

### A. Muse AI Internal Diffusion Seeds & Sampling Hyperparameters
- **Evidence Gap:** The web interface at `https://muse.ai/` accepts natural language prompts and reference images, but does not expose or log random seeds, CFG guidance scales, sampler steps, or denoise factors.
- **Forensic Assessment:** While the exact numerical seeds are `UNKNOWN`, this evidence gap **does not compromise** the root cause analysis. The duration drift (+30s) and dialogue truncation were caused by textual prompt allocation and generative model duration quantization, not stochastic seed variation.

### B. Cloud Shell Bash History in `/workspace/`
- **Evidence Gap:** Direct interactive SSH access to Muse AI's container shell was not maintained after subagent session completion.
- **Forensic Assessment:** The full stdout/stderr reports from Muse AI's container execution were captured in the browser subagent's transcript logs (Lines 613, 622, 625), confirming the exact FFmpeg flags, two-pass loudnorm metrics, and file byte counts.

### C. Latent-Space Character Identity Drift Metrics
- **Evidence Gap:** Frame-by-frame deep latent cosine similarity requires direct access to the generator's internal vision encoder.
- **Forensic Assessment:** As a verified proxy, we extracted 24-bit RGB keyframes at 50% midpoint of all 31 clips and analyzed them using OpenCV color histograms, Laplcian variance, and visual feature comparison. Character facial variation between Scene 1 and Scene 2/3 is classified as **PROBABLE**, supported by visible photographic evidence in `audit/keyframes/contact_sheet_all_shots.jpg`.

---

## 3. High-Confidence vs. Probable Findings Matrix

### Confirmed High-Confidence Findings (100% Provable by Hard Data)
1. **The master film is exactly 274.006s**, 34.006s over the 240.0s target (`audit/master_ffprobe.json`).
2. **The 31 clips sum to exactly 274.000s**, proving zero trimming occurred in Stage 5 assembly (`audit/clips_ffprobe.json`).
3. **15 clips expanded to 10.00s**, generating 30 seconds of unbudgeted footage (`audit/shot_timing_comparison.json`).
4. **The original screenplay contained 760 words**, exceeding 4-minute conversational capacity (`audit/dialogue_fidelity_summary.json`).
5. **Shot 05 omitted the phrase "And don't tell anyone"**, confirmed by word-level Whisper ASR (`audit/transcription_analysis.json`).
6. **The local BGM file is 248.0s**, failing to match either the 240s target or the 274s master (`audit/asset_provenance.csv`).
7. **The delivery QC gate failed**, approving the file despite knowing it ran 274.0s (Subagent Transcript Line 622).

### Probable Findings (Strong Empirical Evidence, Model Black-Box Limits)
1. **Vanessa facial embedding drift:** Visible variance in cheekbone definition and makeup intensity between Scene 1 and Scene 2 is attributed to separate batch generation threads without cross-batch latent seeding.
