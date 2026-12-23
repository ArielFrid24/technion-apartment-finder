"""Search by words, and the hybrid of words and meaning.

Why this exists: Ariel judged 165 ads for 11 fuzzy queries, and on those judgements plain
key-word matching was as precise as search by meaning (0.89 against 0.85). Hebrew rental ads
say things plainly, so words work. Each method still finds ads the other misses, so the
standard answer is to run both and combine the rankings.

Search by words, for short Hebrew ads:
  - Hebrew final letters are written in their ordinary form (ץ -> צ, ם -> מ ...), so that
    "שופץ" and "שופצה" share the stem "שופצ". Without this the stem was missed.
  - Each query word is trimmed of a common ending (ות, ים, ית, ה, ת), and also tried without a
    one-letter prefix (ו, ה, ב, ל, כ, ש), since Hebrew joins "and", "the", "in" to the word.
  - An ad matches a word when the stem appears anywhere in it, which also covers prefixes and
    endings on the ad's side ("בשקט" contains "שקט").
  - Rarer words count for more (inverse document frequency); an ad's score is the sum over the
    query words it contains.

The hybrid uses reciprocal rank fusion: each ad scores 1 / (60 + its rank) in each ranking,
summed. It needs no tuning of how the two methods' scores compare, only their orders.
"""

import math
import re
from collections.abc import Iterable

import psycopg

FINAL_LETTERS = str.maketrans("ךםןףץ", "כמנפצ")
# Niqqud and cantillation marks
MARKS = re.compile(r"[֑-ׇ]")
WORD = re.compile(r"[א-תa-z0-9]+")
ENDINGS = ("ות", "ים", "ית", "ה", "ת")
# One-letter prefixes Hebrew joins to a word: and, the, in, to, as, that. Mem ("from") is left
# out: tried on the judged ads it changed nothing, and it produces junk stems such as "ואר"
# from "מוארת". The cost is that "משופצת" does not find "שופץ".
PREFIXES = "והבלכש"
MIN_STEM = 3
# Words that say nothing about what a flat is like
STOPWORDS = {
    "דירה", "דירת", "דירות", "עם", "של", "את", "על", "לא", "יש", "גם", "מאוד", "הרבה", "או",
    "אני", "מחפש", "מחפשת", "מחפשים", "רוצה", "צריך", "צריכה", "קרוב", "קרובה", "ליד",
    "a", "an", "the", "with", "and", "or", "flat", "apartment", "very",
}  # fmt: skip
FUSION_K = 60


def normalise(text: str) -> str:
    return MARKS.sub("", text).lower().translate(FINAL_LETTERS)


def _trim(word: str) -> str:
    for ending in ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= MIN_STEM:
            return word[: -len(ending)]
    return word


def stems(word: str) -> set[str]:
    """The forms of one query word to look for: trimmed, and without a joined prefix."""
    word = normalise(word)
    forms = {_trim(word)}
    if len(word) >= 4 and word[0] in PREFIXES:
        forms.add(_trim(word[1:]))
    return {form for form in forms if len(form) >= MIN_STEM}


def query_words(text: str) -> list[set[str]]:
    """The query's meaningful words, each as its set of stems."""
    words = [w for w in WORD.findall(normalise(text)) if w not in STOPWORDS]
    return [forms for forms in (stems(w) for w in words) if forms]


def score_by_words(text: str, documents: dict[int, str]) -> dict[int, float]:
    """Each document's score for the query; documents matching no word are left out."""
    normalised = {doc_id: normalise(body or "") for doc_id, body in documents.items()}
    total = len(normalised) or 1
    scores: dict[int, float] = {}
    for forms in query_words(text):
        matching = [doc_id for doc_id, body in normalised.items() if any(f in body for f in forms)]
        if not matching:
            continue
        idf = math.log(1 + total / len(matching))
        for doc_id in matching:
            scores[doc_id] = scores.get(doc_id, 0.0) + idf
    return scores


def fuse(*rankings: Iterable[int], k: int = FUSION_K) -> dict[int, float]:
    """Reciprocal rank fusion: the sum of 1 / (k + rank) over the rankings, rank from 1."""
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1 / (k + rank)
    return fused


def active_descriptions(
    conn: psycopg.Connection, listing_ids: list[int] | None = None
) -> dict[int, str]:
    rows = conn.execute(
        """
        SELECT id, description FROM area_listings
        WHERE status = 'active' AND description IS NOT NULL
          AND (%(ids)s::bigint[] IS NULL OR id = ANY(%(ids)s))
        """,
        {"ids": listing_ids},
    ).fetchall()
    return {row["id"]: row["description"] for row in rows}


def rank_by_words(
    conn: psycopg.Connection, text: str, listing_ids: list[int] | None = None
) -> list[tuple[int, float]]:
    """(listing id, score) for every active ad matching a query word, best first."""
    scores = score_by_words(text, active_descriptions(conn, listing_ids))
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def rank_hybrid(
    conn: psycopg.Connection,
    text: str,
    query_vector: list[float],
    listing_ids: list[int] | None = None,
) -> list[tuple[int, float]]:
    """(listing id, fused score) for every active ad, best first: words and meaning fused."""
    # Imported here: semantic loads the embedding model's library, which words does not need
    from apartments_api.semantic import rank_by_meaning

    by_meaning = rank_by_meaning(conn, query_vector, listing_ids=listing_ids, limit=100_000)
    by_words = rank_by_words(conn, text, listing_ids)
    fused = fuse([row["id"] for row in by_meaning], [doc_id for doc_id, _ in by_words])
    return sorted(fused.items(), key=lambda item: (-item[1], item[0]))
