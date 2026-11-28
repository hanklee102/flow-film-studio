"""Wave 5 — Cinema Artistry & Dramatic Mastery Engine Regression Suite.

Tests all 4 cinematic levers offline with zero paid API calls:
1. Lever 1: Dramaturgy & Subtext Audit (anti-spoiler twist leak, anti-preachy V.O.,
   anti-cliché villain lines, metronomic pacing detector).
2. Lever 2: Power-Angle Blocking (`EMOTION_PROFILES`), Cinematography Variety Audit,
   EDL J-Cut / L-Cut Auto-Planner, and Real End-to-End Sample-Accurate J/L-Cut Overlap Assembly.
3. Lever 3: Intentional Dramatic Silence Pockets, Real Living Foley Bus (`synthesize_living_foley_cue`
   & `build_living_foley_tracks_from_edl`), and Black-Box Audit Silence-Pocket Whitelisting.
4. Lever 4: BGM Loop-Fatigue Detector, Thematic Score Blueprint, and Strict Dialect Anti-Drift Lock.
"""

from __future__ import annotations

import math
from pathlib import Path
import subprocess
import sys

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.artifact_registry import ArtifactRecord
from studio.blackbox_audit import audit_from_rea_video_breakdown
from studio.cinematography import (
    EMOTION_PROFILES,
    CinematographyDirector,
    audit_cinematography_variety,
    compile_cinematic_muse_prompt,
)
from studio.dialogue_timing import audit_dramaturgy_and_subtext
from studio.edl_engine import (
    ShotMediaTimingInput,
    apply_cinematic_rhythm_and_jl_cuts,
    build_edl_from_contract,
)
from studio.hollywood_audio import (
    audit_bgm_loop_fatigue,
    build_living_foley_tracks_from_edl,
    build_thematic_score_blueprint,
    mix_cinema_audio_pedalboard,
    synthesize_living_foley_cue,
)
from studio.postprod import assemble_unified_cinema_master, find_ffmpeg
from studio.production_contract import (
    AudioDeliverySpec,
    CharacterSpec,
    DialogueLineSpec,
    ProductionContract,
    QAPolicy,
    SceneSpec,
    ShotContractSpec,
)


def _make_contract(
    *,
    production_id: str,
    scene_registry: list[SceneSpec],
    shots: list[ShotContractSpec],
    dialogue_lines: list[DialogueLineSpec],
    target_frames: int,
    require_soundtrack: bool = True,
) -> ProductionContract:
    return ProductionContract(
        production_id=production_id,
        title=production_id.replace("_", " ").title(),
        approved_dialogue_manifest=dialogue_lines,
        target_duration_frames=target_frames,
        duration_tolerance_frames=24,
        character_registry={
            "DANIEL": CharacterSpec(
                character_id="DANIEL",
                display_name="Daniel",
                visual_description="Early 30s American man in tailored charcoal wool coat",
                voice_profile="Standard American English (en-US), calm warm baritone",
            ),
            "ARTHUR": CharacterSpec(
                character_id="ARTHUR",
                display_name="Arthur",
                visual_description="Late 50s silver-haired American executive in bespoke tuxedo",
                voice_profile="Standard American English (en-US), crisp authoritative bass",
            ),
            "VICTORIA": CharacterSpec(
                character_id="VICTORIA",
                display_name="Victoria",
                visual_description="Early 30s woman in burgundy silk evening gown",
                voice_profile="Standard American English (en-US), sharp composed alto",
            ),
        },
        scene_registry=scene_registry,
        shots=shots,
        audio_delivery_spec=AudioDeliverySpec(
            require_soundtrack=require_soundtrack,
            target_lufs=-16.0,
            max_true_peak_dbtp=-1.5,
        ),
        qa_policy=QAPolicy(),
    )


def _generate_synthetic_clip(
    out_mp4: Path,
    *,
    duration_sec: float = 3.0,
    fps: int = 24,
    color_hex: str = "0x1A2B3C",
    tone_hz: float | None = None,
    tone_amp: float = 0.25,
) -> Path:
    """Create a deterministic offline MP4 with either a crisp sine tone or near-silent floor."""
    ff = find_ffmpeg()
    sr = 48000
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float64) / float(sr)
    if tone_hz is not None:
        sig = tone_amp * np.sin(2.0 * np.pi * tone_hz * t)
    else:
        rng = np.random.default_rng(7)
        sig = rng.normal(0.0, 1e-4, size=n)  # ~ -80 dBFS silent room floor
    wav_p = out_mp4.with_suffix(".wav")
    sf.write(str(wav_p), np.stack([sig, sig], axis=1).astype(np.float32), sr, subtype="PCM_16")

    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color_hex}:s=640x360:r={fps}:d={duration_sec:.4f}",
            "-i",
            str(wav_p),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "pcm_s16le",
            "-shortest",
            str(out_mp4),
        ],
        check=True,
    )
    return out_mp4


# ---------------------------------------------------------------------------
# TEST 1 — Lever 1: Dramaturgy & Subtext Audit
# ---------------------------------------------------------------------------

def test_lever1_dramaturgy_audit_catches_soap_opera_and_passes_prestige():
    # A. Flawed "AI drama" contract with all 4 weaknesses
    flawed_shots: list[ShotContractSpec] = []
    flawed_dls: list[DialogueLineSpec] = []
    flawed_lines = [
        ("DANIEL_VO", "Three months ago, I secretly bought Sterling Holdings — worth forty million."),
        ("VICTORIA", "Do you have any idea who I am?! You're pathetic, you don't belong here."),
        ("DANIEL", "I brought the vintage Bordeaux."),
        ("ARTHUR", "You're just a nobody, know your place and get out."),
        ("VICTORIA", "Wait until everyone sees what I do."),
        ("DANIEL", "Please lower your voice."),
        ("ARTHUR", "Security, remove him."),
        ("DANIEL", "Check your phone, Arthur."),
        ("ARTHUR", "Impossible!"),
        ("DANIEL_VO", "Real respect cannot be bought. It is earned in how you treat people."),
    ]
    for i, (spk, txt) in enumerate(flawed_lines, start=1):
        sc_id = f"SC{((i - 1) // 2) + 1:02d}"
        sh_id = f"{sc_id}_SH{i:03d}"
        ln_id = f"L{i:03d}"
        flawed_dls.append(
            DialogueLineSpec(
                line_id=ln_id,
                scene_id=sc_id,
                shot_id=sh_id,
                speaker_id=spk,
                approved_text=txt,
                order_index=i,
            )
        )
        flawed_shots.append(
            ShotContractSpec(
                shot_id=sh_id,
                shot_num=i,
                scene_id=sc_id,
                planned_duration_frames=144,  # 6.0s metronomic every single shot!
                dialogue_line_ids=(ln_id,),
                action="Character stands and speaks at dining table.",
            )
        )
    scenes_flawed = [
        SceneSpec(scene_id=f"SC{s:02d}", scene_num=s, title=f"Scene {s}", location_id="DINING_HALL", target_frames=288)
        for s in range(1, 6)
    ]
    flawed_contract = _make_contract(
        production_id="soap_flawed",
        scene_registry=scenes_flawed,
        shots=flawed_shots,
        dialogue_lines=flawed_dls,
        target_frames=1440,
    )

    rep_warn = audit_dramaturgy_and_subtext(flawed_contract, strict=False)
    assert rep_warn.status == "REVIEW_REQUIRED"
    assert "EARLY_TWIST_EXPOSITION_LEAK" in rep_warn.issue_codes
    assert "MORALIZING_VO_OVEREXPLANATION" in rep_warn.issue_codes
    assert "ON_THE_NOSE_VILLAIN_CLICHE" in rep_warn.issue_codes
    assert "METRONOMIC_SHOT_DURATION" in rep_warn.issue_codes
    assert rep_warn.fast_tension_cut_count == 0

    rep_strict = audit_dramaturgy_and_subtext(flawed_contract, strict=True)
    assert rep_strict.status == "FAIL"

    # B. Clean prestige short film contract (subtext, twist held for Act 3, varied durations)
    prestige_defs = [
        (192, "DANIEL", "Evening, Arthur."),
        (120, "ARTHUR", "We seated you near the service corridor. Less draft."),
        (54, None, ""),  # 2.25s fast silent reaction cut!
        (132, "VICTORIA", "My father prefers not to advertise charity at dinner."),
        (60, "DANIEL", "Understood."),  # 2.5s tight cut!
        (168, "ARTHUR", "The board meets Tuesday. Do try to dress for the floor."),
        (48, None, ""),  # 2.0s tense eye insert!
        (156, "DANIEL", "Tuesday was moved to nine. Your secretary has the transfer sheet."),
        (66, "ARTHUR", "Who authorized a change of venue?"),
        (204, None, ""),  # 8.5s quiet visual closure — zero preachy V.O.!
    ]
    p_shots: list[ShotContractSpec] = []
    p_dls: list[DialogueLineSpec] = []
    for i, (dur_f, spk, txt) in enumerate(prestige_defs, start=1):
        sc_id = f"SC{((i - 1) // 2) + 1:02d}"
        sh_id = f"{sc_id}_SH{i:03d}"
        dl_ids: tuple[str, ...] = ()
        if spk and txt:
            ln_id = f"PL{i:03d}"
            p_dls.append(
                DialogueLineSpec(
                    line_id=ln_id,
                    scene_id=sc_id,
                    shot_id=sh_id,
                    speaker_id=spk,
                    approved_text=txt,
                    order_index=len(p_dls) + 1,
                )
            )
            dl_ids = (ln_id,)
        p_shots.append(
            ShotContractSpec(
                shot_id=sh_id,
                shot_num=i,
                scene_id=sc_id,
                planned_duration_frames=dur_f,
                dialogue_line_ids=dl_ids,
                action="Restrained prestige live-action beat.",
            )
        )
    scenes_clean = [
        SceneSpec(scene_id=f"SC{s:02d}", scene_num=s, title=f"Act {s}", location_id="DINING_HALL")
        for s in range(1, 6)
    ]
    clean_contract = _make_contract(
        production_id="prestige_clean",
        scene_registry=scenes_clean,
        shots=p_shots,
        dialogue_lines=p_dls,
        target_frames=sum(d[0] for d in prestige_defs),
    )
    rep_clean = audit_dramaturgy_and_subtext(clean_contract, strict=True)
    assert rep_clean.status == "PASS", rep_clean.warnings
    assert rep_clean.issue_codes == []
    assert rep_clean.fast_tension_cut_count >= 3

    # C. Read-only validation against real Cost of Respect contract if present on disk
    cor_contract_path = ROOT / "output" / "the_cost_of_respect" / "production_contract.json"
    if cor_contract_path.is_file():
        cor_contract = ProductionContract.load(cor_contract_path)
        cor_rep = audit_dramaturgy_and_subtext(cor_contract, strict=False)
        assert "EARLY_TWIST_EXPOSITION_LEAK" in cor_rep.issue_codes
        assert "MORALIZING_VO_OVEREXPLANATION" in cor_rep.issue_codes
        assert "ON_THE_NOSE_VILLAIN_CLICHE" in cor_rep.issue_codes


# ---------------------------------------------------------------------------
# TEST 2 — Lever 2: Power-Angle Blocking & Cinematography Variety Audit
# ---------------------------------------------------------------------------

def test_lever2_power_angles_and_cinematography_variety_audit():
    for high_key in ("humiliation", "defeat", "panic"):
        assert high_key in EMOTION_PROFILES
        assert EMOTION_PROFILES[high_key]["camera_level"] == "slightly_high"
    for low_key in ("power_shift", "determination", "authority"):
        assert low_key in EMOTION_PROFILES
        assert EMOTION_PROFILES[low_key]["camera_level"] == "slightly_low"

    # Monotonous eye-level MCU 6.0s plan triggers all 3 variety flags
    flat_shots = [
        {
            "shot_id": f"SC01_SH{i:03d}",
            "camera_level": "eye_level",
            "shot_size": "medium_close_up",
            "duration_frames": 144,
        }
        for i in range(1, 11)
    ]
    flat_rep = audit_cinematography_variety(flat_shots, fps=24.0)
    assert flat_rep["status"] == "REVIEW_REQUIRED"
    assert "MONOTONOUS_CAMERA_LEVEL" in flat_rep["issue_codes"]
    assert "MONOTONOUS_SHOT_SIZE" in flat_rep["issue_codes"]
    assert "METRONOMIC_SHOT_DURATION" in flat_rep["issue_codes"]

    # Varied prestige plan directed by CinematographyDirector passes cleanly
    director = CinematographyDirector(provider="muse_ai")
    plan = director.direct_film(
        production_id="variety_pass",
        fps=24,
        target_duration_frames=984,
        shot_inputs=[
            {"shot_id": "SC01_SH001", "scene_id": "SC01", "story_beat": "Establish", "emotion": "emotional_resolution", "emotion_intensity": 0.4, "duration_frames": 192, "visible_characters": ["DANIEL"]},
            {"shot_id": "SC01_SH002", "scene_id": "SC01", "story_beat": "Humiliation", "emotion": "humiliation", "emotion_intensity": 0.65, "duration_frames": 72, "visible_characters": ["DANIEL"], "active_speaker_id": "DANIEL"},
            {"shot_id": "SC01_SH003", "scene_id": "SC01", "story_beat": "Authority", "emotion": "authority", "emotion_intensity": 0.70, "duration_frames": 60, "visible_characters": ["ARTHUR"], "active_speaker_id": "ARTHUR"},
            {"shot_id": "SC01_SH004", "scene_id": "SC01", "story_beat": "Panic", "emotion": "panic", "emotion_intensity": 0.75, "duration_frames": 48, "visible_characters": ["VICTORIA"]},
            {"shot_id": "SC01_SH005", "scene_id": "SC01", "story_beat": "Determination", "emotion": "determination", "emotion_intensity": 0.72, "duration_frames": 120, "visible_characters": ["DANIEL"], "active_speaker_id": "DANIEL"},
            {"shot_id": "SC01_SH006", "scene_id": "SC01", "story_beat": "Defeat", "emotion": "defeat", "emotion_intensity": 0.68, "duration_frames": 180, "visible_characters": ["ARTHUR"]},
            {"shot_id": "SC01_SH007", "scene_id": "SC01", "story_beat": "Shift", "emotion": "power_shift", "emotion_intensity": 0.80, "duration_frames": 144, "visible_characters": ["DANIEL"]},
            {"shot_id": "SC01_SH008", "scene_id": "SC01", "story_beat": "Close", "emotion": "emotional_vulnerability", "emotion_intensity": 0.60, "duration_frames": 168, "visible_characters": ["DANIEL"]},
        ],
    )
    var_rep = audit_cinematography_variety(plan)
    assert var_rep["status"] == "PASS", var_rep["warnings"]
    assert var_rep["issue_codes"] == []
    assert var_rep["metrics"]["camera_level_distribution"].get("slightly_high", 0) >= 2
    assert var_rep["metrics"]["camera_level_distribution"].get("slightly_low", 0) >= 2


# ---------------------------------------------------------------------------
# TEST 3 — Lever 2: End-to-End Real Audio J-Cut & L-Cut Overlap Engine
# ---------------------------------------------------------------------------

def test_lever2_real_jl_cut_overlap_assembly(tmp_path: Path):
    clip1 = _generate_synthetic_clip(tmp_path / "sh001.mp4", duration_sec=3.0, color_hex="0x112233", tone_hz=None)
    clip2 = _generate_synthetic_clip(tmp_path / "sh002.mp4", duration_sec=3.0, color_hex="0x332211", tone_hz=440.0, tone_amp=0.30)
    clip3 = _generate_synthetic_clip(tmp_path / "sh003.mp4", duration_sec=3.0, color_hex="0x223311", tone_hz=None)

    dls = [
        DialogueLineSpec(
            line_id="DL1",
            scene_id="SC01",
            shot_id="SC01_SH002",
            speaker_id="DANIEL",
            approved_text="Check your account.",
            order_index=1,
        )
    ]
    shots = [
        ShotContractSpec(shot_id="SC01_SH001", shot_num=1, scene_id="SC01", planned_duration_frames=72, action="Silent listener waits."),
        ShotContractSpec(
            shot_id="SC01_SH002",
            shot_num=2,
            scene_id="SC01",
            planned_duration_frames=72,
            dialogue_line_ids=("DL1",),
            action="Daniel speaks calmly.",
        ),
        ShotContractSpec(shot_id="SC01_SH003", shot_num=3, scene_id="SC01", planned_duration_frames=72, action="Arthur freezes silently."),
    ]
    contract = _make_contract(
        production_id="jl_cut_test",
        scene_registry=[SceneSpec(scene_id="SC01", scene_num=1, title="Test Scene", location_id="DINING_HALL", target_frames=216)],
        shots=shots,
        dialogue_lines=dls,
        target_frames=216,
        require_soundtrack=False,
    )

    media_inputs = {
        "SC01_SH001": ShotMediaTimingInput(
            shot_id="SC01_SH001",
            asset=ArtifactRecord(artifact_id="A1", production_id="jl_cut_test", artifact_type="raw_clip", path_or_uri=str(clip1), shot_id="SC01_SH001", actual_duration_frames=72, validation_status="APPROVED"),
        ),
        "SC01_SH002": ShotMediaTimingInput(
            shot_id="SC01_SH002",
            asset=ArtifactRecord(artifact_id="A2", production_id="jl_cut_test", artifact_type="raw_clip", path_or_uri=str(clip2), shot_id="SC01_SH002", actual_duration_frames=72, validation_status="APPROVED"),
        ),
        "SC01_SH003": ShotMediaTimingInput(
            shot_id="SC01_SH003",
            asset=ArtifactRecord(artifact_id="A3", production_id="jl_cut_test", artifact_type="raw_clip", path_or_uri=str(clip3), shot_id="SC01_SH003", actual_duration_frames=72, validation_status="APPROVED"),
        ),
    }
    edl = build_edl_from_contract(contract, media_inputs)
    assert edl.total_duration_frames == 216

    # Auto-wire J-cut (1 -> 2) and L-cut (2 -> 3) with 12 frames (0.50s) overlap
    edl = apply_cinematic_rhythm_and_jl_cuts(edl, contract, default_overlap_frames=12)
    assert edl.verify_signature() is True
    assert edl.total_duration_frames == 216

    pic_items = edl.tracks["picture"].items
    assert pic_items[1].transition_in.kind == "j_cut"
    assert pic_items[1].transition_in.audio_offset_frames == -12
    assert pic_items[1].transition_out.kind == "l_cut"
    assert pic_items[1].transition_out.audio_offset_frames == 12

    work_dir = tmp_path / "work"
    out_mp4 = tmp_path / "jl_master.mp4"
    res = assemble_unified_cinema_master(
        edl,
        contract,
        out_mp4,
        work_dir=work_dir,
        srt_path=tmp_path / "jl_master.srt",
    )
    assert out_mp4.is_file()
    assert res["jl_cut_bridges_applied"] == 2
    assert res["jl_cut_report"]["j_cut_bridges"] == 1
    assert res["jl_cut_report"]["l_cut_bridges"] == 1
    assert res["edl_total_frames"] == 216
    assert abs(float(res["probe"]["duration_sec"]) - 9.0) <= 0.12

    # Measure actual audio energy on the rendered dialogue bus across the cuts!
    dlg_wav = work_dir / "edl_dialogue_concat.wav"
    audio, sr = sf.read(str(dlg_wav), dtype="float32")
    mono = np.mean(audio, axis=1) if audio.ndim == 2 else audio
    assert abs(len(mono) / float(sr) - 9.0) <= 0.02

    def _rms_db(s0: float, s1: float) -> float:
        seg = mono[int(s0 * sr) : int(s1 * sr)]
        return 20.0 * math.log10(max(float(np.sqrt(np.mean(seg * seg) + 1e-12)), 1e-7))

    # Well before J-cut (inside silent Shot 1): near silence
    early_sh1_db = _rms_db(0.5, 1.5)
    # J-cut pre-lap window (0.40s..0.05s BEFORE the visual cut at t=3.0s!): Shot 2's 440Hz tone MUST already be sounding!
    j_prelap_db = _rms_db(2.60, 2.95)
    # L-cut carry-over window (0.02s..0.35s AFTER the visual cut at t=6.0s!): Shot 2's audio MUST carry into Shot 3!
    l_carry_db = _rms_db(6.02, 6.35)
    # Late inside silent Shot 3: back to silence floor
    late_sh3_db = _rms_db(7.5, 8.5)

    assert early_sh1_db < -60.0
    assert j_prelap_db > -25.0, f"Expected J-cut pre-lap audio before t=3.0s, got {j_prelap_db:.1f} dBFS"
    assert l_carry_db > -35.0, f"Expected L-cut carry-over audio after t=6.0s, got {l_carry_db:.1f} dBFS"
    assert late_sh3_db < -60.0


# ---------------------------------------------------------------------------
# TEST 4 — Lever 3: Silence Pockets + Living Foley Bus + Audit Whitelist
# ---------------------------------------------------------------------------

def test_lever3_silence_pockets_living_foley_and_audit_whitelist(tmp_path: Path):
    sr = 48000
    dur_s = 12.0
    n = int(dur_s * sr)
    t = np.arange(n, dtype=np.float64) / float(sr)

    # Dialogue WAV: speech bursts at [0.8..2.6s] and [9.2..11.0s], silent middle [3.0..8.8s]
    dlg = np.zeros((n, 2), dtype=np.float32)
    for a, b in ((0.8, 2.6), (9.2, 11.0)):
        i0, i1 = int(a * sr), int(b * sr)
        tt = np.arange(i1 - i0) / float(sr)
        voice = (0.28 * np.sin(2.0 * np.pi * 180.0 * tt) + 0.14 * np.sin(2.0 * np.pi * 540.0 * tt)).astype(np.float32)
        dlg[i0:i1, 0] = voice
        dlg[i0:i1, 1] = voice
    dlg_wav = tmp_path / "dlg.wav"
    sf.write(str(dlg_wav), dlg, sr, subtype="PCM_16")

    # Rich continuous BGM WAV across all 12s
    bgm_mono = (
        0.22 * np.sin(2.0 * np.pi * 220.0 * t)
        + 0.14 * np.sin(2.0 * np.pi * 329.63 * t)
        + 0.10 * np.sin(2.0 * np.pi * 440.0 * t)
    ).astype(np.float32)
    bgm_wav = tmp_path / "bgm.wav"
    sf.write(str(bgm_wav), np.stack([bgm_mono, bgm_mono], axis=1), sr, subtype="PCM_16")

    # Synthesize living Foley cue
    splash_wav = tmp_path / "wine_splash.wav"
    splash_meta = synthesize_living_foley_cue("wine_splash", splash_wav, duration_sec=1.3, sample_rate=sr)
    assert splash_wav.is_file()
    assert splash_meta["source"] == "physical_dsp"
    assert splash_meta["peak_dbfs"] > -8.0

    # Check EDL-driven auto-foley detection for wine + coat actions
    shots = [
        ShotContractSpec(shot_id="SC01_SH001", shot_num=1, scene_id="SC01", planned_duration_frames=96, action="Victoria throws red wine splash across his chest."),
        ShotContractSpec(shot_id="SC01_SH002", shot_num=2, scene_id="SC01", planned_duration_frames=96, action="Daniel drapes his wool coat gently over her shoulders."),
    ]
    c_foley = _make_contract(
        production_id="foley_auto",
        scene_registry=[SceneSpec(scene_id="SC01", scene_num=1, title="Climax", location_id="DINING_HALL", target_frames=192)],
        shots=shots,
        dialogue_lines=[],
        target_frames=192,
    )
    clip_a = _generate_synthetic_clip(tmp_path / "fa.mp4", duration_sec=4.0)
    clip_b = _generate_synthetic_clip(tmp_path / "fb.mp4", duration_sec=4.0)
    edl_foley = build_edl_from_contract(
        c_foley,
        {
            "SC01_SH001": ShotMediaTimingInput(
                shot_id="SC01_SH001",
                asset=ArtifactRecord(artifact_id="FA", production_id="foley_auto", artifact_type="raw_clip", path_or_uri=str(clip_a), shot_id="SC01_SH001", actual_duration_frames=96, validation_status="APPROVED"),
            ),
            "SC01_SH002": ShotMediaTimingInput(
                shot_id="SC01_SH002",
                asset=ArtifactRecord(artifact_id="FB", production_id="foley_auto", artifact_type="raw_clip", path_or_uri=str(clip_b), shot_id="SC01_SH002", actual_duration_frames=96, validation_status="APPROVED"),
            ),
        },
    )
    auto_tracks = build_living_foley_tracks_from_edl(edl_foley, c_foley, tmp_path / "auto_foley")
    kinds = {tr["cue_kind"] for tr in auto_tracks}
    assert "wine_splash" in kinds
    assert "cloth_coat_drape" in kinds

    # Mix with a dramatic silence pocket [4.2s, 7.8s] AND the wine_splash Foley right inside at 5.5s!
    mixed_wav = tmp_path / "mixed_silence_foley.wav"
    mix_rep = mix_cinema_audio_pedalboard(
        dialogue_wav=dlg_wav,
        out_wav=mixed_wav,
        bgm_wav=bgm_wav,
        foley_tracks=[{"path": str(splash_wav), "start_sec": 5.5, "gain_db": -3.0}],
        dialogue_windows=[(0.8, 2.6), (9.2, 11.0)],
        silence_pockets=[(4.2, 7.8)],
        bgm_base_gain_db=-8.0,
        duck_db=-6.0,
        sample_rate=sr,
    )
    assert mix_rep["silence_pockets_applied"] == 1
    assert mix_rep["foley_count"] == 1

    mix_arr, _ = sf.read(str(mixed_wav), dtype="float32")
    mix_m = np.mean(mix_arr, axis=1)

    def _seg_db(s0: float, s1: float) -> float:
        seg = mix_m[int(s0 * sr) : int(s1 * sr)]
        return 20.0 * math.log10(max(float(np.sqrt(np.mean(seg * seg) + 1e-12)), 1e-7))

    normal_bgm_db = _seg_db(3.0, 3.7)       # Outside pocket, no dialogue -> full BGM
    pocket_void_db = _seg_db(4.35, 5.25)    # Inside pocket BEFORE splash -> deep silence!
    foley_hit_db = _seg_db(5.55, 6.20)      # Inside pocket ON wine_splash -> raw physical impact!

    assert (normal_bgm_db - pocket_void_db) >= 18.0, (
        f"Expected >=18 dB silence drop inside pocket: normal={normal_bgm_db:.1f}, pocket={pocket_void_db:.1f}"
    )
    assert (foley_hit_db - pocket_void_db) >= 15.0, (
        f"Expected living Foley splash >=15 dB above silence floor: hit={foley_hit_db:.1f}, floor={pocket_void_db:.1f}"
    )

    # Verify Black-Box Audit whitelists declared silence pocket while still failing unplanned dropouts!
    breakdown_single_gap = {
        "source": {"duration": 20.0, "path": "master.mp4"},
        "summary": {"duration": 20.0, "shots": 4, "production_mix": [{"label": "live_action", "ratio": 1.0}]},
        "shots": [{"start": 0.0, "end": 5.0}, {"start": 5.0, "end": 10.0}, {"start": 10.0, "end": 15.0}, {"start": 15.0, "end": 20.0}],
        "per_clip_audio": {"at_cuts_db": 1.8, "within_shots_db": 1.2, "resets_at_cuts": False},
        "speakers": {"count": 2, "speakers": [{"id": "S1", "minor": False}, {"id": "S2", "minor": False}]},
        "audio": {
            "duration": 20.0,
            "music": {"present": True, "segments": [[0.0, 4.2], [7.8, 20.0]]},  # Gap [4.2, 7.8]
            "voice": {"segments": [[1.0, 4.0], [8.5, 18.0]]},
        },
    }
    rep_no_whitelist = audit_from_rea_video_breakdown(breakdown_single_gap, expected_edl_shots=4, expected_cast_speakers=2)
    assert rep_no_whitelist["status"] == "FAIL"
    assert "BGM_DROPOUT_DETECTED" in rep_no_whitelist["issue_codes"]

    rep_whitelisted = audit_from_rea_video_breakdown(
        breakdown_single_gap,
        expected_edl_shots=4,
        expected_cast_speakers=2,
        intentional_silence_pockets=[(4.2, 7.8)],
    )
    assert rep_whitelisted["status"] == "PASS", rep_whitelisted["issues"]
    assert rep_whitelisted["metrics"]["bgm_dropouts_count"] == 0
    assert rep_whitelisted["metrics"]["intentional_silence_spans_count"] == 1

    # Add an UNDECLARED second dropout at [12.0, 15.5] -> MUST STILL FAIL!
    breakdown_two_gaps = {
        **breakdown_single_gap,
        "audio": {
            "duration": 20.0,
            "music": {"present": True, "segments": [[0.0, 4.2], [7.8, 12.0], [15.5, 20.0]]},
            "voice": {"segments": [[1.0, 4.0], [8.5, 18.0]]},
        },
    }
    rep_unplanned = audit_from_rea_video_breakdown(
        breakdown_two_gaps,
        expected_edl_shots=4,
        expected_cast_speakers=2,
        intentional_silence_pockets=[(4.2, 7.8)],
    )
    assert rep_unplanned["status"] == "FAIL"
    assert "BGM_DROPOUT_DETECTED" in rep_unplanned["issue_codes"]
    assert rep_unplanned["metrics"]["bgm_dropouts_count"] == 1
    assert rep_unplanned["metrics"]["intentional_silence_spans_count"] == 1


# ---------------------------------------------------------------------------
# TEST 5 — Lever 4: BGM Loop Fatigue, Thematic Score Blueprint & Dialect Lock
# ---------------------------------------------------------------------------

def test_lever4_bgm_loop_fatigue_score_blueprint_and_strict_dialect_lock(tmp_path: Path):
    sr = 16000
    dur_s = 24.0

    # A. Repetitive 4.0s chord loop tiled 6 times (identical bars, flat macro loudness)
    bar_n = int(4.0 * sr)
    tb = np.arange(bar_n, dtype=np.float64) / float(sr)
    bar_env = 0.35 + 0.65 * np.exp(-np.mod(tb, 1.0) * 3.5)
    bar_sig = (
        bar_env
        * (
            0.25 * np.sin(2.0 * np.pi * 130.81 * tb)
            + 0.18 * np.sin(2.0 * np.pi * 329.63 * tb) * (tb < 2.0)
            + 0.18 * np.sin(2.0 * np.pi * 392.00 * tb) * (tb >= 2.0)
            + 0.08 * np.sin(2.0 * np.pi * 2400.0 * tb) * np.exp(-np.mod(tb, 2.0) * 8.0)
        )
    )
    loop_sig = np.tile(bar_sig, 6).astype(np.float32)
    loop_wav = tmp_path / "repetitive_loop.wav"
    sf.write(str(loop_wav), np.stack([loop_sig, loop_sig], axis=1), sr, subtype="PCM_16")

    rep_loop = audit_bgm_loop_fatigue(loop_wav, strict=True)
    assert rep_loop["status"] == "FAIL"
    assert "BGM_REPETITIVE_LOOP_FATIGUE" in rep_loop["issue_codes"]
    assert "BGM_FLAT_DYNAMIC_ARC" in rep_loop["issue_codes"]
    assert rep_loop["peak_loop_autocorr"] >= 0.90
    assert abs(rep_loop["peak_loop_lag_sec"] - 4.0) <= 0.3

    # B. Evolving through-composed multi-act dynamic score (ppp -> mf -> silence drop -> fff -> pp)
    n_tot = int(dur_s * sr)
    t = np.arange(n_tot, dtype=np.float64) / float(sr)
    evo = np.zeros(n_tot, dtype=np.float64)
    # Act 1 (0..6s): sparse quiet high piano motif (ppp)
    m1 = t < 6.0
    evo[m1] = 0.035 * np.sin(2.0 * np.pi * 587.33 * t[m1]) * np.exp(-np.maximum(0.0, t[m1] - 0.5) * 0.35)
    # Act 2 (6..12s): rising dark cello pulse (mf)
    m2 = (t >= 6.0) & (t < 12.0)
    ramp2 = 0.08 + 0.16 * ((t[m2] - 6.0) / 6.0)
    evo[m2] = ramp2 * (np.sin(2.0 * np.pi * 98.0 * t[m2]) + 0.4 * np.sin(2.0 * np.pi * 293.66 * t[m2]))
    # Climax drop (12..15s): intentional silence pocket!
    # Act 3 climax (15..20.5s): full orchestral brass/strings swell (fff)
    m3 = (t >= 15.0) & (t < 20.5)
    swell3 = 0.45 * np.sin(np.pi * (t[m3] - 15.0) / 5.5) ** 0.7
    evo[m3] = swell3 * (
        0.6 * np.sin(2.0 * np.pi * 110.0 * t[m3])
        + 0.5 * np.sin(2.0 * np.pi * 440.0 * t[m3])
        + 0.35 * np.sin(2.0 * np.pi * 1760.0 * t[m3])
    )
    # Resolution (20.5..24s): gentle decaying solo note (pp)
    m4 = t >= 20.5
    evo[m4] = 0.045 * np.sin(2.0 * np.pi * 329.63 * t[m4]) * np.exp(-(t[m4] - 20.5) * 0.9)

    evo_wav = tmp_path / "evolving_score.wav"
    sf.write(str(evo_wav), np.stack([evo, evo], axis=1).astype(np.float32), sr, subtype="PCM_16")

    rep_evo = audit_bgm_loop_fatigue(evo_wav, strict=True)
    assert rep_evo["status"] == "PASS", rep_evo["warnings"]
    assert rep_evo["issue_codes"] == []
    assert rep_evo["dynamic_range_db"] >= 10.0
    assert rep_evo["peak_loop_autocorr"] < 0.82

    # C. Thematic Score Blueprint builds act cues + ACE-Step prompts + silence pocket
    bp_scenes = [
        SceneSpec(scene_id=f"SC0{i}", scene_num=i, title=t_name, location_id="DINING_HALL", target_frames=120)
        for i, t_name in enumerate(["Arrival", "Escalation", "The Toast", "Quiet Exit"], start=1)
    ]
    bp_shots = [
        ShotContractSpec(shot_id=f"SC0{i}_SH001", shot_num=i, scene_id=f"SC0{i}", planned_duration_frames=120, action="Drama beat.")
        for i in range(1, 5)
    ]
    bp_contract = _make_contract(
        production_id="score_bp",
        scene_registry=bp_scenes,
        shots=bp_shots,
        dialogue_lines=[],
        target_frames=480,
    )
    bp = build_thematic_score_blueprint(bp_contract)
    assert len(bp["act_cues"]) == 4
    assert "SILENCE_DROP_TO_FFF" in bp["dynamic_contour"]
    assert len(bp["recommended_silence_pockets"]) >= 1
    assert all("NO repeating 4-bar chord loop" in c["ace_step_prompt"] for c in bp["act_cues"])

    # D. Strict Dialect Anti-Drift Lock in prompt_compiler
    director = CinematographyDirector(provider="muse_ai")
    plan = director.direct_film(
        production_id="dialect_lock_test",
        fps=24,
        target_duration_frames=120,
        shot_inputs=[
            {
                "shot_id": "SC01_SH001",
                "scene_id": "SC01",
                "story_beat": "Confrontation",
                "emotion": "confrontation",
                "emotion_intensity": 0.70,
                "duration_frames": 120,
                "active_speaker_id": "DANIEL",
                "visible_characters": ["DANIEL"],
                "dialogue_line_ids": ["L001"],
                "dialogue_text": "You had your chance to listen.",
            }
        ],
    )
    shot_spec = plan.shots[0]

    compiled_us = compile_cinematic_muse_prompt(
        shot_spec,
        voice_accent_lock="Standard American English (en-US), calm warm baritone",
        strict_voice_accent_lock=True,
    )
    assert "no British or RP accent drift" in compiled_us.negative_prompt
    assert not any("MISSING_VOICE_ACCENT_LOCK" in c for c in compiled_us.contradictions)

    compiled_uk = compile_cinematic_muse_prompt(
        shot_spec,
        voice_accent_lock="Standard British English (en-GB), crisp RP",
        strict_voice_accent_lock=True,
    )
    assert "no American accent drift" in compiled_uk.negative_prompt

    compiled_missing = compile_cinematic_muse_prompt(
        shot_spec,
        voice_accent_lock="",
        strict_voice_accent_lock=True,
    )
    assert any("MISSING_VOICE_ACCENT_LOCK" in c for c in compiled_missing.contradictions)
