"""Ranking by meaning, tested with made-up two-number embeddings under a test model name."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from apartments_api.db import get_conn
from apartments_api.main import app
from apartments_api.semantic import get_embedder, rank_by_meaning

MODEL = "test-model"


@pytest.fixture
def conn():
    opened = get_conn()
    try:
        connection = next(opened)
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    opened.close()


def add_listing(conn, description: str, vector: list[float], status: str = "active") -> int:
    listing_id = conn.execute(
        "INSERT INTO listings (city, description, status, first_seen_at, last_seen_at, extractor_version) "
        "VALUES ('עיר בדיקה', %s, %s, now(), now(), 'test') RETURNING id",
        (description, status),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO listing_embeddings (listing_id, model, text_hash, embedding) "
        "VALUES (%s, %s, 'x', %s::vector)",
        (listing_id, MODEL, str(vector)),
    )
    return listing_id


def ids(rows) -> list[int]:
    return [row["id"] for row in rows]


def test_the_closest_in_meaning_comes_first(conn):
    quiet = add_listing(conn, "רחוב שקט", [1.0, 0.0])
    mixed = add_listing(conn, "קרוב למרכז, די שקט", [0.7, 0.7])
    noisy = add_listing(conn, "מעל בר", [0.0, 1.0])
    rows = rank_by_meaning(conn, [1.0, 0.0], model=MODEL)
    assert ids(rows) == [quiet, mixed, noisy]
    assert rows[0]["score"] == pytest.approx(1.0)
    assert rows[0]["description"] == "רחוב שקט"


def test_ranking_can_be_limited_to_the_results_of_another_search(conn):
    quiet = add_listing(conn, "רחוב שקט", [1.0, 0.0])
    noisy = add_listing(conn, "מעל בר", [0.0, 1.0])
    add_listing(conn, "שקט מאוד", [0.99, 0.1])  # relevant, but not among the given listings
    rows = rank_by_meaning(conn, [1.0, 0.0], model=MODEL, listing_ids=[quiet, noisy])
    assert ids(rows) == [quiet, noisy]


def test_gone_listings_are_not_ranked(conn):
    active = add_listing(conn, "רחוב שקט", [1.0, 0.0])
    add_listing(conn, "שקט, אבל כבר הושכר", [1.0, 0.0], status="gone")
    assert ids(rank_by_meaning(conn, [1.0, 0.0], model=MODEL)) == [active]


def test_the_limit_is_respected(conn):
    for i in range(5):
        add_listing(conn, f"דירה {i}", [1.0, i / 10])
    assert len(rank_by_meaning(conn, [1.0, 0.0], model=MODEL, limit=3)) == 3


def test_embeddings_of_another_model_are_ignored(conn):
    add_listing(conn, "רחוב שקט", [1.0, 0.0])
    assert rank_by_meaning(conn, [1.0, 0.0], model="a-model-nobody-used") == []


def test_the_endpoint_embeds_the_text_and_ranks(conn):
    """The endpoint against the real embeddings, with a stand-in for the query model."""
    row = conn.execute(
        "SELECT e.embedding::text AS vector, e.listing_id FROM listing_embeddings e "
        "JOIN listings l ON l.id = e.listing_id "
        "WHERE e.model <> %s AND l.status = 'active' LIMIT 1",
        (MODEL,),
    ).fetchone()
    if row is None:
        pytest.skip("no real embeddings in the database")
    # Pretend the query embeds to exactly one ad's embedding: that ad must come first
    vector = [float(x) for x in row["vector"].strip("[]").split(",")]
    app.dependency_overrides[get_embedder] = lambda: lambda text: vector
    try:
        response = TestClient(app).post(
            "/api/semantic", json={"text": "לא משנה", "limit": 3, "mode": "meaning"}
        )
    finally:
        app.dependency_overrides.clear()
    body = response.json()
    assert response.status_code == 200
    assert len(body) == 3
    assert body[0]["score"] == pytest.approx(1.0, abs=1e-4)
    assert body[0]["score"] >= body[1]["score"] >= body[2]["score"]
