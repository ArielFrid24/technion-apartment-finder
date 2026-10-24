"""Reading places from an OpenStreetMap file, tested on a small made-up map."""

from pathlib import Path

import psycopg
import pytest

from apartments.db import connect
from apartments.reference.places import load_places, main_kind, read_places

TINY_MAP = Path(__file__).parent / "fixtures" / "tiny_map.osm"
BOX = (35.00, 32.70, 35.10, 32.80)


def places():
    return {(p.osm_type, p.osm_id): p for p in read_places(TINY_MAP, BOX)}


def test_main_kind_takes_the_first_place_family():
    assert main_kind({"shop": "bakery", "name": "x"}) == ("shop", "bakery")
    assert main_kind({"sport": "climbing", "leisure": "sports_centre"}) == (
        "leisure",
        "sports_centre",
    )


def test_a_road_key_is_a_place_only_for_stop_values():
    assert main_kind({"highway": "bus_stop"}) == ("highway", "bus_stop")
    assert main_kind({"railway": "station"}) == ("railway", "station")
    assert main_kind({"highway": "residential"}) is None


def test_a_stop_is_named_by_its_stop_tag_not_by_the_vaguer_platform_tag():
    tags = {"public_transport": "platform", "highway": "bus_stop", "bus": "yes"}
    assert main_kind(tags) == ("highway", "bus_stop")


def test_a_named_object_outside_every_family_is_not_a_place():
    assert main_kind({"name": "just a name"}) is None


def test_only_places_inside_the_box_are_read():
    assert set(places()) == {("node", 1), ("node", 2), ("node", 6), ("way", 100)}


def test_a_point_place_keeps_its_names_and_every_tag():
    shop = places()[("node", 1)]
    assert (shop.kind_key, shop.kind_value) == ("shop", "supermarket")
    assert (shop.name, shop.name_en) == ("סופר לדוגמה", "Example Market")
    assert shop.tags["opening_hours"] == "Su-Th 07:00-22:00"


def test_a_closed_outline_becomes_an_area_under_its_own_id():
    park = places()[("way", 100)]
    assert (park.kind_key, park.kind_value, park.name) == ("leisure", "park", "גן לדוגמה")


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    connection.close()


def test_loading_replaces_the_table_and_stores_real_shapes(conn):
    stored = load_places(conn, read_places(TINY_MAP, BOX))
    assert stored == 4

    shapes = dict(
        conn.execute("SELECT osm_id, GeometryType(geom::geometry) FROM places").fetchall()
    )
    assert shapes[1] == "POINT"
    assert shapes[100] in ("POLYGON", "MULTIPOLYGON")

    # Loading again does not add to what is there
    assert load_places(conn, read_places(TINY_MAP, BOX)) == 4


def test_distance_is_measured_to_the_edge_of_an_area(conn):
    load_places(conn, read_places(TINY_MAP, BOX))
    # A point 100 m west of the park's western edge. Its centre is about 190 m away.
    metres = conn.execute(
        """
        SELECT ST_Distance(geom, ST_SetSRID(ST_MakePoint(35.05893, 32.7610), 4326)::geography)
        FROM places WHERE osm_id = 100
        """
    ).fetchone()[0]
    assert 90 < metres < 110
