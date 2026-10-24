"""Summarising a transit feed, tested on a small made-up feed built inside each test."""

import zipfile
from datetime import date

import pytest

from apartments.reference.transit import (
    pick_weekday,
    read_stops,
    seconds,
    services_on,
    summarise,
)

TUESDAY = date(2030, 1, 8)

STOPS = """stop_id,stop_code,stop_name,stop_lat,stop_lon
A,100,Home street,32.750,35.050
B,101,Middle street,32.755,35.055
T1,102,Campus gate,32.760,35.060
T2,103,Campus centre,32.765,35.065
FAR,104,Another city,31.000,34.000
"""
CALENDAR = """service_id,sunday,monday,tuesday,wednesday,thursday,friday,saturday,start_date,end_date
WEEK,1,1,1,1,1,0,0,20300101,20300201
SAT,0,0,0,0,0,0,1,20300101,20300201
OLD,1,1,1,1,1,0,0,20290101,20290201
"""
TRIPS = """route_id,service_id,trip_id,trip_headsign,direction_id
17,WEEK,morning,To campus,0
17,WEEK,noon,To campus,0
17,WEEK,back,To town,1
17,SAT,saturday,To campus,0
17,OLD,expired,To campus,0
"""
# The morning and noon trips run A -> B -> T1 -> T2. The trip back runs T2 -> T1 -> B -> A.
STOP_TIMES = """trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type
morning,07:30:00,07:30:00,A,1,0,0
morning,07:35:00,07:35:00,B,2,0,0
morning,07:42:00,07:42:00,T1,3,0,0
morning,07:45:00,07:45:00,T2,4,0,0
noon,12:00:00,12:00:00,A,1,0,0
noon,12:07:00,12:07:00,B,2,0,0
noon,12:16:00,12:16:00,T1,3,0,0
noon,12:20:00,12:20:00,T2,4,0,0
back,08:00:00,08:00:00,T2,1,0,0
back,08:03:00,08:03:00,T1,2,0,0
back,08:10:00,08:10:00,B,3,0,0
back,08:15:00,08:15:00,A,4,0,0
saturday,07:30:00,07:30:00,A,1,0,0
saturday,07:45:00,07:45:00,T1,2,0,0
expired,07:30:00,07:30:00,A,1,0,0
expired,07:45:00,07:45:00,T1,2,0,0
"""


def make_feed(tmp_path, stop_times=STOP_TIMES):
    path = tmp_path / "feed.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("stops.txt", STOPS)
        archive.writestr("calendar.txt", CALENDAR)
        archive.writestr("trips.txt", TRIPS)
        archive.writestr("stop_times.txt", stop_times)
    return zipfile.ZipFile(path)


@pytest.fixture
def feed(tmp_path):
    with make_feed(tmp_path) as archive:
        yield archive


def summary(archive):
    return summarise(archive, {"A", "B", "T1", "T2"}, {"campus": {"T1", "T2"}}, TUESDAY)


def test_clock_times_can_run_past_midnight():
    assert seconds("07:30:00") == 27000
    assert seconds("25:10:00") == 90600


def test_only_stops_inside_the_box_are_read(feed):
    stops = read_stops(feed, (35.0, 32.7, 35.1, 32.8))
    assert set(stops) == {"A", "B", "T1", "T2"}
    assert (stops["A"].name, stops["A"].code) == ("Home street", "100")


def test_the_chosen_day_is_a_tuesday_inside_the_feed(feed):
    day = pick_weekday(feed)
    assert day.weekday() == 1


def test_only_services_running_that_day_count(feed):
    assert services_on(feed, TUESDAY) == {"WEEK"}
    assert services_on(feed, date(2030, 1, 12)) == {"SAT"}  # a Saturday


def test_a_stop_lists_its_lines_with_weekday_and_morning_counts(feed):
    stop_routes, _ = summary(feed)
    to_campus = stop_routes[("A", "17", 0)]
    assert (to_campus.weekday_trips, to_campus.morning_trips) == (2, 1)
    assert to_campus.headsigns.most_common(1)[0][0] == "To campus"
    # The other direction is a separate entry
    assert stop_routes[("A", "17", 1)].weekday_trips == 1


def test_a_direct_ride_goes_to_the_first_destination_stop_reached(feed):
    _, connections = summary(feed)
    ride = connections[("A", "campus", "17", 0)]
    # 07:30 -> 07:42 and 12:00 -> 12:16, both to T1 and not on to T2
    assert sorted(ride.ride_seconds) == [12 * 60, 16 * 60]
    assert ride.arrival_stops == {"T1": 2}
    assert ride.morning_trips == 1


def test_a_bus_going_away_from_the_destination_is_not_a_connection(feed):
    _, connections = summary(feed)
    assert ("A", "campus", "17", 1) not in connections
    assert ("B", "campus", "17", 1) not in connections


def test_destination_stops_are_never_origins(feed):
    _, connections = summary(feed)
    assert not any(stop in ("T1", "T2") for stop, _, _, _ in connections)


def test_a_stop_where_the_bus_does_not_pick_up_has_no_connection(tmp_path):
    no_pickup = STOP_TIMES.replace(
        "morning,07:30:00,07:30:00,A,1,0,0", "morning,07:30:00,07:30:00,A,1,1,0"
    )
    with make_feed(tmp_path, no_pickup) as archive:
        stop_routes, connections = summary(archive)
    assert stop_routes[("A", "17", 0)].weekday_trips == 1  # only the noon trip
    assert connections[("A", "campus", "17", 0)].ride_seconds == [16 * 60]


def test_a_destination_stop_where_the_bus_does_not_let_off_is_skipped(tmp_path):
    no_drop = STOP_TIMES.replace(
        "morning,07:42:00,07:42:00,T1,3,0,0", "morning,07:42:00,07:42:00,T1,3,0,1"
    )
    with make_feed(tmp_path, no_drop) as archive:
        _, connections = summary(archive)
    ride = connections[("A", "campus", "17", 0)]
    # The morning trip now arrives at T2 at 07:45; the noon trip still arrives at T1
    assert sorted(ride.ride_seconds) == [15 * 60, 16 * 60]
    assert ride.arrival_stops == {"T2": 1, "T1": 1}
