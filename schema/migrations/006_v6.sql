-- v6 schema migration: terminal 'done' status + finish-capture fields.
-- SQLite can't ALTER a CHECK constraint, so rebuild the idea table by copy
-- (same pattern as 002_v2.sql for run_log). The idea table HAS inbound FKs
-- (feedback/doc_job/idea_doc reference idea.id), so foreign_keys must be OFF
-- around the swap; child FK clauses keep REFERENCES idea(id), which the
-- renamed table satisfies again.
--
-- Adds:
--   * 'done' to the status CHECK (terminal "I shipped this" state).
--   * product_url   TEXT   -- link to the shipped product/repo/store page
--   * completed_at  TEXT   -- 'YYYY-MM-DD' when it was marked done
--   * shipped_note  TEXT   -- free-text "what I shipped" note
PRAGMA foreign_keys=OFF;

CREATE TABLE idea_new (
  id           INTEGER PRIMARY KEY,
  report_id    INTEGER NOT NULL REFERENCES report(id),
  title        TEXT NOT NULL,
  domain       TEXT NOT NULL,
  pitch        TEXT NOT NULL,
  evidence     TEXT NOT NULL,           -- JSON array of signal references
  score_demand INTEGER, score_gap INTEGER, score_feasibility INTEGER,
  mvp_weeks    INTEGER,
  status       TEXT NOT NULL DEFAULT 'new'
               CHECK (status IN ('new','liked','rejected','building','archived','done')),
  rank         INTEGER,
  score_reasons TEXT,
  source       TEXT NOT NULL DEFAULT 'llm' CHECK (source IN ('llm','manual')),
  product_url  TEXT,
  completed_at TEXT,
  shipped_note TEXT
);

INSERT INTO idea_new (id, report_id, title, domain, pitch, evidence,
                      score_demand, score_gap, score_feasibility, mvp_weeks,
                      status, rank, score_reasons, source)
  SELECT id, report_id, title, domain, pitch, evidence,
         score_demand, score_gap, score_feasibility, mvp_weeks,
         status, rank, score_reasons, source
  FROM idea;

DROP TABLE idea;
ALTER TABLE idea_new RENAME TO idea;

PRAGMA foreign_keys=ON;
