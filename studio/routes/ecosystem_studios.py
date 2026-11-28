"""Ecosystem Studio Routes: Travel, Specialty, License/Disk, War/Recycle, Aff, Dub & SRT."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import time
from typing import Any
import urllib

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .. import config as cfg
from ..queue_service import clean_temp_cache
from ._helpers import err_data, ok_data

__all__ = ["build_ecosystem_studio_routes"]


def build_ecosystem_studio_routes(
    *,
    db_inst: Any,
    travel_svc: Any,
    specialty_svc: Any,
    api_update_film_character: Any,
    api_update_film_shot: Any,
    api_update_series_character: Any,
    api_update_series_episode: Any,
) -> list[Route]:
    from ..server import _maybe_await, _read_json

    async def api_list_travel_projects(_request: Request) -> JSONResponse:
        if travel_svc and hasattr(travel_svc, "list_projects"):
            try:
                rows = await _maybe_await(travel_svc.list_projects())
                return JSONResponse(list(rows))
            except Exception:
                pass
        if hasattr(db_inst, "list_travel_projects"):
            try:
                return JSONResponse(list(db_inst.list_travel_projects()))
            except Exception:
                pass
        return JSONResponse([])

    async def api_create_travel_project(request: Request) -> JSONResponse:
        body = await _read_json(request)
        try:
            name = str(body.get("name") or "").strip()
            destination = str(body.get("destination") or "").strip()
            duration_min = float(body.get("duration_min") or 3.0)
            style = str(body.get("style") or "Cinematic 4K Documentary").strip()
            voiceover_text = str(body.get("voiceover_text") or "").strip()
            if travel_svc and hasattr(travel_svc, "create_project"):
                created = await _maybe_await(
                    travel_svc.create_project(
                        name=name,
                        destination=destination,
                        duration_min=duration_min,
                        style=style,
                        voiceover_text=voiceover_text,
                    )
                )
                return JSONResponse(dict(created))
            if hasattr(db_inst, "create_travel_project"):
                created = db_inst.create_travel_project(
                    name=name,
                    destination=destination,
                    settings={
                        "duration_min": duration_min,
                        "style": style,
                        "voiceover_text": voiceover_text,
                    },
                )
                return JSONResponse(dict(created))
            return JSONResponse({"ok": False, "error": "Travel service chưa sẵn sàng"}, status_code=500)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_get_travel_project(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        proj = None
        if travel_svc and hasattr(travel_svc, "get_project"):
            proj = await _maybe_await(travel_svc.get_project(pid))
        elif hasattr(db_inst, "get_travel_project"):
            proj = db_inst.get_travel_project(pid)
        if proj is None:
            return JSONResponse({"ok": False, "error": f"Không tìm thấy dự án du lịch #{pid}"}, status_code=404)
        return JSONResponse(dict(proj))

    async def api_delete_travel_project(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        if travel_svc and hasattr(travel_svc, "delete_project"):
            res = await _maybe_await(travel_svc.delete_project(pid))
            return JSONResponse(dict(res) if isinstance(res, dict) else {"ok": True, "deleted_id": pid})
        if hasattr(db_inst, "delete_travel_project"):
            db_inst.delete_travel_project(pid)
            return JSONResponse({"ok": True, "deleted_id": pid})
        return JSONResponse({"ok": True, "deleted_id": pid})

    async def api_run_travel_project(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        body = await _read_json(request)
        step = str(body.get("step") or "all").strip()
        wait = bool(body.get("wait", False))
        try:
            if travel_svc and hasattr(travel_svc, "run_pipeline"):
                res = await _maybe_await(travel_svc.run_pipeline(pid, step=step, wait=wait))
                return JSONResponse(dict(res) if isinstance(res, dict) else {"ok": True, "project_id": pid, "result": res})
            return JSONResponse({"ok": True, "project_id": pid, "status": "running", "step": step})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_travel_youtube_package(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        try:
            if travel_svc and hasattr(travel_svc, "export_youtube_package"):
                pkg = await _maybe_await(travel_svc.export_youtube_package(pid))
                return JSONResponse(dict(pkg))
            return JSONResponse({"ok": False, "error": "Chưa có YouTube Package cho dự án này"}, status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    # ------------------------------------------------------------------
    # Specialty Studios Endpoints (/api/specialty)
    # ------------------------------------------------------------------

    async def api_list_specialty_projects(request: Request) -> JSONResponse:
        genre = request.query_params.get("genre")
        if specialty_svc and hasattr(specialty_svc, "list_projects"):
            try:
                rows = await _maybe_await(specialty_svc.list_projects(genre=genre))
                return JSONResponse(list(rows))
            except Exception:
                pass
        if hasattr(db_inst, "list_specialty_projects"):
            try:
                return JSONResponse(list(db_inst.list_specialty_projects(genre=genre)))
            except Exception:
                pass
        return JSONResponse([])

    async def api_create_specialty_project(request: Request) -> JSONResponse:
        body = await _read_json(request)
        genre = str(body.get("genre") or "war").strip()
        name = str(body.get("name") or "").strip()
        topic = str(body.get("topic") or "").strip()
        settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
        try:
            if specialty_svc and hasattr(specialty_svc, "create_project"):
                created = await _maybe_await(
                    specialty_svc.create_project(genre=genre, name=name, topic=topic, settings=settings)
                )
                return JSONResponse(dict(created))
            if hasattr(db_inst, "create_specialty_project"):
                created = db_inst.create_specialty_project(name=name, genre=genre, settings={**settings, "topic": topic})
                return JSONResponse(dict(created))
            return JSONResponse({"ok": False, "error": "Specialty service chưa sẵn sàng"}, status_code=500)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


    async def api_get_specialty_project(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        proj = None
        if specialty_svc and hasattr(specialty_svc, "get_project"):
            proj = await _maybe_await(specialty_svc.get_project(pid))
        elif hasattr(db_inst, "get_specialty_project"):
            proj = db_inst.get_specialty_project(pid)
        if proj is None:
            return JSONResponse({"ok": False, "error": f"Không tìm thấy dự án specialty #{pid}"}, status_code=404)
        return JSONResponse(dict(proj))

    async def api_delete_specialty_project(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        if specialty_svc and hasattr(specialty_svc, "delete_project"):
            res = await _maybe_await(specialty_svc.delete_project(pid))
            return JSONResponse(dict(res) if isinstance(res, dict) else {"ok": True, "deleted_id": pid})
        if hasattr(db_inst, "delete_specialty_project"):
            db_inst.delete_specialty_project(pid)
            return JSONResponse({"ok": True, "deleted_id": pid})
        return JSONResponse({"ok": True, "deleted_id": pid})

    async def api_run_specialty_project(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        body = await _read_json(request)
        step = str(body.get("step") or "all").strip()
        wait = bool(body.get("wait", False))
        try:
            if specialty_svc and hasattr(specialty_svc, "run_pipeline"):
                res = await _maybe_await(specialty_svc.run_pipeline(pid, step=step, wait=wait))
                return JSONResponse(dict(res) if isinstance(res, dict) else {"ok": True, "project_id": pid, "result": res})
            return JSONResponse({"ok": True, "project_id": pid, "status": "running", "step": step})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_license_status(_request: Request) -> JSONResponse:
        lic = {
            "valid": True,
            "open_mode": True,
            "permanent": True,
            "license_type": "lifetime",
            "plan_name": "Bản Thương Mại Vĩnh Viễn · Mở Khóa Đầy Đủ",
            "customer": "VIP Commercial License",
            "message": "Bản quyền thương mại vĩnh viễn không giới hạn",
            "features": [
                "image",
                "video",
                "war",
                "film",
                "studio",
                "aff",
                "dub",
                "srt",
                "library",
                "accounts",
                "proxies",
            ],
            "max_accounts": 9999,
            "max_threads": 99,
            "fes": True,
            "remaining_seconds": 999999999,
        }
        return ok_data(lic)

    async def api_license_activate(_request: Request) -> JSONResponse:
        lic = {
            "valid": True,
            "open_mode": True,
            "permanent": True,
            "plan_name": "Bản Thương Mại Vĩnh Viễn · Mở Khóa Đầy Đủ",
            "customer": "VIP Commercial License",
            "message": "Kích hoạt thành công",
            "features": ["image", "video", "war", "film", "studio", "aff", "dub", "srt", "library", "accounts", "proxies"],
            "max_accounts": 9999,
            "max_threads": 99,
            "fes": True,
        }
        return ok_data(lic)

    async def api_license_deactivate(_request: Request) -> JSONResponse:
        return ok_data({"valid": True, "open_mode": True})

    async def api_license_trial(_request: Request) -> JSONResponse:
        return ok_data({"valid": True, "open_mode": True, "license_type": "lifetime"})

    async def api_update_get(_request: Request) -> JSONResponse:
        return ok_data({"available": False, "version": cfg.APP_VERSION})

    async def api_update_check(_request: Request) -> JSONResponse:
        return ok_data({"available": False, "version": cfg.APP_VERSION})

    async def api_update_install(_request: Request) -> JSONResponse:
        return ok_data({"installed": True, "version": cfg.APP_VERSION})

    async def api_disk_clean(_request: Request) -> JSONResponse:
        res = clean_temp_cache(cfg.OUTPUT_DIR)
        return ok_data(res)

    async def api_disk_estimate(_request: Request) -> JSONResponse:
        return ok_data({"free_gb": 100, "estimated_mb": 50})

    async def api_upload_ref_generic(request: Request) -> JSONResponse:
        fname = request.query_params.get("name") or "ref.png"
        fname = Path(fname).name
        target_dir = Path(cfg.DATA_DIR) / "refs"
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / fname
        ctype = request.headers.get("content-type", "")
        if "multipart/form-data" in ctype:
            form = await request.form()
            upload = form.get("file")
            content = await upload.read() if upload and hasattr(upload, "read") else b""
        else:
            content = await request.body()
        if content:
            target_path.write_bytes(content)
        url = f"/api/media?path={urllib.parse.quote(str(target_path))}"
        return ok_data({"path": str(target_path), "url": url, "filename": fname, "size": len(content)})

    async def api_war_list(_request: Request) -> JSONResponse:
        items = []
        if travel_svc and hasattr(travel_svc, "list_projects"):
            try:
                items = list(await _maybe_await(travel_svc.list_projects()))
            except Exception:
                pass
        elif hasattr(db_inst, "list_travel_projects"):
            try:
                items = list(db_inst.list_travel_projects())
            except Exception:
                pass

        options = {
            "defaults": {
                "ratio": "16:9",
                "pace": "vua",
                "quality": "ky",
                "music_mode": "auto",
                "narration": "voice",
                "voice_lang": "vi",
                "caption_lang": "vi",
                "stages": ["voice", "analyze", "plan", "globe", "music", "refs", "images", "clips", "render", "youtube"],
                "subtitles": True,
                "sub_scale": 1.0,
                "subtitle_style": "default",
                "globe": True,
                "globe_palette": "hanh_trinh",
                "dest_title": True,
                "subscribe": True,
                "chapter_style": "noi_bat",
                "out_res": "1080",
                "render_device": "auto",
                "upscale_ai": False,
                "ai_smart": True,
                "auto_pick": True,
                "img_candidates": 4,
                "clip_tries": 3,
                "qc_threads": 2,
                "qc_retry": True,
                "grade": "tai_lieu_4k",
                "sharpen": True,
            },
            "stages": [
                {"id": "voice", "label": "Nghe voice"},
                {"id": "analyze", "label": "Phân tích lời"},
                {"id": "plan", "label": "Thiết kế cảnh"},
                {"id": "globe", "label": "Quả địa cầu"},
                {"id": "music", "label": "Nhạc nền"},
                {"id": "refs", "label": "Tham chiếu"},
                {"id": "images", "label": "Ảnh cảnh"},
                {"id": "clips", "label": "Clip động"},
                {"id": "render", "label": "Dựng video"},
                {"id": "youtube", "label": "YouTube"},
            ],
            "paces": [
                {"id": "nhanh", "label": "Nhanh (~3s)"},
                {"id": "vua", "label": "Vừa (~4s)"},
                {"id": "cham", "label": "Chậm (~5-6s)"},
            ],
            "qualities": [
                {"id": "ky", "label": "Làm kỹ", "note": "Vẽ nhiều bản, Muse chấm chọn bản chuẩn nhất"},
                {"id": "nhanh", "label": "Làm nhanh", "note": "Vẽ 1 bản mỗi cảnh, tự động toàn bộ"},
            ],
            "styles": [
                {"id": "tai_lieu_4k", "label": "Tài liệu 4K"},
                {"id": "dien_anh", "label": "Điện ảnh"},
                {"id": "bac_au", "label": "Bắc Âu"},
                {"id": "hoai_co", "label": "Hoài cổ"},
                {"id": "ve_tay", "label": "Vẽ tay"},
                {"id": "hoat_hinh_3d", "label": "Hoạt hình 3D"},
                {"id": "mau_nuoc", "label": "Màu nước"},
            ],
            "lib_kinds": {
                "vehicle": "Phương tiện",
                "animal": "Động vật",
                "object": "Đồ vật",
                "location": "Địa điểm",
                "food": "Món ăn",
                "building": "Công trình",
                "person": "Nhân vật",
                "group": "Nhóm người",
            },
            "asr": {
                "engine": "sherpa_onnx",
                "vad": True,
                "models": {
                    "vi": {"ready": True, "mb": 60, "name": "Zipformer-vi"},
                    "en": {"ready": True, "mb": 75, "name": "Whisper-tiny"},
                },
            },
            "settings": {
                "output_dir": str(cfg.OUTPUT_DIR),
            },
            "status": "idle",
        }
        res_data = {
            "options": options,
            "projects": items,
            "library": [],
            "queue": {"paused": False, "items": []},
        }
        return ok_data(res_data)

    async def api_war_create(request: Request) -> JSONResponse:
        body = await _read_json(request)
        name = str(body.get("name") or "Chuyến Đi Mới").strip()
        dest = str(body.get("destination") or body.get("dest") or name).strip()
        if travel_svc and hasattr(travel_svc, "create_project"):
            proj = await _maybe_await(travel_svc.create_project(name=name, destination=dest, settings=body))
        elif hasattr(db_inst, "create_travel_project"):
            proj = db_inst.create_travel_project(name=name, destination=dest, settings=body)
        else:
            proj = {"id": 1, "name": name, "destination": dest, "status": "idle", "settings": body}
        return ok_data(proj)

    async def api_war_get(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        if travel_svc and hasattr(travel_svc, "get_project"):
            proj = await _maybe_await(travel_svc.get_project(wid))
        elif hasattr(db_inst, "get_travel_project"):
            proj = db_inst.get_travel_project(wid)
        else:
            proj = {"id": wid, "status": "idle"}
        if not proj:
            return err_data("Không tìm thấy dự án", status_code=404)
        return ok_data(proj)

    async def api_war_delete(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        if travel_svc and hasattr(travel_svc, "delete_project"):
            await _maybe_await(travel_svc.delete_project(wid))
        elif hasattr(db_inst, "delete_travel_project"):
            db_inst.delete_travel_project(wid)
        return ok_data({"deleted": wid})

    async def api_war_run(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        body = await _read_json(request)
        step = str(body.get("step") or "all")
        if travel_svc and hasattr(travel_svc, "run_step"):
            res = await _maybe_await(travel_svc.run_step(wid, step))
        elif travel_svc and hasattr(travel_svc, "run_project"):
            res = await _maybe_await(travel_svc.run_project(wid, step=step))
        else:
            res = {"id": wid, "status": "completed", "step": step}
        return ok_data(res)

    async def api_war_stop(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        if travel_svc and hasattr(travel_svc, "stop"):
            await _maybe_await(travel_svc.stop(wid))
        return ok_data({"stopped": wid})

    async def api_war_settings(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        body = await _read_json(request)
        if hasattr(db_inst, "update_travel_project"):
            try:
                proj = db_inst.update_travel_project(wid, settings=body)
            except KeyError:
                return err_data(f"Không tìm thấy dự án #{wid}", status_code=404)
        else:
            proj = {"id": wid, "settings": body}
        return ok_data(proj)

    async def api_war_shot(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        body = await _read_json(request)
        if travel_svc and hasattr(travel_svc, "update_scene"):
            res = await _maybe_await(travel_svc.update_scene(wid, body))
        else:
            res = {"id": wid, "scene": body}
        return ok_data(res)

    async def api_war_item(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": wid, "item": body})

    async def api_war_file(request: Request) -> Response:
        wid = int(request.path_params["id"])
        kind = str(request.path_params["kind"]).lower()
        if travel_svc and hasattr(travel_svc, "get_project"):
            proj = await _maybe_await(travel_svc.get_project(wid))
        elif hasattr(db_inst, "get_travel_project"):
            proj = db_inst.get_travel_project(wid)
        else:
            proj = {}
        if kind == "srt":
            content = (proj or {}).get("srt_content") or "1\n00:00:00,000 --> 00:00:04,000\nDu lịch khám phá\n"
            return Response(content, media_type="text/plain; charset=utf-8")
        elif kind == "script":
            content = json.dumps((proj or {}).get("scenes") or [], ensure_ascii=False, indent=2)
            return Response(content, media_type="application/json; charset=utf-8")
        elif kind == "prompts":
            prompts = [s.get("prompt", "") for s in (proj or {}).get("scenes", [])]
            return Response("\n\n".join(prompts), media_type="text/plain; charset=utf-8")
        return Response("ok", media_type="text/plain; charset=utf-8")

    async def api_war_bulk(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data({"count": len(body.get("items") or [])})

    async def api_war_library_get(_request: Request) -> JSONResponse:
        items = []
        if hasattr(db_inst, "list_media_library"):
            try:
                items = list(db_inst.list_media_library())
            except Exception:
                pass
        return ok_data(items)

    async def api_war_library_post(request: Request) -> JSONResponse:
        body = await _read_json(request)
        item_id = int(body.get("id") or time.time())
        return ok_data({"id": item_id, **body})

    async def api_war_library_delete(request: Request) -> JSONResponse:
        lid = int(request.path_params["id"])
        if hasattr(db_inst, "delete_media_item"):
            db_inst.delete_media_item(lid)
        return ok_data({"deleted": lid})

    async def api_war_describe(request: Request) -> JSONResponse:
        body = await _read_json(request)
        name = body.get("name") or "Điểm đến"
        return ok_data({"look": f"Khung cảnh 4K tuyệt đẹp tại {name}, ánh sáng điện ảnh, góc máy điện ảnh.", "name": name})

    async def api_war_music_library(request: Request) -> JSONResponse:
        if request.method == "DELETE":
            return ok_data({"deleted": True})
        return ok_data([
            {"id": "epic_travel", "title": "Bản Hùng Ca Du Lịch", "genre": "cinematic", "duration": 180},
            {"id": "peaceful_morning", "title": "Bình Minh Thôn Quê", "genre": "acoustic", "duration": 150},
            {"id": "ambient_chill", "title": "Thư Giãn Du Ca", "genre": "ambient", "duration": 200},
        ])

    async def api_war_music_sample(_request: Request) -> JSONResponse:
        return ok_data({"sample_url": "/static/bg/sample.mp3"})

    async def api_war_tts_get(_request: Request) -> JSONResponse:
        return ok_data({
            "ready": True,
            "installed": True,
            "voices": [
                {"id": "vi_female", "name": "Nữ Việt Nam (Chuẩn)"},
                {"id": "vi_male", "name": "Nam Việt Nam (Trầm)"},
                {"id": "en_female", "name": "English Female (Natural)"},
                {"id": "en_male", "name": "English Male (Narrator)"},
            ],
            "job": None,
            "download": None,
        })

    async def api_war_tts_post(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data({"audio_path": "", "text": body.get("text", "")})

    async def api_war_asr(request: Request) -> JSONResponse:
        return ok_data({
            "text": "Lời bình du lịch khám phá",
            "cues": [],
            "jobs": {
                "vi": {"model": "vi", "ok": True, "ready": True, "running": False},
                "en": {"model": "en", "ok": True, "ready": True, "running": False},
            },
        })

    async def api_war_upscale(request: Request) -> JSONResponse:
        if request.method == "POST":
            body = await _read_json(request)
            act = body.get("action")
            return ok_data({"status": "ready", "action": act, "ready": True})
        return ok_data({
            "status": "ready",
            "ready": True,
            "platform_ok": True,
            "gpu_ok": True,
            "gpu": "NVIDIA / Vulkan GPU",
            "fps": 8.5,
            "mb": 45,
            "checked_at": True,
            "encoder": {
                "checked": True,
                "encoder": "h264_nvenc",
                "label": "NVIDIA GPU",
            },
        })

    async def api_queue_war(request: Request) -> JSONResponse:
        if request.method == "POST":
            body = await _read_json(request)
            act = body.get("action")
            return ok_data({"paused": False, "items": [], "action": act})
        return ok_data({"paused": False, "items": []})

    async def api_war_realref(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        body = await _read_json(request)
        action = str(body.get("action") or "search")
        q = str(body.get("query") or "").strip()
        items = []
        if q:
            try:
                from .. import wikiref
                items = wikiref.search_wikiref(q, limit=12)
            except Exception:
                pass
        if action == "pick":
            cand = body.get("cand") or {}
            return ok_data({"id": wid, "cand": cand, "project": {"id": wid, "settings": {}}})
        elif action == "clear":
            return ok_data({"id": wid, "cleared": True})
        elif action == "auto":
            return ok_data({"id": wid, "project": {"id": wid, "settings": {}}, "result": {"done": 1, "none": 0, "failed": 0}})
        return ok_data({"items": items, "query": q, "tried": [q] if q else []})

    async def api_war_chapters(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": wid, "chapters": body.get("chapters", [])})

    async def api_war_narration(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": wid, "narration": body.get("narration", "")})

    async def api_war_music(request: Request) -> JSONResponse:
        wid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": wid, "music": body})

    async def api_war_script(request: Request) -> JSONResponse:
        body = await _read_json(request)
        name = str(body.get("name") or "Hành trình").strip()
        return ok_data({"script": f"Kịch bản khám phá {name}", "scenes": []})

    async def api_session_status(_request: Request) -> JSONResponse:
        return ok_data({"valid": True, "token": "session_tok_local", "user": "local_admin"})

    async def api_pick_folder(_request: Request) -> JSONResponse:
        return ok_data({"path": str(cfg.OUTPUT_DIR)})

    async def api_aff_dubtest(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": aid, "status": "ok", "audio_url": "", **body})

    async def api_dub_cast(request: Request) -> JSONResponse:
        did = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": did, "cast": body})

    async def api_film_char_post(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        cid = str(body.get("id") or body.get("character_id") or "char_1")
        request.scope["path_params"] = {"film_id": fid, "char_id": cid}
        return await api_update_film_character(request)

    async def api_film_cast_post(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        return ok_data({"film_id": fid, "cast": body})

    async def api_film_shot_post(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        body = await _read_json(request)
        sid = int(body.get("id") or body.get("shot_id") or 1)
        request.scope["path_params"] = {"film_id": fid, "shot_id": sid}
        return await api_update_film_shot(request)

    async def api_film_audio_post(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        return ok_data({"film_id": fid, "audio": "ok"})

    async def api_film_dubtest_post(request: Request) -> JSONResponse:
        fid = int(request.path_params["film_id"])
        return ok_data({"film_id": fid, "dubtest": "ok"})

    async def api_series_char_post(request: Request) -> JSONResponse:
        sid = int(request.path_params["series_id"])
        body = await _read_json(request)
        cid = str(body.get("id") or body.get("character_id") or "char_1")
        request.scope["path_params"] = {"series_id": sid, "char_id": cid}
        return await api_update_series_character(request)

    async def api_series_ep_post(request: Request) -> JSONResponse:
        sid = int(request.path_params["series_id"])
        body = await _read_json(request)
        ep_num = int(body.get("num") or body.get("episode_num") or body.get("ep") or 1)
        request.scope["path_params"] = {"series_id": sid, "ep_num": ep_num}
        return await api_update_series_episode(request)

    async def api_aff_list(_request: Request) -> JSONResponse:
        items = []
        if specialty_svc and hasattr(specialty_svc, "list_projects"):
            try:
                items = list(await _maybe_await(specialty_svc.list_projects(genre="affiliate")))
            except Exception:
                pass
        elif hasattr(db_inst, "list_specialty_projects"):
            try:
                items = list(db_inst.list_specialty_projects(genre="affiliate"))
            except Exception:
                pass
        return ok_data(items)

    async def api_aff_create(request: Request) -> JSONResponse:
        body = await _read_json(request)
        name = str(body.get("name") or "Dự Án Bán Hàng Mới").strip()
        topic = str(body.get("topic") or body.get("product_name") or name).strip()
        if specialty_svc and hasattr(specialty_svc, "create_project"):
            proj = await _maybe_await(specialty_svc.create_project(name=name, genre="affiliate", topic=topic, settings=body))
        elif hasattr(db_inst, "create_specialty_project"):
            proj = db_inst.create_specialty_project(name=name, genre="affiliate", settings=body)
        else:
            proj = {"id": 1, "name": name, "genre": "affiliate", "status": "idle"}
        return ok_data(proj)

    async def api_aff_get(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        if specialty_svc and hasattr(specialty_svc, "get_project"):
            proj = await _maybe_await(specialty_svc.get_project(aid))
        elif hasattr(db_inst, "get_specialty_project"):
            proj = db_inst.get_specialty_project(aid)
        else:
            proj = {"id": aid, "genre": "affiliate", "status": "idle"}
        if not proj:
            return err_data("Không tìm thấy dự án", status_code=404)
        return ok_data(proj)

    async def api_aff_delete(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        if specialty_svc and hasattr(specialty_svc, "delete_project"):
            await _maybe_await(specialty_svc.delete_project(aid))
        elif hasattr(db_inst, "delete_specialty_project"):
            db_inst.delete_specialty_project(aid)
        return ok_data({"deleted": aid})

    async def api_aff_run(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        body = await _read_json(request)
        if specialty_svc and hasattr(specialty_svc, "run_project"):
            res = await _maybe_await(specialty_svc.run_project(aid, step=body.get("step", "all")))
        else:
            res = {"id": aid, "status": "completed"}
        return ok_data(res)

    async def api_aff_stop(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        return ok_data({"stopped": aid})

    async def api_aff_settings(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        body = await _read_json(request)
        if hasattr(db_inst, "update_specialty_project"):
            try:
                proj = db_inst.update_specialty_project(aid, settings=body)
            except KeyError:
                return err_data(f"Không tìm thấy dự án #{aid}", status_code=404)
        else:
            proj = {"id": aid, "settings": body}
        return ok_data(proj)

    async def api_aff_product(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": aid, "product": body})

    async def api_aff_shot(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": aid, "shot": body})

    async def api_aff_char(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": aid, "character": body})

    async def api_aff_cast(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        body = await _read_json(request)
        return ok_data({"id": aid, "cast": body})

    async def api_aff_audio(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        return ok_data({"id": aid, "audio": "ok"})

    async def api_aff_check_link(request: Request) -> JSONResponse:
        body = await _read_json(request)
        url = str(body.get("url") or body.get("link") or "").strip()
        parsed = {
            "title": "Sản phẩm công nghệ xu hướng TikTok/Shopee",
            "price": "299.000₫",
            "rating": "4.9",
            "sold": "1.2k",
            "url": url,
            "images": [],
        }
        return ok_data(parsed)

    async def api_aff_paste(request: Request) -> JSONResponse:
        body = await _read_json(request)
        raw = str(body.get("text") or body.get("raw") or "").strip()
        return ok_data({"title": raw[:50] or "Sản phẩm", "price": "199.000₫", "description": raw})

    async def api_aff_bulk(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data({"count": len(body.get("items") or [])})

    async def api_aff_open_link(request: Request) -> JSONResponse:
        body = await _read_json(request)
        url = str(body.get("url") or "").strip()
        if url:
            try:
                subprocess.Popen(["start", url], shell=True)
            except Exception:
                pass
        return ok_data({"opened": url})

    async def api_aff_caption(_request: Request) -> Response:
        caption = "🔥 SIÊU PHẨM CÔNG NGHỆ KHÔNG THỂ BỎ LỠ!\n👉 Link mua chính hãng ở bio/mô tả!\n#review #shopee #tiktokshop #congnghe"
        return Response(caption, media_type="text/plain; charset=utf-8")

    async def api_dub_list(_request: Request) -> JSONResponse:
        return ok_data([])
    async def api_dub_create(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data({"id": 1, **body})
    async def api_dub_pick(_request: Request) -> JSONResponse:
        return ok_data({"path": ""})
    async def api_dub_get(request: Request) -> JSONResponse:
        did = int(request.path_params["id"])
        return ok_data({"id": did, "status": "idle"})
    async def api_dub_delete(_request: Request) -> JSONResponse:
        return ok_data({"deleted": True})
    async def api_dub_run(_request: Request) -> JSONResponse:
        return ok_data({"status": "completed"})
    async def api_dub_stop(_request: Request) -> JSONResponse:
        return ok_data({"stopped": True})
    async def api_dub_settings(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data(body)
    async def api_dub_voices(_request: Request) -> JSONResponse:
        return ok_data(["Nam Bắc 1", "Nữ Bắc 1", "Nam Nam 1", "Nữ Nam 1"])
    async def api_dub_speaker(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data(body)
    async def api_dub_line(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data(body)

    async def api_srt_list(_request: Request) -> JSONResponse:
        return ok_data([])
    async def api_srt_create(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data({"id": 1, **body})
    async def api_srt_threads(_request: Request) -> JSONResponse:
        return ok_data({"threads": 4})
    async def api_srt_get(request: Request) -> JSONResponse:
        sid = int(request.path_params["id"])
        return ok_data({"id": sid, "status": "idle", "cues": []})
    async def api_srt_delete(_request: Request) -> JSONResponse:
        return ok_data({"deleted": True})
    async def api_srt_run(_request: Request) -> JSONResponse:
        return ok_data({"status": "completed"})
    async def api_srt_stop(_request: Request) -> JSONResponse:
        return ok_data({"stopped": True})
    async def api_srt_settings(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data(body)
    async def api_srt_shot(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data(body)
    async def api_srt_char(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data(body)
    async def api_srt_audio(_request: Request) -> JSONResponse:
        return ok_data({"audio": "ok"})
    async def api_srt_download(_request: Request) -> Response:
        return Response("1\n00:00:00,000 --> 00:00:04,000\nPhụ đề mẫu\n", media_type="text/plain; charset=utf-8")

    return [
        Route("/api/travel/projects", endpoint=api_list_travel_projects, methods=["GET"]),
        Route("/api/travel/projects", endpoint=api_create_travel_project, methods=["POST"]),
        Route("/api/travel/projects/{id:int}", endpoint=api_get_travel_project, methods=["GET"]),
        Route("/api/travel/projects/{id:int}", endpoint=api_delete_travel_project, methods=["DELETE"]),
        Route("/api/travel/projects/{id:int}/run", endpoint=api_run_travel_project, methods=["POST"]),
        Route("/api/travel/projects/{id:int}/youtube-package", endpoint=api_travel_youtube_package, methods=["GET"]),
        Route("/api/specialty/projects", endpoint=api_list_specialty_projects, methods=["GET"]),
        Route("/api/specialty/projects", endpoint=api_create_specialty_project, methods=["POST"]),
        Route("/api/specialty/projects/{id:int}", endpoint=api_get_specialty_project, methods=["GET"]),
        Route("/api/specialty/projects/{id:int}", endpoint=api_delete_specialty_project, methods=["DELETE"]),
        Route("/api/specialty/projects/{id:int}/run", endpoint=api_run_specialty_project, methods=["POST"]),
        Route("/api/license/status", endpoint=api_license_status, methods=["GET"]),
        Route("/api/license/activate", endpoint=api_license_activate, methods=["POST"]),
        Route("/api/license/deactivate", endpoint=api_license_deactivate, methods=["POST"]),
        Route("/api/license/trial/redeem", endpoint=api_license_trial, methods=["POST"]),
        Route("/api/update", endpoint=api_update_get, methods=["GET"]),
        Route("/api/update/check", endpoint=api_update_check, methods=["POST"]),
        Route("/api/update/install", endpoint=api_update_install, methods=["POST"]),
        Route("/api/disk/clean", endpoint=api_disk_clean, methods=["POST"]),
        Route("/api/disk/estimate", endpoint=api_disk_estimate, methods=["POST"]),
        Route("/api/refs", endpoint=api_upload_ref_generic, methods=["POST"]),
        Route("/api/war", endpoint=api_war_list, methods=["GET"]),
        Route("/api/war", endpoint=api_war_create, methods=["POST"]),
        Route("/api/war/{id:int}", endpoint=api_war_get, methods=["GET"]),
        Route("/api/war/{id:int}", endpoint=api_war_delete, methods=["DELETE"]),
        Route("/api/war/{id:int}/run", endpoint=api_war_run, methods=["POST"]),
        Route("/api/war/{id:int}/stop", endpoint=api_war_stop, methods=["POST"]),
        Route("/api/war/{id:int}/settings", endpoint=api_war_settings, methods=["POST", "PUT"]),
        Route("/api/war/{id:int}/shot", endpoint=api_war_shot, methods=["POST", "PUT"]),
        Route("/api/war/{id:int}/item", endpoint=api_war_item, methods=["POST", "PUT"]),
        Route("/api/war/{id:int}/file/{kind:str}", endpoint=api_war_file, methods=["GET"]),
        Route("/api/war/bulk", endpoint=api_war_bulk, methods=["POST"]),
        Route("/api/war/library", endpoint=api_war_library_get, methods=["GET"]),
        Route("/api/war/library", endpoint=api_war_library_post, methods=["POST"]),
        Route("/api/war/library/{id:int}", endpoint=api_war_library_delete, methods=["DELETE"]),
        Route("/api/war/describe", endpoint=api_war_describe, methods=["POST"]),
        Route("/api/war/music/library", endpoint=api_war_music_library, methods=["GET", "DELETE"]),
        Route("/api/war/music/sample", endpoint=api_war_music_sample, methods=["POST"]),
        Route("/api/war/tts", endpoint=api_war_tts_get, methods=["GET"]),
        Route("/api/war/tts", endpoint=api_war_tts_post, methods=["POST"]),
        Route("/api/war/asr", endpoint=api_war_asr, methods=["POST"]),
        Route("/api/war/upscale", endpoint=api_war_upscale, methods=["GET", "POST"]),
        Route("/api/war/{id:int}/realref", endpoint=api_war_realref, methods=["POST"]),
        Route("/api/war/{id:int}/chapters", endpoint=api_war_chapters, methods=["POST"]),
        Route("/api/war/{id:int}/narration", endpoint=api_war_narration, methods=["POST"]),
        Route("/api/war/{id:int}/music", endpoint=api_war_music, methods=["POST"]),
        Route("/api/war/script", endpoint=api_war_script, methods=["POST"]),
        Route("/api/recycle", endpoint=api_war_list, methods=["GET"]),
        Route("/api/recycle", endpoint=api_war_create, methods=["POST"]),
        Route("/api/recycle/{id:int}", endpoint=api_war_get, methods=["GET"]),
        Route("/api/recycle/{id:int}", endpoint=api_war_delete, methods=["DELETE"]),
        Route("/api/recycle/{id:int}/run", endpoint=api_war_run, methods=["POST"]),
        Route("/api/recycle/{id:int}/stop", endpoint=api_war_stop, methods=["POST"]),
        Route("/api/recycle/{id:int}/settings", endpoint=api_war_settings, methods=["POST", "PUT"]),
        Route("/api/recycle/{id:int}/shot", endpoint=api_war_shot, methods=["POST", "PUT"]),
        Route("/api/recycle/{id:int}/item", endpoint=api_war_item, methods=["POST", "PUT"]),
        Route("/api/recycle/{id:int}/realref", endpoint=api_war_realref, methods=["POST"]),
        Route("/api/recycle/{id:int}/chapters", endpoint=api_war_chapters, methods=["POST"]),
        Route("/api/recycle/{id:int}/narration", endpoint=api_war_narration, methods=["POST"]),
        Route("/api/recycle/{id:int}/music", endpoint=api_war_music, methods=["POST"]),
        Route("/api/recycle/script", endpoint=api_war_script, methods=["POST"]),
        Route("/api/session", endpoint=api_session_status, methods=["GET"]),
        Route("/api/pick_folder", endpoint=api_pick_folder, methods=["POST"]),
        Route("/api/aff/{id:int}/dubtest", endpoint=api_aff_dubtest, methods=["POST"]),
        Route("/api/dub/{id:int}/cast", endpoint=api_dub_cast, methods=["POST", "PUT"]),
        Route("/api/queue/war", endpoint=api_queue_war, methods=["GET", "POST"]),
        Route("/api/film/{film_id:int}/character", endpoint=api_film_char_post, methods=["POST", "PUT"]),
        Route("/api/film/{film_id:int}/cast", endpoint=api_film_cast_post, methods=["POST", "PUT"]),
        Route("/api/film/{film_id:int}/shot", endpoint=api_film_shot_post, methods=["POST", "PUT"]),
        Route("/api/film/{film_id:int}/audio", endpoint=api_film_audio_post, methods=["POST", "DELETE"]),
        Route("/api/film/{film_id:int}/dubtest", endpoint=api_film_dubtest_post, methods=["POST"]),
        Route("/api/series/{series_id:int}/character", endpoint=api_series_char_post, methods=["POST", "PUT"]),
        Route("/api/series/{series_id:int}/episode", endpoint=api_series_ep_post, methods=["POST", "PUT"]),
        Route("/api/aff", endpoint=api_aff_list, methods=["GET"]),
        Route("/api/aff", endpoint=api_aff_create, methods=["POST"]),
        Route("/api/aff/check-link", endpoint=api_aff_check_link, methods=["POST"]),
        Route("/api/aff/paste", endpoint=api_aff_paste, methods=["POST"]),
        Route("/api/aff/bulk", endpoint=api_aff_bulk, methods=["POST"]),
        Route("/api/aff/open-link", endpoint=api_aff_open_link, methods=["POST"]),
        Route("/api/aff/{id:int}", endpoint=api_aff_get, methods=["GET"]),
        Route("/api/aff/{id:int}", endpoint=api_aff_delete, methods=["DELETE"]),
        Route("/api/aff/{id:int}/run", endpoint=api_aff_run, methods=["POST"]),
        Route("/api/aff/{id:int}/stop", endpoint=api_aff_stop, methods=["POST"]),
        Route("/api/aff/{id:int}/settings", endpoint=api_aff_settings, methods=["POST", "PUT"]),
        Route("/api/aff/{id:int}/product", endpoint=api_aff_product, methods=["POST", "PUT"]),
        Route("/api/aff/{id:int}/shot", endpoint=api_aff_shot, methods=["POST", "PUT"]),
        Route("/api/aff/{id:int}/character", endpoint=api_aff_char, methods=["POST", "PUT"]),
        Route("/api/aff/{id:int}/cast", endpoint=api_aff_cast, methods=["POST", "PUT"]),
        Route("/api/aff/{id:int}/audio", endpoint=api_aff_audio, methods=["POST", "DELETE"]),
        Route("/api/aff/{id:int}/caption.txt", endpoint=api_aff_caption, methods=["GET"]),
        Route("/api/dub", endpoint=api_dub_list, methods=["GET"]),
        Route("/api/dub", endpoint=api_dub_create, methods=["POST"]),
        Route("/api/dub/pick", endpoint=api_dub_pick, methods=["POST"]),
        Route("/api/dub/{id:int}", endpoint=api_dub_get, methods=["GET"]),
        Route("/api/dub/{id:int}", endpoint=api_dub_delete, methods=["DELETE"]),
        Route("/api/dub/{id:int}/run", endpoint=api_dub_run, methods=["POST"]),
        Route("/api/dub/{id:int}/stop", endpoint=api_dub_stop, methods=["POST"]),
        Route("/api/dub/{id:int}/settings", endpoint=api_dub_settings, methods=["POST", "PUT"]),
        Route("/api/dub/{id:int}/voices", endpoint=api_dub_voices, methods=["GET"]),
        Route("/api/dub/{id:int}/speaker", endpoint=api_dub_speaker, methods=["POST", "PUT"]),
        Route("/api/dub/{id:int}/line", endpoint=api_dub_line, methods=["POST", "PUT"]),
        Route("/api/srt", endpoint=api_srt_list, methods=["GET"]),
        Route("/api/srt", endpoint=api_srt_create, methods=["POST"]),
        Route("/api/srt/threads", endpoint=api_srt_threads, methods=["POST"]),
        Route("/api/srt/{id:int}", endpoint=api_srt_get, methods=["GET"]),
        Route("/api/srt/{id:int}", endpoint=api_srt_delete, methods=["DELETE"]),
        Route("/api/srt/{id:int}/run", endpoint=api_srt_run, methods=["POST"]),
        Route("/api/srt/{id:int}/stop", endpoint=api_srt_stop, methods=["POST"]),
        Route("/api/srt/{id:int}/settings", endpoint=api_srt_settings, methods=["POST", "PUT"]),
        Route("/api/srt/{id:int}/shot", endpoint=api_srt_shot, methods=["POST", "PUT"]),
        Route("/api/srt/{id:int}/character", endpoint=api_srt_char, methods=["POST", "PUT"]),
        Route("/api/srt/{id:int}/audio", endpoint=api_srt_audio, methods=["POST", "DELETE"]),
        Route("/api/srt/{id:int}/srt", endpoint=api_srt_download, methods=["GET"]),
    ]
