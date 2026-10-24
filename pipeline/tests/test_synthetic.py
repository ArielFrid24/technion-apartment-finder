"""The demo data: built through the real pipeline, the same every time, never over real data."""

import uuid

import psycopg
import pytest

from apartments import synthetic
from apartments.db import connect
from apartments.enrich.walking import RoutingUnavailable


@pytest.fixture
def scratch(monkeypatch):
    """An empty throwaway database, with walks estimated as when the routing engine is off."""
    try:
        admin = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    admin.autocommit = True
    name = f"synthetic_test_{uuid.uuid4().hex[:8]}"
    admin.execute(f'CREATE DATABASE "{name}"')

    def no_routing(conn, **kwargs):
        raise RoutingUnavailable("not in this test")

    monkeypatch.setattr(synthetic, "compute_walks", no_routing)
    conn = connect(dbname=name)
    try:
        yield conn
    finally:
        conn.close()
        admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        admin.close()


def snapshot(conn) -> list[tuple]:
    return conn.execute(
        "SELECT ls.external_id, l.price, l.rooms, l.neighborhood, l.status "
        "FROM listings l JOIN listing_sources ls ON ls.listing_id = l.id ORDER BY 1"
    ).fetchall()


def test_the_demo_is_built_through_the_whole_pipeline(scratch):
    summary = synthetic.build(scratch, listings=60, seed=7, fake_embeddings=True)
    assert summary["active"] > 50 and summary["gone"] > 0
    assert summary["embeddings"] == summary["active"] + summary["gone"]
    assert "straight-line" in summary["walks"]
    counts = scratch.execute(
        "SELECT (SELECT count(*) FROM raw_posts), (SELECT count(*) FROM sightings), "
        "(SELECT count(*) FROM listing_history), (SELECT count(*) FROM price_estimates), "
        "(SELECT count(*) FROM transit_connections), (SELECT count(*) FROM listing_walks)"
    ).fetchone()
    assert all(count > 0 for count in counts)
    # No link: the demo's ads exist nowhere else
    assert scratch.execute("SELECT count(url) FROM listing_sources").fetchone()[0] == 0


def test_the_same_seed_gives_the_same_data(scratch):
    synthetic.build(scratch, listings=30, seed=3, fake_embeddings=True)
    first = snapshot(scratch)
    scratch.execute(
        "TRUNCATE listings, raw_posts, sightings, collection_runs, page_fetches CASCADE"
    )
    scratch.commit()
    synthetic.build(scratch, listings=30, seed=3, fake_embeddings=True)
    assert snapshot(scratch) == first


def test_a_database_with_real_listings_is_refused(scratch):
    synthetic.build(scratch, listings=20, seed=1, fake_embeddings=True)
    scratch.execute("UPDATE listing_sources SET source = 'collected' WHERE listing_id = "
                    "(SELECT min(listing_id) FROM listing_sources)")  # fmt: skip
    scratch.commit()
    with pytest.raises(SystemExit, match="real listings"):
        synthetic.build(scratch, listings=20, seed=1, fake_embeddings=True)


def test_stand_in_vectors_are_fixed_and_of_unit_length():
    first, again = synthetic.stand_in_encoder(["שקטה"]), synthetic.stand_in_encoder(["שקטה"])
    assert first == again and len(first[0]) == 768
    assert abs(sum(v * v for v in first[0]) - 1) < 1e-9
