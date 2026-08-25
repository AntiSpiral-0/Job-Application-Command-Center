from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class FieldKind(StrEnum):
    TEXT = "text"
    TEXTAREA = "textarea"
    SELECT = "select"
    RADIO = "radio"
    CHECKBOX = "checkbox"
    FILE = "file"


class FilePurpose(StrEnum):
    RESUME = "RESUME"
    COVER_LETTER = "COVER_LETTER"
    OTHER = "OTHER"


class FieldStatus(StrEnum):
    FILLED = "FILLED"
    VERIFIED = "VERIFIED"
    EMPTY_UNVERIFIED = "EMPTY_UNVERIFIED"
    BLOCKED_SENSITIVE = "BLOCKED_SENSITIVE"
    OPTION_NOT_FOUND = "OPTION_NOT_FOUND"
    READBACK_MISMATCH = "READBACK_MISMATCH"
    UPLOAD_VERIFIED = "UPLOAD_VERIFIED"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NEEDS_REVIEW = "NEEDS_REVIEW"


@dataclass
class DetectedField:
    key: str
    selector: str
    label: str
    kind: FieldKind
    required: bool = False
    options: list[str] = field(default_factory=list)
    visible: bool = True
    sensitive: bool = False
    file_purpose: FilePurpose | None = None


@dataclass
class ResolvedAnswer:
    value: str | bool | None
    source: str
    confidence: float
    sensitive: bool = False
    file_path: str | None = None
    document_id: int | None = None
    document_type: str | None = None
    file_hash: str | None = None
    mime_type: str | None = None
    validation_message: str = ""


@dataclass
class FieldResult:
    key: str
    label: str
    kind: str
    intended: str | bool | None
    actual: str | bool | None
    source: str
    confidence: float
    required: bool
    sensitive: bool
    status: str
    message: str = ""
    document_id: int | None = None
    document_type: str | None = None
    file_hash: str | None = None
    file_purpose: str | None = None

    def dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FillResult:
    adapter: str
    target_url: str
    fields: list[FieldResult]
    validation_errors: list[str]
    conditional_fields: list[str]
    screenshot_path: str | None
    session_id: str

    @property
    def needs_review(self) -> bool:
        unsafe = {
            FieldStatus.EMPTY_UNVERIFIED,
            FieldStatus.BLOCKED_SENSITIVE,
            FieldStatus.OPTION_NOT_FOUND,
            FieldStatus.READBACK_MISMATCH,
            FieldStatus.VALIDATION_ERROR,
            FieldStatus.NEEDS_REVIEW,
        }
        return bool(self.validation_errors or self.conditional_fields) or any(
            FieldStatus(item.status) in unsafe for item in self.fields
        )
