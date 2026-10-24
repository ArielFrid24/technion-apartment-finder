-- The places that distances and walking times are measured to, and how precise a
-- listing's own position is.

BEGIN;

-- A general table, not a Technion one: another campus or a hospital is a new row.
-- "The nearest Technion gate" means the nearest destination whose group_key is 'technion'.
CREATE TABLE destinations (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    group_key  text NOT NULL,
    name_he    text NOT NULL,
    name_en    text NOT NULL,
    location   geography(Point, 4326) NOT NULL
);

CREATE INDEX destinations_by_group ON destinations (group_key);

-- The Technion's two gates. Positions are from OpenStreetMap: the centre of the group of
-- vehicle barriers at each entrance.
INSERT INTO destinations (group_key, name_he, name_en, location) VALUES
    ('technion', 'שער נווה שאנן', 'Neve Sha''anan gate',
     ST_SetSRID(ST_MakePoint(35.01564, 32.77852), 4326)::geography),
    ('technion', 'שער נשר', 'Nesher gate',
     ST_SetSRID(ST_MakePoint(35.02892, 32.77454), 4326)::geography);

-- A site may place an ad that has no house number at a point on its street, so many ads
-- share one point. 'exact' = the building; 'street' = somewhere on that street.
ALTER TABLE listings ADD COLUMN location_precision text NOT NULL DEFAULT 'exact'
    CHECK (location_precision IN ('exact', 'street'));

COMMIT;
