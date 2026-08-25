-- Canonical migration source. The application applies this idempotent schema via app/db.py.
-- Version is recorded in schema_migrations. See app/db.py SCHEMA for the executable definition.
INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (1, CURRENT_TIMESTAMP);

