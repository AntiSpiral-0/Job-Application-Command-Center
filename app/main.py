from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import secrets
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pypdf import PdfReader

from app.assisted.service import AssistedFillService, default_manager
from app.config import settings
from app.db import init_db, now, one, rows, transaction
from app.documents import DocumentType, file_sha256
from app.domain import State
from app.services import LinkOnlySubmission, daily_report, prepare_application, run_imports, score_all, seed, select_application_resume, update_state

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
scheduler = BackgroundScheduler(timezone="UTC")
assisted_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="assisted-browser")
assisted_manager = default_manager()
assisted_service = AssistedFillService(assisted_manager)


def scheduled_cycle() -> None:
    run_imports(True); score_all(); daily_report()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db(); settings.upload_dir.mkdir(parents=True, exist_ok=True); settings.report_dir.mkdir(parents=True, exist_ok=True)
    if not one("SELECT id FROM jobs LIMIT 1"): seed()
    scheduler.add_job(scheduled_cycle,"interval",minutes=settings.import_minutes,id="import_score_report",replace_existing=True,max_instances=1,coalesce=True)
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)
    assisted_executor.submit(assisted_manager.shutdown).result(timeout=15)
    assisted_executor.shutdown(wait=False)


app = FastAPI(title="Job Application Command Center", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")
templates.env.filters["fromjson"] = json.loads


def csrf(request: Request) -> str:
    token = request.cookies.get("csrf") or secrets.token_urlsafe(24)
    request.state.csrf = token
    return token


def validate_csrf(request: Request, token: str) -> None:
    if not token or not secrets.compare_digest(request.cookies.get("csrf", ""), token): raise HTTPException(403, "Invalid CSRF token")


def page(request: Request, name: str, context: dict):
    token = csrf(request); context.update({"request":request,"csrf":token,"settings":settings})
    response = templates.TemplateResponse(request, name, context); response.set_cookie("csrf",token,httponly=True,samesite="strict")
    return response


@app.get("/health")
def health(): return {"status":"ok","database":str(settings.database_path),"dry_run":settings.dry_run,"kill_switch":settings.kill_switch}


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, q: str = "", status: str = "", source: str = "", show_demo: bool = False):
    clauses=[]; params=[]
    live_exists = bool((one("SELECT COUNT(*) n FROM jobs WHERE is_demo=0") or {"n": 0})["n"])
    if live_exists and not show_demo: clauses.append("is_demo=0")
    if q: clauses.append("(title LIKE ? OR company LIKE ? OR location LIKE ?)"); params += [f"%{q}%"]*3
    if status: clauses.append("status=?"); params.append(status)
    if source: clauses.append("source=?"); params.append(source)
    where = " WHERE "+" AND ".join(clauses) if clauses else ""
    jobs=rows("SELECT * FROM jobs"+where+" ORDER BY score DESC, imported_at DESC LIMIT 100",tuple(params))
    counts={r["status"]:r["n"] for r in rows("SELECT status,COUNT(*) n FROM jobs WHERE is_demo=0 GROUP BY status")}
    report=one("SELECT * FROM reports ORDER BY report_date DESC LIMIT 1")
    return page(request,"dashboard.html",{"jobs":jobs,"counts":counts,"report":json.loads(report["body"]) if report else None,"sources":rows("SELECT * FROM source_health ORDER BY source"),"job_sources":rows("SELECT DISTINCT source FROM jobs ORDER BY source"),"filters":{"q":q,"status":status,"source":source,"show_demo":show_demo},"live_exists":live_exists,"states":[s.value for s in State]})


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(request: Request, job_id: int):
    job=one("SELECT * FROM jobs WHERE id=?",(job_id,))
    if not job: raise HTTPException(404)
    application=one("""SELECT a.*,d.label resume_label,d.original_name resume_filename,
        d.document_type resume_type,d.verified resume_verified,d.file_hash resume_hash
        FROM applications a LEFT JOIN documents d ON d.id=a.selected_resume_document_id
        WHERE a.job_id=?""",(job_id,))
    return page(request,"job.html",{"job":job,"application":application,"resumes":rows("SELECT * FROM documents WHERE document_type='RESUME' ORDER BY is_default_resume DESC,id"),"audit":rows("SELECT * FROM audit_log WHERE job_id=? ORDER BY id DESC",(job_id,)),"submissions":rows("SELECT s.* FROM submissions s JOIN applications a ON a.id=s.application_id WHERE a.job_id=?",(job_id,)),"assisted_runs":rows("SELECT ar.* FROM assisted_runs ar JOIN applications a ON a.id=ar.application_id WHERE a.job_id=? ORDER BY ar.id DESC",(job_id,))})


@app.post("/jobs/{job_id}/prepare")
def prepare_route(request: Request, job_id: int, csrf_token: str=Form(...)):
    validate_csrf(request,csrf_token)
    try: prepare_application(job_id)
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc
    return RedirectResponse(f"/jobs/{job_id}",303)


@app.post("/jobs/{job_id}/state")
def state_route(request: Request, job_id: int, state: str=Form(...), csrf_token: str=Form(...)):
    validate_csrf(request,csrf_token)
    try: update_state(job_id,state)
    except (ValueError,KeyError) as exc: raise HTTPException(400,str(exc)) from exc
    return RedirectResponse(f"/jobs/{job_id}",303)


@app.post("/jobs/{job_id}/link-only")
def link_only(request: Request, job_id: int, csrf_token: str=Form(...)):
    validate_csrf(request,csrf_token)
    try: LinkOnlySubmission().submit(job_id)
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc
    return RedirectResponse(f"/jobs/{job_id}",303)


@app.post("/jobs/{job_id}/fill")
def fill_application(request: Request, job_id: int, csrf_token: str = Form(...)):
    validate_csrf(request, csrf_token)
    if not one("SELECT id FROM applications WHERE job_id=?", (job_id,)):
        prepare_application(job_id)
    try:
        run = assisted_executor.submit(assisted_service.fill_job, job_id).result(timeout=90)
    except Exception as exc:
        raise HTTPException(400, f"Assisted fill stopped safely: {exc}") from exc
    return RedirectResponse(f"/assisted/{run['id']}", 303)


@app.post("/jobs/{job_id}/resume")
def change_selected_resume(
    request: Request,
    job_id: int,
    document_id: int = Form(...),
    csrf_token: str = Form(...),
):
    validate_csrf(request, csrf_token)
    try:
        select_application_resume(job_id, document_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return RedirectResponse(f"/jobs/{job_id}", 303)


@app.get("/assisted/{run_id}", response_class=HTMLResponse)
def assisted_review(request: Request, run_id: int):
    try:
        run = AssistedFillService.get_run(run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return page(request, "assisted_review.html", {"run": run})


@app.get("/assisted/{run_id}/screenshot")
def assisted_screenshot(run_id: int):
    run = AssistedFillService.get_run(run_id)
    if not run.get("screenshot_path"):
        raise HTTPException(404)
    target = Path(run["screenshot_path"]).resolve()
    allowed = settings.screenshot_dir.resolve()
    if allowed not in target.parents or not target.is_file():
        raise HTTPException(404)
    return FileResponse(target, media_type="image/png")


@app.get("/fixtures/{ats}", response_class=HTMLResponse)
def fictional_form_fixture(request: Request, ats: str):
    if ats not in {"greenhouse", "ashby", "generic"}:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "fixture_form.html", {"ats": ats})


@app.post("/jobs/{job_id}/rescore")
def rescore(request: Request, job_id: int, csrf_token: str=Form(...)):
    validate_csrf(request,csrf_token); score_all(); return RedirectResponse(f"/jobs/{job_id}",303)


@app.post("/jobs/{job_id}/block")
def block_company(request: Request, job_id: int, csrf_token: str=Form(...)):
    validate_csrf(request,csrf_token); job=one("SELECT company FROM jobs WHERE id=?",(job_id,)); profile=one("SELECT blocked_companies FROM profile WHERE id=1")
    if not job or not profile:
        raise HTTPException(404)
    values=json.loads(profile["blocked_companies"]); values=sorted(set(values+[job["company"]]))
    with transaction() as db: db.execute("UPDATE profile SET blocked_companies=?,updated_at=? WHERE id=1",(json.dumps(values),now()))
    score_all(); return RedirectResponse(f"/jobs/{job_id}",303)


@app.post("/actions/import")
def import_route(request: Request, csrf_token: str=Form(...), live: bool=Form(False)):
    validate_csrf(request,csrf_token); run_imports(live); score_all(); daily_report(); return RedirectResponse("/",303)


@app.get("/onboarding",response_class=HTMLResponse)
def onboarding(request: Request): return page(request,"onboarding.html",{"profile":one("SELECT * FROM profile WHERE id=1"),"documents":rows("SELECT * FROM documents ORDER BY id DESC"),"document_types":[item.value for item in DocumentType]})


@app.post("/onboarding/profile")
def save_profile(request:Request, csrf_token:str=Form(...), full_name:str=Form(...), email:str=Form(""), phone:str=Form(""), citizenship:str=Form(""), residence_country:str=Form(""), preferred_countries:str=Form(""), excluded_countries:str=Form(""), work_authorizations:str=Form("{}"), languages:str=Form("{}"), technologies:str=Form("{}"), preferences:str=Form("{}"), approved_answers:str=Form("{}"), summary:str=Form(""), confirmed:bool=Form(False)):
    validate_csrf(request,csrf_token)
    try: auth=json.loads(work_authorizations); langs=json.loads(languages); tech=json.loads(technologies); prefs=json.loads(preferences); approved=json.loads(approved_answers)
    except json.JSONDecodeError as exc: raise HTTPException(400,"Rules, languages, technologies, preferences, and approved answers must be valid JSON") from exc
    with transaction() as db: db.execute("""UPDATE profile SET full_name=?,email=?,phone=?,citizenship=?,residence_country=?,summary=?,preferred_countries=?,excluded_countries=?,work_authorizations=?,languages=?,technologies=?,preferences=?,approved_answers=?,confirmed=?,updated_at=? WHERE id=1""",(full_name,email,phone,citizenship,residence_country,summary,json.dumps([x.strip() for x in preferred_countries.split(",") if x.strip()]),json.dumps([x.strip() for x in excluded_countries.split(",") if x.strip()]),json.dumps(auth),json.dumps(langs),json.dumps(tech),json.dumps(prefs),json.dumps(approved),int(confirmed),now()))
    score_all(); return RedirectResponse("/onboarding",303)


def extract_document(path:Path,mime:str)->str:
    if mime=="application/pdf": return "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    if mime=="application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        from docx import Document
        return "\n".join(p.text for p in Document(str(path)).paragraphs)
    return ""


@app.post("/onboarding/documents")
async def upload_document(request:Request, csrf_token:str=Form(...), label:str=Form(...), category:str=Form(...), document_type:str=Form(...), is_default_resume:bool=Form(False), file:UploadFile=File(...)):
    validate_csrf(request,csrf_token); allowed={"application/pdf","application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
    mime=file.content_type or mimetypes.guess_type(file.filename or "")[0]
    if mime not in allowed: raise HTTPException(400,"Only PDF and DOCX files are accepted")
    data=await file.read(5_000_001)
    if len(data)>5_000_000: raise HTTPException(400,"File exceeds the 5 MB limit")
    try: typed=DocumentType(document_type)
    except ValueError as exc: raise HTTPException(400,"Invalid document type") from exc
    if is_default_resume and typed != DocumentType.RESUME: raise HTTPException(400,"Only a résumé can be the default résumé")
    digest=hashlib.sha256(data).hexdigest(); suffix=".pdf" if mime=="application/pdf" else ".docx"; path=settings.upload_dir/f"{digest}{suffix}"
    path.write_bytes(data); extracted=extract_document(path,mime)
    with transaction() as db:
        if is_default_resume: db.execute("UPDATE documents SET is_default_resume=0 WHERE document_type='RESUME'")
        db.execute("INSERT OR IGNORE INTO documents(label,category,original_name,stored_path,mime_type,extracted_text,document_type,is_default_resume,file_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",(label[:100],category[:100],Path(file.filename or "document").name,str(path),mime,extracted,typed.value,int(is_default_resume),digest,now()))
    return RedirectResponse("/onboarding",303)


@app.post("/onboarding/documents/{doc_id}/metadata")
def update_document_metadata(request:Request,doc_id:int,document_type:str=Form(...),is_default_resume:bool=Form(False),csrf_token:str=Form(...)):
    validate_csrf(request,csrf_token)
    try: typed=DocumentType(document_type)
    except ValueError as exc: raise HTTPException(400,"Invalid document type") from exc
    if is_default_resume and typed != DocumentType.RESUME: raise HTTPException(400,"Only a résumé can be the default résumé")
    document=one("SELECT * FROM documents WHERE id=?",(doc_id,))
    if not document: raise HTTPException(404)
    file_hash=file_sha256(document["stored_path"])
    with transaction() as db:
        if is_default_resume: db.execute("UPDATE documents SET is_default_resume=0 WHERE document_type='RESUME'")
        db.execute("UPDATE documents SET document_type=?,is_default_resume=?,file_hash=? WHERE id=?",(typed.value,int(is_default_resume),file_hash,doc_id))
    return RedirectResponse("/onboarding",303)


@app.post("/onboarding/documents/{doc_id}/verify")
def verify_document(request:Request,doc_id:int,csrf_token:str=Form(...)):
    validate_csrf(request,csrf_token)
    with transaction() as db: db.execute("UPDATE documents SET verified=1,extraction_status='CONFIRMED' WHERE id=?",(doc_id,))
    return RedirectResponse("/onboarding",303)


@app.get("/settings",response_class=HTMLResponse)
def settings_page(request:Request): return page(request,"settings.html",{"profile":one("SELECT * FROM profile WHERE id=1"),"sources":rows("SELECT * FROM source_health")})
