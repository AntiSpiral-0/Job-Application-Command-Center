from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
import re
from urllib.parse import urlsplit

from playwright.sync_api import Frame, Page


class AccessStatus(StrEnum):
    FORM_READY = "FORM_READY"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    CAPTCHA_OR_BOT_CHALLENGE = "CAPTCHA_OR_BOT_CHALLENGE"
    UNSUPPORTED_EMBEDDED_FORM = "UNSUPPORTED_EMBEDDED_FORM"
    EXPIRED_POSTING = "EXPIRED_POSTING"
    NETWORK_FAILURE = "NETWORK_FAILURE"
    SAFE_TIMEOUT = "SAFE_TIMEOUT"
    DEMO_URL = "DEMO_URL"


@dataclass
class PageSignals:
    requested_url: str
    final_url: str = ""
    title: str = ""
    navigation_status: int | None = None
    frame_urls: list[str] = field(default_factory=list)
    main_controls: int = 0
    embedded_controls: int = 0
    apply_actions: int = 0
    body_text: str = ""
    request_failures: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    screenshot_path: str | None = None
    bot_challenge_visible: bool = False
    status: str = AccessStatus.SAFE_TIMEOUT
    reason: str = "No usable application controls appeared before the safe timeout."

    def dict(self) -> dict[str, object]:
        result = asdict(self)
        result["body_text"] = self.body_text[:2000]
        return result


def is_demo_job(url: str, source: str | None = None) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return bool(
        (source or "").lower() == "sample"
        or host in {"example.com", "www.example.com", "localhost", "127.0.0.1", "::1"}
        or host.endswith(".example.com")
        or host.endswith(".test")
    )


def classify(signals: PageSignals) -> PageSignals:
    text = " ".join((signals.title, signals.body_text)).lower()
    failures = " ".join(signals.request_failures).lower()
    if is_demo_job(signals.requested_url):
        signals.status, signals.reason = AccessStatus.DEMO_URL, "Fictional/demo URLs are never actionable."
    elif signals.navigation_status is None and (signals.request_failures or any("navigation" in error.lower() for error in signals.page_errors)):
        signals.status, signals.reason = AccessStatus.NETWORK_FAILURE, "Navigation failed; see recorded request failures."
    elif signals.bot_challenge_visible or any(token in text for token in ("checking your browser", "verify you are human", "complete the captcha")):
        signals.status, signals.reason = AccessStatus.CAPTCHA_OR_BOT_CHALLENGE, "A CAPTCHA or bot challenge was detected; it will not be bypassed."
    elif any(token in text for token in ("sign in", "log in", "login required")) and signals.main_controls == 0:
        signals.status, signals.reason = AccessStatus.LOGIN_REQUIRED, "Authentication is required before the application can be accessed."
    elif any(token in text for token in ("job is no longer available", "position has been filled", "posting has expired", "job not found")):
        signals.status, signals.reason = AccessStatus.EXPIRED_POSTING, "The posting appears to be expired or unavailable."
    elif signals.main_controls:
        signals.status, signals.reason = AccessStatus.FORM_READY, "Usable application controls were detected in the main document."
    elif signals.embedded_controls:
        signals.status, signals.reason = AccessStatus.UNSUPPORTED_EMBEDDED_FORM, "Application controls exist only inside an embedded frame."
    elif signals.apply_actions:
        signals.status, signals.reason = AccessStatus.ACTION_REQUIRED, "The job description loaded, but an Apply action is still required."
    elif signals.navigation_status and signals.navigation_status >= 400:
        signals.status, signals.reason = AccessStatus.NETWORK_FAILURE, f"Navigation returned HTTP {signals.navigation_status}."
    elif any(token in failures for token in ("name_not_resolved", "connection", "timed_out", "internet_disconnected")):
        signals.status, signals.reason = AccessStatus.NETWORK_FAILURE, "Required page resources failed to load."
    else:
        signals.status, signals.reason = AccessStatus.SAFE_TIMEOUT, "Navigation completed, but no usable application controls appeared before the safe timeout."
    return signals


def inspect_page(page: Page, signals: PageSignals) -> PageSignals:
    signals.final_url = page.url
    signals.title = page.title()
    signals.frame_urls = [frame.url for frame in page.frames]
    signals.body_text = page.locator("body").inner_text(timeout=3000)
    raw_controls = page.locator("input:not([type=hidden]), textarea, select").count()
    host = (urlsplit(page.url).hostname or "").lower()
    path = urlsplit(page.url).path.lower()
    body = signals.body_text.lower()
    application_evidence = bool(
        "greenhouse.io" in host
        or "ashbyhq.com" in host and path.endswith("/application")
        or path.endswith("/apply")
        or page.locator('input[type="file"]').count()
        or page.locator('form[action*="apply" i], form[action*="application" i]').count()
        or raw_controls >= 3 and any(token in body for token in ("resume", "résumé", "curriculum vitae", "cover letter"))
    )
    signals.main_controls = raw_controls if application_evidence else 0
    signals.apply_actions = page.get_by_role("button", name="Apply", exact=False).count() + page.get_by_role("link", name="Apply", exact=False).count()
    signals.embedded_controls = sum(
        frame.locator("input:not([type=hidden]), textarea, select").count()
        for frame in page.frames[1:]
    )
    signals.bot_challenge_visible = bool(
        page.locator('iframe[title*="challenge" i]:visible, iframe[src*="challenge" i]:visible').count()
        or page.get_by_text("Verify you are human", exact=False).count()
    )
    return classify(signals)


def follow_apply_action(page: Page) -> bool:
    """Follow one unambiguous, non-form Apply transition; never a submit control."""
    links = page.get_by_role("link", name="Apply", exact=False)
    hrefs: list[str] = []
    for index in range(links.count()):
        link = links.nth(index)
        if not link.is_visible() or link.evaluate("element => Boolean(element.closest('form'))"):
            continue
        href = link.get_attribute("href")
        if href and href not in hrefs:
            hrefs.append(href)
    if len(hrefs) == 1:
        parts = urlsplit(hrefs[0])
        if parts.scheme in {"http", "https"} and parts.hostname and not is_demo_job(hrefs[0]):
            page.goto(hrefs[0], wait_until="domcontentloaded")
            return True
    buttons = page.get_by_role("button", name=re.compile(r"^apply( now| for this job)?$", re.I))
    candidates = [buttons.nth(index) for index in range(buttons.count()) if buttons.nth(index).is_visible()]
    candidates = [button for button in candidates if not button.evaluate("element => Boolean(element.closest('form'))")]
    if len(candidates) == 1:
        candidates[0].click()
        page.wait_for_timeout(1000)
        return True
    return False


def supported_application_frame(page: Page) -> Frame | None:
    candidates = [
        frame for frame in page.frames[1:]
        if any(host in frame.url.lower() for host in ("greenhouse.io", "ashbyhq.com"))
        and frame.locator("input:not([type=hidden]), textarea, select").count()
    ]
    return candidates[0] if len(candidates) == 1 else None
