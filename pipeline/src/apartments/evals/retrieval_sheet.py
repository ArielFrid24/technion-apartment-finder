"""Make the sheet for judging search by meaning: for each fuzzy query, ads to mark relevant or not.

Only a person can say whether an ad really describes a quiet flat, so the evaluation needs
human judgements. Judging all 2,000 ads for every query is too much, so each query gets a
pool of candidates from two different methods, as standard retrieval evaluations do
(this is called pooling):

  - the top ads by meaning, from the embedding model we use;
  - ads that contain one of the query's key words, chosen at random;
  - one random ad, as a check that the person judging is not marking everything relevant.

Pooling from two methods matters: if the pool came only from our model, ads it misses could
never be found relevant, and its score would look better than it is.

The sheet holds real ad text, so it is written to the git-ignored data folder.

Usage: uv run python -m apartments.evals.retrieval_sheet
"""

import csv
import random
import re
from pathlib import Path

from apartments.db import connect
from apartments.enrich.embeddings import MODEL

OUT = Path(__file__).parents[4] / "data" / "evals" / "retrieval_to_label.csv"
TOP_BY_MEANING = 8
BY_KEYWORD = 6
RANDOM_CONTROLS = 1
SEED = 20261016

# id, the query, and a pattern for its key words (Hebrew word stems)
QUERIES = [
    ("quiet", "דירה שקטה", r"שקט"),
    ("bright", "דירה מוארת עם הרבה אור", r"מואר|הרבה אור|שטופת"),
    ("sea-view", "נוף לים", r"נוף"),
    ("garden", "דירה עם גינה או חצר", r"גינה|חצר"),
    ("renovated", "דירה משופצת לאחרונה", r"שופצ|משופצ"),
    ("couple", "מתאימה לזוג", r"זוג"),
    ("spacious", "דירה מרווחת", r"מרווח"),
    ("new-kitchen", "מטבח חדש", r"מטבח חדש|מטבח משופץ"),
    ("airy", "דירה מאווררת עם כיווני אוויר", r"כיווני אוויר|מאוורר"),
    ("well-kept", "דירה שמורה ומטופחת", r"שמור|מטופח|נקי"),
    ("students", "מתאימה לסטודנטים", r"סטודנט"),
    ("central", "קרוב למרכז ולתחבורה ציבורית", r"מרכז|תחבורה"),
]


def main() -> None:
    from sentence_transformers import SentenceTransformer

    random.seed(SEED)
    model = SentenceTransformer(MODEL, device="cpu")
    rows = []
    with connect() as conn:
        ads = dict(
            conn.execute(
                "SELECT id, description FROM listings "
                "WHERE status = 'active' AND description IS NOT NULL"
            ).fetchall()
        )
        for query_id, query, pattern in QUERIES:
            vector = model.encode("query: " + query, normalize_embeddings=True).tolist()
            literal = "[" + ",".join(f"{v:.6f}" for v in vector) + "]"
            by_meaning = [
                row[0]
                for row in conn.execute(
                    """
                    SELECT e.listing_id FROM listing_embeddings e
                    JOIN listings l ON l.id = e.listing_id
                    WHERE e.model = %s AND l.status = 'active'
                    ORDER BY e.embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (MODEL, literal, TOP_BY_MEANING),
                )
            ]
            matching = [
                i for i, text in ads.items() if re.search(pattern, text) and i not in by_meaning
            ]
            by_keyword = random.sample(matching, min(BY_KEYWORD, len(matching)))
            others = [i for i in ads if i not in by_meaning and i not in by_keyword]
            controls = random.sample(others, RANDOM_CONTROLS)
            pool = by_meaning + by_keyword + controls
            # Shuffled, so the person judging cannot tell which method found which ad
            random.shuffle(pool)
            for listing_id in pool:
                text = " ".join(ads[listing_id].split())
                rows.append([query_id, query, listing_id, text, ""])

    OUT.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig so that Excel opens the Hebrew correctly
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["query_id", "query", "listing_id", "description", "relevant"])
        writer.writerows(rows)
    print(f"{len(rows)} ads to judge for {len(QUERIES)} queries, written to {OUT}")


if __name__ == "__main__":
    main()
