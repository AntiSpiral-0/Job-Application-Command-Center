import json
from app.preparation import contains_unsupported_claim, detect_sensitive, prepare

def test_sensitive_detection():
    assert detect_sensitive("Will you require visa sponsorship?")
    assert detect_sensitive("What is your disability status?")
    assert not detect_sensitive("Describe a project")

def test_unknown_authorization_needs_review():
    profile={"technologies":"{}","approved_answers":"{}","work_authorizations":json.dumps({"Sweden":"yes"}),"confirmed":1}
    out=prepare({"title":"Developer","company":"X","description":"","country":"USA"},profile)
    assert out["missing"] and "work authorization" in out["flags"]

def test_unsupported_claim_prevention():
    assert contains_unsupported_claim("I have unrestricted work authorization",{"summary":"developer"})

