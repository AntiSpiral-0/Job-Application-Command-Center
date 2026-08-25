ALTER TABLE jobs ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN compatibility_status TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE jobs ADD COLUMN compatibility_detail TEXT NOT NULL DEFAULT '{}';
ALTER TABLE jobs ADD COLUMN compatibility_checked_at TEXT;
ALTER TABLE assisted_runs ADD COLUMN access_status TEXT;
ALTER TABLE assisted_runs ADD COLUMN final_url TEXT;
ALTER TABLE assisted_runs ADD COLUMN page_title TEXT;
ALTER TABLE assisted_runs ADD COLUMN navigation_status INTEGER;
ALTER TABLE assisted_runs ADD COLUMN page_diagnostics TEXT NOT NULL DEFAULT '{}';
