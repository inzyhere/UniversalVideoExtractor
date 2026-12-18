-- Unverified independent discovery text belongs to the existing watch frontier,
-- never the public video index. Search requests can promote topical jobs.
ALTER TABLE mobster_video_watch_job ADD COLUMN hint_terms text
    CHECK (hint_terms IS NULL OR char_length(hint_terms)<=300);
CREATE INDEX mobster_video_watch_hint_gin ON mobster_video_watch_job
    USING gin (to_tsvector('simple',hint_terms)) WHERE hint_terms IS NOT NULL;
