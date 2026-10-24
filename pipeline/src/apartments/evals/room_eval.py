"""Score the ways of telling a whole flat from a room against Ariel's labels.

Reads data/evals/room_to_label.csv (labelled W, R or ?) and room_groups.csv (the group each
ad was sampled from, and the group's size). Ads labelled ? are left out of the scores and
counted. For each method: precision and recall for "room", with 95% intervals, from the
sample as labelled, and re-weighted to all ads (each ad counts for its group's size over
the number labelled from it), since the sample over-represents the hard cases.

Methods (see apartments.models.room_kind): price_rule, phrase_rule, a text classifier
(character patterns of the ad and the price per room, logistic regression, scored on the
folds it was not trained on), and the model, whose answers are saved and reused, so a
rerun costs nothing.

Usage: uv run python -m apartments.evals.room_eval [--ask-model]
"""

import csv
import math
import sys
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix, hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold

from apartments.models.room_kind import MODEL, Ad, ask_model, is_small, phrase_rule, price_rule

DATA = Path(__file__).parents[4] / "data" / "evals"
LABELS = DATA / "room_to_label.csv"
GROUPS = DATA / "room_groups.csv"
ANSWERS = DATA / f"room_answers_{MODEL}.csv"
# Dollars per million tokens, input and output (October 2026)
PRICE = (0.10, 0.50)


def load() -> list[dict]:
    groups = {r["id"]: r for r in csv.DictReader(GROUPS.open(encoding="utf-8"))}
    rows = []
    for r in csv.DictReader(LABELS.open(encoding="utf-8-sig")):
        rooms = float(r["rooms"]) if r["rooms"] else None
        label = r["label"].strip().upper() or ("W" if rooms is not None and rooms <= 2 else "")
        rows.append(
            {
                "id": r["id"],
                "label": label,
                "group": groups[r["id"]]["group"],
                "group_size": int(groups[r["id"]]["group_size"]),
                "ad": Ad(
                    int(r["price"]) if r["price"] else None,
                    rooms,
                    int(float(r["size_sqm"])) if r["size_sqm"] else None,
                    r["description"],
                ),
            }
        )
    return rows


def classifier_predictions(rows: list[dict], seed: int = 0) -> dict[str, str]:
    """Out-of-fold predictions: each ad is predicted by a model trained without it."""
    judged = [r for r in rows if r["label"] in ("W", "R") and not is_small(r["ad"])]
    texts = [r["ad"].description or "" for r in judged]
    per_room = np.array([[math.log((r["ad"].price or 1) / (r["ad"].rooms or 1))] for r in judged])
    y = np.array([r["label"] == "R" for r in judged])
    predictions = {r["id"]: "W" for r in rows if is_small(r["ad"])}
    folds = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    for train, test in folds.split(texts, y):
        vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), min_df=2)
        x_train = hstack(
            [vectorizer.fit_transform([texts[i] for i in train]), csr_matrix(per_room[train])]
        )
        x_test = hstack(
            [vectorizer.transform([texts[i] for i in test]), csr_matrix(per_room[test])]
        )
        model = LogisticRegression(max_iter=2000, class_weight="balanced", C=1.0)
        model.fit(x_train, y[train])
        for i, is_room in zip(test, model.predict(x_test), strict=True):
            predictions[judged[i]["id"]] = "R" if is_room else "W"
    return predictions


def model_predictions(rows: list[dict], ask: bool) -> tuple[dict[str, str], float]:
    """The model's answers, from the saved file; with ask, missing ones are asked for."""
    saved = {}
    if ANSWERS.exists():
        saved = {r["id"]: r for r in csv.DictReader(ANSWERS.open(encoding="utf-8"))}
    if ask:
        import anthropic
        from dotenv import find_dotenv, load_dotenv

        load_dotenv(find_dotenv(usecwd=True))  # the API key lives in .env
        client = anthropic.Anthropic(timeout=60.0, max_retries=2)
        for r in rows:
            if r["id"] not in saved:
                label, tokens_in, tokens_out = ask_model(client, r["ad"])
                saved[r["id"]] = {"id": r["id"], "label": label, "in": tokens_in, "out": tokens_out}
        with ANSWERS.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["id", "label", "in", "out"])
            writer.writeheader()
            writer.writerows(saved.values())
    cost = sum(int(a["in"]) * PRICE[0] + int(a["out"]) * PRICE[1] for a in saved.values()) / 1e6
    return {i: a["label"] for i, a in saved.items()}, cost


def wilson(hits: float, n: float) -> str:
    if n == 0:
        return "-"
    p, z = hits / n, 1.96
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{p:.2f} [{max(0, centre - half):.2f}-{min(1, centre + half):.2f}]"


def score(rows: list[dict], predictions: dict[str, str]) -> dict:
    judged = [r for r in rows if r["label"] in ("W", "R") and r["id"] in predictions]
    labelled_per_group: dict[str, int] = {}
    for r in judged:
        labelled_per_group[r["group"]] = labelled_per_group.get(r["group"], 0) + 1
    tp = fp = fn = wtp = wfp = wfn = 0.0
    for r in judged:
        weight = r["group_size"] / labelled_per_group[r["group"]]
        said, truth = predictions[r["id"]] == "R", r["label"] == "R"
        tp, fp, fn = tp + (said and truth), fp + (said and not truth), fn + (truth and not said)
        wtp += weight * (said and truth)
        wfp += weight * (said and not truth)
        wfn += weight * (truth and not said)
    unsure = sum(predictions.get(r["id"]) == "?" for r in judged)
    return {
        "precision": wilson(tp, tp + fp),
        "recall": wilson(tp, tp + fn),
        "false rooms": int(fp),
        "missed rooms": int(fn),
        "answered ?": unsure,
        "precision (all ads)": f"{wtp / (wtp + wfp):.2f}" if wtp + wfp else "-",
        "recall (all ads)": f"{wtp / (wtp + wfn):.2f}" if wtp + wfn else "-",
    }


def main() -> None:
    rows = load()
    judged = [r for r in rows if r["label"] in ("W", "R")]
    counts = {label: sum(r["label"] == label for r in rows) for label in ("R", "W", "?")}
    print(f"{len(rows)} ads: {counts['R']} rooms, {counts['W']} whole, {counts['?']} unclear")
    model, cost = model_predictions(rows, ask="--ask-model" in sys.argv)
    methods = {
        "price_rule": {r["id"]: price_rule(r["ad"]) for r in rows},
        "phrase_rule": {r["id"]: phrase_rule(r["ad"]) for r in rows},
        "classifier": classifier_predictions(rows),
    }
    if model:
        methods[MODEL] = model
    for name, predictions in methods.items():
        print(f"\n{name}" + (f"  (cost ${cost:.4f})" if name == MODEL else ""))
        for key, value in score(rows, predictions).items():
            print(f"  {key:20} {value}")
        wrong = [
            r["id"] for r in judged if (predictions.get(r["id"]) == "R") != (r["label"] == "R")
        ]
        print(f"  {'wrong on':20} {wrong}")


if __name__ == "__main__":
    main()
