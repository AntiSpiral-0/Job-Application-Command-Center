"""Manual Phase 2 smoke test: fictional data only, never submits.

Public ATS forms change without notice. Run explicitly after reviewing the URLs.
Results and screenshots stay under tmp/public-form-checks and are not application records.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.assisted.adapters import adapter_for
from app.assisted.resolver import AnswerResolver
from app.assisted.session import BrowserSessionManager
from app.documents import file_sha256

TARGETS = {
    "greenhouse": "https://job-boards.greenhouse.io/greenhouse/jobs/7940342?gh_jid=7940342",
    "ashby": "https://jobs.ashbyhq.com/voxel/faaa0072-b620-4146-a258-1a7c5fabe206",
}

PROFILE = {
    "confirmed": 1,
    "full_name": "Ada Example",
    "email": "ada@example.invalid",
    "phone": "+46 000 000 000",
    "residence_country": "Sweden",
    "preferences": json.dumps(
        {
            "city": "Test City",
            "linkedin_url": "https://example.invalid/ada",
            "github_url": "https://example.invalid/ada-code",
            "education_school": "Example University",
        }
    ),
    "approved_answers": "{}",
    "work_authorizations": "{}",
}


def main() -> None:
    output = Path("tmp/public-form-checks")
    output.mkdir(parents=True, exist_ok=True)
    cv = output / "fictional-cv.pdf"
    cv.write_bytes(b"%PDF-1.4\n% Fictional Playwright smoke-test file. Not a real CV.\n")
    manager = BrowserSessionManager(headless=False, timeout_ms=30_000)
    summary = []
    try:
        for expected, url in TARGETS.items():
            try:
                session = manager.open(url)
                adapter = adapter_for(url, session.page)
                result = adapter.fill(
                    session.page,
                    AnswerResolver(
                        PROFILE,
                        {
                            "id": 999,
                            "verified": 1,
                            "stored_path": str(cv),
                            "original_name": cv.name,
                            "document_type": "RESUME",
                            "file_hash": file_sha256(cv),
                            "mime_type": "application/pdf",
                        },
                        expected_resume_id=999,
                    ),
                    output / f"{expected}.png",
                    session.id,
                )
                summary.append(
                    {
                        "expected": expected,
                        "detected": result.adapter,
                        "url": result.target_url,
                        "fields": len(result.fields),
                        "verified": sum(f.status in {"VERIFIED", "UPLOAD_VERIFIED"} for f in result.fields),
                        "blocked_or_empty": sum(
                            f.status in {"BLOCKED_SENSITIVE", "EMPTY_UNVERIFIED"} for f in result.fields
                        ),
                        "validation_errors": len(result.validation_errors),
                        "conditional_fields": len(result.conditional_fields),
                        "submitted": False,
                    }
                )
            except Exception as exc:
                summary.append(
                    {
                        "expected": expected,
                        "url": url,
                        "status": "safe_failure",
                        "error_type": type(exc).__name__,
                        "submitted": False,
                    }
                )
    finally:
        manager.shutdown()
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
