-- The area reachable on foot from a destination group within a number of minutes, for the map.
--
-- Derived data: worked out by apartments.enrich.walk_areas from the routing engine (or, without
-- it, estimated as circles), and can be deleted and computed again at any time.

BEGIN;

CREATE TABLE walk_areas (
    group_key   text        NOT NULL,
    minutes     integer     NOT NULL CHECK (minutes > 0),
    -- Every destination of the group merged: the area within this many minutes of any of them
    area        geography(MultiPolygon, 4326) NOT NULL,
    -- How it was worked out, so a stale area can be told apart
    engine      text        NOT NULL,
    computed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (group_key, minutes)
);

-- The agent may read it too, like the rest of what the map shows
GRANT SELECT ON walk_areas TO apartments_agent;

COMMIT;
