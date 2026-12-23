-- Neighbourhoods the site leaves out: inside a city by municipality, but not near campus.
--
-- They are still collected and kept, and the price model still learns from them; only what
-- the site serves (the map, search, the deck, the agent, the counts) reads area_listings.
-- One listing looked up by its id still reads listings, so a saved flat never disappears.

BEGIN;

CREATE TABLE hidden_areas (
    city         text NOT NULL,
    neighborhood text NOT NULL,
    reason       text NOT NULL,
    PRIMARY KEY (city, neighborhood)
);

INSERT INTO hidden_areas (city, neighborhood, reason) VALUES
    ('חיפה', 'קרית חיים מזרחית', 'The Krayot: Haifa by municipality only, about 2 hours on foot'),
    ('חיפה', 'קרית חיים מערבית', 'The Krayot: Haifa by municipality only, about 2 hours on foot'),
    ('חיפה', 'קרית שמואל', 'The Krayot: Haifa by municipality only, about 2 hours on foot');

-- The columns of listings are fixed when the view is made: a migration that adds a column
-- to listings must make this view again for the site to see it.
CREATE VIEW area_listings AS
    SELECT l.*
    FROM listings l
    WHERE NOT EXISTS (
        SELECT 1 FROM hidden_areas h
        WHERE h.city = l.city AND h.neighborhood = l.neighborhood
    );

GRANT SELECT ON hidden_areas, area_listings TO apartments_agent;

COMMIT;
