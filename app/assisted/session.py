from __future__ import annotations

import threading
import uuid
import os
import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Browser, BrowserContext, Error, Page, Playwright, sync_playwright
from app.assisted.accessibility import PageSignals


@dataclass
class BrowserSession:
    id: str
    context: BrowserContext
    page: Page
    signals: PageSignals


class BrowserSessionManager:
    """Owns review browsers and intentionally keeps completed forms open."""

    def __init__(self, *, headless: bool, timeout_ms: int, profile_dir: Path | None = None) -> None:
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.profile_dir = profile_dir
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._sessions: dict[str, BrowserSession] = {}
        self._owner_thread: int | None = None

    def open(self, url: str) -> BrowserSession:
        self._assert_safe_url(url)
        self._ensure_browser()
        assert self._browser is not None
        context = self._browser.new_context(accept_downloads=False, ignore_https_errors=False)
        context.set_default_timeout(self.timeout_ms)
        page = context.new_page()
        signals = PageSignals(requested_url=url)
        page.on("console", lambda message: signals.console_errors.append(message.text[:500]) if message.type == "error" else None)
        page.on("pageerror", lambda error: signals.page_errors.append(str(error)[:500]))
        page.on("requestfailed", lambda request: signals.request_failures.append(f"{request.url}: {request.failure}"[:800]))
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            signals.navigation_status = response.status if response else None
        except Error as exc:
            signals.page_errors.append(f"Navigation {type(exc).__name__}: {exc}"[:800])
        session = BrowserSession(uuid.uuid4().hex, context, page, signals)
        self._sessions[session.id] = session
        return session

    def get(self, session_id: str) -> BrowserSession | None:
        return self._sessions.get(session_id)

    def close(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session:
            session.context.close()

    def shutdown(self) -> None:
        for session_id in list(self._sessions):
            self.close(session_id)
        if self._browser:
            self._browser.close()
            self._browser = None
        if self._playwright:
            self._playwright.stop()
            self._playwright = None

    def _ensure_browser(self) -> None:
        current = threading.get_ident()
        if self._owner_thread is not None and self._owner_thread != current:
            raise RuntimeError("BrowserSessionManager must be used from its owning worker thread")
        self._owner_thread = current
        if self._playwright is None:
            # Uvicorn installs a selector policy on Windows. That loop cannot
            # create Playwright's Node subprocess, while a Proactor loop can.
            if sys.platform == "win32" and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            self._playwright = sync_playwright().start()
            executable = self._find_executable()
            self._browser = self._playwright.chromium.launch(
                headless=self.headless,
                args=["--disable-features=TranslateUI"],
                executable_path=str(executable) if executable else None,
            )

    @staticmethod
    def _assert_safe_url(url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            raise ValueError("Assisted filling accepts only ordinary HTTP(S) application URLs")

    @staticmethod
    def _find_executable() -> Path | None:
        configured = os.getenv("PLAYWRIGHT_EXECUTABLE_PATH")
        if configured and Path(configured).is_file():
            return Path(configured)
        local = Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright"
        installed = sorted(local.glob("chromium-*/chrome-win/chrome.exe"), reverse=True)
        candidates = installed + [
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        ]
        return next((candidate for candidate in candidates if candidate.is_file()), None)
