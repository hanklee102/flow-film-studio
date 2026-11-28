"""Playwright Meta Muse (muse.ai) Page Controller & Generation Engine."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from playwright.async_api import BrowserContext, Page

from .browser import AccountBrowser
from .config import DEFAULT_MUSE_SELECTORS, MUSE_NEW_THREAD_URL, MUSE_URL
from .events import EventHub, hub as default_hub


class MuseError(RuntimeError):
    """Base error for Muse Studio browser automation."""


class MuseAuthRequiredError(MuseError):
    """Raised when muse.ai requires manual Google/account login or human verification."""


class MuseQuotaExhaustedError(MuseError):
    """Raised when a Muse account hits rate-limit, daily credit cap, or generation quota."""


# Backward compatibility alias
FlowAuthRequiredError = MuseAuthRequiredError
FlowControllerError = MuseError


_QUOTA_PATTERNS: tuple[str, ...] = (
    "out of credits",
    "insufficient credits",
    "quota exceeded",
    "daily limit",
    "rate limit",
    "too many requests",
    "hết credit",
    "đạt giới hạn",
    "hết hạn mức",
    "try again later",
)


_AUTH_URL_PATTERNS: tuple[str, ...] = (
    "accounts.google.com",
    "/servicelogin",
    "/v3/signin",
    "/signin/v2",
    "google.com/sorry",
    "/recaptcha/",
    "challenge/recaptcha",
    "challenge/pwd",
    "challenge/totp",
    "muse.ai/login",
    "muse.ai/signin",
    "muse.ai/auth",
)

_CAPTCHA_PATTERNS: tuple[str, ...] = (
    "g-recaptcha",
    "recaptcha/api",
    "hcaptcha",
    "cf-turnstile",
    "verify you are human",
    "xác minh bạn là con người",
    "unusual traffic",
    "i'm not a robot",
)


def _find_ffmpeg_exe() -> str:
    """Locate system ffmpeg or imageio-ffmpeg."""
    found = shutil.which("ffmpeg")
    if found:
        fpath = Path(found)
        if fpath.suffix.lower() in (".bat", ".cmd") and fpath.is_file():
            try:
                txt = fpath.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'"([^"]*ffmpeg\.exe)"', txt, flags=re.IGNORECASE)
                if m and Path(m.group(1)).is_file():
                    return m.group(1)
            except OSError:
                pass
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception as exc:
        raise MuseError("Không tìm thấy FFmpeg trên hệ thống hoặc imageio-ffmpeg.") from exc


def _resolution_for_ratio(aspect_ratio: str) -> tuple[int, int]:
    ratio = (aspect_ratio or "16:9").strip()
    if ratio == "9:16":
        return (720, 1280)
    if ratio == "1:1":
        return (1024, 1024)
    return (1280, 720)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract the first valid JSON object from LLM response text."""
    if not raw_text:
        raise ValueError("Empty response text when expecting JSON")

    cleaned = raw_text.strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
        if isinstance(obj, list):
            return {"items": obj, "shots": obj}
    except json.JSONDecodeError:
        pass

    fences = re.findall(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    for block in reversed(fences):
        candidate = block.strip()
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
            if isinstance(obj, list):
                return {"items": obj, "shots": obj}
        except json.JSONDecodeError:
            continue

    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", cleaned):
        start = match.start()
        try:
            obj, _ = decoder.raw_decode(cleaned[start:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    raise ValueError(f"Could not extract valid JSON object from text: {cleaned[:240]}")


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


class MusePage:
    """Controls an interactive muse.ai session via Playwright Chromium.

    Automates prompt sending, file upload, text reply streaming, and video/image media extraction.
    Provides robust fallback to deterministic offline mock mode when requested.
    """

    def __init__(
        self,
        browser: AccountBrowser | None = None,
        page: Page | None = None,
        hub: EventHub | None = None,
        mock_mode: bool = False,
        selectors: dict[str, str] | None = None,
    ) -> None:
        self.browser = browser
        self.page = page
        self.hub = hub or default_hub
        self.mock_mode = bool(mock_mode)
        self.selectors = copy.deepcopy(DEFAULT_MUSE_SELECTORS)
        if selectors:
            self.selectors.update(selectors)

        self._op_lock = asyncio.Lock()
        self.auth_required = False
        self.last_error = ""

    async def open(self, url: str = MUSE_URL) -> Page:
        """Ensure browser page is open and navigated to muse.ai."""
        if self.mock_mode:
            return None  # type: ignore

        if self.page is None:
            if self.browser is None:
                self.browser = AccountBrowser(account_id="default")
            self.page = await self.browser.get_or_create_page()

        curr_url = self.page.url or ""
        if not curr_url or "about:blank" in curr_url or "muse.ai" not in curr_url:
            self.hub.log(f"Đang điều hướng tới {url}...", level="info")
            await self.page.goto(url, wait_until="domcontentloaded", timeout=45000)

        await self.ensure_auth()
        return self.page

    async def ensure_auth(self, page: Page | None = None) -> bool:
        """Check if current page is gated behind an authentication redirect, CAPTCHA, or quota wall."""
        target_page = page or self.page
        if self.mock_mode or target_page is None:
            return True

        current_url = (target_page.url or "").lower()
        for pat in _AUTH_URL_PATTERNS:
            if pat in current_url:
                self.auth_required = True
                msg = (
                    f"Phát hiện trang đăng nhập hoặc yêu cầu xác thực tài khoản ({target_page.url}). "
                    "Vui lòng đăng nhập tài khoản Muse.ai trực tiếp trên cửa sổ trình duyệt rồi thử lại."
                )
                self.last_error = msg
                self.hub.log(msg, level="warning", auth_required=True, url=target_page.url)
                raise MuseAuthRequiredError(msg)

        try:
            content = await target_page.content()
            low_content = content.lower()
            for cpat in _CAPTCHA_PATTERNS:
                if cpat in low_content:
                    self.auth_required = True
                    msg = "Phát hiện cổng xác minh CAPTCHA trên trình duyệt. Dừng tự động hóa để người dùng thao tác trực tiếp."
                    self.last_error = msg
                    self.hub.log(msg, level="warning", auth_required=True)
                    raise MuseAuthRequiredError(msg)
            for qpat in _QUOTA_PATTERNS:
                if qpat in low_content:
                    msg = f"Tài khoản Muse chạm giới hạn quota/credit ({qpat})."
                    self.last_error = msg
                    self.hub.log(msg, level="warning", quota_exhausted=True)
                    raise MuseQuotaExhaustedError(msg)
        except (MuseAuthRequiredError, MuseQuotaExhaustedError):
            raise
        except Exception:
            pass

        self.auth_required = False
        return True

    @staticmethod
    def build_hatch_video_prompt(
        prompt: str,
        *,
        out_filename: str,
        aspect_ratio: str = "16:9",
        duration_sec: int = 8,
        has_first_frame: bool = True,
        workspace_first_frame_path: str = "",
    ) -> str:
        """Wrap compiled shot prompt with Meta Muse Hatch direct-downloadable MP4 instructions."""
        ws_ff = str(workspace_first_frame_path or "").strip()
        if ws_ff:
            frame_clause = (
                f"MANDATORY WORKSPACE I2V START-FRAME LOCK: The exact approved start-frame ALREADY EXISTS on your local disk at `{ws_ff}`. "
                f"DO NOT generate a new still image! DO NOT search for any other `SC*.png` or old `SKILL.md`! "
                f"Pass `{ws_ff}` DIRECTLY as the `first_frame` / `start_frame` image input parameter of your video generation tool "
                f"(Image-to-Video I2V mode — STRICTLY FORBIDDEN to run text-to-video, STRICTLY FORBIDDEN to generate a replacement still image, "
                f"STRICTLY FORBIDDEN to ask options!). Frame 0 of the output MP4 MUST match `{ws_ff}` 1:1 "
                f"(identical faces, wardrobe, props, lighting, and 180-degree background axis). "
            )
        elif has_first_frame:
            frame_clause = (
                "CRITICAL FRESH-JOB ISOLATION: IGNORE all older files in `/home/hatch/workspace/`, IGNORE `media_library`, "
                "IGNORE any older `SKILL.md` or previous projects/side-chats, and DO NOT search the workspace for any other `SC*.png`! "
                "MANDATORY I2V START-FRAME LOCK: Use EXCLUSIVELY the single image (PNG/JPG) attached directly to THIS user message right now "
                "as the `first_frame` / `start_frame` input parameter of your video generation tool (Image-to-Video mode — "
                "STRICTLY FORBIDDEN to run text-to-video, STRICTLY FORBIDDEN to use any other shot's image, STRICTLY FORBIDDEN to ask options or stop to report workspace checks!). "
                "Frame 0 of the output MP4 MUST match the attached image in THIS message 1:1 (identical faces, wardrobe, props, lighting, and 180-degree background axis). "
            )
        else:
            frame_clause = ""
        return (
            f"Generate ONE {int(duration_sec)}s {aspect_ratio} 24fps cinematic video IMMEDIATELY without asking follow-up questions or presenting options. "
            f"{frame_clause}"
            f"STRICT AUDIO POLICY: If the shot is marked SILENT (`[SILENT]`), output ONLY quiet ambient room tone / environmental sound — "
            f"STRICTLY ZERO spoken words, ZERO whispering, ZERO hallucinated speech, and ZERO background music. "
            f"If the shot has Dialogue, speak ONLY the exact quoted English line cleanly with natural lip-sync and dry room tone — ZERO background music. "
            f"Save the raw unmodified MP4 to `/home/hatch/workspace/{out_filename}` and attach `{out_filename}` directly as a downloadable file attachment in your reply.\n\n"
            f"{prompt.strip()}"
        )

    @staticmethod
    def build_hatch_video_ref_prompt(
        prompt: str,
        *,
        out_filename: str,
        aspect_ratio: str = "16:9",
        duration_sec: int = 8,
        video_ref_mode: str = "blender_clean_mp4",
        guide_filename: str = "",
        scene_anchor_filename: str = "",
        char_ref_count: int = 0,
    ) -> str:
        """Wrap shot prompt for Meta Muse Hatch using a Blender camera/blocking MP4 guide + photoreal Anchor & Character PNGs."""
        mode_desc = (
            "grayscale 3D depth-map camera/blocking reference MP4"
            if video_ref_mode == "blender_depth_mp4"
            else "neutral 3D greybox camera/blocking reference MP4"
        )
        guide_ref = f"`{guide_filename}`" if guide_filename else "the attached MP4"
        anchor_ref = f"`{scene_anchor_filename}`" if scene_anchor_filename else "the attached Scene Anchor PNG"
        return (
            f"Generate ONE {int(duration_sec)}s {aspect_ratio} 24fps live-action cinematic video IMMEDIATELY without asking follow-up questions or presenting options. "
            f"CRITICAL FRESH-JOB ISOLATION: IGNORE all older files in `/home/hatch/workspace/` and use EXCLUSIVELY the files attached to THIS message. "
            f"MANDATORY HYBRID VIDEO-REF + PHOTOREAL LOCK: "
            f"(1) Use {guide_ref} ({mode_desc}) STRICTLY for camera movement trajectory, lens perspective, 180-degree spatial blocking, and parallax timing. "
            f"(2) STRICTLY FORBIDDEN to copy greybox/monochrome/3D-CG/mannequin textures, plastic shading, or untextured walls! "
            f"(3) Render 100% live-action 35mm Kodak 2383 photorealistic film matching {anchor_ref} (identical room architecture, materials, color palette, lighting) "
            f"and all {int(char_ref_count)} attached Character Reference PNG(s) (identical faces, hair, ages, wardrobe). "
            f"STRICT AUDIO POLICY: If the shot is marked SILENT (`[SILENT]`), output ONLY quiet ambient room tone — "
            f"STRICTLY ZERO spoken words, ZERO whispering, ZERO hallucinated speech, and ZERO background music. "
            f"If the shot has Dialogue, speak ONLY the exact quoted English line cleanly with natural lip-sync and dry room tone — ZERO background music. "
            f"Save the raw unmodified MP4 to `/home/hatch/workspace/{out_filename}` and attach `{out_filename}` directly as a downloadable file attachment in your reply.\n\n"
            f"{prompt.strip()}"
        )

    @staticmethod
    def build_hatch_image_prompt(
        prompt: str,
        *,
        out_filename: str,
        aspect_ratio: str = "16:9",
        ref_count: int = 0,
        has_blender_layout_ref: bool = False,
    ) -> str:
        """Wrap compiled image/storyboard prompt with Meta Muse Hatch direct-downloadable PNG instructions."""
        isolation_clause = (
            "CRITICAL FRESH-JOB ISOLATION: IGNORE all older files in `/home/hatch/workspace/`, IGNORE `media_library`, "
            "IGNORE any older `SKILL.md` or previous projects/threads, and DO NOT search or reuse any older `REF_*.png` or `SC*.png` from the workspace! "
            "Use EXCLUSIVELY the image file(s) attached directly to THIS message right now. "
        )
        if has_blender_layout_ref:
            ref_clause = (
                f"{isolation_clause}"
                f"CRITICAL ROLE SEPARATION ACROSS ALL {int(ref_count)} ATTACHED IMAGES: "
                f"The grey 3D Blender guide image (`*_clean_t0.png` / `*_depth_t0.png`) defines ONLY composition, "
                f"camera angle, focal length, character placement/heights/eyelines, and directional lighting — "
                f"NEVER copy its grey clay/mannequin/3D look! "
                f"Copy 100% of faces, skin tone, hair, ages, and wardrobe EXCLUSIVELY from the attached Character Reference PNGs, "
                f"and 100% of real-world walls, wood paneling, artwork, and Kodak 2383 color palette from the attached Location Reference PNG. "
            )
        elif ref_count > 0:
            ref_clause = (
                f"{isolation_clause}"
                f"Use EXCLUSIVELY ALL {int(ref_count)} reference image(s) attached to THIS message faithfully: strictly preserve identical faces, hair, ages, outfits, hero props, architectural set materials, Kodak 2383 lighting, and 180-degree room layout/axis. "
            )
        else:
            ref_clause = isolation_clause
        return (
            f"Generate ONE high-resolution {aspect_ratio} widescreen live-action cinematic still image directly without asking follow-up questions. "
            f"Strictly enforce exact {aspect_ratio} aspect ratio (e.g. 2048x1152 or 1920x1080; NEVER 3:2 or square). "
            f"{ref_clause}"
            f"Save the raw unmodified PNG to `/home/hatch/workspace/{out_filename}` and attach `{out_filename}` directly as a downloadable file attachment in your reply.\n\n"
            f"{prompt.strip()}"
        )

    @staticmethod
    def _prepare_upload_files(files: list[Path]) -> list[str]:
        """Convert oversized >900KB PNG start-frames to crisp 1920x1080 Q95 JPEG (~300KB) in D:\\ cache for 10x faster, zero-drop upload."""
        cache_dir = Path(r"D:\AI_Cinema_Arsenal\cache\muse_upload_tmp")
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            cache_dir = Path(tempfile.gettempdir()) / "muse_upload_tmp"
            cache_dir.mkdir(parents=True, exist_ok=True)

        out: list[str] = []
        for f in files:
            p = Path(f).resolve()
            if not p.is_file():
                continue
            if p.suffix.lower() == ".png" and p.stat().st_size > 900_000:
                try:
                    jpg_p = cache_dir / f"{p.stem}.jpg"
                    if (not jpg_p.is_file()) or (jpg_p.stat().st_mtime < p.stat().st_mtime):
                        with Image.open(p) as im:
                            rgb = im.convert("RGB")
                            if rgb.width > 1920 or rgb.height > 1080:
                                rgb.thumbnail((1920, 1080), Image.Resampling.LANCZOS)
                            rgb.save(jpg_p, format="JPEG", quality=94, optimize=True)
                    if jpg_p.is_file() and jpg_p.stat().st_size > 8192:
                        out.append(str(jpg_p))
                        continue
                except Exception:
                    pass
            out.append(str(p))
        return out

    async def _wait_for_attachments_ready(self, page: Page, file_paths: list[str], timeout_sec: float = 20.0) -> bool:
        """Strictly verify uploaded attachment preview (`blob:` img + `Remove attachment` button) inside `[data-hatch-composer-root]`."""
        expected_names = [Path(fp).name.lower() for fp in file_paths]
        deadline = asyncio.get_running_loop().time() + float(timeout_sec)
        while asyncio.get_running_loop().time() < deadline:
            try:
                state = await page.evaluate(
                    """(names) => {
                        const root = document.querySelector('[data-hatch-composer-root]') || document.querySelector('form');
                        if (!root) return {hasRoot: false, blobImgs: 0, altHits: 0, removeBtns: 0, loading: 1, sendDisabled: true};
                        const imgs = Array.from(root.querySelectorAll('img[src]'));
                        const blobImgs = imgs.filter(im => {
                            const s = im.getAttribute('src') || '';
                            const alt = (im.getAttribute('alt') || '').toLowerCase();
                            if (alt.includes('avatar') || alt.includes('profile')) return false;
                            return s.startsWith('blob:') || s.startsWith('data:image');
                        }).length;
                        const altHits = imgs.filter(im => {
                            const alt = (im.getAttribute('alt') || '').toLowerCase();
                            return names.some(n => alt.includes(n) || alt.includes(n.replace(/\\.[^.]+$/, '')));
                        }).length;
                        // Strictly match attachment-remove buttons ONLY (NEVER panel 'Close' buttons!)
                        const removeBtns = root.querySelectorAll(
                            "button[aria-label*='Remove attachment'], button[aria-label*='Xóa tệp'], button[aria-label*='Remove file']"
                        ).length;
                        const loading = root.querySelectorAll('[role="progressbar"], [aria-busy="true"], .animate-spin').length;
                        const sendBtn = root.querySelector("button[type='submit'], button[aria-label*='Gửi'], button[aria-label*='Send']");
                        const sendDisabled = sendBtn ? (sendBtn.disabled || sendBtn.getAttribute('aria-disabled') === 'true') : false;
                        return {hasRoot: true, blobImgs, altHits, removeBtns, loading, sendDisabled};
                    }""",
                    expected_names,
                )
                has_root = bool(state.get("hasRoot"))
                mounted_cnt = max(int(state.get("blobImgs", 0)), int(state.get("altHits", 0)))
                rem_cnt = int(state.get("removeBtns", 0))
                if has_root and (mounted_cnt >= len(file_paths) or rem_cnt >= len(file_paths)) and state.get("loading", 0) == 0:
                    if not state.get("sendDisabled", False):
                        await asyncio.sleep(1.5)
                        return True
            except Exception:
                pass
            await asyncio.sleep(0.5)
        return False

    async def _attach_files_on_page(self, page: Page, files: list[Path]) -> None:
        """Attach local reference/start-frame images inside hydrated `[data-hatch-composer-root]` and verify attachment mounted before sending."""
        file_paths = self._prepare_upload_files(files)
        if not file_paths:
            return

        # Wait until composer root is hydrated before touching input[type=file]
        try:
            await page.wait_for_selector("[data-hatch-composer-root]", state="visible", timeout=15000)
        except Exception:
            pass

        # 1. Try direct input[type='file'] inside composer first (non-intrusive, works in background tabs)
        try:
            inp = await page.query_selector("[data-hatch-composer-root] input[type='file']")
            if inp is None:
                inp = await page.query_selector(self.selectors.get("file_upload_input", "input[type='file']"))
            if inp is not None:
                await inp.set_input_files(file_paths)
                if await self._wait_for_attachments_ready(page, file_paths, timeout_sec=12.0):
                    return
        except Exception:
            pass

        # 2. Live Meta Muse Hatch UI fallback: click "Attach file" / "Đính kèm file" via expect_file_chooser
        attach_sel = self.selectors.get(
            "attach_button",
            "[data-hatch-composer-root] button[aria-label*='Đính kèm file'], [data-hatch-composer-root] button[aria-label*='Attach'], button[aria-label*='Attach file']",
        )
        try:
            attach_btn = await page.query_selector(attach_sel)
            if attach_btn is None:
                attach_btn = page.get_by_role("button", name=re.compile(r"Đính kèm file|Attach", re.I)).first
            async with page.expect_file_chooser(timeout=10000) as fc_info:
                await attach_btn.click()
            chooser = await fc_info.value
            await chooser.set_files(file_paths)
            ready = await self._wait_for_attachments_ready(page, file_paths, timeout_sec=20.0)
            if ready:
                return
            raise MuseError(f"ATTACHMENT_NOT_MOUNTED_IN_COMPOSER ({[Path(p).name for p in file_paths]})")
        except MuseError:
            raise
        except Exception as exc:
            msg = f"Không thể đính kèm {len(file_paths)} ảnh tham chiếu trên Muse Hatch: {exc}"
            self.hub.log(msg, level="error")
            raise MuseError(msg) from exc

    async def _locate_composer(self, page: Page):
        """Locate live Meta Muse Hatch multiline textbox (VN 'Nhắn tin' / EN 'Message' / textarea)."""
        try:
            role_box = page.get_by_role("textbox", name=re.compile(r"Nhắn tin|Message|prompt|Mô tả", re.I)).first
            if await role_box.count() > 0:
                await role_box.wait_for(state="visible", timeout=15000)
                return role_box
        except Exception:
            pass

        composer_sel = self.selectors.get(
            "composer_textarea",
            "[data-hatch-composer-root] [role='textbox'], [data-hatch-composer-root] textarea, [contenteditable='true'], #promptInput, textarea",
        )
        composer = await page.wait_for_selector(composer_sel, timeout=15000)
        if not composer:
            raise MuseError("Không tìm thấy ô nhập câu lệnh trên muse.ai")
        return composer

    async def send_on_page(self, page: Page, prompt: str, files: list[Path] | None = None) -> None:
        """Wait for hydrated composer, attach verified files, fill prompt, and submit cleanly on a Muse Hatch tab."""
        await self.ensure_auth(page)
        # CRITICAL: Always wait for composer hydration FIRST so React file-input listeners are mounted!
        composer = await self._locate_composer(page)
        await asyncio.sleep(1.0)
        if files:
            await self._attach_files_on_page(page, files)

        await composer.click()
        try:
            await composer.fill(prompt)
        except Exception:
            # Contenteditable/Locator-safe fallback: select all + keyboard.insert_text (preserves newlines cleanly)
            try:
                await page.keyboard.press("Control+A")
                await page.keyboard.press("Backspace")
                await page.keyboard.insert_text(prompt)
            except Exception:
                await composer.type(prompt, delay=1)
        await asyncio.sleep(0.8)

        # Final pre-send sanity check when files were requested: ensure attachment preview is still mounted!
        if files:
            still_mounted = await self._wait_for_attachments_ready(page, [str(f) for f in files], timeout_sec=4.0)
            if not still_mounted:
                raise MuseError("ATTACHMENT_LOST_BEFORE_SEND: ảnh đính kèm biến mất trước khi bấm Gửi")

        send_sel = self.selectors.get(
            "send_button",
            "[data-hatch-composer-root] button[aria-label*='Gửi'], [data-hatch-composer-root] button[aria-label*='Send'], [data-hatch-composer-root] button[type='submit'], #btnSend",
        )
        submitted = False
        try:
            send_btn = await page.query_selector(send_sel)
            if send_btn and await send_btn.is_visible() and await send_btn.is_enabled():
                await send_btn.click()
                submitted = True
        except Exception:
            pass
        if not submitted:
            await composer.press("Enter")
        # Allow multipart image upload triggered on Send to complete cleanly
        await asyncio.sleep(3.5 if files else 1.5)

    async def wait_hatch_media_download(
        self,
        page: Page,
        target_path: Path,
        *,
        expected_filename: str = "",
        kind: str = "video",
        timeout_sec: float = 360.0,
        initial_media_srcs: set[str] | None = None,
        exclude_filenames: set[str] | None = None,
        exclude_sha256: set[str] | None = None,
    ) -> Path:
        """Wait for Muse Hatch generation to finish and download the generated MP4/PNG/ZIP cleanly."""
        target = Path(target_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_dl = target.with_name(f".{target.stem}.dl_tmp{target.suffix}")

        ext = ".mp4" if kind == "video" else ".png"
        stem_hint = Path(expected_filename).name if expected_filename else target.name
        stem_hint_u = Path(stem_hint).stem.upper()
        seen_initial = set(initial_media_srcs or ())
        excl_names = {str(x).strip().lower() for x in (exclude_filenames or ()) if str(x).strip()}
        excl_shas = {str(x).strip().lower() for x in (exclude_sha256 or ()) if str(x).strip()}
        shot_id_in_hint_m = re.search(r"SC\d+_SH\d+", stem_hint_u)
        expected_shot_tag = shot_id_in_hint_m.group(0) if shot_id_in_hint_m else ""
        dl_sel = self.selectors.get(
            "download_button",
            "button:has-text('Tải xuống'), button:has-text('Download')",
        )
        media_sel = self.selectors.get("video_result" if kind == "video" else "image_result", "video[src], img[src]")
        stop_sel = self.selectors.get("stop_button", "button:has-text('Dừng'), button:has-text('Stop')")

        def _is_excluded_file(p: Path) -> bool:
            if not excl_shas:
                return False
            h = hashlib.sha256()
            with p.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 16), b""):
                    h.update(chunk)
            return h.hexdigest().lower() in excl_shas

        t_start = asyncio.get_running_loop().time()
        deadline = t_start + float(timeout_sec)
        saw_streaming = False
        idle_after_stream_since: float | None = None
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(3.0)
            await self.ensure_auth(page)
            now_t = asyncio.get_running_loop().time()
            elapsed = now_t - t_start

            # Skip inline fallback while assistant is actively streaming or hasn't had time to start generating
            is_streaming = False
            try:
                stop_el = await page.query_selector(stop_sel)
                is_streaming = bool(stop_el and await stop_el.is_visible())
                if is_streaming:
                    saw_streaming = True
                    idle_after_stream_since = None
            except Exception:
                is_streaming = False

            # Strategy 1: Click Hatch file attachment pill matching EXACT expected filename first!
            # Only allow generic ext match AFTER generation finished (prevents cross-tab & input-MP4 collisions).
            min_generic_sec = 45.0 if kind == "video" else 25.0
            min_dl_bytes = 32768 if kind == "video" else 2048
            try:
                pill_patterns = [re.compile(re.escape(stem_hint), re.I)]
                if (not is_streaming) and (saw_streaming or elapsed >= min_generic_sec):
                    pill_patterns.append(re.compile(rf"\{ext}\b", re.I))
                for pat in pill_patterns:
                    loc = page.get_by_role("button", name=pat)
                    cnt = await loc.count()
                    for idx_b in range(cnt - 1, -1, -1):
                        pill = loc.nth(idx_b)
                        if not await pill.is_visible():
                            continue
                        # Never click older thread history items in the left navigation sidebar!
                        try:
                            in_sidebar = await pill.evaluate(
                                "(el) => Boolean(el.closest('nav, aside, [data-sidebar], [role=\"navigation\"]'))"
                            )
                            if in_sidebar:
                                continue
                        except Exception:
                            pass
                        try:
                            ptxt = ((await pill.inner_text()) or "").strip().lower()
                        except Exception:
                            ptxt = ""
                        if excl_names and any(en in ptxt for en in excl_names):
                            continue
                        # NEVER click a workspace file pill belonging to a DIFFERENT shot (e.g. SC01_SH007.mp4 when generating SC01_SH009.mp4)!
                        if expected_shot_tag:
                            found_tags = re.findall(r"SC\d+_SH\d+", ptxt.upper())
                            if found_tags and expected_shot_tag not in found_tags:
                                continue
                        await pill.click()
                        await asyncio.sleep(1.2)
                        dl_btn = await page.wait_for_selector(dl_sel, timeout=8000)
                        if dl_btn and await dl_btn.is_visible():
                            async with page.expect_download(timeout=120000) as dl_info:
                                await dl_btn.click()
                            download = await dl_info.value
                            await download.save_as(str(tmp_dl))
                            if tmp_dl.is_file() and tmp_dl.stat().st_size > min_dl_bytes:
                                if _is_excluded_file(tmp_dl):
                                    tmp_dl.unlink(missing_ok=True)
                                    # Close preview modal cleanly if open so we keep waiting for the real generated media
                                    try:
                                        await page.keyboard.press("Escape")
                                    except Exception:
                                        pass
                                    continue
                                os.replace(str(tmp_dl), str(target))
                                return target
            except Exception:
                pass

            # Strategy 2: NEW large inline <video src> / <img src> once generation finished (never grab avatars/icons/sidebar/uploaded refs!)
            if (not is_streaming) and ((saw_streaming and elapsed >= 25.0) or elapsed >= 45.0):
                try:
                    elements = await page.query_selector_all(media_sel)
                    for el in reversed(elements):
                        # Never grab images/videos from navigation sidebars or feed/gallery drawers!
                        try:
                            in_sidebar = await el.evaluate(
                                "(n) => Boolean(n.closest('nav, aside, [data-sidebar], [role=\"navigation\"]'))"
                            )
                            if in_sidebar:
                                continue
                        except Exception:
                            pass
                        src = await el.get_attribute("src")
                        if not src or src in seen_initial or src.startswith("data:image/svg"):
                            continue
                        if kind == "video":
                            vdims = await el.evaluate(
                                "(v) => ({w: v.videoWidth || 0, h: v.videoHeight || 0, dur: v.duration || 0})"
                            )
                            vw, vh = int(vdims.get("w", 0)), int(vdims.get("h", 0))
                            # Skip Hatch square 480x480 loading/thinking animation <video> elements!
                            if vw < 640 or vh < 360 or (vw == vh):
                                continue
                        else:
                            dims = await el.evaluate(
                                "(im) => ({w: im.naturalWidth || 0, h: im.naturalHeight || 0})"
                            )
                            if int(dims.get("w", 0)) < 512 or int(dims.get("h", 0)) < 256:
                                continue
                        b64 = await page.evaluate(
                            """async (url) => {
                                const resp = await fetch(url);
                                if (!resp.ok) return '';
                                const buf = await resp.arrayBuffer();
                                if (buf.byteLength < 4096) return '';
                                const bytes = new Uint8Array(buf);
                                let binary = '';
                                const chunk = 0x8000;
                                for (let i = 0; i < bytes.length; i += chunk) {
                                    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
                                }
                                return btoa(binary);
                            }""",
                            src,
                        )
                        if b64:
                            raw_bytes = base64.b64decode(b64)
                            if len(raw_bytes) > 4096:
                                tmp_dl.write_bytes(raw_bytes)
                                if _is_excluded_file(tmp_dl):
                                    tmp_dl.unlink(missing_ok=True)
                                    seen_initial.add(src)
                                    continue
                                os.replace(str(tmp_dl), str(target))
                                return target
                except Exception:
                    pass

            # Fast-fail Dead-Turn Detector (center conversation column ONLY — excludes <script>/<style>/sidebars!):
            # Immediately catches Hatch refusal/missing-attachment/quota replies in ~15s instead of waiting 165-300s.
            if (not is_streaming) and elapsed >= 18.0:
                if idle_after_stream_since is None:
                    idle_after_stream_since = now_t
                idle_dur = now_t - idle_after_stream_since
                if idle_dur >= 15.0:
                    main_txt = ""
                    try:
                        raw_main = await page.evaluate(
                            """() => {
                                const parts = [];
                                const vw = window.innerWidth || 1280;
                                const xMin = vw * 0.20;
                                const xMax = vw * 0.68;
                                const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                                let n;
                                while ((n = walker.nextNode())) {
                                    const p = n.parentElement;
                                    if (!p || p.closest('script, style, noscript, nav, aside, [data-sidebar], [role="navigation"]')) continue;
                                    const r = p.getBoundingClientRect();
                                    if (r.width === 0 || r.height === 0) continue;
                                    if (r.left < xMin || r.left > xMax) continue;
                                    const t = (n.nodeValue || '').trim();
                                    if (t) parts.push(t);
                                }
                                return parts.join(' ').slice(-1200);
                            }"""
                        )
                        main_txt = re.sub(r"\s+", " ", str(raw_main or "")).strip()
                    except Exception:
                        main_txt = ""
                    low_m = main_txt.lower()
                    for qpat in _QUOTA_PATTERNS + ("limit reached", "daily video limit", "monthly limit"):
                        if qpat in low_m:
                            raise MuseQuotaExhaustedError(f"HATCH_QUOTA_OR_LIMIT:{qpat} | {main_txt[-180:]}")
                    _refusal_pats = (
                        "no start-frame",
                        "no png attached",
                        "no image attached",
                        "please re-attach",
                        "re-attach the locked",
                        "was not generated",
                        "zero files landed",
                        "no video was created",
                        "failed to generate",
                    )
                    if any(rp in low_m for rp in _refusal_pats):
                        raise MuseError(f"HATCH_REFUSED_OR_MISSING_UPLOAD ({stem_hint}): {main_txt[-220:]}")
                    if saw_streaming and idle_dur >= 165.0:
                        raise MuseError(
                            f"HATCH_ENDED_WITHOUT_MEDIA ({stem_hint}, idle {int(idle_dur)}s): {main_txt[-220:]}"
                        )

        raise MuseError(f"Hết thời gian chờ tải {kind} ({stem_hint}) sau {int(timeout_sec)}s trên muse.ai")

    async def generate_media_on_fresh_thread(
        self,
        *,
        media_kind: str,
        prompt: str,
        out_path: Path | str,
        aspect_ratio: str = "16:9",
        first_frame: Path | None = None,
        ref_images: list[Path] | None = None,
        video_ref: Path | None = None,
        scene_anchor_image: Path | None = None,
        video_ref_mode: str = "i2v_first_frame",
        duration_sec: int = 8,
        timeout_sec: float = 360.0,
        workspace_first_frame_path: str = "",
        extra_exclude_sha256: set[str] | None = None,
    ) -> Path:
        """Open a dedicated fresh `https://muse.ai/thread/new` tab on this account's browser, generate & download, then close tab."""
        target = Path(out_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        is_video = str(media_kind).lower() == "video"
        vref_mode = str(video_ref_mode or "i2v_first_frame").strip().lower()
        use_blender_video_ref = (
            is_video
            and vref_mode in ("blender_clean_mp4", "blender_depth_mp4")
            and video_ref is not None
            and Path(video_ref).is_file()
        )

        if self.mock_mode:
            if is_video:
                mock_ff = (
                    Path(scene_anchor_image)
                    if (use_blender_video_ref and scene_anchor_image and Path(scene_anchor_image).is_file())
                    else first_frame
                )
                await asyncio.to_thread(
                    self._render_mock_video,
                    prompt,
                    target,
                    aspect_ratio,
                    mock_ff,
                    list(ref_images or []),
                    max(2, int(duration_sec or 8)),
                )
            else:
                await asyncio.to_thread(
                    self._render_mock_image,
                    prompt,
                    target,
                    aspect_ratio,
                    list(ref_images or []),
                )
            return target

        if self.browser is None:
            self.browser = AccountBrowser(account_id="default")
        tab = await self.browser.new_page()
        try:
            await tab.goto(MUSE_NEW_THREAD_URL, wait_until="domcontentloaded", timeout=45000)
            await self.ensure_auth(tab)

            ws_ff = str(workspace_first_frame_path or "").strip() if (is_video and not use_blender_video_ref) else ""
            uploads: list[Path] = []
            if use_blender_video_ref and video_ref is not None:
                # PA 1 Blender Video-Ref triple attachment: [Guide MP4, Scene Anchor PNG, *Character Ref PNGs]
                uploads.append(Path(video_ref))
                if scene_anchor_image and Path(scene_anchor_image).is_file():
                    uploads.append(Path(scene_anchor_image))
                if ref_images:
                    for rf in ref_images:
                        rp = Path(rf)
                        if rp.is_file() and rp not in uploads:
                            uploads.append(rp)
            elif is_video and ws_ff:
                # Zero-upload mode: start-frame already pre-seeded in `/home/hatch/workspace/...`!
                uploads = []
            elif is_video and first_frame and Path(first_frame).is_file():
                # Step 2C Mode A rule: ONLY attach the approved t=0 Start-Frame (avoid duplicate face/prop conflicts)
                uploads.append(Path(first_frame))
            elif ref_images:
                uploads.extend([Path(f) for f in ref_images if Path(f).is_file()])

            if use_blender_video_ref and video_ref is not None:
                char_cnt = sum(
                    1
                    for u in uploads
                    if u != Path(video_ref) and (scene_anchor_image is None or u != Path(scene_anchor_image))
                )
                wrapped_prompt = self.build_hatch_video_ref_prompt(
                    prompt,
                    out_filename=target.name,
                    aspect_ratio=aspect_ratio,
                    duration_sec=duration_sec,
                    video_ref_mode=vref_mode,
                    guide_filename=Path(video_ref).name,
                    scene_anchor_filename=Path(scene_anchor_image).name if scene_anchor_image else "",
                    char_ref_count=char_cnt,
                )
            elif is_video:
                wrapped_prompt = self.build_hatch_video_prompt(
                    prompt,
                    out_filename=target.name,
                    aspect_ratio=aspect_ratio,
                    duration_sec=duration_sec,
                    has_first_frame=bool(uploads) or bool(ws_ff),
                    workspace_first_frame_path=ws_ff,
                )
            else:
                has_bl_still = any(
                    ("_clean_t" in u.name.lower() or "_depth_t" in u.name.lower() or "blender" in u.name.lower())
                    for u in uploads
                )
                wrapped_prompt = self.build_hatch_image_prompt(
                    prompt,
                    out_filename=target.name,
                    aspect_ratio=aspect_ratio,
                    ref_count=len(uploads),
                    has_blender_layout_ref=has_bl_still,
                )
            initial_srcs: set[str] = set()
            try:
                raw_srcs = await tab.evaluate(
                    "() => Array.from(document.querySelectorAll('img[src], video[src]')).map(e => e.getAttribute('src') || '').filter(Boolean)"
                )
                initial_srcs = set(raw_srcs or [])
            except Exception:
                initial_srcs = set()

            await self.send_on_page(tab, wrapped_prompt, files=uploads)
            excl_names: set[str] = set()
            excl_shas: set[str] = {str(s).strip().lower() for s in (extra_exclude_sha256 or ()) if str(s).strip()}
            for up in uploads:
                if up.is_file() and up.name.lower() != target.name.lower():
                    excl_names.add(up.name.lower())
                    excl_names.add(up.stem.lower())
                    h_in = hashlib.sha256()
                    with up.open("rb") as fh_in:
                        for ch_in in iter(lambda: fh_in.read(1 << 16), b""):
                            h_in.update(ch_in)
                    excl_shas.add(h_in.hexdigest().lower())
            return await self.wait_hatch_media_download(
                tab,
                target,
                expected_filename=target.name,
                kind="video" if is_video else "image",
                timeout_sec=timeout_sec,
                initial_media_srcs=initial_srcs,
                exclude_filenames=excl_names,
                exclude_sha256=excl_shas,
            )
        finally:
            try:
                await tab.close()
            except Exception:
                pass

    async def send(self, prompt: str, files: list[Path] | None = None) -> None:
        """Fill prompt in muse.ai composer, attach files if any, and submit."""
        if self.mock_mode:
            self.hub.log(f"[Mock Muse] Gửi prompt ({len(prompt)} ký tự)...", level="info")
            return

        page = await self.open()

        # Upload reference files if provided
        if files:
            file_paths = [str(Path(f).resolve()) for f in files if Path(f).is_file()]
            if file_paths:
                file_input = self.selectors.get("file_upload_input", "input[type='file']")
                try:
                    await page.set_input_files(file_input, file_paths)
                    await asyncio.sleep(1.0)
                except Exception as exc:
                    self.hub.log(f"Cảnh báo khi đính kèm file: {exc}", level="warning")

        # Locate composer textarea
        composer_sel = self.selectors.get(
            "composer_textarea",
            "[data-hatch-composer-root] textarea, #promptInput, textarea",
        )
        composer = await page.wait_for_selector(composer_sel, timeout=15000)
        if not composer:
            raise MuseError("Không tìm thấy ô nhập câu lệnh trên muse.ai")

        await composer.fill(prompt)
        await asyncio.sleep(0.3)

        # Click send or press Enter
        send_sel = self.selectors.get(
            "send_button",
            "[data-hatch-composer-root] button[type='submit'], button:has-text('Send'), #btnSend",
        )
        try:
            send_btn = await page.query_selector(send_sel)
            if send_btn and await send_btn.is_enabled():
                await send_btn.click()
            else:
                await composer.press("Enter")
        except Exception:
            await composer.press("Enter")

    async def wait_text_reply(self, timeout_sec: float = 60.0) -> str:
        """Wait for assistant streaming response to finish and return text."""
        if self.mock_mode:
            return ""

        page = await self.open()
        reply_sel = self.selectors.get(
            "text_reply",
            "[data-message-author='assistant'], .assistant-reply, [data-reply], message-content",
        )

        last_text = ""
        stable_count = 0
        deadline = asyncio.get_running_loop().time() + float(timeout_sec)

        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(1.5)
            nodes = await page.query_selector_all(reply_sel)
            if not nodes:
                continue

            latest_node = nodes[-1]
            text = (await latest_node.inner_text()).strip()

            if text and text == last_text:
                stable_count += 1
            else:
                stable_count = 0
                last_text = text

            if last_text and stable_count >= 2:
                return last_text

        if last_text:
            return last_text
        raise MuseError(f"Hết thời gian chờ phản hồi ({int(timeout_sec)}s) từ muse.ai")

    async def ask(self, prompt: str, timeout_sec: float = 60.0) -> str:
        """Send prompt and await text response."""
        if self.mock_mode:
            return f"[Mock Response for: {prompt[:80]}]"
        async with self._op_lock:
            await self.send(prompt)
            return await self.wait_text_reply(timeout_sec=timeout_sec)

    async def ask_json(
        self,
        prompt: str,
        schema_hint: str = "",
        timeout_sec: float = 60.0,
    ) -> dict[str, Any]:
        """Send prompt and parse structured JSON result."""
        if self.mock_mode:
            return self._generate_json_mock(prompt, schema_hint)

        full_prompt = (
            f"{prompt}\n\n"
            f"{f'Schema hint: {schema_hint}' if schema_hint else ''}\n"
            "QUAN TRỌNG: Chỉ trả về DUY NHẤT 1 khối ```json ... ``` hợp lệ, không giải thích thêm."
        ).strip()

        async with self._op_lock:
            await self.send(full_prompt)
            raw_reply = await self.wait_text_reply(timeout_sec=timeout_sec)
            return extract_json_object(raw_reply)

    # ------------------------------------------------------------------
    # Deterministic Mock Generation
    # ------------------------------------------------------------------

    def _generate_json_mock(self, prompt: str, schema_hint: str = "") -> dict[str, Any]:
        """Produce rich, dramaturgy-compliant Vietnamese JSON deterministically for offline tests."""
        combined = f"{schema_hint}\n{prompt}".lower()

        # 1. Travel Bible & Scenes Breakdown
        if "destination" in combined or "travel bible" in combined or "hành trình" in combined or "travel" in combined:
            m_dest = re.search(r"destination:\s*([^\n\r]+)", prompt, re.IGNORECASE)
            if m_dest:
                raw_dest = m_dest.group(1).strip()
                for kw in ("travel bible", "bible", "scenes", "--"):
                    if kw in raw_dest.lower():
                        idx = raw_dest.lower().find(kw)
                        raw_dest = raw_dest[:idx].strip()
                destination = raw_dest or "Sapa, Lào Cai"
            else:
                destination = "Sapa, Lào Cai"
            return {
                "title": f"Hành Trình Khám Phá {destination}",
                "destination": destination,
                "country": "Việt Nam",
                "coordinates": {"lat": 22.3364, "lon": 103.8438},
                "hook": f"Đỉnh đèo mù sương và những thửa ruộng bậc thang kỳ vĩ tại {destination}.",
                "season": "Mùa lúa chín vàng",
                "chapters": [
                    {"num": 1, "title": "Bình minh trên đỉnh đèo", "timestamp": "00:00"},
                    {"num": 2, "title": "Bản làng rực rỡ sắc màu", "timestamp": "01:15"},
                    {"num": 3, "title": "Hoàng hôn buông thung lũng", "timestamp": "02:30"},
                ],
                "scenes": [
                    {"num": 1, "type": "drone", "framing": "aerial wide", "action": "Toàn cảnh thung lũng mờ sương", "duration_sec": 4.0},
                    {"num": 2, "type": "culture", "framing": "medium", "action": "Người dân dệt thổ cẩm bên hiên nhà", "duration_sec": 4.0},
                    {"num": 3, "type": "nature", "framing": "close-up", "action": "Giọt sương sớm đọng trên bông lúa chín", "duration_sec": 4.0},
                ],
                "youtube_package": {
                    "titles": [
                        f"{destination} 4K: Vẻ Đẹp Kỳ Vĩ Vùng Cao Bạn Nhất Định Phải Đến",
                        f"Hành Trình 3 Ngày Khám Phá Trọn Vẹn {destination}",
                        f"Bí Mật Những Bản Làng Cổ Kính Giữa Lòng {destination}",
                    ],
                    "tags": ["du lịch", "vietnam travel", "4k documentary", destination],
                },
            }

        # 2. Specialty Studios (War, Farm, Affiliate)
        if "chiến sử" in combined or "war" in combined:
            return {
                "title": "Trận Đánh Lịch Sử",
                "genre": "war",
                "acts": [
                    {"act_num": 1, "title": "Chuẩn bị chiến dịch", "summary": "Kéo pháo vào trận địa"},
                    {"act_num": 2, "title": "Tiến công mở màn", "summary": "Bão lửa điểm cao"},
                    {"act_num": 3, "title": "Khúc khải hoàn", "summary": "Toàn thắng vang dội"},
                ],
            }
        if "nông trại" in combined or "farm" in combined:
            return {
                "title": "Mùa Gặt Đồng Quê",
                "genre": "farm",
                "acts": [
                    {"act_num": 1, "title": "Sớm tinh sương", "summary": "Bình minh trên cánh đồng"},
                    {"act_num": 2, "title": "Vào vụ thu hoạch", "summary": "Tiếng cười rộn rã gặt lúa"},
                ],
            }
        if "affiliate" in combined or "bán hàng" in combined or "shopee" in combined:
            return {
                "title": "Review Sản Phẩm Xu Hướng",
                "genre": "affiliate",
                "hooks": ["Món đồ công nghệ khiến ai cũng bất ngờ!", "Đừng mua nếu chưa biết điều này!"],
                "cta": "Link ưu đãi chính hãng ở phần mô tả!",
            }

        # 3. Multi-Episode Series Bible
        if "series bible" in combined or "episodes" in combined:
            return {
                "title": "Hồi Ức Điện Ảnh",
                "logline": "Bí mật chiếc đồng hồ ngọc bích",
                "central_question": "Ai là người giữ chiếc chìa khóa cuối cùng?",
                "genre": "Chính kịch điện ảnh",
                "bgm_mood": "tense",
                "accent": "Nam",
                "characters": [
                    {"id": "minh", "name": "Minh", "gender": "male", "age": 28, "role": "Nam chính"},
                    {"id": "linh", "name": "Linh", "gender": "female", "age": 25, "role": "Nữ chính"},
                ],
                "episodes": [
                    {"episode_num": 1, "title": "Cuộc Gặp Gỡ", "synopsis": "Minh tìm thấy manh mối đầu tiên.", "hook": "Tiếng bước chân ngoài cửa sổ."},
                    {"episode_num": 2, "title": "Sự Thật Phơi Bày", "synopsis": "Linh hé lộ sự thật năm xưa.", "hook": "Bức mật thư bốc cháy."},
                ],
            }

        # 4. Standard Film Bible / Storyboard
        return {
            "title": "Khoảnh Khắc Định Mệnh",
            "logline": "Cuộc đối mặt dưới hoàng hôn",
            "bgm_mood": "warm",
            "accent": "Nam",
            "scenes": [
                {
                    "scene_num": 1,
                    "title": "Cảnh 1: Tiệm Trà Chiều",
                    "shots": [
                        {"shot_num": 1, "framing": "wide", "camera": "gentle pan", "action": "Hai nhân vật đối diện nhau", "lines": [{"speaker": "Minh", "text": "Chào em"}]},
                        {"shot_num": 2, "framing": "medium close-up", "camera": "locked-off static", "action": "Linh mỉm cười", "lines": [{"speaker": "Linh", "text": "Anh đến lâu chưa?"}]},
                    ],
                }
            ],
            "shots": [
                {"shot_num": 1, "framing": "wide", "camera": "gentle pan", "action": "Toàn cảnh quán trà", "lines": [{"speaker": "Minh", "text": "Chào em"}]},
                {"shot_num": 2, "framing": "close-up", "camera": "locked-off static", "action": "Nụ cười dịu dàng", "lines": [{"speaker": "Linh", "text": "Em vừa tới"}]},
            ],
        }

    # ------------------------------------------------------------------
    # Image & Video Media Generation
    # ------------------------------------------------------------------

    async def generate_image(
        self,
        prompt: str,
        out_path: Path | str,
        aspect_ratio: str = "16:9",
        ref_images: list[Path] | None = None,
    ) -> Path:
        """Generate a still reference image or opening shot frame."""
        target = Path(out_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)

        if self.mock_mode:
            await asyncio.to_thread(self._render_mock_image, prompt, target, aspect_ratio, ref_images)
            return target

        async with self._op_lock:
            await self.send(f"/imagine {prompt} --ar {aspect_ratio}", files=ref_images)
            img_bytes = await self.wait_media(timeout_sec=120.0, kind="image")
            target.write_bytes(img_bytes)
            return target

    async def generate_video(
        self,
        prompt: str,
        out_path: Path | str,
        aspect_ratio: str = "16:9",
        first_frame: Path | None = None,
        ref_images: list[Path] | None = None,
        duration_sec: int = 8,
        structured_prompt: Any | None = None,
    ) -> Path:
        """Generate a video clip using structured 5-section speaker-isolated prompts when provided."""
        target = Path(out_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)

        effective_prompt = prompt
        effective_refs = list(ref_images or [])
        if structured_prompt is not None:
            effective_prompt = str(getattr(structured_prompt, "full_prompt", None) or prompt)
            iso_refs = list(getattr(structured_prompt, "attached_reference_paths", None) or [])
            if iso_refs:
                effective_refs = [Path(rp) for rp in iso_refs]

        if self.mock_mode:
            await asyncio.to_thread(
                self._render_mock_video,
                effective_prompt,
                target,
                aspect_ratio,
                first_frame,
                effective_refs,
                max(2, int(duration_sec or 8)),
            )
            return target

        uploads: list[Path] = []
        if first_frame and Path(first_frame).is_file():
            uploads.append(Path(first_frame))
        if effective_refs:
            uploads.extend([Path(f) for f in effective_refs if Path(f).is_file() and f not in uploads])

        async with self._op_lock:
            await self.send(f"/video {effective_prompt} --duration {duration_sec} --ar {aspect_ratio}", files=uploads)
            vid_bytes = await self.wait_media(timeout_sec=240.0, kind="video")
            target.write_bytes(vid_bytes)
            return target

    # Compatibility alias for existing studio pipelines
    generate_clip = generate_video

    def _render_mock_image(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str,
        ref_images: list[Path] | None,
    ) -> Path:
        w, h = _resolution_for_ratio(aspect_ratio)
        digest = hashlib.sha256(prompt.encode("utf-8")).digest()
        accent_shift = digest[0] % 28

        y_idx = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        x_idx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
        radial = np.clip(1.0 - 0.45 * (x_idx**2 + (y_idx - 0.42) ** 2), 0.25, 1.0)

        r = np.clip((6 + 14 * y_idx + accent_shift * 0.35) * radial, 4, 48).astype(np.uint8)
        g = np.clip((18 + 38 * y_idx + accent_shift * 0.6) * radial, 12, 96).astype(np.uint8)
        b = np.clip((14 + 30 * y_idx + accent_shift * 0.45) * radial, 10, 82).astype(np.uint8)
        rgb = np.stack([r, g, b], axis=-1)

        img = Image.fromarray(rgb, mode="RGB")
        draw = ImageDraw.Draw(img, "RGBA")

        # Subtle rule-of-thirds grid
        draw.line([(w // 3, 0), (w // 3, h)], fill=(20, 184, 166, 38), width=1)
        draw.line([(2 * w // 3, 0), (2 * w // 3, h)], fill=(20, 184, 166, 38), width=1)
        draw.line([(0, h // 3), (w, h // 3)], fill=(20, 184, 166, 38), width=1)
        draw.line([(0, 2 * h // 3), (w, 2 * h // 3)], fill=(20, 184, 166, 38), width=1)

        # Silhouette blocking
        lx, ly = int(w * 0.32), int(h * 0.45)
        hr = max(22, min(w, h) // 16)
        draw.ellipse([lx - hr, ly - hr, lx + hr, ly + hr], fill=(16, 185, 129, 76), outline=(52, 211, 153, 185), width=2)
        draw.rounded_rectangle([lx - int(hr * 1.5), ly + hr + 4, lx + int(hr * 1.5), ly + int(hr * 3.4)], radius=18, fill=(16, 185, 129, 58), outline=(52, 211, 153, 140), width=2)

        rx, ry = int(w * 0.68), int(h * 0.46)
        draw.ellipse([rx - hr, ry - hr, rx + hr, ry + hr], fill=(245, 158, 11, 68), outline=(251, 191, 36, 185), width=2)
        draw.rounded_rectangle([rx - int(hr * 1.45), ry + hr + 4, rx + int(hr * 1.45), ry + int(hr * 3.35)], radius=18, fill=(245, 158, 11, 52), outline=(251, 191, 36, 140), width=2)

        # Header badge & prompt slate
        font_badge = _load_font(max(16, h // 38), bold=True)
        font_body = _load_font(max(14, h // 46), bold=False)

        badge_text = f"MUSE STUDIO  •  {aspect_ratio}  •  {out_path.stem[:28]}"
        draw.rounded_rectangle([24, 20, min(w - 24, 520), 58], radius=8, fill=(5, 14, 11, 215), outline=(16, 185, 129, 200), width=2)
        draw.text((38, 28), badge_text, fill=(110, 231, 183, 255), font=font_badge)

        slate_top = int(h * 0.76)
        draw.rectangle([0, slate_top, w, h], fill=(5, 14, 11, 218))
        draw.line([(0, slate_top), (w, slate_top)], fill=(16, 185, 129, 190), width=2)

        wrapped = textwrap.wrap(prompt.strip(), width=max(38, w // 15))[:3]
        ty = slate_top + 16
        for line in wrapped:
            draw.text((28, ty), line, fill=(240, 253, 244, 245), font=font_body)
            ty += max(20, h // 32)

        draw.rectangle([2, 2, w - 3, h - 3], outline=(20, 184, 166, 120), width=2)
        img.save(out_path, format="PNG")
        return out_path

    def _render_mock_video(
        self,
        prompt: str,
        out_path: Path,
        aspect_ratio: str,
        first_frame: Path | None,
        ref_images: list[Path] | None,
        duration_sec: int,
    ) -> Path:
        ffmpeg_exe = _find_ffmpeg_exe()
        w, h = _resolution_for_ratio(aspect_ratio)

        with tempfile.TemporaryDirectory(prefix="muse_mock_clip_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            frame_png = tmp_root / "frame.png"
            audio_wav = tmp_root / "speech.wav"

            if first_frame and Path(first_frame).is_file():
                with Image.open(first_frame) as src_img:
                    resized = src_img.convert("RGB").resize((w, h))
                    resized.save(frame_png, format="PNG")
            else:
                self._render_mock_image(prompt, frame_png, aspect_ratio, ref_images)

            # Synthesize speech cadence WAV
            sr = 44100
            total_samples = int(sr * duration_sec)
            t = np.linspace(0.0, float(duration_sec), total_samples, endpoint=False, dtype=np.float32)
            digest = hashlib.md5(prompt.encode("utf-8")).digest()
            f0 = 160.0 + (digest[0] % 75)

            rng = np.random.default_rng(int.from_bytes(digest[:4], "little"))
            room = rng.normal(0.0, 0.003, size=total_samples).astype(np.float32)

            syllable_env = np.clip(np.sin(2.0 * math.pi * 4.2 * t) * 0.65 + 0.35, 0.0, 1.0)
            phrase_gate = ((t >= 0.3) & (t <= max(0.8, duration_sec - 0.4))).astype(np.float32)
            voice = (0.6 * np.sin(2.0 * math.pi * f0 * t) + 0.3 * np.sin(4.0 * math.pi * f0 * t)).astype(np.float32)
            signal = room + 0.15 * syllable_env * phrase_gate * voice

            fade_len = min(int(0.05 * sr), total_samples // 4)
            if fade_len > 0:
                fade = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
                signal[:fade_len] *= fade
                signal[-fade_len:] *= fade[::-1]

            stereo = np.stack([signal, signal], axis=-1)
            pcm16 = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)

            with wave.open(str(audio_wav), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm16.tobytes())

            cmd = [
                ffmpeg_exe,
                "-y",
                "-loop",
                "1",
                "-framerate",
                "24",
                "-i",
                str(frame_png),
                "-i",
                str(audio_wav),
                "-t",
                str(duration_sec),
                "-r",
                "24",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "stillimage",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
                raise MuseError(f"FFmpeg lỗi khi dựng clip ({proc.returncode}): {proc.stderr[-500:]}")

        return out_path

    async def wait_media(self, timeout_sec: float = 120.0, kind: str = "video") -> bytes:
        """Poll page for generated media item and return downloaded binary content."""
        if self.mock_mode or self.page is None:
            return b""

        page = self.page
        selector = self.selectors.get("video_result" if kind == "video" else "image_result", "video[src], img[src]")
        deadline = asyncio.get_running_loop().time() + float(timeout_sec)

        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(2.0)
            element = await page.query_selector(selector)
            if element:
                src = await element.get_attribute("src")
                if src:
                    # Fetch binary data from page context (supports blob: and authenticated URLs)
                    fetch_script = f"""async () => {{
                        const resp = await fetch({json.dumps(src)});
                        if (!resp.ok) return '';
                        const buf = await resp.arrayBuffer();
                        const bytes = new Uint8Array(buf);
                        let binary = '';
                        const chunk = 0x8000;
                        for (let i = 0; i < bytes.length; i += chunk) {{
                            binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
                        }}
                        return btoa(binary);
                    }}"""
                    try:
                        b64 = await page.evaluate(fetch_script)
                        if b64:
                            return base64.b64decode(b64)
                    except Exception:
                        pass

        raise MuseError(f"Hết thời gian chờ {kind} hoàn tất trên muse.ai")

    async def status(self) -> dict[str, Any]:
        """Return live health and authentication status of this Muse session."""
        browser_running = self.browser.is_running if self.browser else False
        return {
            "mock_mode": self.mock_mode,
            "browser_running": browser_running,
            "auth_required": self.auth_required,
            "last_error": self.last_error,
            "url": self.page.url if self.page else "",
            "muse_url": MUSE_URL,
        }

    async def close(self) -> None:
        """Close page and underlying browser if owned."""
        if self.page is not None:
            try:
                await self.page.close()
            except Exception:
                pass
            self.page = None

        if self.browser is not None:
            await self.browser.close()
            self.browser = None

    async def __aenter__(self) -> MusePage:
        await self.open()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()
