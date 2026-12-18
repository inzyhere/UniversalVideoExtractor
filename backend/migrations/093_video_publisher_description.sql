-- Add optional publisher metadata to the existing serving table.
-- NULL means unavailable, not a generated description.
ALTER TABLE mobster_video_search_document
    ADD COLUMN video_description text
    CHECK (video_description IS NULL OR octet_length(video_description) <= 1024);

-- Append the column without changing existing view columns or admission rules.
CREATE OR REPLACE VIEW mobster_public_video_search_document AS
SELECT d.*
FROM mobster_video_search_document d
WHERE d.admission_kind='primary_watch'
  AND d.observed_at>=now()-interval '30 days'
  AND NOT EXISTS (
      SELECT 1 FROM mobster_video_crawl_source s
      WHERE s.origin='https://'||d.domain AND NOT s.enabled
  )
  AND NOT EXISTS (
      SELECT 1 FROM mobster_video_search_safety_review r
      WHERE r.canonical_key=d.canonical_key
        AND r.classification IN ('blocked','restricted')
  );

CREATE OR REPLACE VIEW mobster_general_video_search_document AS
SELECT d.canonical_key,d.watch_url,d.publisher_sitemap,d.domain,d.title,
       d.thumbnail_url,d.duration_seconds,d.published_at,d.season_number,
       d.episode_number,d.observed_at,d.title_tokens,d.admission_kind,
       d.video_description
FROM mobster_video_search_document d
JOIN mobster_video_search_safety_review r USING (canonical_key)
LEFT JOIN mobster_video_crawl_source s ON s.origin=r.rating_origin
WHERE r.classification='general'
  AND r.reviewed_observed_at=d.observed_at
  AND r.reviewed_watch_url=d.watch_url
  AND r.reviewed_title=d.title
  AND r.reviewed_thumbnail_url=d.thumbnail_url
  AND r.expires_at>now()
  AND (r.rating_origin IS NULL OR
       (s.enabled AND s.watch_allowed AND s.editorial_ratings
        AND s.origin='https://'||d.domain))
  AND (r.review_source NOT IN ('peertube-public-api-v1','web-strict-rating-v1') OR NOT EXISTS (
       SELECT 1 FROM mobster_video_crawl_source blocked
       WHERE blocked.origin='https://'||d.domain AND NOT blocked.enabled));
