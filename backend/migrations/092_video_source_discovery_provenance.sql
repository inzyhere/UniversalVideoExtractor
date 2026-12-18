-- Distinguish automatic public crawl scheduling from explicit operator registration.
ALTER TABLE mobster_video_crawl_source
    ADD COLUMN discovery_source text NOT NULL DEFAULT 'operator'
    CHECK (discovery_source IN ('operator','open-web'));
