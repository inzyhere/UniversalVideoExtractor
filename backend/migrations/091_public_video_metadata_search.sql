-- Public metadata discovery is not a general-audience safety certification.
-- Keep explicit publisher exclusions and durable negative moderation decisions.
-- Existing strict general-audience view is unchanged.
CREATE VIEW mobster_public_video_search_document AS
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
