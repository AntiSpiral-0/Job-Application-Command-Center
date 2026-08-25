from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import Frame, Locator, Page, TimeoutError as PlaywrightTimeoutError

from app.assisted.models import (
    DetectedField,
    FieldKind,
    FilePurpose,
    FieldResult,
    FieldStatus,
    FillResult,
)
from app.assisted.resolver import AnswerResolver, normalize_label

SENSITIVE_PATTERN = re.compile(
    r"citizenship|nationality|visa|sponsor|work authori[sz]|security clearance|criminal|"
    r"disabilit|gender|sex|race|ethni|veteran|religion|marital|date of birth|age|"
    r"salary|compensation|relocat|conflict of interest|consent",
    re.I,
)
RESUME_PATTERN = re.compile(r"\b(cv|resume|résumé|curriculum vitae)\b", re.I)
COVER_LETTER_PATTERN = re.compile(r"\b(cover letter|personal letter|motivation letter)\b", re.I)


def selector_for(element: dict) -> str:
    if element.get("marker"):
        return f'[data-jacc-field="{element["marker"]}"]'
    if element.get("id"):
        escaped = str(element["id"]).replace('"', '\\"')
        return f'[id="{escaped}"]'
    name = str(element.get("name", "")).replace('"', '\\"')
    tag = element.get("tag", "input")
    field_type = element.get("type", "")
    suffix = f'[type="{field_type}"]' if field_type else ""
    return f'{tag}[name="{name}"]{suffix}'


def classify_kind(tag: str, input_type: str) -> FieldKind:
    if tag == "textarea":
        return FieldKind.TEXTAREA
    if tag == "select":
        return FieldKind.SELECT
    if input_type == "file":
        return FieldKind.FILE
    if input_type == "radio":
        return FieldKind.RADIO
    if input_type == "checkbox":
        return FieldKind.CHECKBOX
    return FieldKind.TEXT


def classify_file_purpose(label: str) -> FilePurpose:
    if COVER_LETTER_PATTERN.search(label):
        return FilePurpose.COVER_LETTER
    if RESUME_PATTERN.search(label):
        return FilePurpose.RESUME
    return FilePurpose.OTHER


class AssistedFormAdapter:
    name = "generic"
    host_patterns: tuple[str, ...] = ()

    def matches(self, url: str, page: Page | None = None) -> bool:
        host = urlsplit(url).netloc.lower()
        return any(pattern in host for pattern in self.host_patterns)

    def wait_until_ready(self, page: Page | Frame) -> None:
        page.wait_for_load_state("domcontentloaded")
        page.locator("input:not([type=hidden]), textarea, select").first.wait_for(
            state="attached", timeout=20_000
        )

    def detect_fields(self, page: Page | Frame) -> list[DetectedField]:
        raw = page.locator("input:not([type=hidden]), textarea, select").evaluate_all(
            """els => els.map((el, index) => {
                const marker = `jacc-${index}`;
                el.setAttribute('data-jacc-field', marker);
                const id = el.id || '';
                const explicit = id ? document.querySelector(`label[for="${CSS.escape(id)}"]`) : null;
                const wrapping = el.closest('label');
                const container = el.closest('[data-field], .field, .application-question, .ashby-application-form-question');
                const legend = el.type === 'radio' ? el.closest('fieldset')?.querySelector('legend') : null;
                const label = (legend?.innerText || explicit?.innerText || wrapping?.innerText ||
                    container?.querySelector('label, legend, [data-label]')?.innerText ||
                    el.getAttribute('aria-label') || el.placeholder || el.name || id || '').trim();
                const style = window.getComputedStyle(el);
                const visible = style.display !== 'none' && style.visibility !== 'hidden' &&
                    el.getClientRects().length > 0;
                return {
                    id, name: el.name || '', marker, tag: el.tagName.toLowerCase(),
                    type: (el.type || '').toLowerCase(), label,
                    required: el.required || el.getAttribute('aria-required') === 'true',
                    visible,
                    options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => o.text.trim()) : []
                };
            })"""
        )
        seen: set[str] = set()
        fields: list[DetectedField] = []
        for item in raw:
            if not item["visible"] or item["type"] in {"submit", "button", "reset", "image"}:
                continue
            key = item["name"] or item["id"] or f"field-{len(fields)}"
            if item["type"] == "radio" and key in seen:
                continue
            seen.add(key)
            fields.append(
                DetectedField(
                    key=key,
                    selector=selector_for(item),
                    label=item["label"],
                    kind=classify_kind(item["tag"], item["type"]),
                    required=bool(item["required"]),
                    options=item["options"],
                    sensitive=bool(SENSITIVE_PATTERN.search(item["label"])),
                    file_purpose=(
                        classify_file_purpose(
                            f'{item["label"]} {item["name"]} {item["id"]}'
                        )
                        if classify_kind(item["tag"], item["type"]) == FieldKind.FILE
                        else None
                    ),
                )
            )
        return fields

    def fill(self, page: Page | Frame, resolver: AnswerResolver, screenshot_path: Path, session_id: str) -> FillResult:
        self.wait_until_ready(page)
        initial = self.detect_fields(page)
        results = [self._fill_field(page, field, resolver) for field in initial]
        after = self.detect_fields(page)
        initial_keys = {field.key for field in initial}
        conditional = [field.label or field.key for field in after if field.key not in initial_keys]
        validation = self._validation_errors(page, after)
        validation_keys = " ".join(validation).lower()
        for result in results:
            if result.required and result.actual in (None, "", False) and result.status in {
                FieldStatus.VERIFIED,
                FieldStatus.FILLED,
            }:
                result.status = FieldStatus.VALIDATION_ERROR
                result.message = "Required field remains empty."
            if result.key.lower() in validation_keys and result.status in {
                FieldStatus.VERIFIED,
                FieldStatus.FILLED,
            }:
                result.status = FieldStatus.VALIDATION_ERROR
                result.message = "The form reports a validation error for this field."
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        screenshot_page = page if isinstance(page, Page) else page.page
        screenshot_page.screenshot(path=str(screenshot_path), full_page=True)
        return FillResult(self.name, page.url, results, validation, conditional, str(screenshot_path), session_id)

    def _fill_field(self, page: Page | Frame, field: DetectedField, resolver: AnswerResolver) -> FieldResult:
        answer = resolver.resolve(field)
        locator = page.locator(field.selector)
        sensitive = field.sensitive or answer.sensitive

        def result(
            status: FieldStatus,
            message: str,
            actual: str | bool | None = None,
            intended: str | bool | None = answer.value,
        ) -> FieldResult:
            return FieldResult(
                key=field.key,
                label=field.label,
                kind=field.kind.value,
                intended=intended,
                actual=actual,
                source=answer.source,
                confidence=answer.confidence,
                required=field.required,
                sensitive=sensitive,
                status=status,
                message=message,
                document_id=answer.document_id,
                document_type=answer.document_type,
                file_hash=answer.file_hash,
                file_purpose=field.file_purpose.value if field.file_purpose else None,
            )

        if answer.value in (None, ""):
            if field.kind == FieldKind.FILE:
                return result(
                    FieldStatus.NEEDS_REVIEW,
                    answer.validation_message or "No valid explicitly selected document; upload skipped.",
                )
            status = FieldStatus.BLOCKED_SENSITIVE if sensitive else FieldStatus.EMPTY_UNVERIFIED
            message = "Sensitive answer requires explicit approval." if sensitive else "No verified answer; left empty."
            return result(status, message)
        try:
            if field.kind in {FieldKind.TEXT, FieldKind.TEXTAREA}:
                locator.fill(str(answer.value))
            elif field.kind == FieldKind.SELECT:
                option = self._exact_option(field.options, str(answer.value))
                if option is None:
                    return result(FieldStatus.OPTION_NOT_FOUND, "No exact dropdown option matched; selection unchanged.")
                locator.select_option(label=option)
            elif field.kind == FieldKind.CHECKBOX:
                if not isinstance(answer.value, bool):
                    return result(FieldStatus.OPTION_NOT_FOUND, "Checkbox requires an approved boolean answer.")
                locator.set_checked(answer.value)
            elif field.kind == FieldKind.RADIO:
                target = self._radio(page, field, str(answer.value))
                if target is None:
                    return result(FieldStatus.OPTION_NOT_FOUND, "No exact radio option matched; selection unchanged.")
                target.check()
            elif field.kind == FieldKind.FILE:
                if field.file_purpose not in {FilePurpose.RESUME, FilePurpose.COVER_LETTER}:
                    return result(FieldStatus.NEEDS_REVIEW, "Unclassified file field; upload skipped.")
                path = Path(str(answer.file_path or "")).resolve()
                if not path.is_file():
                    return result(FieldStatus.READBACK_MISMATCH, "Verified CV file is unavailable.")
                locator.set_input_files(
                    {
                        "name": str(answer.value),
                        "mimeType": answer.mime_type or "application/octet-stream",
                        "buffer": path.read_bytes(),
                    }
                )
            actual = self._read_back(page, field)
            intended = answer.value
            verified = self._equivalent(intended, actual)
            status = FieldStatus.UPLOAD_VERIFIED if verified and field.kind == FieldKind.FILE else FieldStatus.VERIFIED if verified else FieldStatus.READBACK_MISMATCH
            return result(status, "DOM read-back matched." if verified else "DOM read-back did not match the intended value.", actual, intended)
        except Exception as exc:
            return result(FieldStatus.READBACK_MISMATCH, f"Fill failed safely: {type(exc).__name__}")

    def _read_back(self, page: Page | Frame, field: DetectedField) -> str | bool | None:
        locator = page.locator(field.selector)
        if field.kind == FieldKind.FILE:
            return locator.evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
        if field.kind == FieldKind.CHECKBOX:
            return locator.is_checked()
        if field.kind == FieldKind.RADIO:
            checked = page.locator(f'input[type="radio"][name="{field.key}"]:checked')
            return checked.get_attribute("value") if checked.count() == 1 else ""
        return locator.input_value()

    def _radio(self, page: Page | Frame, field: DetectedField, intended: str) -> Locator | None:
        radios = page.locator(f'input[type="radio"][name="{field.key}"]')
        expected = normalize_label(intended)
        for index in range(radios.count()):
            radio = radios.nth(index)
            value = radio.get_attribute("value") or ""
            item_id = radio.get_attribute("id") or ""
            label = page.locator(f'label[for="{item_id}"]').inner_text() if item_id and page.locator(f'label[for="{item_id}"]').count() == 1 else value
            if normalize_label(value) == expected or normalize_label(label) == expected:
                return radio
        return None

    @staticmethod
    def _exact_option(options: list[str], intended: str) -> str | None:
        expected = normalize_label(intended)
        return next((option for option in options if normalize_label(option) == expected), None)

    @staticmethod
    def _equivalent(intended: str | bool | None, actual: str | bool | None) -> bool:
        if isinstance(intended, bool):
            return intended is actual
        return normalize_label(str(intended or "")) == normalize_label(str(actual or ""))

    @staticmethod
    def _validation_errors(page: Page | Frame, fields: list[DetectedField]) -> list[str]:
        errors: list[str] = []
        for field in fields:
            locator = page.locator(field.selector)
            if field.required and not locator.evaluate("el => el.checkValidity()"):
                message = locator.evaluate("el => el.validationMessage") or "Required or invalid value"
                errors.append(f"{field.key}: {message}")
        visible = page.locator('[aria-invalid="true"], [role="alert"], .field-error, .error-message')
        for index in range(min(visible.count(), 30)):
            text = visible.nth(index).inner_text().strip()
            if text and text not in errors:
                errors.append(text)
        return errors


class GreenhouseAdapter(AssistedFormAdapter):
    name = "greenhouse"
    host_patterns = ("greenhouse.io", "greenhouse-hosted.com")

    def matches(self, url: str, page: Page | None = None) -> bool:
        if super().matches(url, page):
            return True
        return bool(page and page.locator("#application_form, form#application-form").count())


class AshbyAdapter(AssistedFormAdapter):
    name = "ashby"
    host_patterns = ("ashbyhq.com",)

    def matches(self, url: str, page: Page | None = None) -> bool:
        if super().matches(url, page):
            return True
        return bool(page and page.locator('[data-testid="application-form"], form[action*="application"]').count())

    def wait_until_ready(self, page: Page | Frame) -> None:
        page.wait_for_load_state("domcontentloaded")
        controls = page.locator("input:not([type=hidden]), textarea, select")
        if controls.count() == 0:
            try:
                self._wait_for_form_or_apply(page, 15_000)
            except PlaywrightTimeoutError:
                if not isinstance(page, Page):
                    raise
                page.reload(wait_until="domcontentloaded")
                try:
                    self._wait_for_form_or_apply(page, 10_000)
                except PlaywrightTimeoutError:
                    parts = urlsplit(page.url)
                    if not parts.path.rstrip("/").endswith("/application"):
                        raise
                    base_path = parts.path.rstrip("/")[: -len("/application")]
                    page.goto(urlunsplit((parts.scheme, parts.netloc, base_path, parts.query, "")), wait_until="domcontentloaded")
                    self._wait_for_form_or_apply(page, 15_000)
            apply_button = page.get_by_role("button", name="Apply for this Job", exact=True)
            application_tab = page.locator(".ashby-job-posting-right-pane-application-tab")
            if apply_button.count() == 1:
                apply_button.click()
            elif application_tab.count() == 1:
                application_tab.click()
        controls.first.wait_for(state="attached", timeout=30_000)

    @staticmethod
    def _wait_for_form_or_apply(page: Page | Frame, timeout_ms: int) -> None:
        page.locator(
            'input:not([type=hidden]), textarea, select, button:has-text("Apply for this Job"), '
            ".ashby-job-posting-right-pane-application-tab"
        ).first.wait_for(state="attached", timeout=timeout_ms)


class GenericFormAdapter(AssistedFormAdapter):
    name = "generic"

    def matches(self, url: str, page: Page | None = None) -> bool:
        return True


def adapter_for(url: str, page: Page | None = None) -> AssistedFormAdapter:
    for adapter in (GreenhouseAdapter(), AshbyAdapter()):
        if adapter.matches(url, page):
            return adapter
    return GenericFormAdapter()
