from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import bleach


class State(StrEnum):
    DISCOVERED = "DISCOVERED"
    REJECTED = "REJECTED"
    SHORTLISTED = "SHORTLISTED"
    PREPARED = "PREPARED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    APPROVED = "APPROVED"
    SUBMITTING = "SUBMITTING"
    SUBMITTED = "SUBMITTED"
    FAILED = "FAILED"
    WITHDRAWN = "WITHDRAWN"
    RESPONSE_RECEIVED = "RESPONSE_RECEIVED"
    INTERVIEW = "INTERVIEW"
    OFFER = "OFFER"


TRANSITIONS = {
    State.DISCOVERED: {State.REJECTED, State.SHORTLISTED, State.NEEDS_REVIEW},
    State.REJECTED: {State.DISCOVERED},
    State.SHORTLISTED: {State.PREPARED, State.REJECTED},
    State.PREPARED: {State.NEEDS_REVIEW, State.APPROVED, State.REJECTED},
    State.NEEDS_REVIEW: {State.APPROVED, State.REJECTED, State.PREPARED},
    State.APPROVED: {State.SUBMITTING, State.SUBMITTED, State.WITHDRAWN},
    State.SUBMITTING: {State.SUBMITTED, State.FAILED},
    State.FAILED: {State.APPROVED, State.WITHDRAWN},
    State.SUBMITTED: {State.RESPONSE_RECEIVED, State.REJECTED, State.INTERVIEW, State.OFFER, State.WITHDRAWN},
    State.RESPONSE_RECEIVED: {State.INTERVIEW, State.REJECTED, State.OFFER},
    State.INTERVIEW: {State.OFFER, State.REJECTED, State.WITHDRAWN},
    State.OFFER: {State.WITHDRAWN}, State.WITHDRAWN: set(),
}


def can_transition(old: str, new: str) -> bool:
    return State(new) in TRANSITIONS.get(State(old), set())


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith(("utm_", "ref"))]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), ""))


def clean_text(value: str) -> str:
    safe = bleach.clean(value or "", tags=[], strip=True)
    return re.sub(r"\s+", " ", html.unescape(safe)).strip()


def fingerprint(company: str, title: str, location: str, description: str) -> str:
    raw = "|".join(clean_text(x).lower() for x in (company, title, location, description[:1500]))
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class NormalizedJob:
    external_id: str
    source: str
    direct_url: str
    application_url: str
    company: str
    title: str
    description: str
    location: str = ""
    country: str = ""
    workplace: str = "unknown"
    salary: str = ""
    required_languages: list[str] = field(default_factory=list)
    seniority: str = ""
    required_experience: float | None = None
    technologies: list[str] = field(default_factory=list)
    authorization: str = ""
    published_at: str | None = None
    expires_at: str | None = None

    def normalized(self) -> "NormalizedJob":
        self.direct_url = canonical_url(self.direct_url)
        self.application_url = canonical_url(self.application_url or self.direct_url)
        for name in ("company", "title", "description", "location", "country", "salary", "authorization"):
            setattr(self, name, clean_text(getattr(self, name)))
        return self

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.company, self.title, self.location, self.description)


def utcnow() -> datetime:
    return datetime.now(UTC)
