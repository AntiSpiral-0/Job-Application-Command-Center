from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import UTC, date, datetime, timedelta

from app.config import settings
from app.assisted.accessibility import is_demo_job
from app.db import dumps, now, one, rows, transaction
from app.domain import NormalizedJob, State, can_transition
from app.documents import DocumentType, validate_document
from app.preparation import contains_unsupported_claim, prepare
from app.scoring import choose_cv, score_job
from app.sources import ArbeitnowSource, AshbySource, GreenhouseSource, SampleSource
from app.sources.base import SourceAdapter

log = logging.getLogger(__name__)


def import_jobs(source) -> dict:
    imported = duplicates = 0
    try:
        jobs = source.fetch()
        with transaction() as db:
            for item in jobs:
                assert isinstance(item, NormalizedJob)
                existing = db.execute("SELECT id FROM jobs WHERE (source=? AND external_id=?) OR canonical_url=? OR fingerprint=?", (item.source, item.external_id, item.direct_url, item.fingerprint)).fetchone()
                if existing: duplicates += 1; continue
                demo = is_demo_job(item.application_url, item.source)
                compatibility = "DEMO_BLOCKED" if demo else "ASSISTED_MANUAL" if "ashbyhq.com" in item.application_url.lower() else "UNKNOWN"
                db.execute("""INSERT INTO jobs(external_id,source,canonical_url,application_url,company,title,description,location,country,workplace,salary,required_languages,seniority,required_experience,technologies,authorization,published_at,imported_at,expires_at,fingerprint,is_demo,compatibility_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (item.external_id,item.source,item.direct_url,item.application_url,item.company,item.title,item.description,item.location,item.country,item.workplace,item.salary,dumps(item.required_languages),item.seniority,item.required_experience,dumps(item.technologies),item.authorization,item.published_at,now(),item.expires_at,item.fingerprint,int(demo),compatibility)); imported += 1
            db.execute("""INSERT INTO source_health(source,last_run,last_success,last_error,consecutive_failures,imported_count) VALUES(?,?,?,?,0,?) ON CONFLICT(source) DO UPDATE SET last_run=excluded.last_run,last_success=excluded.last_success,last_error=NULL,consecutive_failures=0,imported_count=source_health.imported_count+excluded.imported_count""", (source.name,now(),now(),None,imported))
        return {"source": source.name, "imported": imported, "duplicates": duplicates}
    except Exception as exc:
        log.exception("source_import_failed", extra={"source": source.name})
        with transaction() as db:
            db.execute("""INSERT INTO source_health(source,last_run,last_error,consecutive_failures) VALUES(?,?,?,1) ON CONFLICT(source) DO UPDATE SET last_run=excluded.last_run,last_error=excluded.last_error,consecutive_failures=consecutive_failures+1,circuit_open_until=CASE WHEN consecutive_failures>=2 THEN ? ELSE circuit_open_until END""", (source.name,now(),str(exc)[:300],(datetime.now(UTC)+timedelta(hours=1)).isoformat()))
        return {"source": source.name, "error": str(exc)}


def configured_sources(include_live: bool = True):
    result: list[SourceAdapter] = [SampleSource()]
    if include_live:
        result.append(ArbeitnowSource())
        result += [GreenhouseSource(x.strip()) for x in os.getenv("GREENHOUSE_BOARDS", "").split(",") if x.strip()]
        result += [AshbySource(x.strip()) for x in os.getenv("ASHBY_BOARDS", "").split(",") if x.strip()]
    return result


def run_imports(include_live: bool = True) -> list[dict]:
    return [import_jobs(source) for source in configured_sources(include_live)]


def score_all() -> int:
    profile = one("SELECT * FROM profile WHERE id=1") or {}
    jobs = rows("SELECT * FROM jobs WHERE status IN ('DISCOVERED','SHORTLISTED','REJECTED','NEEDS_REVIEW')")
    count = 0
    with transaction() as db:
        for job in jobs:
            score, band, reasons, hard = score_job(job, profile)
            status = State.REJECTED if hard or score < settings.review_threshold else State.SHORTLISTED if score >= settings.viable_threshold else State.NEEDS_REVIEW
            db.execute("UPDATE jobs SET score=?,score_band=?,score_explanation=?,hard_reject_reason=?,status=? WHERE id=?", (score,band,dumps(reasons),hard,status,job["id"])); count += 1
    return count


def prepare_application(job_id: int, selected_resume_document_id: int | None = None) -> dict:
    job = one("SELECT * FROM jobs WHERE id=?", (job_id,)); profile = one("SELECT * FROM profile WHERE id=1") or {}
    if not job: raise ValueError("Job not found")
    if job.get("is_demo") or is_demo_job(job["application_url"], job["source"]):
        raise ValueError("DEMO jobs are non-actionable and cannot be prepared")
    existing = one("SELECT * FROM applications WHERE job_id=?", (job_id,))
    if existing:
        if selected_resume_document_id is not None:
            select_application_resume(job_id, selected_resume_document_id)
        return one("SELECT * FROM applications WHERE job_id=?", (job_id,)) or existing
    documents = rows("SELECT * FROM documents WHERE verified=1 AND document_type='RESUME'")
    if selected_resume_document_id is not None:
        cv = one("SELECT * FROM documents WHERE id=?", (selected_resume_document_id,))
        valid, reason = validate_document(
            cv,
            expected_id=selected_resume_document_id,
            allowed_types={DocumentType.RESUME},
        )
        if not valid:
            raise ValueError(reason)
    else:
        cv = choose_cv(job, documents)
    material = prepare(job, profile)
    if not cv:
        material["missing"].append("Select a verified document explicitly classified as RESUME")
    state = State.NEEDS_REVIEW if not cv or material["missing"] or material["flags"] or material["confidence"] < .8 else State.PREPARED
    with transaction() as db:
        cur = db.execute("""INSERT INTO applications(job_id,state,motivation,answers,missing_information,sensitive_flags,confidence,selected_resume_document_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""", (job_id,state,material["motivation"],dumps(material["answers"]),dumps(material["missing"]),dumps(material["flags"]),material["confidence"],cv["id"] if cv else None,now(),now()))
        db.execute("UPDATE jobs SET status=?,selected_document_id=? WHERE id=?", (state,cv["id"] if cv else None,job_id))
        db.execute("INSERT INTO audit_log(job_id,application_id,action,detail,created_at) VALUES(?,?,?,?,?)", (job_id,cur.lastrowid,"APPLICATION_PREPARED",dumps({"selected_resume_document_id":cv["id"] if cv else None,"selected_resume_filename":cv["original_name"] if cv else None,"selected_resume_type":cv["document_type"] if cv else None,"selected_resume_hash":cv["file_hash"] if cv else None,"selected_resume_verified":bool(cv["verified"]) if cv else False,"fact_sources":["confirmed profile","approved reusable answers"]}),now()))
    return one("SELECT * FROM applications WHERE job_id=?", (job_id,)) or {}


def select_application_resume(job_id: int, document_id: int) -> None:
    application = one("SELECT * FROM applications WHERE job_id=?", (job_id,))
    if not application:
        raise ValueError("Prepare the application before selecting its résumé")
    document = one("SELECT * FROM documents WHERE id=?", (document_id,))
    valid, reason = validate_document(
        document,
        expected_id=document_id,
        allowed_types={DocumentType.RESUME},
    )
    if not valid or not document:
        raise ValueError(reason)
    with transaction() as db:
        db.execute(
            "UPDATE applications SET selected_resume_document_id=?,updated_at=? WHERE id=?",
            (document_id, now(), application["id"]),
        )
        db.execute("UPDATE jobs SET selected_document_id=? WHERE id=?", (document_id, job_id))
        db.execute(
            "INSERT INTO audit_log(job_id,application_id,action,detail,created_at) VALUES(?,?,?,?,?)",
            (
                job_id,
                application["id"],
                "SELECTED_RESUME_CHANGED",
                dumps(
                    {
                        "selected_resume_document_id": document_id,
                        "filename": document["original_name"],
                        "document_type": document["document_type"],
                        "verified": bool(document["verified"]),
                        "file_hash": document["file_hash"],
                    }
                ),
                now(),
            ),
        )


def update_state(job_id: int, new_state: str) -> None:
    job = one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job or not can_transition(job["status"], new_state): raise ValueError(f"Invalid transition from {job['status'] if job else 'missing'} to {new_state}")
    with transaction() as db:
        db.execute("UPDATE jobs SET status=? WHERE id=?", (new_state,job_id))
        db.execute("UPDATE applications SET state=?,updated_at=? WHERE job_id=?", (new_state,now(),job_id))
        db.execute("INSERT INTO audit_log(job_id,action,detail,created_at) VALUES(?,?,?,?)", (job_id,"STATE_CHANGED",dumps({"from":job["status"],"to":new_state}),now()))


def submission_guard(job_id: int) -> tuple[bool, list[str]]:
    job = one("SELECT * FROM jobs WHERE id=?", (job_id,)); app = one("SELECT * FROM applications WHERE job_id=?", (job_id,)); profile = one("SELECT * FROM profile WHERE id=1") or {}
    blockers = []
    if not job or not app: return False, ["Application is not prepared."]
    if job.get("is_demo") or is_demo_job(job["application_url"], job["source"]): blockers.append("DEMO jobs are non-actionable.")
    if settings.kill_switch: blockers.append("Global submission kill switch is active.")
    if settings.dry_run: blockers.append("Dry-run mode is active.")
    if not settings.automatic_submission: blockers.append("Automatic submission is disabled.")
    if app["state"] != State.APPROVED: blockers.append("Application is not explicitly approved.")
    if json.loads(app["missing_information"]): blockers.append("Required information is missing.")
    if json.loads(app["sensitive_flags"]): blockers.append("Sensitive answers require confirmation.")
    if job["expired"] or job["hard_reject_reason"]: blockers.append("Posting is expired or hard-rejected.")
    if contains_unsupported_claim(app["motivation"], profile): blockers.append("Prepared text contains an unsupported claim.")
    today = date.today().isoformat()
    if (one("SELECT COUNT(*) n FROM submissions WHERE status='SUBMITTED' AND created_at LIKE ?", (today+"%",)) or {"n":0})["n"] >= settings.submit_limit: blockers.append("Daily submission limit reached.")
    if one("SELECT id FROM submissions WHERE application_id=? AND status='SUBMITTED'", (app["id"],)): blockers.append("A successful submission already exists.")
    return not blockers, blockers


class LinkOnlySubmission:
    name = "LINK_ONLY"
    def submit(self, job_id: int) -> dict:
        job = one("SELECT * FROM jobs WHERE id=?", (job_id,)); app = one("SELECT * FROM applications WHERE job_id=?", (job_id,))
        if not job or not app: raise ValueError("Application not prepared")
        if job.get("is_demo") or is_demo_job(job["application_url"], job["source"]):
            raise ValueError("DEMO jobs cannot create application handoffs")
        key = hashlib.sha256(f"{app['id']}:{job['application_url']}".encode()).hexdigest()
        existing = one("SELECT * FROM submissions WHERE idempotency_key=?", (key,))
        if existing: return existing
        payload = {"url":job["application_url"],"mode":"LINK_ONLY","note":"No network submission is performed."}
        with transaction() as db:
            db.execute("INSERT INTO submissions(application_id,idempotency_key,adapter,dry_run,status,payload,receipt,attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (app["id"],key,self.name,1,"DRY_RUN",dumps(payload),dumps({"result":"prepared for manual completion"}),1,now(),now()))
        return one("SELECT * FROM submissions WHERE idempotency_key=?", (key,)) or {}


def daily_report() -> dict:
    today = date.today().isoformat()
    counts = {name: (one(f"SELECT COUNT(*) n FROM jobs WHERE is_demo=0 AND ({where})", (today+"%",) if "?" in where else ()) or {"n":0})["n"] for name,where in {"discovered":"imported_at LIKE ?","rejected":"status='REJECTED'","strong":"score>=80","prepared":"status IN ('PREPARED','NEEDS_REVIEW','APPROVED')","submitted":"status='SUBMITTED'","attention":"status='NEEDS_REVIEW'","failed":"status='FAILED'"}.items()}
    attention = rows("SELECT id,title,company FROM jobs WHERE is_demo=0 AND status IN ('NEEDS_REVIEW','FAILED') ORDER BY score DESC LIMIT 20")
    body = dumps({"date":today,"counts":counts,"attention":attention})
    with transaction() as db:
        db.execute("INSERT INTO reports(report_date,body,created_at) VALUES(?,?,?) ON CONFLICT(report_date) DO UPDATE SET body=excluded.body,created_at=excluded.created_at", (today,body,now()))
    settings.report_dir.mkdir(parents=True,exist_ok=True)
    (settings.report_dir/f"{today}.json").write_text(body,encoding="utf-8")
    return json.loads(body)


def seed() -> None:
    with transaction() as db:
        tech = {x: "verified from CV; awaiting onboarding confirmation" for x in ["Angular","React Native","Java","Spring Boot","JavaScript","TypeScript","REST","Firebase","Python","PostgreSQL","SQL","Git","Godot","Unity","C#","Kafka"]}
        db.execute("""UPDATE profile SET full_name=?,email=?,phone=?,citizenship=?,residence_country=?,summary=?,preferred_countries=?,work_authorizations=?,languages=?,technologies=?,preferences=?,approved_answers=?,confirmed=0,updated_at=? WHERE id=1""", ("Alex Morgan","alex.morgan@example.com","+1 555 010 0200","","","Fictional full-stack developer profile used for local demonstration only.",dumps([]),dumps({}),dumps({"English":"Fluent"}),dumps(tech),dumps({"remote":"preferred","hybrid":"accepted","relocation":"manual approval"}),dumps({}),now()))
    import_jobs(SampleSource()); score_all(); daily_report()
