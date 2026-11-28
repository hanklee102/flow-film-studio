"""Phases 9 & 10 — Provider Camera Capability Profiles & Preflight Benchmark Suite.

Models each video generation provider's concrete camera movement capabilities,
known failure modes, reliability ratings, and safe downgrade rules. Never
silently switches providers when a movement is unsupported; instead downgrades
or routes to post-production editing with explicit traceability.

Also provides the Phase 10 12-movement core camera preflight benchmark suite (within the 74-movement library) with a
hard guard preventing paid provider calls unless explicitly approved.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .movement_registry import CAMERA_MOVEMENT_REGISTRY, CameraMovementSpec, get_movement

__all__ = [
    "RELIABILITY_LEVELS",
    "BENCHMARK_MOVEMENT_IDS",
    "PaidProviderCallBlockedError",
    "ProviderCameraCapabilityProfile",
    "ProviderMovementResolution",
    "CameraBenchmarkCase",
    "CameraBenchmarkResult",
    "CameraBenchmarkReport",
    "PROVIDER_CAPABILITY_PROFILES",
    "get_provider_profile",
    "list_provider_profiles",
    "resolve_movement_for_provider",
    "CameraBenchmarkSuite",
]

RELIABILITY_LEVELS: frozenset[str] = frozenset(
    {"RELIABLE", "EXPERIMENTAL", "UNSUPPORTED", "PREFER_EDITING"}
)

BENCHMARK_MOVEMENT_IDS: tuple[str, ...] = (
    "slow_push_in",
    "dolly_out",
    "crash_zoom",
    "dolly_zoom",
    "whip_pan",
    "partial_orbit",
    "orbit_180",
    "arc_shot",
    "tracking_follow",
    "crane_up",
    "rack_focus",
    "locked_off_static",
)


class PaidProviderCallBlockedError(PermissionError):
    """Raised when live/paid provider execution is attempted without explicit approval."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class ProviderCameraCapabilityProfile:
    """Explicit capability profile for one video generation provider."""

    provider_id: str
    display_name: str
    verification_status: str  # OFFLINE_PROFILE_ONLY | BENCHMARKED_LIVE | SYNTHETIC_TEST_DRIVER
    max_duration_s: float
    min_duration_s: float
    supports_optical_zoom: bool
    supports_360_orbit: bool
    supports_rack_focus: bool
    supports_multi_face_dialogue_motion: bool
    reliability_overrides: dict[str, str] = field(default_factory=dict)
    known_failure_modes: dict[str, list[str]] = field(default_factory=dict)
    notes: str = ""

    def classify_movement(self, spec: CameraMovementSpec) -> str:
        """Return RELIABLE | EXPERIMENTAL | UNSUPPORTED | PREFER_EDITING for a movement."""
        if spec.movement_id in self.reliability_overrides:
            return self.reliability_overrides[spec.movement_id]
        if spec.prefer_in_editing or spec.execution_domain == "EDIT_TRANSITION":
            return "PREFER_EDITING"
        if spec.movement_id in {"orbit_360", "fpv_drone_swoop"} and not self.supports_360_orbit:
            return "UNSUPPORTED"
        if spec.execution_domain == "OPTICAL_ZOOM" and not self.supports_optical_zoom:
            return "EXPERIMENTAL"
        if spec.execution_domain == "LENS_FOCUS_OPERATION" and not self.supports_rack_focus:
            return "EXPERIMENTAL"
        if spec.technical_complexity == "very_high":
            return "EXPERIMENTAL"
        if spec.technical_complexity == "high":
            return "EXPERIMENTAL"
        return "RELIABLE"

    def failure_modes_for(self, movement_id: str) -> list[str]:
        return list(self.known_failure_modes.get(movement_id, []))

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "verification_status": self.verification_status,
            "max_duration_s": self.max_duration_s,
            "min_duration_s": self.min_duration_s,
            "supports_optical_zoom": self.supports_optical_zoom,
            "supports_360_orbit": self.supports_360_orbit,
            "supports_rack_focus": self.supports_rack_focus,
            "supports_multi_face_dialogue_motion": self.supports_multi_face_dialogue_motion,
            "reliability_overrides": dict(self.reliability_overrides),
            "known_failure_modes": {k: list(v) for k, v in self.known_failure_modes.items()},
            "notes": self.notes,
        }


PROVIDER_CAPABILITY_PROFILES: dict[str, ProviderCameraCapabilityProfile] = {
    "muse_video_default": ProviderCameraCapabilityProfile(
        provider_id="muse_video_default",
        display_name="Muse AI Video (Standard Browser Pipeline)",
        verification_status="OFFLINE_PROFILE_ONLY",
        max_duration_s=10.0,
        min_duration_s=3.0,
        supports_optical_zoom=False,
        supports_360_orbit=False,
        supports_rack_focus=True,
        supports_multi_face_dialogue_motion=False,
        reliability_overrides={
            "locked_off_static": "RELIABLE",
            "slow_floating_camera": "RELIABLE",
            "slow_push_in": "RELIABLE",
            "dolly_in": "RELIABLE",
            "dolly_out": "RELIABLE",
            "slow_pull_back": "RELIABLE",
            "slow_pan": "RELIABLE",
            "pan_reveal": "RELIABLE",
            "tilt_up": "RELIABLE",
            "tilt_down": "RELIABLE",
            "over_the_shoulder_tracking": "RELIABLE",
            "subtle_handheld": "RELIABLE",
            "steadicam_follow": "RELIABLE",
            "gimbal_tracking": "RELIABLE",
            "slow_zoom_in": "RELIABLE",
            "slow_zoom_out": "RELIABLE",
            "rack_focus": "RELIABLE",
            "foreground_reveal": "RELIABLE",
            "depth_reveal": "RELIABLE",
            "tracking_follow": "RELIABLE",
            "tracking_lead": "RELIABLE",
            "truck_left": "RELIABLE",
            "truck_right": "RELIABLE",
            "pedestal_up": "RELIABLE",
            "pedestal_down": "RELIABLE",
            "micro_slider_left": "RELIABLE",
            "micro_slider_right": "RELIABLE",
            "reveal_from_blur": "RELIABLE",
            "locked_timelapse": "RELIABLE",
            "through_opening_push": "EXPERIMENTAL",
            "pov_walking": "EXPERIMENTAL",
            "vehicle_tracking": "EXPERIMENTAL",
            "drone_push_in": "EXPERIMENTAL",
            "drone_pull_back": "EXPERIMENTAL",
            "drone_fly_over": "EXPERIMENTAL",
            "body_mounted_snorricam": "EXPERIMENTAL",
            "hyperlapse": "EXPERIMENTAL",
            "fpv_drone_swoop": "UNSUPPORTED",
            "crane_up": "EXPERIMENTAL",
            "crane_down": "EXPERIMENTAL",
            "partial_orbit": "EXPERIMENTAL",
            "arc_shot": "EXPERIMENTAL",
            "crash_zoom": "EXPERIMENTAL",
            "dolly_zoom": "EXPERIMENTAL",
            "whip_pan": "PREFER_EDITING",
            "whip_tilt": "PREFER_EDITING",
            "orbit_180": "UNSUPPORTED",
            "orbit_360": "UNSUPPORTED",
            "dutch_roll": "EXPERIMENTAL",
            "aggressive_handheld": "EXPERIMENTAL",
            "whip_pan_transition": "PREFER_EDITING",
            "match_movement_transition": "PREFER_EDITING",
            "object_wipe": "PREFER_EDITING",
            "foreground_occlusion_transition": "PREFER_EDITING",
            "motion_matched_cut": "PREFER_EDITING",
            "push_in_to_close_up": "PREFER_EDITING",
            "pull_back_reveal": "PREFER_EDITING",
        },
        known_failure_modes={
            "orbit_360": ["severe facial identity warp behind 90 degrees", "hallucinated background geometry", "mouth desync"],
            "orbit_180": ["profile-to-back identity drift", "costume symmetry inversion"],
            "dolly_zoom": ["model renders simple digital zoom without background perspective warp"],
            "crash_zoom": ["excessive motion blur smears eyes/mouth", "cuts off speaker mid-word"],
            "whip_pan": ["hallucinates mismatched destination room", "breaks 180-degree screen direction"],
            "fpv_drone_swoop": ["warps architecture and breaks narrative tone"],
            "through_opening_push": ["clips closed glass or doorframe when start frame lacks clear opening"],
            "body_mounted_snorricam": ["subject drifts off center or torso warps against rapid background shift"],
            "hyperlapse": ["architectural strobing and erratic light-trail trajectories"],
            "rack_focus": ["occasionally keeps both foreground and background sharp unless prompt specifies shallow DoF"],
        },
        notes="Conservative Muse AI capability profile derived from forensic evidence. Live benchmark tests require explicit user approval.",
    ),
    "muse_video_v2": ProviderCameraCapabilityProfile(
        provider_id="muse_video_v2",
        display_name="Muse AI Video v2 (Enhanced Motion Control)",
        verification_status="OFFLINE_PROFILE_ONLY",
        max_duration_s=10.0,
        min_duration_s=3.0,
        supports_optical_zoom=True,
        supports_360_orbit=False,
        supports_rack_focus=True,
        supports_multi_face_dialogue_motion=False,
        reliability_overrides={
            "locked_off_static": "RELIABLE",
            "slow_push_in": "RELIABLE",
            "dolly_in": "RELIABLE",
            "dolly_out": "RELIABLE",
            "micro_slider_left": "RELIABLE",
            "micro_slider_right": "RELIABLE",
            "through_opening_push": "RELIABLE",
            "reveal_from_blur": "RELIABLE",
            "locked_timelapse": "RELIABLE",
            "drone_push_in": "RELIABLE",
            "drone_pull_back": "RELIABLE",
            "drone_fly_over": "RELIABLE",
            "partial_orbit": "RELIABLE",
            "arc_shot": "RELIABLE",
            "tracking_follow": "RELIABLE",
            "crane_up": "RELIABLE",
            "rack_focus": "RELIABLE",
            "pov_walking": "EXPERIMENTAL",
            "vehicle_tracking": "EXPERIMENTAL",
            "body_mounted_snorricam": "EXPERIMENTAL",
            "hyperlapse": "EXPERIMENTAL",
            "crash_zoom": "EXPERIMENTAL",
            "dolly_zoom": "EXPERIMENTAL",
            "orbit_180": "EXPERIMENTAL",
            "orbit_360": "UNSUPPORTED",
            "fpv_drone_swoop": "UNSUPPORTED",
        },
        known_failure_modes={
            "orbit_360": ["back-of-head reconstruction artifacts"],
            "dolly_zoom": ["inconsistent perspective warp magnitude"],
            "fpv_drone_swoop": ["high-speed banking distorts building verticals"],
            "body_mounted_snorricam": ["subtle face drift during rapid background motion"],
        },
        notes="Enhanced Muse v2 profile; requires live preflight benchmark before marking BENCHMARKED_LIVE.",
    ),
    "google_veo_3_1": ProviderCameraCapabilityProfile(
        provider_id="google_veo_3_1",
        display_name="Google Veo 3.1",
        verification_status="OFFLINE_PROFILE_ONLY",
        max_duration_s=8.0,
        min_duration_s=4.0,
        supports_optical_zoom=True,
        supports_360_orbit=False,
        supports_rack_focus=True,
        supports_multi_face_dialogue_motion=False,
        reliability_overrides={
            "slow_push_in": "RELIABLE",
            "dolly_out": "RELIABLE",
            "micro_slider_left": "RELIABLE",
            "micro_slider_right": "RELIABLE",
            "through_opening_push": "RELIABLE",
            "pov_walking": "RELIABLE",
            "vehicle_tracking": "RELIABLE",
            "drone_push_in": "RELIABLE",
            "drone_pull_back": "RELIABLE",
            "drone_fly_over": "RELIABLE",
            "reveal_from_blur": "RELIABLE",
            "locked_timelapse": "RELIABLE",
            "partial_orbit": "RELIABLE",
            "arc_shot": "RELIABLE",
            "tracking_follow": "RELIABLE",
            "crane_up": "RELIABLE",
            "rack_focus": "RELIABLE",
            "body_mounted_snorricam": "EXPERIMENTAL",
            "hyperlapse": "EXPERIMENTAL",
            "fpv_drone_swoop": "EXPERIMENTAL",
            "dolly_zoom": "EXPERIMENTAL",
            "crash_zoom": "EXPERIMENTAL",
            "orbit_180": "EXPERIMENTAL",
            "orbit_360": "UNSUPPORTED",
        },
        known_failure_modes={
            "dolly_zoom": ["may prioritize zoom over counter-dolly"],
            "fpv_drone_swoop": ["steep pitch rolls may soften fine mid-dive textures"],
            "hyperlapse": ["occasional light-trail flicker across rapid urban cuts"],
        },
        notes="Offline capability profile for Google Veo 3.1.",
    ),
    "gemini_omni_1_2_flash": ProviderCameraCapabilityProfile(
        provider_id="gemini_omni_1_2_flash",
        display_name="Gemini Omni 1.2 Flash",
        verification_status="OFFLINE_PROFILE_ONLY",
        max_duration_s=10.0,
        min_duration_s=3.0,
        supports_optical_zoom=True,
        supports_360_orbit=False,
        supports_rack_focus=True,
        supports_multi_face_dialogue_motion=False,
        reliability_overrides={
            "slow_push_in": "RELIABLE",
            "dolly_out": "RELIABLE",
            "micro_slider_left": "RELIABLE",
            "micro_slider_right": "RELIABLE",
            "through_opening_push": "RELIABLE",
            "pov_walking": "RELIABLE",
            "vehicle_tracking": "RELIABLE",
            "drone_push_in": "RELIABLE",
            "drone_pull_back": "RELIABLE",
            "drone_fly_over": "RELIABLE",
            "reveal_from_blur": "RELIABLE",
            "locked_timelapse": "RELIABLE",
            "partial_orbit": "RELIABLE",
            "arc_shot": "RELIABLE",
            "tracking_follow": "RELIABLE",
            "crane_up": "RELIABLE",
            "rack_focus": "RELIABLE",
            "body_mounted_snorricam": "EXPERIMENTAL",
            "hyperlapse": "EXPERIMENTAL",
            "fpv_drone_swoop": "EXPERIMENTAL",
            "dolly_zoom": "EXPERIMENTAL",
            "crash_zoom": "EXPERIMENTAL",
            "orbit_180": "EXPERIMENTAL",
            "orbit_360": "UNSUPPORTED",
        },
        known_failure_modes={
            "orbit_360": ["identity drift beyond 120 degrees"],
            "fpv_drone_swoop": ["aggressive banking can introduce horizon wobble in tight spaces"],
        },
        notes="Offline capability profile for Gemini Omni 1.2 Flash.",
    ),
    "synthetic_local": ProviderCameraCapabilityProfile(
        provider_id="synthetic_local",
        display_name="Offline Synthetic CV Test Driver",
        verification_status="SYNTHETIC_TEST_DRIVER",
        max_duration_s=15.0,
        min_duration_s=1.0,
        supports_optical_zoom=True,
        supports_360_orbit=False,
        supports_rack_focus=True,
        supports_multi_face_dialogue_motion=False,
        reliability_overrides={
            "micro_slider_left": "RELIABLE",
            "micro_slider_right": "RELIABLE",
            "through_opening_push": "RELIABLE",
            "pov_walking": "RELIABLE",
            "vehicle_tracking": "RELIABLE",
            "drone_push_in": "RELIABLE",
            "drone_pull_back": "RELIABLE",
            "drone_fly_over": "RELIABLE",
            "reveal_from_blur": "RELIABLE",
            "locked_timelapse": "RELIABLE",
            "body_mounted_snorricam": "EXPERIMENTAL",
            "hyperlapse": "EXPERIMENTAL",
            "fpv_drone_swoop": "EXPERIMENTAL",
            "orbit_360": "UNSUPPORTED",
        },
        known_failure_modes={},
        notes="Deterministic zero-cost local OpenCV synthetic benchmark generator.",
    ),
}


def get_provider_profile(provider_id: str) -> ProviderCameraCapabilityProfile:
    if provider_id not in PROVIDER_CAPABILITY_PROFILES:
        return PROVIDER_CAPABILITY_PROFILES["muse_video_default"]
    return PROVIDER_CAPABILITY_PROFILES[provider_id]


def list_provider_profiles() -> list[dict[str, Any]]:
    return [p.to_dict() for p in PROVIDER_CAPABILITY_PROFILES.values()]


@dataclass(frozen=True)
class ProviderMovementResolution:
    """Result of resolving a requested camera movement against a provider's capabilities."""

    provider_id: str
    requested_movement_id: str
    resolved_movement_id: str
    reliability: str  # RELIABLE | EXPERIMENTAL | UNSUPPORTED | PREFER_EDITING
    execution_stage: str  # VIDEO_GENERATION | LENS_FOCUS | POST_PRODUCTION_EDIT
    downgraded: bool
    downgrade_reason: str
    requires_human_review: bool
    known_failure_modes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["known_failure_modes"] = list(self.known_failure_modes)
        return d


def resolve_movement_for_provider(
    provider_id: str,
    movement_id: str,
    *,
    has_dialogue: bool = False,
    multi_face_visible: bool = False,
    allow_experimental: bool = False,
) -> ProviderMovementResolution:
    """Resolve a requested camera movement for a specific provider without switching providers.

    Enforces:
    1. Provider capability downgrade when UNSUPPORTED (or EXPERIMENTAL when not allowed).
    2. Speaker-isolation safety downgrade when multi-face dialogue is paired with
       high/critical lip-sync risk camera moves (e.g. orbits, whip pans, crash zooms).
    3. Post-production routing when a transition movement has prefer_in_editing=True.
    """
    profile = get_provider_profile(provider_id)
    req_spec = get_movement(movement_id)
    reliability = profile.classify_movement(req_spec)
    reasons: list[str] = []
    cur_spec = req_spec
    downgraded = False

    # Post-production transition routing
    if reliability == "PREFER_EDITING" or cur_spec.prefer_in_editing:
        return ProviderMovementResolution(
            provider_id=profile.provider_id,
            requested_movement_id=req_spec.movement_id,
            resolved_movement_id=cur_spec.movement_id,
            reliability="PREFER_EDITING",
            execution_stage="POST_PRODUCTION_EDIT",
            downgraded=False,
            downgrade_reason="Routed to post-production EDL transition for predictable continuity.",
            requires_human_review=False,
            known_failure_modes=tuple(profile.failure_modes_for(cur_spec.movement_id)),
        )

    # Walk fallback chain if UNSUPPORTED or disallowed EXPERIMENTAL
    visited: set[str] = {cur_spec.movement_id}
    while True:
        rel = profile.classify_movement(cur_spec)
        if rel == "UNSUPPORTED":
            reasons.append(f"'{cur_spec.movement_id}' is UNSUPPORTED on provider '{profile.provider_id}'")
            fb = cur_spec.fallback_movement_id
            if fb in visited or fb not in CAMERA_MOVEMENT_REGISTRY:
                cur_spec = get_movement("locked_off_static")
                downgraded = True
                break
            visited.add(fb)
            cur_spec = get_movement(fb)
            downgraded = True
            continue
        if rel == "EXPERIMENTAL" and not allow_experimental:
            reasons.append(
                f"'{cur_spec.movement_id}' is EXPERIMENTAL on '{profile.provider_id}' and allow_experimental=False"
            )
            fb = cur_spec.fallback_movement_id
            if fb in visited or fb not in CAMERA_MOVEMENT_REGISTRY:
                cur_spec = get_movement("locked_off_static")
                downgraded = True
                break
            visited.add(fb)
            cur_spec = get_movement(fb)
            downgraded = True
            continue
        break

    # Dialogue / multi-face lip-sync protection
    if has_dialogue and cur_spec.lipsync_risk in {"high", "critical"}:
        reasons.append(
            f"'{cur_spec.movement_id}' has lipsync_risk={cur_spec.lipsync_risk} during spoken dialogue"
        )
        fb = cur_spec.fallback_movement_id
        while fb in CAMERA_MOVEMENT_REGISTRY and get_movement(fb).lipsync_risk in {"high", "critical"}:
            nxt = get_movement(fb).fallback_movement_id
            if nxt == fb:
                fb = "locked_off_static"
                break
            fb = nxt
        cur_spec = get_movement(fb if fb in CAMERA_MOVEMENT_REGISTRY else "locked_off_static")
        downgraded = True

    if has_dialogue and multi_face_visible and not profile.supports_multi_face_dialogue_motion:
        if cur_spec.motion_intensity in {"moderate", "aggressive"} or cur_spec.lipsync_risk != "low":
            reasons.append(
                f"multi-face dialogue on '{profile.provider_id}' forbids high-motion '{cur_spec.movement_id}'"
            )
            cur_spec = get_movement(
                "over_the_shoulder_tracking" if cur_spec.movement_id != "locked_off_static" else "locked_off_static"
            )
            if cur_spec.lipsync_risk != "low":
                cur_spec = get_movement("locked_off_static")
            downgraded = True

    final_rel = profile.classify_movement(cur_spec)
    stage = (
        "LENS_FOCUS"
        if cur_spec.execution_domain == "LENS_FOCUS_OPERATION"
        else ("POST_PRODUCTION_EDIT" if final_rel == "PREFER_EDITING" else "VIDEO_GENERATION")
    )
    return ProviderMovementResolution(
        provider_id=profile.provider_id,
        requested_movement_id=req_spec.movement_id,
        resolved_movement_id=cur_spec.movement_id,
        reliability=final_rel,
        execution_stage=stage,
        downgraded=downgraded,
        downgrade_reason="; ".join(reasons),
        requires_human_review=(final_rel == "EXPERIMENTAL"),
        known_failure_modes=tuple(profile.failure_modes_for(cur_spec.movement_id)),
    )


@dataclass(frozen=True)
class CameraBenchmarkCase:
    case_id: str
    movement_id: str
    provider_id: str
    duration_s: float
    prompt_excerpt: str
    expected_motion_type: str


@dataclass
class CameraBenchmarkResult:
    case_id: str
    movement_id: str
    provider_id: str
    execution_mode: str  # OFFLINE_SYNTHETIC | LIVE_PROVIDER
    resolved_movement_id: str
    provider_reliability: str
    execution_stage: str
    downgraded: bool
    optical_flow_measured: dict[str, Any]
    qa_status: str  # PASS | FAIL | REVIEW_REQUIRED | UNKNOWN
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CameraBenchmarkReport:
    provider_id: str
    execution_mode: str  # OFFLINE_SYNTHETIC | LIVE_PROVIDER
    created_at: str
    total_cases: int
    passed_cases: int
    review_cases: int
    failed_cases: int
    downgraded_cases: int
    results: list[CameraBenchmarkResult] = field(default_factory=list)
    paid_calls_executed: int = 0
    caveat: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "execution_mode": self.execution_mode,
            "created_at": self.created_at,
            "total_cases": self.total_cases,
            "passed_cases": self.passed_cases,
            "review_cases": self.review_cases,
            "failed_cases": self.failed_cases,
            "downgraded_cases": self.downgraded_cases,
            "paid_calls_executed": self.paid_calls_executed,
            "caveat": self.caveat,
            "results": [r.to_dict() for r in self.results],
        }


class CameraBenchmarkSuite:
    """Phase 10 preflight camera movement benchmark suite (12 canonical movements)."""

    def __init__(self, provider_id: str = "muse_video_default") -> None:
        self.provider_id = provider_id
        self.profile = get_provider_profile(provider_id)

    def build_cases(self) -> list[CameraBenchmarkCase]:
        cases: list[CameraBenchmarkCase] = []
        for idx, mid in enumerate(BENCHMARK_MOVEMENT_IDS, start=1):
            spec = get_movement(mid)
            cases.append(
                CameraBenchmarkCase(
                    case_id=f"BM_{idx:02d}_{mid.upper()}",
                    movement_id=mid,
                    provider_id=self.provider_id,
                    duration_s=4.0,
                    prompt_excerpt=spec.prompt_template,
                    expected_motion_type=str(spec.qa_validation_criteria.get("expected_flow", "static")),
                )
            )
        return cases

    def run_live_provider_benchmarks(self, *, allow_paid_calls: bool = False) -> CameraBenchmarkReport:
        """Guardrail: blocks live/paid Muse AI benchmark execution unless explicitly approved."""
        if not allow_paid_calls:
            raise PaidProviderCallBlockedError(
                "Live Muse AI / video provider benchmark calls require explicit user approval "
                "(allow_paid_calls=True). Use run_offline_synthetic_benchmarks() for zero-cost verification."
            )
        raise NotImplementedError(
            "Live provider execution must be triggered through an approved browser/API runner session."
        )

    def run_offline_synthetic_benchmarks(self, work_dir: Path | str) -> CameraBenchmarkReport:
        """Generate deterministic synthetic CV clips for all 12 benchmark movements and run optical-flow QA."""
        from .qa import evaluate_clip_camera_motion, generate_synthetic_camera_clip

        out_dir = Path(work_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        results: list[CameraBenchmarkResult] = []

        for case in self.build_cases():
            res = resolve_movement_for_provider(
                self.provider_id,
                case.movement_id,
                has_dialogue=False,
                multi_face_visible=False,
                allow_experimental=True,
            )
            clip_path = out_dir / f"{case.case_id.lower()}.mp4"
            # Generate synthetic clip matching the resolved movement so we validate CV detection end-to-end
            synth_motion = get_movement(res.resolved_movement_id).qa_validation_criteria.get(
                "expected_flow", "static"
            )
            generate_synthetic_camera_clip(
                clip_path,
                motion_kind=str(synth_motion),
                duration_s=2.0,
                fps=24,
                width=320,
                height=180,
            )
            qa_res = evaluate_clip_camera_motion(
                clip_path,
                expected_movement_id=res.resolved_movement_id,
                shot_id=case.case_id,
            )
            results.append(
                CameraBenchmarkResult(
                    case_id=case.case_id,
                    movement_id=case.movement_id,
                    provider_id=self.provider_id,
                    execution_mode="OFFLINE_SYNTHETIC",
                    resolved_movement_id=res.resolved_movement_id,
                    provider_reliability=res.reliability,
                    execution_stage=res.execution_stage,
                    downgraded=res.downgraded,
                    optical_flow_measured=qa_res.measured_metrics,
                    qa_status=qa_res.status,
                    notes=(
                        f"Offline synthetic CV verification (motion={synth_motion}). "
                        + (res.downgrade_reason if res.downgrade_reason else "No downgrade required.")
                    ),
                )
            )

        return CameraBenchmarkReport(
            provider_id=self.provider_id,
            execution_mode="OFFLINE_SYNTHETIC",
            created_at=_utc_now(),
            total_cases=len(results),
            passed_cases=sum(1 for r in results if r.qa_status == "PASS"),
            review_cases=sum(1 for r in results if r.qa_status == "REVIEW_REQUIRED"),
            failed_cases=sum(1 for r in results if r.qa_status == "FAIL"),
            downgraded_cases=sum(1 for r in results if r.downgraded),
            results=results,
            paid_calls_executed=0,
            caveat=(
                "Executed with deterministic offline synthetic clips (0 paid provider calls). "
                "Real Muse AI / Veo movement adherence requires approved live provider benchmarks."
            ),
        )
