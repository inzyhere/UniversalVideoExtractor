-- Accelerate contextual lexical recall on the authoritative serving table.
-- Existing title index and public/general visibility views remain unchanged.
CREATE INDEX mobster_video_context_tokens_idx
    ON mobster_video_search_document USING GIN
    ((title_tokens || to_tsvector('simple'::regconfig,coalesce(video_description,''))))
    WHERE admission_kind='primary_watch' AND video_description IS NOT NULL;
