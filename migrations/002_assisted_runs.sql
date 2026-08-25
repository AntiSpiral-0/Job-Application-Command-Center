CREATE TABLE IF NOT EXISTS assisted_runs(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 application_id INTEGER NOT NULL,
 adapter TEXT NOT NULL,
 target_url TEXT NOT NULL,
 status TEXT NOT NULL,
 fields TEXT NOT NULL DEFAULT '[]',
 validation_errors TEXT NOT NULL DEFAULT '[]',
 conditional_fields TEXT NOT NULL DEFAULT '[]',
 screenshot_path TEXT,
 browser_session_id TEXT,
 started_at TEXT NOT NULL,
 completed_at TEXT,
 FOREIGN KEY(application_id) REFERENCES applications(id)
);
CREATE INDEX IF NOT EXISTS idx_assisted_runs_application ON assisted_runs(application_id, id DESC);
INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (2, CURRENT_TIMESTAMP);
