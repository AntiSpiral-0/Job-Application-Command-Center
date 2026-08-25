from __future__ import annotations

import json
import re
from typing import Any

from app.assisted.models import DetectedField, FieldKind, FilePurpose, ResolvedAnswer
from app.documents import DocumentType, LETTER_TYPES, validate_document
from app.preparation import detect_sensitive


def _json(value: Any, default: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value if value is not None else default


def normalize_label(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


class AnswerResolver:
    """Maps fields only to confirmed facts or exact approved reusable answers."""

    def __init__(
        self,
        profile: dict[str, Any],
        selected_resume: dict[str, Any] | None,
        *,
        expected_resume_id: int | None = None,
        selected_cover_letter: dict[str, Any] | None = None,
        expected_cover_letter_id: int | None = None,
    ) -> None:
        self.profile = profile
        self.selected_resume = selected_resume
        self.expected_resume_id = expected_resume_id
        self.selected_cover_letter = selected_cover_letter
        self.expected_cover_letter_id = expected_cover_letter_id
        self.confirmed = bool(profile.get("confirmed"))
        self.preferences = _json(profile.get("preferences"), {})
        self.approved = _json(profile.get("approved_answers"), {})
        self.authorization = _json(profile.get("work_authorizations"), {})

    def resolve(self, field: DetectedField) -> ResolvedAnswer:
        label = normalize_label(f"{field.key} {field.label}")
        if detect_sensitive(label):
            exact = self._approved(label)
            if exact is None:
                return ResolvedAnswer(None, "manual confirmation required", 0.0, True)
            return ResolvedAnswer(exact, "approved reusable answer", 1.0, True)
        exact = self._approved(label)
        if exact is not None:
            return ResolvedAnswer(exact, "approved reusable answer", 1.0)
        if field.kind == FieldKind.FILE:
            return self._resolve_file(field)
        if not self.confirmed:
            return ResolvedAnswer(None, "profile is not confirmed", 0.0)

        full_name = str(self.profile.get("full_name", "")).strip()
        parts = full_name.split()
        deterministic: list[tuple[tuple[str, ...], Any, str, float]] = [
            (("first name", "given name"), parts[0] if parts else "", "confirmed full name", 0.98),
            (("last name", "family name", "surname"), " ".join(parts[1:]), "confirmed full name", 0.95),
            (("full name", "name"), full_name, "confirmed full name", 0.96),
            (("email",), self.profile.get("email", ""), "confirmed email", 1.0),
            (("phone", "telephone", "mobile"), self.profile.get("phone", ""), "confirmed phone", 1.0),
            (("city", "location", "address"), self.preferences.get("city", ""), "confirmed preferences.city", 0.92),
            (("country",), self.profile.get("residence_country", ""), "confirmed residence country", 0.96),
            (("linkedin",), self.preferences.get("linkedin_url", ""), "confirmed preferences.linkedin_url", 1.0),
            (("github",), self.preferences.get("github_url", ""), "confirmed preferences.github_url", 1.0),
            (("portfolio", "website"), self.preferences.get("portfolio_url", ""), "confirmed preferences.portfolio_url", 1.0),
            (("school", "university"), self.preferences.get("education_school", ""), "confirmed education", 0.96),
            (("degree",), self.preferences.get("education_degree", ""), "confirmed education", 0.96),
            (("company", "employer"), self.preferences.get("latest_employer", ""), "confirmed work history", 0.92),
            (("job title", "current title"), self.preferences.get("latest_title", ""), "confirmed work history", 0.92),
            (("start date",), self.preferences.get("availability_date", ""), "confirmed availability", 0.95),
            (("notice period", "availability"), self.preferences.get("availability", ""), "confirmed availability", 0.95),
            (("relocation",), self.preferences.get("relocation", ""), "confirmed relocation preference", 0.9),
        ]
        for terms, value, source, confidence in deterministic:
            if any(term in label for term in terms) and value not in (None, ""):
                return ResolvedAnswer(value, source, confidence)
        return ResolvedAnswer(None, "no verified answer", 0.0)

    def _resolve_file(self, field: DetectedField) -> ResolvedAnswer:
        if field.file_purpose == FilePurpose.RESUME:
            document = self.selected_resume
            expected_id = self.expected_resume_id
            allowed = {DocumentType.RESUME}
            source = "prepared application's exact selected résumé"
        elif field.file_purpose == FilePurpose.COVER_LETTER:
            document = self.selected_cover_letter
            expected_id = self.expected_cover_letter_id
            allowed = LETTER_TYPES
            source = "prepared application's exact selected cover/personal letter"
        else:
            return ResolvedAnswer(
                None,
                "unclassified file field",
                0.0,
                validation_message="File field is not confidently classified as résumé/CV or cover letter.",
            )
        valid, message = validate_document(document, expected_id=expected_id, allowed_types=allowed)
        if not valid or document is None:
            return ResolvedAnswer(None, source, 0.0, validation_message=message)
        return ResolvedAnswer(
            value=document["original_name"],
            source=source,
            confidence=1.0,
            file_path=document["stored_path"],
            document_id=int(document["id"]),
            document_type=str(document["document_type"]),
            file_hash=str(document["file_hash"]),
            mime_type=str(document["mime_type"]),
            validation_message=message,
        )

    def _approved(self, normalized_label: str) -> Any:
        for question, answer in self.approved.items():
            normalized_question = normalize_label(str(question))
            if normalized_question == normalized_label or normalized_question in normalized_label:
                return answer
        return None
