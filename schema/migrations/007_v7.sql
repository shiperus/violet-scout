-- v7 schema migration: per-idea note with versioned history, mirroring the
-- versioned concept docs (idea_doc). The current note lives on `idea.note`;
-- every save appends a versioned row to `idea_note` so old notes are never lost.
--
-- Adds:
--   * idea.note          TEXT -- current note (replace on save)
--   * idea_note          (id, idea_id, version, note, created_at)
--
-- Simple additive ALTER + CREATE; the feedback table's historical `note`
-- rows remain untouched (they're still the audit trail of status actions).

ALTER TABLE idea ADD COLUMN note TEXT;

CREATE TABLE IF NOT EXISTS idea_note (
  id          INTEGER PRIMARY KEY,
  idea_id     INTEGER NOT NULL REFERENCES idea(id),
  version     INTEGER NOT NULL,
  note        TEXT NOT NULL,
  created_at  INTEGER NOT NULL,
  UNIQUE (idea_id, version)
);

CREATE INDEX IF NOT EXISTS idx_idea_note_idea ON idea_note (idea_id, version);
