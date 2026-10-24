-- For the real collector: a corrected rule for raw versions, and the history of each listing.

BEGIN;

-- The old rule refused any version that had ever been stored before, which loses a change
-- back to an earlier state (price 3000 -> 3200 -> 3000). The rule is now "store a version
-- when it differs from the latest one", checked in code, so this constraint goes.
ALTER TABLE raw_posts DROP CONSTRAINT raw_posts_source_kind_external_id_content_hash_key;

-- One row per change to a listing: its price as advertised, or its status
CREATE TABLE listing_history (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    listing_id  bigint      NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    changed_at  timestamptz NOT NULL,
    field       text        NOT NULL CHECK (field IN ('price', 'status')),
    old_value   text,
    new_value   text,
    run_id      bigint      REFERENCES collection_runs (id)
);

CREATE INDEX listing_history_by_listing ON listing_history (listing_id, changed_at);

COMMIT;
