"""Phase 3 — Persistent Artifact Registry with Provenance & Promotion Guards.

Tracks every source and derived artifact by SHA-256 content hash, generation
attempt, prompt hash, media codec metadata, and validation/approval state.
Prevents unverified or corrupted assets from entering approved timelines and
prevents retries from creating duplicate approved assets.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import uuid

from .postprod import _popen_kwargs, find_ffmpeg, find_ffprobe
from .production_contract import seconds_to_frames

__all__ = [
    "ArtifactRegistryError",
    "UnverifiedArtifactPromotionError",
    "VALID_VALIDATION_STATUSES",
    "ArtifactRecord",
    "PromptVersionRecord",
    "compute_sha256",
    "inspect_media_file",
    "ArtifactRegistry",
]

VALID_VALIDATION_STATUSES: frozenset[str] = frozenset(
    {"UNVERIFIED", "VERIFIED", "REJECTED", "APPROVED"}
)


class ArtifactRegistryError(RuntimeError):
    """Base error for ArtifactRegistry operations."""


class UnverifiedArtifactPromotionError(ArtifactRegistryError):
    """Raised when attempting to promote an unverified or rejected artifact."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compute_sha256(path: Path | str) -> str:
    """Compute hex SHA-256 digest of a file on disk."""
    p = Path(path)
    h = hashlib.sha256()
    with p.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _parse_fps_rational(raw: Any) -> tuple[int, int] | None:
    if not raw:
        return None
    s = str(raw).strip()
    if s in ("0/0", "N/A", ""):
        return None
    if "/" in s:
        try:
            a, b = s.split("/", 1)
            n, d = int(a), int(b)
            if n > 0 and d > 0:
                f = Fraction(n, d)
                return f.numerator, f.denominator
        except ValueError:
            return None
    try:
        f = Fraction(str(float(s))).limit_denominator(1001)
        if f.numerator > 0 and f.denominator > 0:
            return f.numerator, f.denominator
    except (ValueError, ZeroDivisionError):
        return None
    return None


def inspect_media_file(
    media_path: Path | str,
    *,
    fps_num: int = 24,
    fps_den: int = 1,
    ffmpeg_bin: str | None = None,
) -> dict[str, Any]:
    """Probe local media file using real FFprobe (used uniformly for local and cloud assets)."""
    p = Path(media_path)
    if not p.is_file():
        return {"ok": False, "error": f"file_not_found:{p}", "size_bytes": 0}
    size_bytes = p.stat().st_size
    if size_bytes <= 0:
        return {"ok": False, "error": "empty_file", "size_bytes": 0}

    ff = ffmpeg_bin or find_ffmpeg()
    fp = find_ffprobe(ff)
    try:
        proc = subprocess.run(
            [fp, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(p)],
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=30,
            check=False,
            **_popen_kwargs(),
        )
    except Exception as exc:
        return {"ok": False, "error": f"ffprobe_exec_error:{exc}", "size_bytes": size_bytes}

    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return {
            "ok": False,
            "error": f"ffprobe_failed:{(proc.stderr or 'invalid_media').strip()[:200]}",
            "size_bytes": size_bytes,
        }

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"ffprobe_json_error:{exc}", "size_bytes": size_bytes}

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    if not streams:
        return {"ok": False, "error": "no_media_streams", "size_bytes": size_bytes}

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    dur_raw = fmt.get("duration") or (v_stream or {}).get("duration") or (a_stream or {}).get("duration")
    try:
        duration_sec = float(dur_raw) if dur_raw is not None else 0.0
    except (TypeError, ValueError):
        duration_sec = 0.0

    v_dur_raw = (v_stream or {}).get("duration")
    a_dur_raw = (a_stream or {}).get("duration")
    video_dur_sec = float(v_dur_raw) if v_dur_raw not in (None, "N/A") else duration_sec
    audio_dur_sec = float(a_dur_raw) if a_dur_raw not in (None, "N/A") else (duration_sec if a_stream else 0.0)

    detected_fps = _parse_fps_rational((v_stream or {}).get("avg_frame_rate") or (v_stream or {}).get("r_frame_rate"))
    nb_frames_raw = (v_stream or {}).get("nb_frames")
    if nb_frames_raw and str(nb_frames_raw).isdigit() and detected_fps == (fps_num, fps_den):
        actual_frames = int(nb_frames_raw)
    else:
        actual_frames = seconds_to_frames(video_dur_sec if v_stream else duration_sec, fps_num, fps_den)

    audio_frames = seconds_to_frames(audio_dur_sec, fps_num, fps_den) if a_stream else 0

    return {
        "ok": True,
        "error": "",
        "size_bytes": size_bytes,
        "format_name": str(fmt.get("format_name") or ""),
        "duration_sec": round(duration_sec, 6),
        "video_duration_sec": round(video_dur_sec, 6) if v_stream else 0.0,
        "audio_duration_sec": round(audio_dur_sec, 6) if a_stream else 0.0,
        "actual_duration_frames": actual_frames,
        "audio_duration_frames": audio_frames,
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
        "video_codec": str((v_stream or {}).get("codec_name") or "").lower(),
        "width": int((v_stream or {}).get("width") or 0),
        "height": int((v_stream or {}).get("height") or 0),
        "pix_fmt": str((v_stream or {}).get("pix_fmt") or ""),
        "fps_rational": list(detected_fps) if detected_fps else None,
        "nb_frames": int(nb_frames_raw) if (nb_frames_raw and str(nb_frames_raw).isdigit()) else None,
        "audio_codec": str((a_stream or {}).get("codec_name") or "").lower(),
        "sample_rate": int((a_stream or {}).get("sample_rate") or 0) if a_stream else 0,
        "channels": int((a_stream or {}).get("channels") or 0) if a_stream else 0,
        "bit_rate": int(fmt.get("bit_rate") or 0) if str(fmt.get("bit_rate") or "").isdigit() else 0,
    }


@dataclass
class ArtifactRecord:
    artifact_id: str
    production_id: str
    artifact_type: str
    path_or_uri: str
    shot_id: str | None = None
    scene_id: str | None = None
    sha256: str = ""
    source_asset_ids: list[str] = field(default_factory=list)
    generator_provider: str = "UNKNOWN"
    model_id: str | None = None  # Never fabricated; None if provider did not expose it
    prompt_hash: str = ""
    generation_attempt: int = 1
    expected_duration_frames: int | None = None
    actual_duration_frames: int | None = None
    codec_metadata: dict[str, Any] = field(default_factory=dict)
    validation_status: str = "UNVERIFIED"  # UNVERIFIED | VERIFIED | REJECTED | APPROVED
    approval_version: int = 0
    validation_notes: str = ""
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)

    def __post_init__(self) -> None:
        if self.validation_status not in VALID_VALIDATION_STATUSES:
            raise ValueError(f"Invalid validation_status '{self.validation_status}'")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArtifactRecord:
        return cls(**data)


@dataclass
class PromptVersionRecord:
    """Versioned provenance record for one compiled Muse AI shot prompt and its QA outcomes."""

    version_id: str
    production_id: str
    shot_id: str
    prompt_template_version: str
    prompt_sha256: str
    compiled_prompt: str
    negative_prompt: str
    model_identity: str
    provider: str
    reference_asset_hashes: dict[str, str] = field(default_factory=dict)
    generation_params: dict[str, Any] = field(default_factory=dict)
    artifact_id: str | None = None
    parent_version_id: str | None = None
    changed_variable: str | None = None
    qa_outcome: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PromptVersionRecord:
        return cls(**data)


class ArtifactRegistry:
    """Persistent registry of all source and derived artifacts with strict promotion controls."""

    def __init__(self, registry_path: Path | str) -> None:
        self.path = Path(registry_path)
        self._records: dict[str, ArtifactRecord] = {}
        self._prompt_versions: dict[str, PromptVersionRecord] = {}
        self._ab_experiments: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for item in raw.get("artifacts") or []:
                rec = ArtifactRecord.from_dict(item)
                self._records[rec.artifact_id] = rec
            for pv in raw.get("prompt_versions") or []:
                pvr = PromptVersionRecord.from_dict(pv)
                self._prompt_versions[pvr.version_id] = pvr
            self._ab_experiments = list(raw.get("ab_experiments") or [])
        except Exception:
            self._records = {}
            self._prompt_versions = {}
            self._ab_experiments = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "4.2.0",
            "updated_at": _utc_now(),
            "artifacts": [r.to_dict() for r in self._records.values()],
            "prompt_versions": [p.to_dict() for p in self._prompt_versions.values()],
            "ab_experiments": list(self._ab_experiments),
        }
        data = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(dir=str(self.path.parent), prefix=".registry.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def next_attempt_number(self, production_id: str, shot_id: str | None, artifact_type: str) -> int:
        existing = [
            r.generation_attempt
            for r in self._records.values()
            if r.production_id == production_id and r.shot_id == shot_id and r.artifact_type == artifact_type
        ]
        return (max(existing) + 1) if existing else 1

    def register(
        self,
        *,
        production_id: str,
        artifact_type: str,
        path_or_uri: str | Path,
        shot_id: str | None = None,
        scene_id: str | None = None,
        sha256: str = "",
        source_asset_ids: list[str] | None = None,
        generator_provider: str = "UNKNOWN",
        model_id: str | None = None,
        prompt_hash: str = "",
        generation_attempt: int | None = None,
        expected_duration_frames: int | None = None,
        actual_duration_frames: int | None = None,
        codec_metadata: dict[str, Any] | None = None,
        validation_status: str = "UNVERIFIED",
        artifact_id: str | None = None,
    ) -> ArtifactRecord:
        """Register an artifact record. Defaults to UNVERIFIED until locally validated."""
        if validation_status == "APPROVED":
            raise UnverifiedArtifactPromotionError(
                "Artifacts cannot be registered directly as APPROVED; call ingest/verify then promote_artifact()."
            )

        path_str = str(path_or_uri)
        p = Path(path_str)
        computed_hash = sha256 or (compute_sha256(p) if p.is_file() else "")
        attempt = (
            int(generation_attempt)
            if generation_attempt is not None
            else self.next_attempt_number(production_id, shot_id, artifact_type)
        )
        aid = artifact_id or f"art_{artifact_type}_{shot_id or scene_id or 'prod'}_{attempt:02d}_{uuid.uuid4().hex[:8]}"

        rec = ArtifactRecord(
            artifact_id=aid,
            production_id=production_id,
            shot_id=shot_id,
            scene_id=scene_id,
            artifact_type=artifact_type,
            path_or_uri=path_str,
            sha256=computed_hash,
            source_asset_ids=list(source_asset_ids or []),
            generator_provider=generator_provider,
            model_id=model_id,
            prompt_hash=prompt_hash,
            generation_attempt=attempt,
            expected_duration_frames=expected_duration_frames,
            actual_duration_frames=actual_duration_frames,
            codec_metadata=dict(codec_metadata or {}),
            validation_status=validation_status,
            approval_version=0,
        )
        self._records[rec.artifact_id] = rec
        self._save()
        return rec

    def ingest_and_verify_media(
        self,
        *,
        production_id: str,
        artifact_type: str,
        local_path: Path | str,
        shot_id: str | None = None,
        scene_id: str | None = None,
        source_asset_ids: list[str] | None = None,
        generator_provider: str = "UNKNOWN",
        model_id: str | None = None,
        prompt_hash: str = "",
        expected_duration_frames: int | None = None,
        fps_num: int = 24,
        fps_den: int = 1,
        require_audio: bool = False,
        require_video: bool = True,
        generation_attempt: int | None = None,
    ) -> ArtifactRecord:
        """Uniform local verification & registration for BOTH local and remote (Muse AI) media."""
        p = Path(local_path)
        meta = inspect_media_file(p, fps_num=fps_num, fps_den=fps_den)
        reasons: list[str] = []

        if not meta.get("ok"):
            reasons.append(str(meta.get("error") or "media_probe_failed"))
        else:
            if require_video and not meta.get("has_video"):
                reasons.append("missing_video_stream")
            if require_audio and not meta.get("has_audio"):
                reasons.append("missing_audio_stream")
            if (require_video or require_audio) and (meta.get("actual_duration_frames") or 0) <= 0:
                reasons.append("non_positive_duration")

        status = "VERIFIED" if not reasons else "REJECTED"
        rec = self.register(
            production_id=production_id,
            artifact_type=artifact_type,
            path_or_uri=str(p),
            shot_id=shot_id,
            scene_id=scene_id,
            sha256=compute_sha256(p) if p.is_file() else "",
            source_asset_ids=source_asset_ids,
            generator_provider=generator_provider,
            model_id=model_id,
            prompt_hash=prompt_hash,
            generation_attempt=generation_attempt,
            expected_duration_frames=expected_duration_frames,
            actual_duration_frames=meta.get("actual_duration_frames") if meta.get("ok") else 0,
            codec_metadata=meta,
            validation_status=status,
        )
        rec.validation_notes = "; ".join(reasons) if reasons else "ffprobe_verified"
        rec.updated_at = _utc_now()
        self._save()
        return rec

    def mark_validation_status(self, artifact_id: str, status: str, notes: str = "") -> ArtifactRecord:
        if status == "APPROVED":
            raise UnverifiedArtifactPromotionError("Use promote_artifact() to approve an artifact.")
        if status not in VALID_VALIDATION_STATUSES:
            raise ValueError(f"Invalid status '{status}'")
        rec = self.get(artifact_id)
        rec.validation_status = status
        rec.validation_notes = notes
        rec.updated_at = _utc_now()
        self._save()
        return rec

    def promote_artifact(
        self,
        artifact_id: str,
        *,
        replace_existing_approved: bool = False,
    ) -> ArtifactRecord:
        """Promote a VERIFIED artifact to APPROVED.

        - Blocks UNVERIFIED or REJECTED artifacts.
        - Never creates duplicate APPROVED artifacts for the same (production_id, shot_id, artifact_type).
        - Never overwrites an already APPROVED artifact unless `replace_existing_approved=True` explicitly.
        """
        rec = self.get(artifact_id)
        if rec.validation_status == "APPROVED":
            return rec
        if rec.validation_status != "VERIFIED":
            raise UnverifiedArtifactPromotionError(
                f"Cannot promote artifact '{artifact_id}' with status '{rec.validation_status}'. "
                "Only locally VERIFIED artifacts may enter the approved timeline."
            )

        existing_approved = [
            r
            for r in self._records.values()
            if r.production_id == rec.production_id
            and r.shot_id == rec.shot_id
            and r.artifact_type == rec.artifact_type
            and r.validation_status == "APPROVED"
            and r.artifact_id != rec.artifact_id
        ]
        if existing_approved and not replace_existing_approved:
            raise ArtifactRegistryError(
                f"Approved artifact already exists for ({rec.production_id}, {rec.shot_id}, {rec.artifact_type}): "
                f"{existing_approved[0].artifact_id}. Retries must not overwrite approved assets."
            )

        max_ver = max((r.approval_version for r in existing_approved), default=0)
        for prev in existing_approved:
            prev.validation_status = "VERIFIED"
            prev.validation_notes = f"superseded_by:{rec.artifact_id}"
            prev.updated_at = _utc_now()

        rec.validation_status = "APPROVED"
        rec.approval_version = max_ver + 1
        rec.updated_at = _utc_now()
        self._save()
        return rec

    def get(self, artifact_id: str) -> ArtifactRecord:
        if artifact_id not in self._records:
            raise KeyError(f"Artifact not found: {artifact_id}")
        return self._records[artifact_id]

    def list_artifacts(
        self,
        *,
        production_id: str | None = None,
        shot_id: str | None = None,
        artifact_type: str | None = None,
        validation_status: str | None = None,
    ) -> list[ArtifactRecord]:
        out = list(self._records.values())
        if production_id is not None:
            out = [r for r in out if r.production_id == production_id]
        if shot_id is not None:
            out = [r for r in out if r.shot_id == shot_id]
        if artifact_type is not None:
            out = [r for r in out if r.artifact_type == artifact_type]
        if validation_status is not None:
            out = [r for r in out if r.validation_status == validation_status]
        return out

    def get_approved_for_shot(
        self,
        production_id: str,
        shot_id: str,
        artifact_type: str = "video_clip",
    ) -> ArtifactRecord | None:
        matches = self.list_artifacts(
            production_id=production_id,
            shot_id=shot_id,
            artifact_type=artifact_type,
            validation_status="APPROVED",
        )
        if len(matches) > 1:
            raise ArtifactRegistryError(
                f"Invariant violated: multiple APPROVED artifacts for ({production_id}, {shot_id}, {artifact_type})."
            )
        return matches[0] if matches else None

    # ------------------------------------------------------------------
    # Prompt Versioning & Controlled A/B Experiment Ledger
    # ------------------------------------------------------------------

    def register_prompt_version(
        self,
        *,
        production_id: str,
        shot_id: str,
        prompt_template_version: str,
        compiled_prompt: str,
        negative_prompt: str,
        model_identity: str,
        provider: str,
        reference_asset_hashes: dict[str, str] | None = None,
        generation_params: dict[str, Any] | None = None,
        artifact_id: str | None = None,
        parent_version_id: str | None = None,
        changed_variable: str | None = None,
        qa_outcome: dict[str, Any] | None = None,
        version_id: str | None = None,
    ) -> PromptVersionRecord:
        prompt_sha = hashlib.sha256(
            (compiled_prompt + "\n--NEG--\n" + negative_prompt).encode("utf-8")
        ).hexdigest()
        existing_for_shot = [
            p
            for p in self._prompt_versions.values()
            if p.production_id == production_id and p.shot_id == shot_id
        ]
        seq = len(existing_for_shot) + 1
        vid = version_id or f"pv_{shot_id}_v{seq:02d}_{prompt_sha[:8]}"
        rec = PromptVersionRecord(
            version_id=vid,
            production_id=production_id,
            shot_id=shot_id,
            prompt_template_version=prompt_template_version,
            prompt_sha256=prompt_sha,
            compiled_prompt=compiled_prompt,
            negative_prompt=negative_prompt,
            model_identity=model_identity,
            provider=provider,
            reference_asset_hashes=dict(reference_asset_hashes or {}),
            generation_params=dict(generation_params or {}),
            artifact_id=artifact_id,
            parent_version_id=parent_version_id,
            changed_variable=changed_variable,
            qa_outcome=dict(qa_outcome or {}),
        )
        self._prompt_versions[vid] = rec
        self._save()
        return rec

    def update_prompt_version_qa(
        self,
        version_id: str,
        *,
        qa_outcome: dict[str, Any],
        artifact_id: str | None = None,
    ) -> PromptVersionRecord:
        if version_id not in self._prompt_versions:
            raise KeyError(f"Prompt version not found: {version_id}")
        rec = self._prompt_versions[version_id]
        rec.qa_outcome = dict(qa_outcome)
        if artifact_id is not None:
            rec.artifact_id = artifact_id
        rec.updated_at = _utc_now()
        self._save()
        return rec

    def get_prompt_version(self, version_id: str) -> PromptVersionRecord:
        if version_id not in self._prompt_versions:
            raise KeyError(f"Prompt version not found: {version_id}")
        return self._prompt_versions[version_id]

    def list_prompt_versions(
        self,
        *,
        production_id: str | None = None,
        shot_id: str | None = None,
    ) -> list[PromptVersionRecord]:
        out = list(self._prompt_versions.values())
        if production_id is not None:
            out = [p for p in out if p.production_id == production_id]
        if shot_id is not None:
            out = [p for p in out if p.shot_id == shot_id]
        return out

    def register_ab_experiment(self, record: dict[str, Any]) -> dict[str, Any]:
        entry = dict(record)
        entry.setdefault("recorded_at", _utc_now())
        self._ab_experiments.append(entry)
        self._save()
        return entry

    def list_ab_experiments(
        self,
        *,
        production_id: str | None = None,
        shot_id: str | None = None,
    ) -> list[dict[str, Any]]:
        out = list(self._ab_experiments)
        if production_id is not None:
            out = [e for e in out if e.get("production_id") == production_id]
        if shot_id is not None:
            out = [e for e in out if e.get("shot_id") == shot_id]
        return out
