from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from playwright.sync_api import Frame, Page

from app.assisted.adapters import adapter_for
from app.assisted.accessibility import (
    AccessStatus,
    follow_apply_action,
    inspect_page,
    is_demo_job,
    supported_application_frame,
)
from app.assisted.models import FillResult
from app.assisted.resolver import AnswerResolver
from app.assisted.session import BrowserSessionManager
from app.config import settings
from app.db import dumps, now, one, transaction


class AssistedFillService:
    def __init__(self, manager: BrowserSessionManager) -> None:
        self.manager = manager

    def fill_job(self, job_id: int, *, url_override: str | None = None) -> dict[str, Any]:
        job = one("SELECT * FROM jobs WHERE id=?", (job_id,))
        application = one("SELECT * FROM applications WHERE job_id=?", (job_id,))
        profile = one("SELECT * FROM profile WHERE id=1")
        if not job or not application or not profile:
            raise ValueError("Prepare the application and candidate profile before assisted filling")
        test_override = bool(url_override and job["source"] == "Test")
        if not test_override and (job.get("is_demo") or is_demo_job(job["application_url"], job["source"])):
            raise ValueError("DEMO jobs are non-actionable and cannot be assisted-filled")
        if job["expired"] or job["hard_reject_reason"]:
            raise ValueError("Expired or hard-rejected jobs cannot be assisted-filled")
        resume_id = application.get("selected_resume_document_id")
        resume = one("SELECT * FROM documents WHERE id=?", (resume_id,)) if resume_id else None
        cover_id = application.get("selected_cover_letter_document_id")
        cover_letter = one("SELECT * FROM documents WHERE id=?", (cover_id,)) if cover_id else None
        target_url = url_override or job["application_url"]
        with transaction() as db:
            cursor = db.execute(
                """INSERT INTO assisted_runs(application_id,adapter,target_url,status,started_at,
                selected_resume_document_id,selected_resume_filename,selected_resume_hash,
                selected_resume_type,selected_resume_verified)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    application["id"], "detecting", target_url, "RUNNING", now(), resume_id,
                    resume["original_name"] if resume else None,
                    resume["file_hash"] if resume else None,
                    resume["document_type"] if resume else None,
                    int(bool(resume["verified"])) if resume else None,
                ),
            )
            run_id = cursor.lastrowid
            if run_id is None:
                raise RuntimeError("Could not create assisted fill audit record")
        try:
            session = self.manager.open(target_url)
            adapter = adapter_for(target_url, session.page)
            try:
                adapter.wait_until_ready(session.page)
            except Exception as ready_error:
                session.signals.page_errors.append(f"{type(ready_error).__name__}: {ready_error}"[:500])
            diagnostic = inspect_page(session.page, session.signals)
            if test_override and diagnostic.main_controls:
                diagnostic.status = AccessStatus.FORM_READY
                diagnostic.reason = "Local fixture controls detected through an explicit test-only override."
            for _ in range(2):
                if diagnostic.status != AccessStatus.ACTION_REQUIRED or not follow_apply_action(session.page):
                    break
                adapter = adapter_for(session.page.url, session.page)
                try:
                    adapter.wait_until_ready(session.page)
                except Exception as transition_error:
                    session.signals.page_errors.append(
                        f"Post-Apply {type(transition_error).__name__}: {transition_error}"[:500]
                    )
                diagnostic = inspect_page(session.page, session.signals)
            fill_scope: Page | Frame = session.page
            if diagnostic.status == AccessStatus.UNSUPPORTED_EMBEDDED_FORM:
                application_frame = supported_application_frame(session.page)
                if application_frame is not None:
                    fill_scope = application_frame
                    adapter = adapter_for(application_frame.url, session.page)
                    diagnostic.status = AccessStatus.FORM_READY
                    diagnostic.reason = "A supported ATS application form was detected in an embedded frame."
            screenshot = settings.screenshot_dir / f"assisted-{run_id}.png"
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            if diagnostic.status != AccessStatus.FORM_READY:
                session.page.screenshot(path=str(screenshot), full_page=True)
                diagnostic.screenshot_path = str(screenshot)
                self._save_access_limitation(run_id, job_id, application["id"], adapter.name, session.id, diagnostic)
                return self.get_run(run_id)
            resolver = AnswerResolver(
                profile,
                resume,
                expected_resume_id=resume_id,
                selected_cover_letter=cover_letter,
                expected_cover_letter_id=cover_id,
            )
            result = adapter.fill(fill_scope, resolver, screenshot, session.id)
            self._save_success(run_id, job_id, application["id"], result)
        except Exception as exc:
            message = str(exc).strip() or repr(exc) or type(exc).__name__
            with transaction() as db:
                db.execute(
                    "UPDATE assisted_runs SET status='FAILED',validation_errors=?,completed_at=? WHERE id=?",
                    (dumps([f"{type(exc).__name__}: {message}"]), now(), run_id),
                )
                db.execute(
                    "INSERT INTO audit_log(job_id,application_id,action,detail,created_at) VALUES(?,?,?,?,?)",
                    (job_id, application["id"], "ASSISTED_FILL_FAILED", dumps({"run_id": run_id, "error_type": type(exc).__name__, "message": message}), now()),
                )
            return self.get_run(run_id)
        return self.get_run(run_id)

    @staticmethod
    def _save_access_limitation(run_id: int, job_id: int, application_id: int, adapter: str, session_id: str, diagnostic) -> None:
        detail = diagnostic.dict()
        compatibility = "EXPIRED" if diagnostic.status == AccessStatus.EXPIRED_POSTING else "ASSISTED_MANUAL"
        with transaction() as db:
            db.execute(
                """UPDATE assisted_runs SET adapter=?,status='ASSISTED_MANUAL',access_status=?,final_url=?,
                page_title=?,navigation_status=?,page_diagnostics=?,validation_errors=?,screenshot_path=?,
                browser_session_id=?,completed_at=? WHERE id=?""",
                (adapter, diagnostic.status, diagnostic.final_url, diagnostic.title,
                 diagnostic.navigation_status, dumps(detail), dumps([diagnostic.reason]),
                 diagnostic.screenshot_path, session_id, now(), run_id),
            )
            db.execute(
                "UPDATE jobs SET compatibility_status=?,compatibility_detail=?,compatibility_checked_at=? WHERE id=?",
                (compatibility, dumps(detail), now(), job_id),
            )
            db.execute(
                "INSERT INTO audit_log(job_id,application_id,action,detail,created_at) VALUES(?,?,?,?,?)",
                (job_id, application_id, "APPLICATION_ACCESS_LIMITED", dumps({"run_id": run_id, **detail, "submitted": False}), now()),
            )

    def _save_success(self, run_id: int, job_id: int, application_id: int, result: FillResult) -> None:
        status = "NEEDS_REVIEW" if result.needs_review else "FILLED_FOR_REVIEW"
        field_dicts = [field.dict() for field in result.fields]
        resume_field = next(
            (field for field in field_dicts if field.get("file_purpose") == "RESUME"),
            None,
        )
        with transaction() as db:
            db.execute(
                """UPDATE assisted_runs SET adapter=?,target_url=?,status=?,fields=?,validation_errors=?,
                conditional_fields=?,screenshot_path=?,browser_session_id=?,completed_at=? WHERE id=?""",
                (
                    result.adapter,
                    result.target_url,
                    status,
                    dumps(field_dicts),
                    dumps(result.validation_errors),
                    dumps(result.conditional_fields),
                    result.screenshot_path,
                    result.session_id,
                    now(),
                    run_id,
                ),
            )
            db.execute(
                "UPDATE jobs SET status='NEEDS_REVIEW' WHERE id=?",
                (job_id,),
            )
            db.execute(
                "UPDATE jobs SET compatibility_status='ASSISTED_SUPPORTED',compatibility_checked_at=? WHERE id=?",
                (now(), job_id),
            )
            db.execute(
                "UPDATE applications SET state='NEEDS_REVIEW',updated_at=? WHERE id=?",
                (now(), application_id),
            )
            db.execute(
                "INSERT INTO audit_log(job_id,application_id,action,detail,created_at) VALUES(?,?,?,?,?)",
                (
                    job_id,
                    application_id,
                    "ASSISTED_FORM_FILLED",
                    dumps(
                        {
                            "run_id": run_id,
                            "adapter": result.adapter,
                            "status": status,
                            "field_count": len(result.fields),
                            "verified_count": sum(
                                field["status"] in {"VERIFIED", "UPLOAD_VERIFIED"}
                                for field in field_dicts
                            ),
                            "browser_left_open": True,
                            "submitted": False,
                            "selected_resume_document_id": (
                                resume_field.get("document_id") if resume_field else None
                            ),
                            "selected_resume_filename": (
                                resume_field.get("actual") if resume_field else None
                            ),
                            "selected_resume_hash": (
                                resume_field.get("file_hash") if resume_field else None
                            ),
                        }
                    ),
                    now(),
                ),
            )

    @staticmethod
    def get_run(run_id: int) -> dict[str, Any]:
        result = one(
            """SELECT ar.*,a.job_id,j.title,j.company FROM assisted_runs ar
            JOIN applications a ON a.id=ar.application_id JOIN jobs j ON j.id=a.job_id
            WHERE ar.id=?""",
            (run_id,),
        )
        if not result:
            raise ValueError("Assisted fill run not found")
        for key in ("fields", "validation_errors", "conditional_fields", "page_diagnostics"):
            result[key] = json.loads(result[key])
        return result


def default_manager() -> BrowserSessionManager:
    return BrowserSessionManager(
        headless=settings.assisted_headless,
        timeout_ms=settings.assisted_timeout_ms,
        profile_dir=Path(settings.browser_profile_dir),
    )
