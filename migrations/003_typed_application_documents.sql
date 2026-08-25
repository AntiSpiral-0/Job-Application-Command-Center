-- SQLite migration 003 is applied programmatically by app.db._migrate_v3 so existing
-- files can be classified and SHA-256 hashes can be calculated safely.
ALTER TABLE documents ADD COLUMN document_type TEXT NOT NULL DEFAULT 'OTHER';
ALTER TABLE documents ADD COLUMN is_default_resume INTEGER NOT NULL DEFAULT 0;
ALTER TABLE documents ADD COLUMN file_hash TEXT NOT NULL DEFAULT '';
ALTER TABLE applications ADD COLUMN selected_resume_document_id INTEGER;
ALTER TABLE applications ADD COLUMN selected_cover_letter_document_id INTEGER;
ALTER TABLE assisted_runs ADD COLUMN selected_resume_document_id INTEGER;
ALTER TABLE assisted_runs ADD COLUMN selected_resume_filename TEXT;
ALTER TABLE assisted_runs ADD COLUMN selected_resume_hash TEXT;
ALTER TABLE assisted_runs ADD COLUMN selected_resume_type TEXT;
ALTER TABLE assisted_runs ADD COLUMN selected_resume_verified INTEGER;
INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (3, CURRENT_TIMESTAMP);
