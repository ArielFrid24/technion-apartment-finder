"""Build a demo database with made-up listings, so anyone can run the project without the
private collected data.

Nothing here comes from the collected data. The settings below are written by hand from
general knowledge of Haifa and Nesher: neighbourhood names and rough centres (each checked to
lie in a built-up area), a typical rent per room in each, and how common each feature is.
The two Technion gates are real; they are public.

The made-up listings enter the database the way real ones do: a made-up site serves index
pages and listing pages in the demo source's format (sources/demo), and the real collection
engine, parser and build step take them in. Several runs on successive days give the
listings a history: some leave, some arrive, some drop their price. Then the usual
enrichment runs: walks (by the routing engine if it is running, otherwise estimated from
straight-line distance), embeddings (the real model, or stand-in vectors with
--fake-embeddings) and price estimates.

It refuses to touch a database that holds real data.

Usage (from pipeline/, with the database server running):
  uv run python -m apartments.synthetic                       into apartments_demo
  uv run python -m apartments.synthetic --database NAME --fake-embeddings
Then point the backend at it with POSTGRES_DB=apartments_demo.
"""

import argparse
import hashlib
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg

from apartments.collection import RunReport, run_collection
from apartments.db import connect
from apartments.enrich import walk_areas
from apartments.enrich.embeddings import compute_embeddings
from apartments.enrich.walking import RoutingUnavailable, compute_walks
from apartments.history import MISSED_DAYS_TO_GONE
from apartments.migrate import migrate
from apartments.sources.demo import FORMAT

SOURCE = "demo"
DEFAULT_DATABASE = "apartments_demo"
LISTINGS = 400
DAYS = MISSED_DAYS_TO_GONE + 4  # enough runs for listings to leave by the gone rule
# What changes from one day to the next
LEAVE_PER_DAY = 0.03
ARRIVE_PER_DAY = 0.03
PRICE_DROP_PER_DAY = 0.02
# Ads that give the rent of one room in a shared flat, as some real ones do
PER_ROOMMATE_SHARE = 0.03


@dataclass(frozen=True)
class Neighbourhood:
    name: str
    city: str
    lat: float
    lon: float
    rent_per_room: int  # shekels, before features and noise; a median of about 3,000 overall
    weight: int  # how many listings, relative to the others


NEIGHBOURHOODS = [
    Neighbourhood("נווה שאנן", "חיפה", 32.7840, 35.0140, 760, 9),
    Neighbourhood("רמות רמז", "חיפה", 32.7800, 35.0050, 760, 4),
    Neighbourhood("רמת הדר", "חיפה", 32.7955, 35.0045, 690, 3),
    Neighbourhood("הדר מרכז", "חיפה", 32.8090, 34.9995, 600, 8),
    Neighbourhood("הדר עליון", "חיפה", 32.8045, 34.9940, 640, 5),
    Neighbourhood("מרכז הכרמל", "חיפה", 32.8045, 34.9880, 1000, 5),
    Neighbourhood("אחוזה", "חיפה", 32.7880, 34.9860, 960, 5),
    Neighbourhood("כרמל צרפתי", "חיפה", 32.8000, 34.9840, 920, 3),
    Neighbourhood("קרית אליעזר", "חיפה", 32.8150, 34.9790, 680, 4),
    Neighbourhood("בת גלים", "חיפה", 32.8320, 34.9810, 840, 3),
    Neighbourhood("גבעת עמוס", "נשר", 32.7690, 35.0440, 680, 4),
]
# Feature: (share of ads that mention it, price effect)
FEATURES = {
    "air_conditioning": (0.85, 0.02),
    "parking": (0.35, 0.04),
    "elevator": (0.40, 0.08),
    "balcony": (0.55, 0.03),
    "furnished": (0.30, 0.03),
    "pets_allowed": (0.20, -0.01),
    "roommates_allowed": (0.35, 0.00),
    "renovated": (0.30, 0.06),
    "safe_room": (0.25, 0.07),
    "solar_water_heater": (0.60, 0.00),
    "storage_room": (0.15, 0.01),
    "immediate_entrance": (0.25, 0.00),
}
# Property types, with how common each is
PROPERTY_TYPES = [
    ("apartment", 0.82),
    ("garden_apartment", 0.06),
    ("studio", 0.06),
    ("penthouse", 0.03),
    ("housing_unit", 0.03),
]

OPENINGS = ["דירה", "דירה מקסימה", "דירה מרווחת", "להשכרה דירה", "דירה נעימה"]
QUALITIES = [
    "שקטה",
    "מוארת",
    "מאווררת",
    "עם נוף לים",
    "בבניין מטופח",
    "ברחוב שקט",
    "עם מטבח חדש",
    "עם חלונות גדולים",
]
NEARBY = ["קרוב לסופר", "קרוב לתחבורה ציבורית", "ליד פארק", "קרוב לטכניון", "ליד מרכז קניות"]
SUITS = ["מתאימה לזוג", "מתאימה לסטודנטים", "מתאימה לשותפים", "מתאימה למשפחה"]
FURNITURE = ["מקרר", "מכונת כביסה", "ספה", "מיטה זוגית", "שולחן אוכל", "ארון בגדים"]
STREETS = ["הרצל", "הנביאים", "מוריה", "חורב", "אלנבי", "הגפן", "התשבי", "פבזנר", "יפה נוף"]

# Made-up places near each neighbourhood: (key, value, Hebrew name, how many)
PLACES = [
    ("shop", "supermarket", "סופר", 3),
    ("amenity", "pharmacy", "בית מרקחת", 2),
    ("amenity", "cafe", "בית קפה", 3),
    ("amenity", "kindergarten", "גן ילדים", 2),
    ("leisure", "park", "גינה ציבורית", 2),
    ("leisure", "fitness_centre", "חדר כושר", 1),
    ("amenity", "post_office", "דואר", 1),
    ("leisure", "dog_park", "גינת כלבים", 1),
    ("leisure", "sports_centre", "מרכז ספורט", 1),
]
# Less common places, one in some neighbourhoods: (key, value, Hebrew name, neighbourhoods)
RARE_PLACES = [
    ("shop", "mall", "קניון", ["הדר מרכז", "נווה שאנן"]),
    ("railway", "station", "תחנת רכבת", ["בת גלים", "קרית אליעזר"]),
]
BUS_STOPS_PER_NEIGHBOURHOOD = 5
# A point from longitude and latitude, in SQL
POINT = "ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography"


def offset(lat: float, lon: float, rng: random.Random, within_m: float) -> tuple[float, float]:
    """A random point within within_m metres of (lat, lon)."""
    distance = within_m * math.sqrt(rng.random())
    angle = rng.random() * 2 * math.pi
    d_lat = distance * math.cos(angle) / 111_320
    d_lon = distance * math.sin(angle) / (111_320 * math.cos(math.radians(lat)))
    return lat + d_lat, lon + d_lon


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    d_lat = (a[0] - b[0]) * 111_320
    d_lon = (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0]))
    return math.hypot(d_lat, d_lon)


def make_listing(listing_id: str, rng: random.Random, today: date) -> dict[str, Any]:
    """One listing's data, in the demo source's format."""
    place = rng.choices(NEIGHBOURHOODS, weights=[n.weight for n in NEIGHBOURHOODS])[0]
    kind = rng.choices([t for t, _ in PROPERTY_TYPES], weights=[w for _, w in PROPERTY_TYPES])[0]
    rooms = 1.0 if kind == "studio" else rng.choice([1.5, 2, 2.5, 3, 3, 3.5, 4, 4, 4.5, 5])
    size = round(rooms * rng.uniform(20, 28) + rng.uniform(5, 20))
    ticked = {name: rng.random() < share for name, (share, _) in FEATURES.items()}
    effect = sum(FEATURES[name][1] for name, on in ticked.items() if on)
    price = (600 + place.rent_per_room * rooms) * (1 + effect) * rng.lognormvariate(0, 0.12)
    if rooms >= 3 and rng.random() < PER_ROOMMATE_SHARE:
        # Some ads give the rent of one room in a shared flat, as real ones do
        price /= rooms - 1
    floors = rng.randint(2, 9)
    has_number = rng.random() < 0.75
    lat, lon = offset(place.lat, place.lon, rng, 450)

    qualities = rng.sample(QUALITIES, rng.randint(0, 2))
    parts = [rng.choice(OPENINGS), f"{rooms:g} חדרים", *qualities]
    sentence = " ".join(parts[:1]) + " של " + ", ".join(parts[1:]) + "."
    extras = [rng.choice(NEARBY), rng.choice(SUITS)] + [
        "ניתן להכניס בעלי חיים." if ticked["pets_allowed"] else "",
        "הדירה משופצת." if ticked["renovated"] else "",
    ]
    description = sentence + " " + ". ".join(e for e in extras if e) + "."
    entrance = today + timedelta(days=rng.choice([0, 0, 14, 30, 45, 60]))
    return {
        "id": listing_id,
        "rent": int(round(price / 50) * 50),
        "kind": kind,
        "advertiser": rng.choice(["private", "private", "agency"]),
        "rooms": rooms,
        "area_sqm": size,
        "floor": rng.randint(0, floors),
        "floors_in_building": floors,
        "available_from": entrance.isoformat(),
        "city": place.city,
        "neighbourhood": place.name,
        "street": rng.choice(STREETS),
        "house_number": rng.randint(1, 60) if has_number else None,
        "lat": lat,
        "lon": lon,
        "text": description,
        "furniture": rng.sample(FURNITURE, 3) if ticked["furnished"] else [],
        "features": ticked,
        "posted_at": (today - timedelta(days=rng.randint(0, 40))).isoformat() + " 10:00:00",
    }


class DemoSite:
    """The made-up site: {id: listing data}, served as the demo source's pages."""

    def __init__(self, listings: dict[str, dict[str, Any]]):
        self.listings = listings

    def index_page(self, area: str, page: int) -> dict[str, Any]:
        rows = [
            {"id": listing_id, "rent": data["rent"]}
            for listing_id, data in self.listings.items()
            if data["city"] == area
        ]
        return {"results": rows, "page_count": 1}

    def detail_page(self, listing_id: str) -> dict[str, Any] | None:
        data = self.listings.get(listing_id)
        return None if data is None else {"listing": data}

    def change(self, rng: random.Random, today: date, new_id: Callable[[], str], size: int) -> None:
        """One day on the market: some listings leave, some arrive, some drop their price."""
        for listing_id in rng.sample(
            sorted(self.listings), int(len(self.listings) * LEAVE_PER_DAY)
        ):
            del self.listings[listing_id]
        for _ in range(int(size * ARRIVE_PER_DAY)):
            listing_id = new_id()
            self.listings[listing_id] = make_listing(listing_id, rng, today)
        for listing_id in rng.sample(
            sorted(self.listings), int(len(self.listings) * PRICE_DROP_PER_DAY)
        ):
            data = self.listings[listing_id]
            data["rent"] = int(round(data["rent"] * rng.uniform(0.9, 0.97) / 50) * 50)


def refuse_real_data(conn: psycopg.Connection) -> None:
    exists = conn.execute("SELECT to_regclass('listing_sources') IS NOT NULL").fetchone()[0]
    if exists:
        real = conn.execute(
            "SELECT count(*) FROM listing_sources WHERE source <> %s", (SOURCE,)
        ).fetchone()[0]
        if real:
            raise SystemExit(f"This database holds {real} real listings. Use another database.")


def create_database(name: str) -> None:
    admin = connect()
    admin.autocommit = True
    if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
        admin.execute(f'CREATE DATABASE "{name}"')
    admin.close()


def add_places(conn: psycopg.Connection, rng: random.Random) -> None:
    """Made-up shops, parks and bus stops near each neighbourhood, with direct buses."""
    conn.execute("DELETE FROM places WHERE osm_id >= 9000000000")
    conn.execute("DELETE FROM transit_stops")
    conn.execute("DELETE FROM transit_routes")
    osm_id = 9_000_000_000
    rows = []
    for place in NEIGHBOURHOODS:
        for key, value, label, count in PLACES:
            for i in range(count):
                lat, lon = offset(place.lat, place.lon, rng, 700)
                osm_id += 1
                rows.append((osm_id, key, value, f"{label} {place.name} {i + 1}", lon, lat))
        for key, value, label, where in RARE_PLACES:
            if place.name in where:
                lat, lon = offset(place.lat, place.lon, rng, 700)
                osm_id += 1
                rows.append((osm_id, key, value, f"{label} {place.name}", lon, lat))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO places (osm_type, osm_id, kind_key, kind_value, name, tags, geom) "
            f"VALUES ('node', %s, %s, %s, %s, '{{}}', {POINT})",
            rows,
        )

    gate = (32.77852, 35.01564)  # the Neve Sha'anan gate
    conn.execute(
        "INSERT INTO transit_stops (stop_id, name, location) VALUES "
        f"('demo-technion', 'הטכניון/שער נווה שאנן', {POINT})",
        (gate[1] + 0.0008, gate[0] + 0.0004),
    )
    lines = [("demo-11", "11"), ("demo-19", "19"), ("demo-31", "31")]
    for route_id, line in lines:
        conn.execute(
            "INSERT INTO transit_routes (route_id, agency, short_name, long_name) "
            "VALUES (%s, 'אגד', %s, 'קו הדגמה')",
            (route_id, line),
        )
    for n, place in enumerate(NEIGHBOURHOODS):
        for i in range(BUS_STOPS_PER_NEIGHBOURHOOD):
            lat, lon = offset(place.lat, place.lon, rng, 600)
            stop_id = f"demo-stop-{n}-{i}"
            conn.execute(
                f"INSERT INTO transit_stops (stop_id, name, location) VALUES (%s, %s, {POINT})",
                (stop_id, f"{place.name}/{rng.choice(STREETS)}", lon, lat),
            )
            conn.execute(
                "INSERT INTO places (osm_type, osm_id, kind_key, kind_value, name, tags, geom) "
                f"VALUES ('node', %s, 'highway', 'bus_stop', %s, '{{}}', {POINT})",
                (9_100_000_000 + n * 100 + i, f"{place.name}/{i + 1}", lon, lat),
            )
            route_id, _ = lines[(n + i) % len(lines)]
            ride = round(metres((lat, lon), gate) / 300 + 3, 1)
            morning = rng.choice([2, 4, 6, 8, 12])
            conn.execute(
                "INSERT INTO transit_stop_routes (stop_id, route_id, direction_id, headsign, "
                "weekday_trips, morning_trips) VALUES (%s, %s, 0, 'הטכניון', %s, %s)",
                (stop_id, route_id, morning * 7, morning),
            )
            conn.execute(
                "INSERT INTO transit_connections (stop_id, group_key, route_id, direction_id, "
                "ride_minutes, arrival_stop_id, weekday_trips, morning_trips) "
                "VALUES (%s, 'technion', %s, 0, %s, 'demo-technion', %s, %s)",
                (stop_id, route_id, ride, morning * 7, morning),
            )


def estimate_walks(conn: psycopg.Connection, rng: random.Random) -> int:
    """Walks from straight-line distance, for when the routing engine is not running.

    A typical detour of 1.35 times the straight line, at 75 metres a minute; the climb is a
    rough guess from the distance. Marked with their own engine name.
    """
    gates = conn.execute(
        "SELECT id, ST_Y(location::geometry), ST_X(location::geometry) FROM destinations"
    ).fetchall()
    listings = conn.execute(
        "SELECT id, ST_Y(location::geometry), ST_X(location::geometry) FROM listings "
        "WHERE location IS NOT NULL"
    ).fetchall()
    rows = []
    for listing_id, lat, lon in listings:
        for gate_id, g_lat, g_lon in gates:
            walked = metres((lat, lon), (g_lat, g_lon)) * 1.35
            climb = round(walked * rng.uniform(0.0, 0.06))
            rows.append(
                (listing_id, gate_id, round(walked / 75, 1), round(walked), climb,
                 round(climb * rng.uniform(0.1, 0.6)), "synthetic-straight-line")
            )  # fmt: skip
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO listing_walks (listing_id, destination_id, walk_minutes, walk_metres, "
            "climb_m, descent_m, engine, origin) VALUES (%s, %s, %s, %s, %s, %s, %s, "
            "(SELECT location FROM listings WHERE id = %s)) ON CONFLICT DO NOTHING",
            [(*row, row[0]) for row in rows],
        )
    return len(listings)


def next_day(conn: psycopg.Connection, progress: Callable[[str], None] = print) -> RunReport:
    """One more day on the made-up market, collected like a real run (the daily job's demo).

    The site is rebuilt from the latest stored page of every listing still active, then
    changed as on any other day.
    """
    refuse_real_data(conn)
    pages = conn.execute(
        """
        SELECT DISTINCT ON (r.external_id) r.external_id, r.payload
        FROM raw_posts r
        JOIN listing_sources s ON s.source = r.source AND s.external_id = r.external_id
        JOIN listings l ON l.id = s.listing_id
        WHERE r.source = %s AND r.kind = 'listing_page' AND l.status = 'active'
        ORDER BY r.external_id, r.first_fetched_at DESC, r.id DESC
        """,
        (SOURCE,),
    ).fetchall()
    site = DemoSite(dict(pages))
    last = conn.execute(
        "SELECT max(substring(external_id from 5)::int) FROM listing_sources WHERE source = %s",
        (SOURCE,),
    ).fetchone()[0]
    counter = last or 0

    def new_id() -> str:
        nonlocal counter
        counter += 1
        return f"demo{counter:05d}"

    rng = random.Random(counter)
    site.change(rng, datetime.now(UTC).date(), new_id, max(len(site.listings), 1))
    return run_collection(conn, FORMAT, site, source=SOURCE, progress=progress)


def stand_in_encoder(texts: list[str]) -> list[list[float]]:
    """Fixed vectors made from each text's fingerprint, for CI: no model download."""
    vectors = []
    for text in texts:
        seed = int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16)
        rng = random.Random(seed)
        vector = [rng.gauss(0, 1) for _ in range(768)]
        norm = math.sqrt(sum(v * v for v in vector))
        vectors.append([v / norm for v in vector])
    return vectors


def build(conn: psycopg.Connection, *, listings: int, seed: int, fake_embeddings: bool) -> dict:
    rng = random.Random(seed)
    refuse_real_data(conn)
    migrate(conn)
    add_places(conn, rng)
    conn.commit()

    start = datetime.now(UTC).replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(
        days=DAYS
    )
    counter = 0

    def new_id() -> str:
        nonlocal counter
        counter += 1
        return f"demo{counter:05d}"

    site = DemoSite({})
    for _ in range(listings):
        listing_id = new_id()
        site.listings[listing_id] = make_listing(listing_id, rng, start.date())

    for day in range(DAYS):
        now = start + timedelta(days=day)
        if day:
            site.change(rng, now.date(), new_id, listings)
        run_collection(conn, FORMAT, site, source=SOURCE, now=now, commit=True)

    try:
        walked, _ = compute_walks(conn)
        walks = f"{walked} listings routed by the routing engine"
    except RoutingUnavailable:
        walks = f"{estimate_walks(conn, rng)} listings estimated from straight-line distance"
    conn.commit()

    embedded = compute_embeddings(conn, stand_in_encoder if fake_embeddings else None)
    areas = walk_areas.compute(conn)

    from apartments.models import price_estimates

    estimates = price_estimates.estimate(conn)
    price_estimates.store(conn, estimates)
    conn.commit()
    counts = conn.execute(
        "SELECT count(*) FILTER (WHERE status = 'active'), count(*) FILTER (WHERE status = 'gone') "
        "FROM listings"
    ).fetchone()
    return {
        "active": counts[0],
        "gone": counts[1],
        "runs": DAYS,
        "walks": walks,
        "embeddings": embedded,
        "walk_areas": areas,
        "price_estimates": len(estimates),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a demo database with made-up listings.")
    parser.add_argument("--database", default=DEFAULT_DATABASE)
    parser.add_argument("--listings", type=int, default=LISTINGS)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--fake-embeddings", action="store_true", help="no model download")
    args = parser.parse_args()
    create_database(args.database)
    with connect(dbname=args.database) as conn:
        summary = build(
            conn, listings=args.listings, seed=args.seed, fake_embeddings=args.fake_embeddings
        )
    print(f"demo database {args.database!r}: {summary}")


if __name__ == "__main__":
    main()
