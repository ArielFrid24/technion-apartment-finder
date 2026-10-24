-- Reference data: bus stops, the lines that serve them, and direct rides to a destination.
-- Summaries of the Ministry of Transport timetable for one ordinary weekday, not the
-- timetable itself. Replaced as a whole each time the loader runs.

BEGIN;

-- A destination can also be an area: a bus that stops inside the campus has arrived.
-- The area is a place from OpenStreetMap, named by its OpenStreetMap id.
CREATE TABLE destination_areas (
    group_key      text   NOT NULL,
    place_osm_type text   NOT NULL,
    place_osm_id   bigint NOT NULL,
    PRIMARY KEY (group_key, place_osm_type, place_osm_id)
);

-- The outline of the Technion campus
INSERT INTO destination_areas (group_key, place_osm_type, place_osm_id) VALUES
    ('technion', 'way', 66098525);

CREATE TABLE transit_stops (
    stop_id  text PRIMARY KEY,
    -- The number printed on the stop's sign
    code     text,
    name     text NOT NULL,
    location geography(Point, 4326) NOT NULL
);

CREATE INDEX transit_stops_location ON transit_stops USING gist (location);

-- One row per line variant. A line number such as 17 usually has several variants.
CREATE TABLE transit_routes (
    route_id   text PRIMARY KEY,
    agency     text,
    short_name text,
    long_name  text
);

-- Which lines stop where, and how often on an ordinary weekday
CREATE TABLE transit_stop_routes (
    stop_id       text     NOT NULL REFERENCES transit_stops (stop_id) ON DELETE CASCADE,
    route_id      text     NOT NULL REFERENCES transit_routes (route_id) ON DELETE CASCADE,
    direction_id  smallint NOT NULL,
    headsign      text,
    weekday_trips integer  NOT NULL,
    -- Departures from this stop between 07:00 and 09:00
    morning_trips integer  NOT NULL,
    PRIMARY KEY (stop_id, route_id, direction_id)
);

-- A direct ride, with no change of bus, from a stop to a stop of a destination group
CREATE TABLE transit_connections (
    stop_id         text         NOT NULL REFERENCES transit_stops (stop_id) ON DELETE CASCADE,
    group_key       text         NOT NULL,
    route_id        text         NOT NULL REFERENCES transit_routes (route_id) ON DELETE CASCADE,
    direction_id    smallint     NOT NULL,
    -- The scheduled ride to the first destination stop the bus reaches, typical over the day
    ride_minutes    numeric(5,1) NOT NULL,
    -- The destination stop most rides arrive at
    arrival_stop_id text         NOT NULL REFERENCES transit_stops (stop_id) ON DELETE CASCADE,
    weekday_trips   integer      NOT NULL,
    morning_trips   integer      NOT NULL,
    PRIMARY KEY (stop_id, group_key, route_id, direction_id)
);

CREATE INDEX transit_connections_by_group ON transit_connections (group_key, stop_id);

COMMIT;
