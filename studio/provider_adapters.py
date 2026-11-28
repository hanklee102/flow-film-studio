"""Phase 6 — Standardized Media Generation Provider Adapters & Subagent Claim Verifier.

Treats Muse AI, Google Flow, and local synthetic fixtures as replaceable adapters
that always return standardized generation records, register outputs through the
local ArtifactRegistry, never silently switch providers/models, and never allow
a cloud browser subagent to bypass local media inspection and QA.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import subprocess
from typing import Any
import uuid

from .artifact_registry import ArtifactRecord, ArtifactRegistry, compute_sha256, inspect_media_file
from .postprod import _popen_kwargs, find_ffmpeg
from .production_contract import ProductionContract, ShotContractSpec, frames_to_seconds

__all__ = [
    "ProviderAdapterError",
    "ProviderSwitchingForbiddenError",
    "SubagentVerificationError",
    "ProviderGenerationRequest",
    "ProviderGenerationResult",
    "MediaProviderAdapter",
    "MuseProviderAdapter",
    "GoogleFlowProviderAdapter",
    "SyntheticLocalProviderAdapter",
    "SubagentClaimVerification",
    "verify_cloud_subagent_report",
]


class ProviderAdapterError(RuntimeError):
    """Raised on provider execution failure."""


class ProviderSwitchingForbiddenError(ProviderAdapterError):
    """Raised when an operation attempts to silently switch provider or model."""


class SubagentVerificationError(RuntimeError):
    """Raised when an unverified cloud subagent report tries to promote or release assets."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compute_prompt_hash(prompt_text: str, ref_paths: list[str] | None = None) -> str:
    h = hashlib.sha256()
    h.update((prompt_text or "").encode("utf-8"))
    for rp in sorted(ref_paths or []):
        h.update(b"|")
        h.update(str(rp).encode("utf-8"))
    return h.hexdigest()


@dataclass(frozen=True)
class ProviderGenerationRequest:
    request_id: str
    production_id: str
    shot_id: str
    prompt_text: str
    expected_duration_frames: int
    fps_num: int = 24
    fps_den: int = 1
    width: int = 1920
    height: int = 1080
    aspect_ratio: str = "16:9"
    reference_paths: tuple[str, ...] = ()
    requested_provider: str = ""
    requested_model: str | None = None
    output_dir: str = ""

    @property
    def prompt_hash(self) -> str:
        return compute_prompt_hash(self.prompt_text, list(self.reference_paths))


@dataclass
class ProviderGenerationResult:
    request_id: str
    production_id: str
    shot_id: str
    provider: str
    model_id: str | None  # Explicitly None when remote provider hides internal model tag
    generation_status: str  # SUCCEEDED | FAILED | TIMEOUT | BLOCKED
    result_uri: str = ""
    local_path: str = ""
    content_hash: str = ""
    actual_duration_frames: int | None = None
    provider_metadata: dict[str, Any] = field(default_factory=dict)
    retry_count: int = 0
    errors: list[str] = field(default_factory=list)
    artifact_id: str = ""
    completed_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MediaProviderAdapter(ABC):
    """Replaceable media generation adapter enforcing local inspection & no silent switching."""

    provider_name: str = "unknown"
    declared_model_id: str | None = None

    def enforce_no_silent_switch(self, req: ProviderGenerationRequest) -> None:
        if req.requested_provider and req.requested_provider.strip().lower() != self.provider_name.lower():
            raise ProviderSwitchingForbiddenError(
                f"Silent provider switch forbidden: request pinned to '{req.requested_provider}', "
                f"adapter is '{self.provider_name}'."
            )
        if (
            req.requested_model
            and self.declared_model_id
            and req.requested_model.strip().lower() != self.declared_model_id.lower()
        ):
            raise ProviderSwitchingForbiddenError(
                f"Silent model switch forbidden: request pinned to '{req.requested_model}', "
                f"adapter model is '{self.declared_model_id}'."
            )

    @abstractmethod
    def _execute_generation(self, req: ProviderGenerationRequest, attempt: int) -> tuple[str, Path | None, dict[str, Any]]:
        """Execute one generation attempt and return (result_uri, local_downloaded_path, provider_metadata)."""

    def generate_and_register(
        self,
        req: ProviderGenerationRequest,
        registry: ArtifactRegistry,
        *,
        max_retries: int = 2,
        require_audio: bool = True,
    ) -> tuple[ProviderGenerationResult, ArtifactRecord | None]:
        """Run bounded generation attempts, download/inspect locally, and register in ArtifactRegistry."""
        self.enforce_no_silent_switch(req)

        # Idempotency guard: if an APPROVED artifact already exists for this shot, do NOT overwrite or duplicate!
        existing_approved = registry.get_approved_for_shot(req.production_id, req.shot_id, "video_clip")
        if existing_approved is not None:
            return (
                ProviderGenerationResult(
                    request_id=req.request_id,
                    production_id=req.production_id,
                    shot_id=req.shot_id,
                    provider=existing_approved.generator_provider,
                    model_id=existing_approved.model_id,
                    generation_status="SUCCEEDED",
                    result_uri=existing_approved.path_or_uri,
                    local_path=existing_approved.path_or_uri,
                    content_hash=existing_approved.sha256,
                    actual_duration_frames=existing_approved.actual_duration_frames,
                    provider_metadata={"reused_approved_artifact": True},
                    retry_count=0,
                    artifact_id=existing_approved.artifact_id,
                ),
                existing_approved,
            )

        errors: list[str] = []
        last_record: ArtifactRecord | None = None
        last_uri = ""
        last_path = ""
        last_meta: dict[str, Any] = {}

        total_attempts = max(1, int(max_retries) + 1)
        for attempt_idx in range(1, total_attempts + 1):
            try:
                uri, local_p, p_meta = self._execute_generation(req, attempt_idx)
                last_uri = uri
                last_meta = dict(p_meta or {})
                if local_p is None or not Path(local_p).is_file():
                    errors.append(f"attempt_{attempt_idx}:download_missing")
                    continue

                last_path = str(local_p)
                rec = registry.ingest_and_verify_media(
                    production_id=req.production_id,
                    artifact_type="video_clip",
                    local_path=local_p,
                    shot_id=req.shot_id,
                    generator_provider=self.provider_name,
                    model_id=self.declared_model_id,
                    prompt_hash=req.prompt_hash,
                    expected_duration_frames=req.expected_duration_frames,
                    fps_num=req.fps_num,
                    fps_den=req.fps_den,
                    require_audio=require_audio,
                    require_video=True,
                )
                last_record = rec
                if rec.validation_status == "VERIFIED":
                    return (
                        ProviderGenerationResult(
                            request_id=req.request_id,
                            production_id=req.production_id,
                            shot_id=req.shot_id,
                            provider=self.provider_name,
                            model_id=self.declared_model_id,
                            generation_status="SUCCEEDED",
                            result_uri=uri,
                            local_path=str(local_p),
                            content_hash=rec.sha256,
                            actual_duration_frames=rec.actual_duration_frames,
                            provider_metadata=last_meta,
                            retry_count=attempt_idx - 1,
                            errors=errors,
                            artifact_id=rec.artifact_id,
                        ),
                        rec,
                    )
                errors.append(f"attempt_{attempt_idx}:media_rejected:{rec.validation_notes}")
            except ProviderSwitchingForbiddenError:
                raise
            except TimeoutError as exc:
                errors.append(f"attempt_{attempt_idx}:timeout:{exc}")
            except Exception as exc:
                errors.append(f"attempt_{attempt_idx}:error:{exc}")

        return (
            ProviderGenerationResult(
                request_id=req.request_id,
                production_id=req.production_id,
                shot_id=req.shot_id,
                provider=self.provider_name,
                model_id=self.declared_model_id,
                generation_status="FAILED",
                result_uri=last_uri,
                local_path=last_path,
                content_hash=last_record.sha256 if last_record else "",
                actual_duration_frames=last_record.actual_duration_frames if last_record else None,
                provider_metadata=last_meta,
                retry_count=total_attempts - 1,
                errors=errors,
                artifact_id=last_record.artifact_id if last_record else "",
            ),
            last_record,
        )


class MuseProviderAdapter(MediaProviderAdapter):
    """Adapter wrapping Muse AI (studio/muse.py) with mandatory local download & FFprobe verification."""

    provider_name = "muse_ai"
    declared_model_id = None  # Muse web UI does not expose exact model build tag; never fabricate

    def __init__(self, muse_page: Any | None = None, *, downloader: Any | None = None) -> None:
        self.muse_page = muse_page
        self.downloader = downloader

    def _execute_generation(self, req: ProviderGenerationRequest, attempt: int) -> tuple[str, Path | None, dict[str, Any]]:
        if self.downloader is not None:
            return self.downloader(req, attempt)
        if self.muse_page is None:
            raise ProviderAdapterError("MuseProviderAdapter requires an initialized MusePage or explicit downloader.")
        out_dir = Path(req.output_dir or ".")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"{req.shot_id}_attempt_{attempt:02d}.mp4"
        # Defer to MusePage synchronous/async hook if provided
        if hasattr(self.muse_page, "generate_video_sync"):
            meta = self.muse_page.generate_video_sync(
                prompt=req.prompt_text,
                out_path=out_file,
                aspect_ratio=req.aspect_ratio,
                ref_paths=list(req.reference_paths),
            )
            return str(meta.get("thread_url") or out_file), out_file, dict(meta or {})
        raise ProviderAdapterError(
            "Live Muse AI browser generation requires explicit async session execution and user approval before paid calls."
        )


class GoogleFlowProviderAdapter(MediaProviderAdapter):
    """Adapter wrapping Google Flow (studio/google_flow.py) without silent model switching."""

    provider_name = "google_flow"

    def __init__(self, controller: Any | None = None, *, model_id: str = "veo_3_1", executor: Any | None = None) -> None:
        self.controller = controller
        self.declared_model_id = model_id
        self.executor = executor

    def _execute_generation(self, req: ProviderGenerationRequest, attempt: int) -> tuple[str, Path | None, dict[str, Any]]:
        if self.executor is not None:
            return self.executor(req, attempt)
        raise ProviderAdapterError("GoogleFlowProviderAdapter requires an explicit executor or live controller session.")


class SyntheticLocalProviderAdapter(MediaProviderAdapter):
    """Deterministic local FFmpeg clip generator for offline regression & acceptance tests (zero paid calls)."""

    provider_name = "synthetic_local"
    declared_model_id = "ffmpeg_synthetic_v1"

    def __init__(
        self,
        *,
        duration_overrides_frames: dict[str, int] | None = None,
        fail_attempts_before_success: dict[str, int] | None = None,
        corrupt_shots: set[str] | None = None,
        speech_freq_hz: float = 440.0,
        speech_windows_frames: dict[str, tuple[int, int]] | None = None,
        ffmpeg_bin: str | None = None,
    ) -> None:
        self.duration_overrides_frames = dict(duration_overrides_frames or {})
        self.fail_attempts_before_success = dict(fail_attempts_before_success or {})
        self.corrupt_shots = set(corrupt_shots or set())
        self.speech_freq_hz = float(speech_freq_hz)
        self.speech_windows_frames = dict(speech_windows_frames or {})
        self.ffmpeg_bin = ffmpeg_bin or find_ffmpeg()
        self.call_log: list[dict[str, Any]] = []

    def _execute_generation(self, req: ProviderGenerationRequest, attempt: int) -> tuple[str, Path | None, dict[str, Any]]:
        self.call_log.append({"shot_id": req.shot_id, "attempt": attempt, "request_id": req.request_id})

        fail_until = self.fail_attempts_before_success.get(req.shot_id, 0)
        if attempt <= fail_until:
            raise ProviderAdapterError(f"Simulated transient provider failure for {req.shot_id} attempt {attempt}")

        out_dir = Path(req.output_dir or ".")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"{req.shot_id}_attempt_{attempt:02d}.mp4"

        if req.shot_id in self.corrupt_shots:
            out_file.write_bytes(b"NOT_A_VALID_MP4_STREAM_CORRUPT_HEADER_0000")
            return f"synthetic://{req.shot_id}", out_file, {"simulated_corrupt": True}

        actual_frames = self.duration_overrides_frames.get(req.shot_id, req.expected_duration_frames)
        dur_sec = frames_to_seconds(actual_frames, req.fps_num, req.fps_den)
        fps_str = f"{req.fps_num}/{req.fps_den}"

        # Build audio filter: if a speech window is defined, emit audible tone inside window and quiet ambience outside
        if req.shot_id in self.speech_windows_frames:
            s_f, e_f = self.speech_windows_frames[req.shot_id]
            s_sec = frames_to_seconds(s_f, req.fps_num, req.fps_den)
            e_sec = frames_to_seconds(e_f, req.fps_num, req.fps_den)
            af = (
                f"volume='if(between(t,{s_sec:.4f},{e_sec:.4f}),0.22,0.0005)':eval=frame,"
                f"aformat=sample_rates=48000:channel_layouts=stereo"
            )
        else:
            af = "volume=0.18,aformat=sample_rates=48000:channel_layouts=stereo"

        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={req.width}x{req.height}:rate={fps_str}:duration={dur_sec:.6f}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={self.speech_freq_hz}:sample_rate=48000:duration={dur_sec:.6f}",
            "-af",
            af,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-r",
            fps_str,
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-b:a",
            "128k",
            "-shortest",
            str(out_file),
        ]
        subprocess.run(cmd, check=True, timeout=60, **_popen_kwargs())
        return (
            f"synthetic://{req.production_id}/{req.shot_id}",
            out_file,
            {"synthetic": True, "generated_frames": actual_frames},
        )


@dataclass
class SubagentClaimVerification:
    trusted: bool
    status: str  # VERIFIED | REJECTED
    claimed_status: str
    verified_master_hash: str
    measured_duration_frames: int
    target_duration_frames: int
    tolerance_frames: int
    discrepancies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def verify_cloud_subagent_report(
    subagent_report: dict[str, Any],
    contract: ProductionContract,
    *,
    local_master_path: Path | str | None = None,
    edl_signature: str | None = None,
) -> SubagentClaimVerification:
    """Independently verify an untrusted cloud browser subagent completion report.

    A cloud subagent reporting COMPLETED/SUCCESS can NEVER bypass local FFprobe
    verification, SHA-256 checks, EDL signature verification, or frame tolerance checks.
    """
    claimed_status = str(subagent_report.get("status") or subagent_report.get("claimed_status") or "UNKNOWN")
    discrepancies: list[str] = []

    if contract.qa_policy.allow_cloud_subagent_bypass:
        discrepancies.append("policy_violation:allow_cloud_subagent_bypass_must_be_false")

    candidate_path = Path(local_master_path or subagent_report.get("local_path") or subagent_report.get("master_path") or "")
    if not str(candidate_path) or not candidate_path.is_file():
        discrepancies.append(f"claimed_master_missing_locally:{candidate_path}")
        return SubagentClaimVerification(
            trusted=False,
            status="REJECTED",
            claimed_status=claimed_status,
            verified_master_hash="",
            measured_duration_frames=0,
            target_duration_frames=contract.target_duration_frames,
            tolerance_frames=contract.duration_tolerance_frames,
            discrepancies=discrepancies,
        )

    actual_hash = compute_sha256(candidate_path)
    claimed_hash = str(subagent_report.get("sha256") or "").strip().lower()
    if claimed_hash and claimed_hash != actual_hash.lower():
        discrepancies.append(f"sha256_mismatch:claimed={claimed_hash[:12]}!=actual={actual_hash[:12]}")

    if edl_signature:
        reported_sig = str(subagent_report.get("edl_signature") or "").strip()
        if reported_sig != edl_signature:
            discrepancies.append(f"edl_signature_mismatch:reported='{reported_sig[:12]}'!=expected='{edl_signature[:12]}'")

    meta = inspect_media_file(candidate_path, fps_num=contract.fps_num, fps_den=contract.fps_den)
    if not meta.get("ok"):
        discrepancies.append(f"local_ffprobe_failed:{meta.get('error')}")
        return SubagentClaimVerification(
            trusted=False,
            status="REJECTED",
            claimed_status=claimed_status,
            verified_master_hash=actual_hash,
            measured_duration_frames=0,
            target_duration_frames=contract.target_duration_frames,
            tolerance_frames=contract.duration_tolerance_frames,
            discrepancies=discrepancies,
        )

    measured_frames = int(meta["actual_duration_frames"])
    delta_frames = abs(measured_frames - contract.target_duration_frames)
    if delta_frames > contract.duration_tolerance_frames:
        discrepancies.append(
            f"runtime_breach:measured={measured_frames}f vs target={contract.target_duration_frames}f "
            f"(delta={delta_frames}f > tolerance={contract.duration_tolerance_frames}f)"
        )

    if int(meta.get("width") or 0) != contract.resolution.width or int(meta.get("height") or 0) != contract.resolution.height:
        discrepancies.append(
            f"resolution_mismatch:{meta.get('width')}x{meta.get('height')}!={contract.resolution.width}x{contract.resolution.height}"
        )

    if not meta.get("has_audio"):
        discrepancies.append("missing_audio_stream")

    ok = len(discrepancies) == 0
    return SubagentClaimVerification(
        trusted=ok,
        status="VERIFIED" if ok else "REJECTED",
        claimed_status=claimed_status,
        verified_master_hash=actual_hash,
        measured_duration_frames=measured_frames,
        target_duration_frames=contract.target_duration_frames,
        tolerance_frames=contract.duration_tolerance_frames,
        discrepancies=discrepancies,
    )
