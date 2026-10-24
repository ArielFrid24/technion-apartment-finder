"""The walking areas around the gates: from the routing engine, or estimated without it."""

import psycopg
import pytest

from apartments.db import connect
from apartments.enrich import walk_areas


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    connection.close()


def test_without_the_routing_engine_the_areas_are_estimated_circles(conn):
    engine = walk_areas.compute(conn, url="http://127.0.0.1:1")  # nothing listens there
    assert engine == walk_areas.ESTIMATE
    rows = conn.execute(
        "SELECT minutes, ST_Area(area) FROM walk_areas WHERE group_key = 'technion' ORDER BY minutes"
    ).fetchall()
    assert [minutes for minutes, _ in rows] == list(walk_areas.MINUTES)
    # A longer walk reaches a larger area
    assert rows[0][1] < rows[1][1] < rows[2][1]


def test_the_areas_are_replaced_not_added_to(conn):
    walk_areas.compute(conn, url="http://127.0.0.1:1")
    walk_areas.compute(conn, url="http://127.0.0.1:1")
    count = conn.execute("SELECT count(*) FROM walk_areas").fetchone()[0]
    groups = conn.execute("SELECT count(DISTINCT group_key) FROM destinations").fetchone()[0]
    assert count == groups * len(walk_areas.MINUTES)
