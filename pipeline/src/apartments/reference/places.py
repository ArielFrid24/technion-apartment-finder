"""Load the places of the area from the OpenStreetMap extract into the places table.

The extract is the same file the routing engine was built from (data/valhalla/), so places
and walking times describe the same map. Nothing here names a kind of place: whatever
carries one of OpenStreetMap's "this is a place" tag families is taken, with all its tags.

The table is replaced as a whole on every run.

Usage: uv run python -m apartments.reference.places [file.osm.pbf]
"""

import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import osmium
import psycopg
from psycopg.types.json import Jsonb

from apartments.db import connect

DEFAULT_FILE = (
    Path(__file__).parents[4] / "data" / "valhalla" / "israel-and-palestine-latest.osm.pbf"
)

# The tag families OpenStreetMap uses to say "this is a place". The first one an object
# carries is its main kind.
PLACE_KEYS = (
    "amenity",
    "shop",
    "leisure",
    "tourism",
    "healthcare",
    "office",
    "craft",
    "sport",
    "public_transport",
)
# Keys that mostly describe roads and tracks, where only these values are places
STOP_VALUES = {"highway": {"bus_stop"}, "railway": {"station", "halt", "tram_stop"}}

# How far beyond the outermost listings to take places, in degrees (about 1.5 km)
MARGIN_DEGREES = 0.015
# Used when there are no listings yet: Haifa and Nesher
DEFAULT_BOX = (34.94, 32.74, 35.10, 32.86)

Box = tuple[float, float, float, float]  # west, south, east, north


@dataclass
class Place:
    osm_type: str
    osm_id: int
    kind_key: str
    kind_value: str
    name: str | None
    name_en: str | None
    tags: dict[str, str]
    wkb_hex: str  # the shape, in the standard text form PostGIS reads


def main_kind(tags: dict[str, str]) -> tuple[str, str] | None:
    """The main kind of a tagged object, or None if it is not a place.

    A stop is checked first: a bus stop also carries the vaguer public_transport=platform,
    and "bus_stop" is the more useful name for it. All its tags are stored either way.
    """
    for key, values in STOP_VALUES.items():
        if tags.get(key) in values:
            return key, tags[key]
    for key in PLACE_KEYS:
        if key in tags:
            return key, tags[key]
    return None


def read_places(path: Path, box: Box) -> Iterator[Place]:
    """Every place in the file that lies inside the box.

    A point object gives a point. A closed outline or a multipolygon gives its area.
    """
    west, south, east, north = box

    def inside(location) -> bool:
        return west <= location.lon <= east and south <= location.lat <= north

    factory = osmium.geom.WKBFactory()
    objects = (
        osmium.FileProcessor(str(path))
        .with_locations()
        .with_areas()
        .with_filter(osmium.filter.KeyFilter(*PLACE_KEYS, *STOP_VALUES))
    )
    for obj in objects:
        if obj.is_node():
            if not inside(obj.location):
                continue
            osm_type, osm_id = "node", obj.id
        elif obj.is_area():
            # An area counts as inside when the first point of its outline is
            first_ring = next(iter(obj.outer_rings()), None)
            if first_ring is None or not inside(next(iter(first_ring)).location):
                continue
            osm_type, osm_id = ("way" if obj.from_way() else "relation"), obj.orig_id()
        else:
            continue  # the outlines themselves; their areas are handled above

        tags = dict(obj.tags)
        kind = main_kind(tags)
        if kind is None:
            continue
        try:
            shape = factory.create_point(obj) if obj.is_node() else factory.create_multipolygon(obj)
        except RuntimeError:
            continue  # a broken outline in the map data
        yield Place(
            osm_type=osm_type,
            osm_id=osm_id,
            kind_key=kind[0],
            kind_value=kind[1],
            name=tags.get("name") or tags.get("name:he"),
            name_en=tags.get("name:en"),
            tags=tags,
            wkb_hex=shape,
        )


def listings_box(conn: psycopg.Connection) -> Box:
    """The box around all listings, widened by the margin."""
    row = conn.execute(
        """
        SELECT min(ST_X(location::geometry)), min(ST_Y(location::geometry)),
               max(ST_X(location::geometry)), max(ST_Y(location::geometry))
        FROM listings
        WHERE location IS NOT NULL
        """
    ).fetchone()
    if row[0] is None:
        return DEFAULT_BOX
    west, south, east, north = row
    return (
        west - MARGIN_DEGREES,
        south - MARGIN_DEGREES,
        east + MARGIN_DEGREES,
        north + MARGIN_DEGREES,
    )


def load_places(conn: psycopg.Connection, places: Iterator[Place]) -> int:
    """Replace the contents of the places table. Returns how many places were stored."""
    conn.execute("TRUNCATE places RESTART IDENTITY")
    rows = [
        (
            p.osm_type,
            p.osm_id,
            p.kind_key,
            p.kind_value,
            p.name,
            p.name_en,
            Jsonb(p.tags),
            p.wkb_hex,
        )
        for p in places
    ]
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO places (osm_type, osm_id, kind_key, kind_value, name, name_en, tags, geom)
            VALUES (%s, %s, %s, %s, %s, %s, %s,
                    ST_SetSRID(ST_MakeValid(%s::geometry), 4326)::geography)
            ON CONFLICT (osm_type, osm_id) DO NOTHING
            """,
            rows,
        )
    return conn.execute("SELECT count(*) FROM places").fetchone()[0]


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_FILE
    with connect() as conn:
        box = listings_box(conn)
        print(f"reading {path.name} for the area {tuple(round(v, 3) for v in box)}")
        stored = load_places(conn, read_places(path, box))
        kinds = Counter(
            dict(
                conn.execute(
                    "SELECT kind_key || '=' || kind_value, count(*) FROM places GROUP BY 1"
                ).fetchall()
            )
        )
    print(f"{stored} places stored, of {len(kinds)} kinds. The most common:")
    for kind, count in kinds.most_common(15):
        print(f"  {count:>5}  {kind}")


if __name__ == "__main__":
    main()
