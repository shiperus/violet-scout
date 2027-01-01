-- Violet Scout database schema (Phase 1 contract). See design doc.
PRAGMA journal_mode = WAL;

-- Raw time series: one row per item, metric and capture
CREATE TABLE IF NOT EXISTS snapshot (
  source       TEXT NOT NULL,
  item_id      TEXT NOT NULL,
  name         TEXT NOT NULL,
  domain       TEXT NOT NULL CHECK (domain IN ('game','app')),
  category     TEXT,
  metric       TEXT NOT NULL,
  value        REAL NOT NULL,
  url          TEXT,
  captured_at  INTEGER NOT NULL,
  PRIMARY KEY (source, item_id, metric, captured_at)
);
CREATE INDEX IF NOT EXISTS idx_snapshot_time ON snapshot (captured_at);

-- Low-star reviews and complaint posts (deduplicated by hash)
CREATE TABLE IF NOT EXISTS complaint (
  id           INTEGER PRIMARY KEY,
  source       TEXT NOT NULL,
  item_id      TEXT NOT NULL,
  text         TEXT NOT NULL,
  text_hash    TEXT NOT NULL UNIQUE,
  rating       INTEGER,
  captured_at  INTEGER NOT NULL
);

-- One row per weekly report
CREATE TABLE IF NOT EXISTS report (
  id           INTEGER PRIMARY KEY,
  report_date  TEXT NOT NULL UNIQUE,  -- 'YYYY-MM-DD'
  summary_md   TEXT NOT NULL,
  raw_json     TEXT NOT NULL,          -- validated LLM output, kept for audit
  model        TEXT,
  created_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS trend (
  id           INTEGER PRIMARY KEY,
  report_id    INTEGER NOT NULL REFERENCES report(id),
  name         TEXT NOT NULL,
  domain       TEXT NOT NULL,
  change_7d    REAL,
  why          TEXT,
  sources      TEXT NOT NULL            -- JSON array of URLs
);

CREATE TABLE IF NOT EXISTS idea (
  id           INTEGER PRIMARY KEY,
  report_id    INTEGER NOT NULL REFERENCES report(id),
  title        TEXT NOT NULL,
  domain       TEXT NOT NULL,
  pitch        TEXT NOT NULL,
  evidence     TEXT NOT NULL,           -- JSON array of signal references
  score_demand INTEGER, score_gap INTEGER, score_feasibility INTEGER,
  mvp_weeks    INTEGER,
  status       TEXT NOT NULL DEFAULT 'new'
               CHECK (status IN ('new','liked','rejected','building','archived')),
  note         TEXT
);

-- Versioned per-idea notes (mirror of idea_doc): current note is idea.note,
-- every save appends a row here so the history is preserved.
CREATE TABLE IF NOT EXISTS idea_note (
  id          INTEGER PRIMARY KEY,
  idea_id     INTEGER NOT NULL REFERENCES idea(id),
  version     INTEGER NOT NULL,
  note        TEXT NOT NULL,
  created_at  INTEGER NOT NULL,
  UNIQUE (idea_id, version)
);
CREATE INDEX IF NOT EXISTS idx_idea_note_idea ON idea_note (idea_id, version);

-- Operator feedback, read back by the skill on the next run
CREATE TABLE IF NOT EXISTS feedback (
  id           INTEGER PRIMARY KEY,
  idea_id      INTEGER NOT NULL REFERENCES idea(id),
  status       TEXT NOT NULL,
  note         TEXT,
  created_at   INTEGER NOT NULL
);

-- Health of every collector and agent run
CREATE TABLE IF NOT EXISTS run_log (
  id           INTEGER PRIMARY KEY,
  job          TEXT NOT NULL,           -- 'collect:steam', 'scout:weekly'
  started_at   INTEGER NOT NULL,
  finished_at  INTEGER,
  status       TEXT NOT NULL CHECK (status IN ('ok','partial','failed')),
  rows_written INTEGER DEFAULT 0,
  error        TEXT
);