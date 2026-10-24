-- Raw layer: exactly what was fetched and when. Rows here are never edited.
-- Everything in the clean layer can be rebuilt from these tables.

BEGIN;

-- One row per collection run
CREATE TABLE collection_runs (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source         text        NOT NULL,
    started_at     timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz,
    status         text        NOT NULL DEFAULT 'running'
                   CHECK (status IN ('running', 'completed', 'failed', 'stopped_early')),
    pages_loaded   integer     NOT NULL DEFAULT 0,
    listings_seen  integer     NOT NULL DEFAULT 0,
    new_listings   integer     NOT NULL DEFAULT 0,
    error          text
);

-- One row per version of a listing, exactly as fetched.
-- A version is stored only when its content_hash differs from what is already there.
CREATE TABLE raw_posts (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source           text        NOT NULL,
    kind             text        NOT NULL
                     CHECK (kind IN ('search_row', 'listing_page', 'post')),
    external_id      text,
    url              text,
    payload          jsonb       NOT NULL,
    content_hash     text        NOT NULL,
    first_fetched_at timestamptz NOT NULL DEFAULT now(),
    run_id           bigint      REFERENCES collection_runs (id),
    UNIQUE (source, kind, external_id, content_hash)
);

CREATE INDEX raw_posts_lookup ON raw_posts (source, kind, external_id, first_fetched_at DESC);

-- One small row per listing per run: "this id was on the site in this run"
CREATE TABLE sightings (
    run_id      bigint  NOT NULL REFERENCES collection_runs (id),
    source      text    NOT NULL,
    external_id text    NOT NULL,
    price       integer,
    PRIMARY KEY (run_id, source, external_id)
);

CREATE INDEX sightings_by_listing ON sightings (source, external_id);

COMMIT;
