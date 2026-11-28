# Flow Film Studio — LESSONS LEARNED

> Pure-Gemini (14 staff `5+2+4+3`, `<=10` bullets, `<=1,200` chars).

## [STUDIO]
- Protect `audit/*` & approved `output/*`; write audits to `07_hollywood_audit/` or `scratch/`.
- Keep models/caches/Blender on `D:\AI_Cinema_Arsenal\`; offload `>14 GB` diffusion to Colab 16GB+.
- Single-Writer, Pure-Gemini (0 Claude/GPT), SHA-256 handoff, human 3 EP gates; `4.1`+`4.2` (`Hydrogen XHigh`) READ-ONLY on `00_previz/` & `00..05`.
- Blender 4-Step (`1.5`, 1C, 0 cr): Previz (`t0/t50/t100`, skip static/CU) -> 1-Pass Locked Frame -> 1-Ref-Only I2V (`1920x1080`, `strictly` dur, `0/50/100%`, 0 `dx/dy/dz`) -> `ffprobe` `0/50/90%` gate.
- Katz P5 (`74` moves): FM-18 multi-char, Static-First `35–45%`, Push/Zoom `<=20%` (cooldown `>=2`), no `>=75mm` Z-dolly.
- Audio: Demucs + Seed-VC (`f0_condition=False`); no `dynaudnorm`/`PitchShift > ±1.5st`; pre-AAC `<= -2.15 dBTP`.
- Live-action upscale: `cinema_live_action` only (no `realesr-animevideov3`).
- Room 2: 4-Acc Pool (`MultiAccountMusePool`, 1-Chrome fallback); mandatory `4.1 visual-qa` pre-Gate 2.
- Win Unicode: `cv2.imdecode(np.frombuffer(p.read_bytes(), np.uint8), cv2.IMREAD_COLOR)`.
