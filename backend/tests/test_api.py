"""Tests that call the API against the local database. Skipped when the database is not running."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from apartments_api.db import get_conn
from apartments_api.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def need_database():
    try:
        conn = next(get_conn())
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    conn.close()


def test_health_reports_the_listing_count():
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert isinstance(body["listings"], int)
    assert isinstance(body["gone"], int)


def test_features_lists_the_vocabulary_with_labels_most_stated_first():
    body = client.get("/api/features").json()
    parking = next(f for f in body if f["key"] == "parking")
    assert (parking["label_he"], parking["label_en"]) == ("חניה", "Parking")
    counts = [f["listings"] for f in body]
    assert all(isinstance(n, int) and n >= 0 for n in counts)
    assert counts == sorted(counts, reverse=True)


def test_destinations_include_both_technion_gates():
    body = client.get("/api/destinations").json()
    gates = [d for d in body if d["group_key"] == "technion"]
    assert {d["name_he"] for d in gates} == {"שער נווה שאנן", "שער נשר"}
    assert all(34 < d["lon"] < 36 and 32 < d["lat"] < 34 for d in gates)


def test_listings_are_geojson_points():
    body = client.get("/api/listings").json()
    assert body["type"] == "FeatureCollection"
    for feature in body["features"][:50]:
        lon, lat = feature["geometry"]["coordinates"]
        # GeoJSON order is longitude first
        assert 34 < lon < 36 and 32 < lat < 34
        assert feature["id"] == feature["properties"]["id"]
        assert feature["properties"]["location_precision"] in ("exact", "street")
        assert "description" not in feature["properties"]
        assert "walk_minutes" in feature["properties"]


def test_one_listing_has_the_full_details():
    features = client.get("/api/listings").json()["features"]
    if not features:
        pytest.skip("no listings in the database")
    listing_id = features[0]["id"]
    body = client.get(f"/api/listings/{listing_id}").json()
    assert body["id"] == listing_id
    assert isinstance(body["features"], dict)
    assert "description" in body and "source_url" in body
    minutes = [walk["minutes"] for walk in body["walks"]]
    assert all("climb_m" in walk and "descent_m" in walk for walk in body["walks"])
    assert minutes == sorted(minutes)  # nearest destination first
    estimate = body["price_estimate"]
    if estimate:
        assert estimate["low"] <= estimate["mid"] <= estimate["high"]
        assert estimate["deal"] in ("good_deal", "fair", "expensive", None)
    totals = [option["total_minutes"] for option in body["transit"]]
    assert totals == sorted(totals)  # fastest bus first
    if minutes:  # a bus is only listed when it beats walking
        assert all(total < minutes[0] for total in totals)


def test_an_unknown_listing_is_a_404():
    assert client.get("/api/listings/999999999").status_code == 404


def test_a_listing_id_that_is_not_a_number_is_refused():
    assert client.get("/api/listings/abc").status_code == 422


def first_listing_id() -> int:
    features = client.get("/api/listings").json()["features"]
    if not features:
        pytest.skip("no listings in the database")
    return features[0]["id"]


def test_place_kinds_are_a_catalogue_with_counts():
    body = client.get("/api/places/kinds").json()
    if not body:
        pytest.skip("no places in the database")
    counts = [kind["count"] for kind in body]
    assert counts == sorted(counts, reverse=True)
    assert all(kind["kind_key"] and kind["kind_value"] for kind in body)


def test_places_near_a_listing_are_within_the_radius_and_nearest_first():
    body = client.get(f"/api/listings/{first_listing_id()}/places", params={"radius": 800}).json()
    distances = [place["distance_m"] for place in body]
    assert distances == sorted(distances)
    assert all(d <= 800 for d in distances)
    assert all(isinstance(place["tags"], dict) for place in body)


def test_places_near_a_listing_can_be_limited_to_one_kind():
    params = {"radius": 3000, "kind_key": "shop", "kind_value": "supermarket"}
    body = client.get(f"/api/listings/{first_listing_id()}/places", params=params).json()
    assert {(p["kind_key"], p["kind_value"]) for p in body} <= {("shop", "supermarket")}


def test_a_wider_radius_never_finds_fewer_places():
    listing_id = first_listing_id()
    near = client.get(f"/api/listings/{listing_id}/places", params={"radius": 200, "limit": 500})
    far = client.get(f"/api/listings/{listing_id}/places", params={"radius": 600, "limit": 500})
    assert len(near.json()) <= len(far.json())


def test_places_of_an_unknown_listing_is_a_404():
    assert client.get("/api/listings/999999999/places").status_code == 404


def test_an_impossible_radius_is_refused():
    assert client.get(f"/api/listings/{first_listing_id()}/places?radius=0").status_code == 422
