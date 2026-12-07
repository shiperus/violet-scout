-- v4 schema migration (spec pretty-HTML view).
-- The idea-spec skill writes both DESIGN.md and a self-contained DESIGN.html;
-- the dashboard's "View doc" serves this column (fallback: server-rendered).
ALTER TABLE idea_doc ADD COLUMN html TEXT;