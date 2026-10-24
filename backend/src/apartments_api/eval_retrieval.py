"""Score search by text against the ads a person judged: by meaning, by words, and hybrid.

Reads data/evals/retrieval_labels.csv (one row per query and ad, relevant 1 or 0) and, for
each query and method, ranks every active ad as the site does. One difference: the site's
words mode returns only the ads containing a query word, while here the rest follow in order
of meaning, so that every method ranks the same ads. Reported per method, averaged over the
queries:

  precision@5, @8  among the judged ads in ranking order, the share relevant in the first
                   5 or 8. Unjudged ads are skipped rather than counted as wrong (the usual
                   way to score with a judged pool, called a condensed list).

The judged pool came from search by meaning and key words, so a method that ranks unjudged ads
highly is scored on fewer of its results. Judging those ads too (a second round of pooling)
removes that bias; make the sheet with make_round_two().

Usage (with the database running):
  uv run python -m apartments_api.eval_retrieval              score the three methods
  uv run python -m apartments_api.eval_retrieval --round-two  write the sheet of ads to judge
"""

import csv
from collections import defaultdict
from pathlib import Path

from apartments_api.db import get_conn
from apartments_api.semantic import embed_query, rank_by_meaning
from apartments_api.words import fuse, rank_by_words

LABELS = Path(__file__).parents[3] / "data" / "evals" / "retrieval_labels.csv"
ROUND_TWO = LABELS.with_name("retrieval_to_label_round2.csv")


def read_labels(path: Path = LABELS) -> tuple[dict[str, dict[int, int]], dict[str, str]]:
    """({query id: {listing id: 1 or 0}}, {query id: query text})"""
    labels: dict[str, dict[int, int]] = defaultdict(dict)
    texts: dict[str, str] = {}
    with path.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            labels[row["query_id"]][int(row["listing_id"])] = int(row["relevant"])
            texts[row["query_id"]] = row["query"]
    return dict(labels), texts


def rankings(conn, text: str) -> dict[str, list[int]]:
    """Every active ad in order, for each method."""
    by_meaning = [row["id"] for row in rank_by_meaning(conn, embed_query(text), limit=100_000)]
    by_words = [doc_id for doc_id, _ in rank_by_words(conn, text)]
    fused = fuse(by_meaning, by_words)
    hybrid = sorted(fused, key=lambda doc_id: (-fused[doc_id], doc_id))
    # Words rank only the ads containing a query word; the rest follow by meaning, as a
    # person scrolling past the word matches would see them
    seen = set(by_words)
    words_then_meaning = by_words + [doc_id for doc_id in by_meaning if doc_id not in seen]
    return {"meaning": by_meaning, "words": words_then_meaning, "hybrid": hybrid}


def precision_at(ranking: list[int], judged: dict[int, int], k: int) -> float | None:
    """None when none of the judged ads is still active, as happens once they are all gone."""
    condensed = [doc_id for doc_id in ranking if doc_id in judged][:k]
    if not condensed:
        return None
    return sum(judged[doc_id] for doc_id in condensed) / len(condensed)


def make_round_two(path: Path = ROUND_TWO) -> int:
    """Write the ads that words or hybrid rank in their top 8 but nobody judged yet."""
    labels, texts = read_labels()
    opened = get_conn()
    conn = next(opened)
    descriptions = {
        row["id"]: row["description"]
        for row in conn.execute("SELECT id, description FROM listings")
    }
    rows = []
    for query_id, judged in labels.items():
        found = rankings(conn, texts[query_id])
        new = dict.fromkeys(
            doc_id
            for method in ("hybrid", "words")
            for doc_id in found[method][:8]
            if doc_id not in judged
        )
        for doc_id in sorted(new):  # by id, which says nothing about which method found it
            text = " ".join((descriptions[doc_id] or "").split())
            rows.append([query_id, texts[query_id], doc_id, text, ""])
    opened.close()
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["query_id", "query", "listing_id", "description", "relevant"])
        writer.writerows(rows)
    return len(rows)


def main() -> None:
    labels, texts = read_labels()
    scored: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    opened = get_conn()
    conn = next(opened)
    print(f"{'query':12} " + "  ".join(f"{m:>22}" for m in ("meaning", "words", "hybrid")))
    print(f"{'':12} " + "  ".join(f"{'p@5  p@8  unjudged@8':>22}" for _ in range(3)))
    for query_id, judged in labels.items():
        cells = []
        for method, ranking in rankings(conn, texts[query_id]).items():
            scores = {
                "p@5": precision_at(ranking, judged, 5),
                "p@8": precision_at(ranking, judged, 8),
                "unjudged in top 8": sum(doc_id not in judged for doc_id in ranking[:8]),
            }
            for name, value in scores.items():
                if value is not None:
                    scored[method][name].append(value)
            cells.append(" ".join("   -" if v is None else f"{v:4.2f}" for v in scores.values()))
        print(f"{query_id:12} " + "  ".join(f"{c:>22}" for c in cells))
    means = {
        method: [sum(values) / len(values) for values in by_name.values()]
        for method, by_name in scored.items()
    }
    print(
        f"{'mean':12} " + "  ".join(f"{' '.join(f'{v:4.2f}' for v in means[m]):>22}" for m in means)
    )
    opened.close()


if __name__ == "__main__":
    import sys

    if "--round-two" in sys.argv:
        print(f"{make_round_two()} ads to judge in the second round")
    else:
        main()
