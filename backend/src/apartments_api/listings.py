"""One listing's full details, and the places near it.

Used by the map's listing panel and by the agent's tools, so both see the same facts.
"""

from datetime import date, datetime

import psycopg
from pydantic import BaseModel

from apartments_api.search import bus_options

ONE_LISTING = """
    SELECT l.id,
           l.rental_type, l.property_type, l.price, l.rooms::float AS rooms, l.size_sqm,
           l.floor, l.building_floors, l.property_tax, l.house_committee,
           l.city, l.neighborhood, l.street, l.house_number,
           ST_X(l.location::geometry) AS lon,
           ST_Y(l.location::geometry) AS lat,
           l.location_precision,
           l.description, l.features, l.entrance_date, l.published_at,
           l.first_seen_at, l.last_seen_at, l.status, l.advertiser_type,
           l.image_urls, l.quality_flags,
           s.source, s.url AS source_url
    FROM listings l
    LEFT JOIN listing_sources s ON s.listing_id = l.id
    WHERE l.id = %s
    ORDER BY s.source
    LIMIT 1
"""


ONE_LISTING_WALKS = """
    SELECT d.id AS destination_id, d.group_key, d.name_he, d.name_en,
           w.walk_minutes::float AS minutes, w.walk_metres AS metres,
           w.climb_m, w.descent_m
    FROM listing_walks w
    JOIN destinations d ON d.id = w.destination_id
    WHERE w.listing_id = %s AND w.walk_minutes IS NOT NULL
    ORDER BY w.walk_minutes
"""


# Direct buses that beat walking, one row per line: the stop with the shortest door-to-door
# time. "A direct bus" is defined once, in search.bus_options, so the panel and the search
# always agree.
ONE_LISTING_TRANSIT = f"""
    SELECT * FROM (
        SELECT DISTINCT ON (o.group_key, o.agency, o.line)
               o.group_key, o.agency, o.line, o.stop_name,
               round(o.stop_distance_m)::int AS stop_distance_m,
               o.ride_minutes, o.morning_trips, o.weekday_trips, o.arrival_stop_name,
               round(o.total_minutes)::int AS total_minutes
        FROM listings l
        CROSS JOIN LATERAL ({bus_options("l")}) o
        WHERE l.id = %(listing_id)s
        ORDER BY o.group_key, o.agency, o.line, o.total_minutes
    ) best_stop_per_line
    ORDER BY total_minutes, morning_trips DESC
    LIMIT 5
"""


class TransitOption(BaseModel):
    """A direct bus line from a stop near the listing to a destination group."""

    group_key: str
    agency: str | None
    line: str | None
    stop_name: str
    stop_distance_m: int
    # The scheduled ride, typical over an ordinary weekday
    ride_minutes: float
    # Departures between 07:00 and 09:00
    morning_trips: int
    weekday_trips: int
    arrival_stop_name: str
    # The ride plus a rough walk to the stop
    total_minutes: int


ONE_LISTING_PRICE = """
    SELECT low, mid, high, deal, reasons, model_version FROM price_estimates WHERE listing_id = %s
"""


class PriceReason(BaseModel):
    """One feature that moves the estimate, and by how much."""

    feature: str
    # The listing's value for it; empty for "location"
    value: str | float | None
    effect_pct: float


class PriceEstimate(BaseModel):
    """What a flat like this usually rents for, from the fair-price model."""

    # The 10th to 90th percentile, and the middle
    low: int
    mid: int
    high: int
    # good_deal, fair or expensive; empty when the ad gives no price
    deal: str | None
    reasons: list[PriceReason]
    model_version: str


class Walk(BaseModel):
    """The walk from a listing to one destination, as computed by the routing engine."""

    destination_id: int
    group_key: str
    name_he: str
    name_en: str
    minutes: float
    metres: int
    # Total metres climbed on the way there, and on the way back (the descent on the way there)
    climb_m: int | None
    descent_m: int | None


# Places within a radius of one listing, nearest first. Distance is in a straight line, to
# the nearest edge of the place, so a large park counts from its fence and not its centre.
# The two kind filters are optional: an empty one matches everything.
PLACES_NEAR_LISTING = """
    SELECT p.id, p.kind_key, p.kind_value, p.name, p.name_en, p.tags,
           round(ST_Distance(p.geom, l.location))::int AS distance_m,
           ST_X(ST_Centroid(p.geom::geometry)) AS lon,
           ST_Y(ST_Centroid(p.geom::geometry)) AS lat
    FROM listings l
    JOIN places p ON ST_DWithin(p.geom, l.location, %(radius)s)
    WHERE l.id = %(listing_id)s
      AND (%(kind_key)s::text IS NULL OR p.kind_key = %(kind_key)s)
      AND (%(kind_value)s::text IS NULL OR p.kind_value = %(kind_value)s)
    ORDER BY ST_Distance(p.geom, l.location), p.id
    LIMIT %(limit)s
"""


class Place(BaseModel):
    """A place from OpenStreetMap near a listing."""

    id: int
    kind_key: str
    kind_value: str
    name: str | None
    name_en: str | None
    # Every OpenStreetMap tag of the place
    tags: dict[str, str]
    # Straight-line metres from the listing to the nearest edge of the place
    distance_m: int
    lon: float
    lat: float


class ListingDetail(BaseModel):
    """Everything about one listing. A field that is null was not stated in the ad."""

    id: int
    rental_type: str
    property_type: str | None
    price: int | None
    rooms: float | None
    size_sqm: int | None
    floor: int | None
    building_floors: int | None
    property_tax: int | None
    house_committee: int | None
    city: str
    neighborhood: str | None
    street: str | None
    house_number: str | None
    lon: float | None
    lat: float | None
    # "exact" = the building; "street" = only the street is known
    location_precision: str
    description: str | None
    # {"parking": true}; a feature that is absent was not stated
    features: dict[str, bool]
    entrance_date: date | None
    published_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    status: str
    advertiser_type: str
    image_urls: list[str]
    quality_flags: list[str]
    source: str | None
    source_url: str | None
    # Nearest first. Empty until walking times have been computed for this listing.
    walks: list[Walk]
    # Direct buses that beat walking, fastest first. Empty when there are none.
    transit: list[TransitOption]
    # Empty for flats the model does not cover, such as sublets and rooms
    price_estimate: PriceEstimate | None


def listing_detail(conn: psycopg.Connection, listing_id: int) -> ListingDetail | None:
    """Everything about one listing, or None if there is no such listing."""
    row = conn.execute(ONE_LISTING, (listing_id,)).fetchone()
    if row is None:
        return None
    walks = conn.execute(ONE_LISTING_WALKS, (listing_id,)).fetchall()
    transit = conn.execute(ONE_LISTING_TRANSIT, {"listing_id": listing_id}).fetchall()
    estimate = conn.execute(ONE_LISTING_PRICE, (listing_id,)).fetchone()
    return ListingDetail(**row, walks=walks, transit=transit, price_estimate=estimate)


def places_near(
    conn: psycopg.Connection,
    listing_id: int,
    radius: int = 500,
    kind_key: str | None = None,
    kind_value: str | None = None,
    limit: int = 100,
) -> list[Place] | None:
    """Places within radius metres of a listing, nearest first; None if there is no such listing."""
    if conn.execute("SELECT 1 FROM listings WHERE id = %s", (listing_id,)).fetchone() is None:
        return None
    rows = conn.execute(
        PLACES_NEAR_LISTING,
        {
            "listing_id": listing_id,
            "radius": radius,
            "kind_key": kind_key,
            "kind_value": kind_value,
            "limit": limit,
        },
    )
    return [Place(**row) for row in rows]
