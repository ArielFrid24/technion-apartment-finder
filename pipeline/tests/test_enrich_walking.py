"""Walks: talking to the routing engine, counting the climb, and storing what it answers.

The engine is replaced by a tiny local web server that gives canned answers, so these tests
need neither Valhalla nor the internet.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import psycopg
import pytest

from apartments.db import connect
from apartments.enrich import walking
from apartments.enrich.walking import (
    ENGINE,
    RoutingUnavailable,
    Walk,
    climb_and_descent,
    compute_walks,
    walking_route,
)

# Down 4 into a dip, a wobble of 2 that is noise, then up 15
HEIGHTS = [100.0, 98.0, 96.0, 98.0, 96.0, 105.0, 111.0]


class FakeValhalla:
    """A local server that answers /route and remembers what it was asked.

    A route to a target west of longitude 35.02 takes 10 minutes, any other 20 minutes.
    """

    def __init__(self):
        fake = self
        self.requests: list[dict] = []
        self.status = 200
        self.no_route = False

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(body)
                if fake.no_route:
                    status, answer = 400, {"error_code": 442, "error": "No path could be found"}
                elif fake.status != 200:
                    status, answer = fake.status, {"error_code": 999, "error": "broken"}
                else:
                    seconds = 600 if body["locations"][1]["lon"] < 35.02 else 1200
                    status, answer = (
                        200,
                        {
                            "trip": {
                                "summary": {"time": seconds, "length": seconds / 720},
                                "legs": [{"elevation": HEIGHTS}],
                            }
                        },
                    )
                payload = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def valhalla():
    fake = FakeValhalla()
    yield fake
    fake.close()


def test_climb_counts_every_rise_not_only_the_difference_between_the_ends():
    # Up 50 and down 50: the ends are level, but the walk climbs 50
    assert climb_and_descent([100, 125, 150, 125, 100]) == (50, 50)


def test_wobbles_below_the_threshold_are_noise():
    assert climb_and_descent([100, 102, 100, 102, 100], threshold=3) == (0, 0)


def test_a_slow_steady_rise_still_counts_in_full():
    assert climb_and_descent([100, 101, 102, 103, 104, 105, 106], threshold=3) == (6, 0)


def test_climb_and_descent_of_the_sample_route():
    # Down 4, the wobble ignored, then up 15 from the bottom
    assert climb_and_descent(HEIGHTS, threshold=3) == (15, 4)


def test_no_heights_is_no_climb():
    assert climb_and_descent([]) == (0, 0)


def test_a_route_is_time_distance_climb_and_descent(valhalla):
    walk = walking_route((35.03, 32.78), (35.01, 32.77), valhalla.url)
    assert walk == Walk(minutes=10.0, metres=833, climb_m=15, descent_m=4)
    asked = valhalla.requests[0]
    assert asked["costing"] == "pedestrian"
    assert asked["elevation_interval"] == 30
    assert asked["locations"][0] == {"lon": 35.03, "lat": 32.78}


def test_no_route_is_none_not_an_error(valhalla):
    valhalla.no_route = True
    assert walking_route((35.03, 32.78), (35.01, 32.77), valhalla.url) is None


def test_an_error_answer_is_reported_as_unavailable(valhalla):
    valhalla.status = 500
    with pytest.raises(RoutingUnavailable, match="500"):
        walking_route((35.03, 32.78), (35.01, 32.77), valhalla.url)


def test_an_engine_that_is_not_running_is_reported_as_unavailable():
    with pytest.raises(RoutingUnavailable, match="not reachable"):
        walking_route((35.03, 32.78), (35.01, 32.77), "http://127.0.0.1:9")


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    connection.close()


def add_listing(conn) -> int:
    return conn.execute(
        """
        INSERT INTO listings (city, location, first_seen_at, last_seen_at, extractor_version)
        VALUES ('חיפה', ST_SetSRID(ST_MakePoint(35.02, 32.78), 4326)::geography,
                now(), now(), 'test')
        RETURNING id
        """
    ).fetchone()[0]


def walks_of(conn, listing_id: int) -> list[tuple]:
    # The two Technion gates: Neve Sha'anan is west of 35.02, Nesher east of it
    return conn.execute(
        "SELECT walk_minutes::float, walk_metres, climb_m, descent_m, engine FROM listing_walks "
        "WHERE listing_id = %s ORDER BY destination_id",
        (listing_id,),
    ).fetchall()


def run(conn, valhalla, listing_id, **options):
    return compute_walks(conn, listing_ids=[listing_id], url=valhalla.url, commit=False, **options)


def test_walks_are_stored_for_every_destination(conn, valhalla):
    listing_id = add_listing(conn)
    run(conn, valhalla, listing_id)
    assert walks_of(conn, listing_id) == [
        (10.0, 833, 15, 4, ENGINE),
        (20.0, 1667, 15, 4, ENGINE),
    ]


def test_a_listing_that_already_has_its_walks_is_not_sent_again(conn, valhalla):
    listing_id = add_listing(conn)
    run(conn, valhalla, listing_id)
    valhalla.requests.clear()

    done, _ = run(conn, valhalla, listing_id)
    assert (done, valhalla.requests) == (0, [])


def test_walks_from_other_settings_are_computed_again(conn, valhalla, monkeypatch):
    listing_id = add_listing(conn)
    run(conn, valhalla, listing_id)
    monkeypatch.setattr(walking, "ENGINE", "a-newer-engine")
    valhalla.requests.clear()

    run(conn, valhalla, listing_id)
    assert len(valhalla.requests) == 2
    assert {row[4] for row in walks_of(conn, listing_id)} == {"a-newer-engine"}


def test_a_listing_that_moved_is_routed_again(conn, valhalla):
    listing_id = add_listing(conn)
    run(conn, valhalla, listing_id)
    conn.execute(
        "UPDATE listings SET location = ST_SetSRID(ST_MakePoint(35.03, 32.78), 4326)::geography "
        "WHERE id = %s",
        (listing_id,),
    )
    valhalla.requests.clear()

    done, _ = run(conn, valhalla, listing_id)
    assert (done, len(valhalla.requests)) == (1, 2)


def test_no_route_is_stored_as_empty_and_counted(conn, valhalla):
    listing_id = add_listing(conn)
    valhalla.no_route = True

    _, unreachable = run(conn, valhalla, listing_id)
    assert unreachable == 1
    assert walks_of(conn, listing_id) == [
        (None, None, None, None, ENGINE),
        (None, None, None, None, ENGINE),
    ]
