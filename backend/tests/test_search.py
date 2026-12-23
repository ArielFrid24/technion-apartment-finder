"""The search form, tested on made-up listings in a city that does not exist.

Every test adds its listings inside a transaction that is rolled back, and every search is
limited to that made-up city, so the real data is neither changed nor counted.
"""

from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from apartments_api.db import get_conn
from apartments_api.listings import listing_detail
from apartments_api.main import app
from apartments_api.search import SearchError, SearchRequest, run_search

CITY = "עיר בדיקה"
# A point in the sea west of Haifa, so no real place or stop is near the test listings
LON, LAT = 34.80, 32.80


@pytest.fixture
def conn():
    # get_conn is a generator that closes its connection when it ends, so it is kept
    # alive for the length of the test
    opened = get_conn()
    try:
        connection = next(opened)
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    opened.close()


def add_listing(conn, **fields) -> int:
    """Add a listing in the test city. Keyword arguments set its columns."""
    values = {
        "city": CITY,
        "price": 3000,
        "rooms": 3,
        "features": "{}",
        "lon": LON,
        "lat": LAT,
        "first_seen_at": "2030-01-01",
        "last_seen_at": "2030-01-01",
        "extractor_version": "test",
    } | fields
    lon, lat = values.pop("lon"), values.pop("lat")
    columns = ", ".join(values)
    placeholders = ", ".join(["%s"] * len(values))
    return conn.execute(
        f"INSERT INTO listings ({columns}, location) VALUES ({placeholders}, "
        "ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography) RETURNING id",
        [*values.values(), lon, lat],
    ).fetchone()["id"]


def search(conn, **form):
    return run_search(conn, SearchRequest(cities=[CITY], **form))


def statuses(result) -> dict[int, str]:
    return {listing.id: listing.status for listing in result.listings}


def test_an_empty_form_matches_every_active_listing(conn):
    a = add_listing(conn)
    gone = add_listing(conn, status="gone")
    result = search(conn)
    assert statuses(result) == {a: "match"}
    assert gone not in statuses(result)


def test_a_price_range_keeps_what_is_inside_it(conn):
    cheap = add_listing(conn, price=2000)
    dear = add_listing(conn, price=5000)
    result = search(conn, price={"min": 1500, "max": 3000})
    assert statuses(result) == {cheap: "match"}
    assert dear not in statuses(result)


def test_a_listing_without_a_price_is_possible_not_left_out(conn):
    priced = add_listing(conn, price=2500)
    unpriced = add_listing(conn, price=None)
    result = search(conn, price={"max": 3000})
    assert statuses(result) == {priced: "match", unpriced: "possible"}
    assert result.listings[1].unknown == ["price"]
    assert (result.matches, result.possible) == (1, 1)
    assert result.unknown_counts == {"price": 1}


def test_a_feature_is_yes_or_not_stated(conn):
    yes = add_listing(conn, features='{"pets_allowed": true}')
    silent = add_listing(conn, features='{"parking": true}')
    result = search(conn, features=["pets_allowed"])
    assert statuses(result) == {yes: "match", silent: "possible"}
    assert result.listings[1].unknown == ["feature:pets_allowed"]


def test_a_feature_stated_as_no_is_left_out(conn):
    no = add_listing(conn, features='{"pets_allowed": false}')
    assert no not in statuses(search(conn, features=["pets_allowed"]))


def test_one_false_condition_leaves_a_listing_out_even_with_unknowns(conn):
    # Too expensive, and silent about pets: the price settles it
    listing = add_listing(conn, price=9000)
    result = search(conn, price={"max": 3000}, features=["pets_allowed"])
    assert listing not in statuses(result)


def test_matches_come_before_possible_listings(conn):
    possible_cheap = add_listing(conn, price=1000)
    match_dear = add_listing(conn, price=4000, features='{"elevator": true}')
    result = search(conn, features=["elevator"])
    assert [listing.id for listing in result.listings] == [match_dear, possible_cheap]


def test_rental_type_not_stated_is_unknown(conn):
    whole = add_listing(conn, rental_type="whole")
    room = add_listing(conn, rental_type="room")
    unsure = add_listing(conn, rental_type="not_stated")
    result = search(conn, rental_types=["whole"])
    assert statuses(result) == {whole: "match", unsure: "possible"}
    assert room not in statuses(result)


def test_available_by_a_date(conn):
    soon = add_listing(conn, entrance_date=date(2030, 1, 10))
    late = add_listing(conn, entrance_date=date(2030, 6, 1))
    result = search(conn, available_by="2030-02-01")
    assert statuses(result) == {soon: "match"}
    assert late not in statuses(result)


def test_walking_time_to_the_nearest_gate(conn):
    near = add_listing(conn)
    far = add_listing(conn)
    never_computed = add_listing(conn)
    gates = [
        row["id"]
        for row in conn.execute("SELECT id FROM destinations WHERE group_key = 'technion'")
    ]
    for listing, minutes in ((near, (8, 20)), (far, (25, 40))):
        for gate, m in zip(gates, minutes, strict=True):
            conn.execute(
                "INSERT INTO listing_walks (listing_id, destination_id, walk_minutes, walk_metres, engine) "
                "VALUES (%s, %s, %s, 500, 'test')",
                (listing, gate, m),
            )
    result = search(conn, walk={"max_minutes": 10})
    assert statuses(result) == {near: "match", never_computed: "possible"}
    assert result.listings[0].walk_minutes == 8


def test_places_nearby_by_kind_distance_and_count(conn):
    listing = add_listing(conn)
    for i, metres_east in enumerate((100, 300)):
        conn.execute(
            "INSERT INTO places (osm_type, osm_id, kind_key, kind_value, tags, geom) "
            "VALUES ('node', %s, 'test', 'kiosk', '{}', "
            "ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography)",
            (-1000 - i, LON + metres_east / 93_600, LAT),  # about 93.6 km per degree here
        )
    kiosk = [{"key": "test", "value": "kiosk"}]

    assert statuses(search(conn, nearby=[{"kinds": kiosk, "within_m": 150}])) == {listing: "match"}
    assert statuses(search(conn, nearby=[{"kinds": kiosk, "within_m": 50}])) == {}
    # Two kiosks are within 400 m, but only one within 150 m
    assert statuses(search(conn, nearby=[{"kinds": kiosk, "within_m": 400, "count": 2}])) == {
        listing: "match"
    }
    assert statuses(search(conn, nearby=[{"kinds": kiosk, "within_m": 150, "count": 2}])) == {}


def test_an_unknown_feature_is_refused_not_answered_with_nothing(conn):
    add_listing(conn)
    with pytest.raises(SearchError) as refused:
        search(conn, features=["jacuzzi_on_the_roof"])
    assert refused.value.detail["field"] == "features"
    assert refused.value.detail["unknown"] == ["jacuzzi_on_the_roof"]
    assert "parking" in refused.value.detail["allowed"]


def test_a_kind_of_place_that_does_not_exist_is_refused(conn):
    add_listing(conn)
    with pytest.raises(SearchError) as refused:
        search(conn, nearby=[{"kinds": [{"key": "shop", "value": "supermarkt"}]}])
    assert refused.value.detail["unknown"] == ["shop=supermarkt"]


@pytest.mark.parametrize(
    ("form", "field"),
    [
        ({"walk": {"group_key": "tecnion", "max_minutes": 10}}, "walk.group_key"),
        ({"direct_bus": {"group_key": "tecnion", "max_minutes": 30}}, "direct_bus.group_key"),
        ({"neighborhoods": ["no such neighbourhood"]}, "neighborhoods"),
        ({"property_types": ["apartmnt"]}, "property_types"),
    ],
)
def test_a_misspelt_name_is_refused_not_answered_wrongly(conn, form, field):
    # Before this check, a misspelt walk group made every listing "possible"
    add_listing(conn)
    with pytest.raises(SearchError) as refused:
        search(conn, **form)
    assert refused.value.detail["field"] == field


def test_a_condition_asked_twice_counts_once(conn):
    add_listing(conn)
    result = search(conn, features=["parking", "parking"])
    assert result.unknown_counts == {"feature:parking": 1}
    assert result.listings[0].unknown == ["feature:parking"]


def test_the_endpoint_returns_a_refusal_the_agent_can_act_on(conn):
    response = TestClient(app).post("/api/search", json={"features": ["jacuzzi_on_the_roof"]})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["field"] == "features"
    assert detail["unknown"] == ["jacuzzi_on_the_roof"]


def test_the_vocabulary_lists_what_the_form_accepts(conn):
    vocabulary = TestClient(app).get("/api/vocabulary").json()
    assert "technion" in vocabulary["walk_groups"]
    assert "parking" in vocabulary["features"]
    assert vocabulary["rental_types"] == ["whole", "room"]


def add_bus(conn, ride_minutes: float, stop_metres_east: int = 100) -> None:
    """A made-up stop near the test point, with one line to the Technion."""
    conn.execute(
        "INSERT INTO transit_stops (stop_id, name, location) VALUES "
        "('test-stop', 'תחנת בדיקה', ST_Project(ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, "
        "%s, radians(90))), "
        "('test-arrival', 'תחנת הגעה', ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography)",
        (LON, LAT, stop_metres_east, LON, LAT),
    )
    conn.execute(
        "INSERT INTO transit_routes (route_id, agency, short_name) VALUES ('test-route', 'test', '99')"
    )
    conn.execute(
        "INSERT INTO transit_connections (stop_id, group_key, route_id, direction_id, "
        "ride_minutes, arrival_stop_id, weekday_trips, morning_trips) "
        "VALUES ('test-stop', 'technion', 'test-route', 0, %s, 'test-arrival', 40, 4)",
        (ride_minutes,),
    )


def add_walks(conn, listing: int, minutes: float) -> None:
    gates = conn.execute("SELECT id FROM destinations WHERE group_key = 'technion'").fetchall()
    for gate in [row["id"] for row in gates]:
        conn.execute(
            "INSERT INTO listing_walks (listing_id, destination_id, walk_minutes, walk_metres, engine) "
            "VALUES (%s, %s, %s, 500, 'test')",
            (listing, gate, minutes),
        )


def panel_buses(conn, listing: int) -> list[str]:
    app.dependency_overrides[get_conn] = lambda: conn
    try:
        body = TestClient(app).get(f"/api/listings/{listing}").json()
    finally:
        app.dependency_overrides.clear()
    return [bus["line"] for bus in body["transit"]]


def test_search_and_listing_panel_agree_on_a_direct_bus(conn):
    listing = add_listing(conn)
    add_walks(conn, listing, 20)
    add_bus(conn, ride_minutes=5)  # about 7 minutes door to door, faster than walking
    assert statuses(search(conn, direct_bus={"max_minutes": 30})) == {listing: "match"}
    assert panel_buses(conn, listing) == ["99"]


def test_a_bus_slower_than_walking_counts_nowhere(conn):
    listing = add_listing(conn)
    add_walks(conn, listing, 20)
    add_bus(conn, ride_minutes=25)  # within 30 minutes, but walking is faster
    assert statuses(search(conn, direct_bus={"max_minutes": 30})) == {}
    assert panel_buses(conn, listing) == []


def test_sorting_by_newest(conn):
    old = add_listing(conn, published_at="2030-01-01")
    new = add_listing(conn, published_at="2030-03-01")
    result = search(conn, sort="newest")
    assert [listing.id for listing in result.listings] == [new, old]


def test_the_limit_cuts_the_list_but_not_the_counts(conn):
    for price in (1000, 2000, 3000):
        add_listing(conn, price=price)
    result = search(conn, limit=2)
    assert len(result.listings) == 2
    assert result.matches == 3


def test_a_form_with_impossible_values_is_refused():
    with pytest.raises(ValidationError):
        SearchRequest(walk={"max_minutes": -5})
    with pytest.raises(ValidationError):
        SearchRequest(rental_types=["castle"])
    with pytest.raises(ValidationError, match="larger than max"):
        SearchRequest(price={"min": 5000, "max": 2000})
    with pytest.raises(ValidationError):
        SearchRequest(price={"max": float("nan")})
    nearby = {"kinds": [{"key": "shop", "value": "supermarket"}]}
    with pytest.raises(ValidationError):
        SearchRequest(nearby=[nearby | {"within_m": n} for n in range(100, 700, 100)])


def test_the_project_example_runs_on_real_data(conn):
    """Ten minutes' walk, a supermarket and a bus stop nearby, pets allowed."""
    result = run_search(
        conn,
        SearchRequest(
            walk={"max_minutes": 10},
            features=["pets_allowed"],
            nearby=[
                {"kinds": [{"key": "shop", "value": "supermarket"}], "within_m": 400},
                {"kinds": [{"key": "highway", "value": "bus_stop"}], "within_m": 200},
            ],
        ),
    )
    assert all(listing.walk_minutes <= 10 for listing in result.listings)
    assert set(result.unknown_counts) <= {"feature:pets_allowed"}


def test_a_hidden_area_is_left_out_but_its_flats_still_open(conn):
    conn.execute(
        "INSERT INTO hidden_areas (city, neighborhood, reason) VALUES (%s, 'רחוק', 'test')",
        (CITY,),
    )
    near = add_listing(conn, neighborhood="קרוב")
    far = add_listing(conn, neighborhood="רחוק")
    assert statuses(search(conn)) == {near: "match"}
    assert listing_detail(conn, far) is not None


def test_a_flat_naming_no_area_takes_the_area_of_the_nearest_that_does(conn):
    conn.execute(
        "INSERT INTO hidden_areas (city, neighborhood, reason) VALUES (%s, 'רחוק', 'test')",
        (CITY,),
    )
    add_listing(conn, neighborhood="רחוק", lon=34.70, lat=32.70)
    add_listing(conn, neighborhood="קרוב", lon=34.90, lat=32.90)
    beside_far = add_listing(conn, lon=34.701, lat=32.701)
    beside_near = add_listing(conn, lon=34.899, lat=32.899)
    shown = statuses(search(conn))
    assert beside_near in shown and beside_far not in shown
