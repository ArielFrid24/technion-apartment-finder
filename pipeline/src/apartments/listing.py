"""The common listing format that every source's parser produces, and saving it to the database."""

from dataclasses import dataclass, field
from datetime import date, datetime

import psycopg
from psycopg.types.json import Jsonb


@dataclass
class Listing:
    """One listing in our own format. The fields match the columns of the listings table."""

    source: str
    external_id: str
    url: str | None
    extractor_version: str
    city: str
    rental_type: str = "not_stated"
    property_type: str | None = None
    price: int | None = None
    rooms: float | None = None
    size_sqm: int | None = None
    floor: int | None = None
    building_floors: int | None = None
    property_tax: int | None = None
    house_committee: int | None = None
    neighborhood: str | None = None
    street: str | None = None
    house_number: str | None = None
    lat: float | None = None
    lon: float | None = None
    # "exact" = the building; "street" = only the street is known
    location_precision: str = "exact"
    description: str | None = None
    features: dict[str, bool] = field(default_factory=dict)
    entrance_date: date | None = None
    published_at: datetime | None = None
    advertiser_type: str = "not_stated"
    image_urls: list[str] = field(default_factory=list)
    quality_flags: list[str] = field(default_factory=list)
    # Feature names the source used that the vocabulary does not know. Reported, not stored.
    unknown_features: list[str] = field(default_factory=list)


@dataclass
class Rejected:
    """A raw entry that does not become a listing, and why."""

    external_id: str | None
    reason: str


# The columns written for a listing, in one place so insert and update cannot drift apart
COLUMNS = [
    "rental_type",
    "property_type",
    "price",
    "rooms",
    "size_sqm",
    "floor",
    "building_floors",
    "property_tax",
    "house_committee",
    "city",
    "neighborhood",
    "street",
    "house_number",
    "location_precision",
    "description",
    "features",
    "entrance_date",
    "published_at",
    "advertiser_type",
    "image_urls",
    "quality_flags",
    "extractor_version",
    "first_seen_at",
    "last_seen_at",
]
LOCATION_SQL = "ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography"


def save_listing(
    conn: psycopg.Connection, listing: Listing, first_seen_at: datetime, last_seen_at: datetime
) -> tuple[int, bool]:
    """Insert the listing, or update it in place if its source ad is already known.

    Returns (listing id, whether it was new). Updating in place keeps the id stable when the
    clean layer is rebuilt.
    """
    values = {name: getattr(listing, name, None) for name in COLUMNS}
    values |= {
        "features": Jsonb(listing.features),
        "image_urls": Jsonb(listing.image_urls),
        "first_seen_at": first_seen_at,
        "last_seen_at": last_seen_at,
        "lat": listing.lat,
        "lon": listing.lon,
    }
    location = LOCATION_SQL if listing.lat is not None and listing.lon is not None else "NULL"

    known = conn.execute(
        "SELECT listing_id FROM listing_sources WHERE source = %s AND external_id = %s",
        (listing.source, listing.external_id),
    ).fetchone()
    if known:
        assignments = ", ".join(f"{name} = %({name})s" for name in COLUMNS)
        conn.execute(
            f"UPDATE listings SET {assignments}, location = {location}, extracted_at = now() "
            "WHERE id = %(id)s",
            values | {"id": known[0]},
        )
        return known[0], False

    names = ", ".join(COLUMNS)
    placeholders = ", ".join(f"%({name})s" for name in COLUMNS)
    listing_id = conn.execute(
        f"INSERT INTO listings ({names}, location) VALUES ({placeholders}, {location}) "
        "RETURNING id",
        values,
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO listing_sources (source, external_id, listing_id, url) "
        "VALUES (%s, %s, %s, %s)",
        (listing.source, listing.external_id, listing_id, listing.url),
    )
    return listing_id, True
