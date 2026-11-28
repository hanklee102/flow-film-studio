"""Playwright Chromium Persistent Context Browser Controller for Multi-Account Muse Studio."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
from typing import Any

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

from .config import DATA_DIR, PROFILES_DIR


def patch_chrome_preferences(profile_dir: Path | str) -> None:
    """Mark Chromium/Chrome Preferences as cleanly exited to suppress crash-restore bubbles."""
    prof = Path(profile_dir).resolve()
    default_dir = prof / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_file = default_dir / "Preferences"

    prefs: dict[str, Any] = {}
    if prefs_file.is_file():
        try:
            prefs = json.loads(prefs_file.read_text(encoding="utf-8"))
            if not isinstance(prefs, dict):
                prefs = {}
        except Exception:
            prefs = {}

    profile_sec = prefs.get("profile")
    if not isinstance(profile_sec, dict):
        profile_sec = {}
    profile_sec["exit_type"] = "Normal"
    profile_sec["exited_cleanly"] = True
    prefs["profile"] = profile_sec
    prefs["exited_cleanly"] = True

    try:
        prefs_file.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def find_system_browser() -> dict[str, Any]:
    """Find installed Chrome or Edge executable or channel on Windows / POSIX."""
    if os.name == "nt":
        roots = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        candidates = [
            (r"Google\Chrome\Application\chrome.exe", "chrome"),
            (r"Microsoft\Edge\Application\msedge.exe", "msedge"),
        ]
        for root in roots:
            if not root:
                continue
            for rel, chan in candidates:
                exe_path = Path(root) / rel
                if exe_path.is_file():
                    return {"executable_path": str(exe_path), "channel": chan}

    for binary, chan in [("google-chrome", "chrome"), ("chromium", "chromium"), ("msedge", "msedge")]:
        found = shutil.which(binary)
        if found:
            return {"executable_path": found, "channel": chan}

    return {"executable_path": None, "channel": None}


class AccountBrowser:
    """Manages an isolated Playwright persistent browser context for an account.

    Each account owns its user-data profile in `data/profiles/<account_id>`.
    Supports visible, headless, and offscreen (`--window-position=-32000,-32000`) modes,
    proxy routing, and auto-clearing restore prompts.
    """

    def __init__(
        self,
        account_id: int | str = "default",
        profile_dir: Path | str | None = None,
        proxy: dict[str, Any] | None = None,
        headless: bool = False,
        offscreen: bool = False,
        extra_args: list[str] | None = None,
    ) -> None:
        self.account_id = str(account_id).strip() or "default"
        if profile_dir is not None:
            self.profile_dir = Path(profile_dir).resolve()
        else:
            self.profile_dir = (PROFILES_DIR / self.account_id).resolve()
        self.profile_dir.mkdir(parents=True, exist_ok=True)

        self.proxy = dict(proxy) if isinstance(proxy, dict) else None
        self.headless = bool(headless)
        self.offscreen = bool(offscreen)
        self.extra_args = list(extra_args) if extra_args else []

        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._lock = asyncio.Lock()

    @property
    def is_running(self) -> bool:
        return self._context is not None

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise RuntimeError("AccountBrowser is not started. Call start() first.")
        return self._context

    async def start(self) -> BrowserContext:
        """Launch Playwright persistent context with account profile and options."""
        async with self._lock:
            if self._context is not None:
                return self._context

            patch_chrome_preferences(self.profile_dir)

            args = [
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-features=Translate",
                "--disable-default-apps",
            ]
            if self.offscreen and not self.headless:
                args.append("--window-position=-32000,-32000")
            args.extend(self.extra_args)

            proxy_settings: dict[str, str] | None = None
            if self.proxy:
                host = self.proxy.get("host")
                port = self.proxy.get("port")
                proto = str(self.proxy.get("protocol") or "http").lower()
                if host and port:
                    proxy_settings = {
                        "server": f"{proto}://{host}:{port}",
                    }
                    if self.proxy.get("username"):
                        proxy_settings["username"] = str(self.proxy["username"])
                    if self.proxy.get("password"):
                        proxy_settings["password"] = str(self.proxy["password"])

            sys_browser = find_system_browser()
            self._playwright = await async_playwright().start()

            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(self.profile_dir),
                "headless": self.headless,
                "args": args,
                "ignore_https_errors": True,
                "accept_downloads": True,
                "viewport": {"width": 1280, "height": 800},
            }
            if proxy_settings:
                launch_kwargs["proxy"] = proxy_settings

            # Try system channel if present, otherwise default to bundled Chromium
            context: BrowserContext | None = None
            if sys_browser.get("channel"):
                try:
                    context = await self._playwright.chromium.launch_persistent_context(
                        channel=sys_browser["channel"],
                        **launch_kwargs,
                    )
                except Exception:
                    context = None

            if context is None:
                context = await self._playwright.chromium.launch_persistent_context(
                    **launch_kwargs,
                )

            # Auto-restore cookies if cookies.json is present in profile directory
            cookie_file = self.profile_dir / "cookies.json"
            if cookie_file.is_file():
                try:
                    loaded_cookies = json.loads(cookie_file.read_text(encoding="utf-8"))
                    if isinstance(loaded_cookies, list) and loaded_cookies:
                        await context.add_cookies(loaded_cookies)
                except Exception:
                    pass

            self._context = context
            return self._context

    async def get_or_create_page(self) -> Page:
        """Return the first active page or create a new page in this context."""
        ctx = await self.start()
        pages = ctx.pages
        if pages:
            return pages[0]
        return await ctx.new_page()

    async def new_page(self) -> Page:
        """Create and return a new page in this context."""
        ctx = await self.start()
        return await ctx.new_page()

    async def close(self) -> None:
        """Cleanly close persistent browser context and Playwright instance."""
        async with self._lock:
            ctx = self._context
            pw = self._playwright
            self._context = None
            self._playwright = None

            if ctx is not None:
                try:
                    await ctx.close()
                except Exception:
                    pass

            if pw is not None:
                try:
                    await pw.stop()
                except Exception:
                    pass

    async def __aenter__(self) -> AccountBrowser:
        await self.start()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()
