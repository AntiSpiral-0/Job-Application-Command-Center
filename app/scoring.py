from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from app.config import settings

SENIOR = re.compile(r"\b(senior|staff|principal|lead|architect|manager|director|head of)\b", re.I)
JUNIOR = re.compile(r"\b(junior|graduate|entry.level|trainee|intern(ship)?)\b", re.I)
YEARS = re.compile(r"(\d+)\+?\s*(?:years?|yrs?)", re.I)
TECH = {"react", "react native", "angular", "java", "spring boot", "javascript", "typescript", "python", "firebase", "postgresql", "sql", "rest", "kafka", "godot", "unity", "c#", "git"}


def load_json(value: str | dict | list, default):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value


def score_job(job: dict, profile: dict) -> tuple[int, str, list[dict], str | None]:
    text = f"{job['title']} {job['description']}".lower()
    reasons: list[dict] = []
    score = 55
    hard: str | None = None
    blocked_companies = [x.lower() for x in load_json(profile.get("blocked_companies", "[]"), [])]
    blocked_keywords = [x.lower() for x in load_json(profile.get("blocked_keywords", "[]"), [])]
    excluded = [x.lower() for x in load_json(profile.get("excluded_countries", "[]"), [])]
    auth = load_json(profile.get("work_authorizations", "{}"), {})

    if job["company"].lower() in blocked_companies:
        hard = "Company is on your blocklist."
    elif any(word in text for word in blocked_keywords):
        hard = "Posting contains a blocked keyword."
    elif job.get("country", "").lower() in excluded:
        hard = "Country is explicitly excluded."
    elif re.search(r"security clearance required|must be (?:a|an) (?:us|eu) citizen", text):
        hard = "Mandatory citizenship or security-clearance requirement appears incompatible or unverified."
    elif job.get("country") and job["country"] not in auth and re.search(r"must (?:already )?have (?:the )?right to work|no sponsorship", text):
        hard = "Local work authorization is required but not verified for this country."
    if hard:
        return 0, "Rejected", [{"points": -100, "reason": hard}], hard

    if SENIOR.search(job["title"]):
        score -= 45; reasons.append({"points": -45, "reason": "Seniority conflicts with an early-career profile."})
    elif JUNIOR.search(text):
        score += 18; reasons.append({"points": 18, "reason": "Explicitly welcomes junior, graduate, trainee, or intern candidates."})
    else:
        reasons.append({"points": 0, "reason": "Seniority is not explicit; review the detailed requirements."})

    years = [int(x) for x in YEARS.findall(text)]
    if years and max(years) >= 4:
        score -= 20; reasons.append({"points": -20, "reason": f"Posting asks for up to {max(years)} years of experience."})
    elif years and max(years) <= 2:
        score += 8; reasons.append({"points": 8, "reason": "Experience requirement is compatible with an early-career candidate."})

    verified_tech = {k.lower() for k, v in load_json(profile.get("technologies", "{}"), {}).items() if v}
    required = {t for t in TECH if t in text}
    matched = sorted(required & verified_tech)
    missing = sorted(required - verified_tech)
    if matched:
        pts = min(20, len(matched) * 4); score += pts
        reasons.append({"points": pts, "reason": "Verified technology matches: " + ", ".join(matched)})
    if missing:
        pts = -min(10, len(missing) * 2); score += pts
        reasons.append({"points": pts, "reason": "Unverified technologies to review: " + ", ".join(missing)})

    country = job.get("country", "")
    if country and auth.get(country):
        score += 10; reasons.append({"points": 10, "reason": f"Verified work authorization rule exists for {country}."})
    elif country:
        score -= 8; reasons.append({"points": -8, "reason": f"Work authorization for {country} is not verified."})
    if job.get("workplace") == "remote":
        score += 5; reasons.append({"points": 5, "reason": "Remote arrangement improves location feasibility."})
    if job.get("expired"):
        return 0, "Rejected", reasons + [{"points": -100, "reason": "Posting is expired."}], "Posting is expired."
    if job.get("published_at"):
        try:
            age = (datetime.now(UTC) - datetime.fromisoformat(job["published_at"].replace("Z", "+00:00"))).days
            if age <= 7: score += 7; reasons.append({"points": 7, "reason": "Published within the last week."})
        except ValueError:
            reasons.append({"points": 0, "reason": "Publication date could not be interpreted."})
    score = max(0, min(100, score))
    band = "Strong match" if score >= settings.strong_threshold else "Viable" if score >= settings.viable_threshold else "Manual review" if score >= settings.review_threshold else "Rejected"
    return score, band, reasons, None


def choose_cv(job: dict, documents: list[dict]) -> dict | None:
    resumes = [
        document
        for document in documents
        if document.get("verified") and document.get("document_type") == "RESUME"
    ]
    if not resumes: return None
    text = f"{job['title']} {job['description']}".lower()
    scored = []
    for doc in resumes:
        label = f"{doc['label']} {doc['category']}".lower()
        terms = set(re.findall(r"[a-z#+.]+", label))
        scored.append((sum(1 for term in terms if len(term) > 2 and term in text), int(bool(doc.get("is_default_resume"))), -int(doc["id"]), doc))
    return max(scored, key=lambda item: (item[0], item[1], item[2]))[3]
