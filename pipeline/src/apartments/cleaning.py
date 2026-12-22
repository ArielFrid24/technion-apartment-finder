"""The cleaning rules every source's parser applies, whatever the site.

  - A value that cannot be real is blanked to "not stated" and the listing is tagged in
    quality_flags. One bad field never removes a listing, and nothing is guessed.
  - Housing meant for foreign workers is rejected, since it is not for students.

The thresholds came from the collected data and local knowledge (see the project notes).
"""

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from apartments.listing import Listing

ISRAEL = ZoneInfo("Asia/Jerusalem")

PRICE_RANGE = (800, 30_000)  # shekels per month
# Below this the price is probably per roommate, not for the whole flat. Sites rarely have a
# field for a room in a shared flat, so such ads look like whole flats at an impossible price.
PRICE_PER_ROOM_MIN = 500
SIZE_RANGE = (10, 500)  # square metres
# Square metres per room that a flat can have. Over 5,018 ads (2026-12-22) the 99.9th
# percentile was 125; above 130 are a 400 m² flat of one room at 1,700 shekels and garden
# flats counting the garden. Below 8 are 4 rooms in 12 m²: probably one room's size.
SIZE_PER_ROOM_RANGE = (8, 130)
PROPERTY_TAX_MIN = 50
HOUSE_COMMITTEE_MIN = 10
# A generous box around Haifa and Nesher
LAT_RANGE = (32.70, 32.90)
LON_RANGE = (34.90, 35.15)

# Flats let to manpower companies as housing for foreign workers are not relevant to students,
# and are often priced per person. A text rule for now: the phrase appears and students are
# not mentioned. To be replaced when descriptions are read by the extraction model.
FOREIGN_WORKERS = "עובדים זרים"
STUDENTS = "סטודנט"


def text(value: Any) -> str | None:
    """A stripped string, or None if there is nothing in it."""
    if not isinstance(value, str):
        return None
    return value.strip() or None


def in_range(value: Any, bounds: tuple[float, float]) -> bool:
    return isinstance(value, int | float) and bounds[0] <= value <= bounds[1]


def parse_date(value: Any) -> date | None:
    try:
        return datetime.fromisoformat(value).date()
    except (TypeError, ValueError):
        return None


def parse_local_time(value: Any) -> datetime | None:
    """A time given without a zone, which is Israel time."""
    try:
        return datetime.fromisoformat(value).replace(tzinfo=ISRAEL)
    except (TypeError, ValueError):
        return None


def rejected_by_text(description: str | None) -> str | None:
    """The reason to reject a listing for what its text says, or None."""
    if description and FOREIGN_WORKERS in description and STUDENTS not in description:
        return "for foreign workers"
    return None


def fill_numbers(
    listing: Listing,
    *,
    price: Any,
    rooms: Any,
    size: Any,
    floor: Any,
    top_floor: Any,
    tax: Any,
    committee: Any,
    lat: Any,
    lon: Any,
) -> None:
    """Set the listing's numbers from the values as the source gave them, tagging the bad ones.

    Set the house number first: without one, a position is only a point on the street.
    """
    flags = listing.quality_flags

    # Price: 0 is how sites store "no price given"
    if in_range(price, PRICE_RANGE):
        listing.price = int(price)
    elif price:
        flags.append("price_out_of_range")

    if isinstance(rooms, int | float) and rooms > 0:
        listing.rooms = float(rooms)
    if listing.price and listing.rooms and listing.price / listing.rooms < PRICE_PER_ROOM_MIN:
        # Whole flat or one room cannot be told from the fields, so do not claim either
        listing.rental_type = "not_stated"
        flags.append("price_per_room_low")

    if in_range(size, SIZE_RANGE):
        listing.size_sqm = int(size)
    elif size:
        flags.append("size_out_of_range")
    if (
        listing.size_sqm
        and listing.rooms
        and not in_range(listing.size_sqm / listing.rooms, SIZE_PER_ROOM_RANGE)
    ):
        # Which of the two is wrong cannot be told; the size is the one the ranking leans on
        listing.size_sqm = None
        flags.append("size_per_room_implausible")

    if isinstance(floor, int):
        listing.floor = floor
    if isinstance(top_floor, int):
        listing.building_floors = top_floor
    if (
        listing.floor is not None
        and listing.building_floors is not None
        and listing.floor > listing.building_floors
    ):
        flags.append("floor_above_top")

    # Property tax: 0 is kept, since it may mean the tax is included in the rent
    if tax == 0:
        listing.property_tax = 0
        flags.append("property_tax_zero")
    elif isinstance(tax, int | float) and tax >= PROPERTY_TAX_MIN:
        listing.property_tax = int(tax)
    elif tax:
        flags.append("property_tax_implausible")

    if isinstance(committee, int | float) and committee >= HOUSE_COMMITTEE_MIN:
        listing.house_committee = int(committee)
    elif committee:
        flags.append("house_committee_implausible")

    if in_range(lat, LAT_RANGE) and in_range(lon, LON_RANGE):
        listing.lat, listing.lon = float(lat), float(lon)
        if listing.house_number is None:
            listing.location_precision = "street"
    elif lat or lon:
        flags.append("location_out_of_area")
