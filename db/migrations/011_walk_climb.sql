-- How much a walk climbs, not only how long it takes.

BEGIN;

-- Metres of climbing along the walk from the listing to the destination, and metres of
-- descent. The descent on the way there is the climbing on the way back. Empty when no
-- route was found.
ALTER TABLE listing_walks
    ADD COLUMN climb_m integer,
    ADD COLUMN descent_m integer;

COMMIT;
