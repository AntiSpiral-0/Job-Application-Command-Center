from app.domain import NormalizedJob, State, can_transition, fingerprint

def test_normalization_and_fingerprint():
    job=NormalizedJob("1","x","HTTPS://Example.com/jobs/1/?utm_source=x",""," A &amp; B "," Dev ","<b>Hello</b>").normalized()
    assert job.direct_url=="https://example.com/jobs/1"
    assert job.company=="A & B" and job.description=="Hello"
    assert fingerprint("A","B","C","D")==fingerprint(" a "," b "," c "," d ")

def test_state_transitions():
    assert can_transition(State.SHORTLISTED,State.PREPARED)
    assert not can_transition(State.DISCOVERED,State.SUBMITTED)
