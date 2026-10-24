"""The demo source: a made-up rentals site in a simple format of our own.

The synthetic data (apartments.synthetic) serves its listings through this format, and the
tests use it to drive the collection engine. Its pages look like this:

    index page   {"results": [{"id": "demo00001", "rent": 3200}, ...], "page_count": 1}
    listing page {"listing": {"id": "demo00001", "rent": 3200, "kind": "apartment", ...}}

The listing's fields are named in plain English and use our own vocabulary for features and
property types, so no name mapping is needed.
"""

from typing import Any

import psycopg

from apartments.cleaning import fill_numbers, parse_date, parse_local_time, rejected_by_text, text
from apartments.listing import Listing, Rejected
from apartments.sources import UnknownPageShape

SOURCE = "demo"
EXTRACTOR_VERSION = "demo-1"
# Each area is swept by the city's name
AREAS = {"haifa": "חיפה", "nesher": "נשר"}
HOME_KINDS = {
    "apartment",
    "garden_apartment",
    "studio",
    "house",
    "penthouse",
    "duplex",
    "housing_unit",
    "sublet",
}
ADVERTISERS = {"private", "agency"}


class DemoFormat:
    """Where the demo site's pages are and how to read them."""

    name = SOURCE
    areas = AREAS
    ignored_in_hash: list[tuple[str, ...]] = []
    detail_price_field = "rent"

    def index_url(self, area: str, page: int) -> str:
        return f"demo://listings?city={area}&page={page}"

    def index_entries(self, document: dict[str, Any]) -> list[dict[str, Any]]:
        results = document.get("results")
        if not isinstance(results, list):
            raise UnknownPageShape("index page has no results")
        return results

    def entry_id(self, entry: dict[str, Any]) -> str:
        return entry["id"]

    def entry_price(self, entry: dict[str, Any]) -> Any:
        return entry.get("rent")

    def total_pages(self, document: dict[str, Any]) -> int:
        pages = document.get("page_count")
        if not isinstance(pages, int) or pages < 1:
            raise UnknownPageShape(f"index page has no page count: {pages!r}")
        return pages

    def detail_data(self, document: dict[str, Any]) -> dict[str, Any]:
        data = document.get("listing")
        if not isinstance(data, dict) or "id" not in data:
            raise UnknownPageShape("listing page has no listing")
        return data

    def detail_url(self, external_id: str) -> None:
        # The demo's ads exist nowhere else, so there is no link to show
        return None

    def feature_names(self, conn: psycopg.Connection) -> dict[str, str | None]:
        # The demo uses our own feature names
        return {key: key for (key,) in conn.execute("SELECT key FROM features")}

    def parse(
        self, data: dict[str, Any], feature_names: dict[str, str | None], source: str
    ) -> Listing | Rejected:
        return parse_listing(data, feature_names, source)


def parse_listing(
    data: dict[str, Any], feature_names: dict[str, str | None], source: str = SOURCE
) -> Listing | Rejected:
    """Turn one demo listing into our format, with the shared cleaning rules."""
    listing_id = data.get("id")
    if not listing_id:
        return Rejected(None, "no id")
    kind = data.get("kind")
    if kind not in HOME_KINDS:
        return Rejected(listing_id, f"unknown property type {kind!r}")
    city = text(data.get("city"))
    if not city:
        return Rejected(listing_id, "no city")

    parts = [text(data.get("text"))]
    furniture = [item for item in data.get("furniture") or [] if isinstance(item, str)]
    if furniture:
        parts.append("ריהוט:\n" + ", ".join(furniture))
    description = "\n\n".join(p for p in parts if p) or None
    if reason := rejected_by_text(description):
        return Rejected(listing_id, reason)

    advertiser = data.get("advertiser")
    listing = Listing(
        source=source,
        external_id=listing_id,
        url=None,
        extractor_version=EXTRACTOR_VERSION,
        city=city,
        rental_type="whole",
        property_type=kind,
        neighborhood=text(data.get("neighbourhood")),
        street=text(data.get("street")),
        advertiser_type=advertiser if advertiser in ADVERTISERS else "not_stated",
        entrance_date=parse_date(data.get("available_from")),
        published_at=parse_local_time(data.get("posted_at")),
        description=description,
        quality_flags=["sublet"] if kind == "sublet" else [],
    )
    if data.get("house_number") is not None:
        listing.house_number = str(data["house_number"])
    fill_numbers(
        listing,
        price=data.get("rent"),
        rooms=data.get("rooms"),
        size=data.get("area_sqm"),
        floor=data.get("floor"),
        top_floor=data.get("floors_in_building"),
        tax=data.get("property_tax"),
        committee=data.get("house_committee"),
        lat=data.get("lat"),
        lon=data.get("lon"),
    )
    for name, value in (data.get("features") or {}).items():
        if name not in feature_names:
            listing.unknown_features.append(name)
        elif value is True and feature_names[name]:
            listing.features[feature_names[name]] = True
    return listing


FORMAT = DemoFormat()
