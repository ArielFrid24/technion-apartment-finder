-- Walking time from each listing to each destination, computed by the routing engine.
-- Derived data: it can be deleted and recomputed at any time.

BEGIN;

CREATE TABLE listing_walks (
    listing_id     bigint       NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    destination_id bigint       NOT NULL REFERENCES destinations (id) ON DELETE CASCADE,
    -- Empty when the engine found no walking route between the two points
    walk_minutes   numeric(5,1),
    walk_metres    integer,
    -- Which engine and settings produced the numbers, so stale rows can be found after a change
    engine         text         NOT NULL,
    computed_at    timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (listing_id, destination_id)
);

CREATE INDEX listing_walks_by_destination ON listing_walks (destination_id, walk_minutes);

COMMIT;
