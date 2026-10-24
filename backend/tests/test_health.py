"""The health check says whether the server is up, and how fresh the data is."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from apartments_api.main import app


def test_the_health_check_reports_counts_and_freshness():
    try:
        response = TestClient(app).get("/api/health")
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    body = response.json()
    assert response.status_code == 200
    assert {"listings", "gone", "updated_at", "checks_warnings"} <= set(body)


def test_the_walking_areas_come_as_geojson_largest_first():
    try:
        response = TestClient(app).get("/api/walk-areas")
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    body = response.json()
    assert response.status_code == 200 and body["type"] == "FeatureCollection"
    minutes = [feature["properties"]["minutes"] for feature in body["features"]]
    assert minutes == sorted(minutes, reverse=True)
