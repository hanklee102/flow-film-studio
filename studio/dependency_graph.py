"""Artifact manifest (SHA-256 provenance) and directed dependency graph invalidation."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import mimetypes
from pathlib import Path
from typing import TYPE_CHECKING, Any
import uuid

if TYPE_CHECKING:
    from .db import DB

__all__ = [
    "ArtifactManifestRecord",
    "ArtifactManifest",
    "compute_file_sha256",
    "compute_bytes_sha256",
    "detect_file_mime",
    "register_artifact",
    "verify_artifact_integrity",
    "add_dependency",
    "get_dependents",
    "get_dependencies",
    "mark_dirty_downstream",
    "clear_dirty",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compute_bytes_sha256(data: bytes) -> str:
    """Return hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(file_path: Path | str) -> str:
    """Compute streaming hex SHA-256 digest for a file on disk."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Artifact file does not exist: {path}")
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def detect_file_mime(file_path: Path | str) -> str:
    """Detect actual MIME type from magic header bytes, falling back to extension."""
    path = Path(file_path)
    if path.is_file():
        head = path.read_bytes()[:16]
        if head.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if head.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp"
        if len(head) >= 12 and head[4:8] == b"ftyp":
            return "video/mp4"
        if head.startswith(b"\x1aE\xdf\xa3"):
            return "video/webm"
        if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
            return "audio/wav"
        if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
            return "audio/mpeg"
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


@dataclass
class ArtifactManifestRecord:
    """Structured provenance record matching V3 Phần IV manifest requirements."""

    unique_id: str
    project_id: int
    source_version: int
    file_path: str
    content_hash: str
    created_at: str
    generation_settings_json: str
    validation_status: str
    dependency_refs_json: str
    project_type: str = "film"
    film_id: int | None = None
    artifact_type: str = "generic"
    file_size: int = 0
    mime_type: str = ""
    dirty: bool = False
    dirty_reason: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ArtifactManifest:
    """High-level artifact provenance registry backed by DB.artifact_manifest."""

    @staticmethod
    def register(
        db: DB,
        *,
        project_id: int,
        file_path: Path | str,
        source_version: int = 1,
        generation_settings: dict[str, Any] | str | None = None,
        validation_status: str = "PENDING",
        dependency_refs: list[Any] | dict[str, Any] | str | None = None,
        unique_id: str | None = None,
        project_type: str = "film",
        film_id: int | None = None,
        artifact_type: str = "generic",
        content_hash: str | None = None,
        mime_type: str = "",
        require_file: bool = True,
        wire_dependencies: bool = True,
    ) -> dict[str, Any]:
        return register_artifact(
            db,
            project_id=project_id,
            file_path=file_path,
            source_version=source_version,
            generation_settings=generation_settings,
            validation_status=validation_status,
            dependency_refs=dependency_refs,
            unique_id=unique_id,
            project_type=project_type,
            film_id=film_id,
            artifact_type=artifact_type,
            content_hash=content_hash,
            mime_type=mime_type,
            require_file=require_file,
            wire_dependencies=wire_dependencies,
        )

    @staticmethod
    def get(db: DB, unique_id: str) -> dict[str, Any] | None:
        return db.get_artifact_manifest(unique_id)

    @staticmethod
    def list_for_project(
        db: DB,
        project_id: int,
        *,
        project_type: str = "film",
        artifact_type: str | None = None,
        dirty_only: bool = False,
    ) -> list[dict[str, Any]]:
        return db.list_artifact_manifests(
            project_id=project_id,
            project_type=project_type,
            artifact_type=artifact_type,
            dirty_only=dirty_only,
        )

    @staticmethod
    def verify(db: DB, unique_id: str) -> dict[str, Any]:
        return verify_artifact_integrity(db, unique_id)


def _wire_artifact_dep_refs(
    db: DB,
    film_id: int,
    artifact_uid: str,
    artifact_node_type: str,
    dep_refs: Any,
) -> None:
    if not isinstance(dep_refs, list):
        return
    for ref in dep_refs:
        if isinstance(ref, dict):
            s_type = str(ref.get("node_type") or ref.get("type") or "").strip().lower()
            s_id = ref.get("node_id") if ref.get("node_id") is not None else ref.get("id")
            rel = str(ref.get("relation") or "depends_on").strip() or "depends_on"
            if s_type and s_id is not None and str(s_id).strip() != "":
                add_dependency(
                    db,
                    film_id,
                    s_type,
                    str(s_id),
                    artifact_node_type,
                    artifact_uid,
                    relation=rel,
                )


def register_artifact(
    db: DB,
    *,
    project_id: int,
    file_path: Path | str,
    source_version: int = 1,
    generation_settings: dict[str, Any] | str | None = None,
    validation_status: str = "PENDING",
    dependency_refs: list[Any] | dict[str, Any] | str | None = None,
    unique_id: str | None = None,
    project_type: str = "film",
    film_id: int | None = None,
    artifact_type: str = "generic",
    content_hash: str | None = None,
    mime_type: str = "",
    require_file: bool = True,
    wire_dependencies: bool = True,
) -> dict[str, Any]:
    """Compute SHA-256 and register/update an artifact record in artifact_manifest."""
    path = Path(file_path)
    exists = path.is_file()
    if require_file and not exists:
        raise FileNotFoundError(f"Cannot register missing artifact file: {path}")

    resolved_hash = str(content_hash or "").strip()
    if not resolved_hash:
        resolved_hash = compute_file_sha256(path)
    file_size = path.stat().st_size if exists else 0
    resolved_mime = mime_type or (detect_file_mime(path) if exists else "")
    uid = str(unique_id or "").strip() or f"art_{uuid.uuid4().hex[:16]}"
    ptype = "series" if str(project_type).strip().lower() == "series" else "film"
    linked_film_id = int(film_id) if film_id is not None else (int(project_id) if ptype == "film" else None)

    record = db.upsert_artifact_manifest(
        unique_id=uid,
        project_id=int(project_id),
        project_type=ptype,
        film_id=linked_film_id,
        artifact_type=str(artifact_type or "generic").strip() or "generic",
        source_version=max(1, int(source_version)),
        file_path=str(path),
        file_size=int(file_size),
        mime_type=resolved_mime,
        content_hash=resolved_hash,
        generation_settings=generation_settings if generation_settings is not None else {},
        validation_status=str(validation_status or "PENDING").strip().upper(),
        dependency_refs=dependency_refs if dependency_refs is not None else [],
        dirty=False,
        dirty_reason="",
    )

    if wire_dependencies and linked_film_id is not None:
        _wire_artifact_dep_refs(
            db,
            linked_film_id,
            uid,
            "artifact",
            record.get("dependency_refs"),
        )
    return record


def verify_artifact_integrity(db: DB, unique_id: str) -> dict[str, Any]:
    """Verify an artifact exists on disk and matches its recorded SHA-256 content_hash."""
    rec = db.get_artifact_manifest(str(unique_id))
    if rec is None:
        return {
            "ok": False,
            "found": False,
            "unique_id": str(unique_id),
            "exists": False,
            "error": "artifact_not_found",
        }
    path = Path(str(rec["file_path"]))
    if not path.is_file():
        return {
            "ok": False,
            "found": True,
            "unique_id": str(unique_id),
            "exists": False,
            "expected_hash": rec["content_hash"],
            "actual_hash": "",
            "validation_status": rec["validation_status"],
            "dirty": bool(rec["dirty"]),
            "error": "file_missing",
        }
    actual_hash = compute_file_sha256(path)
    expected_hash = str(rec["content_hash"])
    matches = actual_hash == expected_hash
    return {
        "ok": matches and not bool(rec["dirty"]),
        "found": True,
        "unique_id": str(unique_id),
        "exists": True,
        "hash_match": matches,
        "expected_hash": expected_hash,
        "actual_hash": actual_hash,
        "validation_status": rec["validation_status"],
        "dirty": bool(rec["dirty"]),
        "error": "" if matches else "hash_mismatch",
    }


def _norm_node(node_type: str, node_id: int | str) -> tuple[str, str]:
    nt = str(node_type or "").strip().lower()
    nid = str(node_id).strip()
    if not nt or not nid:
        raise ValueError("Dependency node_type and node_id must be non-empty")
    return nt, nid


def add_dependency(
    db: DB,
    film_id: int,
    source_node_type: str,
    source_node_id: int | str,
    target_node_type: str,
    target_node_id: int | str,
    *,
    relation: str = "depends_on",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Add a directed dependency edge (source -> target) while guarding against cycles."""
    fid = int(film_id)
    s_type, s_id = _norm_node(source_node_type, source_node_id)
    t_type, t_id = _norm_node(target_node_type, target_node_id)

    if (s_type, s_id) == (t_type, t_id):
        raise ValueError(f"Self-dependency is not allowed: {s_type}:{s_id}")

    # Cycle guard: if source is already reachable downstream of target in the explicit DAG,
    # adding source -> target would create a cycle.
    downstream_of_target = get_dependents(
        db, fid, t_type, t_id, recursive=True, include_implicit_fk=False
    )
    if any((d["node_type"], d["node_id"]) == (s_type, s_id) for d in downstream_of_target):
        raise ValueError(
            f"Dependency cycle detected adding {s_type}:{s_id} -> {t_type}:{t_id}"
        )

    return db.upsert_dependency_edge(
        fid,
        s_type,
        s_id,
        t_type,
        t_id,
        relation=relation,
        metadata=metadata,
    )


def _implicit_children_for_node(
    db: DB,
    film_id: int,
    node_type: str,
    node_id: str,
) -> list[tuple[str, str, str]]:
    """Discover direct FK-linked child nodes within film_id without crossing to unrelated entities."""
    children: list[tuple[str, str, str]] = []
    if node_type == "character" and node_id.isdigit():
        cid = int(node_id)
        for ref in db.list_reference_assets(film_id=film_id, entity_id=cid):
            if str(ref.get("entity_type")) in ("character", "face", "costume", "hairstyle", "voice"):
                children.append(("reference_asset", str(ref["id"]), "fk_entity"))
        for cs in db.list_character_states(film_id, character_id=cid):
            children.append(("character_state", str(cs["id"]), "fk_character"))
    elif node_type == "location" and node_id.isdigit():
        lid = int(node_id)
        for ref in db.list_reference_assets(film_id=film_id, entity_id=lid):
            if str(ref.get("entity_type")) in ("location", "lighting_variant"):
                children.append(("reference_asset", str(ref["id"]), "fk_entity"))
        for sc in db.list_scenes(film_id):
            if sc.get("location_id") is not None and int(sc["location_id"]) == lid:
                children.append(("scene", str(sc["id"]), "fk_location"))
    elif node_type == "prop" and node_id.isdigit():
        pid = int(node_id)
        for ref in db.list_reference_assets(film_id=film_id, entity_id=pid):
            if str(ref.get("entity_type")) == "prop":
                children.append(("reference_asset", str(ref["id"]), "fk_entity"))
    elif node_type == "scene" and node_id.isdigit():
        scid = int(node_id)
        for sb in db.list_storyboard_assets(film_id, scene_id=scid):
            children.append(("storyboard_asset", str(sb["id"]), "fk_scene"))
        for cs in db.list_character_states(film_id, scene_id=scid):
            children.append(("character_state", str(cs["id"]), "fk_scene"))
    elif node_type == "shot" and node_id.isdigit():
        shid = int(node_id)
        for sb in db.list_storyboard_assets(film_id, shot_id=shid):
            children.append(("storyboard_asset", str(sb["id"]), "fk_shot"))
        for cs in db.list_character_states(film_id, shot_id=shid):
            children.append(("character_state", str(cs["id"]), "fk_shot"))
    return children


def get_dependents(
    db: DB,
    film_id: int,
    source_node_type: str,
    source_node_id: int | str,
    *,
    recursive: bool = True,
    include_implicit_fk: bool = True,
) -> list[dict[str, Any]]:
    """Return ordered downstream dependents reachable from source_node."""
    fid = int(film_id)
    s_type, s_id = _norm_node(source_node_type, source_node_id)

    edges = db.list_dependency_edges(fid)
    adj: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    for edge in edges:
        key = (str(edge["source_type"]).strip().lower(), str(edge["source_id"]).strip())
        adj.setdefault(key, []).append(
            (
                str(edge["target_type"]).strip().lower(),
                str(edge["target_id"]).strip(),
                str(edge.get("relation") or "depends_on"),
            )
        )

    visited: set[tuple[str, str]] = {(s_type, s_id)}
    queue: deque[tuple[str, str, int]] = deque([(s_type, s_id, 0)])
    out: list[dict[str, Any]] = []

    while queue:
        cur_type, cur_id, depth = queue.popleft()
        neighbors = list(adj.get((cur_type, cur_id), []))
        if include_implicit_fk:
            neighbors.extend(_implicit_children_for_node(db, fid, cur_type, cur_id))
        for n_type, n_id, rel in neighbors:
            if (n_type, n_id) in visited:
                continue
            visited.add((n_type, n_id))
            out.append(
                {
                    "node_type": n_type,
                    "node_id": n_id,
                    "relation": rel,
                    "depth": depth + 1,
                    "via": {"node_type": cur_type, "node_id": cur_id},
                }
            )
            if recursive:
                queue.append((n_type, n_id, depth + 1))
    return out


def get_dependencies(
    db: DB,
    film_id: int,
    target_node_type: str,
    target_node_id: int | str,
    *,
    recursive: bool = True,
) -> list[dict[str, Any]]:
    """Return upstream nodes that target_node depends on."""
    fid = int(film_id)
    t_type, t_id = _norm_node(target_node_type, target_node_id)

    edges = db.list_dependency_edges(fid)
    rev_adj: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    for edge in edges:
        key = (str(edge["target_type"]).strip().lower(), str(edge["target_id"]).strip())
        rev_adj.setdefault(key, []).append(
            (
                str(edge["source_type"]).strip().lower(),
                str(edge["source_id"]).strip(),
                str(edge.get("relation") or "depends_on"),
            )
        )

    visited: set[tuple[str, str]] = {(t_type, t_id)}
    queue: deque[tuple[str, str, int]] = deque([(t_type, t_id, 0)])
    out: list[dict[str, Any]] = []
    while queue:
        cur_type, cur_id, depth = queue.popleft()
        for p_type, p_id, rel in rev_adj.get((cur_type, cur_id), []):
            if (p_type, p_id) in visited:
                continue
            visited.add((p_type, p_id))
            out.append(
                {
                    "node_type": p_type,
                    "node_id": p_id,
                    "relation": rel,
                    "depth": depth + 1,
                }
            )
            if recursive:
                queue.append((p_type, p_id, depth + 1))
    return out


def _mark_node_dirty(
    db: DB,
    film_id: int,
    node_type: str,
    node_id: str,
    reason: str,
) -> bool:
    """Apply dirty flag selectively to the target DB record matching (node_type, node_id)."""
    if node_type in ("reference_asset", "reference", "ref") and node_id.isdigit():
        rec = db.get_reference_asset(int(node_id))
        if rec is None or (rec.get("film_id") is not None and int(rec["film_id"]) != film_id):
            return False
        updates: dict[str, Any] = {"dirty": True, "dirty_reason": reason}
        if str(rec.get("status") or "").upper() in ("COMPLETED", "APPROVED"):
            updates["status"] = "NEEDS_REVIEW"
            updates["approved"] = False
        db.update_reference_asset(int(node_id), **updates)
        return True

    if node_type in ("storyboard_asset", "storyboard") and node_id.isdigit():
        rec = db.get_storyboard_asset(int(node_id))
        if rec is None or int(rec["film_id"]) != film_id:
            return False
        updates = {"dirty": True, "dirty_reason": reason, "approved": False}
        if str(rec.get("qc_status") or "").upper() in ("COMPLETED", "APPROVED", "PASS"):
            updates["qc_status"] = "NEEDS_REVIEW"
        db.update_storyboard_asset(int(node_id), **updates)
        return True

    if node_type in ("character_state", "char_state") and node_id.isdigit():
        rec = db.get_character_state(int(node_id))
        if rec is None or int(rec["film_id"]) != film_id:
            return False
        db.update_character_state(int(node_id), dirty=True, dirty_reason=reason)
        return True

    if node_type == "scene" and node_id.isdigit():
        rec = db.get_scene(int(node_id))
        if rec is None or int(rec["film_id"]) != film_id:
            return False
        db.update_scene(int(node_id), dirty=True, dirty_reason=reason)
        return True

    if node_type in ("stage", "stage_state"):
        st_rec = db.get_stage_state(film_id, node_id)
        if st_rec is None:
            return False
        cur_status = str(st_rec.get("status") or "NOT_STARTED").upper()
        if cur_status in ("COMPLETED", "APPROVED"):
            db.transition_stage_state(
                film_id,
                node_id,
                "NEEDS_REVIEW",
                actor="system",
                reason=reason,
            )
        db.upsert_stage_state(film_id, node_id, dirty=True, dirty_reason=reason)
        return True

    marked = False
    if node_type in ("artifact", "artifact_manifest", "frame", "clip", "master", "reference_artifact"):
        art = db.get_artifact_manifest(node_id)
        if art is not None and (art.get("film_id") is None or int(art["film_id"]) == film_id):
            db.update_artifact_manifest(
                node_id,
                dirty=True,
                dirty_reason=reason,
                validation_status="STALE",
            )
            marked = True

    if node_type in ("shot", "frame", "clip") and node_id.isdigit():
        shot_id = int(node_id)
        shot = db.get_shot(shot_id)
        if shot is not None and int(shot["film_id"]) == film_id:
            dirty_targets = list(shot.get("dirty_targets") or [])
            if node_type not in dirty_targets:
                dirty_targets.append(node_type)
            db.update_shot(
                shot_id,
                dirty=True,
                dirty_reason=reason,
                dirty_targets=dirty_targets,
            )
            for sb in db.list_storyboard_assets(film_id, shot_id=shot_id):
                db.update_storyboard_asset(
                    int(sb["id"]),
                    dirty=True,
                    dirty_reason=reason,
                    approved=False,
                )
            marked = True

    return marked


def mark_dirty_downstream(
    db: DB,
    film_id: int,
    source_node_type: str,
    source_node_id: int | str,
    reason: str = "upstream_changed",
) -> dict[str, Any]:
    """Selectively mark ONLY downstream dependent assets/shots/stages dirty; leave unrelated ones clean."""
    fid = int(film_id)
    s_type, s_id = _norm_node(source_node_type, source_node_id)
    clean_reason = str(reason or "upstream_changed").strip() or "upstream_changed"

    dependents = get_dependents(db, fid, s_type, s_id, recursive=True, include_implicit_fk=True)
    impacted: list[dict[str, Any]] = []
    by_type: dict[str, list[str]] = {}

    for dep in dependents:
        n_type = dep["node_type"]
        n_id = dep["node_id"]
        persisted = _mark_node_dirty(db, fid, n_type, n_id, clean_reason)
        impacted.append({**dep, "persisted": persisted})
        by_type.setdefault(n_type, []).append(n_id)

    return {
        "film_id": fid,
        "source": {"node_type": s_type, "node_id": s_id},
        "reason": clean_reason,
        "marked_count": len(impacted),
        "impacted": impacted,
        "by_type": by_type,
    }


def clear_dirty(
    db: DB,
    film_id: int,
    node_type: str,
    node_id: int | str,
    *,
    validation_status: str = "VALID",
) -> bool:
    """Clear dirty flag on a regenerated/re-validated node."""
    fid = int(film_id)
    n_type, n_id = _norm_node(node_type, node_id)

    if n_type in ("reference_asset", "reference", "ref") and n_id.isdigit():
        rec = db.get_reference_asset(int(n_id))
        if rec and (rec.get("film_id") is None or int(rec["film_id"]) == fid):
            db.update_reference_asset(int(n_id), dirty=False, dirty_reason="")
            return True
    elif n_type in ("storyboard_asset", "storyboard") and n_id.isdigit():
        rec = db.get_storyboard_asset(int(n_id))
        if rec and int(rec["film_id"]) == fid:
            db.update_storyboard_asset(int(n_id), dirty=False, dirty_reason="")
            return True
    elif n_type in ("character_state", "char_state") and n_id.isdigit():
        rec = db.get_character_state(int(n_id))
        if rec and int(rec["film_id"]) == fid:
            db.update_character_state(int(n_id), dirty=False, dirty_reason="")
            return True
    elif n_type == "scene" and n_id.isdigit():
        rec = db.get_scene(int(n_id))
        if rec and int(rec["film_id"]) == fid:
            db.update_scene(int(n_id), dirty=False, dirty_reason="")
            return True
    elif n_type in ("stage", "stage_state"):
        rec = db.get_stage_state(fid, n_id)
        if rec:
            db.upsert_stage_state(fid, n_id, dirty=False, dirty_reason="")
            return True
    elif n_type in ("artifact", "artifact_manifest", "frame", "clip", "master"):
        art = db.get_artifact_manifest(n_id)
        if art:
            db.update_artifact_manifest(
                n_id,
                dirty=False,
                dirty_reason="",
                validation_status=validation_status,
            )
            return True
    elif n_type == "shot" and n_id.isdigit():
        shot = db.get_shot(int(n_id))
        if shot and int(shot["film_id"]) == fid:
            db.update_shot(int(n_id), dirty=False, dirty_reason="", dirty_targets=[])
            return True
    return False
