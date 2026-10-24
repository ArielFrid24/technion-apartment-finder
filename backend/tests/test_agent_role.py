"""The agent's database user: it can run every tool's query, and can change nothing.

These run against the real database as the read-only user, so they also prove that the
permissions in db/migrations/014_agent_role.sql are enough for the tools.
"""

import psycopg
import pytest

from apartments_api.db import get_agent_conn
from apartments_api.listings import (
    ONE_LISTING,
    ONE_LISTING_PRICE,
    ONE_LISTING_TRANSIT,
    ONE_LISTING_WALKS,
    PLACES_NEAR_LISTING,
)
from apartments_api.search import VOCABULARY, SearchRequest, run_search
from apartments_api.semantic import rank_by_meaning
from apartments_api.words import rank_by_words


@pytest.fixture
def agent():
    opened = get_agent_conn()
    try:
        connection = next(opened)
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    opened.close()


def any_listing(agent) -> int:
    return agent.execute("SELECT id FROM listings WHERE status = 'active' LIMIT 1").fetchone()["id"]


def test_the_search_runs_as_the_agent(agent):
    result = run_search(
        agent,
        SearchRequest(
            walk={"max_minutes": 15},
            features=["parking"],
            direct_bus={"max_minutes": 30},
            nearby=[{"kinds": [{"key": "shop", "value": "supermarket"}], "within_m": 400}],
        ),
    )
    assert result.matches + result.possible > 0


def test_search_by_text_runs_as_the_agent(agent):
    assert rank_by_words(agent, "שקט")
    vector = agent.execute("SELECT embedding::text AS v FROM listing_embeddings LIMIT 1").fetchone()
    embedding = [float(x) for x in vector["v"].strip("[]").split(",")]
    model = agent.execute("SELECT model FROM listing_embeddings LIMIT 1").fetchone()["model"]
    assert rank_by_meaning(agent, embedding, model=model, limit=3)


def test_listing_details_and_vocabulary_run_as_the_agent(agent):
    listing = any_listing(agent)
    assert agent.execute(ONE_LISTING, (listing,)).fetchone()
    agent.execute(ONE_LISTING_WALKS, (listing,)).fetchall()
    agent.execute(ONE_LISTING_TRANSIT, {"listing_id": listing}).fetchall()
    agent.execute(ONE_LISTING_PRICE, (listing,)).fetchall()
    places = {"listing_id": listing, "radius": 500, "kind_key": None, "kind_value": None}
    agent.execute(PLACES_NEAR_LISTING, places | {"limit": 5}).fetchall()
    for query in VOCABULARY.values():
        agent.execute(query).fetchall()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE listings SET price = 1 WHERE id = (SELECT min(id) FROM listings)",
        "DELETE FROM listings WHERE id = (SELECT min(id) FROM listings)",
        "INSERT INTO features (key, label_he, label_en) VALUES ('x', 'x', 'x')",
        "CREATE TABLE agent_was_here (id int)",
        "TRUNCATE places",
    ],
)
def test_the_agent_can_change_nothing(agent, statement):
    with pytest.raises(psycopg.errors.Error):
        agent.execute(statement)


def test_asking_for_a_writable_transaction_does_not_help(agent):
    agent.execute("SET TRANSACTION READ WRITE")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent.execute("UPDATE listings SET price = 1 WHERE id = (SELECT min(id) FROM listings)")


@pytest.mark.parametrize(
    "table", ["raw_posts", "sightings", "collection_runs", "page_fetches", "listing_history"]
)
def test_the_raw_layer_is_invisible_to_the_agent(agent, table):
    # raw_posts holds advertisers' names
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent.execute(f"SELECT 1 FROM {table} LIMIT 1")
