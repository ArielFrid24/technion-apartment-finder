"""An embedding of each ad's description, for search by meaning.

An embedding model turns a text into a list of numbers so that texts with similar meaning
get similar numbers. The model here is free and runs on this machine. One embedding per ad
is enough: descriptions are short (about 220 characters), so there is nothing to split.

Only ads with no embedding yet, or whose description changed, are computed, so running this
after each update costs only the new ads.

Usage: uv run python -m apartments.enrich.embeddings
"""

from collections.abc import Callable

import psycopg

from apartments.db import connect

# Chosen on 2026-10-11 after comparing it with BAAI/bge-m3 on our own ads: about the same
# quality on Hebrew, four times faster. The backend must use the same model for queries.
MODEL = "intfloat/multilingual-e5-base"
# This model family expects every stored text to start with "passage: " and every search
# query with "query: "
DOCUMENT_PREFIX = "passage: "
BATCH_SIZE = 64

Encoder = Callable[[list[str]], list[list[float]]]


def load_encoder() -> Encoder:
    """Load the model. Imported here because it takes seconds and is often not needed."""
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(MODEL, device="cpu")

    def encode(texts: list[str]) -> list[list[float]]:
        vectors = model.encode(
            [DOCUMENT_PREFIX + text for text in texts],
            batch_size=16,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return vectors.tolist()

    return encode


def to_pgvector(vector: list[float]) -> str:
    """The text form pgvector reads: [0.1,0.2,...]"""
    return "[" + ",".join(f"{value:.6f}" for value in vector) + "]"


def compute_embeddings(
    conn: psycopg.Connection,
    encode: Encoder | None = None,
    *,
    model: str = MODEL,
    commit: bool = True,
) -> int:
    """Embed the descriptions that need it. Returns how many were computed.

    encode, model and commit exist so the tests can run without the real model.
    """
    # An ad whose description was removed must not still be found by its old text
    conn.execute(
        """
        DELETE FROM listing_embeddings e USING listings l
        WHERE e.listing_id = l.id AND e.model = %s AND l.description IS NULL
        """,
        (model,),
    )
    if commit:
        conn.commit()
    todo = conn.execute(
        """
        SELECT l.id, l.description
        FROM listings l
        LEFT JOIN listing_embeddings e ON e.listing_id = l.id AND e.model = %s
        WHERE l.description IS NOT NULL
          AND (e.listing_id IS NULL OR e.text_hash <> md5(l.description))
        ORDER BY l.id
        """,
        (model,),
    ).fetchall()
    if not todo:
        return 0  # without loading the model
    encode = encode or load_encoder()

    for start in range(0, len(todo), BATCH_SIZE):
        batch = todo[start : start + BATCH_SIZE]
        vectors = encode([description for _, description in batch])
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO listing_embeddings (listing_id, model, text_hash, embedding)
                VALUES (%s, %s, md5(%s), %s::vector)
                ON CONFLICT (listing_id, model) DO UPDATE
                SET text_hash = EXCLUDED.text_hash, embedding = EXCLUDED.embedding,
                    computed_at = now()
                """,
                [
                    (listing_id, model, description, to_pgvector(vector))
                    for (listing_id, description), vector in zip(batch, vectors, strict=True)
                ],
            )
        if commit:
            conn.commit()
    return len(todo)


def main() -> None:
    with connect() as conn:
        done = compute_embeddings(conn)
    print(f"embeddings computed for {done} ads")


if __name__ == "__main__":
    main()
