from __future__ import annotations

import hashlib
from enum import StrEnum
from pathlib import Path
from typing import Any


class DocumentType(StrEnum):
    RESUME = "RESUME"
    COVER_LETTER = "COVER_LETTER"
    PERSONAL_LETTER = "PERSONAL_LETTER"
    REFERENCE_LETTER = "REFERENCE_LETTER"
    CERTIFICATE = "CERTIFICATE"
    OTHER = "OTHER"


LETTER_TYPES = {DocumentType.COVER_LETTER, DocumentType.PERSONAL_LETTER}


def classify_legacy_document(original_name: str, label: str = "", category: str = "") -> DocumentType:
    text = f"{original_name} {label} {category}".lower()
    if "personal letter" in text:
        return DocumentType.PERSONAL_LETTER
    if "cover letter" in text or "motivation letter" in text:
        return DocumentType.COVER_LETTER
    if "reference" in text:
        return DocumentType.REFERENCE_LETTER
    if "certificate" in text:
        return DocumentType.CERTIFICATE
    if any(token in text for token in ("resume", "résumé", "curriculum vitae", "_cv", " cv")):
        return DocumentType.RESUME
    return DocumentType.OTHER


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_document(
    document: dict[str, Any] | None,
    *,
    expected_id: int | None,
    allowed_types: set[DocumentType],
) -> tuple[bool, str]:
    if expected_id is None:
        return False, "No document ID was explicitly selected on the prepared application."
    if document is None:
        return False, f"Selected document ID {expected_id} does not exist."
    if int(document.get("id", -1)) != expected_id:
        return False, f"Document ID mismatch: expected {expected_id}, received {document.get('id')}."
    if not document.get("verified"):
        return False, f"Selected document ID {expected_id} is not verified."
    try:
        document_type = DocumentType(str(document.get("document_type", "OTHER")))
    except ValueError:
        return False, f"Selected document ID {expected_id} has an invalid document type."
    if document_type not in allowed_types:
        allowed = ", ".join(sorted(item.value for item in allowed_types))
        return False, f"Selected document ID {expected_id} is {document_type.value}, not an allowed type ({allowed})."
    path = Path(str(document.get("stored_path", "")))
    if not path.is_file():
        return False, f"Selected document ID {expected_id} file is missing."
    expected_hash = str(document.get("file_hash", ""))
    if not expected_hash:
        return False, f"Selected document ID {expected_id} has no stored file hash."
    actual_hash = file_sha256(path)
    if actual_hash != expected_hash:
        return False, f"Selected document ID {expected_id} file hash does not match its audit hash."
    original_name = str(document.get("original_name", "")).strip()
    if not original_name or Path(original_name).name != original_name:
        return False, f"Selected document ID {expected_id} has an invalid audited filename."
    return True, "Document ID, type, verification, filename, and SHA-256 hash validated."
