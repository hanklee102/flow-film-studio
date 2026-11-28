"""Phase 6 — Muse-Aware Operational Cinematic Prompt Compiler (13 Sections).

Translates a structured `CinematicShotSpec` into an explicit, provider-aware
13-section operational Muse AI video prompt. Replaces vague buzzwords like
"cinematic camera movement" with concrete geometry, framing start/end states,
background parallax cues, lens focus transitions, and strict speaker-isolation
controls (referencing ONLY visible characters and locking silent characters'
mouths closed).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
from pathlib import Path
import re
from typing import Any, Sequence

from ..artifact_registry import ArtifactRegistry, PromptVersionRecord, compute_sha256
from ..production_contract import CROWD_STATES, AudioDeliverySpec, SceneSpec
from .director import EMOTION_PROFILES, build_visual_magnetism_spec, resolve_emotion_profile_key
from .katz_staging import KATZ_STAGING_PATTERNS, KATZ_TWO_CHAR_POSITIONS
from .movement_registry import get_movement
from .shot_planner import CinematicShotSpec

__all__ = [
    "PROMPT_TEMPLATE_VERSION",
    "PROMPT_SECTION_ORDER",
    "FACS_INTENSITY_GUIDES",
    "FACS_VALENCE_PROFILES",
    "CompiledCinematicPrompt",
    "compile_5slot_camera_clause",
    "compile_screenspace_parallax_clause",
    "resolve_facs_directive",
    "lint_prompt_contradictions",
    "lint_compiled_full_prompt",
    "lint_storyboard_start_frame_prompt",
    "audit_reverse_shot_location_refs",
    "detect_screen_insert_route",
    "compile_cinematic_muse_prompt",
    "compile_storyboard_magnetism_prompt",
    "record_compiled_prompt_version",
    "compile_legacy_vs_cinematic_diff",
]

PROMPT_TEMPLATE_VERSION = "4.5.0-screenspace-parallax"

FACS_INTENSITY_GUIDES: dict[int, dict[str, Any]] = {
    1: {
        "label": "Level 1/5 (Ultra-Restrained Stillness)",
        "directive": (
            "FACS Intensity 1/5 (Ultra-Restrained): Dry eyes, neutral relaxed brow, calm steady blink, minimal jaw "
            "tension, micro-shifts in eye focus only — completely composed and still."
        ),
        "negatives": [
            "no crying or visible tears",
            "no sobbing or melodramatic breakdown",
            "no flushed crying face or heavy frowning",
        ],
    },
    2: {
        "label": "Level 2/5 (Subtle Apologetic / Contained)",
        "directive": (
            "FACS Intensity 2/5 (Subtle Contained): Dry eyes, light inner-brow lift (AU1) or polite apologetic lip "
            "press (AU24), steady everyday breathing, grounded understated realism."
        ),
        "negatives": [
            "no crying or streaming tears",
            "no sobbing or red puffy eyes",
            "no melodramatic overacting",
        ],
    },
    3: {
        "label": "Level 3/5 (Measured Dramatic Tension)",
        "directive": (
            "FACS Intensity 3/5 (Measured Tension): Clear brow furrow (AU4) or tight jaw/swallow, glistening eyes held "
            "back without spilling over, grounded prestige-drama restraint."
        ),
        "negatives": [
            "no hysterical wailing or distorted mouth grimace",
        ],
    },
    4: {
        "label": "Level 4/5 (High Emotional Vulnerability)",
        "directive": (
            "FACS Intensity 4/5 (High Vulnerability): Moist eyes, quiet single tear or choked breath, authentic brow "
            "contraction (AU1+AU4) while keeping facial proportions natural and unwarped."
        ),
        "negatives": [],
    },
    5: {
        "label": "Level 5/5 (Peak Cathartic Release)",
        "directive": (
            "FACS Intensity 5/5 (Peak Release): Full emotional peak permitted only at scripted climax; maintain coherent "
            "anatomical facial structure without AI warping."
        ),
        "negatives": [],
    },
}

# Wave 6A — Valence-Aware 2D FACS Matrix (decouples dramatic intensity from crying/tear musculature)
FACS_VALENCE_PROFILES: dict[str, dict[str, Any]] = {
    "ICY_AUTHORITY": {
        "emotions": (
            "authority",
            "cold_authority",
            "power_shift",
            "determination",
            "calm_authority",
            "resolve",
            "steely",
            "control",
            "restraint",
            "poised",
            "stoic",
            "suspicion",
            "unease",
            "curiosity",
            "wary",
            "rising_tension",
            "suspense",
            "dread",
            "tension",
            "anticipation",
            "confrontation",
            "anger",
            "angry",
            "fury",
            "hostile",
            "confrontational",
            "outrage",
            "defiance",
            "triumph",
        ),
        "label_suffix": "Icy Authority & Controlled Tension",
        "directive_template": (
            "FACS Intensity {level}/5 [ICY_AUTHORITY]: Dry composed eyes, restrained steely stillness, "
            "locked unwavering gaze, subtle jaw tension (AU23) and controlled brow lowering (AU4) — "
            "zero tears, zero moisture, zero melodramatic breakdown."
        ),
        "negatives": [
            "no crying, no moist tears, no melodramatic breakdown",
            "no crying or streaming tears",
            "no sobbing or red puffy eyes",
        ],
    },
    "ARROGANCE": {
        "emotions": (
            "arrogance",
            "arrogant",
            "smug",
            "smugness",
            "condescension",
            "contempt",
            "disdain",
            "haughty",
            "superiority",
        ),
        "label_suffix": "Smug Arrogance & Condescension",
        "directive_template": (
            "FACS Intensity {level}/5 [ARROGANCE]: Dry calculating eyes, asymmetric smug smirk (AU12+AU14), "
            "slight raised brow, poised chin tilt — zero tears and zero sympathetic vulnerability."
        ),
        "negatives": [
            "no crying, no moist tears, no melodramatic breakdown",
            "no crying or streaming tears",
            "no sobbing or sympathetic vulnerability",
        ],
    },
    "TENDERNESS": {
        "emotions": (
            "emotional_resolution",
            "warmth",
            "warm",
            "tenderness",
            "empathy",
            "affection",
            "love",
            "compassion",
            "peace",
            "relief",
            "closure",
            "calm",
            "serenity",
            "acceptance",
        ),
        "label_suffix": "Warm Tenderness & Composed Softness",
        "directive_template": (
            "FACS Intensity {level}/5 [TENDERNESS]: Gentle Duchenne eye softness (AU6+AU12), "
            "dry composed gaze, relaxed brow, warm understated breathing — zero tears."
        ),
        "negatives": [
            "no crying, no moist tears, no melodramatic breakdown",
            "no crying or streaming tears",
            "no heavy frowning or sobbing",
        ],
    },
    "SHOCK_FEAR": {
        "emotions": (
            "shock",
            "panic",
            "urgent",
            "discovery_betrayal",
            "desperation",
            "fear",
            "terror",
            "anxious",
            "anxiety",
            "alarm",
            "betrayal",
            "revelation",
            "disbelief",
            "realization",
            "stunned",
        ),
        "label_suffix": "Stunned Shock & Acute Alertness",
        "directive_template": (
            "FACS Intensity {level}/5 [SHOCK_FEAR]: Upper lid raise (AU5) with taut brow alert (AU1+AU2), "
            "sharp held breath, dry wide focus, frozen micro-stillness — zero crying breakdown."
        ),
        "negatives": [
            "no crying, no moist tears, no melodramatic breakdown",
            "no crying or streaming tears",
            "no hysterical wailing or distorted mouth grimace",
        ],
    },
    "GRIEF_VULNERABILITY": {
        "emotions": (
            "emotional_vulnerability",
            "defeat",
            "humiliation",
            "grief",
            "remorse",
            "regret",
            "shame",
            "sorrow",
            "embarrassment",
            "belittled",
            "mortified",
            "somber",
            "heartbreak",
            "despair",
            "pleading",
        ),
        "label_suffix": "Grief & Fragile Vulnerability",
        "low_directive_template": (
            "FACS Intensity {level}/5 [GRIEF_VULNERABILITY]: Dry eyes, subtle inner-brow lift (AU1) "
            "or restrained apologetic lip press (AU24), steady contained breathing, grounded understated realism."
        ),
        "mid_directive_template": (
            "FACS Intensity 3/5 [GRIEF_VULNERABILITY]: Contained brow furrow (AU4) and tight swallow, "
            "held-back dry/glassy restraint without tears spilling over."
        ),
        "high_directive_template": (
            "FACS Intensity {level}/5 [GRIEF_VULNERABILITY]: Moist eyes, quiet single tear or choked breath, "
            "authentic grief brow contraction (AU1+AU4) while keeping facial proportions natural and unwarped."
        ),
        "low_negatives": [
            "no crying, no moist tears, no melodramatic breakdown",
            "no crying or streaming tears",
            "no sobbing or red puffy eyes",
            "no melodramatic overacting",
        ],
        "mid_negatives": [
            "no crying or streaming tears",
            "no hysterical wailing or distorted mouth grimace",
        ],
        "high_negatives": [
            "no hysterical wailing or distorted mouth grimace",
        ],
    },
}

_EMOTION_TO_VALENCE: dict[str, str] = {
    emo_name: valence_key
    for valence_key, v_spec in FACS_VALENCE_PROFILES.items()
    for emo_name in v_spec["emotions"]
}

PROMPT_SECTION_ORDER: tuple[str, ...] = (
    "1_SCENE_CONTEXT",
    "2_CHARACTER_REFERENCE_SPEC",
    "3_COSTUME_AND_PROP_CONTINUITY",
    "4_ACTIVE_SPEAKER",
    "5_SILENT_CHARACTER_BEHAVIOR",
    "6_COMPOSITION_AND_SHOT_SIZE",
    "7_CAMERA_MOVEMENT_GEOMETRY",
    "8_LENS_AND_FOCUS_BEHAVIOR",
    "9_ACTING_AND_EMOTIONAL_DIRECTION",
    "10_EXACT_DIALOGUE",
    "11_AUDIO_GENERATION_POLICY",
    "12_NEGATIVE_CONSTRAINTS",
    "13_DURATION_AND_CONTINUITY",
)

# Specialized high-precision operational camera blocks for signature cinematic moves
_OPERATIONAL_CAMERA_OVERRIDES: dict[str, str] = {
    "dolly_zoom": (
        "Dolly Zoom (Vertigo Effect): The camera physically tracks smoothly backward while the lens "
        "simultaneously zooms in continuously over {duration_s:.1f}s. Keep {focus_target}'s face and upper "
        "body locked at the exact same screen size ({start_framing}) while the background behind them "
        "visibly compresses and looms forward. Zero wobble, zero face distortion."
    ),
    "whip_pan": (
        "Whip Pan ({direction}): Hold {start_framing} cleanly for the first 75% of the {duration_s:.1f}s shot "
        "so performance and audio remain crisp, then execute a crisp high-velocity horizontal whip pan "
        "with directional streak motion blur in the final 0.4s toward {end_framing} (prefer post-edit splice)."
    ),
    "crash_zoom": (
        "Crash Zoom: Start firmly locked on {start_framing} for the beat setup, then trigger a rapid, "
        "decisive optical snap-zoom directly into {focus_target}'s eyes ({end_framing}) in ~0.4s, "
        "followed by a dead-still hold on the shock expression without camera bounce."
    ),
    "arc_shot": (
        "Arc Shot ({direction}): Camera glides smoothly along a curved 35-to-60-degree horizontal arc "
        "around {focus_target} on a stabilized dolly track over {duration_s:.1f}s. Maintain constant "
        "subject distance (from {start_framing} to {end_framing}) while background architecture sweeps steadily "
        "in clear parallax behind the subject. Keep {focus_target}'s face within 3/4-to-front angle."
    ),
    "slow_push_in": (
        "Slow Push-In: Preserve exact Frame-0 start scale and framing. Camera glides physically forward "
        "along a smooth straight track toward {focus_target} at a slow, controlled, constant velocity over "
        "{duration_s:.1f}s, tightening seamlessly from {start_framing} to {end_framing}. Background walls "
        "gently expand outward with natural 3D lens parallax while character faces stay unobstructed; "
        "no sudden crop-in, no pan, no tilt, horizon stays perfectly level."
    ),
    "dolly_out": (
        "Dolly Out (Emotional Pull-Back): Preserve exact Frame-0 start scale and framing. Camera glides "
        "physically backward along a straight stabilized track over {duration_s:.1f}s, widening smoothly "
        "from {start_framing} to {end_framing} so background architecture contracts gently inward with "
        "natural 3D parallax around {focus_target}; no pan, no tilt, no zoom jump."
    ),
    "foreground_reveal": (
        "Foreground Reveal (True Reveal Lateral Dolly): Preserve exact Frame-0 framing and scale. Camera "
        "dollies smoothly sideways over {duration_s:.1f}s ({direction}), clearing the dark soft-focus "
        "foreground edge steadily OUT of frame while background walls shift gently in the same screen "
        "direction for true 3D parallax, settling cleanly on {focus_target} ({end_framing}). Never move "
        "the foreground edge across character faces or spawn a second column; strictly no pan, no tilt, no zoom."
    ),
    "depth_reveal": (
        "Depth Reveal (Layered Focus Shift): Preserve exact Frame-0 framing and scale over {duration_s:.1f}s "
        "from {start_framing} to {end_framing}, holding any foreground edge clear of character faces while "
        "bringing {focus_target} in the deeper plane into crisp dramatic clarity; zero unintended pan, tilt, "
        "zoom, or duplicate foreground pillars."
    ),
    "truck_right": (
        "Truck Right (Lateral Dolly): Preserve exact Frame-0 framing and scale. Camera translates smoothly "
        "camera-right along a level track over {duration_s:.1f}s ({start_framing} to {end_framing}), so "
        "foreground elements drift screen-left faster than the background shifting screen-left in true 3D "
        "parallax around {focus_target}. Keep character faces unobstructed; strictly no pan, no tilt, no zoom."
    ),
    "truck_left": (
        "Truck Left (Lateral Dolly): Preserve exact Frame-0 framing and scale. Camera translates smoothly "
        "camera-left along a level track over {duration_s:.1f}s ({start_framing} to {end_framing}), so "
        "foreground elements drift screen-right faster than the background shifting screen-right in true 3D "
        "parallax around {focus_target}. Keep character faces unobstructed; strictly no pan, no tilt, no zoom."
    ),
    "micro_slider_right": (
        "Micro-Slider Right: Preserve exact Frame-0 framing and scale. Camera glides subtly camera-right "
        "over {duration_s:.1f}s ({start_framing} to {end_framing}), producing delicate screen-left parallax "
        "across foreground edges and background bokeh while keeping {focus_target}'s face sharp and "
        "unobstructed; strictly no pan, no tilt, no zoom."
    ),
    "micro_slider_left": (
        "Micro-Slider Left: Preserve exact Frame-0 framing and scale. Camera glides subtly camera-left "
        "over {duration_s:.1f}s ({start_framing} to {end_framing}), producing delicate screen-right parallax "
        "across foreground edges and background bokeh while keeping {focus_target}'s face sharp and "
        "unobstructed; strictly no pan, no tilt, no zoom."
    ),
    "rack_focus": (
        "Rack Focus (Lens Focus Operation — Tripod Locked): Camera body remains 100% locked off and "
        "stationary, preserving exact Frame-0 framing and edges. Only the optical focus plane shifts smoothly "
        "over {duration_s:.1f}s from {rack_from} (crisp sharp) to {rack_to} (crisp sharp), smoothly blurring "
        "the initial plane into creamy shallow-depth-of-field bokeh; zero pan, zero tilt, zero zoom."
    ),
    "locked_off_static": (
        "Locked-Off Static Tripod: Camera is completely stationary on a heavy fluid-head tripod for the "
        "entire {duration_s:.1f}s duration at {start_framing}, preserving exact Frame-0 framing and edges. "
        "Zero pan, zero tilt, zero zoom, zero drift. All visual tension comes strictly from facial "
        "micro-expressions and dialogue delivery."
    ),
    "over_the_shoulder_tracking": (
        "Over-The-Shoulder Subtle Tracking: Preserve exact Frame-0 framing and scale. Frame {focus_target} "
        "cleanly over the soft-focus foreground shoulder/back-of-head silhouette of the listener (listener's "
        "face NOT visible to camera). Apply a subtle, steady lateral track drift over {duration_s:.1f}s "
        "with gentle opposite-direction screen-space background parallax; keep {focus_target}'s face "
        "unobstructed, strictly no zoom drift."
    ),
}


@dataclass
class CompiledCinematicPrompt:
    shot_id: str
    provider: str
    movement_id: str
    sections: dict[str, str]
    full_prompt: str
    negative_prompt: str
    visible_character_refs_only: list[str]
    excluded_character_refs: list[str]
    word_count: int
    prompt_template_version: str = PROMPT_TEMPLATE_VERSION
    prompt_sha256: str = ""
    reference_asset_hashes: dict[str, str] = field(default_factory=dict)
    strict_audio_policy: dict[str, bool] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    color_palette_hex: list[str] = field(default_factory=list)
    visual_cause: str = ""
    facs_intensity_level: int = 3
    voice_accent_lock: str = ""
    reverse_shot_background_lock: str = ""
    execution_route: str = "ai_video"  # ai_video | screen_insert
    contradictions: list[str] = field(default_factory=list)
    video_prompt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_ZERO_EXTRA_RE = re.compile(
    r"(?:strictly\s+)?(?:zero|no)\s+(?:unprompted\s+)?extra\s+(?:person(?:/shoulder)?|people|faces?|guests?|crowd|audience)(?:\s+or\s+background\s+face\s+hallucinations)?[,.;]?",
    flags=re.IGNORECASE,
)
_CROWD_POSITIVE_RE = re.compile(
    r"(?<!no\s)(?<!zero\s)\b(guests?|crowds?|audience|spectators?|applaud(?:ing)?|cheering|congregation|bystanders?)\b",
    flags=re.IGNORECASE,
)
_SCREEN_DARK_ACTION_RE = re.compile(
    r"\b(extinguish(?:es|ed|ing)?|snaps?\s+(?:completely\s+)?dark|screen\s+(?:goes|turns?|snaps?)\s+(?:dark|black|off)|"
    r"locks?\s+(?:the\s+)?screen|powers?\s+off|pure\s+(?:reflective\s+)?dark\s+glass|shuts?\s+off\s+(?:the\s+)?screen)\b",
    flags=re.IGNORECASE,
)
_SCREEN_BRIGHT_TRIGGER_RE = re.compile(
    r"\b((?:sidewalk|street|road|trees?|leaves?|autumn|maple|sky|city|house)\s+reflected\s+(?:darkly\s+)?(?:across|in|on)\s+(?:the\s+)?(?:glass|screen)|"
    r"reflected\s+(?:across|on)\s+(?:the\s+)?(?:phone\s+)?(?:glass|screen)|bright\s+(?:blue\s+)?screen|wallpaper|glowing\s+(?:phone\s+)?screen)\b",
    flags=re.IGNORECASE,
)
_OVERACTING_CRY_RE = re.compile(
    r"(?<!no\s)(?<!zero\s)\b(sobbing|weeping|crying\s+uncontrollably|tears?\s+streaming|wailing|hysterical|bawling|breaks?\s+down\s+crying)\b",
    flags=re.IGNORECASE,
)
_INTERIOR_CTX_RE = re.compile(
    r"\b(int\.|interior|hallway|corridor|doorway|apartment|kitchen|bedroom|living\s+room|office|"
    r"dining\s+(?:room|floor|hall)|restaurant\s+(?:interior|dining|floor|hall)|mahogany\s+(?:entrance\s+)?paneling|"
    r"boardroom|conference\s+room|ballroom|lobby)\b",
    flags=re.IGNORECASE,
)
_EXTERIOR_CTX_RE = re.compile(
    r"\b(ext\.|exterior|side\s+street|sidewalk|avenue|outdoor|outdoors|outside\s+the\s+|street\s+corner|parking\s+lot)\b",
    flags=re.IGNORECASE,
)
_EXTERIOR_RAIN_ACTION_RE = re.compile(
    r"(?<!no\s)(?<!zero\s)(?<!dry\s)\b("
    r"under\s+(?:the\s+)?rain|in\s+the\s+pouring\s+rain|rain\s+falling\s+on\s+(?:the\s+)?(?:hand|phone|screen)|"
    r"raindrops?\s+splashing\s+on\s+(?:hand|phone)|"
    r"rain[\s-]lit\s+(?:front\s+)?(?:glass|window|paneling|backdrop|background)|"
    r"rain[\s-]streaked\s+(?:glass|window)|rain[\s-]damp\s+(?:wool|coat|overcoat|shoulders?)|falling\s+rain"
    r")\b",
    flags=re.IGNORECASE,
)
_MID_ACTION_START_FRAME_RE = re.compile(
    r"\b("
    r"mid[\s-]?air\s+(?:splash|arc|spray|droplets?|liquid|wine|water)|"
    r"(?:wine|water|liquid|cabernet|drink)\s+(?:splashing|flying|frozen\s+in\s+mid[\s-]?air|arcing\s+(?:across|through|directly))|"
    r"mid[\s-]?splash|frozen\s+mid[\s-]?(?:motion|throw|splash|fall|pour)|"
    r"already\s+(?:draped\s+over|splashed\s+across|soaked\s+in\s+wine|shattered\s+on)"
    r")\b",
    flags=re.IGNORECASE,
)
_SCREEN_INSERT_RE = re.compile(
    r"\b(phone\s+screen|smartphone\s+screen|unread\s+message|message\s+bubbles?|sms|text\s+message|chat\s+thread|"
    r"notification\s+banner|scrolling\s+(?:rapidly\s+)?(?:past\s+)?(?:unread\s+)?messages?|lock\s+screen|power\s+button.{0,40}screen)\b",
    flags=re.IGNORECASE,
)


_US_ACCENT_META_RE = re.compile(
    r"\b("
    r"american(?:\s+english)?|u\.s\.(?:\s+english)?|us\s+english|en-us|"
    r"manhattan|new\s+york|california|chicago|boston|midwest|"
    r"east\s+coast|mid[\s-]atlantic|west\s+coast|new\s+england|southern"
    r")\b",
    flags=re.IGNORECASE,
)


def _infer_voice_accent_from_meta(spk_meta: dict[str, Any]) -> str:
    """Infer deterministic accent lock from CharacterSpec metadata when voice_profile is omitted."""
    explicit = str(spk_meta.get("voice_profile") or spk_meta.get("voice_accent_lock") or "").strip()
    if explicit:
        return explicit
    blob = " ".join(
        str(spk_meta.get(k) or "")
        for k in (
            "appearance",
            "visual_anchor",
            "visual_description",
            "description",
            "notes",
            "nationality",
            "accent",
            "role",
            "background",
            "origin",
            "region",
            "dialect",
        )
    ).lower()
    if _US_ACCENT_META_RE.search(blob):
        return "Standard American English (en-US), natural grounded cadence — zero British/RP accent drift"
    if re.search(r"\b(british|london|english\s+rp|u\.k\.|en-gb)\b", blob):
        return "Standard British English (en-GB), natural grounded cadence — zero accent drift"
    return ""


def lint_storyboard_start_frame_prompt(
    prompt_text: str,
    *,
    shot_id: str = "",
) -> list[str]:
    """Detect mid-action / post-action storyboard opening frames that freeze image-to-video motion.

    Image-to-video models need the `t=0` pre-action start pose (e.g. hand gripping full glass
    on table before the throw; coat still on Daniel's shoulders before draping), NOT a mid-air
    frozen splash or already-completed action.
    """
    txt = str(prompt_text or "")
    m = _MID_ACTION_START_FRAME_RE.search(txt)
    if not m:
        return []
    prefix = f"[{shot_id}] " if shot_id else ""
    return [
        f"PRE_ACTION_START_FRAME_VIOLATION: {prefix}Storyboard start-frame depicts mid/post-action state "
        f"('{m.group(0)}'). Draw the pre-action t=0 start pose instead so the I2V model performs the real motion."
    ]


def audit_reverse_shot_location_refs(
    compiled_shots: list[dict[str, Any]],
) -> dict[str, Any]:
    """Detect 180-degree reverse-shot pairs sharing the same single location ref image.

    When Shot A and Shot B in the same scene declare different `reverse_shot_background_lock`
    backgrounds (e.g. 'dark brownstone facade' vs 'glowing restaurant windows') yet attach the
    identical location ref image (`REF_*LOC*`), image-conditioned generators copy the same facade
    behind both characters, breaking 180-degree spatial continuity.
    """
    conflicts: list[dict[str, Any]] = []
    loc_pat = re.compile(r"(?:^|[_/-])(loc|location|bg|set|ext|int)(?:[_.-]|$)", re.IGNORECASE)

    def _loc_refs(entry: dict[str, Any]) -> set[str]:
        raw_paths = entry.get("visible_reference_paths") or entry.get("reference_paths") or []
        out: set[str] = set()
        for rp in raw_paths:
            name = Path(str(rp)).name
            if loc_pat.search(name):
                out.add(name)
        return out

    for prev, cur in zip(compiled_shots, compiled_shots[1:]):
        sc_a = str(prev.get("scene_id") or "")
        sc_b = str(cur.get("scene_id") or "")
        if not sc_a or sc_a != sc_b:
            continue
        bg_a = str(prev.get("reverse_shot_background_lock") or "").strip().lower()
        bg_b = str(cur.get("reverse_shot_background_lock") or "").strip().lower()
        if not bg_a or not bg_b or bg_a == bg_b:
            continue
        shared = sorted(_loc_refs(prev) & _loc_refs(cur))
        if shared:
            conflicts.append(
                {
                    "scene_id": sc_a,
                    "shot_a": str(prev.get("shot_id") or ""),
                    "shot_b": str(cur.get("shot_id") or ""),
                    "shared_location_refs": shared,
                    "bg_lock_a": str(prev.get("reverse_shot_background_lock") or ""),
                    "bg_lock_b": str(cur.get("reverse_shot_background_lock") or ""),
                    "code": "SHARED_LOCATION_REF_ON_REVERSE_SHOT",
                    "reason": (
                        f"Reverse-shot pair {prev.get('shot_id')} <-> {cur.get('shot_id')} declares distinct "
                        f"backgrounds but attaches identical location ref(s) {shared}, risking duplicated backdrop."
                    ),
                }
            )

    codes = ["SHARED_LOCATION_REF_ON_REVERSE_SHOT"] if conflicts else []
    return {
        "ok": len(conflicts) == 0,
        "status": "FAIL" if conflicts else "PASS",
        "issue_codes": codes,
        "conflicts": conflicts,
    }


def _strip_zero_extra_directives(text: str) -> tuple[str, bool]:
    if not text:
        return text, False
    cleaned, n = _ZERO_EXTRA_RE.subn("", text)
    if n:
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.;")
    return cleaned, n > 0


def _resolve_facs_level(emotion_intensity: float, explicit_level: int | None = None) -> int:
    if explicit_level is not None:
        return max(1, min(5, int(explicit_level)))
    val = float(emotion_intensity)
    if val <= 0.25:
        return 1
    if val <= 0.45:
        return 2
    if val <= 0.65:
        return 3
    if val <= 0.85:
        return 4
    return 5


def resolve_facs_directive(
    emotion: str,
    emotion_intensity: float,
    *,
    visible_characters: Sequence[str] | None = None,
    explicit_level: int | None = None,
) -> dict[str, Any]:
    """Resolve 2D valence-aware FACS acting directive & negative constraints.

    Prevents FACS valence-blindness (never injecting crying/tears/AU1+AU4 into
    object inserts, icy authority, smug arrogance, warm tenderness, or stunned shock;
    moist eyes / single tear unlocks ONLY for GRIEF_VULNERABILITY at intensity >= 4).
    """
    level = _resolve_facs_level(emotion_intensity, explicit_level)
    vis = [str(c).strip() for c in (visible_characters or ()) if str(c).strip()]
    if not vis:
        return {
            "valence": "NONE",
            "level": level,
            "facs_level": level,
            "omitted": True,
            "label": "No Human Face in Frame (FACS Omitted)",
            "directive": "No human face in frame — FACS facial directives omitted.",
            "negatives": [],
        }

    norm_emo = re.sub(r"[\s\-]+", "_", str(emotion or "").strip().lower()).strip("_")
    valence = _EMOTION_TO_VALENCE.get(norm_emo)
    if valence is None:
        mapped_key = resolve_emotion_profile_key(norm_emo)
        valence = _EMOTION_TO_VALENCE.get(mapped_key, "ICY_AUTHORITY")

    v_prof = FACS_VALENCE_PROFILES[valence]
    label = f"Level {level}/5 ({v_prof['label_suffix']})"

    if valence == "GRIEF_VULNERABILITY":
        if level <= 2:
            directive = str(v_prof["low_directive_template"]).format(level=level)
            negatives = list(v_prof["low_negatives"])
        elif level == 3:
            directive = str(v_prof["mid_directive_template"]).format(level=level)
            negatives = list(v_prof["mid_negatives"])
        else:
            directive = str(v_prof["high_directive_template"]).format(level=level)
            negatives = list(v_prof["high_negatives"])
    else:
        directive = str(v_prof["directive_template"]).format(level=level)
        negatives = list(v_prof["negatives"])

    return {
        "valence": valence,
        "level": level,
        "facs_level": level,
        "omitted": False,
        "label": label,
        "directive": directive,
        "negatives": negatives,
    }


def detect_screen_insert_route(
    *,
    visible_characters: list[str],
    story_beat: str,
    scene_context: str,
    acting_direction: str = "",
    prop_state: list[str] | None = None,
) -> tuple[str, str]:
    """Classify whether a shot should route to crisp Pillow/FFmpeg `screen_inserts.py` instead of raw AI text."""
    blob = " ".join([story_beat or "", scene_context or "", acting_direction or "", " ".join(prop_state or [])])
    m = _SCREEN_INSERT_RE.search(blob)
    if m and not visible_characters:
        return (
            "screen_insert",
            f"SCREEN_INSERT_ROUTE_RECOMMENDED: Macro/insert shot references '{m.group(0)}' with zero human faces; "
            "render clean UI via studio/screen_inserts.py to prevent AI gibberish text or inverted screen-off wallpaper.",
        )
    return "ai_video", ""


def lint_prompt_contradictions(
    sections: dict[str, str],
    *,
    facs_intensity_level: int = 3,
    excluded_character_ids: list[str] | None = None,
    has_dialogue: bool = False,
    voice_accent_lock: str | None = None,
    require_voice_accent_lock: bool = False,
) -> list[str]:
    """Detect cross-section semantic contradictions that cause video models to hallucinate inverted visuals."""
    issues: list[str] = []
    s1 = sections.get("1_SCENE_CONTEXT", "")
    s3 = sections.get("3_COSTUME_AND_PROP_CONTINUITY", "")
    s9 = sections.get("9_ACTING_AND_EMOTIONAL_DIRECTION", "")
    s10 = sections.get("10_EXACT_DIALOGUE", "")
    s11 = sections.get("11_AUDIO_GENERATION_POLICY", "")

    # 1. Screen-dark action contradicted by rich scene reflection / bright screen phrasing in S1
    if _SCREEN_DARK_ACTION_RE.search(s9) and _SCREEN_BRIGHT_TRIGGER_RE.search(s1):
        issues.append(
            "PROMPT_CONTRADICTION:SCREEN_DARK_VS_REFLECTION_CONFLICT — "
            "[9_ACTING] demands screen turning off/dark while [1_SCENE_CONTEXT] describes bright/reflected scenery on glass "
            "(risk of model illuminating screen with wallpaper instead of going black)."
        )

    # 2. Low FACS intensity (1-2) contradicted by melodramatic crying cues
    if int(facs_intensity_level) <= 2 and _OVERACTING_CRY_RE.search(f"{s1} {s9}"):
        issues.append(
            f"PROMPT_CONTRADICTION:OVERACTING_UNDER_LOW_FACS — "
            f"FACS intensity locked at {facs_intensity_level}/5 but acting/context text requests heavy crying/sobbing."
        )

    # 3. Interior scene contradicted by outdoor rain phrasing (incl. 'rain-lit front glass' in S1 reverse-bg lock!)
    is_interior = bool(_INTERIOR_CTX_RE.search(s1)) and not bool(_EXTERIOR_CTX_RE.search(s1))
    if is_interior and _EXTERIOR_RAIN_ACTION_RE.search(f"{s1} {s3} {s9}"):
        issues.append(
            "PROMPT_CONTRADICTION:EXTERIOR_RAIN_IN_INTERIOR_SHOT — "
            "[1_SCENE_CONTEXT] is an interior scene while context/prop/acting mentions rain/rain-lit/rain-damp cues "
            "(causes video models to hallucinate rain falling indoors)."
        )

    # 4. Silent beat contradicted by active speaking verbs in acting direction
    if not has_dialogue and "[NONE" in s10 and re.search(r"\b(speaks?\s+aloud|shouts?\s+words|delivers?\s+line)\b", s9, re.I):
        issues.append(
            "PROMPT_CONTRADICTION:SPEECH_IN_SILENT_SHOT — "
            "[10_EXACT_DIALOGUE] is silent but [9_ACTING] instructs character to speak aloud."
        )

    # 5. Off-screen character IDs leaked into S1/S3/S9 (outside explicit exclusion note in S2)
    s2 = sections.get("2_CHARACTER_REFERENCE_SPEC", "")
    for exc_id in excluded_character_ids or []:
        tok = str(exc_id).strip()
        if len(tok) < 3:
            continue
        # If an age-variant of the same character (e.g. MARGOT_CHILD -> "Young Margot") is visible in S2,
        # ignore "Young <tok>" references so flashback child versions never false-positive as the adult offscreen ID.
        scan_blob = f"{s1} {s3} {s9}"
        if re.search(rf"\b{re.escape(tok)}_CHILD\b", s2, flags=re.IGNORECASE):
            scan_blob = re.sub(rf"\bYoung\s+{re.escape(tok)}\b", "Young child", scan_blob, flags=re.IGNORECASE)
        if re.search(rf"\b{re.escape(tok)}\b", scan_blob, flags=re.IGNORECASE):
            issues.append(
                f"PROMPT_CONTRADICTION:OFFSCREEN_CHARACTER_LEAK — "
                f"excluded off-screen character '{tok}' appears in scene/costume/acting text."
            )

    # 6. Dialogue shot missing explicit voice accent lock (causes random US/British accent flips across takes)
    if require_voice_accent_lock and has_dialogue:
        eff_lock = str(voice_accent_lock or "").strip()
        if not eff_lock and "Voice Accent & Timbre Lock:" not in s11:
            issues.append(
                "PROMPT_CONTRADICTION:MISSING_VOICE_ACCENT_LOCK — "
                "Dialogue shot has no voice_accent_lock / CharacterSpec.voice_profile; video model will drift accents."
            )

    return issues


_TRIM_DANGLING_WORDS: frozenset[str] = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "of", "in", "into", "on", "onto",
        "at", "to", "for", "from", "by", "with", "without", "as", "that", "which",
        "while", "against", "across", "past", "through", "near", "toward", "towards",
        "under", "over", "beside", "between", "along", "behind", "before", "after",
        "its", "their", "his", "her", "our", "my", "your", "this", "these", "those",
        "softening", "wearing", "holding", "carrying", "showing", "keeping",
        "overlooking", "clutching", "reading", "preserving", "settling", "framing",
        "carving", "separating", "sweeping", "gliding", "turning", "looking",
        "resting", "leaning", "staring", "watching", "standing", "sitting", "bearing",
        "balanced", "charcoal", "crisp", "frosted", "burgundy", "warm", "cold",
        "dark", "deep", "soft", "quiet", "single", "clean", "sharp", "unwavering",
        "motionless", "subtle", "gentle", "heavy", "wide", "fresh", "worn",
        "golden", "amber", "crimson", "navy", "silver", "brass", "wooden",
        "leather", "linen", "wool", "steel", "glass", "white", "black", "gray",
        "slate", "indigo", "mahogany", "walnut", "oak", "maple", "stoneware",
        "tarnished", "chipped", "dented", "steaming", "glowing", "horizontal",
        "freezing", "blinding", "swirling", "natural", "slight", "tiny", "tall",
        "narrow", "long", "plain", "rich", "bright", "dim", "pale", "neat",
        "unbuttoned", "rolled", "tailored", "structured", "weathered", "vintage",
        "antique", "yellowed", "handwritten", "printed", "bold", "flat", "wet",
    }
)
_MULTI_STATE_WARDROBE_SPLIT_RE = re.compile(
    r";\s*(?:State\s+[A-D]\b|wearing\b)|,\s*wearing\b",
    flags=re.IGNORECASE,
)
_MULTI_STATE_DUMP_RE = re.compile(r"\bState\s+[A-D]\s*\([^)]*\)\s*:", flags=re.IGNORECASE)
_INTERIOR_FURNITURE_LEAK_RE = re.compile(
    r"\b(polished\s+table\s+edge|warm\s+sconce\s+bokeh|warm\s+practical\s+ceiling/sconce\s+pools)\b",
    flags=re.IGNORECASE,
)
_DANGLING_SENTENCE_END_RE = re.compile(
    r"(?:"
    r"\b(?:in|into|with|from|toward|towards|against|onto|of|overlooking|clutching|reading|preserving|unwavering|frosted|charcoal|burgundy|crisp|dark-green|red-brick|snow-damp|flour-dusted)\."
    r"|\b(?:a|an|the)\s+(?:balanced|motionless|subtle|quiet|clean|warm|dark|soft|sharp)\."
    r"|\b[A-Za-z]+['’]s\."
    r")(?:\s|$)",
    flags=re.IGNORECASE,
)
_DUPLICATE_KEY_TYPO_RE = re.compile(r"\bkey\s+key\b", flags=re.IGNORECASE)
_PORTRAIT_ANATOMY_LEAK_RE = re.compile(
    r"\b(sculptural\s+cheekbones|intensity\s+to\s+the\s+eyes|shadow\s+cheek|eyes\s+and\s+micro-expressions)\b",
    flags=re.IGNORECASE,
)
# Match paired single quotes (diegetic text like 'N. HALE — CHAIRMAN' or list tags ['DL001']) without matching contractions/possessives (Marta's, don't, SERVANTS')
_PAIRED_SINGLE_QUOTE_RE = re.compile(r"(?:(?<=[\s(\[])|^)'|'(?=\s|[.,;:!?\)\]]|$)")
_FEET_INCHES_RE = re.compile(r"\b\d+'\d{1,2}\"")


def _scan_single_quote_spans(text: str) -> tuple[list[int], bool]:
    """Scan single-quote delimiters while ignoring contractions and plural possessives (e.g. SERVANTS' DORMITORY)."""
    s = _FEET_INCHES_RE.sub("", str(text or ""))
    in_quote = False
    positions: list[int] = []
    n = len(s)
    for i, ch in enumerate(s):
        if ch != "'":
            continue
        prev_ch = s[i - 1] if i > 0 else ""
        next_ch = s[i + 1] if i + 1 < n else ""
        is_open_ctx = (i == 0) or (prev_ch in " \t\n\r([")
        is_close_ctx = (i + 1 == n) or (next_ch in " \t\n\r.,;:!?)]")
        if not in_quote:
            if is_open_ctx:
                in_quote = True
                positions.append(i)
            # Word-preceded apostrophes outside quotes (Marta's, don't, SERVANTS' DORMITORY) are possessives/contractions.
        else:
            if is_close_ctx:
                # Inside a quoted phrase, allow mid-phrase plural possessives (e.g. 'the servants' quarters')
                if prev_ch in "sS" and next_ch in " \t" and i + 2 < n and s[i + 2].isalnum():
                    if re.search(r"'(?=\s|[.,;:!?\)\]]|$)", s[i + 1 :]):
                        continue
                in_quote = False
                positions.append(i)
    return positions, in_quote


def _has_unclosed_quote(text: str) -> bool:
    """Return True if text has unbalanced double quotes or unpaired diegetic single quotes."""
    s = _FEET_INCHES_RE.sub("", str(text or ""))
    if s.count('"') % 2 != 0:
        return True
    _, in_single_quote = _scan_single_quote_spans(s)
    return in_single_quote


def _strip_multi_state_wardrobe(desc: str) -> str:
    """Return clean facial/hair/age identity anchor without multi-state wardrobe tails."""
    txt = str(desc or "").strip()
    if not txt:
        return ""
    parts = _MULTI_STATE_WARDROBE_SPLIT_RE.split(txt, maxsplit=1)
    cleaned = parts[0].strip().rstrip(" ,;:-")
    return cleaned or txt


def _balance_parentheses_cleanly(text: str) -> str:
    """Drop any trailing unclosed parenthetical or unclosed quote fragment cleanly."""
    s = str(text or "").strip()
    while s.count("(") > s.count(")"):
        idx = s.rfind("(")
        if idx < 0:
            break
        s = s[:idx].rstrip(" ,;:-")
    while s.count(")") > s.count("("):
        idx = s.rfind(")")
        if idx < 0:
            break
        s = (s[:idx] + s[idx + 1 :]).strip()
    if s.count('"') % 2 != 0:
        idx = s.rfind('"')
        if idx >= 0:
            s = s[:idx].rstrip(" ,;:-")
    sq_positions, in_sq = _scan_single_quote_spans(s)
    if in_sq and sq_positions:
        idx = sq_positions[-1]
        s = s[:idx].rstrip(" ,;:-")
    return s


def _is_dangling_tail_token(tok: str) -> bool:
    core = tok.rstrip(".,;:!?\"'").lower()
    if not core:
        return True
    if core in _TRIM_DANGLING_WORDS:
        return True
    if core.endswith("'s") or core.endswith("’s") or core.endswith("s'"):
        return True
    # Hyphenated compound adjectives (e.g. dark-green, red-brick, snow-damp) shouldn't terminate a cut
    if "-" in core and any(
        core.startswith(p)
        for p in ("dark-", "light-", "red-", "snow-", "flour-", "hand-", "warm-", "cold-", "soft-", "deep-", "steel-", "glass-", "salt-", "navy-", "brass-", "chrome-", "oak-", "wood-")
    ):
        return True
    return False


def _trim_words(text: str, max_words: int) -> str:
    """Grammar-, quote-, clause-boundary-, and parenthesis-safe word budget trimmer."""
    words = str(text or "").split()
    if len(words) <= max_words:
        return " ".join(words)

    cut = max_words
    cand = " ".join(words[:cut])

    # 1. Never cut inside open parentheses or open diegetic quotes: allow up to +8 words to close cleanly
    if cand.count("(") > cand.count(")") or _has_unclosed_quote(cand):
        for extra in range(1, min(9, len(words) - cut + 1)):
            probe = " ".join(words[: cut + extra])
            if probe.count("(") == probe.count(")") and not _has_unclosed_quote(probe):
                cut = cut + extra
                break

    # 2. Prefer a clean natural sentence/semicolon/comma clause boundary near `cut`
    lo_sent = max(3, max_words // 2)
    hi_sent = min(len(words), cut + 4)
    best_boundary: int | None = None
    # Prefer sentence/semicolon first
    for i in range(hi_sent - 1, lo_sent - 1, -1):
        if words[i].endswith((".", "!", "?", ";")):
            probe = " ".join(words[: i + 1])
            if probe.count("(") == probe.count(")") and not _has_unclosed_quote(probe):
                best_boundary = i + 1
                break
    # Fallback to comma boundary if no sentence/semicolon near target
    if best_boundary is None:
        lo_comma = max(3, int(max_words * 0.55))
        for i in range(min(len(words), cut + 3) - 1, lo_comma - 1, -1):
            if words[i].endswith(","):
                probe = " ".join(words[: i + 1]).rstrip(",")
                if (
                    probe.count("(") == probe.count(")")
                    and not _has_unclosed_quote(probe)
                    and not _is_dangling_tail_token(words[i])
                ):
                    best_boundary = i + 1
                    break

    if best_boundary is not None:
        cut = best_boundary

    sel = list(words[:cut])
    trimmed = _balance_parentheses_cleanly(" ".join(sel))
    sel = trimmed.split()
    while len(sel) > 2 and _is_dangling_tail_token(sel[-1]):
        sel.pop()
    out = _balance_parentheses_cleanly(" ".join(sel)).rstrip(" ,;:-")
    if not out:
        return ""
    return out if out.endswith((".", "!", "?")) else (out + ".")


def lint_compiled_full_prompt(
    full_prompt: str,
    *,
    is_interior: bool = True,
    has_visible_faces: bool = True,
) -> list[str]:
    """Post-compaction syntax & contradiction guard running AFTER `_build_compact_muse_full_prompt()`."""
    issues: list[str] = []
    txt = str(full_prompt or "")
    if txt.count("(") != txt.count(")"):
        issues.append(
            f"PROMPT_SYNTAX:UNBALANCED_PARENTHESES — full_prompt has {txt.count('(')} '(' vs {txt.count(')')} ')'."
        )
    # Exclude verbatim contract dialogue line (`[10_EXACT_DIALOGUE] ...`) from unbalanced-quote check so
    # multi-shot read-aloud letters/documents (opening '"' in shot A, closing '"' in shot B) do not false-positive.
    quote_scan_txt = re.sub(r"^\[10_EXACT_DIALOGUE\][^\n]*$", "", txt, flags=re.MULTILINE)
    if _has_unclosed_quote(quote_scan_txt):
        issues.append(
            "PROMPT_SYNTAX:UNCLOSED_QUOTE — full_prompt has an unclosed single or double quote (likely sliced diegetic text)."
        )
    if _DUPLICATE_KEY_TYPO_RE.search(txt):
        issues.append(
            "PROMPT_SYNTAX:DUPLICATE_KEY_TYPO — full_prompt contains duplicate 'key key' wording."
        )
    non_dialogue_txt = re.sub(r'"[^"]*"', '""', txt)
    m_end = _DANGLING_SENTENCE_END_RE.search(non_dialogue_txt)
    if m_end:
        issues.append(
            f"PROMPT_SYNTAX:TRUNCATED_CLAUSE — full_prompt terminates awkwardly at '{m_end.group(0).strip()}'."
        )
    if len(_MULTI_STATE_DUMP_RE.findall(txt)) >= 2:
        issues.append(
            "PROMPT_CONTRADICTION:MULTI_STATE_WARDROBE_DUMP — multiple 'State A/B/C' wardrobe blocks leaked into one prompt."
        )
    if not is_interior:
        m_int = _INTERIOR_FURNITURE_LEAK_RE.search(txt)
        if m_int:
            issues.append(
                f"PROMPT_CONTRADICTION:INTERIOR_PROPS_IN_EXTERIOR_SHOT — exterior prompt contains interior cue '{m_int.group(0)}'."
            )
    if not has_visible_faces:
        m_face = _PORTRAIT_ANATOMY_LEAK_RE.search(txt)
        if m_face:
            issues.append(
                f"PROMPT_CONTRADICTION:PORTRAIT_LIGHTING_ON_ZERO_FACE_SHOT — zero-face shot contains portrait cue '{m_face.group(0)}'."
            )
    return issues


def _strip_embedded_boilerplate(text: str) -> str:
    """Remove duplicated inline audio/wardrobe/color boilerplate when compacting Muse prompts."""
    if not text:
        return ""
    cleaned = re.sub(r"\bAMBIENT\s+AUDIO:\s*.*$", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bExternal\s+voice-over\s+track\s+overlaid\s+in\s+post-production[^.]*\.", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bWardrobe:\s*[^.]*\.", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bColor\s+palette:\s*[^.]*\.", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bSOLO\s+FOREGROUND\s+SUBJECT\s+ONLY:\s*[^.]*\.", "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


_FRAMING_NATURAL_MAP: dict[str, str] = {
    "extreme_wide": "extreme wide shot",
    "wide": "wide shot",
    "wide_shot": "wide shot",
    "full_shot": "full shot",
    "medium_wide": "medium wide shot",
    "medium_wide_shot": "medium wide shot",
    "two_shot": "two-shot",
    "three_shot": "three-shot",
    "medium": "medium shot",
    "medium_shot": "medium shot",
    "medium_close_up": "medium close-up",
    "close_up": "close-up",
    "tight_close_up": "tight close-up",
    "extreme_close_up": "extreme close-up",
    "over_the_shoulder": "over-the-shoulder shot",
    "overhead_wide": "overhead wide shot",
    "insert": "macro insert",
}

_DIRECTION_NATURAL_MAP: dict[str, str] = {
    "forward_z": "forward",
    "backward_z": "backward",
    "left_x": "leftward",
    "right_x": "rightward",
    "lateral_x": "sideways",
    "vertical_up_y": "straight upward",
    "vertical_down_y": "straight downward",
    "curved_arc": "curved horizontal arc",
    "orbit_partial": "partial orbital sweep",
    "orbit_180": "180-degree orbital reversal",
    "orbit_360": "full 360-degree orbit",
    "roll_z": "gentle Dutch horizon roll",
    "optical_in": "inward optical zoom",
    "optical_out": "outward optical zoom",
    "optical_in_fast": "rapid inward optical snap zoom",
    "counter_dolly_back_zoom_in": "backward dolly paired with inward zoom",
    "counter_dolly_forward_zoom_out": "forward dolly paired with outward zoom",
    "pan_horizontal": "horizontal pan",
    "pan_horizontal_fast": "brisk horizontal pan",
    "whip_horizontal": "horizontal whip pan",
    "whip_vertical": "vertical whip tilt",
    "tilt_up": "upward tilt",
    "tilt_down": "downward tilt",
    "focus_shift_only": "stationary optical focus shift",
    "static": "stationary",
    "organic_micro": "subtle weighted handheld breathing",
    "handheld_dynamic": "urgent handheld motion",
    "stabilized_follow": "smooth stabilized follow",
    "stabilized_track": "stabilized gimbal tracking",
    "gentle_drift": "gentle weightless drift",
    "subtle_arc_or_push": "subtle over-the-shoulder glide",
    "follow_subject": "following behind subject",
    "lead_subject": "leading ahead of subject",
    "crane_up_back": "rising upward and back",
    "crane_down_in": "descending gracefully downward",
    "jib_arc_up": "rising smoothly over foreground",
    "boom_up": "diagonal upward boom rise",
    "boom_down": "diagonal downward boom descent",
    "down_z_overhead": "top-down vertical descent",
    "fpv_swoop_dive": "high-speed exterior aerial swoop",
    "snorricam_subject_lock": "chest-mounted subject lock",
    "forward_or_lateral_low": "low-angle upward glide",
    "forward_or_lateral_high": "elevated downward glide",
    "static_or_subtle_push": "deep-plane focus transition",
    "edit_whip_horizontal": "editorial horizontal whip transition",
    "matched_vector": "matched directional motion vector",
    "lateral_wipe": "foreground lateral wipe",
    "action_cut": "motion-matched action cut",
}

_SPEED_NATURAL_MAP: dict[str, str] = {
    "static": "completely motionless",
    "linear": "at a steady linear pace",
    "ease_in": "with a gentle easing start",
    "ease_out": "with a calm easing settle",
    "ease_in_out": "at a smooth, eased pace",
    "whip_fast": "with crisp high-velocity punctuation",
    "handheld_organic": "with organic weighted human cadence",
}


def _humanize_framing(token: str) -> str:
    norm = re.sub(r"[\s\-]+", "_", str(token or "").strip().lower()).strip("_")
    if norm in _FRAMING_NATURAL_MAP:
        return _FRAMING_NATURAL_MAP[norm]
    return re.sub(r"[_\-]+", " ", str(token or "medium shot")).strip()


def _humanize_direction(token: str) -> str:
    norm = re.sub(r"[\s\-]+", "_", str(token or "").strip().lower()).strip("_")
    if norm in _DIRECTION_NATURAL_MAP:
        return _DIRECTION_NATURAL_MAP[norm]
    return re.sub(r"[_\-]+", " ", str(token or "smooth motion")).strip()


def _humanize_token(token: str) -> str:
    return re.sub(r"[_\-]+", " ", str(token or "")).strip()


_COMPACT_DANGLING_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "to",
        "toward",
        "towards",
        "with",
        "on",
        "in",
        "of",
        "and",
        "or",
        "from",
        "at",
        "by",
        "for",
        "as",
        "while",
        "into",
        "past",
        "across",
        "through",
        "behind",
        "around",
        "under",
        "over",
        "along",
        "against",
        "so",
        "that",
        "which",
        "their",
        "its",
    }
)

_COMPACT_SPEED_WORD: dict[str, str] = {
    "static": "motionless",
    "linear": "steadily",
    "ease_in": "gently",
    "ease_out": "calmly",
    "ease_in_out": "smoothly",
    "whip_fast": "swiftly",
    "handheld_organic": "organically",
}


def _clean_compact_phrase(text: str, max_words: int) -> str:
    return _trim_words(text, max_words).rstrip(" ,;:-.")


def _resolve_lateral_camera_side(shot: CinematicShotSpec) -> str:
    """Resolve physical lateral camera travel side ('right' or 'left') in 2D screen coordinates."""
    mid = str(shot.camera_movement.movement_id or "").strip().lower()
    direction = str(shot.camera_movement.direction or "").strip().lower()
    screen_dir = str(shot.camera_continuity.screen_direction or "").strip().lower()
    if mid in {"truck_left", "micro_slider_left"} or direction == "left_x" or "left" in direction:
        return "left"
    if mid in {"truck_right", "micro_slider_right"} or direction == "right_x" or "right" in direction:
        return "right"
    if screen_dir == "right_to_left":
        return "left"
    return "right"


def compile_screenspace_parallax_clause(
    shot: CinematicShotSpec,
    *,
    compact: bool = False,
) -> str:
    """Compile concise 2D screen-space parallax, true-reveal, anti-occlusion & Frame-0 lock guidance for I2V models.

    Empirically tuned for image-to-video engines (Meta Muse / Gemini Omni 1.2):
    - Uses 2D screen-space directions (`camera-right` / `screen-left`, `camera-left` / `screen-right`)
      instead of unreadable 3D world vectors (`dx=...`, `dy=...`).
    - Enforces True Reveal (foreground edge clears OUT of frame, never crossing character faces or
      spawning duplicate foreground pillars).
    - Preserves exact Frame-0 start framing/scale without verbose multi-timestamp `%` schedules that
      trigger unwanted Frame-0 crop-in.
    """
    cm = shot.camera_movement
    mid = str(cm.movement_id or "locked_off_static").strip().lower()
    cam_side = _resolve_lateral_camera_side(shot)
    bg_drift = "screen-left" if cam_side == "right" else "screen-right"
    fg_edge = "left edge" if cam_side == "right" else "right edge"

    if mid == "foreground_reveal":
        if compact:
            return (
                f"Preserve Frame-0 scale; dolly camera-{cam_side} so foreground {fg_edge} clears {bg_drift} "
                f"out of frame while background shifts {bg_drift} in 3D parallax; faces clear, no extra pillars, no pan/tilt/zoom."
            )
        return (
            f"Preserve exact Frame-0 framing and scale. Camera dollies smoothly camera-{cam_side} so the soft-focus "
            f"foreground {fg_edge} clears steadily {bg_drift} out of frame (true reveal) while background architecture "
            f"shifts gently {bg_drift} for true 3D parallax; keep character faces unobstructed, never spawn a second "
            f"foreground column, strictly no pan, no tilt, no zoom."
        )

    if mid == "through_opening_push":
        if compact:
            return (
                "Preserve Frame-0 scale; glide straight forward so opening edges clear outward screen-left and "
                "screen-right while background expands in 3D parallax; faces clear, no pan/tilt/zoom."
            )
        return (
            "Preserve exact Frame-0 framing and scale. Camera glides straight forward through the open aperture so "
            "foreground frame edges clear smoothly outward past screen-left and screen-right while interior background "
            "expands in true 3D parallax; keep character faces unobstructed, strictly no pan, no tilt, no zoom."
        )

    if mid == "depth_reveal":
        if compact:
            return (
                "Preserve Frame-0 framing; hold foreground edge clear of faces while background depth sharpens "
                "cleanly; zero extra foreground objects, no pan/tilt/zoom drift."
            )
        return (
            "Preserve exact Frame-0 framing and scale. Keep foreground edge completely clear of character faces while "
            "optical clarity shifts smoothly onto the deeper background plane; never add duplicate foreground columns, "
            "strictly no unintended pan, tilt, or zoom drift."
        )

    if mid in {
        "truck_right",
        "truck_left",
        "micro_slider_right",
        "micro_slider_left",
        "parallax_movement",
        "tracking_sideways",
        "over_the_shoulder_tracking",
        "vehicle_tracking",
    }:
        if compact:
            return (
                f"Preserve Frame-0 scale; glide camera-{cam_side} so foreground drifts {bg_drift} faster than "
                f"background shifting {bg_drift} in 3D parallax; faces clear, no extra columns, no pan/tilt/zoom."
            )
        return (
            f"Preserve exact Frame-0 framing and scale. Camera glides smoothly camera-{cam_side} so near foreground "
            f"elements drift {bg_drift} faster than the distant background shifting gently {bg_drift} for authentic "
            f"3D parallax; keep character faces unobstructed, never spawn duplicate foreground objects, strictly no pan, "
            f"no tilt, no zoom."
        )

    if mid in {
        "slow_push_in",
        "dolly_in",
        "push_in_to_close_up",
        "tracking_forward",
        "tracking_follow",
        "drone_push_in",
        "pov_walking",
        "low_angle_tracking",
        "high_angle_tracking",
        "steadicam_follow",
        "gimbal_tracking",
        "hyperlapse",
    }:
        if compact:
            return (
                "Preserve Frame-0 start scale; glide straight forward so foreground edges clear outward and "
                "background expands gently in 3D parallax; faces clear, no sudden crop-in, no pan/tilt."
            )
        return (
            "Preserve exact Frame-0 start framing and scale. Camera glides steadily forward so foreground edges clear "
            "outward toward screen-left and screen-right while background walls expand gently in true 3D parallax; "
            "keep character faces unobstructed, zero sudden Frame-0 crop-in, no unintended pan or tilt."
        )

    if mid in {
        "dolly_out",
        "slow_pull_back",
        "pull_back_reveal",
        "tracking_backward",
        "tracking_lead",
        "drone_pull_back",
        "drone_fly_over",
    }:
        if compact:
            return (
                "Preserve Frame-0 start scale; glide straight backward so background contracts smoothly inward "
                "in 3D parallax; faces clear, no sudden jump, no pan/tilt."
            )
        return (
            "Preserve exact Frame-0 start framing and scale. Camera glides smoothly backward so surrounding room "
            "architecture contracts gently inward with natural 3D parallax; keep character faces unobstructed, "
            "zero sudden framing jump, no unintended pan or tilt."
        )

    if mid in {"arc_shot", "partial_orbit", "orbit_180", "orbit_360", "circular_tracking", "rotational_reveal"}:
        if compact:
            return (
                f"Preserve Frame-0 subject scale; background sweeps {bg_drift} in smooth 3D orbital parallax "
                "while faces stay unobstructed; no zoom jump or extra foreground pillars."
            )
        return (
            f"Preserve exact Frame-0 subject scale and framing. Background walls sweep steadily {bg_drift} in "
            "coherent 3D orbital parallax while keeping character faces centered and unobstructed; zero zoom jumps "
            "or unscripted foreground pillars."
        )

    if mid in {"slow_pan", "fast_pan", "whip_pan", "pan_reveal"}:
        if compact:
            return (
                f"Preserve Frame-0 scale; pan smoothly on tripod so background sweeps {bg_drift} across screen "
                "without zoom or vertical tilt drift; faces unobstructed."
            )
        return (
            f"Preserve exact Frame-0 scale. Rotate smoothly horizontally on a fixed tripod axis so background "
            f"sweeps cleanly {bg_drift} across screen with level horizon; keep faces unobstructed, strictly no zoom "
            "or vertical tilt drift."
        )

    if mid in {"tilt_up", "tilt_down", "whip_tilt", "tilt_reveal"}:
        vert_bg = "screen-downward" if "up" in mid else "screen-upward"
        if compact:
            return (
                f"Preserve Frame-0 scale; tilt smoothly vertically so background glides {vert_bg} without "
                "horizontal pan or zoom drift; faces unobstructed."
            )
        return (
            f"Preserve exact Frame-0 scale. Tilt smoothly vertically on a fixed tripod axis so background glides "
            f"steadily {vert_bg}; keep faces unobstructed, strictly no horizontal pan or zoom drift."
        )

    if mid in {"pedestal_up", "crane_up", "jib_reveal", "boom_up"}:
        if compact:
            return (
                "Preserve Frame-0 framing; rise smoothly vertically so foreground clears screen-downward faster "
                "than background in 3D parallax; faces clear, no zoom drift."
            )
        return (
            "Preserve exact Frame-0 start framing. Camera rises smoothly vertically so foreground elements clear "
            "screen-downward faster than distant background in true 3D parallax; keep faces unobstructed, strictly "
            "no zoom drift."
        )

    if mid in {"pedestal_down", "crane_down", "boom_down", "overhead_drop"}:
        if compact:
            return (
                "Preserve Frame-0 framing; descend smoothly vertically so foreground clears screen-upward faster "
                "than background in 3D parallax; faces clear, no zoom drift."
            )
        return (
            "Preserve exact Frame-0 start framing. Camera descends smoothly vertically so foreground elements clear "
            "screen-upward faster than distant background in true 3D parallax; keep faces unobstructed, strictly "
            "no zoom drift."
        )

    if mid in {"locked_off_static", "rack_focus", "reveal_from_blur", "locked_timelapse"}:
        if compact:
            return (
                "Preserve exact Frame-0 framing and locked edges; strictly zero pan, zero tilt, zero zoom, "
                "zero background drift; faces unobstructed."
            )
        return (
            "Preserve exact Frame-0 framing and rock-locked screen borders throughout. Strictly zero pan, zero tilt, "
            "zero zoom, and zero foreground or background drift; keep character faces completely unobstructed."
        )

    if mid in {"dolly_zoom", "reverse_dolly_zoom"}:
        if compact:
            return (
                "Preserve Frame-0 subject screen size; only background depth compresses or recedes behind "
                "unobstructed subject; no lateral drift, no pan/tilt."
            )
        return (
            "Preserve exact Frame-0 subject screen size while only background perspective compresses or recedes "
            "smoothly behind the unobstructed subject; strictly zero lateral drift, pan, or tilt."
        )

    if mid in {"slow_zoom_in", "slow_zoom_out", "crash_zoom", "snap_zoom", "optical_zoom_reveal"}:
        if compact:
            return (
                "Preserve Frame-0 center alignment; smooth uniform optical focal change from locked tripod "
                "with zero lateral shift, no pan/tilt; faces unobstructed."
            )
        return (
            "Preserve exact Frame-0 center alignment. Perform uniform optical focal-length change from a locked "
            "stationary tripod with zero lateral camera translation, zero pan, and zero tilt; keep faces unobstructed."
        )

    if compact:
        return (
            "Preserve exact Frame-0 framing and scale; keep character faces unobstructed with coherent screen-space "
            "depth parallax and zero sudden zoom jumps."
        )
    return (
        "Preserve exact Frame-0 framing and scale. Maintain coherent screen-space depth parallax, keep character "
        "faces unobstructed, and avoid sudden zoom jumps or duplicate foreground elements."
    )


def compile_5slot_camera_clause(
    shot: CinematicShotSpec,
    *,
    duration_s: float,
    compact: bool = False,
) -> str:
    """Format ANY of the 74 registered camera movements into clean 5-slot natural cinematography prose.

    Slots covered: Camera + Movement + Speed + Framing + End.
    Guarantees zero raw enum tags (`[CAMERA_TRANSLATION]`), zero snake_case IDs, zero `->` arrows,
    and zero unsubstituted `{...}` template placeholders.
    """
    cm = shot.camera_movement
    spec = get_movement(cm.movement_id)
    visible_ids = list(shot.visible_characters)
    focus_target = shot.lens.focus_target or shot.active_speaker_id or (visible_ids[0] if visible_ids else "the subject")
    rack_from = _humanize_token(shot.lens.rack_focus_from or "foreground detail")
    rack_to = shot.lens.rack_focus_to or focus_target
    start_f = _humanize_framing(cm.start_framing or spec.default_start_framing)
    end_f = _humanize_framing(cm.end_framing or spec.default_end_framing)

    fmt_ctx = {
        "target": focus_target,
        "focus_target": focus_target,
        "start_framing": start_f,
        "end_framing": end_f,
        "rack_from": rack_from,
        "rack_to": rack_to,
        "duration_s": duration_s,
    }

    def _safe_fmt(tmpl: str, default: str) -> str:
        raw = str(tmpl or default).strip()
        try:
            out = raw.format(**fmt_ctx)
        except Exception:
            out = raw
        out = out.replace("->", "to")
        return re.sub(r"\s{2,}", " ", out).strip().rstrip(".")

    slot_cam = _safe_fmt(spec.slot_camera, "stabilized cinema rig")
    slot_mov = _safe_fmt(spec.slot_movement, f"moves cleanly in relation to {focus_target}")
    slot_spd = _safe_fmt(spec.slot_speed, _SPEED_NATURAL_MAP.get(cm.speed_profile, "at a controlled pace"))
    slot_frm = _safe_fmt(spec.slot_framing, f"from {start_f} to {end_f}")
    slot_end = _safe_fmt(spec.slot_end, f"settling steadily on {focus_target}")

    if compact:
        # Crisp natural 5-slot clause strictly < 30 words (zero snake_case IDs, zero '->' arrows, zero dangling possessives/adjectives)
        cam_short = _clean_compact_phrase(slot_cam, 4)
        mov_short = _clean_compact_phrase(slot_mov, 6)
        spd_word = _COMPACT_SPEED_WORD.get(cm.speed_profile, "smoothly")
        end_short = _clean_compact_phrase(slot_end, 6)
        framing_short = start_f if start_f == end_f else f"{start_f} to {end_f}"
        raw_compact = (
            f"Camera Movement: {spec.display_name} over {duration_s:.1f}s ({spd_word}) on {cam_short}, "
            f"{mov_short}, {framing_short}, {end_short}."
        )
        if len(raw_compact.split()) >= 30:
            end_short = _clean_compact_phrase(slot_end, 4)
            raw_compact = (
                f"Camera Movement: {spec.display_name} over {duration_s:.1f}s ({spd_word}) on {cam_short}, "
                f"{mov_short}, {framing_short}, {end_short}."
            )
        if len(raw_compact.split()) >= 30:
            raw_compact = _clean_compact_phrase(raw_compact, 28) + "."
        return raw_compact

    bg_note = _safe_fmt(cm.background_motion_expectation or spec.expected_background_motion, "")
    affordance = _safe_fmt(spec.geometric_affordance, "")
    prose = (
        f"{spec.display_name}: On a {slot_cam}, the camera {slot_mov} {slot_spd} over {duration_s:.1f}s, "
        f"{slot_frm}, {slot_end}."
    )
    if bg_note:
        prose += f" Background perspective: {bg_note}."
    if affordance:
        prose += f" Start-frame geometry: {affordance}."
    return prose


def _build_compact_muse_full_prompt(
    shot: CinematicShotSpec,
    *,
    spec_display_name: str,
    duration_s: float,
    focus_target: str,
    eff_fg: str,
    allow_clean_single: bool = False,
    eff_light_ratio: str,
    palette_hex: list[str],
    ratio_lock: str,
    raw_story_beat: str,
    raw_scene_ctx: str,
    rev_bg_lock: str,
    eff_crowd_state: str,
    visible_ids: list[str],
    excluded_ids: list[str],
    char_reg: dict[str, dict[str, Any]],
    costume_parts: list[str],
    prop_parts: list[str],
    facs_info: dict[str, Any],
    raw_acting_dir: str,
    resolved_voice_lock: str,
) -> str:
    """Build a front-loaded <300-word operational Muse prompt placing Camera + Framing/Angle + Depth + Chiaroscuro in the first 80 words."""
    ratio_tag = f", {ratio_lock}" if ratio_lock else ""
    fg_clause_lead = ""
    if eff_fg:
        fg_short = _trim_words(eff_fg, 16).rstrip(".")
        fg_clause_lead = f" 3-Layer Depth: {fg_short}."
    elif not allow_clean_single:
        fg_short = _trim_words(
            "3-layer dirty foreground silhouette framing sharp midground subject against deep background",
            16,
        ).rstrip(".")
        fg_clause_lead = f" 3-Layer Depth: {fg_short}."
    light_base = _trim_words(
        eff_light_ratio or "5:1 Chiaroscuro key-to-fill contrast with negative fill and motivated rim separation",
        15,
    ).rstrip(".")
    if "chiaroscuro" not in light_base.lower():
        light_base = f"Chiaroscuro {light_base}"
    hex_tag = f", HEX {', '.join(palette_hex[:3])}" if palette_hex else ""

    cam_clause = compile_5slot_camera_clause(shot, duration_s=duration_s, compact=True)
    lens_clean = _humanize_token(shot.lens.focal_length_feel)
    dof_clean = _humanize_token(shot.lens.depth_of_field)
    key_clean = _trim_words(_humanize_token(shot.camera_continuity.lighting_direction), 5).rstrip(".")
    key_label = key_clean if key_clean.lower().startswith("key ") else f"key {key_clean}"

    # Front-loaded high-attention visual lead (< 80 words -> guaranteed within first 80 words!)
    lead = (
        f"{cam_clause} "
        f"Shot Size & Angle: {shot.shot_size.replace('_', ' ')}, {shot.camera_level.replace('_', ' ')}{ratio_tag}, "
        f"{lens_clean} ({dof_clean} DoF, focus {focus_target})."
        f"{fg_clause_lead} "
        f"Chiaroscuro Lighting: {light_base} ({key_label}{hex_tag})."
    )
    screenspace_line = f"Screen-Space Motion: {compile_screenspace_parallax_clause(shot, compact=True)}"

    clean_ctx = _strip_embedded_boilerplate(raw_scene_ctx)
    clean_act = _strip_embedded_boilerplate(raw_acting_dir)

    # P5.5 F-C4: Ultra-terse Katz Staging directives in compact Mode A (< 18 words, zero snake_case/arrows)
    ks = dict(getattr(shot, "katz_staging", None) or {})
    katz_compact_bits: list[str] = []
    if shot.camera_continuity.staging_pattern:
        katz_compact_bits.append(f"Pattern {shot.camera_continuity.staging_pattern}")
    if shot.camera_continuity.staging_position is not None:
        katz_compact_bits.append(f"Pos {shot.camera_continuity.staging_position}")
    if shot.camera_continuity.frame_third:
        lr = _humanize_token(shot.camera_continuity.look_room_side) if shot.camera_continuity.look_room_side else "balanced"
        katz_compact_bits.append(f"{_humanize_token(shot.camera_continuity.frame_third)} (look-room {lr})")
    if shot.camera_continuity.mobile_staging:
        katz_compact_bits.append("Mobile Staging (actor depth motion on locked tripod)")
    if shot.camera_continuity.indirection_mode and shot.camera_continuity.indirection_mode != "none":
        katz_compact_bits.append(f"Indirection ({_humanize_token(shot.camera_continuity.indirection_mode)})")
    cue_short = _trim_words(str(ks.get("prompt_staging_cue") or "").replace("->", "to").strip(), 14).rstrip(".")
    if cue_short and not katz_compact_bits:
        katz_compact_bits.append(cue_short)
    elif cue_short and len(katz_compact_bits) <= 2:
        katz_compact_bits.append(_trim_words(cue_short, 10).rstrip("."))
    katz_compact = f" Katz: {'; '.join(katz_compact_bits)}." if katz_compact_bits else ""

    crowd_short = ""
    if eff_crowd_state == "empty":
        crowd_short = " Crowd Lock (empty): zero background extras."
    elif eff_crowd_state == "full_audience":
        crowd_short = " Crowd Lock (full_audience): soft-focus background audience."
    elif eff_crowd_state == "sparse_background":
        crowd_short = " Crowd Lock (sparse_background): sparse soft-focus extras."

    rev_short = f" Reverse-BG: {_trim_words(rev_bg_lock, 10)}" if rev_bg_lock else ""

    if visible_ids:
        cast_bits = []
        for cid in visible_ids:
            meta = char_reg.get(cid, {})
            raw_anc = meta.get("appearance") or meta.get("visual_anchor") or meta.get("visual_description") or f"ref [{cid}]"
            anc = _strip_multi_state_wardrobe(str(raw_anc)) if costume_parts else str(raw_anc)
            cast_bits.append(f"{cid} ({_trim_words(anc, 14).rstrip('.')})")
        cast_line = "Cast: " + "; ".join(cast_bits) + "."
        if excluded_ids:
            cast_line += f" Off-screen excluded: {', '.join(excluded_ids)}."
    else:
        cast_line = "Cast: No human faces on screen (insert/environment only)."

    wardrobe_short = (
        " Wardrobe: " + "; ".join(_trim_words(cp, 20).rstrip(".") for cp in costume_parts) + "."
        if costume_parts
        else ""
    )
    props_short = f" Props: {_trim_words(', '.join(prop_parts), 24)}" if prop_parts else ""

    if shot.active_speaker_id and shot.active_speaker_id in visible_ids:
        spk_clause = f"Speaker: ONLY {shot.active_speaker_id} speaks/moves lips."
    elif shot.active_speaker_id:
        spk_clause = f"Speaker: {shot.active_speaker_id} off-screen voice only; visible mouths closed."
    else:
        spk_clause = "Speaker: NONE (silent beat)."
    if shot.silent_characters:
        if ks.get("over_the_shoulder_occluded") or ks.get("katz_depth_staged") or shot.shot_size == "over_the_shoulder":
            spk_clause += f" Silent ({', '.join(shot.silent_characters)}): 3/4-back/shoulder-occluded, MOUTH CLOSED."
        else:
            spk_clause += f" Silent ({', '.join(shot.silent_characters)}): MOUTH CLOSED."

    dlg_txt = shot.audio.dialogue_text.strip()
    dlg_clause = (
        f'Dialogue ({shot.active_speaker_id or "SPEAKER"}): "{_trim_words(dlg_txt, 55)}"'
        if dlg_txt
        else "Dialogue: [SILENT]."
    )
    vlock_clause = f" Voice Lock: {_trim_words(resolved_voice_lock, 12)}" if resolved_voice_lock else ""
    hygiene_footer = (
        "Hygiene: Clean raw stem only — STRICTLY NO BGM, narration, secondary voices, "
        "burned-in subtitles, text overlays, or face/axis warp."
    )

    for ctx_budget, act_budget in ((32, 28), (22, 20), (14, 14), (8, 8), (0, 0)):
        ctx_part = _trim_words(clean_ctx, ctx_budget) if ctx_budget > 0 else ""
        act_part = _trim_words(clean_act, act_budget) if act_budget > 0 else "Grounded live-action performance."
        scene_block = (
            f"Scene {shot.scene_id} ({_trim_words(raw_story_beat, 16).rstrip('.')}): {ctx_part} "
            f"Axis {shot.camera_continuity.axis_side}, eyeline {shot.camera_continuity.eyeline_direction}.{katz_compact}{rev_short}{crowd_short}"
        ).strip()
        acting_block = f"Acting ({shot.emotion}): {facs_info['directive']} {act_part}".strip()
        candidate = "\n".join(
            [
                lead,
                screenspace_line,
                scene_block,
                f"{cast_line}{wardrobe_short}{props_short}".strip(),
                acting_block,
                f"{spk_clause} {dlg_clause}{vlock_clause} {hygiene_footer}".strip(),
            ]
        )
        if len(candidate.split()) < 300:
            return candidate

    fallback = "\n".join(
        [lead, screenspace_line, f"{cast_line}{katz_compact}".strip(), f"{spk_clause} {dlg_clause}", hygiene_footer]
    )
    if len(fallback.split()) >= 300:
        fallback = "\n".join([lead, screenspace_line, cast_line, f"{spk_clause} {dlg_clause}", hygiene_footer])
    if len(fallback.split()) >= 300:
        fallback = "\n".join([lead, cast_line, f"{spk_clause} {dlg_clause}", hygiene_footer])
    return fallback


_STEP3_NUM_WORDS: dict[int, str] = {
    1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
    6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
    11: "eleven", 12: "twelve",
}


def compile_pure_step3_i2v_prompt(
    *,
    movement_id: str,
    duration_sec: int,
    acting_direction: str = "",
    dialogue_text: str = "",
    active_speaker_id: str | None = None,
    visible_characters: list[str] | tuple[str, ...] | None = None,
    delivery_mode: str = "",
    voice_accent_lock: str = "",
    output_width: int = 1920,
    output_height: int = 1080,
    aspect_ratio: str = "16:9",
) -> str:
    """Compile a concise (~90-130 words) Pure Step-3 Locked-Frame I2V prompt.

    Empirically designed after live Meta Muse I2V pilot testing:
    - Strips ALL redundant Step-2 T2V/storyboard scene descriptions (`3-Layer Depth`, `EXT./INT.` storefront
      walls, `Reverse-BG`, `Katz` notation, `Off-screen excluded` cast lists, and impossible framing jumps
      like `wide shot to extreme close-up`) that cause video models to hallucinate extra foreground objects
      or insert internal hard cuts at 0.5-1.0s.
    - Locks Frame 0 identically to the single attached locked storyboard frame, specifies gentle 0%/50%/100%
      screen-space camera progression, exact micro-acting, verbatim dialogue + American accent lock,
      explicit 1920x1080 & `strictly` duration, and dry on-set ambient audio only.
    """
    mid = re.sub(r"[\s\-]+", "_", str(movement_id or "locked_off_static").strip().lower()).strip("_")
    dur_i = max(3, min(12, int(round(float(duration_sec or 6)))))
    dur_w = _STEP3_NUM_WORDS.get(dur_i, str(dur_i))

    if mid in {"locked_off_static", "locked_timelapse"}:
        cam_line = (
            "Camera (0%/50%/100%): 0% exact attached frame; 50% camera completely motionless on a heavy locked tripod "
            "with natural subject micro-motion only; 100% identical frame borders, angle, and scale as 0%, face clear, "
            "strictly zero pan, zero tilt, zero zoom, zero drift."
        )
    elif mid in {"rack_focus", "reveal_from_blur"}:
        cam_line = (
            "Camera (0%/50%/100%): 0% exact attached frame; 50% locked stationary tripod with gentle optical focus pull "
            "sharpening onto the main subject; 100% razor-sharp focus with identical frame borders as 0%, face clear, "
            "zero pan, zero tilt, zero zoom."
        )
    elif mid in {"dolly_in", "slow_push_in", "push_in_to_close_up", "through_opening_push"}:
        cam_line = (
            "Camera (0%/50%/100%): 0% exact attached frame; 50% very gentle, smooth forward dolly push-in (10-15% subtle "
            "tightening only, never jumping to close-up); 100% smoothly settled framing keeping subject clear and centered, "
            "zero cuts, zero pan, zero tilt."
        )
    elif mid in {"dolly_out", "slow_pull_back", "pull_back_reveal"}:
        cam_line = (
            "Camera (0%/50%/100%): 0% exact attached frame; 50% gentle, steady backward dolly pull-out moving strictly "
            "AWAY from the subjects (10-15% wider, NEVER pushing forward or zooming in); 100% smoothly settled wider "
            "framing in the exact same setting, faces clear, zero cuts, zero pan or tilt."
        )
    elif mid in {"slow_zoom_in"}:
        cam_line = (
            "Camera (0%/50%/100%): 0% exact attached frame; 50% subtle, steady inward optical zoom on a locked tripod "
            "(10-15% closer only); 100% balanced settled framing with face unobstructed, zero lateral drift, zero cuts."
        )
    elif mid in {"slow_zoom_out"}:
        cam_line = (
            "Camera (0%/50%/100%): 0% exact attached frame; 50% subtle, steady outward optical zoom on a locked tripod "
            "(10-15% wider inside the exact same room/setting, never spawning new foreground obstacles); 100% balanced "
            "settled framing keeping subject clear, zero cuts, zero pan or tilt."
        )
    elif mid in {"slow_pan", "pan_reveal"}:
        cam_line = (
            "Camera (0%/50%/100%): 0% exact attached frame; 50% subtle, steady level horizontal tripod pan following the "
            "subject's eyeline smoothly; 100% balanced settled end framing keeping face unobstructed, zero zoom, zero cuts."
        )
    elif mid in {"tilt_up", "tilt_down"}:
        tdir = "downward" if "down" in mid else "upward"
        cam_line = (
            f"Camera (0%/50%/100%): 0% exact attached frame; 50% gentle, smooth {tdir} tripod tilt; "
            f"100% settled end framing keeping subject unobstructed, zero zoom, zero horizontal pan, zero cuts."
        )
    elif mid in {"pedestal_up", "pedestal_down", "crane_up", "crane_down"}:
        vdir = "downward" if "down" in mid else "upward"
        cam_line = (
            f"Camera (0%/50%/100%): 0% exact attached frame; 50% smooth, subtle vertical {vdir} glide; "
            f"100% settled end framing keeping subject face unobstructed, zero zoom drift, zero cuts."
        )
    elif mid in {"micro_slider_left", "truck_left", "micro_slider_right", "truck_right", "foreground_reveal"}:
        side = "left" if "left" in mid else "right"
        cam_line = (
            f"Camera (0%/50%/100%): 0% exact attached frame; 50% gentle lateral camera-{side} parallax glide keeping "
            f"existing foreground bounded cleanly on its original edge; 100% settled end frame keeping character faces "
            f"unobstructed, zero duplicate foreground objects, zero pan, tilt, zoom, or cuts."
        )
    else:
        cam_line = (
            "Camera (0%/50%/100%): 0% exact attached frame; 50% smooth, subtle continuous motion following the natural "
            "action without altering the setting; 100% steady settled framing with subject faces clear, zero cuts, zero zoom jumps."
        )

    # Clean micro-action: keep authentic physical performance, strip T2V boilerplate & camera-scale overrides
    act = _strip_embedded_boilerplate(str(acting_direction or "").strip())
    act = re.sub(r"^(?:Mobile\s+staging|FACS\s+Intensity[^:]*):\s*", "", act, flags=re.IGNORECASE).strip()
    # Strip embedded scene-heading slug cleanly without ever swallowing dialogue quotes or leaving dangling 'in'
    act = re.sub(r"\s+in\s+(?:EXT|INT)\.\s*[^:\n]+:\s*", ": ", act, flags=re.IGNORECASE)
    act = re.sub(r"\s+in\s+(?:EXT|INT)\.\s*[^.;:\n]+(?:\s*\([^)]*\))?[.;]?", ".", act, flags=re.IGNORECASE)
    act = re.sub(r"^(?:EXT|INT)\.\s*[^.:;\n]+(?:[:.;]\s*)?", "", act, flags=re.IGNORECASE).strip()
    act = re.sub(r"\s+in\s*['\"]?\.?$", ".", act, flags=re.IGNORECASE).strip()
    act = re.sub(r"\s{2,}", " ", act).strip()
    act_short = _trim_words(act, 30) if act else "Natural restrained live-action micro-expressions and grounded physical motion."

    spk = str(active_speaker_id or "").strip()
    dlg = str(dialogue_text or "").strip()
    vis = [str(c).strip() for c in (visible_characters or []) if str(c).strip()]
    mode_u = str(delivery_mode or "").strip().upper()
    has_spoken = bool(dlg) and mode_u != "SILENT_VISUAL"

    if has_spoken and spk:
        accent = str(voice_accent_lock or "").strip() or "General American English (en-US, Chicago restraint, zero British accent)"
        if "en-us" in accent.lower() or "chicago" in accent.lower() or "american" in accent.lower():
            if "british" not in accent.lower():
                accent = f"{accent}, strictly American accent (zero British accent)"
        if (not vis) or (spk not in vis):
            silent_vis = (
                "All visible characters remain completely silent with lips completely sealed shut. "
                if vis
                else "Strictly ZERO people or faces visible in frame — stay locked on the attached prop/scene insert with zero cuts to any speaker. "
            )
            audio_line = (
                f'Audio & Dialogue: {spk} speaks off-screen (voice only) in {accent}: "{dlg}". '
                f"{silent_vis}"
                f"Natural on-set ambient sound only — strictly NO background music, NO narration, NO subtitles or text."
            )
        else:
            other_note = " All other visible characters remain completely silent with lips closed." if len(vis) > 1 else ""
            audio_line = (
                f'Audio & Dialogue: ONLY {spk} speaks clearly with natural lip-sync in {accent}: "{dlg}".{other_note} '
                f"Natural on-set ambient sound only — strictly NO background music, NO narration, NO subtitles or text."
            )
    else:
        audio_line = (
            "Audio & Dialogue: [SILENT] — strictly zero spoken words, all visible lips stay closed. "
            "Natural on-set ambient environmental sound only — strictly NO speech, NO background music, NO subtitles or text."
        )

    return "\n".join(
        [
            (
                "Animate ONLY the attached locked opening frame as ONE single continuous unbroken shot "
                "(strictly ZERO scene cuts, ZERO camera jumps, ZERO new foreground objects, signage, or props; "
                "preserve exact faces, wardrobe, lighting, and setting from 0%)."
            ),
            f"Format: exact resolution {int(output_width)}x{int(output_height)} ({aspect_ratio}), 24fps, duration strictly {dur_i} seconds (strictly {dur_w} seconds).",
            cam_line,
            f"Action: {act_short}",
            audio_line,
        ]
    )


def compile_cinematic_muse_prompt(
    shot: CinematicShotSpec,
    *,
    fps: int = 24,
    character_registry: dict[str, dict[str, Any]] | None = None,
    all_film_character_ids: list[str] | None = None,
    reference_asset_paths: dict[str, str | Path] | None = None,
    audio_delivery_spec: AudioDeliverySpec | None = None,
    crowd_state: str | None = None,
    scene_spec: SceneSpec | dict[str, Any] | None = None,
    expected_background_people_range: tuple[int, int] | None = None,
    include_color_palette: bool = True,
    strict_aspect_ratio_lock: str | None = None,
    facs_intensity_level: int | None = None,
    voice_accent_lock: str | None = None,
    strict_voice_accent_lock: bool = False,
    reverse_shot_background_lock: str | None = None,
    enable_visual_magnetism: bool = True,
    foreground_framing: str | None = None,
    lighting_contrast_ratio: str | None = None,
    atmospheric_micro_motion: str | None = None,
    compact_muse_mode: bool = False,
    enforce_locked_frame_step3: bool = False,
    output_width: int = 1920,
    output_height: int = 1080,
) -> CompiledCinematicPrompt:
    """Compile a structured 13-section operational Muse AI prompt from `CinematicShotSpec`."""
    spec = get_movement(shot.camera_movement.movement_id)
    duration_s = round(shot.camera_movement.duration_frames / max(1, fps), 2)
    char_reg = character_registry or {}
    audio_spec = audio_delivery_spec or AudioDeliverySpec()
    warnings: list[str] = []

    raw_crowd = crowd_state
    if raw_crowd is None and scene_spec is not None:
        raw_crowd = (
            scene_spec.crowd_state
            if isinstance(scene_spec, SceneSpec)
            else str(scene_spec.get("crowd_state") or "unspecified")
        )
    if raw_crowd is None:
        raw_crowd = str(getattr(shot, "crowd_state", None) or "unspecified")
    eff_crowd_state = str(raw_crowd or "unspecified").strip().lower()
    if eff_crowd_state not in CROWD_STATES:
        raise ValueError(f"Invalid crowd_state '{raw_crowd}'. Allowed: {sorted(CROWD_STATES)}")

    eff_range = expected_background_people_range
    if eff_range is None and scene_spec is not None:
        eff_range = (
            scene_spec.expected_background_people_range
            if isinstance(scene_spec, SceneSpec)
            else scene_spec.get("expected_background_people_range")
        )

    raw_story_beat = shot.story_beat
    raw_scene_ctx = shot.scene_context or "Photorealistic 35mm prestige narrative drama interior, natural practical lighting."
    raw_acting_dir = shot.acting_direction

    if eff_crowd_state == "full_audience":
        raw_story_beat, hit_beat = _strip_zero_extra_directives(raw_story_beat)
        raw_scene_ctx, hit_ctx = _strip_zero_extra_directives(raw_scene_ctx)
        raw_acting_dir, hit_act = _strip_zero_extra_directives(raw_acting_dir)
        if hit_beat or hit_ctx or hit_act:
            warnings.append(
                "CROWD_POLICY_CONFLICT: Refused/removed 'ZERO extra person/shoulder' constraint "
                "under scene crowd_state='full_audience'."
            )
    elif eff_crowd_state == "empty":
        visual_blob = " ".join(
            [
                raw_story_beat,
                raw_scene_ctx,
                raw_acting_dir,
                shot.camera_continuity.background_landmark,
                str(getattr(shot, "action", "") or ""),
            ]
        )
        m = _CROWD_POSITIVE_RE.search(visual_blob)
        if m:
            warnings.append(
                f"CROWD_CONTINUITY_CONFLICT: Shot visual description calls for '{m.group(1)}' "
                "under scene crowd_state='empty'."
            )

    visible_ids = list(shot.visible_characters)
    all_ids = list(all_film_character_ids) if all_film_character_ids else list(char_reg.keys())
    excluded_ids = [cid for cid in all_ids if cid not in visible_ids]

    # Compute deterministic SHA-256 hashes ONLY for referenced visible character + scene/prop assets
    ref_hashes: dict[str, str] = {}
    if reference_asset_paths:
        for key, raw_p in reference_asset_paths.items():
            key_u = str(key).upper()
            # Never bind excluded off-screen characters into this shot's reference hashes
            if key_u in {e.upper() for e in excluded_ids}:
                continue
            p = Path(raw_p)
            ref_hashes[str(key)] = compute_sha256(p) if p.is_file() else f"missing:{p}"
    for cid in visible_ids:
        meta = char_reg.get(cid, {})
        ref_p = meta.get("reference_asset_path") or meta.get("image_path")
        if ref_p and cid not in ref_hashes:
            p = Path(str(ref_p))
            ref_hashes[cid] = compute_sha256(p) if p.is_file() else f"missing:{p}"

    focus_target = shot.lens.focus_target or shot.active_speaker_id or (visible_ids[0] if visible_ids else "main subject")
    rack_from = shot.lens.rack_focus_from or "foreground subject"
    rack_to = shot.lens.rack_focus_to or focus_target

    # Section 1: Scene context
    crowd_s1_clause = ""
    if eff_crowd_state == "full_audience":
        range_note = f" (target background extras {eff_range[0]}-{eff_range[1]})" if eff_range else ""
        crowd_s1_clause = (
            f" Crowd Consistency Lock (full_audience){range_note}: Maintain foreground speaker separation "
            "with crisp focus on the principal subject and a consistent soft-focus audience in the background."
        )
    elif eff_crowd_state == "sparse_background":
        range_note = f" (target background extras {eff_range[0]}-{eff_range[1]})" if eff_range else ""
        crowd_s1_clause = (
            f" Crowd Consistency Lock (sparse_background){range_note}: Maintain foreground speaker separation "
            "with consistent sparse soft-focus background figures across the scene."
        )
    elif eff_crowd_state == "empty":
        crowd_s1_clause = (
            " Crowd Consistency Lock (empty): Keep background completely empty of extra people, guests, or audience."
        )

    resolved_emo_key = resolve_emotion_profile_key(shot.emotion)
    emo_prof = EMOTION_PROFILES.get(resolved_emo_key)
    palette_hex: list[str] = []
    visual_cause = ""
    color_s1_clause = ""
    if include_color_palette and emo_prof:
        palette_hex = list(emo_prof.get("color_palette_hex") or [])
        visual_cause = str(emo_prof.get("visual_cause") or "")
        if palette_hex or visual_cause:
            color_s1_clause = (
                f" Color Palette Lock (HEX): {', '.join(palette_hex)}. Visual Cause: {visual_cause}"
            )

    rev_bg_lock = str(reverse_shot_background_lock or "").strip()
    rev_bg_clause = (
        f" Reverse-Shot Background Lock: {rev_bg_lock} "
        "(strictly maintain distinct spatial reverse background across the 180-degree axis; never mirror counterpart's backdrop)."
        if rev_bg_lock
        else ""
    )

    is_interior_ctx = not bool(_EXTERIOR_CTX_RE.search(f"{raw_story_beat} {raw_scene_ctx}"))
    has_visible_faces_ctx = bool(visible_ids) and str(shot.shot_size or "").strip().lower() != "insert"
    magnetism: dict[str, str] = {}
    eff_light_ratio = ""
    magnetism_s1_clause = ""
    if enable_visual_magnetism:
        magnetism = build_visual_magnetism_spec(
            shot.emotion,
            shot.shot_size,
            crowd_state=eff_crowd_state,
            is_interior=is_interior_ctx,
            has_dialogue=bool(shot.audio.dialogue_text.strip()),
            lens_feel=shot.lens.focal_length_feel,
            has_visible_faces=has_visible_faces_ctx,
        )
        eff_light_ratio = str(lighting_contrast_ratio or magnetism["lighting_contrast_ratio"]).strip()
        eff_atmo = str(atmospheric_micro_motion or magnetism["atmospheric_micro_motion"]).strip()
        magnetism_s1_clause = (
            f" Lighting Contrast & Rim Separation: {eff_light_ratio}."
            f" Atmospheric Micro-Motion: {eff_atmo}."
        )

    s1 = (
        f"Scene {shot.scene_id} ({raw_story_beat}). "
        f"{raw_scene_ctx} "
        f"Lighting key: {shot.camera_continuity.lighting_direction}. "
        f"Background landmark: {shot.camera_continuity.background_landmark or 'consistent practical set architecture'}."
        f"{rev_bg_clause}"
        f"{crowd_s1_clause}"
        f"{color_s1_clause}"
        f"{magnetism_s1_clause}"
    )

    # Section 2: Character reference specification (ONLY visible characters!)
    costume_parts = [f"{cid} wears {outfit}" for cid, outfit in shot.camera_continuity.costume_state.items() if cid in visible_ids]
    if visible_ids:
        ref_lines = []
        for cid in visible_ids:
            meta = char_reg.get(cid, {})
            raw_desc = (
                meta.get("appearance")
                or meta.get("visual_anchor")
                or meta.get("visual_description")
                or f"locked identity reference [{cid}]"
            )
            desc = _strip_multi_state_wardrobe(str(raw_desc)) if cid in shot.camera_continuity.costume_state else str(raw_desc)
            ref_lines.append(f"{cid}: {desc}")
        s2 = "ONLY include these visible characters on screen: " + "; ".join(ref_lines) + "."
        if excluded_ids:
            s2 += f" DO NOT render or reference off-screen characters: {', '.join(excluded_ids)}."
    else:
        s2 = "No human faces on screen (object/environment insert only)."

    # Section 3: Costume & prop continuity
    prop_parts = list(shot.camera_continuity.prop_state)
    s3 = (
        ("Costumes locked: " + "; ".join(costume_parts) + ". " if costume_parts else "Maintain exact scene costume continuity. ")
        + ("Props in continuity: " + ", ".join(prop_parts) + "." if prop_parts else "No unscripted prop changes.")
    )

    # Section 4: Active speaker
    if shot.active_speaker_id:
        if shot.active_speaker_id in visible_ids:
            s4 = (
                f"Active Speaker: {shot.active_speaker_id} (ONLY character permitted to speak and move lips on camera). "
                f"Natural lip synchronization strictly tied to {shot.active_speaker_id}'s dialogue line(s) "
                f"{shot.dialogue_line_ids or ['spoken_line']}."
            )
        else:
            s4 = (
                f"Active Speaker: {shot.active_speaker_id} (OFF-SCREEN VOICE ONLY — NOT visible in frame). "
                "Zero visible characters on screen may open their mouths or speak."
            )
    else:
        s4 = "Active Speaker: NONE (silent reaction / visual beat — zero spoken dialogue on camera)."

    # Section 5: Silent character behavior (FM-18 airtight across Dirty OTS, Depth-Staged 2-3 Shot, and Indirection)
    ks = dict(getattr(shot, "katz_staging", None) or {})
    if shot.silent_characters:
        silent_list = ", ".join(shot.silent_characters)
        if shot.active_speaker_id and shot.active_speaker_id in visible_ids and len(visible_ids) > 1:
            if ks.get("katz_depth_staged") or ks.get("over_the_shoulder_occluded") or shot.shot_size == "over_the_shoulder":
                staging_guard = (
                    "FM-18 Dirty OTS / Katz Depth-Staging Lock: silent listener(s) positioned strictly 3/4-back, "
                    "foreground shoulder-occluded, or depth-turned away so their mouth/jaw is occluded or clearly sealed."
                )
            else:
                warnings.append(
                    f"Multi-face shot with active speaker {shot.active_speaker_id} and silent {silent_list}: "
                    "enforcing strict back-of-head/profile occlusion and mouth-closed constraint."
                )
                staging_guard = "Prefer rear-shoulder or soft-focus profile framing when sharing frame."
        else:
            staging_guard = "Prefer natural silent visual listening posture."
        s5 = (
            f"Silent Characters ({silent_list}): STRICTLY MOUTH CLOSED, lips completely still, zero talking, "
            f"zero whispering, zero mouthing words. Express emotion exclusively through eyes, brow, posture, "
            f"breathing, and subtle stillness. {staging_guard}"
        )
    else:
        s5 = "No silent secondary faces visible in frame (optimal single-face speaker isolation)."

    # Section 6: Composition & shot size
    ratio_lock = str(strict_aspect_ratio_lock or "").strip()
    ratio_s6_clause = (
        f" STRICT ASPECT RATIO LOCK: {ratio_lock} (all attached references and output framing "
        f"MUST match {ratio_lock} without cropping distortion or mixed ratios)."
        if ratio_lock
        else ""
    )
    eff_fg = ""
    fg_clause = ""
    clean_single_explicit = foreground_framing is not None and str(foreground_framing).strip() == ""
    if enable_visual_magnetism:
        if foreground_framing is not None:
            eff_fg = str(foreground_framing).strip()
        else:
            eff_fg = str(ks.get("foreground_parallax_cue") or magnetism.get("foreground_framing") or "").strip()
        if eff_fg:
            fg_clause = f" Depth Layering: {eff_fg}."
    katz_bits: list[str] = []
    if shot.camera_continuity.staging_pattern:
        katz_bits.append(f"Pattern {shot.camera_continuity.staging_pattern}")
    if shot.camera_continuity.staging_position is not None:
        katz_bits.append(f"Katz Pos {shot.camera_continuity.staging_position}")
    if shot.camera_continuity.frame_third:
        katz_bits.append(f"Frame Third: {shot.camera_continuity.frame_third} (look-room {shot.camera_continuity.look_room_side or 'balanced'})")
    if shot.camera_continuity.mobile_staging:
        katz_bits.append("Mobile Staging (actor moves in frame depth on locked tripod)")
    if shot.camera_continuity.indirection_mode and shot.camera_continuity.indirection_mode != "none":
        katz_bits.append(f"Indirection: {shot.camera_continuity.indirection_mode}")
    raw_staging_cue = str(ks.get("prompt_staging_cue") or "").strip()
    if raw_staging_cue:
        katz_bits.append(raw_staging_cue.rstrip("."))
    katz_s6_clause = f" Katz Staging: {'; '.join(katz_bits)}." if katz_bits else ""
    angle_optics_s6 = _describe_camera_level_optics(shot.camera_level, shot.shot_size) if enforce_locked_frame_step3 else ""
    angle_optics_clause = f" ({angle_optics_s6})" if angle_optics_s6 else ""
    s6 = (
        f"Shot Size: {shot.shot_size.replace('_', ' ')}. Camera Level: {shot.camera_level.replace('_', ' ')}{angle_optics_clause}. "
        f"Start Framing: {shot.camera_movement.start_framing}. End Framing: {shot.camera_movement.end_framing}. "
        f"180-degree Axis Side: {shot.camera_continuity.axis_side}. "
        f"Subject Eyeline: {shot.camera_continuity.eyeline_direction}. "
        f"Screen Direction: {shot.camera_continuity.screen_direction}."
        f"{katz_s6_clause}"
        f"{fg_clause}"
        f"{ratio_s6_clause}"
    )

    # Section 7: Camera movement geometry (operational 5-slot natural prose across all 74 movements)
    cm = shot.camera_movement
    if cm.movement_id == "locked_off_static" and shot.camera_continuity.mobile_staging:
        cam_geom = (
            f"Locked-Off Static Tripod (Mobile Staging): Camera is completely stationary on a heavy fluid-head tripod "
            f"for the entire {duration_s:.1f}s duration at {_humanize_framing(cm.start_framing)}. Zero pan, zero tilt, "
            f"zero zoom, zero drift. Dynamic energy comes from actor depth blocking and purposeful movement across "
            f"foreground, midground, and background planes inside the locked frame."
        )
        if spec.geometric_affordance:
            cam_geom += f" Start-frame geometry: {spec.geometric_affordance.rstrip('.')}."
    elif cm.movement_id in _OPERATIONAL_CAMERA_OVERRIDES:
        cam_geom = _OPERATIONAL_CAMERA_OVERRIDES[cm.movement_id].format(
            duration_s=duration_s,
            direction=_humanize_direction(cm.direction),
            start_framing=_humanize_framing(cm.start_framing),
            end_framing=_humanize_framing(cm.end_framing),
            focus_target=focus_target,
            rack_from=_humanize_token(rack_from),
            rack_to=rack_to,
        )
        if spec.geometric_affordance:
            cam_geom += f" Start-frame geometry: {spec.geometric_affordance.rstrip('.')}."
    else:
        cam_geom = compile_5slot_camera_clause(shot, duration_s=duration_s, compact=False)
    if shot.generation_policy.prefer_in_editing:
        cam_geom += (
            " Edit-stage transition note: generate clean, stabilized head and tail frames without in-model "
            "warp; transition splice will be completed in post-production EDL."
        )
    screenspace_full = compile_screenspace_parallax_clause(shot, compact=False)
    s7 = f"{cam_geom} Screen-Space Parallax Lock: {screenspace_full}"
    if enforce_locked_frame_step3:
        s7 += (
            f" Screen-Space Timeline Lock: 0% starts exactly on the locked opening frame ({_humanize_framing(cm.start_framing)}); "
            f"50% progresses smoothly through the midpoint without cuts, drift, or foreground occlusion; "
            f"100% settles cleanly on {_humanize_framing(cm.end_framing)} with the subject face 100% clear and unobstructed. "
            f"Single locked start frame ONLY (zero extra character/location refs, zero Blender MP4/greybox input, strictly screen-space visual directions without 3D world-axis vectors)."
        )

    # Section 8: Lens & focus behavior (P5: harmonize movement_spec.lens_behavior with actual shot.lens to avoid mm/DoF contradictions)
    optical_clause = (
        f" Optical Character: {magnetism['lens_aperture_feel']}."
        if enable_visual_magnetism and magnetism.get("lens_aperture_feel")
        else ""
    )
    raw_lens_beh = str(spec.lens_behavior or "").strip()
    shot_mm_m = re.search(r"(\d{2,3})mm", str(shot.lens.focal_length_feel or ""), flags=re.IGNORECASE)
    beh_mms = [int(x) for x in re.findall(r"(\d{2,3})\s*mm", raw_lens_beh, flags=re.IGNORECASE)]
    lens_mm_conflict = bool(shot_mm_m and beh_mms and int(shot_mm_m.group(1)) not in beh_mms)
    dof_conflict = bool(
        shot.lens.depth_of_field == "deep" and "shallow" in raw_lens_beh.lower()
    ) or bool(
        shot.lens.depth_of_field in {"shallow", "very_shallow"} and "deep depth of field" in raw_lens_beh.lower()
    )
    if lens_mm_conflict or dof_conflict:
        eff_lens_behavior = (
            f"Fixed {shot.lens.focal_length_feel.replace('_', ' ')} cinema prime; "
            f"{shot.lens.depth_of_field.replace('_', ' ')} depth of field locked cleanly on {focus_target}"
        )
    else:
        eff_lens_behavior = raw_lens_beh.rstrip(".")
    s8 = (
        f"Optical Lens Feel: {shot.lens.focal_length_feel}, Depth of Field: {shot.lens.depth_of_field}, "
        f"Primary Focus Target: {focus_target}. Lens Behavior: {eff_lens_behavior}.{optical_clause}"
    )
    if shot.lens.rack_focus_from and shot.lens.rack_focus_to:
        s8 += f" Focus pulls cleanly from '{shot.lens.rack_focus_from}' to '{shot.lens.rack_focus_to}'."

    # Section 9: Acting & emotional direction (Wave 6A valence-aware 2D FACS guardrails)
    facs_info = resolve_facs_directive(
        shot.emotion,
        shot.emotion_intensity,
        visible_characters=visible_ids,
        explicit_level=facs_intensity_level,
    )
    eff_facs_level = int(facs_info["level"])
    perf_default = (
        "Clean atmospheric composition with natural physical realism."
        if facs_info["omitted"]
        else "Restrained, grounded live-action dramatic acting with believable micro-expressions."
    )
    s9 = (
        f"Emotion: {shot.emotion} (intensity {shot.emotion_intensity:.2f}/1.00 | {facs_info['label']}). "
        f"Style: {shot.cinematography_style}. "
        f"Performance: {raw_acting_dir or perf_default} "
        f"{facs_info['directive']} "
        f"Directorial Rationale: {shot.emotional_rationale or spec.intended_emotional_effect}."
    )

    # Section 10: Exact dialogue
    if shot.audio.dialogue_text.strip():
        speaker_label = shot.active_speaker_id or "SPEAKER"
        s10 = f'Exact Dialogue ({speaker_label}): "{shot.audio.dialogue_text.strip()}" (deliver complete line cleanly without rushing or trailing gibberish).'
    else:
        s10 = "Exact Dialogue: [NONE — SILENT VISUAL BEAT]."

    # Section 11: Strict Audio Generation Policy (YouMind/Muse raw-clip hygiene + Voice Accent Lock)
    amb = ", ".join(shot.audio.ambience_cues) if shot.audio.ambience_cues else "natural quiet room tone"
    resolved_voice_lock = str(voice_accent_lock or "").strip()
    if not resolved_voice_lock and shot.active_speaker_id:
        spk_meta = char_reg.get(shot.active_speaker_id) or char_reg.get(shot.active_speaker_id.upper()) or {}
        resolved_voice_lock = _infer_voice_accent_from_meta(spk_meta)
    if not resolved_voice_lock and shot.audio.dialogue_text.strip():
        warnings.append(
            f"MISSING_VOICE_ACCENT_LOCK: Dialogue shot '{shot.shot_id}' has no voice_profile / voice_accent_lock "
            "(set CharacterSpec.voice_profile or pass voice_accent_lock to prevent US/British accent drift)."
        )
    voice_lock_clause = (
        f" Voice Accent & Timbre Lock: {resolved_voice_lock} "
        "(strictly preserve identical regional accent, vocal timbre, and pitch across all scenes — zero accent drift)."
        if resolved_voice_lock
        else ""
    )
    strict_rules: list[str] = []
    if audio_spec.forbid_in_model_bgm:
        strict_rules.append("STRICTLY NO background music, score, or soundtrack in raw generated clip (music is mixed ONLY in post-production EDL)")
    if audio_spec.forbid_in_model_narration:
        strict_rules.append("STRICTLY NO off-screen narrator or unscripted voiceover")
    if audio_spec.forbid_secondary_voices:
        strict_rules.append("STRICTLY NO secondary voices, overlapping chatter, crowd murmurs, or echo voices")
    if audio_spec.forbid_burned_in_subtitles:
        strict_rules.append("STRICTLY NO burned-in subtitles, captions, or on-screen text overlays (SRT is rendered ONLY in post-production)")
    strict_clause = "; ".join(strict_rules)
    s11 = (
        f"Audio Mode: {shot.audio.audio_mode}. Source: {shot.audio.speaker_audio_source or 'clean_single_speaker_stem'}. "
        f"Ambience: {amb}. Sound Bridge (EDL): {shot.audio.sound_bridge}.{voice_lock_clause} "
        f"Raw Clip Hygiene: {strict_clause}."
    )

    # Section 12: Negative constraints
    if eff_crowd_state == "full_audience":
        crowd_neg = "no empty-chair audience discontinuity, no background extras stealing foreground focus, no speaking mouths in background audience"
    elif eff_crowd_state == "sparse_background":
        crowd_neg = "no sudden full crowd surge or empty-room wipeout, no speaking mouths on background extras"
    elif eff_crowd_state == "empty":
        crowd_neg = "no unprompted extra people or background face hallucinations, no crowd, no guests, no audience"
    else:
        crowd_neg = "no unprompted extra people or background face hallucinations"

    neg_items = [
        "no simultaneous lip movement by silent characters",
        crowd_neg,
        "no warped facial anatomy or melting hands",
        "no unintended 180-degree camera axis flip",
        "no sudden digital zoom jumps or erratic handheld jitter",
        "no on-screen text, watermarks, burned-in subtitles, captions, or UI overlays",
        "no background music, score, narration, voiceover, or secondary voices in generated clip",
        "no costume or lighting discontinuity",
    ]
    for fn in facs_info["negatives"]:
        if fn not in neg_items:
            neg_items.append(fn)
    if enable_visual_magnetism:
        neg_items.append("no flat passport-photo front lighting, no glossy plastic AI skin, no dead frozen background")
    if resolved_voice_lock:
        vl_low = resolved_voice_lock.lower()
        if _US_ACCENT_META_RE.search(vl_low):
            neg_items.append("no British or RP accent drift, no Australian accent drift, no sudden vocal timbre shift")
        elif re.search(r"\b(en-gb|british|english\s+rp|u\.k\.|london)\b", vl_low):
            neg_items.append("no American accent drift, no Australian accent drift, no sudden vocal timbre shift")
        elif re.search(r"\b(en-au|australian)\b", vl_low):
            neg_items.append("no American or British RP accent drift, no sudden vocal timbre shift")
        else:
            neg_items.append("no regional accent drift or sudden vocal timbre shift")
    if cm.movement_id == "locked_off_static":
        neg_items.append("no unwanted camera pan, drift, or breathing wobble")
    if cm.movement_id == "rack_focus":
        neg_items.append("no physical camera translation or digital zoom during rack focus")
    if cm.movement_id in {
        "foreground_reveal",
        "depth_reveal",
        "through_opening_push",
        "parallax_movement",
        "truck_left",
        "truck_right",
        "micro_slider_left",
        "micro_slider_right",
    }:
        neg_items.append(
            "no unexpected Frame-0 crop-in, no duplicate foreground columns, no foreground object covering character faces"
        )
    negative_prompt = ", ".join(neg_items)
    s12 = f"Negative Constraints: {negative_prompt}."

    # Section 13: Duration & continuity requirements
    dur_int = max(1, int(round(duration_s)))
    _num_words = {
        1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
        6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
        11: "eleven", 12: "twelve",
    }
    dur_word = _num_words.get(dur_int, str(dur_int))
    step3_tail = (
        f" Output Delivery Lock: strictly {dur_int} seconds (strictly {dur_word} seconds), "
        f"exact resolution {int(output_width)}x{int(output_height)} ({ratio_lock or '16:9'}), "
        f"1 continuous shot, max 1 speaker, natural on-set ambient sound only (no music, no text)."
        if enforce_locked_frame_step3
        else ""
    )
    s13 = (
        f"Target Duration: {duration_s:.2f}s ({cm.duration_frames} frames @ {fps}fps). "
        f"Continuity Match Previous: {shot.camera_continuity.matches_previous_shot}. "
        f"Previous End Framing: {shot.camera_continuity.previous_end_framing or 'scene_start'}. "
        f"Transition In: {shot.transition_in}; Transition Out: {shot.transition_out}. "
        f"Provider Target: {shot.generation_policy.provider} (Fallback: {shot.generation_policy.fallback_movement_id}). "
        f"Template Version: {PROMPT_TEMPLATE_VERSION}.{step3_tail}"
    )

    sections = {
        "1_SCENE_CONTEXT": s1,
        "2_CHARACTER_REFERENCE_SPEC": s2,
        "3_COSTUME_AND_PROP_CONTINUITY": s3,
        "4_ACTIVE_SPEAKER": s4,
        "5_SILENT_CHARACTER_BEHAVIOR": s5,
        "6_COMPOSITION_AND_SHOT_SIZE": s6,
        "7_CAMERA_MOVEMENT_GEOMETRY": s7,
        "8_LENS_AND_FOCUS_BEHAVIOR": s8,
        "9_ACTING_AND_EMOTIONAL_DIRECTION": s9,
        "10_EXACT_DIALOGUE": s10,
        "11_AUDIO_GENERATION_POLICY": s11,
        "12_NEGATIVE_CONSTRAINTS": s12,
        "13_DURATION_AND_CONTINUITY": s13,
    }

    contradictions = lint_prompt_contradictions(
        sections,
        facs_intensity_level=eff_facs_level,
        excluded_character_ids=excluded_ids,
        has_dialogue=bool(shot.audio.dialogue_text.strip()),
        voice_accent_lock=resolved_voice_lock,
        require_voice_accent_lock=bool(strict_voice_accent_lock),
    )
    if contradictions:
        warnings.extend(contradictions)

    exec_route, route_warn = detect_screen_insert_route(
        visible_characters=visible_ids,
        story_beat=raw_story_beat,
        scene_context=raw_scene_ctx,
        acting_direction=raw_acting_dir,
        prop_state=prop_parts,
    )
    if route_warn:
        warnings.append(route_warn)

    if compact_muse_mode:
        full_prompt = _build_compact_muse_full_prompt(
            shot,
            spec_display_name=spec.display_name,
            duration_s=duration_s,
            focus_target=focus_target,
            eff_fg=eff_fg,
            allow_clean_single=clean_single_explicit,
            eff_light_ratio=eff_light_ratio,
            palette_hex=palette_hex,
            ratio_lock=ratio_lock,
            raw_story_beat=raw_story_beat,
            raw_scene_ctx=raw_scene_ctx,
            rev_bg_lock=rev_bg_lock,
            eff_crowd_state=eff_crowd_state,
            visible_ids=visible_ids,
            excluded_ids=excluded_ids,
            char_reg=char_reg,
            costume_parts=costume_parts,
            prop_parts=prop_parts,
            facs_info=facs_info,
            raw_acting_dir=raw_acting_dir,
            resolved_voice_lock=resolved_voice_lock,
        )
        if enforce_locked_frame_step3:
            full_prompt = (
                f"{full_prompt}\n"
                f"Locked-Frame Step-3 Delivery: single locked start frame ONLY, strictly {dur_int} seconds "
                f"(strictly {dur_word} seconds), exact resolution {int(output_width)}x{int(output_height)}, "
                f"screen-space camera progression 0% opening frame -> 50% midpoint -> 100% resolved end frame "
                f"with face clear, ambient sound only (no music, no text)."
            )
    else:
        full_lines = [f"[{key}] {sections[key]}" for key in PROMPT_SECTION_ORDER]
        full_prompt = "\n".join(full_lines)

    # Post-compaction lint: catch syntax truncation, unbalanced parens/quotes, duplicate key typos, multi-state dumps & exterior/insert leaks AFTER final assembly!
    post_issues = lint_compiled_full_prompt(
        full_prompt,
        is_interior=is_interior_ctx,
        has_visible_faces=has_visible_faces_ctx,
    )
    if post_issues:
        contradictions.extend(post_issues)
        warnings.extend(post_issues)

    prompt_sha = hashlib.sha256((full_prompt + "\n--NEG--\n" + negative_prompt).encode("utf-8")).hexdigest()

    strict_audio_dict = {
        "forbid_in_model_bgm": bool(audio_spec.forbid_in_model_bgm),
        "forbid_in_model_narration": bool(audio_spec.forbid_in_model_narration),
        "forbid_secondary_voices": bool(audio_spec.forbid_secondary_voices),
        "forbid_burned_in_subtitles": bool(audio_spec.forbid_burned_in_subtitles),
        "require_clean_raw_dialogue_stem": bool(audio_spec.require_clean_raw_dialogue_stem),
    }

    pure_video_prompt = compile_pure_step3_i2v_prompt(
        movement_id=cm.movement_id,
        duration_sec=dur_int,
        acting_direction=raw_acting_dir or raw_story_beat,
        dialogue_text=shot.audio.dialogue_text.strip(),
        active_speaker_id=shot.active_speaker_id,
        visible_characters=visible_ids,
        delivery_mode="NATIVE_DIALOGUE" if (shot.audio.dialogue_text.strip() and shot.active_speaker_id) else "SILENT_VISUAL",
        voice_accent_lock=resolved_voice_lock,
        output_width=output_width,
        output_height=output_height,
        aspect_ratio=ratio_lock or "16:9",
    )

    return CompiledCinematicPrompt(
        shot_id=shot.shot_id,
        provider=shot.generation_policy.provider,
        movement_id=cm.movement_id,
        sections=sections,
        full_prompt=full_prompt,
        negative_prompt=negative_prompt,
        visible_character_refs_only=visible_ids,
        excluded_character_refs=excluded_ids,
        word_count=len(full_prompt.split()),
        prompt_template_version=PROMPT_TEMPLATE_VERSION,
        prompt_sha256=prompt_sha,
        reference_asset_hashes=ref_hashes,
        strict_audio_policy=strict_audio_dict,
        warnings=warnings,
        color_palette_hex=palette_hex,
        visual_cause=visual_cause,
        facs_intensity_level=eff_facs_level,
        voice_accent_lock=resolved_voice_lock,
        reverse_shot_background_lock=rev_bg_lock,
        execution_route=exec_route,
        contradictions=contradictions,
        video_prompt=pure_video_prompt,
    )


CAMERA_LEVEL_OPTICS_CUES: dict[str, str] = {
    "low_angle": (
        "pronounced low-angle hero perspective (lens positioned near waist/table height ~0.75m angled upward 18-22 deg, "
        "horizon line low in bottom third, towering architectural ceiling/skyline verticals rising dramatically behind subject)"
    ),
    "slightly_low": (
        "assertive subtle low-angle perspective (lens positioned at chest/ribcage height angled upward 10-14 deg, "
        "horizon line below lower-mid frame, architectural lines rising behind subject to convey quiet authority)"
    ),
    "high_angle": (
        "pronounced high-angle perspective (elevated camera ~2.7m angled downward 28-35 deg, horizon line high in upper third, "
        "wide expanse of floor/table/room space visible beneath subject to emphasize vulnerability or spatial scale)"
    ),
    "slightly_high": (
        "elevated slightly-high perspective (camera ~2.1m angled downward 12-18 deg, horizon line in upper-mid frame, "
        "visible tabletop or floor plane framing subject with subtle psychological pressure)"
    ),
    "overhead": (
        "true top-down overhead perspective (camera rigged 80-90 deg straight downward directly above surface, "
        "flat geometric tabletop/floor plane filling frame with crisp graphic composition)"
    ),
    "dutch_slight": (
        "subtle 5-7 degree Dutch-angle horizon tilt introducing quiet psychological unease without disorienting distortion"
    ),
    "eye_level": "natural eye-level horizon anchored cleanly to subject eyeline",
}


def _describe_camera_level_optics(camera_level: str, shot_size: str = "") -> str:
    """Translate camera_level into unmistakable visual horizon/ceiling/floor geometry for AI image models."""
    lvl = str(camera_level or "eye_level").strip().lower().replace(" ", "_").replace("-", "_")
    cue = CAMERA_LEVEL_OPTICS_CUES.get(lvl)
    if cue:
        return cue
    return f"{lvl.replace('_', ' ')} cinema camera elevation"


def _describe_katz_staging_cue(katz_staging: dict[str, Any] | None) -> str:
    """Compile Steven Katz Shot-by-Shot A/I/L pattern + Pos 1-10 blocking into concrete Storyboard staging prose."""
    if not isinstance(katz_staging, dict) or not katz_staging:
        return ""
    parts: list[str] = []
    pat = str(katz_staging.get("staging_pattern") or katz_staging.get("katz_pattern") or "").strip().upper()
    if pat in KATZ_STAGING_PATTERNS:
        parts.append(KATZ_STAGING_PATTERNS[pat]["geometry_cue"])
    pos_raw = katz_staging.get("two_char_position") or katz_staging.get("katz_position")
    if pos_raw is not None:
        try:
            pos_int = int(pos_raw)
            if pos_int in KATZ_TWO_CHAR_POSITIONS:
                parts.append(KATZ_TWO_CHAR_POSITIONS[pos_int]["prompt_cue"])
        except (TypeError, ValueError):
            pass
    if parts:
        parts.append("strictly avoid flat side-by-side proscenium lineup or dead straight-arms mugshot posture")
    return "; ".join(parts)


def compile_storyboard_magnetism_prompt(
    *,
    shot_id: str,
    subject_and_pre_action_pose: str,
    scene_context: str,
    emotion: str = "rising_tension",
    shot_size: str = "medium_close_up",
    camera_level: str = "eye_level",
    aspect_ratio: str = "16:9",
    crowd_state: str = "unspecified",
    is_interior: bool = True,
    foreground_framing: str | None = None,
    movement_id: str | None = None,
    geometric_affordance: str | None = None,
    allow_diegetic_prop_text: bool = False,
    has_visible_faces: bool | None = None,
    katz_staging: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Wave 5.5 + P0 + Katz Shot-by-Shot — Compile a 35mm Storyboard t=0 prompt with optical angle & depth staging."""
    eff_has_faces = (
        bool(has_visible_faces)
        if has_visible_faces is not None
        else (str(shot_size or "").strip().lower() != "insert")
    )
    mag = build_visual_magnetism_spec(
        emotion,
        shot_size,
        crowd_state=crowd_state,
        is_interior=is_interior,
        has_dialogue=False,
        has_visible_faces=eff_has_faces,
    )
    emo_prof = EMOTION_PROFILES[resolve_emotion_profile_key(emotion)]
    hex_str = ", ".join(emo_prof.get("color_palette_hex") or ())
    fg = str(foreground_framing or mag["foreground_framing"]).strip()
    angle_optics = _describe_camera_level_optics(camera_level, shot_size)
    katz_cue = _describe_katz_staging_cue(katz_staging)
    katz_clause = f"Katz Shot-by-Shot Blocking: {katz_cue}. " if katz_cue else ""

    resolved_mid = ""
    eff_affordance = str(geometric_affordance or "").strip()
    affordance_clause = ""
    if movement_id:
        spec = get_movement(movement_id)
        resolved_mid = spec.movement_id
        if not eff_affordance:
            eff_affordance = str(spec.geometric_affordance or "").strip()
        if eff_affordance:
            affordance_clause = f"Camera-Fit Geometry ({spec.display_name}): {eff_affordance.rstrip('.')}. "
    elif eff_affordance:
        affordance_clause = f"Camera-Fit Geometry: {eff_affordance.rstrip('.')}. "

    plastic_guard = "NO glossy plastic AI skin" if eff_has_faces else "NO glossy plastic AI sheen"
    text_guard_tail = (
        f"Strictly NO burned-in subtitles, NO UI overlays, NO watermarks, NO flat front lighting, {plastic_guard} "
        "(only crisp legible scripted diegetic prop printing)."
        if allow_diegetic_prop_text
        else f"Strictly NO text, NO captions, NO watermarks, NO flat front lighting, {plastic_guard}."
    )
    prompt = (
        f"35mm theatrical prestige cinema still frame ({aspect_ratio}), shot size {shot_size.replace('_', ' ')}, "
        f"camera angle {camera_level.replace('_', ' ')} ({angle_optics}). "
        f"Pre-action t=0 start pose: {subject_and_pre_action_pose.strip()}. "
        f"{katz_clause}"
        f"Setting: {scene_context.strip()}. "
        f"3-Layer Depth: {fg}. "
        f"{affordance_clause}"
        f"Lighting & Color: {mag['lighting_contrast_ratio']}; palette {hex_str}; {emo_prof.get('visual_cause', '')} "
        f"Optics: {mag['lens_aperture_feel']}. "
        f"{text_guard_tail}"
    )
    pre_action_issues = lint_storyboard_start_frame_prompt(prompt, shot_id=shot_id)
    return {
        "shot_id": shot_id,
        "ok": len(pre_action_issues) == 0,
        "pre_action_issues": pre_action_issues,
        "prompt": prompt,
        "magnetism": mag,
        "color_palette_hex": list(emo_prof.get("color_palette_hex") or ()),
        "movement_id": resolved_mid,
        "geometric_affordance": eff_affordance,
    }


def record_compiled_prompt_version(
    registry: ArtifactRegistry,
    compiled: CompiledCinematicPrompt,
    *,
    production_id: str,
    model_identity: str,
    generation_params: dict[str, Any] | None = None,
    artifact_id: str | None = None,
    parent_version_id: str | None = None,
    changed_variable: str | None = None,
    qa_outcome: dict[str, Any] | None = None,
) -> PromptVersionRecord:
    """Persist a compiled prompt version with reference hashes, model identity, params & QA into ArtifactRegistry."""
    params = dict(generation_params or {})
    params.setdefault("movement_id", compiled.movement_id)
    params.setdefault("strict_audio_policy", compiled.strict_audio_policy)
    return registry.register_prompt_version(
        production_id=production_id,
        shot_id=compiled.shot_id,
        prompt_template_version=compiled.prompt_template_version,
        compiled_prompt=compiled.full_prompt,
        negative_prompt=compiled.negative_prompt,
        model_identity=model_identity,
        provider=compiled.provider,
        reference_asset_hashes=compiled.reference_asset_hashes,
        generation_params=params,
        artifact_id=artifact_id,
        parent_version_id=parent_version_id,
        changed_variable=changed_variable,
        qa_outcome=qa_outcome,
    )


def compile_legacy_vs_cinematic_diff(
    legacy_prompt: str,
    compiled: CompiledCinematicPrompt,
) -> dict[str, Any]:
    """Structured comparison object for before/after prompt quality audits."""
    return {
        "shot_id": compiled.shot_id,
        "movement_id": compiled.movement_id,
        "legacy_word_count": len(legacy_prompt.split()),
        "cinematic_word_count": compiled.word_count,
        "legacy_prompt": legacy_prompt,
        "cinematic_prompt": compiled.full_prompt,
        "has_explicit_camera_geometry": bool(compiled.sections.get("7_CAMERA_MOVEMENT_GEOMETRY")),
        "has_speaker_isolation": bool(compiled.sections.get("4_ACTIVE_SPEAKER") and compiled.sections.get("5_SILENT_CHARACTER_BEHAVIOR")),
        "has_continuity_spec": bool(compiled.sections.get("3_COSTUME_AND_PROP_CONTINUITY") and compiled.sections.get("13_DURATION_AND_CONTINUITY")),
        "visible_refs_only": compiled.visible_character_refs_only,
        "excluded_refs": compiled.excluded_character_refs,
    }
