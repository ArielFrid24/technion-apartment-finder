-- Reference data: every place OpenStreetMap knows in the area (shops, clinics, parks, stops).
-- Replaced as a whole each time the loader runs.

BEGIN;

CREATE TABLE places (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Where it came from in OpenStreetMap, for example ('node', 196991319)
    osm_type   text   NOT NULL CHECK (osm_type IN ('node', 'way', 'relation')),
    osm_id     bigint NOT NULL,
    -- Its main kind, for example ('shop', 'supermarket') or ('leisure', 'park')
    kind_key   text   NOT NULL,
    kind_value text   NOT NULL,
    name       text,
    name_en    text,
    -- Every OpenStreetMap tag of the place: opening hours, cuisine, wheelchair access...
    tags       jsonb  NOT NULL,
    -- The real shape: a point for a kiosk, an area for a park or a mall
    geom       geography NOT NULL,
    UNIQUE (osm_type, osm_id)
);

CREATE INDEX places_geom ON places USING gist (geom);
CREATE INDEX places_kind ON places (kind_key, kind_value);
CREATE INDEX places_tags ON places USING gin (tags);

COMMIT;
