from __future__ import annotations

import json
import hashlib
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.config import settings


def now() -> str:
    return datetime.now(UTC).isoformat()


def connect(path: Path | None = None) -> sqlite3.Connection:
    target = path or settings.database_path
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    return db


@contextmanager
def transaction(path: Path | None = None) -> Generator[sqlite3.Connection, None, None]:
    db = connect(path)
    try:
        with db:
            yield db
    finally:
        db.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profile(
 id INTEGER PRIMARY KEY CHECK(id=1), full_name TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
 phone TEXT NOT NULL DEFAULT '', citizenship TEXT NOT NULL DEFAULT '', residence_country TEXT NOT NULL DEFAULT '',
 summary TEXT NOT NULL DEFAULT '', preferred_countries TEXT NOT NULL DEFAULT '[]', excluded_countries TEXT NOT NULL DEFAULT '[]',
 work_authorizations TEXT NOT NULL DEFAULT '{}', languages TEXT NOT NULL DEFAULT '{}', technologies TEXT NOT NULL DEFAULT '{}',
 preferences TEXT NOT NULL DEFAULT '{}', blocked_companies TEXT NOT NULL DEFAULT '[]', blocked_keywords TEXT NOT NULL DEFAULT '[]',
 approved_answers TEXT NOT NULL DEFAULT '{}', confirmed INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents(
 id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT NOT NULL, category TEXT NOT NULL, original_name TEXT NOT NULL,
 stored_path TEXT NOT NULL UNIQUE, mime_type TEXT NOT NULL, extracted_text TEXT NOT NULL DEFAULT '',
 extraction_status TEXT NOT NULL DEFAULT 'PENDING_CONFIRMATION', verified INTEGER NOT NULL DEFAULT 0,
 document_type TEXT NOT NULL DEFAULT 'OTHER', is_default_resume INTEGER NOT NULL DEFAULT 0,
 file_hash TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY AUTOINCREMENT, external_id TEXT NOT NULL, source TEXT NOT NULL, canonical_url TEXT NOT NULL,
 application_url TEXT NOT NULL, company TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
 location TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '', workplace TEXT NOT NULL DEFAULT 'unknown',
 salary TEXT NOT NULL DEFAULT '', required_languages TEXT NOT NULL DEFAULT '[]', seniority TEXT NOT NULL DEFAULT '',
 required_experience REAL, technologies TEXT NOT NULL DEFAULT '[]', authorization TEXT NOT NULL DEFAULT '',
 published_at TEXT, imported_at TEXT NOT NULL, expires_at TEXT, expired INTEGER NOT NULL DEFAULT 0,
 fingerprint TEXT NOT NULL, score INTEGER, score_band TEXT, score_explanation TEXT NOT NULL DEFAULT '[]',
 hard_reject_reason TEXT, status TEXT NOT NULL DEFAULT 'DISCOVERED', selected_document_id INTEGER,
 is_demo INTEGER NOT NULL DEFAULT 0, compatibility_status TEXT NOT NULL DEFAULT 'UNKNOWN',
 compatibility_detail TEXT NOT NULL DEFAULT '{}', compatibility_checked_at TEXT,
 UNIQUE(source, external_id), UNIQUE(canonical_url), FOREIGN KEY(selected_document_id) REFERENCES documents(id)
);
CREATE INDEX IF NOT EXISTS idx_jobs_status_score ON jobs(status, score DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_fingerprint ON jobs(fingerprint);
CREATE TABLE IF NOT EXISTS applications(
 id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL UNIQUE, state TEXT NOT NULL,
 motivation TEXT NOT NULL DEFAULT '', answers TEXT NOT NULL DEFAULT '[]', missing_information TEXT NOT NULL DEFAULT '[]',
 sensitive_flags TEXT NOT NULL DEFAULT '[]', confidence REAL NOT NULL DEFAULT 0, submission_mode TEXT NOT NULL DEFAULT 'LINK_ONLY',
 selected_resume_document_id INTEGER, selected_cover_letter_document_id INTEGER,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, FOREIGN KEY(job_id) REFERENCES jobs(id),
 FOREIGN KEY(selected_resume_document_id) REFERENCES documents(id),
 FOREIGN KEY(selected_cover_letter_document_id) REFERENCES documents(id)
);
CREATE TABLE IF NOT EXISTS audit_log(
 id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, application_id INTEGER, action TEXT NOT NULL,
 detail TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
 FOREIGN KEY(job_id) REFERENCES jobs(id), FOREIGN KEY(application_id) REFERENCES applications(id)
);
CREATE TABLE IF NOT EXISTS submissions(
 id INTEGER PRIMARY KEY AUTOINCREMENT, application_id INTEGER NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
 adapter TEXT NOT NULL, dry_run INTEGER NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
 receipt TEXT NOT NULL DEFAULT '{}', attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 FOREIGN KEY(application_id) REFERENCES applications(id)
);
CREATE TABLE IF NOT EXISTS source_health(
 source TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, last_run TEXT, last_success TEXT, last_error TEXT,
 consecutive_failures INTEGER NOT NULL DEFAULT 0, circuit_open_until TEXT, imported_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY AUTOINCREMENT, report_date TEXT NOT NULL UNIQUE, body TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assisted_runs(
 id INTEGER PRIMARY KEY AUTOINCREMENT, application_id INTEGER NOT NULL, adapter TEXT NOT NULL,
 target_url TEXT NOT NULL, status TEXT NOT NULL, fields TEXT NOT NULL DEFAULT '[]',
 validation_errors TEXT NOT NULL DEFAULT '[]', conditional_fields TEXT NOT NULL DEFAULT '[]',
 screenshot_path TEXT, browser_session_id TEXT, started_at TEXT NOT NULL, completed_at TEXT,
 selected_resume_document_id INTEGER, selected_resume_filename TEXT, selected_resume_hash TEXT,
 selected_resume_type TEXT, selected_resume_verified INTEGER,
 access_status TEXT, final_url TEXT, page_title TEXT, navigation_status INTEGER,
 page_diagnostics TEXT NOT NULL DEFAULT '{}',
 FOREIGN KEY(application_id) REFERENCES applications(id),
 FOREIGN KEY(selected_resume_document_id) REFERENCES documents(id)
);
CREATE INDEX IF NOT EXISTS idx_assisted_runs_application ON assisted_runs(application_id, id DESC);
"""


def init_db(path: Path | None = None) -> None:
    with transaction(path) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(1, ?)", (now(),))
        db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(2, ?)", (now(),))
        _migrate_v3(db)
        _migrate_v4(db)
        db.execute("INSERT OR IGNORE INTO profile(id, updated_at) VALUES(1, ?)", (now(),))


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in db.execute(f"PRAGMA table_info({table})").fetchall()}


def _migrate_v3(db: sqlite3.Connection) -> None:
    document_columns = _columns(db, "documents")
    for name, declaration in {
        "document_type": "TEXT NOT NULL DEFAULT 'OTHER'",
        "is_default_resume": "INTEGER NOT NULL DEFAULT 0",
        "file_hash": "TEXT NOT NULL DEFAULT ''",
    }.items():
        if name not in document_columns:
            db.execute(f"ALTER TABLE documents ADD COLUMN {name} {declaration}")
    application_columns = _columns(db, "applications")
    for name in ("selected_resume_document_id", "selected_cover_letter_document_id"):
        if name not in application_columns:
            db.execute(f"ALTER TABLE applications ADD COLUMN {name} INTEGER")
    run_columns = _columns(db, "assisted_runs")
    for name, declaration in {
        "selected_resume_document_id": "INTEGER",
        "selected_resume_filename": "TEXT",
        "selected_resume_hash": "TEXT",
        "selected_resume_type": "TEXT",
        "selected_resume_verified": "INTEGER",
    }.items():
        if name not in run_columns:
            db.execute(f"ALTER TABLE assisted_runs ADD COLUMN {name} {declaration}")

    documents = db.execute(
        "SELECT id,label,category,original_name,stored_path,document_type,file_hash FROM documents"
    ).fetchall()
    resume_ids: list[int] = []
    for document in documents:
        text = f"{document['original_name']} {document['label']} {document['category']}".lower()
        doc_type = document["document_type"]
        if doc_type == "OTHER":
            if "personal letter" in text:
                doc_type = "PERSONAL_LETTER"
            elif "cover letter" in text or "motivation letter" in text:
                doc_type = "COVER_LETTER"
            elif "reference" in text:
                doc_type = "REFERENCE_LETTER"
            elif "certificate" in text:
                doc_type = "CERTIFICATE"
            elif any(token in text for token in ("resume", "résumé", "curriculum vitae", "_cv", " cv")):
                doc_type = "RESUME"
        file_hash = document["file_hash"]
        stored = Path(document["stored_path"])
        if not file_hash and stored.is_file():
            file_hash = hashlib.sha256(stored.read_bytes()).hexdigest()
        db.execute(
            "UPDATE documents SET document_type=?,file_hash=? WHERE id=?",
            (doc_type, file_hash, document["id"]),
        )
        if doc_type == "RESUME":
            resume_ids.append(int(document["id"]))
    if resume_ids and not db.execute(
        "SELECT 1 FROM documents WHERE document_type='RESUME' AND is_default_resume=1"
    ).fetchone():
        db.execute("UPDATE documents SET is_default_resume=1 WHERE id=?", (min(resume_ids),))
    db.execute(
        """UPDATE jobs SET selected_document_id=NULL WHERE selected_document_id IS NOT NULL
        AND NOT EXISTS(SELECT 1 FROM documents d WHERE d.id=jobs.selected_document_id
        AND d.document_type='RESUME')"""
    )
    db.execute(
        """UPDATE applications SET selected_resume_document_id=(
          SELECT j.selected_document_id FROM jobs j JOIN documents d ON d.id=j.selected_document_id
          WHERE j.id=applications.job_id AND d.document_type='RESUME'
        ) WHERE selected_resume_document_id IS NULL"""
    )
    db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(3, ?)", (now(),))


def _migrate_v4(db: sqlite3.Connection) -> None:
    for name, declaration in {
        "is_demo": "INTEGER NOT NULL DEFAULT 0",
        "compatibility_status": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
        "compatibility_detail": "TEXT NOT NULL DEFAULT '{}'",
        "compatibility_checked_at": "TEXT",
    }.items():
        if name not in _columns(db, "jobs"):
            db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")
    for name, declaration in {
        "access_status": "TEXT",
        "final_url": "TEXT",
        "page_title": "TEXT",
        "navigation_status": "INTEGER",
        "page_diagnostics": "TEXT NOT NULL DEFAULT '{}'",
    }.items():
        if name not in _columns(db, "assisted_runs"):
            db.execute(f"ALTER TABLE assisted_runs ADD COLUMN {name} {declaration}")
    db.execute(
        """UPDATE jobs SET is_demo=1,compatibility_status='DEMO_BLOCKED'
        WHERE lower(source)='sample' OR lower(application_url) LIKE 'https://example.com/%'
        OR lower(application_url) LIKE 'http://example.com/%'
        OR lower(application_url) LIKE '%.test/%' OR lower(application_url) LIKE 'http://localhost/%'
        OR lower(application_url) LIKE 'https://localhost/%'"""
    )
    db.execute(
        """UPDATE jobs SET compatibility_status='ASSISTED_MANUAL'
        WHERE is_demo=0 AND lower(application_url) LIKE '%jobs.ashbyhq.com%' AND compatibility_status='UNKNOWN'"""
    )
    db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(4, ?)", (now(),))


def rows(query: str, params: tuple = (), path: Path | None = None) -> list[dict]:
    with connect(path) as db:
        return [dict(row) for row in db.execute(query, params).fetchall()]


def one(query: str, params: tuple = (), path: Path | None = None) -> dict | None:
    result = rows(query, params, path)
    return result[0] if result else None


def dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
