"""Deciding which ads need an embedding, tested with a stand-in for the real model."""

import psycopg
import pytest

from apartments.db import connect
from apartments.enrich.embeddings import compute_embeddings, to_pgvector

MODEL = "test-model"


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    connection.close()


class FakeEncoder:
    """Stands in for the model: every text becomes [its length, 1], and calls are recorded."""

    def __init__(self):
        self.texts: list[str] = []

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return [[float(len(text)), 1.0] for text in texts]


def add_listing(conn, description) -> int:
    return conn.execute(
        "INSERT INTO listings (city, description, first_seen_at, last_seen_at, extractor_version) "
        "VALUES ('עיר בדיקה', %s, now(), now(), 'test') RETURNING id",
        (description,),
    ).fetchone()[0]


def embedding_of(conn, listing_id):
    row = conn.execute(
        "SELECT embedding::text FROM listing_embeddings WHERE listing_id = %s AND model = %s",
        (listing_id, MODEL),
    ).fetchone()
    return row and row[0]


def run(conn, encoder) -> int:
    return compute_embeddings(conn, encoder, model=MODEL, commit=False)


def test_the_text_form_pgvector_reads():
    assert to_pgvector([0.5, -1.0, 2.0]) == "[0.500000,-1.000000,2.000000]"


def test_an_ad_with_a_description_gets_an_embedding(conn):
    listing = add_listing(conn, "דירה שקטה")
    encoder = FakeEncoder()
    run(conn, encoder)
    assert "דירה שקטה" in encoder.texts
    assert embedding_of(conn, listing) == "[9,1]"


def test_an_ad_without_a_description_is_skipped(conn):
    listing = add_listing(conn, None)
    run(conn, FakeEncoder())
    assert embedding_of(conn, listing) is None


def test_a_second_run_computes_nothing(conn):
    add_listing(conn, "דירה שקטה")
    run(conn, FakeEncoder())
    encoder = FakeEncoder()
    assert run(conn, encoder) == 0
    assert encoder.texts == []


def test_a_changed_description_is_embedded_again(conn):
    listing = add_listing(conn, "דירה שקטה")
    run(conn, FakeEncoder())
    conn.execute("UPDATE listings SET description = 'דירה שקטה ומוארת' WHERE id = %s", (listing,))
    encoder = FakeEncoder()
    assert run(conn, encoder) == 1
    assert encoder.texts == ["דירה שקטה ומוארת"]
    assert embedding_of(conn, listing) == "[16,1]"


def test_the_embedding_of_a_removed_description_is_dropped(conn):
    listing = add_listing(conn, "דירה שקטה")
    run(conn, FakeEncoder())
    conn.execute("UPDATE listings SET description = NULL WHERE id = %s", (listing,))
    run(conn, FakeEncoder())
    assert embedding_of(conn, listing) is None


def test_models_are_kept_side_by_side(conn):
    listing = add_listing(conn, "דירה שקטה")
    run(conn, FakeEncoder())
    compute_embeddings(conn, FakeEncoder(), model="another-test-model", commit=False)
    models = conn.execute(
        "SELECT count(*) FROM listing_embeddings WHERE listing_id = %s", (listing,)
    ).fetchone()[0]
    assert models == 2
