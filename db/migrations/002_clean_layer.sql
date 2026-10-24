-- Clean layer, part 1: listings in one common format, and the shared feature vocabulary.
-- Everything here can be deleted and rebuilt from the raw layer.

BEGIN;

-- The shared vocabulary: every feature the system knows
CREATE TABLE features (
    key         text PRIMARY KEY,
    label_he    text NOT NULL,
    label_en    text NOT NULL,
    description text
);

-- How each source names a feature. An empty feature_key means "known and deliberately ignored".
CREATE TABLE feature_aliases (
    source      text NOT NULL,
    source_key  text NOT NULL,
    feature_key text REFERENCES features (key),
    PRIMARY KEY (source, source_key)
);

-- One row per period of availability of one flat
CREATE TABLE listings (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rental_type       text NOT NULL DEFAULT 'not_stated'
                      CHECK (rental_type IN ('whole', 'room', 'not_stated')),
    property_type     text,
    price             integer,
    rooms             numeric(3,1),
    size_sqm          integer,
    floor             smallint,
    building_floors   smallint,
    property_tax      integer,
    house_committee   integer,
    city              text NOT NULL,
    neighborhood      text,
    street            text,
    house_number      text,
    location          geography(Point, 4326),
    description       text,
    -- {"parking": true, "elevator": false}; a feature that is absent is "not stated"
    features          jsonb NOT NULL DEFAULT '{}',
    entrance_date     date,
    published_at      timestamptz,
    first_seen_at     timestamptz NOT NULL,
    last_seen_at      timestamptz NOT NULL,
    gone_at           timestamptz,
    status            text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'gone')),
    advertiser_type   text NOT NULL DEFAULT 'not_stated'
                      CHECK (advertiser_type IN ('private', 'agency', 'not_stated')),
    image_urls        jsonb NOT NULL DEFAULT '[]',
    extracted_at      timestamptz NOT NULL DEFAULT now(),
    extractor_version text NOT NULL
);

CREATE INDEX listings_location ON listings USING gist (location);
CREATE INDEX listings_features ON listings USING gin (features);
CREATE INDEX listings_status   ON listings (status);

-- Which source ad each listing came from, with the link to the original
CREATE TABLE listing_sources (
    source      text   NOT NULL,
    external_id text   NOT NULL,
    listing_id  bigint NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    url         text,
    PRIMARY KEY (source, external_id)
);

CREATE INDEX listing_sources_by_listing ON listing_sources (listing_id);

COMMIT;
