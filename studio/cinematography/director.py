"""Phases 3, 4, 7 & 15 — AI Cinematography Director & Visual Intensity Budget.

Provides:
- `VisualIntensityBudget`: enforces restraint so aggressive moves (crash_zoom,
  dolly_zoom, whip_pan, etc.) are rare, earned, spaced apart, and never spammed.
- `CinematographyDirector`: supports Auto Director (emotion + beat + speaker +
  provider + continuity reasoning), Manual Director (respects locked overrides),
  and Hybrid mode.
- Phase 7 + P5 Steven Katz Speaker-Aware Cinematography: combines FM-18-safe
  multi-character framing (Dirty OTS, Katz Depth-Staged 2-3 Shots, Katz
  Indirection, Silent Masters) with earned single-speaker punctuation, enforces
  Static-First defaults, Push/Zoom <= 20% cap, and Katz Optical Coupling.
- Phase 15 `build_last_wedding_gift_cinematic_plan()`: generates a restrained,
  narratively motivated, 240.0s (5760 frames @ 24fps) revised 31-shot plan from
  the read-only `THE LAST WEDDING GIFT` story bible without modifying any
  historical production files.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import re
from typing import Any

from .continuity import SpatialContinuityEngine
from .katz_staging import (
    FORWARD_PUSH_ZOOM_MOVEMENTS,
    KATZ_SHOT_SIZE_OPTICS_MAP,
    KATZ_SHOT_SIZES,
    audit_fm18_multi_char_safety,
    detect_mobile_staging_cue,
    enforce_katz_optical_coupling,
    is_forward_push_zoom,
    is_telephoto_lens,
    is_withheld_eyeline_position,
    plan_katz_shot_staging,
)
from .movement_registry import CAMERA_MOVEMENT_REGISTRY, get_movement
from .provider_capabilities import get_provider_profile, resolve_movement_for_provider
from .shot_planner import (
    CameraContinuitySpec,
    CameraMovementInstruction,
    CinematicShotPlan,
    CinematicShotSpec,
    GenerationPolicySpec,
    LensSpec,
    ShotAudioSpec,
)

__all__ = [
    "CINEMATOGRAPHY_STYLE_PROFILES",
    "EMOTION_PROFILES",
    "EMOTION_SYNONYM_MAP",
    "SHOT_SIZE_OPTICS_MAP",
    "KATZ_SHOT_SIZE_OPTICS_MAP",
    "VISUAL_MAGNETISM_PRESETS",
    "resolve_emotion_profile_key",
    "get_emotion_visual_palette",
    "build_visual_magnetism_spec",
    "suggest_hero_visual_hooks",
    "VisualIntensityBudget",
    "CinematographyDirector",
    "QualityFallbackProposal",
    "propose_quality_based_fallback",
    "apply_quality_fallback_to_plan",
    "audit_cinematography_variety",
    "build_last_wedding_gift_cinematic_plan",
]

# P3 + P5 — Distinct Directorial Identities & Restraint Budgets for All 4 UI Cinematography Styles
# Rebalanced to static-first + lateral/OTS/rack-focus/dolly-out grammar with hard <=20% Push/Zoom cap.
CINEMATOGRAPHY_STYLE_PROFILES: dict[str, dict[str, Any]] = {
    "prestige_drama": {
        "display_name": "Prestige Drama",
        "description": "Restrained classic cinema prioritizing static-first staging, deliberate framing, and crisp lip-sync.",
        "budget": {
            "max_aggressive_per_scene": 1,
            "max_aggressive_per_film": 2,
            "min_shots_between_aggressive": 4,
            "max_consecutive_identical_moves": 2,
            "max_moderate_ratio": 0.52,
            "max_push_zoom_ratio": 0.20,
            "min_shots_between_push_zoom": 2,
        },
        "favored_movements": (
            "locked_off_static",
            "over_the_shoulder_tracking",
            "rack_focus",
            "micro_slider_right",
            "dolly_out",
            "reveal_from_blur",
            "foreground_reveal",
            "slow_pan",
            "slow_push_in",
        ),
        "dialogue_movements": (
            "locked_off_static",
            "over_the_shoulder_tracking",
            "rack_focus",
            "micro_slider_right",
            "dolly_out",
            "reveal_from_blur",
            "micro_slider_left",
            "slow_pan",
            "slow_push_in",
        ),
        "silent_style_boosts": (
            "foreground_reveal",
            "rack_focus",
            "dolly_out",
            "reveal_from_blur",
            "micro_slider_right",
            "depth_reveal",
            "jib_reveal",
            "slow_pan",
            "locked_off_static",
        ),
    },
    "thriller_tension": {
        "display_name": "Thriller Tension",
        "description": "Taut suspense, voyeuristic parallax, and psychological destabilization with elevated kinetic pressure.",
        "budget": {
            "max_aggressive_per_scene": 2,
            "max_aggressive_per_film": 3,
            "min_shots_between_aggressive": 3,
            "max_consecutive_identical_moves": 2,
            "max_moderate_ratio": 0.65,
            "max_push_zoom_ratio": 0.20,
            "min_shots_between_push_zoom": 2,
        },
        "favored_movements": (
            "dutch_roll",
            "parallax_movement",
            "foreground_reveal",
            "body_mounted_snorricam",
            "rack_focus",
            "subtle_handheld",
            "whip_pan_transition",
            "low_angle_tracking",
            "locked_off_static",
            "dolly_zoom",
        ),
        "dialogue_movements": (
            "subtle_handheld",
            "rack_focus",
            "over_the_shoulder_tracking",
            "micro_slider_left",
            "locked_off_static",
            "dolly_out",
            "slow_zoom_out",
            "slow_zoom_in",
            "slow_push_in",
        ),
        "silent_style_boosts": (
            "dutch_roll",
            "parallax_movement",
            "foreground_reveal",
            "low_angle_tracking",
            "body_mounted_snorricam",
            "subtle_handheld",
            "rack_focus",
            "whip_pan_transition",
            "dolly_zoom",
            "through_opening_push",
        ),
        "silent_by_emotion": {
            "suspicion": ("parallax_movement", "foreground_reveal", "dutch_roll", "rack_focus", "through_opening_push", "slow_zoom_in"),
            "rising_tension": ("parallax_movement", "dutch_roll", "foreground_reveal", "subtle_handheld", "through_opening_push"),
            "power_shift": ("low_angle_tracking", "dutch_roll", "parallax_movement", "arc_shot", "through_opening_push"),
            "authority": ("low_angle_tracking", "dutch_roll", "parallax_movement", "locked_off_static"),
            "determination": ("low_angle_tracking", "steadicam_follow", "parallax_movement", "locked_off_static"),
            "discovery_betrayal": ("rack_focus", "dutch_roll", "reveal_from_blur", "parallax_movement", "dolly_zoom"),
            "emotional_vulnerability": ("dutch_roll", "subtle_handheld", "rack_focus", "reveal_from_blur", "dolly_out"),
            "panic": ("body_mounted_snorricam", "dutch_roll", "aggressive_handheld", "subtle_handheld", "dolly_zoom"),
            "shock": ("dolly_zoom", "crash_zoom", "dutch_roll", "body_mounted_snorricam", "subtle_handheld"),
            "humiliation": ("high_angle_tracking", "dutch_roll", "subtle_handheld", "dolly_out"),
            "defeat": ("high_angle_tracking", "slow_zoom_out", "dolly_out", "dutch_roll"),
            "emotional_resolution": ("slow_zoom_out", "dolly_out", "foreground_reveal", "depth_reveal"),
        },
        "dialogue_by_emotion": {
            "confrontation": ("subtle_handheld", "rack_focus", "over_the_shoulder_tracking", "locked_off_static", "slow_zoom_in"),
            "suspicion": ("rack_focus", "subtle_handheld", "micro_slider_left", "locked_off_static", "slow_zoom_in"),
            "rising_tension": ("subtle_handheld", "rack_focus", "over_the_shoulder_tracking", "locked_off_static", "slow_push_in"),
            "discovery_betrayal": ("rack_focus", "subtle_handheld", "reveal_from_blur", "locked_off_static"),
            "emotional_resolution": ("slow_zoom_out", "dolly_out", "locked_off_static", "subtle_handheld"),
        },
    },
    "intimate_indie": {
        "display_name": "Intimate Indie",
        "description": "Naturalistic human closeness with organic breathing handheld, gentle floating drift, and locked stillness.",
        "budget": {
            "max_aggressive_per_scene": 1,
            "max_aggressive_per_film": 1,
            "min_shots_between_aggressive": 5,
            "max_consecutive_identical_moves": 2,
            "max_moderate_ratio": 0.45,
            "max_push_zoom_ratio": 0.20,
            "min_shots_between_push_zoom": 2,
        },
        "favored_movements": (
            "locked_off_static",
            "slow_floating_camera",
            "subtle_handheld",
            "micro_slider_left",
            "micro_slider_right",
            "reveal_from_blur",
            "over_the_shoulder_tracking",
            "pov_walking",
        ),
        "dialogue_movements": (
            "slow_floating_camera",
            "locked_off_static",
            "subtle_handheld",
            "micro_slider_left",
            "reveal_from_blur",
            "dolly_out",
            "over_the_shoulder_tracking",
            "micro_slider_right",
        ),
        "silent_style_boosts": (
            "slow_floating_camera",
            "subtle_handheld",
            "micro_slider_left",
            "reveal_from_blur",
            "pov_walking",
            "micro_slider_right",
            "dolly_out",
            "locked_off_static",
        ),
        "silent_by_emotion": {
            "suspicion": ("micro_slider_left", "subtle_handheld", "slow_floating_camera", "reveal_from_blur", "pov_walking"),
            "rising_tension": ("subtle_handheld", "pov_walking", "micro_slider_left", "slow_floating_camera"),
            "power_shift": ("pov_walking", "subtle_handheld", "steadicam_follow", "micro_slider_right", "locked_off_static"),
            "authority": ("locked_off_static", "micro_slider_right", "subtle_handheld", "dolly_out"),
            "determination": ("subtle_handheld", "pov_walking", "micro_slider_left", "locked_off_static"),
            "discovery_betrayal": ("reveal_from_blur", "micro_slider_left", "subtle_handheld", "locked_off_static"),
            "emotional_vulnerability": ("slow_floating_camera", "reveal_from_blur", "micro_slider_left", "locked_off_static"),
            "panic": ("subtle_handheld", "pov_walking", "dolly_out", "locked_off_static"),
            "shock": ("subtle_handheld", "reveal_from_blur", "locked_off_static", "dolly_out"),
            "humiliation": ("locked_off_static", "subtle_handheld", "dolly_out"),
            "defeat": ("dolly_out", "slow_floating_camera", "locked_off_static"),
            "emotional_resolution": ("slow_floating_camera", "dolly_out", "micro_slider_right", "locked_off_static"),
        },
        "dialogue_by_emotion": {
            "confrontation": ("subtle_handheld", "over_the_shoulder_tracking", "slow_floating_camera", "locked_off_static"),
            "suspicion": ("micro_slider_left", "subtle_handheld", "slow_floating_camera", "reveal_from_blur"),
            "emotional_vulnerability": ("slow_floating_camera", "reveal_from_blur", "locked_off_static", "micro_slider_left"),
            "emotional_resolution": ("slow_floating_camera", "dolly_out", "micro_slider_right", "locked_off_static"),
            "discovery_betrayal": ("reveal_from_blur", "micro_slider_left", "subtle_handheld", "locked_off_static"),
        },
    },
    "epic_cinematic": {
        "display_name": "Epic Cinematic",
        "description": "Sweeping spatial scale, vertical crane/jib grandeur, aerial perspective, and dynamic tracking choreography.",
        "budget": {
            "max_aggressive_per_scene": 2,
            "max_aggressive_per_film": 4,
            "min_shots_between_aggressive": 3,
            "max_consecutive_identical_moves": 2,
            "max_moderate_ratio": 0.72,
            "max_push_zoom_ratio": 0.20,
            "min_shots_between_push_zoom": 2,
        },
        "favored_movements": (
            "drone_pull_back",
            "drone_fly_over",
            "crane_up",
            "crane_down",
            "low_angle_tracking",
            "arc_shot",
            "tracking_follow",
            "hyperlapse",
            "locked_timelapse",
            "drone_push_in",
        ),
        "dialogue_movements": (
            "over_the_shoulder_tracking",
            "pedestal_up",
            "dolly_out",
            "slow_pull_back",
            "locked_off_static",
            "rack_focus",
            "dolly_in",
            "slow_push_in",
        ),
        "silent_style_boosts": (
            "crane_up",
            "jib_reveal",
            "low_angle_tracking",
            "arc_shot",
            "tracking_follow",
            "boom_up",
            "drone_pull_back",
            "drone_fly_over",
            "crane_down",
            "hyperlapse",
            "locked_timelapse",
            "drone_push_in",
        ),
        "silent_by_emotion": {
            "suspicion": ("jib_reveal", "crane_up", "tracking_follow", "boom_up", "drone_fly_over"),
            "rising_tension": ("crane_up", "low_angle_tracking", "arc_shot", "jib_reveal", "tracking_follow"),
            "power_shift": ("arc_shot", "low_angle_tracking", "crane_up", "boom_up", "tracking_follow"),
            "authority": ("low_angle_tracking", "crane_up", "pedestal_up", "boom_up"),
            "determination": ("tracking_follow", "low_angle_tracking", "arc_shot", "boom_up"),
            "discovery_betrayal": ("crane_down", "jib_reveal", "depth_reveal", "rack_focus", "dolly_in"),
            "emotional_vulnerability": ("crane_down", "jib_reveal", "dolly_out", "slow_pull_back", "depth_reveal"),
            "panic": ("drone_pull_back", "crane_up", "high_angle_tracking", "dolly_zoom", "boom_down"),
            "shock": ("crash_zoom", "dolly_zoom", "crane_up", "boom_up", "low_angle_tracking"),
            "humiliation": ("high_angle_tracking", "crane_up", "boom_down", "dolly_out"),
            "defeat": ("drone_pull_back", "crane_up", "slow_pull_back", "jib_reveal"),
            "emotional_resolution": ("drone_pull_back", "crane_up", "locked_timelapse", "slow_pull_back", "jib_reveal"),
        },
        "dialogue_by_emotion": {
            "confrontation": ("over_the_shoulder_tracking", "pedestal_up", "locked_off_static", "dolly_out", "dolly_in"),
            "power_shift": ("pedestal_up", "over_the_shoulder_tracking", "dolly_out", "locked_off_static", "dolly_in"),
            "authority": ("pedestal_up", "locked_off_static", "dolly_out", "dolly_in"),
            "suspicion": ("rack_focus", "over_the_shoulder_tracking", "dolly_out", "locked_off_static", "slow_push_in"),
            "emotional_resolution": ("slow_pull_back", "dolly_out", "locked_off_static", "pedestal_up"),
        },
    },
}

# Phase 3 + P5 Emotion-to-Camera Grammar (static-first / OTS / rack_focus / micro_slider / dolly_out / slow_pan;
# slow_push_in earned & capped rather than #0 default everywhere)
EMOTION_PROFILES: dict[str, dict[str, Any]] = {
    "suspicion": {
        "preferred_movements": ("locked_off_static", "over_the_shoulder_tracking", "slow_pan", "micro_slider_right", "rack_focus", "slow_push_in"),
        "preferred_shot_size": "medium_close_up",
        "camera_level": "eye_level",
        "lens_feel": "50mm_natural",
        "dof": "shallow",
        "rationale": "Controlled stillness, OTS geometry, and measured observation build suspicion without zoom spam.",
        "color_palette_hex": ("#3D5A6C", "#1F2933", "#C29B61"),
        "visual_cause": (
            "Low-key cross-lighting casting half-face shadows through architectural mullions, "
            "muted steel-teal ambient fill (#3D5A6C), dark charcoal recesses (#1F2933), "
            "and a single dim tungsten catchlight (#C29B61)."
        ),
    },
    "discovery_betrayal": {
        "preferred_movements": ("rack_focus", "locked_off_static", "micro_slider_left", "reveal_from_blur", "slow_push_in"),
        "preferred_shot_size": "close_up",
        "camera_level": "eye_level",
        "lens_feel": "85mm_portrait",
        "dof": "very_shallow",
        "rationale": "Tight intimate framing + optical rack focus or composed stillness isolates the exact moment truth lands.",
        "color_palette_hex": ("#8C2D2D", "#1A1D24", "#D9A441"),
        "visual_cause": (
            "Hard-edged practical side light carving deep oxide-crimson undertones (#8C2D2D) "
            "against cold obsidian falloff (#1A1D24) with sharp brass specular highlights (#D9A441)."
        ),
    },
    "confrontation": {
        "preferred_movements": ("locked_off_static", "over_the_shoulder_tracking", "rack_focus", "micro_slider_right", "arc_shot", "slow_push_in"),
        "preferred_shot_size": "medium_close_up",
        "camera_level": "eye_level",
        "lens_feel": "50mm_natural",
        "dof": "shallow",
        "rationale": "Crisp shot-reverse-shot / Dirty OTS discipline and locked lip-sync clarity carry sharp verbal confrontation.",
        "color_palette_hex": ("#B85C38", "#1A1A2E", "#E6B86A"),
        "visual_cause": (
            "High-contrast raking key light pairing desaturated burnt-rust midtones (#B85C38) "
            "against heavy indigo-charcoal shadows (#1A1A2E) and crisp amber rim separation (#E6B86A)."
        ),
    },
    "shock": {
        "preferred_movements": ("locked_off_static", "rack_focus", "crash_zoom", "dolly_zoom", "slow_push_in"),
        "preferred_shot_size": "close_up",
        "camera_level": "eye_level",
        "lens_feel": "85mm_portrait",
        "dof": "very_shallow",
        "rationale": "Earned high-impact emphasis or frozen stillness reserved exclusively for major dramatic reversals.",
        "color_palette_hex": ("#C83E37", "#0F131A", "#F2E9E4"),
        "visual_cause": (
            "Stark sudden practical exposure spike with taut crimson tension accents (#C83E37), "
            "crushed obsidian background (#0F131A), and crisp high-key eye highlight (#F2E9E4)."
        ),
    },
    "rising_tension": {
        "preferred_movements": ("locked_off_static", "over_the_shoulder_tracking", "subtle_handheld", "micro_slider_right", "rack_focus", "slow_push_in"),
        "preferred_shot_size": "medium_close_up",
        "camera_level": "eye_level",
        "lens_feel": "50mm_natural",
        "dof": "shallow",
        "rationale": "Measured stillness, lateral tension, or subtle organic breathing heightens escalating dread.",
        "color_palette_hex": ("#4A6FA5", "#1C2331", "#B07D4F"),
        "visual_cause": (
            "Cool steel-blue ambient ambience (#4A6FA5) settling into dense ink-navy shadows (#1C2331) "
            "pierced by a narrow warm practical glow (#B07D4F)."
        ),
    },
    "emotional_vulnerability": {
        "preferred_movements": ("locked_off_static", "slow_floating_camera", "dolly_out", "reveal_from_blur", "micro_slider_left"),
        "preferred_shot_size": "close_up",
        "camera_level": "eye_level",
        "lens_feel": "85mm_portrait",
        "dof": "very_shallow",
        "rationale": "Quiet camera stillness honors fragile emotional honesty without visual gimmicks.",
        "color_palette_hex": ("#D4A84B", "#2C2520", "#F5F0E8"),
        "visual_cause": (
            "Soft diffused tungsten-amber key light (#D4A84B) wrapping gently into warm umber shadow (#2C2520) "
            "with delicate cream skin highlights (#F5F0E8)."
        ),
    },
    "power_shift": {
        "preferred_movements": ("locked_off_static", "pedestal_up", "arc_shot", "over_the_shoulder_tracking", "slow_push_in"),
        "preferred_shot_size": "medium_close_up",
        "camera_level": "slightly_low",
        "lens_feel": "50mm_natural",
        "dof": "shallow",
        "rationale": "Subtle low-angle elevation and deliberate framing register who now controls the room.",
        "color_palette_hex": ("#2D4F4A", "#121A18", "#D4AF37"),
        "visual_cause": (
            "Controlled architectural uplight and deep emerald-slate tones (#2D4F4A) anchored by "
            "obsidian shadows (#121A18) and disciplined burnished-gold accents (#D4AF37)."
        ),
    },
    "emotional_resolution": {
        "preferred_movements": ("dolly_out", "slow_pull_back", "slow_floating_camera", "locked_off_static"),
        "preferred_shot_size": "medium_wide",
        "camera_level": "eye_level",
        "lens_feel": "35mm_story",
        "dof": "medium",
        "rationale": "Gentle emotional pull-back releases dramatic pressure and opens the world for closure.",
        "color_palette_hex": ("#8B9A6B", "#3A352F", "#F5EBD6"),
        "visual_cause": (
            "Open natural daylight bounce with grounded sage-earth midtones (#8B9A6B), "
            "soft warm umber shadows (#3A352F), and diffused golden-cream airiness (#F5EBD6)."
        ),
    },
    "humiliation": {
        "preferred_movements": ("locked_off_static", "dolly_out", "subtle_handheld", "micro_slider_left"),
        "preferred_shot_size": "medium_close_up",
        "camera_level": "slightly_high",
        "lens_feel": "35mm_story",
        "dof": "medium",
        "rationale": "Slightly high camera angle diminishes subject stature and makes public embarrassment physically felt.",
        "color_palette_hex": ("#6E5A4F", "#1B1918", "#D9C3B0"),
        "visual_cause": (
            "Clinical overhead chandelier bounce casting downward shadow troughs (#1B1918), "
            "muted taupe skin-adjacent neutrals (#6E5A4F), and exposed pale highlights (#D9C3B0)."
        ),
    },
    "defeat": {
        "preferred_movements": ("locked_off_static", "dolly_out", "slow_pull_back"),
        "preferred_shot_size": "medium_wide",
        "camera_level": "slightly_high",
        "lens_feel": "35mm_story",
        "dof": "medium",
        "rationale": "High-angle wider framing isolates the fallen subject inside negative space after losing control.",
        "color_palette_hex": ("#505B66", "#14181D", "#C7CED6"),
        "visual_cause": (
            "Cold receding slate ambient (#505B66) pulling into deep charcoal shadow (#14181D) "
            "with drained cool highlights (#C7CED6)."
        ),
    },
    "panic": {
        "preferred_movements": ("subtle_handheld", "locked_off_static", "dolly_out", "rack_focus"),
        "preferred_shot_size": "close_up",
        "camera_level": "slightly_high",
        "lens_feel": "35mm_story",
        "dof": "shallow",
        "rationale": "Slightly high close-up with wider 35mm perspective induces claustrophobic vulnerability.",
        "color_palette_hex": ("#9E473E", "#15171E", "#E8DFD5"),
        "visual_cause": (
            "Harsh specular practical edge light (#E8DFD5) cutting across flushed terracotta tones (#9E473E) "
            "and tight indigo-black negative space (#15171E)."
        ),
    },
    "determination": {
        "preferred_movements": ("locked_off_static", "micro_slider_right", "arc_shot", "pedestal_up", "slow_push_in"),
        "preferred_shot_size": "close_up",
        "camera_level": "slightly_low",
        "lens_feel": "50mm_natural",
        "dof": "shallow",
        "rationale": "Subtle low-angle framing elevates quiet resolve without melodramatic tilt.",
        "color_palette_hex": ("#2C4C47", "#111817", "#D9B45B"),
        "visual_cause": (
            "Sculpted three-quarter key light across deep emerald-slate shadows (#2C4C47, #111817) "
            "with restrained warm-gold rim definition (#D9B45B)."
        ),
    },
    "authority": {
        "preferred_movements": ("locked_off_static", "low_angle_tracking", "pedestal_up", "micro_slider_right"),
        "preferred_shot_size": "medium",
        "camera_level": "slightly_low",
        "lens_feel": "50mm_natural",
        "dof": "shallow",
        "rationale": "Composed low-angle medium framing commands institutional power through poised architectural weight.",
        "color_palette_hex": ("#263849", "#0E141B", "#C9A66B"),
        "visual_cause": (
            "Architectural steel-navy midtones (#263849) grounded in deep charcoal blacks (#0E141B) "
            "with poised brass-amber practical accents (#C9A66B)."
        ),
    },
}

# Wave 5.5 — Visual Magnetism Presets (3-Layer Depth, Chiaroscuro Ratio, Living Micro-Motion & 35mm Optics)
VISUAL_MAGNETISM_PRESETS: dict[str, dict[str, str]] = {
    "prestige_shadow_depth": {
        "foreground_framing": (
            "3-layer dirty foreground framing: soft out-of-focus foreground silhouette edge "
            "(dark architectural doorway jamb, crystal glass rim, or warm practical bokeh) anchoring depth in front of sharp midground subject"
        ),
        "lighting_contrast_ratio": (
            "5:1 Chiaroscuro key-to-fill contrast with sculpted negative fill on the shadow cheek "
            "and a crisp motivated practical rim light separating hair and shoulders from deep background shadows"
        ),
        "atmospheric_micro_motion": (
            "subtle living atmosphere: warm practical specular glints dancing in eye catchlights and polished surfaces, "
            "faint dust motes drifting slowly through a motivated directional light shaft"
        ),
        "lens_aperture_feel": (
            "35mm cinema prime wide open at T1.8, creamy optical bokeh falloff, gentle highlight roll-off, "
            "organic 35mm celluloid skin texture with zero glossy plastic AI sheen"
        ),
    },
    "intimate_macro_tension": {
        "foreground_framing": (
            "3-layer intimate depth framing: ultra-shallow foreground soft-focus edge (tabletop reflection or foreground glass silhouette) "
            "drawing the eye directly into crisp razor-sharp focus on the subject's eyes and micro-expressions"
        ),
        "lighting_contrast_ratio": (
            "6:1 dramatic side-key lighting carving sculptural cheekbones, deep shadow falloff on the far side, "
            "and a single focused practical catchlight bringing intensity to the eyes"
        ),
        "atmospheric_micro_motion": (
            "subtle living micro-motion: natural steady eye moisture catchlight, gentle breathing shoulder movement, "
            "soft practical light flicker shifting delicately across background wood and glass bokeh"
        ),
        "lens_aperture_feel": (
            "85mm prestige portrait prime at T1.4, razor-thin plane of focus melting background into rich circular bokeh, "
            "fine organic 35mm film micro-contrast"
        ),
    },
    "architectural_power": {
        "foreground_framing": (
            "3-layer architectural perspective: clean foreground leading lines (polished table edge, warm sconce bokeh, "
            "or architectural column framing one third of the lens) opening toward a deep multi-plane room"
        ),
        "lighting_contrast_ratio": (
            "4:1 architectural prestige contrast with warm practical ceiling/sconce pools carved against cool deep shadow recesses "
            "and clean backlight separation along the subject's silhouette"
        ),
        "atmospheric_micro_motion": (
            "subtle living atmosphere: natural ambient reflections gliding across polished hardwood and glass, "
            "subtle depth parallax across multi-layered room architecture as camera drifts"
        ),
        "lens_aperture_feel": (
            "35mm anamorphic-feel cinema lens at T2.0, natural spatial perspective, rich deep shadow detail, "
            "authentic theatrical color separation"
        ),
    },
    "tactile_object_insert": {
        "foreground_framing": (
            "3-layer tactile macro depth framing: ultra-shallow soft-focus foreground surface edge "
            "leading the eye cleanly into razor-sharp micro-texture on the hero object"
        ),
        "lighting_contrast_ratio": (
            "5:1 directional raking side-key lighting sculpting tactile surface grain, metallic or glass specular edge glints, "
            "and deep velvety shadow falloff across the surrounding environment"
        ),
        "atmospheric_micro_motion": (
            "subtle living micro-motion: faint dust motes or natural steam drifting softly through directional light "
            "with delicate specular reflections across polished surfaces"
        ),
        "lens_aperture_feel": (
            "105mm macro 35mm cinema prime at T2.0, razor-thin focal plane isolating tactile object texture against creamy circular bokeh, "
            "fine organic 35mm celluloid micro-contrast"
        ),
    },
}


# Wave 6A — Screenplay Emotion Synonym Mapper & Shot-Size Optics Auto-Coupler
EMOTION_SYNONYM_MAP: dict[str, str] = {
    # Emotional vulnerability / warmth / tenderness
    "tenderness": "emotional_vulnerability",
    "empathy": "emotional_vulnerability",
    "warmth": "emotional_vulnerability",
    "affection": "emotional_vulnerability",
    "warm": "emotional_vulnerability",
    "love": "emotional_vulnerability",
    "compassion": "emotional_vulnerability",
    "pleading": "emotional_vulnerability",
    # Authority / arrogance / triumph
    "arrogance": "authority",
    "smug": "authority",
    "condescension": "authority",
    "triumph": "authority",
    "cold_authority": "authority",
    "contempt": "authority",
    "disdain": "authority",
    "superiority": "authority",
    # Suspicion / rising tension
    "suspense": "rising_tension",
    "dread": "rising_tension",
    "tension": "rising_tension",
    "urgent": "rising_tension",
    "anticipation": "rising_tension",
    "unease": "suspicion",
    "curiosity": "suspicion",
    "wary": "suspicion",
    # Confrontation / anger
    "anger": "confrontation",
    "angry": "confrontation",
    "fury": "confrontation",
    "hostile": "confrontation",
    "confrontational": "confrontation",
    "outrage": "confrontation",
    "defiance": "confrontation",
    # Panic / fear / desperation
    "desperation": "panic",
    "fear": "panic",
    "terror": "panic",
    "anxious": "panic",
    "anxiety": "panic",
    "alarm": "panic",
    # Defeat / grief / remorse / sorrow
    "grief": "defeat",
    "remorse": "defeat",
    "regret": "defeat",
    "shame": "defeat",
    "sorrow": "defeat",
    "somber": "defeat",
    "heartbreak": "defeat",
    "despair": "defeat",
    # Humiliation
    "embarrassment": "humiliation",
    "belittled": "humiliation",
    "mortified": "humiliation",
    # Determination / steely resolve / calm control
    "resolve": "determination",
    "steely": "determination",
    "calm_authority": "determination",
    "control": "determination",
    "restraint": "determination",
    "poised": "determination",
    "stoic": "determination",
    # Emotional resolution / peace / calm closure
    "peace": "emotional_resolution",
    "relief": "emotional_resolution",
    "closure": "emotional_resolution",
    "calm": "emotional_resolution",
    "serenity": "emotional_resolution",
    "acceptance": "emotional_resolution",
    # Discovery / betrayal / revelation / disbelief
    "betrayal": "discovery_betrayal",
    "revelation": "discovery_betrayal",
    "disbelief": "discovery_betrayal",
    "realization": "discovery_betrayal",
    "stunned": "shock",
}

SHOT_SIZE_OPTICS_MAP: dict[str, dict[str, str]] = {
    "extreme_wide": {"lens_feel": "24mm_wide", "dof": "deep"},
    "wide": {"lens_feel": "24mm_wide", "dof": "deep"},
    "medium_wide": {"lens_feel": "35mm_story", "dof": "medium"},
    "medium": {"lens_feel": "50mm_natural", "dof": "shallow"},
    "medium_close_up": {"lens_feel": "50mm_natural", "dof": "shallow"},
    "over_the_shoulder": {"lens_feel": "50mm_natural", "dof": "shallow"},
    "close_up": {"lens_feel": "85mm_portrait", "dof": "very_shallow"},
    "extreme_close_up": {"lens_feel": "105mm_telephoto", "dof": "very_shallow"},
    "insert": {"lens_feel": "105mm_telephoto", "dof": "very_shallow"},
    **KATZ_SHOT_SIZE_OPTICS_MAP,
}


def resolve_emotion_profile_key(emotion: str) -> str:
    """Resolve a canonical EMOTION_PROFILES key from raw or synonym screenplay emotion labels."""
    norm = re.sub(r"[\s\-]+", "_", str(emotion or "").strip().lower()).strip("_")
    if norm in EMOTION_PROFILES:
        return norm
    if norm in EMOTION_SYNONYM_MAP:
        return EMOTION_SYNONYM_MAP[norm]
    return "rising_tension"


_LENS_APERTURE_BY_FEEL: dict[str, str] = {
    "24mm_wide": (
        "24mm wide-angle 35mm cinema prime at T2.8, deep architectural spatial clarity, gentle highlight roll-off, "
        "organic 35mm celluloid texture with zero glossy plastic AI sheen"
    ),
    "35mm_story": (
        "35mm cinema prime at T2.0, authentic multi-plane spatial perspective with genuine 3D depth separation, "
        "organic 35mm celluloid skin texture with zero glossy plastic AI sheen"
    ),
    "50mm_natural": (
        "50mm cinema prime wide open at T1.8, balanced natural perspective and creamy optical bokeh falloff, "
        "organic 35mm celluloid skin texture with zero glossy plastic AI sheen"
    ),
    "85mm_portrait": (
        "85mm prestige portrait prime at T1.4, razor-thin plane of focus melting background into rich circular bokeh, "
        "fine organic 35mm film micro-contrast"
    ),
    "105mm_telephoto": (
        "105mm macro/telephoto 35mm cinema prime at T2.0, tactile razor-thin focal plane with creamy background compression, "
        "fine organic 35mm film micro-contrast"
    ),
}


def build_visual_magnetism_spec(
    emotion: str,
    shot_size: str,
    *,
    crowd_state: str = "unspecified",
    is_interior: bool = True,
    has_dialogue: bool = False,
    lens_feel: str | None = None,
    has_visible_faces: bool = True,
) -> dict[str, str]:
    """Wave 5.5 + P5 — Build crowd-safe, interior-safe, insert-safe 3-layer visual magnetism directives with zero lens contradictions."""
    emo = resolve_emotion_profile_key(emotion)
    sz = str(shot_size or "medium_close_up").strip().lower()
    cs = str(crowd_state or "unspecified").strip().lower()

    if sz == "insert" or (not has_visible_faces and sz in {"close_up", "extreme_close_up"}):
        base = dict(VISUAL_MAGNETISM_PRESETS["tactile_object_insert"])
    elif sz in {"close_up", "extreme_close_up"}:
        base = dict(VISUAL_MAGNETISM_PRESETS["intimate_macro_tension"])
    elif sz in {"extreme_wide", "wide", "full_shot", "medium_wide", "two_shot", "three_shot"}:
        base = dict(VISUAL_MAGNETISM_PRESETS["architectural_power"])
    elif emo in {"authority", "power_shift", "emotional_resolution", "defeat"}:
        base = dict(VISUAL_MAGNETISM_PRESETS["architectural_power"])
    else:
        base = dict(VISUAL_MAGNETISM_PRESETS["prestige_shadow_depth"])

    # P5 Fix: harmonize `lens_aperture_feel` strictly with the shot's actual resolved focal length
    # so Section 8 NEVER contradicts `shot.lens.focal_length_feel` (e.g. 24mm_wide + 85mm portrait!).
    eff_lens = str(lens_feel or (SHOT_SIZE_OPTICS_MAP.get(sz) or {}).get("lens_feel") or "50mm_natural").strip()
    if eff_lens in _LENS_APERTURE_BY_FEEL:
        base["lens_aperture_feel"] = _LENS_APERTURE_BY_FEEL[eff_lens]

    # Strip human portrait anatomy cues whenever no human faces are on screen (object inserts / empty vistas)
    if not has_visible_faces or sz == "insert":
        base["lighting_contrast_ratio"] = (
            base["lighting_contrast_ratio"]
            .replace("sculpted negative fill on the shadow cheek", "sculpted negative fill along the shadow plane")
            .replace("separating hair and shoulders", "separating foreground silhouettes")
            .replace("the subject's silhouette", "architectural lines")
        )
        base["atmospheric_micro_motion"] = (
            base["atmospheric_micro_motion"]
            .replace("dancing in eye catchlights and polished surfaces", "catching across polished glass and matte surfaces")
        )
        base["lens_aperture_feel"] = (
            base["lens_aperture_feel"]
            .replace("celluloid skin texture", "celluloid surface grain")
            .replace("prestige portrait prime", "macro/telephoto 35mm cinema prime")
        )

    # Tailor living atmosphere cleanly without violating empty-room or interior-dry locks
    if cs == "full_audience":
        base["atmospheric_micro_motion"] += "; subtle soft-focus natural posture shifts among distant background diners without stealing focus"
    elif cs == "empty":
        base["foreground_framing"] = base["foreground_framing"].replace("foreground silhouette edge", "foreground architectural or prop silhouette edge")

    if not is_interior:
        if "table edge" in base["foreground_framing"].lower() or "sconce" in base["foreground_framing"].lower():
            base["foreground_framing"] = (
                "3-layer exterior atmospheric perspective: natural streetlamp, brick corner, or railing silhouette "
                "along outer frame edge leading cleanly into crisp outdoor midground and horizon depth"
            )
        if "ceiling/sconce" in base["lighting_contrast_ratio"].lower():
            base["lighting_contrast_ratio"] = (
                "4:1 natural outdoor atmospheric contrast with motivated sky or streetlamp key light "
                "and crisp backlight rim separation against deep shadow"
            )
        base["atmospheric_micro_motion"] += "; gentle natural outdoor breeze stirring fabric edges and distant practical street bokeh"

    if has_dialogue and has_visible_faces:
        base["lens_aperture_feel"] += "; crisp unwavering facial focus lock on active speaker"

    return base


def suggest_hero_visual_hooks(
    scene_id: str,
    story_beat: str,
    emotion: str = "rising_tension",
    *,
    is_exterior: bool = False,
    scene_context: str = "",
) -> list[dict[str, Any]]:
    """Wave 5.5 + Upgrade — Generate 3 cinema-grade Hero Visual Shot blueprints per scene so every scene has eye-candy."""
    emo = resolve_emotion_profile_key(emotion)
    ctx_low = f"{story_beat} {scene_context}".lower()
    ext_flag = bool(is_exterior or re.search(r"\b(ext\.|exterior|street|skyline|aerial|road|highway|estate|rooftop)\b", ctx_low))
    door_flag = bool(re.search(r"\b(door|doorway|arch|archway|window|threshold|hallway|corridor)\b", ctx_low))
    time_flag = bool(re.search(r"\b(time[\s-]?lapse|hours?\s+pass|dawn|dusk|sunset|sunrise|nightfall)\b", ctx_low))

    if ext_flag and time_flag:
        hook2_move = "locked_timelapse"
        hook2_size = "wide"
        hook2_level = "eye_level"
        hook2_desc = (
            f"[{story_beat}] Locked-off wide exterior time-lapse compressing drifting clouds, shifting shadows, "
            "and dusk practicals across the architectural facade to mark narrative passage of time."
        )
    elif ext_flag:
        hook2_move = "drone_pull_back" if emo in {"emotional_resolution", "defeat"} else "drone_push_in"
        hook2_size = "wide"
        hook2_level = "slightly_high"
        hook2_desc = (
            f"[{story_beat}] Controlled exterior aerial {'pull-back unveiling surrounding geography' if hook2_move == 'drone_pull_back' else 'push-in gliding smoothly toward the destination landmark'} "
            "with level horizon and crisp architectural scale."
        )
    elif door_flag:
        hook2_move = "through_opening_push"
        hook2_size = "medium_wide"
        hook2_level = "eye_level"
        hook2_desc = (
            f"[{story_beat}] Smooth centered dolly push straight through an open doorway or archway "
            "into the softly lit interior room beyond, drawing the audience across the threshold."
        )
    elif emo in {"panic", "shock"}:
        hook2_move = "body_mounted_snorricam" if emo == "panic" else "pov_walking"
        hook2_size = "medium_close_up" if hook2_move == "body_mounted_snorricam" else "medium_wide"
        hook2_level = "eye_level"
        hook2_desc = (
            f"[{story_beat}] {'Chest-mounted Snorricam locking the actor center-frame while background corridors surge behind them' if hook2_move == 'body_mounted_snorricam' else 'First-person eye-level walking POV advancing swiftly down the corridor'} "
            "for raw silent psychological immersion."
        )
    else:
        hook2_move = "low_angle_tracking" if emo in {"power_shift", "authority", "determination"} else "foreground_reveal"
        hook2_size = "medium_wide"
        hook2_level = "slightly_low" if emo in {"power_shift", "authority", "determination"} else "slightly_high"
        hook2_desc = (
            f"[{story_beat}] Glide laterally past a dark foreground architectural column or chandelier bokeh "
            "to reveal the character inside a deeply lit three-plane room."
        )

    hook3_move = "micro_slider_right" if emo in {"suspicion", "rising_tension", "discovery_betrayal", "emotional_resolution", "power_shift"} else "reveal_from_blur"
    hook3_desc = (
        f"[{story_beat}] Tactile 85mm T1.4 tabletop micro-slider ECU insert gliding 15cm laterally across a physical tell — "
        "knuckles tightening on linen, wine catching amber specular light, or a folded document before the verbal blow lands."
        if hook3_move == "micro_slider_right"
        else f"[{story_beat}] Locked 85mm T1.4 ECU revealing a fragile tactile detail smoothly from luminous out-of-focus bokeh into razor sharpness."
    )

    return [
        {
            "hook_id": f"{scene_id}_HERO_RACK_FOCUS",
            "scene_id": scene_id,
            "kind": "foreground_prop_to_eyes_rack_focus",
            "shot_size": "close_up",
            "camera_level": "eye_level",
            "movement_id": "rack_focus",
            "duration_sec": 3.0,
            "description": (
                f"[{story_beat}] Start razor-sharp on a symbolic foreground prop (crystal glass, watch, folded letter) "
                "with character blurred in deep background, then smoothly rack focus to the character's eyes as tension shifts."
            ),
        },
        {
            "hook_id": f"{scene_id}_HERO_POWER_TRACK",
            "scene_id": scene_id,
            "kind": "dirty_frame_power_tracking",
            "shot_size": hook2_size,
            "camera_level": hook2_level,
            "movement_id": hook2_move,
            "duration_sec": 3.5,
            "description": hook2_desc,
        },
        {
            "hook_id": f"{scene_id}_HERO_ECU_INSERT",
            "scene_id": scene_id,
            "kind": "tactile_macro_insert",
            "shot_size": "extreme_close_up",
            "camera_level": "eye_level",
            "movement_id": hook3_move,
            "duration_sec": 2.4,
            "description": hook3_desc,
        },
    ]


def get_emotion_visual_palette(emotion: str) -> dict[str, Any]:
    """Return concrete HEX color palette and physical visual_cause for an emotion key (resolving synonyms)."""
    key = resolve_emotion_profile_key(emotion)
    profile = EMOTION_PROFILES[key]
    return {
        "emotion": key,
        "color_palette_hex": list(profile["color_palette_hex"]),
        "visual_cause": str(profile["visual_cause"]),
        "lens_feel": str(profile["lens_feel"]),
        "dof": str(profile["dof"]),
    }


@dataclass
class VisualIntensityBudget:
    """Phase 3 + P5 restraint governor preventing flashy camera & forward push/zoom spam."""

    max_aggressive_per_scene: int = 1
    max_aggressive_per_film: int = 2
    min_shots_between_aggressive: int = 4
    max_consecutive_identical_moves: int = 2
    max_moderate_ratio: float = 0.52
    # P5 Forward Z-Axis / Push-Zoom Governor (<= 20% overall, 0 back-to-back, cooldown >= 2 non-push shots)
    max_push_zoom_ratio: float = 0.20
    min_shots_between_push_zoom: int = 2
    planned_total_shots: int | None = None

    aggressive_used_film: int = 0
    aggressive_by_scene: dict[str, int] = field(default_factory=dict)
    shots_since_aggressive: int = 999
    recent_movements: list[str] = field(default_factory=list)
    moderate_count: int = 0
    total_shots: int = 0
    push_zoom_used: int = 0
    push_zoom_by_scene: dict[str, int] = field(default_factory=dict)
    shots_since_push_zoom: int = 999
    scene_planned_shots: dict[str, int] = field(default_factory=dict)
    scene_shot_counts: dict[str, int] = field(default_factory=dict)
    budget_interventions: list[dict[str, Any]] = field(default_factory=list)

    def can_use(
        self,
        movement_id: str,
        scene_id: str,
        *,
        emotion_intensity: float,
        is_explicit_context: bool = False,
    ) -> tuple[bool, str]:
        spec = get_movement(movement_id)

        # `locked_off_static` is ALWAYS unconditionally legal (non-deadlock guarantee!)
        if movement_id == "locked_off_static":
            return True, "allowed"

        # Prevent repeating the exact same non-static camera move more than max_consecutive_identical_moves
        if (
            len(self.recent_movements) >= self.max_consecutive_identical_moves
            and all(m == movement_id for m in self.recent_movements[-self.max_consecutive_identical_moves :])
        ):
            return False, f"consecutive_repeat_limit ({self.max_consecutive_identical_moves}x {movement_id})"

        # P5 Forward Z-Axis / Push-Zoom Governor (excludes dolly_out / slow_pull_back / slow_zoom_out)
        if is_forward_push_zoom(movement_id):
            if self.shots_since_push_zoom < self.min_shots_between_push_zoom:
                return (
                    False,
                    f"push_zoom_cooldown ({self.shots_since_push_zoom}/{self.min_shots_between_push_zoom} non-push shots)",
                )
            sc_idx = self.scene_shot_counts.get(scene_id, 0)
            sc_planned = self.scene_planned_shots.get(scene_id)
            if self.planned_total_shots is not None:
                n = int(self.planned_total_shots)
                if n >= 5:
                    max_push = int(math.floor(n * self.max_push_zoom_ratio + 1e-9))
                    if self.push_zoom_used >= max_push:
                        return (
                            False,
                            f"film_push_zoom_cap ({self.push_zoom_used}/{max_push}, limit<={self.max_push_zoom_ratio:.0%})",
                        )
                    if sc_idx == 0 and not is_explicit_context:
                        return False, "push_zoom_disallowed_on_scene_opening_shot_0"
                elif 2 <= n <= 4:
                    if sc_idx == 0:
                        return False, "small_scene_push_zoom_disallowed_at_shot_0"
                    if self.push_zoom_used >= 1:
                        return False, "small_scene_push_zoom_cap (1)"
                    if emotion_intensity < 0.70 and not is_explicit_context:
                        return (
                            False,
                            f"small_scene_routine_beat_no_push_zoom (intensity={emotion_intensity:.2f}<0.70)",
                        )
            else:
                if self.total_shots >= 4:
                    projected_pz = (self.push_zoom_used + 1) / (self.total_shots + 1)
                    if projected_pz > self.max_push_zoom_ratio + 1e-9:
                        return (
                            False,
                            f"push_zoom_ratio {projected_pz:.2f} > {self.max_push_zoom_ratio:.2f}",
                        )
            if sc_planned is not None and 2 <= sc_planned <= 4:
                if sc_idx == 0 and not is_explicit_context:
                    return False, f"small_scene_push_zoom_disallowed_at_shot_0 ({scene_id})"
                if self.push_zoom_by_scene.get(scene_id, 0) >= 1:
                    return False, f"small_scene_push_zoom_cap_reached ({scene_id})"

        if spec.motion_intensity == "aggressive":
            min_agg_intensity = 0.50 if (spec.execution_domain == "EDIT_TRANSITION" and spec.prefer_in_editing) else 0.78
            if emotion_intensity < min_agg_intensity:
                return False, f"emotion_intensity {emotion_intensity:.2f} below aggressive threshold {min_agg_intensity:.2f}"
            if self.aggressive_used_film >= self.max_aggressive_per_film:
                return False, f"film_aggressive_cap ({self.max_aggressive_per_film}) reached"
            if self.aggressive_by_scene.get(scene_id, 0) >= self.max_aggressive_per_scene:
                return False, f"scene_aggressive_cap ({self.max_aggressive_per_scene}) reached in {scene_id}"
            if self.shots_since_aggressive < self.min_shots_between_aggressive:
                return False, f"aggressive_cooldown ({self.shots_since_aggressive}/{self.min_shots_between_aggressive} shots)"

        if spec.motion_intensity == "moderate" and self.total_shots >= 4:
            projected_ratio = (self.moderate_count + 1) / (self.total_shots + 1)
            if projected_ratio > self.max_moderate_ratio:
                return False, f"moderate_motion_ratio {projected_ratio:.2f} > {self.max_moderate_ratio:.2f}"

        return True, "allowed"

    def record(self, shot_id: str, movement_id: str, scene_id: str, *, rejected_candidate: str | None = None, reason: str = "") -> None:
        spec = get_movement(movement_id)
        self.total_shots += 1
        self.scene_shot_counts[scene_id] = self.scene_shot_counts.get(scene_id, 0) + 1
        self.recent_movements.append(movement_id)
        if is_forward_push_zoom(movement_id):
            self.push_zoom_used += 1
            self.push_zoom_by_scene[scene_id] = self.push_zoom_by_scene.get(scene_id, 0) + 1
            self.shots_since_push_zoom = 0
        else:
            self.shots_since_push_zoom += 1
        if spec.motion_intensity == "aggressive":
            self.aggressive_used_film += 1
            self.aggressive_by_scene[scene_id] = self.aggressive_by_scene.get(scene_id, 0) + 1
            self.shots_since_aggressive = 0
        else:
            self.shots_since_aggressive += 1
            if spec.motion_intensity == "moderate":
                self.moderate_count += 1
        if rejected_candidate:
            self.budget_interventions.append(
                {
                    "shot_id": shot_id,
                    "scene_id": scene_id,
                    "rejected_movement_id": rejected_candidate,
                    "selected_movement_id": movement_id,
                    "reason": reason,
                }
            )

    def summary(self) -> dict[str, Any]:
        pz_ratio = round(self.push_zoom_used / self.total_shots, 4) if self.total_shots > 0 else 0.0
        return {
            "max_aggressive_per_scene": self.max_aggressive_per_scene,
            "max_aggressive_per_film": self.max_aggressive_per_film,
            "min_shots_between_aggressive": self.min_shots_between_aggressive,
            "aggressive_used_film": self.aggressive_used_film,
            "aggressive_by_scene": dict(self.aggressive_by_scene),
            "moderate_count": self.moderate_count,
            "total_shots": self.total_shots,
            "push_zoom_used": self.push_zoom_used,
            "push_zoom_ratio": pz_ratio,
            "max_push_zoom_ratio": self.max_push_zoom_ratio,
            "min_shots_between_push_zoom": self.min_shots_between_push_zoom,
            "push_zoom_by_scene": dict(self.push_zoom_by_scene),
            "intervention_count": len(self.budget_interventions),
            "interventions": list(self.budget_interventions),
        }


class CinematographyDirector:
    """Auto / Manual / Hybrid Cinematography Director with speaker, provider, and continuity enforcement."""

    def __init__(
        self,
        *,
        provider: str = "muse_video_default",
        cinematography_style: str = "prestige_drama",
        budget: VisualIntensityBudget | None = None,
        allow_experimental: bool = False,
        forbid_blur_on_locked_t0: bool = False,
        prefer_static_dialogue: bool = False,
    ) -> None:
        self.provider = provider
        norm_style = re.sub(r"[\s\-]+", "_", str(cinematography_style or "prestige_drama").strip().lower()).strip("_")
        self.cinematography_style = norm_style if norm_style in CINEMATOGRAPHY_STYLE_PROFILES else "prestige_drama"
        if budget is not None:
            self.budget = budget
        else:
            b_cfg = CINEMATOGRAPHY_STYLE_PROFILES[self.cinematography_style]["budget"]
            self.budget = VisualIntensityBudget(
                max_aggressive_per_scene=int(b_cfg["max_aggressive_per_scene"]),
                max_aggressive_per_film=int(b_cfg["max_aggressive_per_film"]),
                min_shots_between_aggressive=int(b_cfg["min_shots_between_aggressive"]),
                max_consecutive_identical_moves=int(b_cfg["max_consecutive_identical_moves"]),
                max_moderate_ratio=float(b_cfg["max_moderate_ratio"]),
                max_push_zoom_ratio=float(b_cfg.get("max_push_zoom_ratio", 0.20)),
                min_shots_between_push_zoom=int(b_cfg.get("min_shots_between_push_zoom", 2)),
            )
        self.allow_experimental = allow_experimental
        self.forbid_blur_on_locked_t0 = bool(forbid_blur_on_locked_t0)
        self.prefer_static_dialogue = bool(prefer_static_dialogue)
        self.continuity_engine = SpatialContinuityEngine()

    @staticmethod
    def _detect_transition_candidates(transition_out: str, ctx_blob: str) -> list[str]:
        """Route explicit scene-exit/scene-entry transition cues cleanly to Category G movements."""
        tr = re.sub(r"[\s\-]+", "_", str(transition_out or "").strip().lower()).strip("_")
        cands: list[str] = []
        if tr in {"whip_pan", "whip_pan_transition", "whip", "swish_pan"} or re.search(
            r"\b(whip[\s-]?pan\s+transition|swish\s+pan|whip\s+transition|whip\s+out)\b", ctx_blob
        ):
            cands.append("whip_pan_transition")
        if tr in {"object_wipe", "wipe", "pillar_wipe"} or re.search(
            r"\b(object\s+wipe|pillar\s+wipe|wipe\s+transition|pass[\s-]?by\s+wipe)\b", ctx_blob
        ):
            cands.append("object_wipe")
        if tr in {"foreground_occlusion", "foreground_occlusion_transition", "occlusion"} or re.search(
            r"\b(foreground\s+occlusion|occlusion\s+transition|curtain\s+wipe|door\s+wipe)\b", ctx_blob
        ):
            cands.append("foreground_occlusion_transition")
        if tr in {"match_movement", "match_movement_transition", "match_move"} or re.search(
            r"\b(match[\s-]?movement\s+transition|match[\s-]?move\s+transition)\b", ctx_blob
        ):
            cands.append("match_movement_transition")
        if tr in {"motion_matched_cut", "match_cut"} or re.search(
            r"\b(motion[\s-]?matched\s+cut|match[\s-]?cut)\b", ctx_blob
        ):
            cands.append("motion_matched_cut")
        if tr in {"push_in_to_close_up", "push_transition"} or re.search(
            r"\b(push[\s-]?in\s+to\s+close[\s-]?up|push[\s-]?in\s+transition|bridge\s+push)\b", ctx_blob
        ):
            cands.append("push_in_to_close_up")
        if tr in {"pull_back_reveal", "pull_back_transition"} or re.search(
            r"\b(pull[\s-]?back\s+reveal|pull[\s-]?out\s+transition|scene[\s-]?exit\s+reveal)\b", ctx_blob
        ):
            cands.append("pull_back_reveal")
        return list(dict.fromkeys(cands))

    def _build_auto_candidates(
        self,
        *,
        profile_key: str,
        profile: dict[str, Any],
        has_dialogue: bool,
        multi_face_visible: bool,
        visible: list[str],
        story_beat: str,
        scene_context: str,
        acting_direction: str,
        transition_out: str,
        previous_end_framing: str,
        emotion_intensity: float,
        mobile_staging: bool = False,
        katz_mode: str = "",
    ) -> list[str]:
        """Build style-aware, scene-context-aware camera candidates covering all 7 categories A–G.

        P5 Anti-Zoom rebalancing:
        - Dialogue & multi-character beats lead with static-first, Dirty OTS tracking, rack_focus,
          micro_slider, dolly_out, and slow_pan (never defaulting to slow_push_in at #0).
        - Mobile Staging (`mobile_staging=True`) prioritizes `locked_off_static` so actor depth
          movement carries energy instead of camera push-in.
        """
        style_key = self.cinematography_style
        style_profile = CINEMATOGRAPHY_STYLE_PROFILES.get(style_key, CINEMATOGRAPHY_STYLE_PROFILES["prestige_drama"])
        ctx_blob = f"{story_beat} {scene_context} {acting_direction}".lower()

        # 0. Explicit Mobile Staging (actor moves in frame depth -> tripod locked off!)
        if mobile_staging:
            return ["locked_off_static", "over_the_shoulder_tracking", "rack_focus", "micro_slider_right", "dolly_out", "slow_pan"]

        # 1. Multi-face spoken dialogue (Dirty OTS / Depth-Staged 2-3 Shot): strict lip-sync-safe static-first
        # Rotate away from locked_off_static cleanly using provider-reliable, lipsync_risk="low", subtle non-push moves
        # so multi-char dialogue stays ~35-45% static instead of collapsing to 100% locked_off_static!
        if has_dialogue and multi_face_visible:
            low_risk_subtle = [
                "rack_focus",
                "micro_slider_right",
                "dolly_out",
                "slow_pan",
                "micro_slider_left",
                "slow_floating_camera",
            ]
            recent = self.budget.recent_movements
            recent_total = len(recent)
            static_so_far = sum(1 for m in recent if m == "locked_off_static")
            static_ratio_so_far = (static_so_far / recent_total) if recent_total > 0 else 0.0
            two_static_streak = (
                recent_total >= 2
                and recent[-1] == "locked_off_static"
                and recent[-2] == "locked_off_static"
            )
            should_rotate_off_static = bool(
                two_static_streak
                or (recent_total >= 1 and recent[-1] == "locked_off_static" and static_ratio_so_far >= 0.42)
                or (recent_total >= 2 and static_ratio_so_far > 0.45)
            )
            rot_idx = recent_total % len(low_risk_subtle)
            rotated_subtle = low_risk_subtle[rot_idx:] + low_risk_subtle[:rot_idx]
            if should_rotate_off_static:
                base_mf = rotated_subtle + ["locked_off_static", "over_the_shoulder_tracking"]
            elif katz_mode == "dirty_ots":
                base_mf = ["micro_slider_right", "rack_focus", "locked_off_static", "dolly_out", "slow_pan", "micro_slider_left", "over_the_shoulder_tracking"]
            else:
                base_mf = ["locked_off_static"] + rotated_subtle + ["over_the_shoulder_tracking"]
            if recent and recent[-1] == base_mf[0] and len(base_mf) >= 2:
                if base_mf[0] != "locked_off_static":
                    base_mf = base_mf[1:] + [base_mf[0]]
            return base_mf

        # 2. Single-speaker spoken dialogue (or Katz Indirection offscreen dialogue): lip-sync-safe static-first variety
        if has_dialogue:
            style_dlg_emo = list((style_profile.get("dialogue_by_emotion") or {}).get(profile_key, ()))
            style_dlg = list(style_profile.get("dialogue_movements") or ())
            emo_safe = [
                m for m in profile["preferred_movements"]
                if m in CAMERA_MOVEMENT_REGISTRY and get_movement(m).lipsync_risk in {"low", "medium"}
            ]
            dlg_prefixes: list[str] = []
            is_open_or_rev_dlg = bool(
                re.search(
                    r"\b(opening|revelation|confession|first\s+glance|blur|bokeh|waking|emerge|mở\s+đầu|tiết\s+lộ|thú\s+nhận)\b",
                    ctx_blob,
                )
            )
            if is_open_or_rev_dlg or (not previous_end_framing and profile_key in {"discovery_betrayal", "emotional_vulnerability"}):
                dlg_prefixes.append("reveal_from_blur")
            if re.search(r"\b(prop|glass|ring|letter|document|tabletop|hands?|chiếc\s+nhẫn|lá\s+thư|ly\s+rượu)\b", ctx_blob):
                dlg_prefixes.extend(["micro_slider_right", "micro_slider_left"])

            if style_key == "prestige_drama":
                base_dlg = dlg_prefixes + emo_safe + style_dlg
            else:
                # Non-default styles lead with their emotion-matched lip-sync-safe dialogue identity
                base_dlg = dlg_prefixes + style_dlg_emo + style_dlg + emo_safe
            # Guarantee every dialogue candidate is lip-sync-safe and static-first on fallback (NEVER push-in fallback!)
            safe_pool = [
                m for m in dict.fromkeys(
                    base_dlg + ["locked_off_static", "over_the_shoulder_tracking", "rack_focus", "micro_slider_right", "dolly_out", "slow_pan"]
                )
                if m in CAMERA_MOVEMENT_REGISTRY and get_movement(m).lipsync_risk in {"low", "medium"}
            ]
            # Avoid back-to-back identical non-static dialogue moves when another fresh safe move is available
            if not dlg_prefixes and self.budget.recent_movements:
                last_m = self.budget.recent_movements[-1]
                if last_m in safe_pool and last_m != "locked_off_static" and len(safe_pool) >= 2:
                    safe_pool = [m for m in safe_pool if m != last_m] + [last_m]
                elif last_m == "locked_off_static" and len(self.budget.recent_movements) >= 2 and self.budget.recent_movements[-2] == "locked_off_static":
                    # After 2 static dialogue beats, gently offer lateral/OTS/rack_focus/dolly_out so dialogue breathes
                    non_st = [m for m in safe_pool if m != "locked_off_static" and not is_forward_push_zoom(m)]
                    if non_st:
                        safe_pool = non_st + ["locked_off_static"]
            return safe_pool

        # 3. Non-dialogue / silent / B-roll / transition shots: unlock full 7-category A–G grammar without push-in spam
        if profile_key in {"power_shift", "authority", "determination"}:
            base_cands = ["low_angle_tracking", "arc_shot", "parallax_movement", "pedestal_up", "boom_up", "micro_slider_right", "locked_off_static"]
        elif profile_key in {"humiliation", "defeat", "panic"}:
            base_cands = ["high_angle_tracking", "dolly_out", "body_mounted_snorricam", "pov_walking", "subtle_handheld", "pedestal_down", "locked_off_static"]
        elif profile_key in {"suspicion", "rising_tension"}:
            base_cands = ["foreground_reveal", "parallax_movement", "micro_slider_right", "rack_focus", "depth_reveal", "slow_pan", "locked_off_static"]
        elif profile_key in {"discovery_betrayal", "emotional_vulnerability"}:
            base_cands = ["rack_focus", "reveal_from_blur", "micro_slider_left", "parallax_movement", "slow_floating_camera", "dolly_out", "locked_off_static"]
        elif profile_key == "emotional_resolution":
            base_cands = ["dolly_out", "drone_pull_back", "locked_timelapse", "depth_reveal", "jib_reveal", "slow_pull_back", "slow_floating_camera", "slow_zoom_out"]
        elif profile_key == "shock":
            base_cands = ["crash_zoom", "dolly_zoom", "rack_focus", "subtle_handheld", "locked_off_static"]
        else:
            base_cands = list(profile["preferred_movements"])

        # Apply distinct emotion-aware style boosts on silent shots (keeping shock high-impact priority intact)
        style_emo_boosts = list((style_profile.get("silent_by_emotion") or {}).get(profile_key, ()))
        style_boosts = list(style_profile.get("silent_style_boosts") or ())
        if style_key != "prestige_drama":
            if profile_key == "shock" and emotion_intensity >= 0.78:
                candidates = list(dict.fromkeys(["crash_zoom", "dolly_zoom"] + style_emo_boosts + style_boosts + base_cands))
            else:
                candidates = list(dict.fromkeys(style_emo_boosts + style_boosts + base_cands))
        else:
            candidates = list(dict.fromkeys(base_cands + style_boosts))

        # Scene-context triggers (explicit visual/spatial cues take highest priority across all 4 styles)
        ctx_prefixes: list[str] = []

        # G: Scene-exit / scene-entry transitions
        trans_cands = self._detect_transition_candidates(transition_out, ctx_blob)
        if trans_cands:
            ctx_prefixes.extend(trans_cands)

        # F/B: Optical blur & focus reveals
        is_blur_ctx = bool(re.search(r"\b(out\s+of\s+focus|from\s+blur|bokeh\s+reveal|waking\s+up|eyes\s+adjust|mờ\s+nhòe)\b", ctx_blob))
        is_rack_ctx = bool(re.search(r"\b(rack\s+focus|focus\s+shifts?|pull\s+focus|foreground\s+to\s+background|chuyển\s+nét)\b", ctx_blob))
        is_opt_zoom_reveal_ctx = bool(re.search(r"\b(zoom\s+out\s+reveal|optical\s+zoom\s+reveal|zoom\s+reveal)\b", ctx_blob))

        # A/E/F: Exterior, time-lapse, fast city/montage, vehicle
        is_ext_ctx = bool(
            re.search(
                r"\b(ext\.|exterior|aerial|skyline|rooftop|estate\s+grounds|coastline|highway|avenue|streetscape|cityscape|mountain|courtyard|plaza|ngoại\s+cảnh|đường\s+phố|thành\s+phố)\b",
                ctx_blob,
            )
        )
        is_fast_montage_ctx = bool(
            re.search(
                r"\b(hyperlapse|fast\s+city|rush(?:ing)?\s+traffic|city\s+montage|montage\s+travel|streaking\s+(?:traffic|headlights)|time\s+rush|traffic\s+montage)\b",
                ctx_blob,
            )
        )
        is_timelapse_ctx = bool(
            re.search(r"\b(time[\s-]?lapse|hours?\s+pass|dawn\s+to\s+dusk|sunset|sunrise|clouds?\s+rac|thời\s+gian\s+trôi)\b", ctx_blob)
        )
        is_vehicle_ctx = bool(
            re.search(r"\b(car|sedan|suv|limousine|vehicle|driving|highway|roadway|convertible|taxi|motorcycle|xe\s+hơi|ô\s+tô)\b", ctx_blob)
        )
        is_flyover_ctx = bool(re.search(r"\b(fly[\s-]?over|soar(?:s|ing)?\s+over|sweeping\s+over|above\s+the\s+(?:city|coast|estate|rooftops?))\b", ctx_blob))

        # A: Threshold / opening
        is_opening_ctx = bool(
            re.search(r"\b(open\s+doorway|open\s+door|archway|open\s+window|parted\s+curtains|through\s+the\s+door|threshold|khung\s+cửa\s+mở)\b", ctx_blob)
        )

        # C/E: Vertical / towering / looking up / looking down / under desk / overhead
        is_under_desk_ctx = bool(
            re.search(
                r"\b(under\s+(?:the\s+)?table|beneath\s+(?:the\s+)?desk|under\s+(?:the\s+)?desk|hidden\s+hand|below\s+(?:the\s+)?table|dưới\s+gầm\s+bàn|bàn\s+tay\s+giấu)\b",
                ctx_blob,
            )
        )
        is_overhead_ctx = bool(
            re.search(r"\b(overhead|bird'?s[\s-]?eye|top[\s-]?down|directly\s+above|từ\s+trên\s+cao\s+nhìn\s+xuống)\b", ctx_blob)
        )
        is_look_down_ctx = bool(
            re.search(
                r"\b(look(?:s|ing)?\s+down|floor\s+below|balcony\s+view|stairwell\s+below|dropped\s+(?:on|to)\s+(?:the\s+)?floor|nhìn\s+xuống)\b",
                ctx_blob,
            )
        )
        is_towering_up_ctx = bool(
            re.search(
                r"\b(towering|skyscraper|high\s+ceiling|cathedral|chandelier\s+above|look(?:s|ing)?\s+up|soaring\s+(?:atrium|columns?|facade|building)|tòa\s+nhà\s+cao|trần\s+nhà|ngước\s+nhìn)\b",
                ctx_blob,
            )
        )
        is_rise_up_ctx = bool(
            re.search(r"\b(rises?\s+from|stands?\s+up|rising\s+from\s+(?:the\s+)?(?:chair|desk|table)|đứng\s+dậy)\b", ctx_blob)
        )

        # D/F/B: Psychological unhinging / vertigo / disorientation / tilt
        is_vertigo_ctx = bool(
            re.search(
                r"\b(vertigo|unhing(?:ed|ing)|disorient(?:ed|ation)|dizziness|spinning\s+mind|tilted\s+world|dutch\s+(?:angle|tilt|roll)|paranoi(?:a|d)|claustrophobi|spiral(?:ing)?\s+panic|choáng\s+váng|hoảng\s+loạn)\b",
                ctx_blob,
            )
        )

        # A/C/D/F: Lateral sweep, corridor walk, orbit/circle, pan/scan, POV, macro
        is_lateral_sweep_ctx = bool(
            re.search(
                r"\b(parallel\s+(?:corridor|to|along)|lineup|along\s+(?:the\s+)?(?:wall|table|banquet|shelves|gallery|row)|lateral\s+sweep|sideways\s+glide|dọc\s+(?:bức\s+tường|bàn\s+dài))\b",
                ctx_blob,
            )
        )
        is_corridor_walk_ctx = bool(
            re.search(r"\b(corridor|hallway|aisle|walks?\s+(?:down|through|along)|pacing|following\s+behind|hành\s+lang|bước\s+đi)\b", ctx_blob)
        )
        is_circle_ctx = bool(
            re.search(r"\b(circl(?:e|es|ing)|around\s+(?:the\s+)?(?:table|couple|subject)|face[\s-]?off|orbit|xoay\s+quanh)\b", ctx_blob)
        )
        is_pan_survey_ctx = bool(
            re.search(r"\b(scans?\s+the\s+room|surveys?\s+the|sweeps?\s+across|glances?\s+across|quét\s+ánh\s+nhìn)\b", ctx_blob)
        )
        is_pov_ctx = bool(re.search(r"\b(pov|first[\s-]?person|through\s+(?:his|her|their)\s+eyes|góc\s+nhìn\s+thứ\s+nhất)\b", ctx_blob))
        is_macro_prop = (
            (not visible and not is_ext_ctx and not is_under_desk_ctx and not is_towering_up_ctx and not is_overhead_ctx and not is_fast_montage_ctx)
            or bool(
                re.search(
                    r"\b(macro|tabletop|insert|signet\s+ring|folded\s+letter|wine\s+glass|envelope|watch|prop\s+close|cận\s+đạo\s+cụ)\b",
                    ctx_blob,
                )
            )
        )

        if is_blur_ctx:
            ctx_prefixes.append("reveal_from_blur")
        if is_rack_ctx:
            ctx_prefixes.extend(["rack_focus", "depth_reveal"])
        if is_opt_zoom_reveal_ctx:
            ctx_prefixes.extend(["optical_zoom_reveal", "slow_zoom_out"])
        if is_fast_montage_ctx:
            ctx_prefixes.extend(["hyperlapse", "drone_fly_over", "vehicle_tracking", "locked_timelapse", "tracking_forward"])
        if is_timelapse_ctx:
            ctx_prefixes.append("locked_timelapse")
        if is_vehicle_ctx and is_ext_ctx:
            ctx_prefixes.extend(["vehicle_tracking", "tracking_sideways", "drone_fly_over", "gimbal_tracking"])
        elif is_ext_ctx and not is_towering_up_ctx:
            if is_flyover_ctx:
                ctx_prefixes.extend(["drone_fly_over", "drone_push_in", "jib_reveal", "crane_up", "boom_up"])
            elif profile_key in {"emotional_resolution", "defeat"}:
                ctx_prefixes.extend(["drone_pull_back", "crane_up", "drone_fly_over", "jib_reveal", "boom_up", "slow_pull_back"])
            else:
                ctx_prefixes.extend(["drone_push_in", "drone_fly_over", "drone_pull_back", "crane_up", "jib_reveal", "boom_up", "tracking_forward"])
        if is_under_desk_ctx:
            ctx_prefixes.extend(["pedestal_down", "boom_down", "tilt_down", "crane_down"])
        if is_overhead_ctx:
            ctx_prefixes.extend(["overhead_descending", "crane_down", "boom_down", "tilt_down"])
        if is_look_down_ctx:
            ctx_prefixes.extend(["tilt_down", "crane_down", "pedestal_down", "boom_down"])
        if is_towering_up_ctx:
            if style_key == "epic_cinematic":
                ctx_prefixes.extend(["crane_up", "boom_up", "jib_reveal", "tilt_up", "pedestal_up"])
            else:
                ctx_prefixes.extend(["tilt_up", "crane_up", "pedestal_up", "tilt_reveal", "boom_up"])
        if is_rise_up_ctx:
            ctx_prefixes.extend(["pedestal_up", "tilt_up", "boom_up", "jib_reveal"])
        if is_opening_ctx:
            ctx_prefixes.extend(["through_opening_push", "dolly_in", "tracking_forward"])
        if is_vertigo_ctx or (style_key == "thriller_tension" and profile_key in {"panic", "shock"}):
            if re.search(r"\b(vertigo|realization|shock|dread)\b", ctx_blob) or profile_key == "shock":
                ctx_prefixes.extend(["dolly_zoom", "dutch_roll", "body_mounted_snorricam", "reverse_dolly_zoom", "subtle_handheld"])
            elif re.search(r"\b(panic|trapped|flee|running|claustrophobi|hoảng\s+loạn)\b", ctx_blob) or profile_key == "panic":
                ctx_prefixes.extend(["body_mounted_snorricam", "dutch_roll", "aggressive_handheld", "dolly_zoom", "subtle_handheld"])
            else:
                ctx_prefixes.extend(["dutch_roll", "body_mounted_snorricam", "dolly_zoom", "parallax_movement", "subtle_handheld"])
        if is_lateral_sweep_ctx:
            if re.search(r"\bleft\b|\btrái\b", ctx_blob):
                ctx_prefixes.extend(["truck_left", "tracking_sideways", "truck_right", "steadicam_follow", "pan_reveal"])
            elif re.search(r"\bright\b|\bphải\b", ctx_blob):
                ctx_prefixes.extend(["truck_right", "tracking_sideways", "truck_left", "steadicam_follow", "pan_reveal"])
            else:
                ctx_prefixes.extend(["tracking_sideways", "truck_right", "truck_left", "steadicam_follow", "pan_reveal"])
        if is_pov_ctx:
            ctx_prefixes.extend(["pov_walking", "tracking_follow", "subtle_handheld"])
        if is_corridor_walk_ctx and not is_opening_ctx:
            if style_key == "intimate_indie":
                ctx_prefixes.extend(["pov_walking", "steadicam_follow", "tracking_follow", "subtle_handheld", "tracking_lead"])
            elif style_key == "epic_cinematic":
                ctx_prefixes.extend(["tracking_follow", "tracking_forward", "steadicam_follow", "low_angle_tracking", "gimbal_tracking"])
            else:
                ctx_prefixes.extend(["steadicam_follow", "tracking_follow", "tracking_sideways", "tracking_forward", "gimbal_tracking"])
        if is_circle_ctx:
            ctx_prefixes.extend(["arc_shot", "partial_orbit", "circular_tracking", "rotational_reveal", "parallax_movement"])
        if is_pan_survey_ctx:
            ctx_prefixes.extend(["pan_reveal", "slow_pan", "fast_pan"])
        if is_macro_prop and not is_ext_ctx:
            if re.search(r"\bleft\b|\btrái\b", ctx_blob):
                ctx_prefixes.extend(["micro_slider_left", "micro_slider_right", "reveal_from_blur", "rack_focus"])
            else:
                ctx_prefixes.extend(["micro_slider_right", "micro_slider_left", "reveal_from_blur", "rack_focus"])

        if ctx_prefixes:
            candidates = list(dict.fromkeys(ctx_prefixes + candidates))
        return candidates

    def direct_shot(
        self,
        *,
        shot_id: str,
        scene_id: str,
        story_beat: str,
        emotion: str,
        emotion_intensity: float,
        duration_frames: int,
        active_speaker_id: str | None,
        visible_characters: list[str],
        dialogue_line_ids: list[str] | None = None,
        dialogue_text: str = "",
        scene_context: str = "",
        acting_direction: str = "",
        axis_side: str = "left_of_axis",
        eyeline_direction: str = "camera_right",
        screen_direction: str = "stationary",
        lighting_direction: str = "key_left_soft_warm",
        background_landmark: str = "",
        costume_state: dict[str, str] | None = None,
        prop_state: list[str] | None = None,
        previous_end_framing: str = "",
        manual_override: dict[str, Any] | None = None,
        transition_in: str = "cut",
        transition_out: str = "cut",
        sound_bridge: str = "none",
        katz_staging: dict[str, Any] | None = None,
        shot_size_hint: str | None = None,
        mobile_staging: bool | None = None,
        staging_pattern: str = "",
        staging_position: int | None = None,
        indirection_mode: str = "",
        withheld_eyeline: bool = False,
        frame_third: str = "",
        look_room_side: str = "",
        crossing_method: str = "",
        world_lighting_key: str = "",
        target_listener_id: str = "",
        editorial_transition_meta: dict[str, Any] | None = None,
    ) -> CinematicShotSpec:
        """Select structured camera movement, lens, speaker framing, Katz staging, and continuity for one shot."""
        profile_key = resolve_emotion_profile_key(emotion)
        profile = EMOTION_PROFILES[profile_key]
        has_dialogue = bool(active_speaker_id and dialogue_text.strip())
        visible = list(visible_characters)
        silent = [c for c in visible if c != active_speaker_id]
        is_offscreen_indirection = bool(has_dialogue and active_speaker_id and active_speaker_id not in visible)
        multi_face_visible = len(visible) > 1 and not is_offscreen_indirection

        ks: dict[str, Any] = dict(katz_staging or {})
        eff_pattern = str(staging_pattern or ks.get("staging_pattern") or "").strip().upper()
        raw_pos = staging_position if staging_position is not None else ks.get("staging_position")
        eff_position = int(raw_pos) if raw_pos is not None and str(raw_pos).strip() != "" else None
        eff_mobile = bool(mobile_staging) if mobile_staging is not None else bool(ks.get("mobile_staging", False))
        eff_indirection = str(
            indirection_mode
            or ks.get("indirection_mode")
            or ("offscreen_speaker_on_listener" if is_offscreen_indirection else "")
        ).strip()
        eff_withheld = bool(withheld_eyeline or ks.get("withheld_eyeline") or is_withheld_eyeline_position(eff_position))
        eff_third = str(frame_third or ks.get("frame_third") or "").strip()
        eff_look_room = str(look_room_side or ks.get("look_room_side") or "").strip()
        katz_mode = str(ks.get("mode") or "").strip()

        # Phase 7 + P5: Speaker-aware & Katz multi-character framing safeguard
        shot_size = str(shot_size_hint or ks.get("shot_size") or profile["preferred_shot_size"])
        camera_level = str(profile["camera_level"])
        # Katz Shot-by-Shot Power-Angle Escalation: unlock unmistakable low_angle / high_angle / overhead
        # on high-intensity power, defeat, or explicit top-down beats instead of collapsing to flat eye_level.
        _ctx_lvl_blob = f"{story_beat} {scene_context} {acting_direction}".lower()
        if re.search(r"\b(overhead|bird'?s[\s-]?eye|top[\s-]?down|directly\s+above)\b", _ctx_lvl_blob):
            camera_level = "overhead"
        elif profile_key in {"authority", "power_shift", "determination"} and emotion_intensity >= 0.78 and shot_size in {"wide", "full_shot", "medium", "medium_wide", "two_shot"}:
            camera_level = "low_angle"
        elif profile_key in {"humiliation", "defeat", "panic"} and emotion_intensity >= 0.72 and shot_size in {"wide", "extreme_wide", "full_shot", "medium_wide", "two_shot"}:
            camera_level = "high_angle"
        elif profile_key in {"confrontation", "discovery_betrayal"} and camera_level == "eye_level" and emotion_intensity >= 0.75:
            camera_level = "slightly_low" if profile_key == "confrontation" else "slightly_high"
        if shot_size in SHOT_SIZE_OPTICS_MAP and shot_size != profile["preferred_shot_size"]:
            lens_feel = SHOT_SIZE_OPTICS_MAP[shot_size]["lens_feel"]
            dof = SHOT_SIZE_OPTICS_MAP[shot_size]["dof"]
        else:
            lens_feel = str(profile["lens_feel"])
            dof = str(profile["dof"])
        rationale = str(profile["rationale"])
        director_mode = "auto"
        camera_locked = False
        manual_movement_explicit = bool(manual_override and manual_override.get("movement_id"))
        manual_shot_size_explicit = bool(manual_override and manual_override.get("shot_size"))
        manual_lens_explicit = False

        if manual_movement_explicit:
            requested_mid = str(manual_override["movement_id"])
            director_mode = "manual"
            camera_locked = bool(manual_override.get("camera_locked", False))
            rejected_cand = None
            budget_reason = ""
        else:
            # Auto Director candidate selection respecting style, Katz staging, scene context, provider, and VisualIntensityBudget
            if has_dialogue and multi_face_visible:
                if shot_size not in {"over_the_shoulder", "two_shot", "three_shot", "full_shot", "medium_wide"}:
                    shot_size = "over_the_shoulder"
                    # Recompute optics immediately on auto-OTS so it never inherits telephoto 85mm from close_up
                    if shot_size in SHOT_SIZE_OPTICS_MAP:
                        lens_feel = SHOT_SIZE_OPTICS_MAP[shot_size]["lens_feel"]
                        dof = SHOT_SIZE_OPTICS_MAP[shot_size]["dof"]
                if shot_size == "over_the_shoulder":
                    ks.setdefault("over_the_shoulder_occluded", True)
                    rationale += " Dirty over-the-shoulder framing protects FM-18 lip-sync while keeping both characters in frame."
                else:
                    ks.setdefault("katz_depth_staged", True)
                    ks.setdefault("over_the_shoulder_occluded", True)
                    rationale += " Katz depth-staged multi-character framing keeps silent co-present characters 3/4-back/lips-sealed."

            candidates = self._build_auto_candidates(
                profile_key=profile_key,
                profile=profile,
                has_dialogue=has_dialogue,
                multi_face_visible=multi_face_visible,
                visible=visible,
                story_beat=story_beat,
                scene_context=scene_context,
                acting_direction=acting_direction,
                transition_out=transition_out,
                previous_end_framing=previous_end_framing,
                emotion_intensity=emotion_intensity,
                mobile_staging=eff_mobile,
                katz_mode=katz_mode,
            )

            ctx_blob_low = f"{story_beat} {scene_context} {acting_direction}".lower()
            is_explicit_push_ctx = bool(
                transition_out in {"push_in_to_close_up", "push_transition"}
                or re.search(r"\b(open\s+doorway|archway|threshold|through\s+the\s+door|vertigo|crash\s+zoom|dolly\s+zoom)\b", ctx_blob_low)
            )
            is_explicit_blur_ctx = bool(
                re.search(r"\b(comes?\s+into\s+focus|out[\s-]of[\s-]focus\s+to\s+sharp|blur[\s-]to[\s-]sharp|reveal\s+from\s+blur|rõ\s+dần\s+từ\s+mờ)\b", ctx_blob_low)
            )

            prov_profile = get_provider_profile(self.provider)
            requested_mid = ""
            rejected_cand = None
            budget_reason = ""

            # Pass 1: select first candidate directly supported by provider, fitting duration_frames, AND allowed by VisualIntensityBudget
            for cand in candidates:
                if cand not in CAMERA_MOVEMENT_REGISTRY:
                    continue
                if self.forbid_blur_on_locked_t0 and cand == "reveal_from_blur" and (has_dialogue or bool(visible)):
                    continue
                if self.prefer_static_dialogue and has_dialogue and cand in {"slow_floating_camera", "reveal_from_blur"}:
                    continue
                cand_spec = get_movement(cand)
                is_explicit_trans = bool(transition_out and transition_out != "cut" and cand == transition_out)
                if not is_explicit_trans and (
                    duration_frames < cand_spec.min_duration_frames or duration_frames > cand_spec.max_duration_frames
                ):
                    continue
                rel = prov_profile.classify_movement(cand_spec)
                if rel == "UNSUPPORTED" or (rel == "EXPERIMENTAL" and not self.allow_experimental):
                    continue
                ok, why = self.budget.can_use(
                    cand,
                    scene_id,
                    emotion_intensity=emotion_intensity,
                    is_explicit_context=is_explicit_push_ctx,
                )
                if ok:
                    requested_mid = cand
                    break
                if rejected_cand is None:
                    rejected_cand = cand
                    budget_reason = why

            # Pass 2: fallback to any budget-allowed candidate (provider resolver will safely downgrade with traceability)
            if not requested_mid:
                for cand in candidates:
                    if cand not in CAMERA_MOVEMENT_REGISTRY:
                        continue
                    if self.forbid_blur_on_locked_t0 and cand == "reveal_from_blur" and (has_dialogue or bool(visible)):
                        continue
                    if self.prefer_static_dialogue and has_dialogue and cand in {"slow_floating_camera", "reveal_from_blur"}:
                        continue
                    ok, why = self.budget.can_use(
                        cand,
                        scene_id,
                        emotion_intensity=emotion_intensity,
                        is_explicit_context=is_explicit_push_ctx,
                    )
                    if ok:
                        requested_mid = cand
                        break
                    if rejected_cand is None:
                        rejected_cand = cand
                        budget_reason = why

            if not requested_mid:
                requested_mid = "locked_off_static"

        # Wave 6A — Apply manual_override framing/level/rationale and auto-couple lens_feel/dof to shot_size
        if manual_override:
            if not manual_override.get("movement_id") and manual_override.get("camera_locked") is not None:
                camera_locked = bool(manual_override["camera_locked"])
            if manual_override.get("shot_size"):
                shot_size = str(manual_override["shot_size"]).strip().lower()
                optics = SHOT_SIZE_OPTICS_MAP.get(shot_size)
                if optics:
                    lens_feel = optics["lens_feel"]
                    dof = optics["dof"]
            lens_ov = manual_override.get("lens") if isinstance(manual_override.get("lens"), dict) else {}
            explicit_lens_feel = (
                manual_override.get("lens_feel")
                or manual_override.get("focal_length_feel")
                or lens_ov.get("focal_length_feel")
                or lens_ov.get("lens_feel")
            )
            explicit_dof = (
                manual_override.get("dof")
                or manual_override.get("depth_of_field")
                or lens_ov.get("depth_of_field")
                or lens_ov.get("dof")
            )
            if explicit_lens_feel:
                lens_feel = str(explicit_lens_feel)
                manual_lens_explicit = True
            if explicit_dof:
                dof = str(explicit_dof)
            if manual_override.get("camera_level"):
                camera_level = str(manual_override["camera_level"])
            if manual_override.get("emotional_rationale"):
                rationale = str(manual_override["emotional_rationale"])

        # Phase 9: Provider capability resolution (never silently switches provider)
        resolution = resolve_movement_for_provider(
            self.provider,
            requested_mid,
            has_dialogue=has_dialogue,
            multi_face_visible=multi_face_visible,
            allow_experimental=self.allow_experimental,
        )
        final_mid = resolution.resolved_movement_id

        # P5.5 F-C1: Re-check VisualIntensityBudget AFTER provider downgrade on auto-directed shots
        # so provider fallbacks can NEVER bypass the <=20% Push/Zoom cap, cooldown >=2, or shot-0 lock!
        if not manual_movement_explicit:
            ok_post, why_post = self.budget.can_use(
                final_mid,
                scene_id,
                emotion_intensity=emotion_intensity,
                is_explicit_context=is_explicit_push_ctx,
            )
            if not ok_post:
                rejected_cand = rejected_cand or final_mid
                budget_reason = budget_reason or f"post_provider_budget_guard: {why_post}"
                prov_prof_post = get_provider_profile(self.provider)
                replacement = "locked_off_static"
                for alt in ("locked_off_static", "micro_slider_right", "slow_pan", "rack_focus", "dolly_out"):
                    if alt == final_mid or alt not in CAMERA_MOVEMENT_REGISTRY or is_forward_push_zoom(alt):
                        continue
                    alt_spec = get_movement(alt)
                    if has_dialogue and alt_spec.lipsync_risk not in {"low", "medium"}:
                        continue
                    if has_dialogue and multi_face_visible and not prov_prof_post.supports_multi_face_dialogue_motion:
                        if alt_spec.motion_intensity in {"moderate", "aggressive"} or alt_spec.lipsync_risk != "low":
                            continue
                    alt_rel = prov_prof_post.classify_movement(alt_spec)
                    if alt_rel == "UNSUPPORTED" or (alt_rel == "EXPERIMENTAL" and not self.allow_experimental):
                        continue
                    ok_alt, _ = self.budget.can_use(
                        alt,
                        scene_id,
                        emotion_intensity=emotion_intensity,
                        is_explicit_context=is_explicit_push_ctx,
                    )
                    if ok_alt:
                        replacement = alt
                        break
                final_mid = replacement

        # P5 Katz Optical Coupling Guard (Ch. 12-13): NEVER pair telephoto (>=75mm / 85mm) with Z-axis push_in / dolly_in!
        # - If lens was explicitly locked OR shot_size was overridden to CU/ECU/insert without an explicit push movement,
        #   keep the telephoto lens and step movement to a telephoto-safe move (locked_off_static / rack_focus / micro_slider).
        # - Otherwise (Z-axis push/dolly is intended), switch lens to 35mm_story / 24mm_wide + foreground parallax cue.
        keep_tele_lens = bool(
            manual_lens_explicit
            or (manual_shot_size_explicit and not manual_movement_explicit and is_telephoto_lens(lens_feel))
        )
        coupling = enforce_katz_optical_coupling(
            final_mid,
            lens_feel,
            dof,
            shot_size,
            keep_telephoto_lens=keep_tele_lens,
            has_dialogue=has_dialogue,
            preferred_telephoto_fallback=("rack_focus" if profile_key == "discovery_betrayal" else "locked_off_static"),
        )
        if coupling.adjusted:
            if coupling.movement_id != final_mid and coupling.movement_id in CAMERA_MOVEMENT_REGISTRY:
                rejected_cand = rejected_cand or final_mid
                budget_reason = budget_reason or coupling.reason
                final_mid = coupling.movement_id
                if not manual_movement_explicit:
                    ok_cpl, _ = self.budget.can_use(
                        final_mid,
                        scene_id,
                        emotion_intensity=emotion_intensity,
                        is_explicit_context=is_explicit_push_ctx,
                    )
                    if not ok_cpl:
                        final_mid = "locked_off_static"
            lens_feel = coupling.lens_feel
            dof = coupling.dof
            ks["optical_coupling"] = coupling.to_dict()
            if coupling.foreground_parallax_cue:
                ks["foreground_parallax_cue"] = coupling.foreground_parallax_cue
            rationale = f"{rationale} {coupling.reason}".strip()

        spec = get_movement(final_mid)

        # Record against intensity budget
        self.budget.record(
            shot_id,
            final_mid,
            scene_id,
            rejected_candidate=rejected_cand or (requested_mid if resolution.downgraded else None),
            reason=budget_reason or resolution.downgrade_reason,
        )

        # Build start/end framing tailored to shot_size
        start_framing = (
            str(manual_override.get("start_framing"))
            if (manual_override and manual_override.get("start_framing"))
            else shot_size
        )
        if final_mid in {"slow_push_in", "dolly_in", "crash_zoom", "slow_zoom_in", "through_opening_push", "drone_push_in", "push_in_to_close_up"}:
            if final_mid == "drone_push_in":
                end_framing = "wide" if start_framing == "extreme_wide" else "medium_wide"
            elif final_mid == "through_opening_push":
                end_framing = "medium" if start_framing in {"wide", "medium_wide", "full_shot"} else "medium_close_up"
            else:
                end_framing = "close_up" if start_framing in {"medium", "medium_close_up", "over_the_shoulder", "two_shot", "full_shot"} else "extreme_close_up"
        elif final_mid in {"dolly_out", "slow_pull_back", "slow_zoom_out", "drone_pull_back", "pull_back_reveal"}:
            if final_mid == "drone_pull_back":
                end_framing = "extreme_wide" if start_framing in {"wide", "medium_wide", "full_shot"} else "wide"
            else:
                end_framing = "wide" if start_framing in {"medium", "medium_wide", "full_shot", "two_shot", "three_shot"} else "medium_wide"
        else:
            end_framing = (
                str(manual_override.get("end_framing"))
                if (manual_override and manual_override.get("end_framing"))
                else start_framing
            )

        cm = CameraMovementInstruction.from_registry(
            final_mid,
            duration_frames=duration_frames,
            start_framing=start_framing,
            end_framing=end_framing,
            motion_intensity=(
                str(manual_override["motion_intensity"])
                if (manual_override and manual_override.get("motion_intensity"))
                else None
            ),
        )
        if resolution.execution_stage == "POST_PRODUCTION_EDIT":
            cm.prefer_in_editing = True

        focus_target = (
            (visible[0] if (is_offscreen_indirection and visible) else active_speaker_id)
            or (visible[0] if visible else "key_prop")
        )
        default_rack_from = (
            "foreground_prop"
            if final_mid == "rack_focus"
            else ("soft out-of-focus bokeh" if final_mid == "reveal_from_blur" else None)
        )
        default_rack_to = focus_target if final_mid in {"rack_focus", "reveal_from_blur"} else None
        lens = LensSpec(
            focal_length_feel=lens_feel,
            depth_of_field=dof,
            focus_target=focus_target,
            rack_focus_from=(manual_override.get("rack_focus_from") if manual_override else default_rack_from),
            rack_focus_to=(manual_override.get("rack_focus_to") if manual_override else default_rack_to),
        )

        # Populate Katz staging dict cleanly when any Katz cues are active
        if eff_pattern:
            ks.setdefault("staging_pattern", eff_pattern)
        if eff_position is not None:
            ks.setdefault("staging_position", eff_position)
        if eff_mobile:
            ks["mobile_staging"] = True
        if eff_indirection and eff_indirection != "none":
            ks["indirection_mode"] = eff_indirection
        if eff_withheld:
            ks["withheld_eyeline"] = True
        if eff_third:
            ks["frame_third"] = eff_third
        if eff_look_room:
            ks["look_room_side"] = eff_look_room

        continuity = CameraContinuitySpec(
            axis_side=axis_side,
            eyeline_direction=eyeline_direction,
            screen_direction=screen_direction,
            matches_previous_shot=bool(previous_end_framing),
            intentional_axis_cross=bool(manual_override.get("intentional_axis_cross", False)) if manual_override else False,
            axis_cross_justification=str(manual_override.get("axis_cross_justification", "")) if manual_override else "",
            lighting_direction=lighting_direction,
            background_landmark=background_landmark,
            costume_state=dict(costume_state or {}),
            prop_state=list(prop_state or []),
            previous_end_framing=previous_end_framing,
            staging_pattern=eff_pattern,
            staging_position=eff_position,
            mobile_staging=eff_mobile,
            indirection_mode=eff_indirection,
            withheld_eyeline=eff_withheld,
            frame_third=eff_third,
            look_room_side=eff_look_room,
            crossing_method=str(crossing_method or (manual_override.get("crossing_method", "") if manual_override else "")),
            world_lighting_key=str(world_lighting_key or ""),
            target_listener_id=str(target_listener_id or ""),
            editorial_transition_meta=dict(editorial_transition_meta or {}),
        )

        if has_dialogue and active_speaker_id in visible:
            audio_mode = "single_speaker_dialogue"
        elif has_dialogue:
            audio_mode = "offscreen_dialogue" if eff_indirection == "offscreen_speaker_on_listener" else "phone_offscreen"
        else:
            audio_mode = "reaction_silent"
        audio = ShotAudioSpec(
            audio_mode=audio_mode,
            dialogue_text=dialogue_text,
            speaker_audio_source=(dialogue_line_ids[0] if dialogue_line_ids else (f"{shot_id}_DL" if has_dialogue else "")),
            ambience_cues=["quiet_interior_room_tone"],
            music_cue="restrained_dramatic_underscore",
            sound_bridge=sound_bridge,
        )

        policy = GenerationPolicySpec(
            provider=self.provider,
            prefer_in_editing=(resolution.execution_stage == "POST_PRODUCTION_EDIT"),
            lipsync_risk=spec.lipsync_risk,
            continuity_risk=("high" if len(spec.continuity_risks) >= 2 else "low"),
            fallback_movement_id=spec.fallback_movement_id,
            downgraded_from=(requested_mid if resolution.downgraded else None),
            downgrade_reason=resolution.downgrade_reason,
            allow_experimental=self.allow_experimental,
        )

        return CinematicShotSpec(
            shot_id=shot_id,
            scene_id=scene_id,
            story_beat=story_beat,
            emotion=emotion,
            emotion_intensity=emotion_intensity,
            active_speaker_id=active_speaker_id,
            visible_characters=visible,
            silent_characters=silent,
            dialogue_line_ids=list(dialogue_line_ids or []),
            shot_size=shot_size,
            camera_level=camera_level,
            camera_movement=cm,
            lens=lens,
            camera_continuity=continuity,
            audio=audio,
            generation_policy=policy,
            director_mode=director_mode,
            camera_locked=camera_locked,
            emotional_rationale=rationale,
            cinematography_style=self.cinematography_style,
            transition_in=transition_in,
            transition_out=transition_out,
            acting_direction=acting_direction,
            scene_context=scene_context,
            katz_staging=ks,
        )

    def direct_film(
        self,
        *,
        production_id: str,
        fps: int,
        target_duration_frames: int,
        shot_inputs: list[dict[str, Any]],
        manual_overrides: dict[str, dict[str, Any]] | None = None,
        allowed_costume_transitions: set[tuple[str, str]] | dict[str, Any] | None = None,
    ) -> CinematicShotPlan:
        """Direct an entire sequence of shots and validate spatial continuity."""
        overrides = manual_overrides or {}
        directed: list[CinematicShotSpec] = []
        prev_end = ""
        prev_scene = None

        # Provide exact film & per-scene shot counts to the Push/Zoom Governor
        self.budget.planned_total_shots = len(shot_inputs)
        sc_totals: dict[str, int] = {}
        for inp in shot_inputs:
            sc_k = str(inp["scene_id"])
            sc_totals[sc_k] = sc_totals.get(sc_k, 0) + 1
        self.budget.scene_planned_shots = sc_totals

        for inp in shot_inputs:
            sc = str(inp["scene_id"])
            if sc != prev_scene:
                prev_end = ""
                prev_scene = sc
            sid = str(inp["shot_id"])
            shot = self.direct_shot(
                shot_id=sid,
                scene_id=sc,
                story_beat=str(inp.get("story_beat", "")),
                emotion=str(inp.get("emotion", "rising_tension")),
                emotion_intensity=float(inp.get("emotion_intensity", 0.55)),
                duration_frames=int(inp["duration_frames"]),
                active_speaker_id=inp.get("active_speaker_id"),
                visible_characters=list(inp.get("visible_characters") or []),
                dialogue_line_ids=list(inp.get("dialogue_line_ids") or []),
                dialogue_text=str(inp.get("dialogue_text", "")),
                scene_context=str(inp.get("scene_context", "")),
                acting_direction=str(inp.get("acting_direction", "")),
                axis_side=str(inp.get("axis_side", "left_of_axis")),
                eyeline_direction=str(inp.get("eyeline_direction", "camera_right")),
                screen_direction=str(inp.get("screen_direction", "stationary")),
                lighting_direction=str(inp.get("lighting_direction", "key_left_soft_warm")),
                background_landmark=str(inp.get("background_landmark", "")),
                costume_state=dict(inp.get("costume_state") or {}),
                prop_state=list(inp.get("prop_state") or []),
                previous_end_framing=prev_end,
                manual_override=overrides.get(sid),
                transition_in=str(inp.get("transition_in", "cut")),
                transition_out=str(inp.get("transition_out", "cut")),
                sound_bridge=str(inp.get("sound_bridge", "none")),
                katz_staging=(dict(inp["katz_staging"]) if isinstance(inp.get("katz_staging"), dict) else None),
                shot_size_hint=inp.get("shot_size_hint") or inp.get("shot_size"),
                mobile_staging=inp.get("mobile_staging"),
                staging_pattern=str(inp.get("staging_pattern") or ""),
                staging_position=inp.get("staging_position"),
                indirection_mode=str(inp.get("indirection_mode") or ""),
                withheld_eyeline=bool(inp.get("withheld_eyeline", False)),
                frame_third=str(inp.get("frame_third") or ""),
                look_room_side=str(inp.get("look_room_side") or ""),
                crossing_method=str(inp.get("crossing_method") or ""),
                world_lighting_key=str(inp.get("world_lighting_key") or ""),
                target_listener_id=str(inp.get("target_listener_id") or ""),
                editorial_transition_meta=(
                    dict(inp["editorial_transition_meta"])
                    if isinstance(inp.get("editorial_transition_meta"), dict)
                    else None
                ),
            )
            if inp.get("metadata") is not None:
                setattr(shot, "metadata", dict(inp["metadata"]))
            if inp.get("scripted_costume_transition") is not None:
                setattr(shot.camera_continuity, "scripted_costume_transition", inp["scripted_costume_transition"])
            directed.append(shot)
            # P5 Anti-Zoom Jump-Cut Prevention: if consecutive unlocked static shots in the same scene
            # share the same speaker and shot_size, step scale cleanly (NEVER inject slow_push_in,
            # and NEVER collapse multi-character two_shot/three_shot/full_shot into single close_up!).
            if (
                len(directed) >= 2
                and directed[-2].scene_id == shot.scene_id
                and directed[-2].active_speaker_id == shot.active_speaker_id
                and directed[-2].shot_size == shot.shot_size
                and directed[-2].camera_movement.movement_id == "locked_off_static"
                and shot.camera_movement.movement_id == "locked_off_static"
                and not shot.camera_locked
            ):
                is_multi_or_wide = (
                    len(shot.visible_characters) >= 2
                    or shot.shot_size in {"two_shot", "three_shot", "full_shot", "wide", "medium_wide", "over_the_shoulder"}
                )
                if is_multi_or_wide:
                    _multi_scale_step = {
                        "three_shot": "full_shot",
                        "full_shot": "medium_wide",
                        "two_shot": "medium_wide",
                        "over_the_shoulder": "two_shot",
                        "medium_wide": "full_shot",
                        "wide": "medium_wide",
                    }
                    new_sz = _multi_scale_step.get(shot.shot_size, shot.shot_size)
                else:
                    new_sz = "close_up" if shot.shot_size != "close_up" else "medium_close_up"
                if new_sz != shot.shot_size:
                    shot.shot_size = new_sz
                    new_opt = SHOT_SIZE_OPTICS_MAP.get(new_sz)
                    if new_opt:
                        shot.lens.focal_length_feel = new_opt["lens_feel"]
                        shot.lens.depth_of_field = new_opt["dof"]
                    shot.camera_movement = CameraMovementInstruction.from_registry(
                        "locked_off_static",
                        duration_frames=shot.camera_movement.duration_frames,
                        start_framing=new_sz,
                        end_framing=new_sz,
                    )
            prev_end = shot.camera_movement.end_framing

        # P5.6 Cinematic Scale Extremes & Camera-Level Diversity Balancing (auto-directed films >= 6 shots):
        # Prevents CinematographyDirector from self-triggering MISSING_VISUAL_SCALE_EXTREMES or
        # MONOTONOUS_CAMERA_LEVEL (>65% eye_level) while strictly honoring manual_overrides, camera_locked & FM-18.
        if len(directed) >= 6:
            _unlocked = [s for s in directed if s.shot_id not in overrides and not s.camera_locked]
            _wide_set = {"wide", "extreme_wide", "establishing"}
            _tight_set = {"close_up", "extreme_close_up", "insert"}

            # 1. Ensure at least 1 true wide/establishing anchor when missing
            if not any(s.shot_size in _wide_set for s in directed):
                wide_cands = [
                    s for s in _unlocked
                    if not s.audio.dialogue_text.strip()
                    or s.shot_size in {"full_shot", "three_shot", "two_shot", "medium_wide"}
                ]
                if wide_cands:
                    w_shot = wide_cands[0]
                    w_shot.shot_size = "wide"
                    w_opt = SHOT_SIZE_OPTICS_MAP.get("wide")
                    if w_opt:
                        w_shot.lens.focal_length_feel = w_opt["lens_feel"]
                        w_shot.lens.depth_of_field = w_opt["dof"]
                    w_shot.camera_movement.start_framing = "wide"
                    w_shot.camera_movement.end_framing = "wide"
                    w_shot.emotional_rationale += " Auto-balanced establishing wide scale anchor."

            # 2. Ensure at least 1 true close_up/insert emotional punctuation when missing (strictly FM-18 safe: <=1 visible face)
            if not any(s.shot_size in _tight_set for s in directed):
                tight_cands = [
                    s for s in _unlocked
                    if s.shot_size not in _wide_set
                    and (
                        len(s.visible_characters) <= 1
                        or (isinstance(s.katz_staging, dict) and s.katz_staging.get("mode") in {"single_punctuation", "indirection"})
                    )
                ]
                if tight_cands:
                    t_shot = max(tight_cands, key=lambda x: float(x.emotion_intensity))
                    t_shot.shot_size = "close_up"
                    t_opt = SHOT_SIZE_OPTICS_MAP.get("close_up")
                    if t_opt:
                        t_shot.lens.focal_length_feel = t_opt["lens_feel"]
                        t_shot.lens.depth_of_field = t_opt["dof"]
                    # Preserve Katz Optical Coupling: never pair >=75mm telephoto with Z-axis forward push/dolly
                    coupling_t = enforce_katz_optical_coupling(
                        t_shot.camera_movement.movement_id,
                        t_shot.lens.focal_length_feel,
                        t_shot.lens.depth_of_field,
                        "close_up",
                        has_dialogue=bool(t_shot.audio.dialogue_text.strip()),
                    )
                    t_shot.lens.focal_length_feel = coupling_t.lens_feel
                    t_shot.lens.depth_of_field = coupling_t.dof
                    t_shot.camera_movement.start_framing = "close_up"
                    t_shot.camera_movement.end_framing = "close_up"
                    t_shot.emotional_rationale += " Auto-balanced tight close-up emotional punctuation."

            # 3. Balance vertical camera levels so eye_level never exceeds 60% (comfortably inside <=65% variety cap)
            max_eye_allowed = max(1, int(len(directed) * 0.60))
            eye_all = [s for s in directed if s.camera_level == "eye_level"]
            if len(eye_all) > max_eye_allowed:
                need_rebalance = len(eye_all) - max_eye_allowed
                rebalance_pool = sorted(
                    [s for s in _unlocked if s.camera_level == "eye_level"],
                    key=lambda x: (
                        1 if x.shot_size in _wide_set else 0,
                        float(x.emotion_intensity),
                    ),
                    reverse=True,
                )
                _low_emotions = {"confrontation", "power_shift", "authority", "determination", "triumph", "cold_authority", "rising_tension"}
                _high_emotions = {"emotional_vulnerability", "grief", "defeat", "humiliation", "panic", "suspicion", "discovery_betrayal", "shock"}
                for r_idx, s in enumerate(rebalance_pool[:need_rebalance]):
                    emo_k = str(s.emotion or "").strip().lower()
                    if s.shot_size in _wide_set:
                        new_lvl = "high_angle" if r_idx % 2 == 0 else "slightly_high"
                    elif emo_k in _low_emotions:
                        new_lvl = "low_angle" if float(s.emotion_intensity) >= 0.80 else "slightly_low"
                    elif emo_k in _high_emotions:
                        new_lvl = "high_angle" if float(s.emotion_intensity) >= 0.82 else "slightly_high"
                    else:
                        new_lvl = "slightly_low" if r_idx % 2 == 0 else "slightly_high"
                    s.camera_level = new_lvl
                    s.emotional_rationale += f" Katz vertical angle variation ({new_lvl}) to prevent eye-level monotony."

        cont_rep = self.continuity_engine.validate_plan(
            directed,
            allowed_costume_transitions=allowed_costume_transitions,
        )
        mode = "hybrid" if overrides else "auto"
        return CinematicShotPlan(
            production_id=production_id,
            fps=fps,
            target_duration_frames=target_duration_frames,
            provider=self.provider,
            director_mode=mode,
            cinematography_style=self.cinematography_style,
            shots=directed,
            intensity_budget_summary=self.budget.summary(),
            continuity_report=cont_rep.to_dict(),
        )


@dataclass(frozen=True)
class QualityFallbackProposal:
    """Automatic quality-driven fallback when complex camera motion causes defects."""

    shot_id: str
    trigger_defects: tuple[str, ...]
    original_movement_id: str
    proposed_movement_id: str
    original_shot_size: str
    proposed_shot_size: str
    proposed_visible_characters: tuple[str, ...]
    prefer_in_editing: bool
    editing_alternative: str  # none | controlled_push_in | reaction_insert | whip_pan_transition | external_dialogue_stem
    changed_variable: str
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["trigger_defects"] = list(self.trigger_defects)
        d["proposed_visible_characters"] = list(self.proposed_visible_characters)
        return d


def propose_quality_based_fallback(
    shot: CinematicShotSpec,
    *,
    facial_distortion_detected: bool = False,
    lipsync_contamination_detected: bool = False,
    continuity_violation_detected: bool = False,
    excessive_shake_detected: bool = False,
    camera_qa: dict[str, Any] | Any | None = None,
    lipsync_qa: dict[str, Any] | Any | None = None,
    continuity_issues: list[dict[str, Any]] | None = None,
) -> QualityFallbackProposal:
    """Inspect QA failures and propose simpler camera framing or an editing-based alternative."""
    triggers: list[str] = []
    if facial_distortion_detected:
        triggers.append("facial_distortion")
    if lipsync_contamination_detected:
        triggers.append("lipsync_contamination")
    if continuity_violation_detected:
        triggers.append("continuity_violation")
    if excessive_shake_detected:
        triggers.append("excessive_shake")

    if camera_qa is not None:
        c_dict = camera_qa.to_dict() if hasattr(camera_qa, "to_dict") else dict(camera_qa)
        if c_dict.get("status") == "FAIL":
            if c_dict.get("objective_checks", {}).get("no_excessive_shake") is False:
                triggers.append("excessive_shake")
            if c_dict.get("objective_checks", {}).get("motion_direction_matches") is False:
                triggers.append("camera_motion_mismatch")

    if lipsync_qa is not None:
        l_dict = lipsync_qa.to_dict() if hasattr(lipsync_qa, "to_dict") else dict(lipsync_qa)
        if l_dict.get("status") == "FAIL" or l_dict.get("simultaneous_articulation_detected"):
            triggers.append("lipsync_contamination")

    if continuity_issues:
        for ci in continuity_issues:
            if str(ci.get("shot_id") or "") == shot.shot_id:
                triggers.append(f"continuity:{ci.get('code', 'violation')}")

    # Deduplicate preserving order
    unique_triggers = tuple(dict.fromkeys(triggers)) or ("preventive_simplification",)

    cur_mid = shot.camera_movement.movement_id
    cur_spec = get_movement(cur_mid)
    proposed_mid = cur_mid
    proposed_size = shot.shot_size
    proposed_vis = list(shot.visible_characters)
    prefer_edit = False
    edit_alt = "none"
    changed_var = "movement_id"
    notes: list[str] = []

    # Priority 1: Lip-sync contamination -> isolate single active speaker + locked_off_static + reaction cutaway
    if "lipsync_contamination" in unique_triggers:
        if shot.active_speaker_id and len(proposed_vis) > 1:
            proposed_vis = [shot.active_speaker_id]
            changed_var = "visible_characters"
            edit_alt = "reaction_insert"
            notes.append(
                f"Isolated single active speaker '{shot.active_speaker_id}' and moved silent listener to EDL reaction_insert cutaway."
            )
        if cur_mid != "locked_off_static":
            proposed_mid = "locked_off_static"
            proposed_size = "close_up"
            notes.append(f"Simplified camera '{cur_mid}' -> 'locked_off_static' close-up to guarantee crisp lip-sync.")
        else:
            edit_alt = "external_dialogue_stem"
            notes.append("Already static; route clean dialogue via external_dialogue_stem in EDL.")

    # Priority 2: Facial distortion or excessive shake during complex motion -> fallback or 2D edit push-in
    elif "facial_distortion" in unique_triggers or "excessive_shake" in unique_triggers or "camera_motion_mismatch" in unique_triggers:
        fb = cur_spec.fallback_movement_id if cur_spec.fallback_movement_id in CAMERA_MOVEMENT_REGISTRY else "locked_off_static"
        if cur_mid in {"dolly_zoom", "crash_zoom", "arc_shot", "partial_orbit", "orbit_180", "orbit_360"}:
            proposed_mid = "locked_off_static"
            prefer_edit = True
            edit_alt = "controlled_push_in"
            notes.append(
                f"Complex motion '{cur_mid}' caused visual distortion/instability; generate clean 'locked_off_static' plate and apply 'controlled_push_in' in EDL."
            )
        elif cur_mid != fb:
            # P5.5 F-C8: Never fall back into forward push/zoom on telephoto lens
            if is_forward_push_zoom(fb) and is_telephoto_lens(shot.lens.focal_length_feel):
                proposed_mid = "locked_off_static"
                notes.append(f"Stepped down '{cur_mid}' -> 'locked_off_static' (telephoto optical coupling safe).")
            else:
                proposed_mid = fb
                notes.append(f"Stepped down camera movement '{cur_mid}' -> '{fb}' to restore facial/frame stability.")
        else:
            proposed_mid = "locked_off_static"
            prefer_edit = True
            edit_alt = "controlled_push_in"
            notes.append("Locked tripod plate with editing-stage controlled_push_in fallback.")

    # Priority 3: Continuity violation -> route transition to EDL & stabilize framing
    elif any(t.startswith("continuity") for t in unique_triggers):
        if cur_mid in {"whip_pan", "whip_tilt", "whip_pan_transition", "match_movement_transition"}:
            proposed_mid = "locked_off_static"
            prefer_edit = True
            edit_alt = "whip_pan_transition"
            notes.append(f"Moved '{cur_mid}' to post-production EDL transition to protect 180-degree spatial continuity.")
        else:
            # P5.5 F-C8: NEVER remap locked_off_static -> slow_push_in! Use non-push micro_slider_right if already static.
            proposed_mid = "locked_off_static" if cur_mid != "locked_off_static" else "micro_slider_right"
            notes.append(f"Stabilized framing ({cur_mid} -> {proposed_mid}) to eliminate continuity drift.")
    else:
        proposed_mid = cur_spec.fallback_movement_id if cur_spec.fallback_movement_id != cur_mid else "locked_off_static"
        if is_forward_push_zoom(proposed_mid) and is_telephoto_lens(shot.lens.focal_length_feel):
            proposed_mid = "locked_off_static"
        notes.append(f"Preventive simplification: '{cur_mid}' -> '{proposed_mid}'.")

    return QualityFallbackProposal(
        shot_id=shot.shot_id,
        trigger_defects=unique_triggers,
        original_movement_id=cur_mid,
        proposed_movement_id=proposed_mid,
        original_shot_size=shot.shot_size,
        proposed_shot_size=proposed_size,
        proposed_visible_characters=tuple(proposed_vis),
        prefer_in_editing=prefer_edit,
        editing_alternative=edit_alt,
        changed_variable=changed_var,
        rationale=" ".join(notes),
    )


def apply_quality_fallback_to_plan(
    plan: CinematicShotPlan,
    proposal: QualityFallbackProposal,
) -> CinematicShotPlan:
    """Return a NEW CinematicShotPlan with the fallback applied ONLY to `proposal.shot_id`."""
    updated = CinematicShotPlan.from_dict(plan.to_dict())
    target = updated.get_shot(proposal.shot_id)
    if target is None:
        raise KeyError(f"Shot '{proposal.shot_id}' not found in plan '{plan.production_id}'")

    fb_mid = proposal.proposed_movement_id
    target.shot_size = proposal.proposed_shot_size
    if proposal.proposed_shot_size != proposal.original_shot_size and proposal.proposed_shot_size in SHOT_SIZE_OPTICS_MAP:
        opt = SHOT_SIZE_OPTICS_MAP[proposal.proposed_shot_size]
        target.lens.focal_length_feel = opt["lens_feel"]
        target.lens.depth_of_field = opt["dof"]
    target.visible_characters = list(proposal.proposed_visible_characters)
    target.silent_characters = [c for c in target.visible_characters if c != target.active_speaker_id]
    # P5.5 F-C8: Keep katz_staging consistent when multi-char is stripped to single-speaker isolation
    if len(target.visible_characters) <= 1 and isinstance(target.katz_staging, dict) and target.katz_staging:
        if target.katz_staging.get("mode") in {"dirty_ots", "depth_two_shot", "depth_three_shot"}:
            target.katz_staging["mode"] = "single_punctuation"
            target.katz_staging["over_the_shoulder_occluded"] = False
            target.katz_staging["katz_depth_staged"] = False
    # P5.5 F-C8: Enforce Katz Optical Coupling on fallback (never leave 85mm + push_in)
    cpl = enforce_katz_optical_coupling(
        fb_mid,
        target.lens.focal_length_feel,
        target.lens.depth_of_field,
        target.shot_size,
        keep_telephoto_lens=is_telephoto_lens(target.lens.focal_length_feel),
        has_dialogue=bool(target.active_speaker_id and target.audio.dialogue_text.strip()),
    )
    if cpl.adjusted:
        fb_mid = cpl.movement_id if cpl.movement_id in CAMERA_MOVEMENT_REGISTRY else "locked_off_static"
        target.lens.focal_length_feel = cpl.lens_feel
        target.lens.depth_of_field = cpl.dof
        target.katz_staging["optical_coupling"] = cpl.to_dict()
        if cpl.foreground_parallax_cue:
            target.katz_staging["foreground_parallax_cue"] = cpl.foreground_parallax_cue
    fb_spec = get_movement(fb_mid)
    target.camera_movement = CameraMovementInstruction.from_registry(
        fb_mid,
        duration_frames=target.camera_movement.duration_frames,
        start_framing=proposal.proposed_shot_size,
        end_framing=proposal.proposed_shot_size,
    )
    target.camera_movement.prefer_in_editing = proposal.prefer_in_editing
    target.generation_policy.prefer_in_editing = proposal.prefer_in_editing
    target.generation_policy.downgraded_from = proposal.original_movement_id
    target.generation_policy.downgrade_reason = proposal.rationale
    target.generation_policy.lipsync_risk = fb_spec.lipsync_risk
    if proposal.editing_alternative in {"controlled_push_in", "whip_pan_transition", "reaction_insert"}:
        target.transition_out = proposal.editing_alternative
    if proposal.editing_alternative == "external_dialogue_stem":
        target.audio.speaker_audio_source = f"external_clean_stem_{target.shot_id}"

    updated.continuity_report = SpatialContinuityEngine().validate_plan(updated.shots).to_dict()
    return updated


def _allocate_contract_frames(word_counts: list[int], target_frames: int, fps: int = 24) -> list[int]:
    """Allocate exact integer frame counts summing to `target_frames` weighted by dialogue density."""
    n = len(word_counts)
    if n == 0:
        return []
    min_f = int(4.5 * fps)  # 108f (4.5s) floor for natural pacing
    weights = [max(8, w + 6) for w in word_counts]
    total_w = sum(weights)
    raw = [max(min_f, int(round(target_frames * w / total_w))) for w in weights]
    diff = target_frames - sum(raw)
    # Distribute remainder across the heaviest dialogue shots cleanly
    order = sorted(range(n), key=lambda i: weights[i], reverse=(diff > 0))
    idx = 0
    while diff != 0:
        pos = order[idx % n]
        if diff > 0:
            raw[pos] += 1
            diff -= 1
        else:
            if raw[pos] > min_f:
                raw[pos] -= 1
                diff += 1
        idx += 1
    return raw


def build_last_wedding_gift_cinematic_plan(
    story_bible_path: Path | str | None = None,
    *,
    provider: str = "muse_video_default",
    fps: int = 24,
    target_duration_s: float = 240.0,
    enable_katz_multi_char: bool = False,
) -> CinematicShotPlan:
    """Phase 15 — Build the restrained, 240.0s-compliant revised 31-shot cinematic plan
    for `THE LAST WEDDING GIFT` without altering any historical files.

    Design principles by scene:
    - Scene 1 (The Secret): Controlled slow push-in, mirror rack focus, restrained hallway reveal;
      zero flashy motion.
    - Scene 2 (The Surprise): Composed altar framing, crisp single-speaker shot-reverse-shot,
      subtle push-in on prenup reveal & signature tension.
    - Scene 3 (The Betrayal): Escalating tightness on confrontation, strict single-speaker isolation
      (1 visible speaker per spoken shot), subtle low-angle power shift on Ethan, earned peak emphasis
      on Daniel's confession / betrayal climax without spamming aggressive moves.
    - Scene 4 (The Real Gift): Emotional stillness & gentle dolly-out / slow pull-back with Margaret
      delivering warm narrative closure.
    """
    if story_bible_path is None:
        story_bible_path = (
            Path(__file__).resolve().parents[2]
            / "output"
            / "the_last_wedding_gift"
            / "story_bible.json"
        )
    sb = json.loads(Path(story_bible_path).read_text(encoding="utf-8"))
    raw_shots = list(sb.get("shots") or [])
    chars = {str(c["id"]).upper(): c for c in (sb.get("characters") or [])}
    locs = {str(l["id"]): l for l in (sb.get("locations") or [])}
    scenes_meta = {int(s["scene_num"]): s for s in (sb.get("scenes") or [])}
    props_map = {str(p["id"]): str(p["name"]) for p in (sb.get("props") or [])}

    target_frames = int(round(target_duration_s * fps))  # 5760 frames @ 24fps

    # Compute dialogue word counts per shot to match exact 240.0s (5760f) budget
    word_counts: list[int] = []
    for sh in raw_shots:
        text = " ".join(str(ln.get("text") or "") for ln in (sh.get("lines") or []))
        word_counts.append(len(text.split()))
    frame_alloc = _allocate_contract_frames(word_counts, target_frames, fps=fps)

    # Scene-level continuity locks (consistent lighting & 180° axis per scene)
    scene_lighting = {
        1: "bright_morning_window_key_left",
        2: "warm_golden_chapel_key_right",
        3: "warm_golden_chapel_key_right",
        4: "soft_golden_chapel_key_right",
    }
    scene_landmarks = {
        1: "gilded bridal vanity mirror and ajar mahogany suite door",
        2: "white-rose floral altar arch and tall sunlit stone chapel windows",
        3: "white-rose floral altar arch and wooden pews with seated wedding guests",
        4: "sunlit chapel aisle, floral altar arch, and warm stained-glass glow",
    }

    # Eyeline mapping per character consistent with 180-degree side locking.
    # Ensures opposing conversation partners (e.g. Vanessa vs Ethan, Vanessa vs Daniel in Sc3,
    # Ethan vs Margaret in Sc4) always face each other with complementary eyelines.
    def _eyeline_for_char(scene_num: int, char_id: str | None) -> str:
        if not char_id:
            return "camera_center"
        cid = char_id.upper()
        if scene_num == 1:
            return "camera_right" if cid == "VANESSA" else "camera_left"
        if scene_num == 2:
            return "camera_right" if cid in {"VANESSA", "DANIEL"} else "camera_left"
        if scene_num == 3:
            # Vanessa stands left looking right; Daniel & Ethan & Sarah address her from right looking left
            return "camera_right" if cid == "VANESSA" else "camera_left"
        # Scene 4: Vanessa & Margaret face Ethan across the aisle
        return "camera_right" if cid in {"VANESSA", "MARGARET"} else "camera_left"

    # Curated narrative overrides for signature dramatic beats (restrained: max 1-2 peak beats total)
    signature_overrides: dict[int, dict[str, Any]] = {
        1: {
            "movement_id": "slow_push_in",
            "shot_size": "medium_close_up",
            "emotional_rationale": "Opening slow push-in toward Vanessa's mirror reflection establishes calculated greed.",
        },
        2: {
            "movement_id": "rack_focus",
            "shot_size": "close_up",
            "rack_focus_from": "smartphone speaker in foreground",
            "rack_focus_to": "VANESSA",
            "emotional_rationale": "Rack focus from phone to Vanessa's smirk ties Daniel's offscreen voice to her deceit.",
        },
        5: {
            "movement_id": "slow_push_in",
            "shot_size": "close_up",
            "emotional_rationale": "Quiet, devastating push-in on Ethan outside the ajar door as betrayal lands.",
        },
        12: {
            "movement_id": "slow_push_in",
            "shot_size": "medium_close_up",
            "camera_level": "slightly_low",
            "emotional_rationale": "Subtle low-angle push-in marks the power shift as Ethan introduces Sarah and the prenup.",
        },
        21: {
            "movement_id": "slow_push_in",
            "shot_size": "close_up",
            "emotional_rationale": "Restrained tight close-up on the betrayal climax without sacrificing lip-sync clarity.",
        },
        30: {
            "movement_id": "slow_floating_camera",
            "shot_size": "close_up",
            "emotional_rationale": "Intimate stillness as Ethan places grandmother's heirloom necklace on Margaret.",
        },
        31: {
            "movement_id": "dolly_out",
            "shot_size": "medium_wide",
            "emotional_rationale": "Gentle emotional pull-back down the sunlit chapel aisle closes the story with warmth.",
        },
    }

    director = CinematographyDirector(
        provider=provider,
        cinematography_style="prestige_drama",
        budget=VisualIntensityBudget(
            max_aggressive_per_scene=1,
            max_aggressive_per_film=1,
            min_shots_between_aggressive=6,
            max_consecutive_identical_moves=2,
        ),
        allow_experimental=False,
    )

    shot_inputs: list[dict[str, Any]] = []
    manual_overrides: dict[str, dict[str, Any]] = {}

    for idx, sh in enumerate(raw_shots):
        snum = int(sh["shot_num"])
        scnum = int(sh["scene_num"])
        shot_id = f"SC{scnum:02d}_SH{snum:03d}"
        scene_id = f"SC{scnum:02d}"
        lines = list(sh.get("lines") or [])

        # Determine active speaker & enforce single-speaker framing (Phase 7)
        onscreen_lines = [ln for ln in lines if not ln.get("offscreen_phone")]
        primary_line = onscreen_lines[0] if onscreen_lines else (lines[0] if lines else None)
        active_speaker = str(primary_line["speaker"]).upper() if primary_line else None

        # Isolate visible characters (legacy default) OR use Katz FM-18-safe multi-character staging when opted in
        raw_chars = [str(c).upper() for c in (sh.get("characters") or [])]
        katz_dec = None
        if enable_katz_multi_char and len(raw_chars) >= 2:
            has_onscreen_dlg = bool(active_speaker and primary_line and not primary_line.get("offscreen_phone"))
            katz_dec = plan_katz_shot_staging(
                scene_characters=raw_chars,
                shot_characters=raw_chars,
                active_speaker_id=active_speaker if has_onscreen_dlg else None,
                has_dialogue=has_onscreen_dlg,
                dialogue_turn_index=idx,
                shot_index_in_scene=idx,
                emotion="confrontation" if scnum == 3 else "suspicion",
                action=str(sh.get("action") or ""),
            )
            visible_chars = list(katz_dec.visible_characters)
        elif active_speaker and primary_line and not primary_line.get("offscreen_phone"):
            visible_chars = [active_speaker]
        elif raw_chars:
            visible_chars = raw_chars[:3] if (enable_katz_multi_char or not lines) else [raw_chars[0]]
        else:
            visible_chars = []

        dialogue_text = " ".join(
            str(ln.get("text") or "").strip()
            for ln in lines
            if not ln.get("offscreen_phone")
        ).strip()
        if not dialogue_text and lines:
            dialogue_text = " ".join(str(ln.get("text") or "").strip() for ln in lines).strip()

        # Classify scene emotion + intensity
        if scnum == 1:
            emotion = "discovery_betrayal" if active_speaker == "ETHAN" else "suspicion"
            emo_int = 0.72 if active_speaker == "ETHAN" else 0.55
        elif scnum == 2:
            emotion = "power_shift" if active_speaker in {"ETHAN", "SARAH"} else "rising_tension"
            emo_int = 0.68 if snum >= 10 else 0.52
        elif scnum == 3:
            emotion = "confrontation" if snum < 22 else "power_shift"
            emo_int = 0.80 if snum in {20, 21, 22} else 0.70
        else:
            emotion = "emotional_resolution" if snum >= 29 else "emotional_vulnerability"
            emo_int = 0.65

        loc_id = scenes_meta.get(scnum, {}).get("location_id", "wedding_chapel")
        loc_desc = locs.get(loc_id, {}).get("description", "")
        costumes = {cid: str(chars[cid].get("wardrobe", "")) for cid in visible_chars if cid in chars}
        props = [props_map.get(pid, pid) for pid in (sh.get("prop_ids") or [])]

        # Sound bridges: natural J-cuts entering Scene 2/3/4 and L-cut out of Scene 1
        sound_bridge = "none"
        if snum == 5:
            sound_bridge = "l_cut_out"
        elif snum in {6, 15, 25}:
            sound_bridge = "j_cut_in"

        shot_inputs.append(
            {
                "shot_id": shot_id,
                "scene_id": scene_id,
                "story_beat": scenes_meta.get(scnum, {}).get("title", f"Scene {scnum}"),
                "emotion": emotion,
                "emotion_intensity": emo_int,
                "duration_frames": frame_alloc[idx],
                "active_speaker_id": active_speaker,
                "visible_characters": visible_chars,
                "dialogue_line_ids": [f"DL{snum:03d}_{li+1}" for li in range(len(lines))],
                "dialogue_text": dialogue_text,
                "scene_context": loc_desc,
                "acting_direction": str(sh.get("action") or ""),
                "axis_side": "left_of_axis",
                "eyeline_direction": _eyeline_for_char(scnum, visible_chars[0] if visible_chars else active_speaker),
                "screen_direction": "stationary",
                "lighting_direction": scene_lighting.get(scnum, "warm_golden_chapel_key_right"),
                "background_landmark": scene_landmarks.get(scnum, ""),
                "costume_state": costumes,
                "prop_state": props,
                "transition_in": ("j_cut" if sound_bridge == "j_cut_in" else "cut"),
                "transition_out": ("l_cut" if sound_bridge == "l_cut_out" else ("fade_out" if snum == len(raw_shots) else "cut")),
                "sound_bridge": sound_bridge,
                "katz_staging": katz_dec.to_dict() if katz_dec is not None else {},
                "shot_size_hint": katz_dec.shot_size if katz_dec is not None else None,
            }
        )
        if snum in signature_overrides:
            manual_overrides[shot_id] = dict(signature_overrides[snum])

    return director.direct_film(
        production_id="the_last_wedding_gift_cinematic_v4",
        fps=fps,
        target_duration_frames=target_frames,
        shot_inputs=shot_inputs,
        manual_overrides=manual_overrides,
    )


def audit_cinematography_variety(
    shots_or_plan: CinematicShotPlan | list[CinematicShotSpec] | list[dict[str, Any]],
    *,
    fps: float | None = None,
    max_single_camera_level_ratio: float = 0.65,
    max_single_shot_size_ratio: float = 0.68,
    max_static_camera_ratio: float = 0.70,
    min_duration_cv: float = 0.22,
    metronomic_band_sec: tuple[float, float] = (4.5, 7.5),
    max_metronomic_band_ratio: float = 0.75,
    fast_cut_threshold_sec: float = 3.2,
    strict: bool = False,
) -> dict[str, Any]:
    """Wave 5 & 5.5 — Audit cinematography plan for monotonous angles, sizes, static-camera fatigue, scale extremes & pacing.

    Flags:
    - `MONOTONOUS_CAMERA_LEVEL`: >85% of shots locked at a single level (e.g. eye_level) with no high/low power blocking.
    - `MONOTONOUS_SHOT_SIZE`: >68% of shots stuck at a single framing scale (e.g. endless MCU talk-heads).
    - `MISSING_VISUAL_SCALE_EXTREMES`: >=8 shots with zero wide/establishing anchors OR zero intimate CU/ECU/insert hooks.
    - `STATIC_CAMERA_FATIGUE`: >=8 shots where >70% of camera movements are `locked_off_static`.
    - `METRONOMIC_SHOT_DURATION`: >=75% of shots bunched in [4.5s, 7.5s], low CV (<0.22), and zero fast tension cuts <=3.2s.
    """
    if isinstance(shots_or_plan, CinematicShotPlan):
        shots = list(shots_or_plan.shots)
        eff_fps = float(fps if fps is not None else shots_or_plan.fps or 24.0)
    else:
        shots = list(shots_or_plan or [])
        eff_fps = float(fps if fps is not None else 24.0)
    eff_fps = max(1.0, eff_fps)

    level_counts: dict[str, int] = {}
    size_counts: dict[str, int] = {}
    move_counts: dict[str, int] = {}
    dur_secs: list[float] = []

    for sh in shots:
        if isinstance(sh, dict):
            lvl = str(sh.get("camera_level") or "eye_level").strip().lower()
            sz = str(sh.get("shot_size") or "medium_close_up").strip().lower()
            cm = sh.get("camera_movement") if isinstance(sh.get("camera_movement"), dict) else {}
            mid = str(sh.get("movement_id") or cm.get("movement_id") or "").strip().lower()
            if "duration_sec" in sh and sh["duration_sec"] is not None:
                d_s = float(sh["duration_sec"])
            elif "duration_frames" in sh and sh["duration_frames"] is not None:
                d_s = float(sh["duration_frames"]) / eff_fps
            elif "duration_frames" in cm and cm["duration_frames"] is not None:
                d_s = float(cm["duration_frames"]) / eff_fps
            else:
                d_s = 0.0
        else:
            lvl = str(getattr(sh, "camera_level", "eye_level") or "eye_level").strip().lower()
            sz = str(getattr(sh, "shot_size", "medium_close_up") or "medium_close_up").strip().lower()
            cm_obj = getattr(sh, "camera_movement", None)
            mid = str(getattr(cm_obj, "movement_id", "") or "").strip().lower() if cm_obj is not None else ""
            d_f = int(getattr(cm_obj, "duration_frames", 0) or 0) if cm_obj is not None else 0
            d_s = float(d_f) / eff_fps

        level_counts[lvl] = level_counts.get(lvl, 0) + 1
        size_counts[sz] = size_counts.get(sz, 0) + 1
        if mid:
            move_counts[mid] = move_counts.get(mid, 0) + 1
        if d_s > 0.0:
            dur_secs.append(d_s)

    n = len(shots)
    top_level, top_level_n = max(level_counts.items(), key=lambda kv: kv[1]) if level_counts else ("", 0)
    top_size, top_size_n = max(size_counts.items(), key=lambda kv: kv[1]) if size_counts else ("", 0)
    top_level_ratio = (top_level_n / n) if n else 0.0
    top_size_ratio = (top_size_n / n) if n else 0.0

    wide_count = sum(size_counts.get(k, 0) for k in ("extreme_wide", "wide", "full_shot", "medium_wide", "two_shot", "three_shot"))
    intimate_count = sum(size_counts.get(k, 0) for k in ("close_up", "extreme_close_up", "insert"))
    move_total = sum(move_counts.values())
    static_count = move_counts.get("locked_off_static", 0)
    static_ratio = (static_count / move_total) if move_total > 0 else 0.0

    # P5 metrics & FM-18 safety audit: Forward Push/Zoom ratio, consecutive push/zoom, multi-char coverage, FM-18
    fm18_audit = audit_fm18_multi_char_safety(shots)
    seq_moves: list[str] = []
    multi_char_count = 0
    scene_chars_map: dict[str, set[str]] = {}
    scene_spoken_counts: dict[str, int] = {}
    scene_multi_or_ind_counts: dict[str, int] = {}
    for sh in shots:
        if isinstance(sh, dict):
            cm_d = sh.get("camera_movement") if isinstance(sh.get("camera_movement"), dict) else {}
            seq_moves.append(str(sh.get("movement_id") or cm_d.get("movement_id") or "").strip().lower())
            vis_sh = [str(c).upper() for c in (sh.get("visible_characters") or []) if str(c).strip()]
            sil_sh = [str(c).upper() for c in (sh.get("silent_characters") or []) if str(c).strip()]
            spk_sh = str(sh.get("active_speaker_id") or "").strip().upper()
            sc_sh = str(sh.get("scene_id") or "SC01")
            dlg_sh = str((sh.get("audio") or {}).get("dialogue_text") or sh.get("dialogue_text") or "").strip()
            has_sp = bool(spk_sh and (dlg_sh or sh.get("dialogue_line_ids")))
        else:
            cm_o = getattr(sh, "camera_movement", None)
            seq_moves.append(str(getattr(cm_o, "movement_id", "") or "").strip().lower() if cm_o is not None else "")
            vis_sh = [str(c).upper() for c in (getattr(sh, "visible_characters", None) or []) if str(c).strip()]
            sil_sh = [str(c).upper() for c in (getattr(sh, "silent_characters", None) or []) if str(c).strip()]
            spk_sh = str(getattr(sh, "active_speaker_id", "") or "").strip().upper()
            sc_sh = str(getattr(sh, "scene_id", None) or "SC01")
            aud_o = getattr(sh, "audio", None)
            dlg_sh = str(getattr(aud_o, "dialogue_text", "") or "").strip() if aud_o else ""
            has_sp = bool(spk_sh and (dlg_sh or getattr(sh, "dialogue_line_ids", None)))
        cset = scene_chars_map.setdefault(sc_sh, set())
        cset.update(vis_sh)
        cset.update(sil_sh)
        if spk_sh:
            cset.add(spk_sh)
        if has_sp:
            scene_spoken_counts[sc_sh] = scene_spoken_counts.get(sc_sh, 0) + 1
        is_ind = bool(has_sp and spk_sh and spk_sh not in vis_sh)
        if len(vis_sh) >= 2:
            multi_char_count += 1
        if len(vis_sh) >= 2 or is_ind:
            scene_multi_or_ind_counts[sc_sh] = scene_multi_or_ind_counts.get(sc_sh, 0) + 1
    push_zoom_count = sum(1 for m in seq_moves if is_forward_push_zoom(m))
    push_zoom_ratio = (push_zoom_count / move_total) if move_total > 0 else 0.0
    consecutive_push_zoom_count = sum(
        1 for a, b in zip(seq_moves, seq_moves[1:]) if is_forward_push_zoom(a) and is_forward_push_zoom(b)
    )
    multi_char_ratio = (multi_char_count / n) if n > 0 else 0.0
    isolated_multi_char_scenes = [
        sc_id
        for sc_id, cset in scene_chars_map.items()
        if len(cset) >= 2 and scene_spoken_counts.get(sc_id, 0) >= 4 and scene_multi_or_ind_counts.get(sc_id, 0) == 0
    ]

    lo_b, hi_b = float(metronomic_band_sec[0]), float(metronomic_band_sec[1])
    if dur_secs:
        mean_d = sum(dur_secs) / len(dur_secs)
        var_d = sum((x - mean_d) ** 2 for x in dur_secs) / len(dur_secs)
        dur_cv = (var_d ** 0.5) / mean_d if mean_d > 1e-6 else 0.0
        band_ratio = sum(1 for x in dur_secs if lo_b <= x <= hi_b) / len(dur_secs)
        fast_cuts = sum(1 for x in dur_secs if x <= float(fast_cut_threshold_sec))
    else:
        mean_d, dur_cv, band_ratio, fast_cuts = 0.0, 0.0, 0.0, 0

    issue_codes: list[str] = []
    warnings: list[str] = []
    recs: list[str] = []

    if n >= 6 and top_level_ratio > float(max_single_camera_level_ratio):
        issue_codes.append("MONOTONOUS_CAMERA_LEVEL")
        warnings.append(
            f"MONOTONOUS_CAMERA_LEVEL: {top_level_ratio:.0%} ({top_level_n}/{n}) of shots are '{top_level}' "
            f"(limit <= {max_single_camera_level_ratio:.0%}) — missing power/vulnerability blocking."
        )
        recs.append("Use slightly_high angles for humiliation/defeat/panic beats and slightly_low for power_shift/authority/determination.")

    if n >= 6 and top_size_ratio > float(max_single_shot_size_ratio):
        issue_codes.append("MONOTONOUS_SHOT_SIZE")
        warnings.append(
            f"MONOTONOUS_SHOT_SIZE: {top_size_ratio:.0%} ({top_size_n}/{n}) of shots are '{top_size}' "
            f"(limit <= {max_single_shot_size_ratio:.0%}) — lacks visual scale contrast."
        )
        recs.append("Alternate wide/medium_wide architectural masters, intimate ECU prop/eye inserts, and OTS/CU drama coverage.")

    if n >= 8 and (wide_count == 0 or intimate_count == 0):
        issue_codes.append("MISSING_VISUAL_SCALE_EXTREMES")
        missing_which = []
        if wide_count == 0:
            missing_which.append("wide/medium_wide establishing anchor")
        if intimate_count == 0:
            missing_which.append("close_up/extreme_close_up/insert emotional hook")
        warnings.append(
            f"MISSING_VISUAL_SCALE_EXTREMES: film lacks {' and '.join(missing_which)} "
            f"(wide={wide_count}, intimate={intimate_count} across {n} shots) — risks flat TV talk-show framing."
        )
        recs.append("Add hero establishing wide masters and tactile ECU/insert visual hooks in every scene via suggest_hero_visual_hooks().")

    if n >= 8 and move_total >= 8 and static_ratio > float(max_static_camera_ratio):
        issue_codes.append("STATIC_CAMERA_FATIGUE")
        warnings.append(
            f"STATIC_CAMERA_FATIGUE: {static_ratio:.0%} ({static_count}/{move_total}) of shots are locked_off_static "
            f"(limit <= {max_static_camera_ratio:.0%}) — camera feels inert."
        )
        recs.append("Unlock cinematic parallax_movement, foreground_reveal, rack_focus, arc_shot, or low_angle_tracking on non-dialogue beats.")

    if len(dur_secs) >= 8 and band_ratio >= float(max_metronomic_band_ratio) and dur_cv < float(min_duration_cv) and fast_cuts == 0:
        issue_codes.append("METRONOMIC_SHOT_DURATION")
        warnings.append(
            f"METRONOMIC_SHOT_DURATION: {band_ratio:.0%} of shots sit in [{lo_b:.1f}s, {hi_b:.1f}s] "
            f"(CV={dur_cv:.2f} < {min_duration_cv:.2f}, fast_cuts<={fast_cut_threshold_sec:.1f}s: 0)."
        )
        recs.append("Cut tight reaction/confrontation beats to 1.8-3.0s and juxtapose with deliberate 7-9s stillness holds.")

    # P5.5 F-C8: Emit real issue codes for Push/Zoom overuse, consecutive push/zoom, talking-head isolation & FM-18
    if move_total >= 5 and push_zoom_ratio > 0.20 + 1e-9:
        issue_codes.append("PUSH_ZOOM_CAP_EXCEEDED")
        warnings.append(
            f"PUSH_ZOOM_CAP_EXCEEDED: forward push/zoom accounts for {push_zoom_ratio:.0%} ({push_zoom_count}/{move_total}) "
            "(P5 Katz hard cap <= 20%)."
        )
        recs.append("Replace excess push-in/zoom-in moves with locked_off_static, mobile staging, rack_focus, micro_slider, or dolly_out.")

    if consecutive_push_zoom_count > 0:
        issue_codes.append("CONSECUTIVE_PUSH_ZOOM_MOVE")
        warnings.append(
            f"CONSECUTIVE_PUSH_ZOOM_MOVE: detected {consecutive_push_zoom_count} back-to-back forward push/zoom transition(s) "
            "(P5 Katz requires cooldown >= 2 non-push shots)."
        )
        recs.append("Insert at least 2 non-push shots (static/rack_focus/lateral/OTS) between any two forward push/zoom shots.")

    if isolated_multi_char_scenes:
        issue_codes.append("TALKING_HEAD_ISOLATION_FATIGUE")
        warnings.append(
            f"TALKING_HEAD_ISOLATION_FATIGUE: multi-character dialogue scene(s) {isolated_multi_char_scenes} have 0% "
            "multi-character or Katz Indirection coverage (100% isolated single talking heads)."
        )
        recs.append("Stage multi-character scenes with Dirty OTS, Katz Depth-Staged 2-3 Shots, Indirection, and Silent Masters (>= 35% coverage).")

    if fm18_audit["violation_count"] > 0:
        issue_codes.append("FM18_MULTI_CHAR_SAFETY_VIOLATION")
        warnings.append(
            f"FM18_MULTI_CHAR_SAFETY_VIOLATION: {fm18_audit['violation_count']} shot(s) expose unoccluded multi-face dialogue "
            f"({[v['shot_id'] for v in fm18_audit['violations'][:5]]})."
        )
        recs.append("Enforce Dirty OTS occlusion, Katz 3/4-back depth staging, or Katz Indirection on every multi-character spoken shot.")

    status = ("FAIL" if strict else "REVIEW_REQUIRED") if issue_codes else "PASS"
    return {
        "status": status,
        "ok": len(issue_codes) == 0,
        "issue_codes": issue_codes,
        "warnings": warnings,
        "recommendations": recs,
        "fm18_audit": fm18_audit,
        "metrics": {
            "shot_count": n,
            "camera_level_distribution": level_counts,
            "top_camera_level": top_level,
            "top_camera_level_ratio": round(top_level_ratio, 4),
            "shot_size_distribution": size_counts,
            "top_shot_size": top_size,
            "top_shot_size_ratio": round(top_size_ratio, 4),
            "wide_anchor_count": wide_count,
            "intimate_hook_count": intimate_count,
            "movement_distribution": move_counts,
            "static_camera_ratio": round(static_ratio, 4),
            "fm18_violation_count": fm18_audit["violation_count"],
            "isolated_multi_char_scenes": isolated_multi_char_scenes,
            "push_zoom_count": push_zoom_count,
            "push_zoom_ratio": round(push_zoom_ratio, 4),
            "consecutive_push_zoom_count": consecutive_push_zoom_count,
            "multi_character_shot_count": multi_char_count,
            "multi_character_shot_ratio": round(multi_char_ratio, 4),
            "mean_duration_sec": round(mean_d, 3),
            "duration_cv": round(dur_cv, 4),
            "metronomic_band_ratio": round(band_ratio, 4),
            "fast_tension_cut_count": fast_cuts,
        },
    }
