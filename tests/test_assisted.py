from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.assisted.adapters import AshbyAdapter, GenericFormAdapter, GreenhouseAdapter, adapter_for
from app.assisted.models import DetectedField, FieldKind, FieldStatus
from app.assisted.resolver import AnswerResolver
from app.assisted.session import BrowserSessionManager
from app.assisted.service import AssistedFillService
from app.config import settings
from app.db import now, one, transaction
from app.documents import file_sha256
from app.scoring import choose_cv
from app.services import prepare_application

FORM = b"""<!doctype html><html><body>
<h1>Fictional application - never submitted</h1>
<form id=\"application_form\" data-testid=\"application-form\" onsubmit=\"event.preventDefault()\">
<div class=\"field\"><label for=\"first_name\">First name *</label><input id=\"first_name\" name=\"first_name\" required></div>
<div class=\"field\"><label for=\"last_name\">Last name *</label><input id=\"last_name\" name=\"last_name\" required></div>
<div class=\"field\"><label for=\"email\">Email *</label><input id=\"email\" name=\"email\" type=\"email\" required></div>
<div class=\"field\"><label for=\"country\">Country *</label><select id=\"country\" name=\"country\" required><option value=\"\">Choose</option><option>Sweden</option><option>Tunisia</option></select></div>
<div class=\"field\"><label for=\"resume\">Resume / CV *</label><input id=\"resume\" name=\"resume\" type=\"file\" required></div>
<fieldset><legend>Availability *</legend><label for=\"yes\"><input id=\"yes\" type=\"radio\" name=\"availability\" value=\"Yes\" required>Yes</label><label for=\"no\"><input id=\"no\" type=\"radio\" name=\"availability\" value=\"No\">No</label></fieldset>
<label for=\"updates\"><input id=\"updates\" name=\"updates\" type=\"checkbox\">Send updates</label>
<div class=\"field\"><label for=\"sponsorship\">Visa sponsorship required? *</label><select id=\"sponsorship\" name=\"sponsorship\" required onchange=\"document.getElementById('visa').style.display=this.value==='Yes'?'block':'none'\"><option value=\"\">Choose</option><option>Yes</option><option>No</option></select></div>
<div class=\"field\" id=\"visa\" style=\"display:none\"><label for=\"visa_type\">Visa type *</label><input id=\"visa_type\" name=\"visa_type\" required></div>
<div class=\"field\"><label for=\"gender\">Gender</label><select id=\"gender\" name=\"gender\"><option value=\"\">Choose</option><option>Woman</option><option>Man</option></select></div>
<button type=\"button\" id=\"submit\">Submit disabled</button>
</form></body></html>"""


class FixtureHandler(BaseHTTPRequestHandler):
    post_count = 0

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(FORM)

    def do_POST(self):  # noqa: N802
        type(self).post_count += 1
        self.send_response(500)
        self.end_headers()

    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module")
def form_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)


@pytest.fixture()
def fictional_profile():
    return {
        "confirmed": 1,
        "full_name": "Ada Example",
        "email": "ada@example.invalid",
        "phone": "+46 000 000 000",
        "residence_country": "Sweden",
        "preferences": json.dumps(
            {
                "city": "Test City",
                "linkedin_url": "https://example.invalid/ada",
                "education_school": "Example University",
            }
        ),
        "approved_answers": json.dumps(
            {
                "availability": "Yes",
                "updates": False,
                "sponsorship": "Yes",
            }
        ),
        "work_authorizations": json.dumps({"Sweden": "fictional test authorization"}),
    }


def test_resolver_requires_confirmed_profile():
    field = DetectedField("email", "#email", "Email", FieldKind.TEXT, required=True)
    assert AnswerResolver({"confirmed": 0, "email": "hidden@example.invalid"}, None).resolve(field).value is None


def test_sensitive_answer_requires_exact_approval(fictional_profile):
    field = DetectedField("citizenship", "#citizenship", "Citizenship", FieldKind.SELECT, sensitive=True)
    answer = AnswerResolver(fictional_profile, None).resolve(field)
    assert answer.value is None and answer.sensitive


def test_adapter_selection():
    assert isinstance(adapter_for("https://boards.greenhouse.io/example/jobs/1"), GreenhouseAdapter)
    assert isinstance(adapter_for("https://jobs.ashbyhq.com/example/1"), AshbyAdapter)
    assert isinstance(adapter_for("https://careers.example.invalid/apply"), GenericFormAdapter)


@pytest.mark.parametrize("adapter_cls", [GreenhouseAdapter, AshbyAdapter, GenericFormAdapter])
def test_assisted_fill_readback_upload_conditional_and_no_submit(
    form_server, tmp_path: Path, fictional_profile, adapter_cls
):
    cv = tmp_path / "fictional-cv.pdf"
    cv.write_bytes(b"%PDF-1.4\n% fictional test document\n")
    document = {"id": 41, "verified": 1, "stored_path": str(cv), "original_name": cv.name, "document_type": "RESUME", "file_hash": file_sha256(cv), "mime_type": "application/pdf"}
    manager = BrowserSessionManager(headless=True, timeout_ms=10_000)
    try:
        session = manager.open(form_server)
        screenshot = tmp_path / f"{adapter_cls.name}.png"
        result = adapter_cls().fill(
            session.page,
            AnswerResolver(fictional_profile, document, expected_resume_id=41),
            screenshot,
            session.id,
        )
        by_key = {field.key: field for field in result.fields}
        assert by_key["first_name"].actual == "Ada"
        assert by_key["last_name"].actual == "Example"
        assert by_key["country"].actual == "Sweden"
        assert by_key["resume"].status == FieldStatus.UPLOAD_VERIFIED
        assert by_key["resume"].actual == "fictional-cv.pdf"
        assert by_key["availability"].actual == "Yes"
        assert by_key["gender"].status == FieldStatus.BLOCKED_SENSITIVE
        assert "Visa type *" in result.conditional_fields
        assert any("visa_type" in error for error in result.validation_errors)
        assert result.needs_review and screenshot.is_file()
        assert FixtureHandler.post_count == 0
    finally:
        manager.shutdown()


def test_dropdown_never_selects_approximate_value(form_server, tmp_path: Path, fictional_profile):
    fictional_profile["residence_country"] = "Kingdom of Sweden"
    manager = BrowserSessionManager(headless=True, timeout_ms=10_000)
    try:
        session = manager.open(form_server)
        result = GenericFormAdapter().fill(
            session.page,
            AnswerResolver(fictional_profile, None),
            tmp_path / "dropdown.png",
            session.id,
        )
        country = next(field for field in result.fields if field.key == "country")
        assert country.status == FieldStatus.OPTION_NOT_FOUND
        assert country.actual is None
        assert session.page.locator("#country").input_value() == ""
    finally:
        manager.shutdown()


def test_session_rejects_unsafe_urls():
    manager = BrowserSessionManager(headless=True, timeout_ms=1_000)
    with pytest.raises(ValueError):
        manager.open("file:///etc/passwd")


def test_service_persists_detailed_audit_and_never_submission(
    database, form_server, tmp_path: Path, fictional_profile
):
    cv = tmp_path / "service-fictional-cv.pdf"
    cv.write_bytes(b"%PDF-1.4\n% fictional service test\n")
    previous_screenshots = settings.screenshot_dir
    object.__setattr__(settings, "screenshot_dir", tmp_path / "screenshots")
    with transaction(database) as db:
        db.execute(
            """UPDATE profile SET full_name=?,email=?,phone=?,residence_country=?,preferences=?,
            approved_answers=?,work_authorizations=?,confirmed=1,updated_at=? WHERE id=1""",
            (
                fictional_profile["full_name"],
                fictional_profile["email"],
                fictional_profile["phone"],
                fictional_profile["residence_country"],
                fictional_profile["preferences"],
                fictional_profile["approved_answers"],
                fictional_profile["work_authorizations"],
                now(),
            ),
        )
        document_id = db.execute(
            """INSERT INTO documents(label,category,original_name,stored_path,mime_type,verified,
            document_type,file_hash,created_at) VALUES(?,?,?,?,?,1,'RESUME',?,?)""",
            ("Fictional CV", "test", cv.name, str(cv), "application/pdf", file_sha256(cv), now()),
        ).lastrowid
        job_id = db.execute(
            """INSERT INTO jobs(external_id,source,canonical_url,application_url,company,title,
            description,imported_at,fingerprint,status,selected_document_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "assisted-test",
                "Test",
                "https://careers.example.invalid/assisted-test",
                "https://careers.example.invalid/assisted-test",
                "Fictional Co",
                "Fictional Developer",
                "Testing only",
                now(),
                "assisted-test-fingerprint",
                "PREPARED",
                document_id,
            ),
        ).lastrowid
        application_id = db.execute(
            """INSERT INTO applications(job_id,state,selected_resume_document_id,created_at,updated_at)
            VALUES(?,?,?,?,?)""",
            (job_id, "PREPARED", document_id, now(), now()),
        ).lastrowid
    assert job_id and application_id
    manager = BrowserSessionManager(headless=True, timeout_ms=10_000)
    try:
        run = AssistedFillService(manager).fill_job(job_id, url_override=form_server)
        assert run["status"] == "NEEDS_REVIEW"
        assert Path(run["screenshot_path"]).is_file()
        assert any(field["status"] == "UPLOAD_VERIFIED" for field in run["fields"])
        audit = one("SELECT * FROM audit_log WHERE action='ASSISTED_FORM_FILLED'", path=database)
        audit_detail = json.loads(audit["detail"])
        assert audit_detail["submitted"] is False
        assert audit_detail["selected_resume_document_id"] == document_id
        assert audit_detail["selected_resume_filename"] == cv.name
        assert audit_detail["selected_resume_hash"] == file_sha256(cv)
        assert run["selected_resume_document_id"] == document_id
        assert run["selected_resume_filename"] == cv.name
        assert run["selected_resume_hash"] == file_sha256(cv)
        assert one("SELECT COUNT(*) n FROM submissions", path=database)["n"] == 0
        assert one("SELECT state FROM applications WHERE id=?", (application_id,), database)["state"] == "NEEDS_REVIEW"
    finally:
        manager.shutdown()
        object.__setattr__(settings, "screenshot_dir", previous_screenshots)


def typed_document(path: Path, document_id: int, document_type: str, verified: int = 1, label: str = "Document"):
    return {
        "id": document_id,
        "label": label,
        "category": "test",
        "original_name": path.name,
        "stored_path": str(path),
        "mime_type": "application/pdf",
        "verified": verified,
        "document_type": document_type,
        "is_default_resume": 0,
        "file_hash": file_sha256(path),
    }


def resume_field() -> DetectedField:
    from app.assisted.models import FilePurpose

    return DetectedField(
        "resume",
        "#resume",
        "CV / Resume",
        FieldKind.FILE,
        required=True,
        file_purpose=FilePurpose.RESUME,
    )


def cover_letter_field() -> DetectedField:
    from app.assisted.models import FilePurpose

    return DetectedField(
        "cover_letter",
        "#cover_letter",
        "Cover Letter",
        FieldKind.FILE,
        file_purpose=FilePurpose.COVER_LETTER,
    )


@pytest.mark.parametrize("letter_first", [True, False])
def test_personal_letter_order_never_affects_resume_selection(tmp_path: Path, letter_first: bool):
    resume = tmp_path / "resume.pdf"; resume.write_bytes(b"resume")
    letter = tmp_path / "personal-letter.pdf"; letter.write_bytes(b"letter")
    resume_doc = typed_document(resume, 20 if letter_first else 10, "RESUME", label="Duplicate")
    letter_doc = typed_document(letter, 10 if letter_first else 20, "PERSONAL_LETTER", label="Duplicate")
    documents = [letter_doc, resume_doc] if letter_first else [resume_doc, letter_doc]
    assert choose_cv({"title": "Developer", "description": ""}, documents)["id"] == resume_doc["id"]


def test_no_verified_resume_has_no_fallback(tmp_path: Path):
    letter = tmp_path / "letter.pdf"; letter.write_bytes(b"letter")
    documents = [typed_document(letter, 1, "PERSONAL_LETTER")]
    assert choose_cv({"title": "Developer", "description": ""}, documents) is None


@pytest.mark.parametrize(
    ("document_factory", "expected_message"),
    [
        (lambda _path: None, "does not exist"),
        (lambda path: typed_document(path, 7, "RESUME", verified=0), "not verified"),
        (lambda path: typed_document(path, 7, "PERSONAL_LETTER"), "not an allowed type"),
    ],
)
def test_invalid_selected_resume_fails_closed(tmp_path: Path, document_factory, expected_message):
    path = tmp_path / "candidate.pdf"; path.write_bytes(b"candidate")
    document = document_factory(path)
    answer = AnswerResolver({}, document, expected_resume_id=7).resolve(resume_field())
    assert answer.value is None
    assert expected_message in answer.validation_message


def test_missing_selected_resume_id_fails_closed(tmp_path: Path):
    path = tmp_path / "resume.pdf"; path.write_bytes(b"resume")
    document = typed_document(path, 3, "RESUME")
    answer = AnswerResolver({}, document, expected_resume_id=None).resolve(resume_field())
    assert answer.value is None and "No document ID" in answer.validation_message


def test_resume_hash_mismatch_fails_closed(tmp_path: Path):
    path = tmp_path / "resume.pdf"; path.write_bytes(b"original")
    document = typed_document(path, 8, "RESUME")
    path.write_bytes(b"tampered")
    answer = AnswerResolver({}, document, expected_resume_id=8).resolve(resume_field())
    assert answer.value is None and "hash does not match" in answer.validation_message


def test_resume_id_must_match_even_with_duplicate_labels(tmp_path: Path):
    first = tmp_path / "first.pdf"; first.write_bytes(b"first")
    second = tmp_path / "second.pdf"; second.write_bytes(b"second")
    selected = typed_document(second, 12, "RESUME", label="Same label")
    _other = typed_document(first, 11, "RESUME", label="Same label")
    answer = AnswerResolver({}, selected, expected_resume_id=12).resolve(resume_field())
    assert answer.document_id == 12 and answer.value == "second.pdf"
    mismatch = AnswerResolver({}, selected, expected_resume_id=11).resolve(resume_field())
    assert mismatch.value is None and "ID mismatch" in mismatch.validation_message


def test_resume_and_cover_letter_fields_are_separate(tmp_path: Path):
    resume = tmp_path / "resume.pdf"; resume.write_bytes(b"resume")
    letter = tmp_path / "cover.pdf"; letter.write_bytes(b"cover")
    resume_doc = typed_document(resume, 1, "RESUME")
    letter_doc = typed_document(letter, 2, "COVER_LETTER")
    resolver = AnswerResolver(
        {}, resume_doc, expected_resume_id=1,
        selected_cover_letter=letter_doc, expected_cover_letter_id=2,
    )
    assert resolver.resolve(resume_field()).document_id == 1
    assert resolver.resolve(cover_letter_field()).document_id == 2
    wrong = AnswerResolver({}, letter_doc, expected_resume_id=2).resolve(resume_field())
    assert wrong.value is None


def test_personal_letter_is_never_uploaded_to_resume_control(
    form_server, tmp_path: Path, fictional_profile
):
    letter = tmp_path / "Personal Letter.pdf"; letter.write_bytes(b"personal letter")
    letter_doc = typed_document(letter, 44, "PERSONAL_LETTER")
    manager = BrowserSessionManager(headless=True, timeout_ms=10_000)
    try:
        session = manager.open(form_server)
        result = GenericFormAdapter().fill(
            session.page,
            AnswerResolver(fictional_profile, letter_doc, expected_resume_id=44),
            tmp_path / "blocked-letter.png",
            session.id,
        )
        resume_result = next(field for field in result.fields if field.key == "resume")
        assert resume_result.status == FieldStatus.NEEDS_REVIEW
        assert "PERSONAL_LETTER" in resume_result.message
        assert resume_result.actual is None
        assert session.page.locator("#resume").evaluate("el => el.files.length") == 0
        assert FixtureHandler.post_count == 0
    finally:
        manager.shutdown()


def test_exact_observed_failure_uploads_explicit_resume_not_later_personal_letter(
    database, form_server, tmp_path: Path, fictional_profile
):
    resume = tmp_path / "fictional_resume.pdf"; resume.write_bytes(b"exact resume")
    letter = tmp_path / "Personal Letter.pdf"; letter.write_bytes(b"exact personal letter")
    previous_screenshots = settings.screenshot_dir
    object.__setattr__(settings, "screenshot_dir", tmp_path / "regression-shots")
    with transaction(database) as db:
        db.execute(
            "UPDATE profile SET full_name=?,email=?,residence_country=?,confirmed=1,updated_at=? WHERE id=1",
            ("Ada Example", "ada@example.invalid", "Sweden", now()),
        )
        resume_id = db.execute(
            """INSERT INTO documents(label,category,original_name,stored_path,mime_type,verified,
            document_type,file_hash,created_at) VALUES('Full-stack CV','dev',?,?,?,1,'RESUME',?,?)""",
            (resume.name, str(resume), "application/pdf", file_sha256(resume), now()),
        ).lastrowid
        letter_id = db.execute(
            """INSERT INTO documents(label,category,original_name,stored_path,mime_type,verified,
            document_type,file_hash,created_at) VALUES('Full-stack CV','dev',?,?,?,1,'PERSONAL_LETTER',?,?)""",
            (letter.name, str(letter), "application/pdf", file_sha256(letter), now()),
        ).lastrowid
        job_id = db.execute(
            """INSERT INTO jobs(external_id,source,canonical_url,application_url,company,title,
            description,imported_at,fingerprint,status) VALUES(?,?,?,?,?,?,?,?,?,'SHORTLISTED')""",
            ("wrong-doc-regression", "Test", "https://careers.example.invalid/wrong-doc", "https://careers.example.invalid/wrong-doc", "Fictional", "Developer", "", now(), "wrong-doc-regression"),
        ).lastrowid
    assert resume_id and letter_id and job_id and letter_id > resume_id
    application = prepare_application(job_id, selected_resume_document_id=resume_id)
    assert application["selected_resume_document_id"] == resume_id
    manager = BrowserSessionManager(headless=True, timeout_ms=10_000)
    try:
        run = AssistedFillService(manager).fill_job(job_id, url_override=form_server)
        uploaded = next(field for field in run["fields"] if field["file_purpose"] == "RESUME")
        assert uploaded["status"] == "UPLOAD_VERIFIED"
        assert uploaded["document_id"] == resume_id
        assert uploaded["intended"] == resume.name
        assert uploaded["actual"] == resume.name
        assert uploaded["file_hash"] == file_sha256(resume)
        assert letter.name not in {uploaded["intended"], uploaded["actual"]}
        assert run["selected_resume_document_id"] == resume_id
        assert run["selected_resume_filename"] == resume.name
    finally:
        manager.shutdown()
        object.__setattr__(settings, "screenshot_dir", previous_screenshots)


def test_preparation_without_verified_resume_stores_no_arbitrary_document(database, tmp_path: Path):
    letter = tmp_path / "only-letter.pdf"; letter.write_bytes(b"letter")
    with transaction(database) as db:
        db.execute(
            """INSERT INTO documents(label,category,original_name,stored_path,mime_type,verified,
            document_type,file_hash,created_at) VALUES(?,?,?,?,?,1,'PERSONAL_LETTER',?,?)""",
            ("Document", "general", letter.name, str(letter), "application/pdf", file_sha256(letter), now()),
        )
        job_id = db.execute(
            """INSERT INTO jobs(external_id,source,canonical_url,application_url,company,title,
            description,imported_at,fingerprint,status) VALUES(?,?,?,?,?,?,?,?,?,'SHORTLISTED')""",
            ("no-resume", "Test", "https://example.invalid/no-resume", "https://example.invalid/no-resume", "Fictional", "Developer", "", now(), "no-resume"),
        ).lastrowid
    application = prepare_application(job_id)
    assert application["selected_resume_document_id"] is None
    assert application["state"] == "NEEDS_REVIEW"
    assert "verified document explicitly classified as RESUME" in application["missing_information"]
