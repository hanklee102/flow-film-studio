"""Pure-NumPy Procedural Foley & Cinema Sound Effects Generator for Flow Film Studio."""

from __future__ import annotations

import math
from pathlib import Path
import wave

import numpy as np


def _save_stereo_wav(path: Path, stereo_signal: np.ndarray, sample_rate: int = 44100) -> Path:
    """Save float32 stereo numpy array [-1.0, 1.0] to 16-bit PCM WAV."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo_signal * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(clipped.tobytes())
    return path


def synthesize_phone_vibrate(out_path: Path, duration_sec: float = 1.2, sr: int = 44100) -> Path:
    """Synthesize double-buzz smartphone vibration on a resonant wooden surface."""
    total_samples = int(duration_sec * sr)
    t = np.linspace(0.0, duration_sec, total_samples, endpoint=False, dtype=np.float32)
    signal = np.zeros(total_samples, dtype=np.float32)

    # Two bursts: 0.1s - 0.45s and 0.55s - 0.90s
    for b_start, b_end in [(0.10, 0.45), (0.55, 0.90)]:
        mask = (t >= b_start) & (t <= b_end)
        b_t = t[mask] - b_start
        b_dur = b_end - b_start
        env = np.sin(np.pi * (b_t / b_dur)) ** 2
        # Motor frequency ~ 160Hz with wood table resonance harmonics (320Hz, 480Hz) + noise
        carrier = (
            0.65 * np.sin(2.0 * np.pi * 160.0 * b_t)
            + 0.25 * np.sin(2.0 * np.pi * 320.0 * b_t)
            + 0.10 * np.sin(2.0 * np.pi * 480.0 * b_t)
        )
        noise = np.random.uniform(-0.15, 0.15, size=len(b_t))
        signal[mask] += (carrier + noise) * env * 0.75

    stereo = np.stack([signal * 0.95, signal * 1.05], axis=-1)
    return _save_stereo_wav(out_path, stereo, sr)


def synthesize_rapid_mouse_clicks(out_path: Path, duration_sec: float = 4.0, click_count: int = 12, sr: int = 44100) -> Path:
    """Synthesize rapid mechanical mouse & keyboard clicks with tactile micro-transients."""
    total_samples = int(duration_sec * sr)
    signal = np.zeros(total_samples, dtype=np.float32)

    # Click timings
    np.random.seed(42)
    timings = np.sort(np.random.uniform(0.2, duration_sec - 0.2, click_count))

    for ct in timings:
        start_idx = int(ct * sr)
        # Click is a 15ms transient with sharp attack and 1.8kHz - 4.2kHz resonances
        dur_samples = int(0.018 * sr)
        if start_idx + dur_samples >= total_samples:
            continue
        c_t = np.linspace(0.0, 0.018, dur_samples, endpoint=False, dtype=np.float32)
        env = np.exp(-c_t * 380.0)
        click_sound = (
            0.50 * np.sin(2.0 * np.pi * 2200.0 * c_t)
            + 0.30 * np.sin(2.0 * np.pi * 3800.0 * c_t)
            + 0.20 * np.random.uniform(-1.0, 1.0, dur_samples)
        ) * env
        signal[start_idx : start_idx + dur_samples] += click_sound * 0.85

    stereo = np.stack([signal * 1.0, signal * 0.9], axis=-1)
    return _save_stereo_wav(out_path, stereo, sr)


def synthesize_metal_ting(out_path: Path, duration_sec: float = 2.5, sr: int = 44100) -> Path:
    """Synthesize high-crystalline metallic ding / notification ping with long shimmer tail."""
    total_samples = int(duration_sec * sr)
    t = np.linspace(0.0, duration_sec, total_samples, endpoint=False, dtype=np.float32)

    # Crisp metallic overtone cluster (2640Hz fundamental, 4180Hz, 6300Hz, 8800Hz)
    env1 = np.exp(-t * 2.8)
    env2 = np.exp(-t * 4.5)
    env3 = np.exp(-t * 8.0)

    ting = (
        0.55 * np.sin(2.0 * np.pi * 2640.0 * t) * env1
        + 0.25 * np.sin(2.0 * np.pi * 4180.0 * t) * env2
        + 0.15 * np.sin(2.0 * np.pi * 6300.0 * t) * env3
        + 0.05 * np.sin(2.0 * np.pi * 8800.0 * t) * env3
    )

    stereo = np.stack([ting, ting], axis=-1)
    return _save_stereo_wav(out_path, stereo, sr)


def synthesize_heartbeat_loop(out_path: Path, duration_sec: float = 8.0, bpm: float = 125.0, sr: int = 44100) -> Path:
    """Synthesize deep sub-bass cinematic heartbeat pulse (lub-dub) accelerating tension."""
    total_samples = int(duration_sec * sr)
    t = np.linspace(0.0, duration_sec, total_samples, endpoint=False, dtype=np.float32)
    signal = np.zeros(total_samples, dtype=np.float32)

    beat_interval = 60.0 / bpm
    current_time = 0.25
    while current_time < duration_sec - 0.3:
        # Lub (1st beat)
        idx1 = int(current_time * sr)
        dur1 = int(0.12 * sr)
        if idx1 + dur1 < total_samples:
            t1 = np.linspace(0.0, 0.12, dur1, endpoint=False, dtype=np.float32)
            env1 = np.sin(np.pi * (t1 / 0.12)) ** 2
            thud1 = np.sin(2.0 * np.pi * (52.0 - 15.0 * t1) * t1) * env1 * 0.9
            signal[idx1 : idx1 + dur1] += thud1

        # Dub (2nd beat, 0.16s after lub)
        idx2 = int((current_time + 0.16) * sr)
        dur2 = int(0.14 * sr)
        if idx2 + dur2 < total_samples:
            t2 = np.linspace(0.0, 0.14, dur2, endpoint=False, dtype=np.float32)
            env2 = np.sin(np.pi * (t2 / 0.14)) ** 2
            thud2 = np.sin(2.0 * np.pi * (48.0 - 12.0 * t2) * t2) * env2 * 0.75
            signal[idx2 : idx2 + dur2] += thud2

        current_time += beat_interval

    stereo = np.stack([signal, signal], axis=-1)
    return _save_stereo_wav(out_path, stereo, sr)


def synthesize_glitch_burst(out_path: Path, duration_sec: float = 1.0, sr: int = 44100) -> Path:
    """Synthesize digital bit-crush and waveform stutter glitch burst."""
    total_samples = int(duration_sec * sr)
    t = np.linspace(0.0, duration_sec, total_samples, endpoint=False, dtype=np.float32)

    env = np.exp(-t * 4.2)
    noise = np.random.uniform(-0.8, 0.8, total_samples).astype(np.float32)
    # Bit crush / sample & hold effect
    step = 32
    for i in range(0, total_samples, step):
        noise[i : i + step] = noise[i]

    carrier = np.sin(2.0 * np.pi * (320.0 + 800.0 * np.sin(2.0 * np.pi * 35.0 * t)) * t)
    glitch = (carrier * 0.4 + noise * 0.6) * env * 0.85

    stereo = np.stack([glitch, np.roll(glitch, 120)], axis=-1)
    return _save_stereo_wav(out_path, stereo, sr)


def synthesize_margin_call_alarm(out_path: Path, duration_sec: float = 2.5, sr: int = 44100) -> Path:
    """Synthesize high-tech liquidation / margin call warning siren."""
    total_samples = int(duration_sec * sr)
    t = np.linspace(0.0, duration_sec, total_samples, endpoint=False, dtype=np.float32)

    # 3 warning pulses: 0.1-0.7s, 0.9-1.5s, 1.7-2.3s
    signal = np.zeros(total_samples, dtype=np.float32)
    for p_s, p_e in [(0.1, 0.7), (0.9, 1.5), (1.7, 2.3)]:
        mask = (t >= p_s) & (t <= p_e)
        pt = t[mask] - p_s
        pd = p_e - p_s
        env = np.sin(np.pi * (pt / pd)) ** 2
        # Frequency sweep from 880Hz down to 660Hz
        freq = 880.0 - 220.0 * (pt / pd)
        pulse = (
            0.7 * np.sin(2.0 * np.pi * freq * pt)
            + 0.3 * np.sin(2.0 * np.pi * freq * 2.0 * pt)
        ) * env
        signal[mask] += pulse * 0.7

    stereo = np.stack([signal, signal], axis=-1)
    return _save_stereo_wav(out_path, stereo, sr)
