-- Keep every piece of evidence a run gathers, so that listing status and history can be
-- worked out again from the raw layer at any time.

BEGIN;

-- Whether the run read every search page. That is the evidence the "gone" rule needs, and
-- a run can finish its sweep and still fail later, while loading listing pages.
ALTER TABLE collection_runs ADD COLUMN sweep_completed boolean NOT NULL DEFAULT false;
UPDATE collection_runs SET sweep_completed = (status = 'completed');

-- One row per listing page the run asked for, and what came back. A page that loaded is
-- only stored in raw_posts when it changed, and a "not found" answer was not stored at all.
CREATE TABLE page_fetches (
    run_id      bigint      NOT NULL REFERENCES collection_runs (id),
    source      text        NOT NULL,
    external_id text        NOT NULL,
    fetched_at  timestamptz NOT NULL,
    outcome     text        NOT NULL CHECK (outcome IN ('loaded', 'not_found', 'error')),
    error       text,
    PRIMARY KEY (run_id, source, external_id)
);

CREATE INDEX page_fetches_by_listing ON page_fetches (source, external_id, fetched_at);

-- Past runs: every stored listing-page version was a page that loaded in that run. Pages
-- that loaded unchanged, and "not found" answers, were not kept and cannot be recovered.
INSERT INTO page_fetches (run_id, source, external_id, fetched_at, outcome)
SELECT DISTINCT ON (run_id, source, external_id) run_id, source, external_id, first_fetched_at,
       'loaded'
FROM raw_posts
WHERE kind = 'listing_page' AND run_id IS NOT NULL AND external_id IS NOT NULL
ORDER BY run_id, source, external_id, first_fetched_at;

CREATE INDEX raw_posts_by_run ON raw_posts (run_id);

-- The point a walk was routed from, so walks are routed again when a listing moves.
-- Existing walks have none and are all routed once more.
ALTER TABLE listing_walks ADD COLUMN origin geography(Point, 4326);

COMMIT;
