-- v2 schema migration. Applied once by db.migrate(), tracked in schema_version.
-- Preserves existing data (no destructive drops of user data).

-- 1. Steam tag watchlist (hybrid pinned + discovered tracking).
CREATE TABLE IF NOT EXISTS steam_watchlist (
  tag          TEXT PRIMARY KEY,
  source       TEXT NOT NULL CHECK (source IN ('pinned','discovered')),
  first_seen   INTEGER NOT NULL,
  last_seen    INTEGER NOT NULL,
  active       INTEGER NOT NULL DEFAULT 1
);

-- 2. idea: rank + score_reasons (nullable; legacy rows get NULL).
ALTER TABLE idea ADD COLUMN rank INTEGER;
ALTER TABLE idea ADD COLUMN score_reasons TEXT;

-- 3. run_log: allow 'skipped' status. SQLite can't ALTER a CHECK constraint,
--    so rebuild the table by copying into a new one.
CREATE TABLE run_log_new (
  id           INTEGER PRIMARY KEY,
  job          TEXT NOT NULL,
  started_at   INTEGER NOT NULL,
  finished_at  INTEGER,
  status       TEXT NOT NULL CHECK (status IN ('ok','partial','failed','skipped')),
  rows_written INTEGER DEFAULT 0,
  error        TEXT
);
INSERT INTO run_log_new (id, job, started_at, finished_at, status, rows_written, error)
  SELECT id, job, started_at, finished_at, status, rows_written, error FROM run_log;
DROP TABLE run_log;
ALTER TABLE run_log_new RENAME TO run_log;