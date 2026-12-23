"""Search by meaning: rank ads by how well their description matches a free text.

This is the retrieval half of RAG. The pipeline stores an embedding of every ad's
description (see pipeline/src/apartments/enrich/embeddings.py). Here the search text is
embedded with the same model, and the ads are ranked by how close their embedding is to it.

It finds "a calm street, no noise" for the query "quiet", which no exact filter can do. It
cannot enforce anything exact, and it cannot tell "quiet" from "not quiet" reliably, so its
results are candidates to be read, not facts.
"""

from collections.abc import Callable
from functools import lru_cache

import psycopg

# Must be the model the pipeline embedded the ads with: numbers from different models
# cannot be compared
MODEL = "intfloat/multilingual-e5-base"
# This model family expects a search query to start with "query: "
QUERY_PREFIX = "query: "

Embedder = Callable[[str], list[float]]


@lru_cache(maxsize=1)
def _model():
    # Imported and loaded on first use: it takes several seconds and about 1 GB of memory
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(MODEL, device="cpu")


def embed_query(text: str) -> list[float]:
    """The embedding of a search text."""
    return _model().encode(QUERY_PREFIX + text, normalize_embeddings=True).tolist()


def warm_up() -> None:
    """Load the model ahead of the first query. A failure here is not fatal: the first
    query would then load it, or report the problem, itself."""
    try:
        _model()
    except Exception as e:
        print(f"the embedding model could not be loaded ahead of time: {e}")


def get_embedder() -> Embedder:
    """What the endpoints use to embed a query. The tests replace it with a stand-in."""
    return embed_query


def rank_by_meaning(
    conn: psycopg.Connection,
    vector: list[float],
    *,
    model: str = MODEL,
    listing_ids: list[int] | None = None,
    limit: int = 20,
) -> list[dict]:
    """The active ads closest in meaning to the embedded text, best first.

    With listing_ids, only those listings are ranked: this is how a fuzzy preference is
    applied inside the results of an exact search. The score is the cosine similarity,
    from -1 to 1; only its order means much, not its size.
    """
    query = "[" + ",".join(f"{value:.6f}" for value in vector) + "]"
    return conn.execute(
        """
        SELECT l.id, l.description, l.neighborhood, l.price,
               (1 - (e.embedding <=> %(query)s::vector))::float AS score
        FROM listing_embeddings e
        JOIN area_listings l ON l.id = e.listing_id
        WHERE e.model = %(model)s
          AND l.status = 'active'
          AND (%(ids)s::bigint[] IS NULL OR l.id = ANY(%(ids)s))
        ORDER BY e.embedding <=> %(query)s::vector, l.id
        LIMIT %(limit)s
        """,
        {"query": query, "model": model, "ids": listing_ids, "limit": limit},
    ).fetchall()
