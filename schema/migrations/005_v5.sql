-- v5 schema migration (idea origin tag).
-- Distinguishes LLM-generated weekly-report ideas from ideas submitted
-- manually by the user. Backfilled to 'llm' because every existing idea
-- came from a report; new manual entries set source='manual'.
ALTER TABLE idea ADD COLUMN source TEXT NOT NULL DEFAULT 'llm'
  CHECK (source IN ('llm','manual'));