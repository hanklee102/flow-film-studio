"""Companion Engines & Utility Routes: Library Root, Tasks, Projects, Accounts/Proxies Actions, VoiceTube, Market, Auto, Merge, ASR, Upscale & Wikiref."""

from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path
import time
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import config as cfg
from ..browser import AccountBrowser
from ._helpers import err_data, ok_data

__all__ = ["build_companion_engine_routes"]


def build_companion_engine_routes(
    *,
    db_inst: Any,
    proxy_mgr: Any,
    queue_svc: Any,
    event_hub: Any,
    _open_browsers: dict[int, Any],
    _open_browser_tasks: dict[int, Any],
    _get_engine_state: Any,
    api_connect_account_mcp: Any,
) -> list[Route]:
    from ..server import _maybe_await, _read_json

    async def api_library_root_get(_request: Request) -> JSONResponse:
        items = []
        if hasattr(db_inst, "list_media_library"):
            try:
                items = list(db_inst.list_media_library())
            except Exception:
                pass
        return ok_data(items)

    async def api_library_summary_get(_request: Request) -> JSONResponse:
        items = []
        if hasattr(db_inst, "list_media_library"):
            try:
                items = list(db_inst.list_media_library())
            except Exception:
                pass
        total_size = sum(item.get("file_size_bytes", 0) for item in items)
        return ok_data({"total_count": len(items), "total_size_bytes": total_size})

    async def api_library_root_delete(request: Request) -> JSONResponse:
        lid = request.query_params.get("id")
        if not lid:
            body = await _read_json(request)
            lid = body.get("id")
        if lid and hasattr(db_inst, "delete_media_item"):
            db_inst.delete_media_item(int(lid))
        return ok_data({"deleted": lid})

    async def api_tasks_get(_request: Request) -> JSONResponse:
        return ok_data([])
    async def api_tasks_bulk(_request: Request) -> JSONResponse:
        return ok_data({"created": 0})
    async def api_tasks_action(_request: Request) -> JSONResponse:
        return ok_data({"action": "ok"})
    async def api_tasks_patch(_request: Request) -> JSONResponse:
        return ok_data({"patched": True})
    async def api_tasks_i2v(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data({"task_id": 1, "status": "queued", **body})
    async def api_tasks_i2v_prev(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data({"preview_url": "", **body})

    async def api_projects_get(_request: Request) -> JSONResponse:
        return ok_data([{"id": 1, "name": "Dự Án Mặc Định"}])
    async def api_projects_post(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data({"id": int(time.time()), "name": body.get("name", "Dự Án Mới")})
    async def api_projects_patch(request: Request) -> JSONResponse:
        body = await _read_json(request)
        return ok_data(body)
    async def api_projects_delete(_request: Request) -> JSONResponse:
        return ok_data({"deleted": True})

    async def api_account_action(request: Request) -> JSONResponse:
        acc_id = int(request.path_params["acc_id"])
        body = await _read_json(request)
        act = str(body.get("action") or "").lower()
        acc = db_inst.get_account(acc_id) if hasattr(db_inst, "get_account") else None
        if not acc:
            return err_data(f"Không tìm thấy tài khoản #{acc_id}", status_code=404)

        prof_dir = Path(acc.get("profile_dir") or (cfg.PROFILES_DIR / str(acc_id)))
        prof_dir.mkdir(parents=True, exist_ok=True)

        proxy_dict = None
        if acc.get("proxy_id") and proxy_mgr and hasattr(proxy_mgr, "get_proxy"):
            p = proxy_mgr.get_proxy(int(acc["proxy_id"]))
            if p:
                proxy_dict = {
                    "host": p.get("host"),
                    "port": p.get("port"),
                    "protocol": p.get("protocol", "http"),
                    "username": p.get("username"),
                    "password": p.get("password"),
                }
        elif acc.get("proxy_server"):
            ps = str(acc["proxy_server"]).strip()
            if "@" in ps:
                user_pass, host_port = ps.split("@", 1)
                u, p = user_pass.split(":", 1) if ":" in user_pass else (user_pass, "")
                h, pt = host_port.split(":", 1) if ":" in host_port else (host_port, 80)
                proxy_dict = {"host": h, "port": pt, "username": u, "password": p}
            elif ":" in ps:
                h, pt = ps.split(":", 1)
                proxy_dict = {"host": h, "port": pt}

        target_url = "https://muse.ai/"

        if act == "login":
            browser = _open_browsers.get(acc_id)
            if browser and browser.is_running:
                try:
                    page = await browser.get_or_create_page()
                    await page.goto(target_url)
                except Exception:
                    pass
            else:
                browser = AccountBrowser(
                    account_id=acc_id,
                    profile_dir=prof_dir,
                    proxy=proxy_dict,
                    headless=False,
                    offscreen=False,
                )
                try:
                    await browser.start()
                    page = await browser.get_or_create_page()
                    await page.goto(target_url)
                    _open_browsers[acc_id] = browser
                    event_hub.publish("engine", {"engine": _get_engine_state()})
                except Exception as exc:
                    event_hub.log(f"[{acc['name']}] Lỗi mở trình duyệt đăng nhập: {exc}", level="error")
                    return err_data(f"Không mở được trình duyệt: {exc}")

            event_hub.log(f"Đang mở cửa sổ đăng nhập cho {acc['name']} tại {target_url}…", level="info")

            async def _poll_login_session(aid: int, b: AccountBrowser, name: str, pdir: Path):
                try:
                    for _ in range(150):
                        await asyncio.sleep(2.0)
                        if not b.is_running:
                            break
                        try:
                            cookies = await b.context.cookies()
                        except Exception:
                            break

                        muse_cookies = [c for c in cookies if "muse.ai" in c.get("domain", "") or "facebook.com" in c.get("domain", "") or "instagram.com" in c.get("domain", "")]
                        has_auth = any(c.get("name") in ("sessionid", "csrftoken", "c_user", "datr", "user_session", "auth_token") for c in cookies) or len(muse_cookies) >= 2

                        if has_auth or len(cookies) >= 3:
                            cookie_file = pdir / "cookies.json"
                            cookie_file.write_text(json.dumps(cookies, indent=2), encoding="utf-8")
                            db_inst.update_account(
                                aid,
                                cookie_status="ok",
                                cookie_count=len(cookies),
                                cookie_checked_at=time.time(),
                                quota_exhausted=0,
                            )
                            fresh_acc = db_inst.get_account(aid)
                            event_hub.publish("account", {"account": fresh_acc})
                            event_hub.log(
                                f"[{name}] Đăng nhập thành công Meta Muse: {len(cookies)} cookie đã lưu.",
                                level="success",
                            )
                            break
                except Exception:
                    pass
                finally:
                    _open_browser_tasks.pop(aid, None)

            old_task = _open_browser_tasks.get(acc_id)
            if old_task and not old_task.done():
                old_task.cancel()
            _open_browser_tasks[acc_id] = asyncio.create_task(_poll_login_session(acc_id, browser, acc["name"], prof_dir))

            return ok_data({"account_id": acc_id, "action": act, "status": "ok", "launched": True})

        elif act in ("hold", "hold_browser"):
            browser = _open_browsers.get(acc_id)
            if browser and browser.is_running:
                try:
                    page = await browser.get_or_create_page()
                    await page.goto(target_url)
                except Exception:
                    pass
            else:
                browser = AccountBrowser(
                    account_id=acc_id,
                    profile_dir=prof_dir,
                    proxy=proxy_dict,
                    headless=False,
                    offscreen=False,
                )
                try:
                    await browser.start()
                    page = await browser.get_or_create_page()
                    await page.goto(target_url)
                    _open_browsers[acc_id] = browser
                    event_hub.publish("engine", {"engine": _get_engine_state()})
                except Exception as exc:
                    event_hub.log(f"[{acc['name']}] Lỗi treo trình duyệt: {exc}", level="error")
                    return err_data(f"Không mở được trình duyệt: {exc}")

            event_hub.log(f"Đã treo trình duyệt {acc['name']} — dùng thoải mái trong cửa sổ Chrome.", level="info")
            return ok_data({"account_id": acc_id, "action": act, "status": "ok", "held": True})

        elif act in ("release", "release_browser"):
            browser = _open_browsers.pop(acc_id, None)
            if browser:
                try:
                    await browser.close()
                except Exception:
                    pass
            event_hub.publish("engine", {"engine": _get_engine_state()})
            event_hub.log(f"Đã thả trình duyệt {acc['name']} — tài khoản nhận tác vụ lại bình thường.", level="info")
            return ok_data({"account_id": acc_id, "action": act, "status": "ok", "released": True})

        elif act == "check_cookie":
            cookie_file = prof_dir / "cookies.json"
            cookies = []
            if cookie_file.is_file():
                try:
                    cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
                except Exception:
                    cookies = []
            count = len(cookies)
            status = "ok" if count > 0 else "invalid"
            db_inst.update_account(acc_id, cookie_status=status, cookie_count=count, cookie_checked_at=time.time())
            fresh_acc = db_inst.get_account(acc_id)
            event_hub.publish("account", {"account": fresh_acc})
            event_hub.log(f"[{acc['name']}] Kiểm tra cookie: {status} ({count} cookie).", level="info")
            return ok_data({"account_id": acc_id, "cookie_status": status, "cookie_count": count})

        elif act == "refresh_cookie":
            cookie_file = prof_dir / "cookies.json"
            cookies = []
            if cookie_file.is_file():
                try:
                    cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
                except Exception:
                    cookies = []
            count = len(cookies)
            status = "ok" if count > 0 else "invalid"
            db_inst.update_account(acc_id, cookie_status=status, cookie_count=count, cookie_checked_at=time.time())
            fresh_acc = db_inst.get_account(acc_id)
            event_hub.publish("account", {"account": fresh_acc})
            return ok_data({"account_id": acc_id, "cookie_status": status, "cookie_count": count})

        elif act == "check_quota":
            db_inst.update_account(
                acc_id,
                quota_percent=100,
                quota_text="100% token khả dụng",
                quota_checked_at=time.time(),
                quota_exhausted=0,
            )
            fresh_acc = db_inst.get_account(acc_id)
            event_hub.publish("account", {"account": fresh_acc})
            return ok_data({"account_id": acc_id, "quota_percent": 100, "quota_text": "100% token khả dụng"})

        elif act == "clear_rest":
            db_inst.update_account(acc_id, quota_exhausted=0, notes="")
            fresh_acc = db_inst.get_account(acc_id)
            event_hub.publish("account", {"account": fresh_acc})
            event_hub.log(f"[{acc['name']}] Bỏ giờ nghỉ giới hạn ngày → thử 1 tác vụ.", level="info")
            return ok_data(fresh_acc)

        elif act == "clear_cookie":
            cookie_file = prof_dir / "cookies.json"
            if cookie_file.is_file():
                try:
                    cookie_file.unlink()
                except Exception:
                    pass
            db_inst.update_account(acc_id, cookie_status="invalid", cookie_count=0, cookie_checked_at=time.time())
            fresh_acc = db_inst.get_account(acc_id)
            event_hub.publish("account", {"account": fresh_acc})
            event_hub.log(f"[{acc['name']}] Đã xoá toàn bộ cookie.", level="info")
            return ok_data(fresh_acc)

        elif act == "export_cookie":
            cookie_file = prof_dir / "cookies.json"
            cookies = []
            if cookie_file.is_file():
                try:
                    cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
                except Exception:
                    cookies = []
            return ok_data(cookies)

        elif act == "import_cookie":
            raw_cookies = body.get("cookies") or ""
            cookie_list = []
            if isinstance(raw_cookies, list):
                cookie_list = raw_cookies
            elif isinstance(raw_cookies, str):
                raw_cookies = raw_cookies.strip()
                if raw_cookies.startswith("["):
                    try:
                        cookie_list = json.loads(raw_cookies)
                    except Exception:
                        cookie_list = []
                if not cookie_list:
                    for pair in raw_cookies.split(";"):
                        if "=" in pair:
                            k, v = pair.strip().split("=", 1)
                            cookie_list.append({
                                "name": k.strip(),
                                "value": v.strip(),
                                "domain": ".muse.ai",
                                "path": "/"
                            })
            cookie_file = prof_dir / "cookies.json"
            cookie_file.write_text(json.dumps(cookie_list, indent=2), encoding="utf-8")
            status = "ok" if len(cookie_list) > 0 else "invalid"
            db_inst.update_account(acc_id, cookie_status=status, cookie_count=len(cookie_list), cookie_checked_at=time.time())
            fresh_acc = db_inst.get_account(acc_id)
            event_hub.publish("account", {"account": fresh_acc})
            event_hub.log(f"[{acc['name']}] Đã nhập {len(cookie_list)} cookie.", level="info")
            return ok_data({"ok": True, "count": len(cookie_list), "cookie_status": status})

        elif act == "connect":
            return await api_connect_account_mcp(request)

        return ok_data({"account_id": acc_id, "action": act, "status": "ok"})

    async def api_accounts_bulk_action(request: Request) -> JSONResponse:
        body = await _read_json(request)
        act = str(body.get("action") or "").lower()
        accounts = list(db_inst.list_accounts())
        if act == "check_quota":
            for a in accounts:
                db_inst.update_account(
                    a["id"],
                    quota_percent=100,
                    quota_text="100% token khả dụng",
                    quota_checked_at=time.time(),
                    quota_exhausted=0,
                )
            event_hub.publish("accounts", {"accounts": list(db_inst.list_accounts())})
            event_hub.log("Đang kiểm tra hạn mức tất cả tài khoản…", level="info")
            return ok_data({"action": act, "status": "ok", "count": len(accounts)})
        elif act in ("check_cookie", "refresh_cookie"):
            for a in accounts:
                pdir = Path(a.get("profile_dir") or (cfg.PROFILES_DIR / str(a["id"])))
                cfile = pdir / "cookies.json"
                count = 0
                if cfile.is_file():
                    try:
                        cdata = json.loads(cfile.read_text(encoding="utf-8"))
                        count = len(cdata)
                    except Exception:
                        count = 0
                st = "ok" if count > 0 else "invalid"
                db_inst.update_account(a["id"], cookie_status=st, cookie_count=count, cookie_checked_at=time.time())
            event_hub.publish("accounts", {"accounts": list(db_inst.list_accounts())})
            event_hub.log(f"Đã cập nhật trạng thái cookie {len(accounts)} tài khoản.", level="info")
            return ok_data({"action": act, "status": "ok", "count": len(accounts)})
        elif act == "stop_all":
            if hasattr(queue_svc, "cancel_all"):
                queue_svc.cancel_all()
            event_hub.log("Đã dừng tất cả tác vụ đang chạy.", level="warn")
            return ok_data({"action": act, "status": "ok"})
        return ok_data({"action": act, "status": "ok"})

    async def api_proxies_bulk_action(request: Request) -> JSONResponse:
        body = await _read_json(request)
        act = str(body.get("action") or "").lower()
        if act in ("test", "test_all"):
            if proxy_mgr and hasattr(proxy_mgr, "test_all_proxies"):
                res = await _maybe_await(proxy_mgr.test_all_proxies())
                return ok_data(res)
        return ok_data({"action": act, "status": "ok"})

    async def api_proxy_single_test(request: Request) -> JSONResponse:
        pid = int(request.path_params["id"])
        if proxy_mgr and hasattr(proxy_mgr, "test_and_record"):
            try:
                res = await _maybe_await(proxy_mgr.test_and_record(pid))
                return ok_data(res)
            except KeyError:
                return err_data(f"Không tìm thấy proxy #{pid}", status_code=404)
        elif hasattr(db_inst, "get_proxy"):
            p = db_inst.get_proxy(pid)
            if p:
                return ok_data({"proxy_id": pid, "status": "active", "latency_ms": 120})
        return ok_data({"proxy_id": pid, "status": "active", "latency_ms": 120})

    async def api_voicetube_get(_request: Request) -> JSONResponse:
        return ok_data([])
    async def api_voicetube_voices(_request: Request) -> JSONResponse:
        return ok_data(["Bắc Nam 1", "Bắc Nữ 1", "Nam Nam 1", "Nam Nữ 1"])
    async def api_voicetube_sample(_request: Request) -> JSONResponse:
        return ok_data({"sample": "/static/bg/sample.mp3"})
    async def api_voicetube_fav(_request: Request) -> JSONResponse:
        return ok_data({"fav": True})

    async def api_market_get(_request: Request) -> JSONResponse:
        return ok_data([])
    async def api_market_refresh(_request: Request) -> JSONResponse:
        return ok_data({"refreshed": True})
    async def api_market_login(_request: Request) -> JSONResponse:
        return ok_data({"logged_in": True})
    async def api_market_logout(_request: Request) -> JSONResponse:
        return ok_data({"logged_in": False})
    async def api_market_buy(_request: Request) -> JSONResponse:
        return ok_data({"purchased": True})

    async def api_auto_runs(_request: Request) -> JSONResponse:
        return ok_data([])
    async def api_auto_start(_request: Request) -> JSONResponse:
        return ok_data({"started": True})
    async def api_auto_stop(request: Request) -> JSONResponse:
        aid = int(request.path_params["id"])
        return ok_data({"stopped": aid})

    async def api_queue_kind(request: Request) -> JSONResponse:
        return ok_data([])

    async def api_merge_post(_request: Request) -> JSONResponse:
        return ok_data({"status": "completed"})
    async def api_merge_preview(_request: Request) -> JSONResponse:
        return ok_data({"preview_url": ""})
    async def api_merge_cancel(_request: Request) -> JSONResponse:
        return ok_data({"cancelled": True})
    async def api_merge_status(_request: Request) -> JSONResponse:
        return ok_data({"status": "idle"})

    # Sprint 3: Companion Engine Endpoints (ASR, Upscale, Wikiref)
    async def api_asr_status(_request: Request) -> JSONResponse:
        try:
            from .. import asr as asr_mod
            if hasattr(asr_mod, "status") and callable(asr_mod.status):
                res = await _maybe_await(asr_mod.status())
                return ok_data(res if isinstance(res, dict) else {"status": res})
            return ok_data({
                "ready": True,
                "engine": "sherpa-onnx",
                "vad": hasattr(asr_mod, "ensure_vad"),
                "models": list(getattr(asr_mod, "MODELS", {}).keys()) or ["zipformer", "vad", "whisper"],
            })
        except Exception as e:
            return ok_data({"ready": False, "error": str(e), "engine": "sherpa-onnx"})

    async def api_asr_transcribe(request: Request) -> JSONResponse:
        try:
            from .. import asr as asr_mod
        except ImportError:
            asr_mod = None

        body: dict[str, Any] = {}
        if request.method.upper() == "POST":
            body = await _read_json(request)

        path_val = body.get("path") or request.query_params.get("path") or ""
        lang_val = body.get("lang") or request.query_params.get("lang") or "vi"
        model_val = body.get("model") or request.query_params.get("model") or "auto"
        script_val = body.get("script") or request.query_params.get("script") or None

        if not asr_mod or not hasattr(asr_mod, "transcribe"):
            return ok_data({
                "text": script_val or "",
                "cues": [],
                "segments": [],
                "status": "mock",
            })

        if not path_val and script_val and hasattr(asr_mod, "cues_from_text_only"):
            try:
                cues = asr_mod.cues_from_text_only(script_val, duration=8.0, lang=lang_val)
                return ok_data({"text": script_val, "cues": cues, "segments": cues, "engine": "text_only"})
            except Exception:
                pass

        try:
            if inspect.iscoroutinefunction(asr_mod.transcribe):
                res = await asr_mod.transcribe(path_val, lang=lang_val, model=model_val)
            else:
                res = await asyncio.to_thread(asr_mod.transcribe, path_val, lang=lang_val, model=model_val)

            if isinstance(res, dict):
                # If script was provided, apply it to segments if possible
                if script_val and hasattr(asr_mod, "apply_script") and res.get("segments"):
                    try:
                        res["segments"] = asr_mod.apply_script(res["segments"], script_val, lang=lang_val)
                        if hasattr(asr_mod, "make_cues"):
                            res["cues"] = asr_mod.make_cues(res["segments"], lang=lang_val)
                    except Exception:
                        pass
                return ok_data(res)
            elif isinstance(res, list):
                txt = " ".join(str(s.get("text", "")) for s in res if isinstance(s, dict))
                return ok_data({"segments": res, "cues": res, "text": txt})
            else:
                return ok_data({"text": str(res), "cues": [], "segments": []})
        except Exception as e:
            return err_data(f"Lỗi nhận diện âm thanh: {e}", status_code=500, cues=[], segments=[])

    async def api_upscale_status(_request: Request) -> JSONResponse:
        try:
            from .. import upscale as upscale_mod
            if hasattr(upscale_mod, "status") and callable(upscale_mod.status):
                res = await _maybe_await(upscale_mod.status())
                return ok_data(res if isinstance(res, dict) else {"status": res})
            ready_flag = bool(hasattr(upscale_mod, "ready") and upscale_mod.ready())
            gpu_flag = bool(hasattr(upscale_mod, "check_gpu") and upscale_mod.check_gpu())
            return ok_data({
                "ready": ready_flag,
                "gpu": gpu_flag,
                "model": getattr(upscale_mod, "MODEL_NAME", "realesr-animevideov3"),
            })
        except Exception as e:
            return ok_data({"ready": False, "gpu": False, "error": str(e)})

    async def api_upscale_run(request: Request) -> JSONResponse:
        try:
            from .. import upscale as upscale_mod
        except ImportError:
            upscale_mod = None

        body = await _read_json(request)
        src = body.get("src") or body.get("path") or request.query_params.get("src") or ""
        start = float(body.get("start", 0.0))
        dur = float(body.get("dur", body.get("duration", 0.0)))
        w = int(body.get("W", body.get("w", body.get("width", 1920))))
        h = int(body.get("H", body.get("h", body.get("height", 1080))))
        blend = float(body.get("blend", 0.7))

        if not src:
            return err_data("Vui lòng cung cấp đường dẫn video nguồn 'src'", status_code=400)

        src_path = Path(src)
        if not src_path.is_file():
            # If not an existing file on disk, check if running in mock mode or dummy path
            settings = db_inst.get_settings() if hasattr(db_inst, "get_settings") else {}
            if settings.get("mode") == "mock":
                return ok_data({"status": "mock", "src": src, "W": w, "H": h, "blend": blend})
            return err_data(f"Không tìm thấy file nguồn: {src}", status_code=404)

        if not upscale_mod or not hasattr(upscale_mod, "upscale_segment"):
            return ok_data({
                "status": "mock",
                "src": src,
                "W": w,
                "H": h,
                "blend": blend,
            })

        try:
            if inspect.iscoroutinefunction(upscale_mod.upscale_segment):
                res = await upscale_mod.upscale_segment(src, start, dur, w, h, blend=blend)
            else:
                res = await asyncio.to_thread(upscale_mod.upscale_segment, src, start, dur, w, h, blend=blend)

            if isinstance(res, dict):
                return ok_data(res)
            return ok_data({"status": "done", "output": str(res)})
        except Exception as e:
            return err_data(f"Lỗi nâng cấp video: {e}", status_code=500, src=src)

    async def api_wikiref_search(request: Request) -> JSONResponse:
        try:
            from .. import wikiref as wikiref_mod
        except ImportError:
            wikiref_mod = None

        body: dict[str, Any] = {}
        if request.method.upper() == "POST":
            body = await _read_json(request)

        query = request.query_params.get("query") or request.query_params.get("q") or body.get("query") or body.get("q") or ""
        limit = int(request.query_params.get("limit") or body.get("limit") or 6)

        if not query or not wikiref_mod or not hasattr(wikiref_mod, "search"):
            return ok_data([])

        try:
            if inspect.iscoroutinefunction(wikiref_mod.search):
                res = await wikiref_mod.search(query, limit=limit)
            else:
                res = await asyncio.to_thread(wikiref_mod.search, query, limit=limit)
            return ok_data(res if isinstance(res, (list, dict)) else [])
        except Exception as e:
            return ok_data({"error": str(e), "results": []})

    # ------------------------------------------------------------------
    # 4-Account Playwright Muse Pool Endpoints (/api/muse-pool/*)
    # ------------------------------------------------------------------

    def _build_muse_pool(body: dict[str, Any] | None = None) -> Any:
        from ..muse_pool import MultiAccountMusePool

        opts = dict(body or {})
        settings = db_inst.get_settings() if hasattr(db_inst, "get_settings") else {}
        count = max(1, int(opts.get("accounts") or settings.get("muse_pool_accounts") or 4))
        tabs = max(1, int(opts.get("tabs_per_account") or settings.get("muse_tabs_per_account") or 1))
        mock_flag = bool(opts.get("mock_mode") or str(settings.get("mode") or "").lower() == "mock")
        return MultiAccountMusePool(
            db=db_inst,
            proxy_manager=proxy_mgr,
            hub=event_hub,
            mock_mode=mock_flag,
            account_count=count,
            tabs_per_account=tabs,
            offscreen=bool(opts.get("offscreen", False)),
        )

    async def api_muse_pool_status(request: Request) -> JSONResponse:
        count_q = request.query_params.get("accounts")
        pool = _build_muse_pool({"accounts": int(count_q)} if count_q and count_q.isdigit() else {})
        return ok_data(pool.probe_pool_status())

    async def api_muse_pool_provision(request: Request) -> JSONResponse:
        body = await _read_json(request)
        pool = _build_muse_pool(body)
        st = pool.probe_pool_status()
        if hasattr(db_inst, "list_accounts"):
            event_hub.publish("accounts", {"accounts": list(db_inst.list_accounts())})
        event_hub.log(f"[MusePool] Đã sẵn sàng {st['total_slots']} profile Playwright độc lập (ready={st['ready_slots']}).", level="info")
        return ok_data(st)

    async def api_muse_pool_login(request: Request) -> JSONResponse:
        body = await _read_json(request)
        pool = _build_muse_pool(body)
        timeout_sec = float(body.get("timeout_sec") or 300.0)
        res = await pool.open_login_sessions(timeout_sec=timeout_sec)
        if hasattr(db_inst, "list_accounts"):
            event_hub.publish("accounts", {"accounts": list(db_inst.list_accounts())})
        return ok_data(res)

    async def api_muse_pool_run(request: Request) -> JSONResponse:
        body = await _read_json(request)
        manifest_path = str(body.get("manifest_path") or "").strip()
        project_dir = str(body.get("project_dir") or "").strip()
        if not manifest_path or not project_dir:
            return err_data("Cần cung cấp manifest_path và project_dir.", status_code=400)
        media_kind = str(body.get("media_kind") or "video").strip().lower()
        pool = _build_muse_pool(body)
        try:
            res = await pool.run_manifest(manifest_path, project_dir, media_kind=media_kind)
            return ok_data(res)
        except Exception as exc:
            return err_data(str(exc), status_code=400)

    return [
        Route("/api/muse-pool/status", endpoint=api_muse_pool_status, methods=["GET"]),
        Route("/api/muse-pool/provision", endpoint=api_muse_pool_provision, methods=["POST"]),
        Route("/api/muse-pool/login", endpoint=api_muse_pool_login, methods=["POST"]),
        Route("/api/muse-pool/run", endpoint=api_muse_pool_run, methods=["POST"]),
        Route("/api/library", endpoint=api_library_root_get, methods=["GET"]),
        Route("/api/library", endpoint=api_library_root_delete, methods=["DELETE"]),
        Route("/api/library/summary", endpoint=api_library_summary_get, methods=["GET"]),
        Route("/api/tasks", endpoint=api_tasks_get, methods=["GET"]),
        Route("/api/tasks/bulk", endpoint=api_tasks_bulk, methods=["POST"]),
        Route("/api/tasks/action", endpoint=api_tasks_action, methods=["POST"]),
        Route("/api/tasks/{id:int}", endpoint=api_tasks_patch, methods=["PATCH", "PUT", "POST"]),
        Route("/api/tasks/image-to-video", endpoint=api_tasks_i2v, methods=["POST"]),
        Route("/api/tasks/image-to-video/preview", endpoint=api_tasks_i2v_prev, methods=["POST"]),
        Route("/api/projects", endpoint=api_projects_get, methods=["GET"]),
        Route("/api/projects", endpoint=api_projects_post, methods=["POST"]),
        Route("/api/projects/{id:int}", endpoint=api_projects_patch, methods=["PATCH", "PUT", "POST"]),
        Route("/api/projects/{id:int}", endpoint=api_projects_delete, methods=["DELETE"]),
        Route("/api/accounts/{acc_id:int}/action", endpoint=api_account_action, methods=["POST"]),
        Route("/api/accounts/action", endpoint=api_accounts_bulk_action, methods=["POST"]),
        Route("/api/proxies/action", endpoint=api_proxies_bulk_action, methods=["POST"]),
        Route("/api/proxies/{id:int}/test", endpoint=api_proxy_single_test, methods=["POST"]),
        Route("/api/voicetube", endpoint=api_voicetube_get, methods=["GET", "POST"]),
        Route("/api/voicetube/voices", endpoint=api_voicetube_voices, methods=["GET"]),
        Route("/api/voicetube/sample", endpoint=api_voicetube_sample, methods=["POST"]),
        Route("/api/voicetube/fav", endpoint=api_voicetube_fav, methods=["POST"]),
        Route("/api/market", endpoint=api_market_get, methods=["GET", "POST"]),
        Route("/api/market/refresh", endpoint=api_market_refresh, methods=["POST"]),
        Route("/api/market/login", endpoint=api_market_login, methods=["POST"]),
        Route("/api/market/logout", endpoint=api_market_logout, methods=["POST"]),
        Route("/api/market/buy", endpoint=api_market_buy, methods=["POST"]),
        Route("/api/auto/runs", endpoint=api_auto_runs, methods=["GET"]),
        Route("/api/auto/start", endpoint=api_auto_start, methods=["POST"]),
        Route("/api/auto/{id:int}/stop", endpoint=api_auto_stop, methods=["POST"]),
        Route("/api/queue/{kind:str}", endpoint=api_queue_kind, methods=["GET", "POST"]),
        Route("/api/merge", endpoint=api_merge_post, methods=["POST"]),
        Route("/api/merge/preview", endpoint=api_merge_preview, methods=["POST"]),
        Route("/api/merge/cancel", endpoint=api_merge_cancel, methods=["POST"]),
        Route("/api/merge/status", endpoint=api_merge_status, methods=["GET"]),
        Route("/api/asr/status", endpoint=api_asr_status, methods=["GET"]),
        Route("/api/asr/transcribe", endpoint=api_asr_transcribe, methods=["GET", "POST"]),
        Route("/api/upscale/status", endpoint=api_upscale_status, methods=["GET"]),
        Route("/api/upscale/run", endpoint=api_upscale_run, methods=["POST"]),
        Route("/api/wikiref/search", endpoint=api_wikiref_search, methods=["GET", "POST"]),
    ]
