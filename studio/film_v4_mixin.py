"""V4 ProductionContract, ReleaseManager, Cinematography Director, Preflight & Preprod Export Mixin.

Extracted from `studio/film_service.py` so the V4 surface stays modular and readable in a single pass.
`FilmStudioService` inherits `FilmV4CinematographyMixin`, keeping all `self._film_dir()`,
`self._require_film()`, `self.db`, `self.hub`, and `OUTPUT_DIR` monkeypatching 100% transparent.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any


class FilmV4CinematographyMixin:
    """V4 contract, release, cinematography, preflight, A/B testing, and preprod export methods."""

    # ------------------------------------------------------------------
    # V4 Systemic Remediation: ProductionContract, CentralQA & ReleaseManager
    # ------------------------------------------------------------------

    def get_production_contract_v4(self, film_id: int) -> Any:
        """Build or load a validated V4 ProductionContract for a film (backward-compatible)."""
        from .production_contract import ProductionContract, import_legacy_story_bible

        fid = int(film_id)
        film = self._require_film(fid)
        fdir = self._film_dir(film)
        contract_file = fdir / "production_contract.json"
        if contract_file.is_file():
            return ProductionContract.load(contract_file)

        bible = dict(film.get("bible") or {})
        shots = self.db.get_shots(fid)
        if not bible.get("shots") and shots:
            bible["shots"] = [
                {
                    "shot_num": int(s.get("shot_num") or (i + 1)),
                    "scene_num": int(s.get("scene_num") or 1),
                    "duration_sec": float(s.get("duration_sec") or 8.0),
                    "characters": s.get("characters") or [],
                    "prop_ids": s.get("prop_ids") or [],
                    "action": s.get("action") or s.get("prompt") or "",
                    "lines": s.get("lines") or [],
                }
                for i, s in enumerate(shots)
            ]
        bible.setdefault("title", str(film.get("name") or f"film_{fid}"))
        bible.setdefault("slug", str(film.get("slug") or f"film_{fid}"))
        settings = dict(film.get("settings") or {})
        target_sec = settings.get("target_duration_sec")
        if target_sec is None and settings.get("minutes") is not None:
            target_sec = float(settings["minutes"]) * 60.0
        return import_legacy_story_bible(
            bible,
            target_duration_sec=float(target_sec) if target_sec is not None else None,
            production_id=f"film_{fid}",
            assets_dir=fdir / "00_nhan_vat_dao_cu",
        )

    def validate_contract_v4(self, film_id: int) -> dict[str, Any]:
        """Run V4 pre-generation contract & dialogue feasibility checks."""
        from .qa_engine import CentralQAEngine
        from .production_contract import render_validation_report, validate_contract

        contract = self.get_production_contract_v4(film_id)
        report = validate_contract(contract)
        qa = CentralQAEngine()
        g1 = qa.gate_01_screenplay_feasibility(contract)
        g2 = qa.gate_02_plan_math_consistency(contract)
        g3 = qa.gate_03_registry_integrity(contract)
        ok = report.valid and g1.status == "PASS" and g2.status == "PASS" and g3.status == "PASS"
        return {
            "ok": ok,
            "film_id": int(film_id),
            "status": "PASS" if ok else ("FAIL" if any(g.status == "FAIL" for g in (g1, g2, g3)) else "REVIEW_REQUIRED"),
            "contract_validation": report.to_dict(),
            "gates": {g.gate_id: g.to_dict() for g in (g1, g2, g3)},
            "markdown_report": render_validation_report(report),
        }

    def get_release_status_v4(self, film_id: int) -> dict[str, Any]:
        """Return canonical ReleaseManager state shared identically across API, CLI, and Dashboard."""
        fid = int(film_id)
        film = self._require_film(fid)
        fdir = self._film_dir(film)
        dec_path = fdir / "release_decision.json"
        if dec_path.is_file():
            try:
                data = json.loads(dec_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("release_status"):
                    data["film_id"] = fid
                    return data
            except Exception:
                pass

        # Fallback derived strictly from persisted Stage 10 / film status (never auto-APPROVED!)
        film_status = str(film.get("status") or "idle").lower()
        return {
            "film_id": fid,
            "production_id": f"film_{fid}",
            "release_status": "BLOCKED" if film_status in ("error", "failed", "blocked") else "UNVALIDATED",
            "approved": False,
            "blocking_reasons": [str(film.get("error"))] if film.get("error") else ["Master has not passed ReleaseManager evaluation."],
            "qa_report": None,
        }

    async def evaluate_release_v4(
        self,
        film_id: int,
        *,
        master_path: str | Path | None = None,
        srt_path: str | Path | None = None,
        asr_by_shot: dict[str, dict[str, Any]] | None = None,
        visual_scores: dict[str, float] | None = None,
        soundtrack_present: bool | None = None,
        cloud_subagent_report: dict[str, Any] | None = None,
        contract: Any | None = None,
        edl: Any | None = None,
    ) -> dict[str, Any]:
        """Execute independent ReleaseManager evaluation, persist decision, and synchronize DB/UI state."""
        from .artifact_registry import ArtifactRegistry
        from .edl_engine import EditDecisionList, ShotMediaTimingInput, build_edl_from_contract
        from .release_manager import ReleaseManager

        fid = int(film_id)
        film = self._require_film(fid)
        fdir = self._film_dir(film)
        fdir.mkdir(parents=True, exist_ok=True)

        active_contract = contract or self.get_production_contract_v4(fid)
        registry = ArtifactRegistry(fdir / "artifact_registry.json")

        # Register any DB shots with existing clip_path that aren't yet in registry
        db_shots = self.db.get_shots(fid)
        shot_by_num = {int(s.get("shot_num") or (i + 1)): s for i, s in enumerate(db_shots)}
        shot_inputs: dict[str, ShotMediaTimingInput] = {}
        for sh in active_contract.shots:
            existing = registry.get_approved_for_shot(active_contract.production_id, sh.shot_id, "video_clip")
            if existing is None:
                db_sh = shot_by_num.get(sh.shot_num)
                clip_p = str((db_sh or {}).get("clip_path") or "").strip()
                if clip_p and Path(clip_p).is_file():
                    rec = registry.ingest_and_verify_media(
                        production_id=active_contract.production_id,
                        artifact_type="video_clip",
                        local_path=clip_p,
                        shot_id=sh.shot_id,
                        expected_duration_frames=sh.planned_duration_frames,
                        fps_num=active_contract.fps_num,
                        fps_den=active_contract.fps_den,
                    )
                    if rec.validation_status == "VERIFIED":
                        existing = registry.promote_artifact(rec.artifact_id)
            if existing is not None:
                shot_inputs[sh.shot_id] = ShotMediaTimingInput(shot_id=sh.shot_id, asset=existing)

        active_edl = edl
        if active_edl is None:
            edl_file = fdir / "approved_timeline.edl.json"
            if edl_file.is_file():
                active_edl = EditDecisionList.load(edl_file)
            elif shot_inputs:
                active_edl = build_edl_from_contract(active_contract, shot_inputs)

        m_path = Path(master_path) if master_path else (Path(str(film.get("final_video_path") or "")) if film.get("final_video_path") else None)
        s_path = Path(srt_path) if srt_path else (Path(str(film.get("srt_path") or "")) if film.get("srt_path") else None)

        rm = ReleaseManager()
        decision = await asyncio.to_thread(
            rm.evaluate_release,
            contract=active_contract,
            registry=registry,
            edl=active_edl,
            master_path=m_path,
            srt_path=s_path,
            asr_by_shot=asr_by_shot,
            visual_scores=visual_scores,
            soundtrack_present=soundtrack_present,
            cloud_subagent_report=cloud_subagent_report,
        )

        payload = decision.to_dict()
        payload["film_id"] = fid
        (fdir / "release_decision.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        # Synchronize DB & EventHub so UI and API never disagree with ReleaseManager!
        if decision.approved:
            self.db.update_film(fid, status="completed", error="")
        else:
            self.db.update_film(
                fid,
                status="error" if decision.release_status == "FAILED" else "needs_review",
                error="; ".join(decision.blocking_reasons)[:800],
            )
        self.hub.publish(
            "film_release_status",
            {
                "film_id": fid,
                "release_status": decision.release_status,
                "approved": decision.approved,
                "blocking_reasons": decision.blocking_reasons,
            },
        )
        return payload

    # ------------------------------------------------------------------
    # V4 Cinematography Director Engine (Persistent Shot Camera Plans)
    # ------------------------------------------------------------------

    def _cinematography_plan_path(self, film: dict[str, Any]) -> Path:
        fdir = self._film_dir(film)
        fdir.mkdir(parents=True, exist_ok=True)
        return fdir / "cinematography_plan.json"

    def _write_cinematography_plan_files(self, film: dict[str, Any], plan_dict: dict[str, Any]) -> Path:
        """Persist cinematography plan to both canonical cinematography_plan.json and cinematography_plan_v4.json."""
        fdir = self._film_dir(film)
        fdir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(plan_dict, indent=2, ensure_ascii=False) + "\n"
        plan_path = fdir / "cinematography_plan.json"
        plan_path.write_text(payload, encoding="utf-8")
        (fdir / "cinematography_plan_v4.json").write_text(payload, encoding="utf-8")
        return plan_path

    @staticmethod
    def _infer_shot_emotion_v4(
        sh: dict[str, Any],
        sc_meta: dict[str, Any],
        *,
        shot_idx: int,
        total_shots: int,
    ) -> tuple[str, float]:
        """Resolve canonical V4 emotion key & intensity from English or Vietnamese shot/scene metadata."""
        from .cinematography import EMOTION_PROFILES, EMOTION_SYNONYM_MAP

        raw_emo = str(sh.get("emotion") or sh.get("emotional_beat") or "").strip()
        beat = str(sh.get("beat_type") or "").strip().lower()
        action = str(sh.get("action") or sh.get("visual") or "").strip().lower()
        norm_emo = raw_emo.lower().replace("-", "_").replace(" ", "_")

        # Preserve direct canonical English emotion keys or known synonyms
        if norm_emo in EMOTION_PROFILES or norm_emo in EMOTION_SYNONYM_MAP:
            emo = norm_emo
        else:
            blob = f"{raw_emo} {beat} {action} {sc_meta.get('summary', '')}".lower()
            if any(w in blob for w in ("sốc", "bất ngờ", "sững sờ", "kinh hoàng", "shock", "stunned")):
                emo = "shock"
            elif any(w in blob for w in ("phản bội", "bí mật", "hé lộ", "sự thật", "betrayal", "reveal")):
                emo = "discovery_betrayal"
            elif any(w in blob for w in ("đối chất", "đối mặt", "tranh cãi", "căng thẳng", "giận", "climax", "cao trào", "confront")):
                emo = "confrontation"
            elif any(w in blob for w in ("hoảng", "sợ hãi", "trốn", "chạy", "panic", "terror")):
                emo = "panic"
            elif any(w in blob for w in ("quyền lực", "áp đảo", "quyết tâm", "authority", "power", "resolve")):
                emo = "power_shift"
            elif any(w in blob for w in ("khóc", "đau buồn", "tổn thương", "xúc động", "nước mắt", "vulnerable", "grief")):
                emo = "emotional_vulnerability"
            elif any(w in blob for w in ("bình yên", "ấm áp", "kết thúc", "hòa giải", "outro", "ending", "resolution", "peace")):
                emo = "emotional_resolution"
            elif any(w in blob for w in ("nghi ngờ", "rình", "thầm lặng", "suspicion", "mystery", "establish", "opening")):
                emo = "suspicion"
            elif total_shots >= 3 and shot_idx == total_shots:
                emo = "emotional_resolution"
            elif int(sh.get("scene_num") or 1) >= 2:
                emo = "confrontation"
            else:
                emo = "suspicion"

        raw_int = sh.get("emotion_intensity")
        if raw_int is not None and str(raw_int).strip() != "":
            try:
                intensity = max(0.2, min(1.0, float(raw_int)))
            except (TypeError, ValueError):
                intensity = 0.62
        elif sh.get("tension") is not None:
            try:
                t_val = max(1.0, min(5.0, float(sh["tension"])))
                intensity = round(0.35 + (t_val - 1.0) * 0.14, 2)
            except (TypeError, ValueError):
                intensity = 0.62
        else:
            intensity = 0.82 if ("climax" in beat or "cao trào" in beat or emo == "shock") else 0.62
        return emo, intensity

    def _build_shot_inputs_from_records(
        self,
        shots: list[dict[str, Any]],
        bible: dict[str, Any],
        scenes_map: dict[int, dict[str, Any]],
        *,
        fps: int = 24,
    ) -> list[dict[str, Any]]:
        """Build V4 CinematographyDirector shot_inputs from raw/DB shots + bible + scenes_map."""
        chars: dict[str, dict[str, Any]] = {}
        for c in bible.get("characters") or []:
            if not isinstance(c, dict):
                continue
            for key in (c.get("id"), c.get("name")):
                ks = str(key or "").strip().upper()
                if ks:
                    chars[ks] = c
        locs: dict[str, dict[str, Any]] = {}
        for loc in bible.get("locations") or []:
            if not isinstance(loc, dict):
                continue
            for key in (loc.get("id"), loc.get("name")):
                ks = str(key or "").strip().lower()
                if ks:
                    locs[ks] = loc

        from .cinematography.katz_staging import plan_katz_shot_staging, resolve_three_char_eyelines

        # Pre-compute full character pool per scene so multi-character scenes preserve 2-3 char staging cleanly
        scene_char_pools: dict[int, list[str]] = {}
        for sh_i in shots:
            sc_i = int(sh_i.get("scene_num") or 1)
            pool_i = scene_char_pools.setdefault(sc_i, [])
            for raw_c in sh_i.get("characters") or []:
                cu = str(raw_c).strip().upper()
                if cu and cu not in pool_i:
                    pool_i.append(cu)
            sc_m = scenes_map.get(sc_i, {}) if isinstance(scenes_map, dict) else {}
            for raw_s in (sh_i.get("sides") or sc_m.get("sides") or {}).keys():
                su = str(raw_s).strip().upper()
                if su and su not in pool_i:
                    pool_i.append(su)

        inputs: list[dict[str, Any]] = []
        total_shots = len(shots)
        scene_shot_idx_map: dict[int, int] = {}
        scene_dlg_turn_map: dict[int, int] = {}
        aspect_ratio = str(bible.get("aspect_ratio") or "16:9")

        for idx, sh in enumerate(shots, start=1):
            snum = int(sh.get("shot_num") or (int(sh.get("idx", idx - 1)) + 1) if sh.get("idx") is not None else idx)
            scnum = int(sh.get("scene_num") or 1)
            shot_id = str(sh.get("shot_id") or f"SC{scnum:02d}_SH{snum:03d}")
            scene_id = f"SC{scnum:02d}"
            dur_s = float(sh.get("duration_sec") or sh.get("intended_duration") or sh.get("duration") or 6.0)
            dur_f = max(24, int(round(dur_s * fps)))

            lines = [ln for ln in (sh.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
            dialogue_text = str(sh.get("dialogue") or "").strip() if isinstance(sh.get("dialogue"), str) else ""
            speaker = str(sh.get("speaker") or "").strip().upper() or None
            if not speaker and lines:
                speaker = str(lines[0].get("speaker") or "").strip().upper() or None
            listener = str(lines[0].get("to") or lines[0].get("listener") or "").strip().upper() if lines else ""
            if not dialogue_text and lines:
                dialogue_text = " ".join(str(ln.get("text") or "").strip() for ln in lines).strip()
            if not dialogue_text and isinstance(sh.get("dialogue_text"), str):
                raw_dt = str(sh.get("dialogue_text") or "").strip()
                if raw_dt and lines:
                    dialogue_text = raw_dt

            raw_chars = [str(c).strip().upper() for c in (sh.get("characters") or []) if str(c).strip()]
            sc_meta = scenes_map.get(scnum, {}) if isinstance(scenes_map, dict) else {}
            sides = sh.get("sides") if isinstance(sh.get("sides"), dict) and sh.get("sides") else (sc_meta.get("sides") or {})

            sc_sh_idx = scene_shot_idx_map.get(scnum, 0)
            scene_shot_idx_map[scnum] = sc_sh_idx + 1
            has_dlg = bool(speaker and dialogue_text)
            dlg_turn = scene_dlg_turn_map.get(scnum, 0)
            if has_dlg:
                scene_dlg_turn_map[scnum] = dlg_turn + 1

            emo, emo_int = self._infer_shot_emotion_v4(sh, sc_meta, shot_idx=idx, total_shots=total_shots)
            action_txt = str(sh.get("action") or sh.get("prompt") or "")

            # P5 Katz Multi-Character Framing + 100% FM-18 Lip-Sync Safety:
            # Preserves 2-3 visible chars on silent/establishing/action/reaction shots AND
            # alternates Dirty OTS / Depth-Staged 2-3 Shot / Katz Indirection / Single Punctuation on dialogue!
            katz_dec = plan_katz_shot_staging(
                scene_characters=scene_char_pools.get(scnum, raw_chars),
                shot_characters=raw_chars,
                active_speaker_id=speaker if has_dlg else None,
                has_dialogue=has_dlg,
                dialogue_turn_index=dlg_turn,
                shot_index_in_scene=sc_sh_idx,
                beat_type=str(sh.get("beat_type") or ""),
                emotion=emo,
                action=action_txt,
                story_beat=str(sc_meta.get("title") or sc_meta.get("summary") or ""),
                scene_context=str(sh.get("scene_context") or ""),
                sides=sides,
                aspect_ratio=aspect_ratio,
            )
            visible = list(katz_dec.visible_characters)

            # P5 3+ Character Triangular / Pair-wise Eyeline Resolution (eliminates "center" -> "camera_left" collapse!)
            if listener and katz_dec.mode != "indirection":
                eye_info = resolve_three_char_eyelines(
                    scene_char_pools.get(scnum, raw_chars)[:3],
                    sides,
                    speaker=speaker or (visible[0] if visible else None),
                    listener=listener,
                    staging_pattern=katz_dec.staging_pattern,
                )
                eyeline = eye_info["eyeline_direction"]
                frame_third = eye_info["frame_third"]
                look_room_side = eye_info["look_room_side"]
            else:
                eyeline = katz_dec.eyeline_direction
                frame_third = katz_dec.frame_third
                look_room_side = katz_dec.look_room_side

            loc_id = str(sc_meta.get("location_id") or sh.get("location_id") or "").strip()
            loc_obj = locs.get(loc_id.lower()) or locs.get(str(sc_meta.get("location_name") or sh.get("location") or "").strip().lower()) or {}
            loc_name = str(sc_meta.get("location_name") or loc_obj.get("name") or sh.get("location") or "").strip()
            loc_desc = str(sc_meta.get("location_description") or loc_obj.get("description") or sh.get("location_description") or "").strip()
            tod = str(sc_meta.get("time_of_day") or sh.get("time_of_day") or "").strip()
            ctx_parts = [
                str(sh.get("scene_context") or "").strip(),
                loc_name,
                loc_desc,
                tod,
                str(bible.get("visual_style") or "").strip(),
            ]
            scene_ctx = "; ".join(p for p in dict.fromkeys(ctx_parts) if p)

            beat_parts = [
                str(sh.get("beat_type") or "").strip(),
                str(sc_meta.get("title") or sc_meta.get("summary") or f"Scene {scnum}").strip(),
            ]
            story_beat = " — ".join(p for p in beat_parts if p)

            costumes = {cid: str(chars[cid].get("wardrobe", "")) for cid in visible if cid in chars}
            inputs.append(
                {
                    "shot_id": shot_id,
                    "scene_id": scene_id,
                    "story_beat": story_beat,
                    "emotion": emo,
                    "emotion_intensity": emo_int,
                    "duration_frames": dur_f,
                    "active_speaker_id": speaker if dialogue_text else None,
                    "visible_characters": visible,
                    "dialogue_line_ids": [f"DL{snum:03d}_{li+1}" for li in range(max(1, len(lines)))] if dialogue_text else [],
                    "dialogue_text": dialogue_text,
                    "scene_context": scene_ctx,
                    "acting_direction": action_txt,
                    "axis_side": str(sh.get("axis_side") or "left_of_axis"),
                    "eyeline_direction": eyeline,
                    "lighting_direction": f"scene_{scnum}_key_consistent",
                    "background_landmark": loc_id or loc_name or f"location_{scnum}",
                    "costume_state": costumes,
                    "prop_state": list(sh.get("prop_ids") or []),
                    "transition_in": str(sh.get("transition_in") or "cut"),
                    "transition_out": str(sh.get("transition_out") or sh.get("transition") or "cut"),
                    "shot_size_hint": katz_dec.shot_size,
                    "katz_staging": katz_dec.to_dict(),
                    "staging_pattern": katz_dec.staging_pattern,
                    "staging_position": katz_dec.staging_position,
                    "mobile_staging": katz_dec.mobile_staging,
                    "indirection_mode": katz_dec.indirection_mode,
                    "withheld_eyeline": katz_dec.withheld_eyeline,
                    "frame_third": frame_third,
                    "look_room_side": look_room_side,
                    "target_listener_id": listener,
                }
            )
        return inputs

    def _build_shot_inputs_from_film(self, film: dict[str, Any], fps: int = 24) -> list[dict[str, Any]]:
        fid = int(film["id"])
        bible = film.get("bible") or {}
        db_shots = self.db.get_shots(fid) or list(bible.get("shots") or [])
        scenes = {int(s.get("scene_num") or 1): s for s in (bible.get("scenes") or []) if isinstance(s, dict)}
        return self._build_shot_inputs_from_records(db_shots, bible, scenes, fps=fps)

    def apply_cinematography_plan_to_shots_v4(
        self,
        shots: list[dict[str, Any]],
        bible: dict[str, Any],
        scenes_map: dict[int, dict[str, Any]],
        *,
        provider: str = "muse_video_default",
        cinematography_style: str = "prestige_drama",
        allow_experimental: bool = False,
        production_id: str = "film_v4",
        fps: int = 24,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Run V4 CinematographyDirector + First-Frame Camera-Fit preflight and enrich every A–Z shot dict."""
        from .cinematography import (
            CAMERA_MOVEMENT_REGISTRY,
            CameraMovementInstruction,
            CinematographyDirector,
            SpatialContinuityEngine,
            compile_5slot_camera_clause,
            enforce_katz_optical_coupling,
            evaluate_first_frame_camera_fit,
            get_movement,
            is_forward_push_zoom,
            is_telephoto_lens,
        )

        if not shots:
            return [], {
                "plan": None,
                "cinematography_style": cinematography_style,
                "provider": provider,
                "total_shots": 0,
                "distinct_movements": [],
                "distinct_movement_count": 0,
                "movement_counts": {},
                "camera_fit_counts": {"PASS": 0, "REVIEW_REQUIRED": 0, "FAIL": 0},
                "auto_downgraded_shots": [],
                "continuity_status": "PASS",
                "continuity_error_count": 0,
                "intensity_budget_summary": {},
            }

        shot_inputs = self._build_shot_inputs_from_records(shots, bible, scenes_map, fps=fps)
        total_frames = sum(int(x["duration_frames"]) for x in shot_inputs) or (len(shots) * fps * 6)
        director = CinematographyDirector(
            provider=provider,
            cinematography_style=cinematography_style,
            allow_experimental=allow_experimental,
        )
        plan = director.direct_film(
            production_id=production_id,
            fps=fps,
            target_duration_frames=total_frames,
            shot_inputs=shot_inputs,
        )

        enriched_shots: list[dict[str, Any]] = []
        fit_counts = {"PASS": 0, "REVIEW_REQUIRED": 0, "FAIL": 0}
        move_counts: dict[str, int] = {}
        auto_downgraded: list[dict[str, Any]] = []

        for raw_sh, spec in zip(shots, plan.shots):
            sh = dict(raw_sh)
            probe_prompt = " ".join(
                p for p in (spec.scene_context, spec.story_beat, spec.acting_direction) if p
            ).strip()
            fit = evaluate_first_frame_camera_fit(
                spec,
                start_frame_prompt=probe_prompt,
                provider_id=provider,
                allow_experimental=allow_experimental,
            )
            if fit.status == "FAIL" and fit.recommended_fallback and fit.recommended_fallback in CAMERA_MOVEMENT_REGISTRY:
                prev_mid = spec.camera_movement.movement_id
                fb_mid = fit.recommended_fallback
                # P5.5 F-C1: Never let camera-fit fallback breach Push/Zoom <=20% cap, consecutive push/zoom, or optical coupling!
                if is_forward_push_zoom(fb_mid):
                    cur_pz = sum(
                        1
                        for s_i in plan.shots
                        if s_i.shot_id != spec.shot_id and is_forward_push_zoom(s_i.camera_movement.movement_id)
                    )
                    total_n = max(1, len(plan.shots))
                    shot_idx = next((i for i, s_i in enumerate(plan.shots) if s_i.shot_id == spec.shot_id), 0)
                    prev_is_pz = shot_idx > 0 and is_forward_push_zoom(plan.shots[shot_idx - 1].camera_movement.movement_id)
                    next_is_pz = (shot_idx + 1) < len(plan.shots) and is_forward_push_zoom(
                        plan.shots[shot_idx + 1].camera_movement.movement_id
                    )
                    exceeds_cap = (total_n >= 5 and ((cur_pz + 1) / total_n) > 0.20 + 1e-9) or (
                        2 <= total_n <= 4 and cur_pz >= 1
                    )
                    if exceeds_cap or prev_is_pz or next_is_pz or shot_idx == 0:
                        fb_mid = "locked_off_static"
                cpl = enforce_katz_optical_coupling(
                    fb_mid,
                    spec.lens.focal_length_feel,
                    spec.lens.depth_of_field,
                    spec.shot_size,
                    keep_telephoto_lens=is_telephoto_lens(spec.lens.focal_length_feel),
                    has_dialogue=bool(spec.active_speaker_id and spec.audio.dialogue_text.strip()),
                )
                if cpl.adjusted:
                    fb_mid = cpl.movement_id if cpl.movement_id in CAMERA_MOVEMENT_REGISTRY else "locked_off_static"
                    spec.lens.focal_length_feel = cpl.lens_feel
                    spec.lens.depth_of_field = cpl.dof
                    spec.katz_staging["optical_coupling"] = cpl.to_dict()
                    if cpl.foreground_parallax_cue:
                        spec.katz_staging["foreground_parallax_cue"] = cpl.foreground_parallax_cue
                fb_mv = get_movement(fb_mid)
                spec.camera_movement = CameraMovementInstruction.from_registry(
                    fb_mid,
                    duration_frames=spec.camera_movement.duration_frames,
                    start_framing=spec.shot_size,
                    end_framing=spec.shot_size,
                )
                spec.generation_policy.downgraded_from = prev_mid
                spec.generation_policy.downgrade_reason = "; ".join(fit.blocking_issues) or "camera_fit_fail_fallback"
                spec.generation_policy.lipsync_risk = fb_mv.lipsync_risk
                auto_downgraded.append(
                    {
                        "shot_id": spec.shot_id,
                        "from_movement_id": prev_mid,
                        "to_movement_id": fb_mid,
                        "reason": spec.generation_policy.downgrade_reason,
                    }
                )
                fit = evaluate_first_frame_camera_fit(
                    spec,
                    start_frame_prompt=probe_prompt,
                    provider_id=provider,
                    allow_experimental=allow_experimental,
                )

            mid = spec.camera_movement.movement_id
            mv_spec = get_movement(mid)
            dur_s = round(spec.camera_movement.duration_frames / float(max(1, fps)), 2)
            clause_5slot = compile_5slot_camera_clause(spec, duration_s=dur_s, compact=True)

            sh["shot_id"] = spec.shot_id
            sh["movement_id"] = mid
            sh["camera"] = mv_spec.display_name
            sh["camera_move"] = mv_spec.display_name
            sh["camera_movement"] = mv_spec.display_name
            sh["camera_5slot_clause"] = clause_5slot
            sh["geometric_affordance"] = mv_spec.geometric_affordance
            sh["shot_size_v4"] = spec.shot_size
            sh["camera_level_v4"] = spec.camera_level
            sh["lipsync_risk"] = mv_spec.lipsync_risk
            sh["camera_fit_status"] = fit.status
            sh["camera_fit_notes"] = list(fit.camera_fit_notes) + list(fit.warnings)
            sh["emotional_rationale"] = spec.emotional_rationale
            sh["katz_staging"] = dict(spec.katz_staging)
            sh["visible_characters_v4"] = list(spec.visible_characters)
            enriched_shots.append(sh)

            move_counts[mid] = move_counts.get(mid, 0) + 1
            fit_counts[fit.status] = fit_counts.get(fit.status, 0) + 1

        if auto_downgraded:
            # P5.5 F-C1: Refresh intensity_budget_summary & continuity_report after post-plan camera-fit downgrades
            pz_by_sc: dict[str, int] = {}
            agg_by_sc: dict[str, int] = {}
            pz_total = 0
            agg_total = 0
            mod_total = 0
            for s_i in plan.shots:
                m_i = s_i.camera_movement.movement_id
                mv_i = get_movement(m_i)
                if is_forward_push_zoom(m_i):
                    pz_total += 1
                    pz_by_sc[s_i.scene_id] = pz_by_sc.get(s_i.scene_id, 0) + 1
                if mv_i.motion_intensity == "aggressive":
                    agg_total += 1
                    agg_by_sc[s_i.scene_id] = agg_by_sc.get(s_i.scene_id, 0) + 1
                elif mv_i.motion_intensity == "moderate":
                    mod_total += 1
            n_sh = len(plan.shots)
            refreshed_budget = dict(plan.intensity_budget_summary or {})
            refreshed_budget.update(
                {
                    "total_shots": n_sh,
                    "push_zoom_used": pz_total,
                    "push_zoom_ratio": round(pz_total / n_sh, 4) if n_sh > 0 else 0.0,
                    "push_zoom_by_scene": pz_by_sc,
                    "aggressive_used_film": agg_total,
                    "aggressive_by_scene": agg_by_sc,
                    "moderate_count": mod_total,
                    "post_fit_downgrades": list(auto_downgraded),
                }
            )
            plan.intensity_budget_summary = refreshed_budget
            plan.continuity_report = SpatialContinuityEngine().validate_plan(plan.shots).to_dict()

        cont_rep = plan.continuity_report or {}
        summary = {
            "plan": plan.to_dict(),
            "cinematography_style": director.cinematography_style,
            "provider": provider,
            "total_shots": len(enriched_shots),
            "distinct_movements": sorted(move_counts.keys()),
            "distinct_movement_count": len(move_counts),
            "movement_counts": move_counts,
            "camera_fit_counts": fit_counts,
            "auto_downgraded_shots": auto_downgraded,
            "continuity_status": str(cont_rep.get("status") or "PASS"),
            "continuity_error_count": int(cont_rep.get("error_count") or 0),
            "intensity_budget_summary": dict(plan.intensity_budget_summary or {}),
        }
        return enriched_shots, summary

    def _sync_plan_to_db_shots_v4(
        self,
        film_id: int,
        film: dict[str, Any],
        plan: Any,
        *,
        only_shot_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Sync updated V4 cinematography specs & refreshed frame/veo prompts back into persisted DB shots."""
        from .cinematography import (
            compile_5slot_camera_clause,
            evaluate_first_frame_camera_fit,
            get_movement,
        )
        from .dramaturgy import build_flow_frame_prompt, build_flow_veo_clip_prompt

        db_shots = self.db.get_shots(film_id)
        if not db_shots:
            return []

        bible = film.get("bible") or {}
        scenes_map = {int(s.get("scene_num") or 1): s for s in (bible.get("scenes") or []) if isinstance(s, dict)}
        film_refs = list(film.get("refs") or [])
        plan_by_id = {s.shot_id: s for s in plan.shots}
        fps = max(1, int(getattr(plan, "fps", 24) or 24))

        updated_rows: list[dict[str, Any]] = []
        for idx, db_sh in enumerate(db_shots):
            snum = int(db_sh.get("shot_num") or (int(db_sh.get("idx", idx)) + 1))
            scnum = int(db_sh.get("scene_num") or 1)
            candidate_sid = str(db_sh.get("shot_id") or f"SC{scnum:02d}_SH{snum:03d}")
            spec = plan_by_id.get(candidate_sid)
            if spec is None and idx < len(plan.shots):
                spec = plan.shots[idx]
            if spec is None:
                continue
            if only_shot_id is not None and spec.shot_id != only_shot_id and candidate_sid != only_shot_id:
                continue

            mid = spec.camera_movement.movement_id
            mv_spec = get_movement(mid)
            dur_s = round(spec.camera_movement.duration_frames / float(fps), 2)
            clause_5slot = compile_5slot_camera_clause(spec, duration_s=dur_s, compact=True)
            probe_prompt = " ".join(
                p for p in (spec.scene_context, spec.story_beat, spec.acting_direction) if p
            ).strip()
            fit = evaluate_first_frame_camera_fit(
                spec,
                start_frame_prompt=probe_prompt,
                provider_id=spec.generation_policy.provider or plan.provider,
                allow_experimental=spec.generation_policy.allow_experimental,
            )

            merged_sh = dict(db_sh)
            merged_sh.update(
                {
                    "shot_id": spec.shot_id,
                    "movement_id": mid,
                    "camera": mv_spec.display_name,
                    "camera_move": mv_spec.display_name,
                    "camera_movement": mv_spec.display_name,
                    "camera_5slot_clause": clause_5slot,
                    "geometric_affordance": mv_spec.geometric_affordance,
                    "shot_size_v4": spec.shot_size,
                    "camera_level_v4": spec.camera_level,
                    "lipsync_risk": mv_spec.lipsync_risk,
                    "camera_fit_status": fit.status,
                    "camera_fit_notes": list(fit.camera_fit_notes) + list(fit.warnings),
                    "emotional_rationale": spec.emotional_rationale,
                    "katz_staging": dict(spec.katz_staging or {}),
                    "visible_characters_v4": list(spec.visible_characters),
                }
            )
            sc_obj = scenes_map.get(scnum)
            ordinal_slots = None
            if hasattr(self, "_plan_shot_ref_slots") and film_refs:
                try:
                    ordinal_slots = self._plan_shot_ref_slots(merged_sh, bible, sc_obj, film_refs, max_refs=4) or None
                except Exception:
                    ordinal_slots = None

            frame_prompt = build_flow_frame_prompt(merged_sh, bible, sc_obj, ordinal_refs=ordinal_slots)
            veo_prompt = build_flow_veo_clip_prompt(merged_sh, bible, sc_obj, ordinal_refs=ordinal_slots)
            saved = self.db.update_shot(
                int(db_sh["id"]),
                v4_shot_id=spec.shot_id,
                movement_id=mid,
                camera=mv_spec.display_name,
                camera_move=mv_spec.display_name,
                camera_movement=mv_spec.display_name,
                camera_5slot_clause=clause_5slot,
                geometric_affordance=mv_spec.geometric_affordance,
                shot_size_v4=spec.shot_size,
                camera_level_v4=spec.camera_level,
                lipsync_risk=mv_spec.lipsync_risk,
                camera_fit_status=fit.status,
                camera_fit_notes=list(fit.camera_fit_notes) + list(fit.warnings),
                emotional_rationale=spec.emotional_rationale,
                katz_staging=dict(spec.katz_staging or {}),
                visible_characters_v4=list(spec.visible_characters),
                frame_prompt=frame_prompt,
                veo_prompt=veo_prompt,
                clip_prompt=veo_prompt,
            )
            updated_rows.append(saved)
        return updated_rows

    def get_cinematography_plan_v4(self, film_id: int) -> dict[str, Any]:
        """Return persisted cinematography plan for a film, or auto-generate an initial plan if none exists."""
        from .cinematography import CinematicShotPlan, CinematographyDirector, compile_cinematic_muse_prompt

        fid = int(film_id)
        film = self._require_film(fid)
        plan_path = self._cinematography_plan_path(film)
        alt_v4_path = self._film_dir(film) / "cinematography_plan_v4.json"
        if plan_path.is_file():
            plan = CinematicShotPlan.from_dict(json.loads(plan_path.read_text(encoding="utf-8")))
        elif alt_v4_path.is_file():
            plan = CinematicShotPlan.from_dict(json.loads(alt_v4_path.read_text(encoding="utf-8")))
        else:
            shot_inputs = self._build_shot_inputs_from_film(film, fps=24)
            total_f = sum(int(x["duration_frames"]) for x in shot_inputs) or 5760
            settings = film.get("settings") or {}
            cine_style = str(settings.get("cinematography_style") or "prestige_drama")
            director = CinematographyDirector(provider="muse_video_default", cinematography_style=cine_style)
            plan = director.direct_film(
                production_id=f"film_{fid}",
                fps=24,
                target_duration_frames=total_f,
                shot_inputs=shot_inputs,
            )
            self._write_cinematography_plan_files(film, plan.to_dict())

        bible = film.get("bible") or {}
        char_reg = {str(c.get("id") or c.get("name") or "").upper(): c for c in (bible.get("characters") or [])}
        previews = {
            s.shot_id: compile_cinematic_muse_prompt(
                s, fps=plan.fps, character_registry=char_reg, all_film_character_ids=list(char_reg.keys())
            ).to_dict()
            for s in plan.shots
        }
        return {"ok": True, "film_id": fid, "plan": plan.to_dict(), "prompt_previews": previews}

    def auto_direct_cinematography_v4(
        self,
        film_id: int,
        *,
        provider: str = "muse_video_default",
        cinematography_style: str = "prestige_drama",
        allow_experimental: bool = False,
        respect_locked: bool = True,
    ) -> dict[str, Any]:
        """Run Auto Cinematography Director across all unlocked shots, persist plan, and sync DB shot prompts."""
        from .cinematography import (
            CinematicShotPlan,
            CinematographyDirector,
            compile_cinematic_muse_prompt,
            compute_selective_invalidation,
        )

        fid = int(film_id)
        film = self._require_film(fid)
        plan_path = self._cinematography_plan_path(film)
        alt_v4_path = self._film_dir(film) / "cinematography_plan_v4.json"
        existing_file = plan_path if plan_path.is_file() else (alt_v4_path if alt_v4_path.is_file() else None)
        old_plan = (
            CinematicShotPlan.from_dict(json.loads(existing_file.read_text(encoding="utf-8")))
            if existing_file is not None
            else None
        )

        manual_overrides: dict[str, dict[str, Any]] = {}
        if respect_locked and old_plan is not None:
            for s in old_plan.shots:
                if s.camera_locked:
                    manual_overrides[s.shot_id] = {
                        "movement_id": s.camera_movement.movement_id,
                        "shot_size": s.shot_size,
                        "camera_level": s.camera_level,
                        "motion_intensity": s.camera_movement.motion_intensity,
                        "start_framing": s.camera_movement.start_framing,
                        "end_framing": s.camera_movement.end_framing,
                        "camera_locked": True,
                        "emotional_rationale": s.emotional_rationale,
                    }

        shot_inputs = self._build_shot_inputs_from_film(film, fps=24)
        total_f = sum(int(x["duration_frames"]) for x in shot_inputs) or 5760
        director = CinematographyDirector(
            provider=provider,
            cinematography_style=cinematography_style,
            allow_experimental=allow_experimental,
        )
        new_plan = director.direct_film(
            production_id=f"film_{fid}",
            fps=24,
            target_duration_frames=total_f,
            shot_inputs=shot_inputs,
            manual_overrides=manual_overrides,
        )
        self._write_cinematography_plan_files(film, new_plan.to_dict())
        synced_shots = self._sync_plan_to_db_shots_v4(fid, film, new_plan)

        invalidation = (
            compute_selective_invalidation(old_plan, new_plan).to_dict()
            if old_plan is not None
            else {
                "invalidated_shot_ids": [s.shot_id for s in new_plan.shots],
                "preserved_shot_ids": [],
                "invalidated_artifact_ids": [],
                "preserved_artifact_ids": [],
                "reason_by_shot": {s.shot_id: "initial_plan" for s in new_plan.shots},
            }
        )
        bible = film.get("bible") or {}
        char_reg = {str(c.get("id") or c.get("name") or "").upper(): c for c in (bible.get("characters") or [])}
        previews = {
            s.shot_id: compile_cinematic_muse_prompt(
                s, fps=new_plan.fps, character_registry=char_reg, all_film_character_ids=list(char_reg.keys())
            ).to_dict()
            for s in new_plan.shots
        }
        return {
            "ok": True,
            "film_id": fid,
            "plan": new_plan.to_dict(),
            "selective_invalidation": invalidation,
            "prompt_previews": previews,
            "synced_shot_count": len(synced_shots),
        }

    def override_shot_cinematography_v4(
        self,
        film_id: int,
        shot_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist a manual cinematography override for a single shot and selectively invalidate ONLY that shot."""
        from .cinematography import (
            CAMERA_MOVEMENT_REGISTRY,
            SHOT_SIZE_OPTICS_MAP,
            CameraMovementInstruction,
            CinematicShotPlan,
            SpatialContinuityEngine,
            compile_cinematic_muse_prompt,
            compute_selective_invalidation,
            enforce_katz_optical_coupling,
            get_movement,
            is_telephoto_lens,
            resolve_movement_for_provider,
        )

        fid = int(film_id)
        film = self._require_film(fid)
        plan_path = self._cinematography_plan_path(film)
        if not plan_path.is_file():
            self.get_cinematography_plan_v4(fid)
        old_plan = CinematicShotPlan.from_dict(json.loads(plan_path.read_text(encoding="utf-8")))
        new_plan = CinematicShotPlan.from_dict(old_plan.to_dict())

        target = new_plan.get_shot(shot_id)
        if target is None:
            raise KeyError(f"Shot '{shot_id}' not found in cinematography plan for film #{fid}")

        provider = str(updates.get("provider") or target.generation_policy.provider or new_plan.provider)
        allow_exp = bool(updates.get("allow_experimental", target.generation_policy.allow_experimental))
        req_mid = str(updates.get("movement_id") or target.camera_movement.movement_id)
        explicit_move = bool(updates.get("movement_id"))
        explicit_size = bool(updates.get("shot_size"))
        explicit_lens = False

        if "shot_size" in updates and updates["shot_size"]:
            new_sz = str(updates["shot_size"]).strip().lower()
            target.shot_size = new_sz
            # P5.5 F-C6: Auto-update lens & DoF from SHOT_SIZE_OPTICS_MAP (covers all 12 sizes incl. full_shot/two_shot/three_shot)
            optics = SHOT_SIZE_OPTICS_MAP.get(new_sz)
            if optics:
                target.lens.focal_length_feel = optics["lens_feel"]
                target.lens.depth_of_field = optics["dof"]
        lens_ov = updates.get("lens") if isinstance(updates.get("lens"), dict) else {}
        explicit_lf = (
            updates.get("lens_feel")
            or updates.get("focal_length_feel")
            or lens_ov.get("focal_length_feel")
            or lens_ov.get("lens_feel")
        )
        explicit_dof = (
            updates.get("dof")
            or updates.get("depth_of_field")
            or lens_ov.get("depth_of_field")
            or lens_ov.get("dof")
        )
        if explicit_lf:
            target.lens.focal_length_feel = str(explicit_lf)
            explicit_lens = True
        if explicit_dof:
            target.lens.depth_of_field = str(explicit_dof)
        if "camera_level" in updates and updates["camera_level"]:
            target.camera_level = str(updates["camera_level"])
        if "camera_locked" in updates:
            target.camera_locked = bool(updates["camera_locked"])
        if "director_mode" in updates and updates["director_mode"] in {"auto", "manual"}:
            target.director_mode = str(updates["director_mode"])
        else:
            target.director_mode = "manual"
        if "cinematography_style" in updates and updates["cinematography_style"]:
            target.cinematography_style = str(updates["cinematography_style"])
        if "emotional_rationale" in updates:
            target.emotional_rationale = str(updates["emotional_rationale"])
        if "active_speaker_id" in updates:
            target.active_speaker_id = str(updates["active_speaker_id"]).upper() if updates["active_speaker_id"] else None
        if "visible_characters" in updates and isinstance(updates["visible_characters"], list):
            target.visible_characters = [str(c).upper() for c in updates["visible_characters"]]
            target.silent_characters = [c for c in target.visible_characters if c != target.active_speaker_id]
        if isinstance(updates.get("katz_staging"), dict):
            merged_ks = dict(target.katz_staging or {})
            merged_ks.update(updates["katz_staging"])
            target.katz_staging = merged_ks

        dur_f = int(updates.get("duration_frames") or target.camera_movement.duration_frames)
        has_dlg = bool(target.active_speaker_id and target.audio.dialogue_text.strip())
        is_offscreen_indirection = bool(
            has_dlg and target.active_speaker_id and target.active_speaker_id not in target.visible_characters
        )
        multi_face = len(target.visible_characters) > 1 and not is_offscreen_indirection
        # P5.5 F-C6: Honor Dirty OTS / Depth Two-Shot / Three-Shot / Indirection FM-18 safety on override
        if has_dlg and multi_face:
            if target.shot_size == "over_the_shoulder":
                target.katz_staging.setdefault("over_the_shoulder_occluded", True)
            elif target.shot_size in {"two_shot", "three_shot", "full_shot"}:
                target.katz_staging.setdefault("katz_depth_staged", True)
                target.katz_staging.setdefault("over_the_shoulder_occluded", True)
        elif is_offscreen_indirection:
            target.katz_staging.setdefault("mode", "indirection")
            target.katz_staging.setdefault("indirection_mode", "offscreen_speaker_on_listener")

        res = resolve_movement_for_provider(
            provider,
            req_mid,
            has_dialogue=has_dlg,
            multi_face_visible=multi_face,
            allow_experimental=allow_exp,
        )
        final_mid = res.resolved_movement_id

        # P5.5 F-C6: Enforce Steven Katz Optical Coupling Guard on manual overrides (NEVER 85mm + push_in/dolly_in!)
        keep_tele = bool(explicit_lens or (explicit_size and not explicit_move and is_telephoto_lens(target.lens.focal_length_feel)))
        cpl = enforce_katz_optical_coupling(
            final_mid,
            target.lens.focal_length_feel,
            target.lens.depth_of_field,
            target.shot_size,
            keep_telephoto_lens=keep_tele,
            has_dialogue=has_dlg,
        )
        if cpl.adjusted:
            if cpl.movement_id != final_mid and cpl.movement_id in CAMERA_MOVEMENT_REGISTRY:
                final_mid = cpl.movement_id
            target.lens.focal_length_feel = cpl.lens_feel
            target.lens.depth_of_field = cpl.dof
            target.katz_staging["optical_coupling"] = cpl.to_dict()
            if cpl.foreground_parallax_cue:
                target.katz_staging["foreground_parallax_cue"] = cpl.foreground_parallax_cue

        final_spec = get_movement(final_mid)
        target.camera_movement = CameraMovementInstruction.from_registry(
            final_mid,
            duration_frames=dur_f,
            start_framing=str(updates.get("start_framing") or target.shot_size),
            end_framing=str(updates.get("end_framing") or (target.shot_size if explicit_size else target.camera_movement.end_framing)),
            motion_intensity=str(updates.get("motion_intensity") or final_spec.motion_intensity),
        )
        target.camera_movement.prefer_in_editing = res.execution_stage == "POST_PRODUCTION_EDIT"
        target.generation_policy.provider = provider
        target.generation_policy.prefer_in_editing = res.execution_stage == "POST_PRODUCTION_EDIT"
        target.generation_policy.lipsync_risk = final_spec.lipsync_risk
        target.generation_policy.fallback_movement_id = final_spec.fallback_movement_id
        target.generation_policy.downgraded_from = req_mid if (res.downgraded or final_mid != req_mid) else None
        target.generation_policy.downgrade_reason = (
            "; ".join(x for x in (res.downgrade_reason, cpl.reason if cpl.adjusted else "") if x)
        )
        target.generation_policy.allow_experimental = allow_exp

        # Re-validate spatial continuity across plan
        cont_rep = SpatialContinuityEngine().validate_plan(new_plan.shots)
        new_plan.continuity_report = cont_rep.to_dict()
        new_plan.director_mode = "hybrid"
        self._write_cinematography_plan_files(film, new_plan.to_dict())
        synced_shots = self._sync_plan_to_db_shots_v4(fid, film, new_plan, only_shot_id=shot_id)

        invalidation = compute_selective_invalidation(old_plan, new_plan).to_dict()
        bible = film.get("bible") or {}
        char_reg = {str(c.get("id") or c.get("name") or "").upper(): c for c in (bible.get("characters") or [])}
        compiled = compile_cinematic_muse_prompt(
            target, fps=new_plan.fps, character_registry=char_reg, all_film_character_ids=list(char_reg.keys())
        )
        # Persist versioned prompt record into ArtifactRegistry
        from .artifact_registry import ArtifactRegistry
        from .cinematography import record_compiled_prompt_version

        reg = ArtifactRegistry(self._film_dir(film) / "artifact_registry.json")
        pv = record_compiled_prompt_version(
            reg,
            compiled,
            production_id=new_plan.production_id,
            model_identity=provider,
            generation_params={
                "fps": new_plan.fps,
                "duration_frames": target.planned_duration_frames,
                "shot_size": target.shot_size,
                "camera_level": target.camera_level,
                "director_mode": target.director_mode,
            },
        )
        return {
            "ok": True,
            "film_id": fid,
            "shot_id": shot_id,
            "shot": target.to_dict(),
            "provider_resolution": res.to_dict(),
            "prompt_preview": compiled.to_dict(),
            "prompt_version": pv.to_dict(),
            "selective_invalidation": invalidation,
            "continuity_report": new_plan.continuity_report,
            "plan": new_plan.to_dict(),
            "synced_db_shot": synced_shots[0] if synced_shots else None,
        }

    def run_preflight_batch_readiness_v4(
        self,
        film_id: int,
        *,
        provider_id: str = "muse_video_default",
        scene_reference_paths: dict[str, str] | None = None,
        costume_metadata_by_char: dict[str, str] | None = None,
        allow_paid_calls: bool = False,
        live_mode: bool = False,
        require_ascii_filenames: bool = True,
        strict_aspect_ratio_lock: bool = False,
        aspect_ratio_tolerance: float = 0.05,
    ) -> dict[str, Any]:
        """Run 5-pillar YouMind/Muse preflight & batch readiness evaluation for a film."""
        from .artifact_registry import ArtifactRegistry
        from .cinematography import evaluate_provider_batch_readiness

        fid = int(film_id)
        film = self._require_film(fid)
        fdir = self._film_dir(film)
        fdir.mkdir(parents=True, exist_ok=True)
        contract = self.get_production_contract_v4(fid)
        reg = ArtifactRegistry(fdir / "artifact_registry.json")

        decision = evaluate_provider_batch_readiness(
            contract,
            work_dir=fdir / "preflight_benchmarks",
            registry=reg,
            provider_id=provider_id,
            scene_reference_paths=scene_reference_paths,
            costume_metadata_by_char=costume_metadata_by_char,
            allow_paid_calls=allow_paid_calls,
            live_mode=live_mode,
            require_ascii_filenames=require_ascii_filenames,
            strict_aspect_ratio_lock=strict_aspect_ratio_lock,
            aspect_ratio_tolerance=aspect_ratio_tolerance,
        )
        payload = decision.to_dict()
        payload["film_id"] = fid
        (fdir / "batch_readiness.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return {"ok": True, **payload}

    def propose_quality_fallback_v4(
        self,
        film_id: int,
        shot_id: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """Propose (and optionally apply) a quality-based camera or editing fallback for a defective shot."""
        from .artifact_registry import ArtifactRegistry
        from .cinematography import (
            CinematicShotPlan,
            apply_quality_fallback_to_plan,
            compile_cinematic_muse_prompt,
            compute_selective_invalidation,
            propose_quality_based_fallback,
            record_compiled_prompt_version,
        )

        fid = int(film_id)
        film = self._require_film(fid)
        plan_path = self._cinematography_plan_path(film)
        if not plan_path.is_file():
            self.get_cinematography_plan_v4(fid)
        old_plan = CinematicShotPlan.from_dict(json.loads(plan_path.read_text(encoding="utf-8")))
        shot = old_plan.get_shot(shot_id)
        if shot is None:
            raise KeyError(f"Shot '{shot_id}' not found in cinematography plan for film #{fid}")

        proposal = propose_quality_based_fallback(
            shot,
            facial_distortion_detected=bool(body.get("facial_distortion_detected", False)),
            lipsync_contamination_detected=bool(body.get("lipsync_contamination_detected", False)),
            continuity_violation_detected=bool(body.get("continuity_violation_detected", False)),
            excessive_shake_detected=bool(body.get("excessive_shake_detected", False)),
            camera_qa=body.get("camera_qa"),
            lipsync_qa=body.get("lipsync_qa"),
            continuity_issues=body.get("continuity_issues"),
        )

        result: dict[str, Any] = {
            "ok": True,
            "film_id": fid,
            "shot_id": shot_id,
            "proposal": proposal.to_dict(),
            "applied": False,
        }
        if bool(body.get("apply", False)):
            new_plan = apply_quality_fallback_to_plan(old_plan, proposal)
            self._write_cinematography_plan_files(film, new_plan.to_dict())
            synced_shots = self._sync_plan_to_db_shots_v4(fid, film, new_plan, only_shot_id=shot_id)
            inv = compute_selective_invalidation(old_plan, new_plan).to_dict()
            updated_shot = new_plan.get_shot(shot_id)
            bible = film.get("bible") or {}
            char_reg = {str(c.get("id") or c.get("name") or "").upper(): c for c in (bible.get("characters") or [])}
            compiled = compile_cinematic_muse_prompt(
                updated_shot,
                fps=new_plan.fps,
                character_registry=char_reg,
                all_film_character_ids=list(char_reg.keys()),
            )
            reg = ArtifactRegistry(self._film_dir(film) / "artifact_registry.json")
            pv = record_compiled_prompt_version(
                reg,
                compiled,
                production_id=new_plan.production_id,
                model_identity=updated_shot.generation_policy.provider,
                changed_variable=proposal.changed_variable,
                generation_params={"fallback_triggers": list(proposal.trigger_defects)},
            )
            result["applied"] = True
            result["selective_invalidation"] = inv
            result["prompt_preview"] = compiled.to_dict()
            result["prompt_version"] = pv.to_dict()
            result["shot"] = updated_shot.to_dict()
            result["synced_db_shot"] = synced_shots[0] if synced_shots else None
        return result

    def run_ab_prompt_test_v4(
        self,
        film_id: int,
        shot_id: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """Run a controlled single-variable A/B prompt test preserving both variants in ArtifactRegistry."""
        from .artifact_registry import ArtifactRegistry
        from .cinematography import CinematicShotPlan, ControlledABPromptTester

        fid = int(film_id)
        film = self._require_film(fid)
        plan_path = self._cinematography_plan_path(film)
        if not plan_path.is_file():
            self.get_cinematography_plan_v4(fid)
        plan = CinematicShotPlan.from_dict(json.loads(plan_path.read_text(encoding="utf-8")))
        shot = plan.get_shot(shot_id)
        if shot is None:
            raise KeyError(f"Shot '{shot_id}' not found in cinematography plan for film #{fid}")

        reg = ArtifactRegistry(self._film_dir(film) / "artifact_registry.json")
        tester = ControlledABPromptTester(reg)
        bible = film.get("bible") or {}
        char_reg = {str(c.get("id") or c.get("name") or "").upper(): c for c in (bible.get("characters") or [])}

        exp = tester.evaluate_ab_pair(
            production_id=plan.production_id,
            baseline_shot=shot,
            mutations=dict(body.get("mutations") or {}),
            variant_a_clip_path=str(body["variant_a_clip_path"]),
            variant_b_clip_path=str(body["variant_b_clip_path"]),
            fps=plan.fps,
            model_identity=str(body.get("model_identity") or shot.generation_policy.provider),
            character_registry=char_reg,
            all_film_character_ids=list(char_reg.keys()),
            variant_a_audio_events=body.get("variant_a_audio_events"),
            variant_b_audio_events=body.get("variant_b_audio_events"),
            allow_multi_variable=bool(body.get("allow_multi_variable", False)),
        )
        return {"ok": True, "film_id": fid, "experiment": exp.to_dict()}

    def list_prompt_versions_v4(self, film_id: int, shot_id: str | None = None) -> dict[str, Any]:
        """Return versioned Muse prompts and A/B experiments recorded in ArtifactRegistry."""
        from .artifact_registry import ArtifactRegistry

        fid = int(film_id)
        film = self._require_film(fid)
        reg = ArtifactRegistry(self._film_dir(film) / "artifact_registry.json")
        versions = [p.to_dict() for p in reg.list_prompt_versions(shot_id=shot_id)]
        experiments = reg.list_ab_experiments(shot_id=shot_id)
        return {
            "ok": True,
            "film_id": fid,
            "shot_id": shot_id,
            "prompt_versions": versions,
            "ab_experiments": experiments,
        }

    def export_preprod_docs_v4(
        self,
        film_id: int,
        *,
        formats: list[str] | None = None,
        include_tech_badges: bool = True,
    ) -> dict[str, Any]:
        """Export Tech Breakdown (.xlsx) and Literary Script (.html) pre-production docs for a film."""
        from .cinematography import CinematicShotPlan
        from .preprod_export import export_preprod_package

        fid = int(film_id)
        film = self._require_film(fid)
        contract = self.get_production_contract_v4(fid)
        plan_path = self._cinematography_plan_path(film)
        if not plan_path.is_file():
            self.get_cinematography_plan_v4(fid)
        plan = CinematicShotPlan.from_dict(json.loads(plan_path.read_text(encoding="utf-8")))
        out_dir = self._film_dir(film) / "06_preprod_exports"
        res = export_preprod_package(
            contract,
            out_dir,
            cinematography_plan=plan,
            formats=formats,
            include_tech_badges=include_tech_badges,
        )
        return {"ok": True, "film_id": fid, **res}
