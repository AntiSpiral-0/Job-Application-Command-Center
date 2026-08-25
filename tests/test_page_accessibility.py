import pytest

from app.assisted.accessibility import AccessStatus, PageSignals, classify, is_demo_job


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"main_controls": 3}, AccessStatus.FORM_READY),
        ({"apply_actions": 1, "body_text": "Job description"}, AccessStatus.ACTION_REQUIRED),
        ({"body_text": "Sign in to continue"}, AccessStatus.LOGIN_REQUIRED),
        ({"body_text": "Verify you are human with hCaptcha"}, AccessStatus.CAPTCHA_OR_BOT_CHALLENGE),
        ({"embedded_controls": 2, "frame_urls": ["https://embed.invalid/form"]}, AccessStatus.UNSUPPORTED_EMBEDDED_FORM),
        ({"body_text": "This job is no longer available"}, AccessStatus.EXPIRED_POSTING),
        ({"navigation_status": 503}, AccessStatus.NETWORK_FAILURE),
        ({"page_errors": ["Navigation TimeoutError: timed out"]}, AccessStatus.NETWORK_FAILURE),
        ({"navigation_status": 200, "body_text": "Job description only"}, AccessStatus.SAFE_TIMEOUT),
    ],
)
def test_page_classification(changes, expected):
    signals = PageSignals("https://careers.example.invalid/role", **changes)
    assert classify(signals).status == expected


@pytest.mark.parametrize(
    "url,source",
    [
        ("https://example.com/jobs/sample-2/apply", "Other"),
        ("https://jobs.example.test/apply", "Other"),
        ("http://localhost:8000/fixtures/ashby", "Other"),
        ("http://127.0.0.1:8000/fixtures/greenhouse", "Other"),
        ("https://careers.example.invalid/live", "Sample"),
    ],
)
def test_demo_hosts_and_sample_source_are_blocked(url, source):
    assert is_demo_job(url, source)


def test_navigation_success_alone_is_not_fillable():
    result = classify(PageSignals("https://careers.example.invalid/role", navigation_status=200))
    assert result.status == AccessStatus.SAFE_TIMEOUT


def test_job_description_with_apply_action_is_not_a_form():
    result = classify(
        PageSignals(
            "https://board.invalid/job/1",
            navigation_status=200,
            main_controls=0,
            apply_actions=1,
            body_text="Job description and newsletter signup",
        )
    )
    assert result.status == AccessStatus.ACTION_REQUIRED
