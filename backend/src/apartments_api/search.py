"""The search form and the code that runs it. No AI here.

A search request is a form with exact conditions: about the flat (price, rooms, features),
and about its location (walking time, a direct bus, places nearby). This module turns a
filled form into one SQL query. Later the agent's only job on this side is to fill the form.

Unknown is not no. Every condition is true, false or unknown for a listing: a flat whose ad
does not mention pets is unknown for "pets allowed", not false. A listing is
  - a match     when every condition is true,
  - possible    when none is false but at least one is unknown,
  - left out    when any condition is false.
SQL already works this way: comparing with a missing value gives NULL, which is neither true
nor false. Each condition is written as an expression that is NULL exactly when unknown.

Nothing here names a feature, a kind of place, a neighbourhood or a destination. Every name
in a form is checked against the database, so a new one works with no change to this file,
and a misspelt one is refused with the names that do exist. The form is filled by a language
model, and a typo must come back as an error it can correct, never as a wrong answer.
"""

from datetime import date
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, Field, field_validator, model_validator

# How far from a listing a bus stop still counts as nearby, in straight-line metres
TRANSIT_STOP_RADIUS = 300
# A rough walking speed to a bus stop, in straight-line metres a minute
STOP_WALK_SPEED = 60.0


class SearchError(ValueError):
    """The form asks for something that does not exist, such as an unknown feature."""

    def __init__(self, field: str, problem: str, unknown: list[str], allowed: list[str]):
        super().__init__(f"{field}: {problem}: {unknown}")
        self.detail = {"field": field, "problem": problem, "unknown": unknown, "allowed": allowed}


def _unique(values: list[Any] | None) -> list[Any] | None:
    """The same list without repeats, in its order: a condition asked twice counts once."""
    if values is None:
        return None
    seen: list[Any] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


class Range(BaseModel):
    """A number between two bounds. Either bound may be left out."""

    min: float | None = Field(None, allow_inf_nan=False)
    max: float | None = Field(None, allow_inf_nan=False)

    @model_validator(mode="after")
    def _ordered(self) -> "Range":
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"min ({self.min}) is larger than max ({self.max})")
        return self


class PlaceKind(BaseModel):
    """A kind of place as OpenStreetMap names it, for example shop / supermarket."""

    key: str
    value: str


class Nearby(BaseModel):
    """At least `count` places of any of these kinds within `within_m` metres."""

    kinds: list[PlaceKind] = Field(min_length=1, max_length=20)
    within_m: int = Field(500, ge=1, le=2000, description="Straight-line metres")
    count: int = Field(1, ge=1, le=50)

    drop_repeats = field_validator("kinds")(staticmethod(_unique))


class Walk(BaseModel):
    """On foot to the nearest destination of a group, such as a Technion gate."""

    group_key: str = "technion"
    max_minutes: float = Field(gt=0, le=600)


class DirectBus(BaseModel):
    """A direct bus from a stop near the listing to a destination group."""

    group_key: str = "technion"
    max_minutes: int = Field(gt=0, le=600, description="Ride plus the walk to the stop")
    min_morning_trips: int = Field(1, ge=0, description="Departures between 07:00 and 09:00")


class SearchRequest(BaseModel):
    """The search form. Every field is optional; an empty form matches every active listing."""

    price: Range | None = None
    rooms: Range | None = None
    size_sqm: Range | None = None
    floor: Range | None = None
    property_types: list[str] | None = Field(None, max_length=30)
    rental_types: list[Literal["whole", "room"]] | None = None
    advertiser_types: list[Literal["private", "agency"]] | None = None
    cities: list[str] | None = Field(None, max_length=10)
    neighborhoods: list[str] | None = Field(None, max_length=100)
    available_by: date | None = Field(None, description="Can be moved into on or before")
    features: list[str] = Field(
        default_factory=list, max_length=30, description="Keys of the vocabulary"
    )
    walk: Walk | None = None
    direct_bus: DirectBus | None = None
    # Each one is a spatial query per listing, so their number is kept small
    nearby: list[Nearby] = Field(default_factory=list, max_length=5)
    sort: Literal["price", "walk", "newest"] = "price"
    limit: int = Field(200, ge=1, le=2000)

    drop_repeats = field_validator(
        "property_types",
        "rental_types",
        "advertiser_types",
        "cities",
        "neighborhoods",
        "features",
        "nearby",
    )(staticmethod(_unique))


class Found(BaseModel):
    """One listing in the result."""

    id: int
    status: Literal["match", "possible"]
    # The conditions the ad gives no answer to, for example ["feature:pets_allowed"]
    unknown: list[str]
    lon: float | None
    lat: float | None
    price: int | None
    rooms: float | None
    size_sqm: int | None
    property_type: str | None
    neighborhood: str | None
    # To the nearest destination of the form's walk group, or of any group without one
    walk_minutes: float | None
    location_precision: str


class SearchResult(BaseModel):
    matches: int
    possible: int
    # For each condition, how many of the possible listings it is unknown for
    unknown_counts: dict[str, int]
    listings: list[Found]


# A condition: its name, an SQL expression that is true / false / NULL, and its values
Condition = tuple[str, str, list[Any]]


def bus_options(listing: str) -> str:
    """Direct bus options from stops near a listing, one row per group, line and stop.

    The one definition of "a direct bus", used by the search and by the listing panel so
    they always agree. listing is the SQL alias of the listings row. Trips of a line's
    variants from the same stop are added up, the ride is the fastest of them, and the
    total adds a rough walk to the stop. An option is kept only when it beats walking to
    that destination group.
    """
    to_stop = f"ST_Distance(s.location, {listing}.location)"
    total = f"{to_stop} / {STOP_WALK_SPEED} + min(c.ride_minutes)"
    return f"""
        SELECT c.group_key, r.agency, r.short_name AS line, s.stop_id, s.name AS stop_name,
               {to_stop} AS stop_distance_m,
               min(c.ride_minutes)::float AS ride_minutes,
               {total} AS total_minutes,
               sum(c.morning_trips)::int AS morning_trips,
               sum(c.weekday_trips)::int AS weekday_trips,
               (array_agg(a.name ORDER BY c.weekday_trips DESC))[1] AS arrival_stop_name
        FROM transit_stops s
        JOIN transit_connections c ON c.stop_id = s.stop_id
        JOIN transit_routes r ON r.route_id = c.route_id
        JOIN transit_stops a ON a.stop_id = c.arrival_stop_id
        WHERE ST_DWithin(s.location, {listing}.location, {TRANSIT_STOP_RADIUS})
        GROUP BY c.group_key, r.agency, r.short_name, s.stop_id, s.name, s.location
        HAVING {total} < coalesce((
            SELECT min(w.walk_minutes)
            FROM listing_walks w
            JOIN destinations d ON d.id = w.destination_id
            WHERE w.listing_id = {listing}.id AND d.group_key = c.group_key
        ), 'Infinity')
    """


def _range(name: str, column: str, bounds: Range) -> Condition | None:
    parts, values = [], []
    if bounds.min is not None:
        parts.append(f"{column} >= %s")
        values.append(bounds.min)
    if bounds.max is not None:
        parts.append(f"{column} <= %s")
        values.append(bounds.max)
    return (name, " AND ".join(parts), values) if parts else None


def _conditions(request: SearchRequest) -> list[Condition]:
    conditions: list[Condition | None] = [
        request.price and _range("price", "l.price", request.price),
        request.rooms and _range("rooms", "l.rooms", request.rooms),
        request.size_sqm and _range("size_sqm", "l.size_sqm", request.size_sqm),
        request.floor and _range("floor", "l.floor", request.floor),
    ]
    if request.property_types:
        conditions.append(("property_type", "l.property_type = ANY(%s)", [request.property_types]))
    if request.rental_types:
        # "not_stated" is stored as a value; NULLIF turns it into unknown
        expression = "NULLIF(l.rental_type, 'not_stated') = ANY(%s)"
        conditions.append(("rental_type", expression, [request.rental_types]))
    if request.advertiser_types:
        expression = "NULLIF(l.advertiser_type, 'not_stated') = ANY(%s)"
        conditions.append(("advertiser_type", expression, [request.advertiser_types]))
    if request.cities:
        conditions.append(("city", "l.city = ANY(%s)", [request.cities]))
    if request.neighborhoods:
        conditions.append(("neighborhood", "l.neighborhood = ANY(%s)", [request.neighborhoods]))
    if request.available_by:
        conditions.append(("available_by", "l.entrance_date <= %s", [request.available_by]))

    for key in request.features:
        # A feature the ad does not mention is absent from the JSON, so this gives NULL
        conditions.append((f"feature:{key}", "(l.features ->> %s)::boolean", [key]))

    if request.walk:
        expression = """(
            SELECT min(w.walk_minutes)
            FROM listing_walks w
            JOIN destinations d ON d.id = w.destination_id
            WHERE w.listing_id = l.id AND d.group_key = %s
        ) <= %s"""
        conditions.append(("walk", expression, [request.walk.group_key, request.walk.max_minutes]))

    if request.direct_bus:
        bus = request.direct_bus
        expression = f"""CASE WHEN l.location IS NULL THEN NULL ELSE EXISTS (
            SELECT 1 FROM ({bus_options("l")}) o
            WHERE o.group_key = %s AND o.total_minutes <= %s AND o.morning_trips >= %s
        ) END"""
        values = [bus.group_key, bus.max_minutes, bus.min_morning_trips]
        conditions.append(("direct_bus", expression, values))

    for near in request.nearby:
        name = "nearby:" + "|".join(f"{kind.key}={kind.value}" for kind in near.kinds)
        # Stops at the count it needs instead of counting every place in range, and compares
        # the kinds directly: together about ten times faster than counting all of them
        kinds = " OR ".join(["(p.kind_key = %s AND p.kind_value = %s)"] * len(near.kinds))
        expression = f"""CASE WHEN l.location IS NULL THEN NULL ELSE (
            SELECT count(*) FROM (
                SELECT 1 FROM places p
                WHERE ({kinds}) AND ST_DWithin(p.geom, l.location, %s)
                LIMIT %s
            ) enough
        ) >= %s END"""
        values = [part for kind in near.kinds for part in (kind.key, kind.value)]
        values += [near.within_m, near.count, near.count]
        conditions.append((name, expression, values))
    return [condition for condition in conditions if condition]


def _known(conn: psycopg.Connection, query: str) -> set[str]:
    return {row["name"] for row in conn.execute(query)}


# Where each kind of name in a form is checked. Values the listings hold count as known
# even for gone listings, so a name is never refused just because nothing is active now.
VOCABULARY = {
    "features": "SELECT key AS name FROM features",
    "property_types": "SELECT DISTINCT property_type AS name FROM area_listings "
    "WHERE property_type IS NOT NULL",
    "cities": "SELECT DISTINCT city AS name FROM area_listings",
    "neighborhoods": "SELECT DISTINCT neighborhood AS name FROM area_listings "
    "WHERE neighborhood IS NOT NULL",
    "walk_groups": "SELECT DISTINCT group_key AS name FROM destinations",
    "bus_groups": "SELECT DISTINCT group_key AS name FROM transit_connections",
}


def _check_names(conn: psycopg.Connection, request: SearchRequest) -> None:
    """Refuse a form that names anything the database does not hold.

    A typo would otherwise look like "nothing matches" or, worse, like "unknown for every
    listing": a misspelt destination group made every listing "possible".
    """
    asked: list[tuple[str, str, list[str]]] = [
        ("features", "features", request.features),
        ("property_types", "property_types", request.property_types or []),
        ("cities", "cities", request.cities or []),
        ("neighborhoods", "neighborhoods", request.neighborhoods or []),
        ("walk.group_key", "walk_groups", [request.walk.group_key] if request.walk else []),
        (
            "direct_bus.group_key",
            "bus_groups",
            [request.direct_bus.group_key] if request.direct_bus else [],
        ),
    ]
    for field, vocabulary, names in asked:
        if not names:
            continue
        known = _known(conn, VOCABULARY[vocabulary])
        unknown = [name for name in names if name not in known]
        if unknown:
            raise SearchError(field, "unknown names", unknown, sorted(known))

    kinds = {(kind.key, kind.value) for near in request.nearby for kind in near.kinds}
    if kinds:
        rows = conn.execute("SELECT DISTINCT kind_key, kind_value FROM places")
        known_kinds = {(row["kind_key"], row["kind_value"]) for row in rows}
        missing = sorted(f"{key}={value}" for key, value in kinds - known_kinds)
        if missing:
            raise SearchError(
                "nearby.kinds",
                "no place of these kinds exists in the area; see /api/places/kinds",
                missing,
                [],
            )


SORTS = {
    "price": "l.price ASC NULLS LAST",
    "walk": "walk_minutes ASC NULLS LAST",
    "newest": "l.published_at DESC NULLS LAST",
}


def run_search(conn: psycopg.Connection, request: SearchRequest) -> SearchResult:
    """Run a filled search form. The connection must return rows as dicts."""
    _check_names(conn, request)
    conditions = _conditions(request)

    # Each condition is computed once, as a column c0, c1, ... of a side query, then used
    # twice: to drop listings where it is false, and to report where it is unknown.
    columns = ", ".join(f"({sql}) AS c{i}" for i, (_, sql, _) in enumerate(conditions))
    not_false = " AND ".join(f"checks.c{i} IS NOT FALSE" for i in range(len(conditions)))
    walk_group = request.walk.group_key if request.walk else None
    values = [walk_group, walk_group]
    values += [value for _, _, condition_values in conditions for value in condition_values]
    query = f"""
        SELECT l.id, l.price, l.rooms::float AS rooms, l.size_sqm, l.property_type,
               l.neighborhood, l.location_precision,
               ST_X(l.location::geometry) AS lon, ST_Y(l.location::geometry) AS lat,
               (SELECT min(w.walk_minutes)::float FROM listing_walks w
                JOIN destinations d ON d.id = w.destination_id
                WHERE w.listing_id = l.id AND (%s::text IS NULL OR d.group_key = %s))
                   AS walk_minutes
               {", checks.*" if conditions else ""}
        FROM area_listings l
        {f"CROSS JOIN LATERAL (SELECT {columns}) checks" if conditions else ""}
        WHERE l.status = 'active' {f"AND {not_false}" if conditions else ""}
        ORDER BY {SORTS[request.sort]}, l.id
    """
    rows = conn.execute(query, values).fetchall()

    found = []
    unknown_counts: dict[str, int] = {}
    for row in rows:
        unknown = [name for i, (name, _, _) in enumerate(conditions) if row[f"c{i}"] is None]
        for name in unknown:
            unknown_counts[name] = unknown_counts.get(name, 0) + 1
        found.append(
            Found(
                status="possible" if unknown else "match",
                unknown=unknown,
                **{field: row[field] for field in Found.model_fields if field in row},
            )
        )
    # Matches first; within each group the order chosen by the form is kept
    found.sort(key=lambda listing: listing.status != "match")
    matches = sum(listing.status == "match" for listing in found)
    return SearchResult(
        matches=matches,
        possible=len(found) - matches,
        unknown_counts=unknown_counts,
        listings=found[: request.limit],
    )
