from __future__ import annotations

import json
import re

SENSITIVE = re.compile(r"salary|compensation|relocat|work authori[sz]ation|visa|sponsor|citizenship|nationality|criminal|disabilit|gender|race|ethni|veteran|security clearance|conflict of interest|consent", re.I)


def detect_sensitive(question: str) -> bool:
    return bool(SENSITIVE.search(question))


def prepare(job: dict, profile: dict) -> dict:
    tech = json.loads(profile.get("technologies") or "{}")
    verified = [name for name, level in tech.items() if level]
    matches = [name for name in verified if name.lower() in f"{job['title']} {job['description']}".lower()]
    facts = []
    if matches: facts.append("verified skills in " + ", ".join(matches[:5]))
    summary = profile.get("summary", "").strip()
    if summary: facts.append("the confirmed profile background")
    company = job["company"]
    motivation = f"I am interested in the {job['title']} role at {company}. "
    motivation += (f"My {facts[0]} align with the role, and I would welcome the opportunity to contribute while continuing to grow." if facts else "The role aligns with my early-career software and game-development goals, and I would welcome the opportunity to learn and contribute.")
    answers = []
    approved = json.loads(profile.get("approved_answers") or "{}")
    for question, answer in approved.items():
        answers.append({"question": question, "answer": answer, "source": "approved reusable answer", "sensitive": detect_sensitive(question)})
    missing = []
    flags = [a["question"] for a in answers if a["sensitive"]]
    country = job.get("country")
    auth = json.loads(profile.get("work_authorizations") or "{}")
    if country and country not in auth:
        missing.append(f"Confirm work authorization or sponsorship needs for {country}")
        flags.append("work authorization")
    confidence = 0.9 if profile.get("confirmed") and not missing else 0.55
    return {"motivation": motivation, "answers": answers, "missing": missing, "flags": sorted(set(flags)), "confidence": confidence}


def contains_unsupported_claim(text: str, profile: dict) -> bool:
    risky = ["native speaker", "security clearance", "unrestricted work authorization", "master's degree", "phd"]
    source = " ".join(str(v) for v in profile.values()).lower()
    return any(claim in text.lower() and claim not in source for claim in risky)

