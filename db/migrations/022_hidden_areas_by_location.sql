-- A flat whose ad names no neighbourhood is in the neighbourhood of the nearest flat, in the
-- same city, whose ad does name one. Without this, flats in a hidden area that left the
-- neighbourhood out still showed (6 in Kiryat Haim on the day). Worked out live from the
-- locations, so it needs no drawn borders and covers any area added to hidden_areas.

BEGIN;

CREATE OR REPLACE VIEW area_listings AS
    SELECT l.*
    FROM listings l
    WHERE NOT EXISTS (
        SELECT 1 FROM hidden_areas h
        WHERE h.city = l.city
          AND h.neighborhood = coalesce(
              l.neighborhood,
              (SELECT n.neighborhood FROM listings n
               WHERE n.neighborhood IS NOT NULL AND n.location IS NOT NULL
                 AND n.city = l.city AND l.location IS NOT NULL
               ORDER BY n.location <-> l.location
               LIMIT 1)
          )
    );

COMMIT;
