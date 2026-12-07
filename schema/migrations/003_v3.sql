-- v3 schema migration (spec generation). Applied once by db.migrate().

-- Persist the trends.json each report was validated against, so a spec generated
-- weeks later can still resolve an idea's evidence refs.
ALTER TABLE report ADD COLUMN trends_json TEXT;

-- Spec generation queue. One job per generation request.
CREATE TABLE doc_job (
  id           INTEGER PRIMARY KEY,
  idea_id      INTEGER NOT NULL REFERENCES idea(id),
  kind         TEXT NOT NULL DEFAULT 'generate' CHECK (kind IN ('generate','regenerate')),
  status       TEXT NOT NULL CHECK (status IN ('queued','running','done','failed')),
  requested_at INTEGER NOT NULL,
  started_at   INTEGER,
  finished_at  INTEGER,
  error        TEXT
);
CREATE INDEX idx_doc_job_status ON doc_job (status, requested_at);

-- Stored, validated spec versions (one per successful generation).
CREATE TABLE idea_doc (
  id           INTEGER PRIMARY KEY,
  idea_id      INTEGER NOT NULL REFERENCES idea(id),
  version      INTEGER NOT NULL,
  decisions    TEXT NOT NULL,
  markdown     TEXT NOT NULL,
  model        TEXT,
  created_at   INTEGER NOT NULL,
  UNIQUE (idea_id, version)
);