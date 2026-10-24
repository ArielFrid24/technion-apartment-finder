"""Walking from each listing to each destination: time, distance and climbing, from Valhalla.

Valhalla runs as a service in Docker (see docker-compose.yml). It knows the street network
from OpenStreetMap and the height of every street from elevation data, so its walking times
account for hills. For each listing and destination this asks it for the walking route,
with the height of the ground every 30 metres along it, and stores:

  - the walking time and distance,
  - the total climb and the total descent along the route.

Total climb, not the difference between start and end: a walk that drops 64 metres into a
valley and climbs 151 out of it is a 151 metre climb, though the end is only 87 metres higher.
The descent on the way there is the climb on the way back, so both directions are covered.

Only listings with no stored walk from the current settings are sent, so running this after
each update costs only the new listings.

Usage: uv run python -m apartments.enrich.walking [--all]
"""

import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import psycopg

from apartments.db import connect

VALHALLA_URL = "http://127.0.0.1:8002"
# Stored with every result. Change it when the settings below change, and the old rows are
# recomputed on the next run. Version 2 added the climb and descent.
ENGINE = "valhalla-pedestrian-2"
# Valhalla's own model of a person on foot, with its default settings (5.1 km/h on the flat)
COSTING = "pedestrian"
# Metres between the height samples along a route: the resolution of the elevation data
ELEVATION_INTERVAL = 30
# A rise or fall is counted only once it reaches this many metres. The elevation data carries
# a few metres of noise, and adding up every small wobble would count noise as climbing. On a
# sample of 60 real routes, 3 metres lowered the average climb from 216 to 183 metres.
CLIMB_THRESHOLD = 3.0
# Routes requested at the same time. Valhalla answers several at once.
PARALLEL_REQUESTS = 8
# Valhalla's error codes for "there is no walking route between these points"
NO_ROUTE_ERRORS = {171, 442}

Point = tuple[float, float]  # (longitude, latitude)


class RoutingUnavailable(Exception):
    """The routing engine did not answer, or answered with an error other than "no route"."""


@dataclass
class Walk:
    minutes: float
    metres: int
    climb_m: int
    descent_m: int


def climb_and_descent(heights: list[float], threshold: float = CLIMB_THRESHOLD) -> tuple[int, int]:
    """Total metres climbed and descended along a list of heights.

    A change counts only once it reaches the threshold from the last counted height. A slow
    rise of 1 metre at a time still counts in full, since it adds up past the threshold;
    a wobble of 2 metres up and down counts as nothing.
    """
    climb = descent = 0.0
    if not heights:
        return 0, 0
    reference = heights[0]
    for height in heights[1:]:
        if height - reference >= threshold:
            climb += height - reference
            reference = height
        elif reference - height >= threshold:
            descent += reference - height
            reference = height
    return round(climb), round(descent)


def walking_route(source: Point, target: Point, url: str = VALHALLA_URL) -> Walk | None:
    """The walk from source to target, or None if there is no walking route."""
    body = {
        "locations": [{"lon": source[0], "lat": source[1]}, {"lon": target[0], "lat": target[1]}],
        "costing": COSTING,
        "elevation_interval": ELEVATION_INTERVAL,
        "units": "kilometers",
    }
    request = urllib.request.Request(
        f"{url}/route",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as e:
        detail = e.read()
        try:
            code = json.loads(detail).get("error_code")
        except ValueError:
            code = None
        if code in NO_ROUTE_ERRORS:
            return None
        raise RoutingUnavailable(f"Valhalla answered {e.code}: {detail[:300]!r}") from e
    except OSError as e:
        raise RoutingUnavailable(f"Valhalla is not reachable at {url}: {e}") from e

    summary = answer["trip"]["summary"]
    heights = answer["trip"]["legs"][0].get("elevation") or []
    climb, descent = climb_and_descent(heights)
    return Walk(round(summary["time"] / 60, 1), round(summary["length"] * 1000), climb, descent)


def compute_walks(
    conn: psycopg.Connection,
    *,
    everything: bool = False,
    listing_ids: list[int] | None = None,
    url: str = VALHALLA_URL,
    commit: bool = True,
) -> tuple[int, int]:
    """Compute and store the missing walks. Returns (listings done, listings with no route).

    listing_ids limits the work to those listings. Progress is saved after every batch;
    commit=False is for the tests.
    """
    destinations = conn.execute(
        "SELECT id, ST_X(location::geometry), ST_Y(location::geometry) "
        "FROM destinations ORDER BY id"
    ).fetchall()
    if not destinations:
        return 0, 0

    # A listing needs computing when any destination lacks a walk from the current settings
    # and from where the listing is now (an ad's address can be corrected)
    listings = conn.execute(
        """
        SELECT l.id, ST_X(l.location::geometry), ST_Y(l.location::geometry)
        FROM listings l
        WHERE l.location IS NOT NULL
          AND (%(ids)s::bigint[] IS NULL OR l.id = ANY(%(ids)s))
          AND (%(everything)s OR (
                SELECT count(*) FROM listing_walks w
                WHERE w.listing_id = l.id AND w.engine = %(engine)s
                  AND ST_Equals(w.origin::geometry, l.location::geometry)
              ) < %(destinations)s)
        ORDER BY l.id
        """,
        {
            "ids": listing_ids,
            "everything": everything,
            "engine": ENGINE,
            "destinations": len(destinations),
        },
    ).fetchall()

    done = unreachable = 0
    batch_size = 100
    with ThreadPoolExecutor(PARALLEL_REQUESTS) as pool:
        for start in range(0, len(listings), batch_size):
            batch = listings[start : start + batch_size]
            pairs = [
                (listing_id, (lon, lat), destination_id, (d_lon, d_lat))
                for listing_id, lon, lat in batch
                for destination_id, d_lon, d_lat in destinations
            ]
            walks = list(pool.map(lambda pair: walking_route(pair[1], pair[3], url), pairs))
            rows = []
            routed: dict[int, bool] = {}
            for (listing_id, _, destination_id, _), walk in zip(pairs, walks, strict=True):
                routed[listing_id] = routed.get(listing_id, False) or walk is not None
                rows.append(
                    (
                        listing_id,
                        destination_id,
                        walk and walk.minutes,
                        walk and walk.metres,
                        walk and walk.climb_m,
                        walk and walk.descent_m,
                        ENGINE,
                        listing_id,
                    )
                )
            unreachable += sum(not any_route for any_route in routed.values())
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO listing_walks (listing_id, destination_id, walk_minutes,
                                               walk_metres, climb_m, descent_m, engine,
                                               origin)
                    VALUES (%s, %s, %s, %s, %s, %s, %s,
                            (SELECT location FROM listings WHERE id = %s))
                    ON CONFLICT (listing_id, destination_id) DO UPDATE
                    SET walk_minutes = EXCLUDED.walk_minutes,
                        walk_metres = EXCLUDED.walk_metres,
                        climb_m = EXCLUDED.climb_m,
                        descent_m = EXCLUDED.descent_m,
                        engine = EXCLUDED.engine,
                        origin = EXCLUDED.origin,
                        computed_at = now()
                    """,
                    rows,
                )
            if commit:
                conn.commit()
            done += len(batch)
    return done, unreachable


def main() -> None:
    with connect() as conn:
        done, unreachable = compute_walks(conn, everything="--all" in sys.argv)
    print(f"walks computed for {done} listings ({unreachable} with no walking route)")


if __name__ == "__main__":
    main()
