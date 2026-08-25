from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def truthy(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_path: Path = Path(os.getenv("DATABASE_PATH", "data/job_command_center.db"))
    app_secret: str = os.getenv("APP_SECRET", "local-development-only-change-me")
    dry_run: bool = truthy(os.getenv("DRY_RUN"), True)
    kill_switch: bool = truthy(os.getenv("SUBMISSION_KILL_SWITCH"), True)
    automatic_submission: bool = truthy(os.getenv("AUTOMATIC_SUBMISSION"), False)
    prepare_limit: int = int(os.getenv("PREPARE_DAILY_LIMIT", "30"))
    submit_limit: int = int(os.getenv("SUBMIT_DAILY_LIMIT", "15"))
    import_minutes: int = int(os.getenv("IMPORT_INTERVAL_MINUTES", "60"))
    strong_threshold: int = int(os.getenv("STRONG_MATCH_THRESHOLD", "80"))
    viable_threshold: int = int(os.getenv("VIABLE_THRESHOLD", "65"))
    review_threshold: int = int(os.getenv("REVIEW_THRESHOLD", "50"))
    upload_dir: Path = Path("data/uploads")
    report_dir: Path = Path("data/reports")
    assisted_headless: bool = truthy(os.getenv("ASSISTED_BROWSER_HEADLESS"), False)
    assisted_timeout_ms: int = int(os.getenv("ASSISTED_BROWSER_TIMEOUT_MS", "20000"))
    screenshot_dir: Path = Path(os.getenv("ASSISTED_SCREENSHOT_DIR", "data/assisted/screenshots"))
    browser_profile_dir: Path = Path(os.getenv("ASSISTED_BROWSER_PROFILE_DIR", "data/browser-profile"))


settings = Settings()
