"""The areas reachable on foot from the Technion's gates in 10, 15 and 20 minutes, for the map.

The routing engine (Valhalla) draws, for each gate, the area a walker reaches within each time
along real streets, hills included; this is called an isochrone. The gates of a group are
merged into one area per time, so the map shows "within 15 minutes of any gate".

Without the routing engine (the demo data in CI, for one), each area is estimated as a circle:
the distance walked in that time at 75 metres a minute, shortened by a typical detour of 1.35.

Usage: uv run python -m apartments.enrich.walk_areas
"""

import json
import urllib.error
import urllib.request

import psycopg

from apartments.db import connect
from apartments.enrich.walking import VALHALLA_URL

MINUTES = (10, 15, 20)
ENGINE = "valhalla-isochrone-1"
ESTIMATE = "circle-estimate"
METRES_A_MINUTE = 75
DETOUR = 1.35


def isochrones(lon: float, lat: float, url: str = VALHALLA_URL) -> dict[int, dict]:
    """{minutes: GeoJSON polygon} around one point, from the routing engine."""
    body = {
        "locations": [{"lat": lat, "lon": lon}],
        "costing": "pedestrian",
        "contours": [{"time": m} for m in MINUTES],
        "polygons": True,
        # Smooth the edges a little: the map shows them as soft areas, not exact borders
        "denoise": 0.5,
        "generalize": 20,
    }
    request = urllib.request.Request(
        f"{url}/isochrone",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        features = json.load(response)["features"]
    return {int(f["properties"]["contour"]): f["geometry"] for f in features}


def compute(conn: psycopg.Connection, url: str = VALHALLA_URL) -> str:
    """Replace the stored areas. Returns how they were worked out. Does not commit."""
    gates = conn.execute(
        "SELECT group_key, ST_X(location::geometry), ST_Y(location::geometry) FROM destinations"
    ).fetchall()
    try:
        shapes = [(group, isochrones(lon, lat, url)) for group, lon, lat in gates]
        engine = ENGINE
    except (urllib.error.URLError, OSError, KeyError, ValueError):
        shapes = []
        engine = ESTIMATE

    conn.execute("DELETE FROM walk_areas")
    for minutes in MINUTES:
        for group in sorted({g for g, _, _ in gates}):
            if engine == ENGINE:
                parts = [json.dumps(s[minutes]) for g, s in shapes if g == group]
                conn.execute(
                    """
                    INSERT INTO walk_areas (group_key, minutes, area, engine)
                    SELECT %s, %s, ST_Multi(ST_Union(shape))::geography, %s
                    FROM unnest(%s::text[]) AS part,
                         ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(part), 4326)) AS shape
                    """,
                    (group, minutes, engine, parts),
                )
            else:
                radius = minutes * METRES_A_MINUTE / DETOUR
                conn.execute(
                    """
                    INSERT INTO walk_areas (group_key, minutes, area, engine)
                    SELECT group_key, %s,
                           ST_Multi(ST_Union(ST_Buffer(location, %s)::geometry))::geography, %s
                    FROM destinations WHERE group_key = %s GROUP BY group_key
                    """,
                    (minutes, radius, engine, group),
                )
    return engine


def main() -> None:
    with connect() as conn:
        engine = compute(conn)
    print(f"walking areas of {', '.join(map(str, MINUTES))} minutes stored ({engine})")


if __name__ == "__main__":
    main()
