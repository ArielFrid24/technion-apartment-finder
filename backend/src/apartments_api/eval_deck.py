"""Does the learning deck find better flats than the form alone? Simulated people answer.

Real swipes are too few to judge a policy (one person, tens of swipes), so this simulates
people over the real active flats. Each has a hidden true taste, a logistic model like the
deck's own, built so the form tells only part of it:

  - The form: random priorities (0 to 3) for the four aspects and the features, zero to two
    nice-to-haves, and a rent limit.
  - The true taste: each aspect weighs 2 per priority step plus noise (people misjudge how
    much things matter to them), each nice-to-have about 1, and three tastes never stated:
    two features (liked or disliked) and one area. The bias is set so about 15% of the flats
    in the pool would be kept.
  - A swipe: right with the true chance. Each person has one random number per flat, shared
    by all the policies, so the policies differ only in what they show (common random
    numbers), not in luck.

Four ways to choose the next card, 50 cards each:

  - random: no model at all, the floor.
  - form: the best flat by the prior from the form, never updated. What the deck could do
    without learning; the same ranking idea as the fixed order.
  - greedy: refitted after every swipe, always the best by the current best guess. Learns,
    but explores only by accident.
  - thompson: refitted after every swipe, the best under one draw from the posterior. What
    the deck did at first.
  - thompson-0.5, thompson-0.25: the same, drawing with the posterior's spread halved or
    quartered (tempered), so it explores less. The deck uses thompson-0.25 since this
    evaluation (2026-12-22); before, the full spread.

Measured per person and policy:

  - kept: the expected number of right swipes over the 50 cards (the sum of the true chances,
    less noisy than counting the simulated swipes).
  - regret: how far that falls short of the best 50 flats the person could have been shown.
  - late: the mean true chance over the last 10 cards: what learning has bought by then.
  - found: the share of the three hidden tastes that "what I learned" would state at the
    end, with the right sign.

Differences between policies come with 95% intervals from a paired bootstrap over people:
the same people saw every policy, so each person's difference is what is resampled.

Limits: the simulated people follow the model's own form (a logistic taste over the same
columns), which flatters any policy that uses that form; they give no reasons and see no near
misses. It judges choosing, not the model's shape. The real swipes, with their logged chance
of being shown, are for that (off-policy evaluation, later).

Run: uv run python -m apartments_api.eval_deck --people 200
"""

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from . import deck_model as model

POLICIES = ("random", "form", "greedy", "thompson", "thompson-0.5", "thompson-0.25")
# Tempered Thompson sampling: draws from the posterior with its spread scaled by this much,
# so it explores less. "thompson" is the deck's own, at 1
TEMPER = {"thompson": 1.0, "thompson-0.5": 0.5, "thompson-0.25": 0.25}
CARDS = 50
LATE = 10
BASE_RATE = 0.15
RENT_LIMITS = (3000, 3500, 4000, 5000)
# A feature or area is used as a hidden taste only if this share of the pool has it: a taste
# for something two flats have could not be learnt by anyone
MIN_SHARE = 0.05
# The same thresholds as "what I learned" (deck.py)
MIN_SHIFT = 0.4
MIN_SURE = 1.5


@dataclass(frozen=True)
class Person:
    priorities: dict[str, int]
    nice_to_have: list[str]
    pool: np.ndarray  # rows of the flats inside the rent limit
    truth: np.ndarray  # the true taste, one weight per column
    hidden: list[tuple[int, float]]  # the never-stated tastes: column, true weight
    luck: np.ndarray  # one uniform number per flat: a right swipe when below the true chance


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return np.exp(-np.logaddexp(0, -z))


def make_person(
    space: model.Space,
    x: np.ndarray,
    prices: Sequence[float | None],
    rng: np.random.Generator,
    hidden_strength: tuple[float, float] = (1.0, 2.0),
) -> Person:
    """One simulated person: a form, a true taste partly outside it, and their luck."""
    index = space.index
    priorities = {a: int(rng.integers(0, 4)) for a in (*model.ASPECTS, "features")}
    limit = rng.choice(RENT_LIMITS)
    pool = np.array([i for i, p in enumerate(prices) if p is None or p <= limit])

    def common(prefix: str) -> list[str]:
        share = x[pool].mean(axis=0)
        return [c for c in space.columns if c.startswith(prefix) and share[index[c]] >= MIN_SHARE]

    features = common("feature:")
    picked = rng.permutation(features)
    nice = [c.removeprefix("feature:") for c in picked[: rng.integers(0, 3)]]
    truth = np.zeros(len(space.columns))
    for a in model.ASPECTS:
        truth[index[f"aspect:{a}"]] = model.ASPECT_STRENGTH * priorities[a] + rng.normal(0, 1)
    for key in nice:
        truth[index[f"feature:{key}"]] = 1.0 + rng.normal(0, 0.5)
    hidden = []
    unstated = [c for c in picked if c.removeprefix("feature:") not in nice]
    for column in unstated[:2]:
        weight = (1 if rng.random() < 0.7 else -1) * rng.uniform(*hidden_strength)
        hidden.append((index[column], weight))
    areas = common("area:")
    if areas:
        hidden.append((index[rng.choice(areas)], rng.uniform(*hidden_strength)))
    for i, weight in hidden:
        truth[i] = weight
    # The bias that makes about BASE_RATE of the pool a right swipe
    low, high = -20.0, 20.0
    for _ in range(50):
        mid = (low + high) / 2
        truth[index["bias"]] = mid
        low, high = (mid, high) if _sigmoid(x[pool] @ truth).mean() < BASE_RATE else (low, mid)
    return Person(priorities, nice, pool, truth, hidden, rng.random(len(x)))


def run(
    policy: str,
    person: Person,
    space: model.Space,
    x: np.ndarray,
    rng: np.random.Generator,
    cards: int = CARDS,
) -> dict:
    """One person through one policy: what was shown, and what was learnt at the end."""
    start = model.prior(space, person.priorities, person.nice_to_have)
    belief = start
    left = list(person.pool)
    chance = _sigmoid(x @ person.truth)
    shown: list[int] = []
    kept: list[float] = []
    for _ in range(min(cards, len(left))):
        if policy == "random":
            pick = left[int(rng.integers(len(left)))]
        else:
            if policy in TEMPER:
                scale = TEMPER[policy]
                theta = model.Gaussian(belief.mean, belief.cov * scale**2).sample(rng, 1)[0]
            else:
                theta = belief.mean
            pick = left[int(np.argmax(x[left] @ theta))]
        left.remove(pick)
        shown.append(pick)
        kept.append(1.0 if person.luck[pick] < chance[pick] else 0.0)
        if policy == "greedy" or policy in TEMPER:
            rows = x[shown]
            belief = model.fit(start, rows, np.array(kept), np.ones(len(shown)))
    best = np.sort(chance[person.pool])[::-1][: len(shown)]
    found = 0
    for i, weight in person.hidden:
        mean, sd = belief.mean[i], np.sqrt(belief.cov[i, i])
        said = abs(mean - start.mean[i]) >= MIN_SHIFT and abs(mean) / sd >= MIN_SURE
        found += bool(said and np.sign(mean) == np.sign(weight))
    return {
        "kept": float(chance[shown].sum()),
        "regret": float(best.sum() - chance[shown].sum()),
        "late": float(chance[shown[-LATE:]].mean()),
        "found": found / len(person.hidden) if person.hidden else 0.0,
        "swiped_right": int(sum(kept)),
    }


def paired_interval(
    a: np.ndarray, b: np.ndarray, rng: np.random.Generator, rounds: int = 5000
) -> tuple[float, float, float]:
    """The mean of a - b over people, and a 95% interval from resampling the people."""
    diff = a - b
    means = diff[rng.integers(0, len(diff), (rounds, len(diff)))].mean(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    return float(diff.mean()), float(low), float(high)


def evaluate(
    space: model.Space,
    flats: Sequence[model.Flat],
    people: int,
    seed: int = 0,
    cards: int = CARDS,
    hidden_strength: tuple[float, float] = (1.0, 2.0),
) -> dict:
    """Every policy for the same simulated people, and the paired differences."""
    rng = np.random.default_rng(seed)
    x = space.design(flats)
    prices = [f.price for f in flats]
    results: dict[str, dict[str, list[float]]] = {p: {} for p in POLICIES}
    for _ in range(people):
        person = make_person(space, x, prices, rng, hidden_strength)
        for policy in POLICIES:
            # Each policy gets its own stream, so one drawing more does not shift another's
            outcome = run(
                policy, person, space, x, np.random.default_rng(rng.integers(2**32)), cards
            )
            for key, value in outcome.items():
                results[policy].setdefault(key, []).append(value)
    summary = {
        policy: {key: float(np.mean(values)) for key, values in metrics.items()}
        for policy, metrics in results.items()
    }
    boot = np.random.default_rng(seed + 1)
    comparisons = {}
    for a, b in (
        ("thompson", "form"),
        ("thompson", "greedy"),
        ("thompson-0.25", "greedy"),
        ("thompson-0.5", "greedy"),
        ("greedy", "form"),
        ("form", "random"),
    ):
        comparisons[f"{a} - {b}"] = {
            key: paired_interval(np.array(results[a][key]), np.array(results[b][key]), boot)
            for key in ("kept", "late", "found")
        }
    return {
        "people": people,
        "cards": cards,
        "pool": len(flats),
        "hidden_strength": list(hidden_strength),
        "summary": summary,
        "comparisons": comparisons,
    }


def _report(result: dict) -> str:
    lines = [
        f"{result['people']} simulated people, {result['cards']} cards each, "
        f"{result['pool']} active flats, hidden tastes of {result['hidden_strength'][0]:g} "
        f"to {result['hidden_strength'][1]:g}",
        "",
        "| policy | kept (expected) | regret | late chance | hidden found |",
        "|---|---|---|---|---|",
    ]
    for policy, m in result["summary"].items():
        lines.append(
            f"| {policy} | {m['kept']:.1f} | {m['regret']:.1f} | {m['late']:.2f} | "
            f"{m['found']:.0%} |"
        )
    lines += ["", "| difference | kept | late chance | hidden found |", "|---|---|---|---|"]
    for name, c in result["comparisons"].items():
        cells = [
            f"{c[k][0]:+.2f} [{c[k][1]:+.2f}, {c[k][2]:+.2f}]" for k in ("kept", "late", "found")
        ]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    import os

    from psycopg.rows import dict_row

    from .db import _connect
    from .deck import FLATS, _flat

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--people", type=int, default=200)
    parser.add_argument("--cards", type=int, default=CARDS)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--hidden",
        type=float,
        nargs=2,
        default=(1.0, 2.0),
        metavar=("LOW", "HIGH"),
        help="how strong the never-stated tastes are, in log-odds",
    )
    parser.add_argument("--json", help="also write the full result here")
    args = parser.parse_args()
    with _connect(os.environ["POSTGRES_USER"], os.environ["POSTGRES_PASSWORD"]) as conn:
        conn.row_factory = dict_row
        rows = [row for row in conn.execute(FLATS) if row["active"]]
        vocabulary = [row["key"] for row in conn.execute("SELECT key FROM features")]
    flats = [_flat(row) for row in rows]
    space = model.Space.from_flats(flats, vocabulary)
    result = evaluate(space, flats, args.people, args.seed, args.cards, tuple(args.hidden))
    print(_report(result))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1)


if __name__ == "__main__":
    main()
