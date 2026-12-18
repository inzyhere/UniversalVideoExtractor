-- Optional rehearsal schema. Never automatically applied.
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS mobster_video_semantic_v1 (
 canonical_key TEXT PRIMARY KEY REFERENCES mobster_video_search_document(canonical_key) ON DELETE CASCADE,
 source_title TEXT NOT NULL,
 model_id TEXT NOT NULL,
 embedding vector(384) NOT NULL,
 indexed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Optional upgrade after mandatory migration 093. Existing title-only
-- vectors have NULL description provenance and are refreshed when needed.
ALTER TABLE mobster_video_semantic_v1
 ADD COLUMN IF NOT EXISTS source_description TEXT
 CHECK (source_description IS NULL OR octet_length(source_description)<=1024);
CREATE INDEX IF NOT EXISTS mobster_video_semantic_v1_hnsw
 ON mobster_video_semantic_v1 USING hnsw (embedding vector_cosine_ops);
COMMIT;
