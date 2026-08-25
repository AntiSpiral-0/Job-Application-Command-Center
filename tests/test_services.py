import pytest

from app.db import one
from app.services import LinkOnlySubmission, import_jobs, prepare_application, submission_guard
from app.sources import SampleSource

def test_import_idempotency_and_link_receipt(database):
    first=import_jobs(SampleSource()); second=import_jobs(SampleSource())
    assert first["imported"]==5 and second["imported"]==0 and second["duplicates"]==5
    job=one("SELECT * FROM jobs LIMIT 1",path=database)
    assert job["is_demo"] == 1 and job["compatibility_status"] == "DEMO_BLOCKED"
    with pytest.raises(ValueError, match="DEMO"):
        prepare_application(job["id"])
    with pytest.raises(ValueError, match="not prepared"):
        LinkOnlySubmission().submit(job["id"])

def test_submission_guard_defaults_closed(database):
    import_jobs(SampleSource()); job=one("SELECT * FROM jobs LIMIT 1",path=database)
    allowed,blockers=submission_guard(job["id"])
    assert not allowed and any("not prepared" in x for x in blockers)
