"""Load bus stops, lines and direct rides to each destination from the public transit feed.

The feed is the Ministry of Transport's timetable for the whole country, in the standard
GTFS format: a zip of text tables. It is far too large to store, so this reads it once and
keeps summaries for the area of the listings, for one ordinary weekday:

  - the stops,
  - which lines serve each stop and how often,
  - for each stop, the lines that reach a destination (the Technion) with no change of bus,
    how long the scheduled ride is, and how many run in the morning.

A "destination stop" is a stop inside a destination's area (the campus outline) or close to
one of its points (the gates). The tables are replaced as a whole on every run.

Usage: uv run python -m apartments.reference.transit [feed.zip]
"""

import csv
import io
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg

from apartments.db import connect
from apartments.reference.places import Box, listings_box

DEFAULT_FILE = Path(__file__).parents[4] / "data" / "gtfs" / "israel-public-transportation.zip"
FEED_URL = "https://gtfs.mot.gov.il/gtfsfiles/israel-public-transportation.zip"

# A stop this close to a destination point (a gate) counts as a destination stop, in metres
NEAR_DESTINATION_METRES = 250
# The morning window that frequencies are counted in, as seconds after midnight
MORNING = (7 * 3600, 9 * 3600)
NO_SERVICE = "1"  # GTFS: the bus does not pick up, or does not let off, at this stop


@dataclass
class Stop:
    stop_id: str
    code: str
    name: str
    lon: float
    lat: float


@dataclass
class StopRoute:
    """How one line serves one stop on the chosen day."""

    weekday_trips: int = 0
    morning_trips: int = 0
    headsigns: Counter = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.headsigns = Counter()


@dataclass
class Connection:
    """The direct rides of one line from one stop to a destination group."""

    ride_seconds: list[int]
    arrival_stops: Counter
    morning_trips: int = 0


def read_table(feed: zipfile.ZipFile, name: str) -> Iterator[dict[str, str]]:
    """The rows of one of the feed's tables, as dicts."""
    with feed.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))


def seconds(clock: str) -> int:
    """ "07:30:00" as seconds after midnight. Feeds write past midnight as "25:10:00"."""
    hours, minutes, secs = clock.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + int(secs)


def read_stops(feed: zipfile.ZipFile, box: Box) -> dict[str, Stop]:
    """The stops inside the box."""
    west, south, east, north = box
    stops = {}
    for row in read_table(feed, "stops.txt"):
        lon, lat = float(row["stop_lon"]), float(row["stop_lat"])
        if west <= lon <= east and south <= lat <= north:
            stops[row["stop_id"]] = Stop(
                row["stop_id"], row.get("stop_code", ""), row["stop_name"], lon, lat
            )
    return stops


def pick_weekday(feed: zipfile.ZipFile) -> date:
    """An ordinary weekday the feed covers: the first Tuesday a week into its first period.

    A Tuesday is far from the weekend, and a week in avoids a partial first week.
    """
    starts = [row["start_date"] for row in read_table(feed, "calendar.txt")]
    day = datetime.strptime(min(starts), "%Y%m%d").date() + timedelta(days=7)
    while day.weekday() != 1:  # Monday is 0, so Tuesday is 1
        day += timedelta(days=1)
    return day


def services_on(feed: zipfile.ZipFile, day: date) -> set[str]:
    """The service ids that run on this date."""
    weekday = day.strftime("%A").lower()
    stamp = day.strftime("%Y%m%d")
    return {
        row["service_id"]
        for row in read_table(feed, "calendar.txt")
        if row[weekday] == "1" and row["start_date"] <= stamp <= row["end_date"]
    }


def summarise(
    feed: zipfile.ZipFile,
    stop_ids: set[str],
    destination_stops: dict[str, set[str]],
    day: date,
) -> tuple[dict[tuple[str, str, int], StopRoute], dict[tuple[str, str, str, int], Connection]]:
    """Read the timetable of one day and summarise it for the given stops.

    Returns
      {(stop, route, direction): how the line serves the stop}
      {(stop, group, route, direction): the direct rides from the stop to that group}
    """
    services = services_on(feed, day)
    trips = {
        row["trip_id"]: (row["route_id"], int(row["direction_id"] or 0), row["trip_headsign"])
        for row in read_table(feed, "trips.txt")
        if row["service_id"] in services
    }

    # The calls each trip makes at our stops: (order on the trip, stop, time, picks up, lets off)
    calls: dict[str, list[tuple[int, str, int, bool, bool]]] = defaultdict(list)
    for row in read_table(feed, "stop_times.txt"):
        if row["stop_id"] in stop_ids and row["trip_id"] in trips:
            calls[row["trip_id"]].append(
                (
                    int(row["stop_sequence"]),
                    row["stop_id"],
                    seconds(row["departure_time"]),
                    row.get("pickup_type") != NO_SERVICE,
                    row.get("drop_off_type") != NO_SERVICE,
                )
            )

    stop_routes: dict[tuple[str, str, int], StopRoute] = defaultdict(StopRoute)
    connections: dict[tuple[str, str, str, int], Connection] = {}
    for trip_id, trip_calls in calls.items():
        route_id, direction, headsign = trips[trip_id]
        trip_calls.sort()
        for _, stop_id, time, picks_up, _ in trip_calls:
            if not picks_up:
                continue
            served = stop_routes[(stop_id, route_id, direction)]
            served.weekday_trips += 1
            served.morning_trips += MORNING[0] <= time < MORNING[1]
            served.headsigns[headsign] += 1

        for group, arrival_ids in destination_stops.items():
            # Walk the trip backwards, remembering the nearest destination stop still ahead
            ahead: tuple[str, int] | None = None
            for _, stop_id, time, picks_up, lets_off in reversed(trip_calls):
                if stop_id in arrival_ids:
                    if lets_off:
                        ahead = (stop_id, time)
                    continue  # a destination stop is not an origin
                if ahead is None or not picks_up or ahead[1] <= time:
                    continue
                key = (stop_id, group, route_id, direction)
                connection = connections.setdefault(key, Connection([], Counter()))
                connection.ride_seconds.append(ahead[1] - time)
                connection.arrival_stops[ahead[0]] += 1
                connection.morning_trips += MORNING[0] <= time < MORNING[1]
    return dict(stop_routes), connections


def find_destination_stops(conn: psycopg.Connection) -> dict[str, set[str]]:
    """For each destination group, the stops inside its areas or close to its points."""
    rows = conn.execute(
        """
        SELECT d.group_key, s.stop_id
        FROM destinations d
        JOIN transit_stops s ON ST_DWithin(s.location, d.location, %s)
        UNION
        SELECT a.group_key, s.stop_id
        FROM destination_areas a
        JOIN places p ON p.osm_type = a.place_osm_type AND p.osm_id = a.place_osm_id
        JOIN transit_stops s ON ST_Covers(p.geom, s.location)
        """,
        (NEAR_DESTINATION_METRES,),
    )
    groups: dict[str, set[str]] = defaultdict(set)
    for group, stop_id in rows:
        groups[group].add(stop_id)
    return dict(groups)


def load_transit(conn: psycopg.Connection, path: Path, box: Box) -> dict[str, int]:
    """Replace the transit tables from the feed. Returns counts for a report."""
    with zipfile.ZipFile(path) as feed:
        stops = read_stops(feed, box)
        conn.execute(
            "TRUNCATE transit_connections, transit_stop_routes, transit_routes, transit_stops"
        )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO transit_stops (stop_id, code, name, location) "
                "VALUES (%s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography)",
                [(s.stop_id, s.code, s.name, s.lon, s.lat) for s in stops.values()],
            )
        destination_stops = find_destination_stops(conn)
        day = pick_weekday(feed)
        stop_routes, connections = summarise(feed, set(stops), destination_stops, day)

        agencies = {row["agency_id"]: row["agency_name"] for row in read_table(feed, "agency.txt")}
        used = {route for _, route, _ in stop_routes}
        routes = [
            (
                row["route_id"],
                agencies.get(row["agency_id"]),
                row["route_short_name"],
                row["route_long_name"],
            )
            for row in read_table(feed, "routes.txt")
            if row["route_id"] in used
        ]

    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO transit_routes (route_id, agency, short_name, long_name) "
            "VALUES (%s, %s, %s, %s)",
            routes,
        )
        cur.executemany(
            "INSERT INTO transit_stop_routes "
            "(stop_id, route_id, direction_id, headsign, weekday_trips, morning_trips) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (
                    stop,
                    route,
                    direction,
                    served.headsigns.most_common(1)[0][0],
                    served.weekday_trips,
                    served.morning_trips,
                )
                for (stop, route, direction), served in stop_routes.items()
            ],
        )
        cur.executemany(
            "INSERT INTO transit_connections (stop_id, group_key, route_id, direction_id, "
            "ride_minutes, arrival_stop_id, weekday_trips, morning_trips) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    stop,
                    group,
                    route,
                    direction,
                    round(statistics.median(c.ride_seconds) / 60, 1),
                    c.arrival_stops.most_common(1)[0][0],
                    len(c.ride_seconds),
                    c.morning_trips,
                )
                for (stop, group, route, direction), c in connections.items()
            ],
        )
    return {
        "day": day.isoformat(),
        "stops": len(stops),
        "routes": len(routes),
        "stop_routes": len(stop_routes),
        "connections": len(connections),
        **{f"{group} stops": len(ids) for group, ids in destination_stops.items()},
    }


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_FILE
    if not path.exists():
        sys.exit(f"The feed is not at {path}. Download it from {FEED_URL}")
    with connect() as conn:
        report = load_transit(conn, path, listings_box(conn))
    for name, value in report.items():
        print(f"  {name}: {value}")


if __name__ == "__main__":
    main()
