"""Learning a person's taste from their swipes, and choosing the next card from it.

The model is a Bayesian logistic regression: the chance of a right swipe is
sigmoid(x . theta), where x describes the flat and theta is the person's taste. With one
person and tens of swipes there is too little data for anything bigger, and too little for
"people like you" (collaborative filtering): there is only one person.

  - The prior on theta comes from the form. A priority of "a lot" for a short walk starts the
    walk weight high; a feature never mentioned starts at zero, but with room to move, so the
    model can find tastes the person never stated.
  - The posterior is a Gaussian found by Laplace's method: Newton's method to the most likely
    theta, and the curvature there for the uncertainty. It is refitted from all the swipes on
    every request; with at most a few hundred swipes this takes milliseconds.
  - Thompson sampling chooses each card: draw one plausible theta from the posterior, show the
    flat that is best under it. While the model is unsure its draws differ, so the cards vary
    (exploring); as it becomes sure they agree (exploiting). Nothing needs tuning.
  - For each card the chance that Thompson sampling would have picked it is estimated by
    counting over many draws, and stored with the swipe. That is what lets another policy be
    judged later on the swipes already made (off-policy evaluation).

A reason given for a left swipe ("price", "location", "size") adds a second, half-weight
observation in which only the blamed part of the flat is shown: the dislike is pinned on that
part instead of being spread over everything. "Looks" and "other" blame nothing the model can
see, so they are only stored.

Pure numbers here, no database, so it is tested on its own.
"""

from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

# The aspects the form gives priorities to, each a goodness between 0 and 1
ASPECTS = ("price", "walk", "size", "deal")
# How strongly a priority of 1, 2 or 3 sets the starting weight of its aspect. A goodness is
# centred to -0.5 .. 0.5, so "a lot" (3) is worth up to 3 in log-odds between the worst and the
# best flat, and "matters" (2) up to 2.
ASPECT_STRENGTH = 2.0
ASPECT_VARIANCE = 2.0
# A nice-to-have feature starts at this much per step of the features priority
NICE_STRENGTH = 0.5
FEATURE_VARIANCE = 0.5
# Areas and property types are many, each seen a few times: kept close to zero until the
# swipes say otherwise
GROUP_VARIANCE = 0.3
BIAS_VARIANCE = 1.0
PHOTOS_VARIANCE = 0.5
# An area or a property type gets its own weight once this many active flats have it
MIN_GROUP = 15
REASON_WEIGHT = 0.5
# An area or a street the person asked to see more (or less) of starts at this much, about a
# nice-to-have at the top priority; the swipes can still move it
PLACE_STRENGTH = 1.5


def percentile(values: Sequence[float | None], reference: Sequence[float], higher_is_better: bool):
    """Each value's place among the reference values, 0 to 1; 0.5 when not known.

    The share of the reference below it, ties counting half. So shekels, minutes and square
    metres all become "how many flats does this one beat", without choosing units.
    """
    known = sorted(reference)
    out = []
    for value in values:
        if value is None or not known:
            out.append(0.5)
            continue
        below = bisect_left(known, value)
        equal = bisect_right(known, value) - below
        share = (below + 0.5 * equal) / len(known)
        out.append(share if higher_is_better else 1 - share)
    return out


@dataclass(frozen=True)
class Flat:
    """What the model knows about one flat."""

    id: int
    price: float | None  # None when unknown or probably one roommate's share
    walk: float | None
    size: float | None
    premium: float | None  # price over the fair-price estimate, minus 1
    features: frozenset[str]  # stated as present
    area: str | None
    property_type: str | None
    photos: int
    # "city/street" as the ad states it, or None
    street: str | None = None


@dataclass(frozen=True)
class Space:
    """The columns of x: which areas, types and features get a weight of their own."""

    columns: tuple[str, ...]
    reference: dict[str, list[float]]

    @classmethod
    def from_flats(
        cls, active: Iterable[Flat], vocabulary: Iterable[str], named: Iterable[str] = ()
    ) -> "Space":
        """named: area: and street: columns the person set, which get a weight however few
        flats they have."""
        active = list(active)
        named = set(named)
        areas = Counter(f.area for f in active if f.area)
        types = Counter(f.property_type for f in active if f.property_type)
        usual_type = types.most_common(1)[0][0] if types else None
        columns = (
            "bias",
            *(f"aspect:{a}" for a in ASPECTS),
            "photos",
            *(f"feature:{k}" for k in sorted(vocabulary)),
            *(
                f"area:{a}"
                for a, n in sorted(areas.items())
                if n >= MIN_GROUP or f"area:{a}" in named
            ),
            *sorted(name for name in named if name.startswith("street:")),
            *(f"type:{t}" for t, n in sorted(types.items()) if n >= MIN_GROUP and t != usual_type),
        )
        reference = {
            "price": [f.price for f in active if f.price is not None],
            "walk": [f.walk for f in active if f.walk is not None],
            "size": [f.size for f in active if f.size is not None],
            "deal": [f.premium for f in active if f.premium is not None],
            "photos": [float(f.photos) for f in active],
        }
        return cls(columns, reference)  # type: ignore[arg-type]

    @property
    def index(self) -> dict[str, int]:
        return {name: i for i, name in enumerate(self.columns)}

    def design(self, flats: Sequence[Flat]) -> np.ndarray:
        """x for each flat, one row each."""
        index = self.index
        x = np.zeros((len(flats), len(self.columns)))
        x[:, index["bias"]] = 1.0
        for aspect, values, higher in (
            ("price", [f.price for f in flats], False),
            ("walk", [f.walk for f in flats], False),
            ("size", [f.size for f in flats], True),
            ("deal", [f.premium for f in flats], False),
        ):
            x[:, index[f"aspect:{aspect}"]] = (
                np.array(percentile(values, self.reference[aspect], higher)) - 0.5
            )
        x[:, index["photos"]] = (
            np.array(percentile([float(f.photos) for f in flats], self.reference["photos"], True))
            - 0.5
        )
        for row, flat in enumerate(flats):
            for key in flat.features:
                if (i := index.get(f"feature:{key}")) is not None:
                    x[row, i] = 1.0
            if flat.area and (i := index.get(f"area:{flat.area}")) is not None:
                x[row, i] = 1.0
            if flat.street and (i := index.get(f"street:{flat.street}")) is not None:
                x[row, i] = 1.0
            if flat.property_type and (i := index.get(f"type:{flat.property_type}")) is not None:
                x[row, i] = 1.0
        return x

    def blamed(self, reason: str) -> list[int]:
        """The columns a reason for a left swipe points at; empty when it points at none."""
        prefixes = {
            "price": ("aspect:price", "aspect:deal"),
            "location": ("aspect:walk", "area:"),
            "size": ("aspect:size",),
        }.get(reason, ())
        return [i for i, name in enumerate(self.columns) if name.startswith(prefixes)]


@dataclass(frozen=True)
class Gaussian:
    mean: np.ndarray
    cov: np.ndarray

    def sample(self, rng: np.random.Generator, n: int) -> np.ndarray:
        return rng.multivariate_normal(self.mean, self.cov, size=n, method="cholesky")


# Thompson sampling draws from the posterior with its spread scaled by this much (tempered).
# Judged on 200 simulated people (eval_deck, 2026-12-22): the full spread explored too much
# and showed 3.5 to 8 fewer good flats in a session than always taking the best guess; a
# quarter of it is within about 1 of that, while every flat keeps a chance above zero of being
# shown, which judging other orders on the real swipes needs.
TEMPER = 0.25

# A weight the person said is wrong stays where the form put it: this little room to move
PINNED_VARIANCE = 1e-6


def prior(
    space: Space,
    priorities: dict[str, int],
    nice_to_have: Iterable[str],
    pinned: Iterable[str] = (),
    places: dict[str, float] | None = None,
) -> Gaussian:
    """The starting belief about the person's taste, from their form.

    pinned names columns the person corrected ("that is not true"): they keep their starting
    weight whatever the swipes say. places gives area: and street: columns a starting weight,
    plus for more and minus for less.
    """
    places = places or {}
    nice = set(nice_to_have)
    pinned = set(pinned)
    mean = np.zeros(len(space.columns))
    var = np.zeros(len(space.columns))
    for i, name in enumerate(space.columns):
        kind, _, key = name.partition(":")
        if kind == "bias":
            var[i] = BIAS_VARIANCE
        elif kind == "aspect":
            mean[i], var[i] = ASPECT_STRENGTH * priorities.get(key, 0), ASPECT_VARIANCE
        elif kind == "feature":
            strength = NICE_STRENGTH * priorities.get("features", 0) if key in nice else 0.0
            mean[i], var[i] = strength, FEATURE_VARIANCE
        elif kind == "photos":
            var[i] = PHOTOS_VARIANCE
        else:
            mean[i], var[i] = places.get(name, 0.0), GROUP_VARIANCE
        if name in pinned:
            var[i] = PINNED_VARIANCE
    return Gaussian(mean, np.diag(var))


@dataclass(frozen=True)
class Swiped:
    flat: Flat
    right: bool
    reason: str | None = None


def observations(
    space: Space, swipes: Sequence[Swiped]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """x, y and weights to fit: one row per swipe, and one more per left swipe with a reason."""
    if not swipes:
        width = len(space.columns)
        return np.zeros((0, width)), np.zeros(0), np.zeros(0)
    x = space.design([s.flat for s in swipes])
    rows, ys, ws = (
        [x],
        [np.array([1.0 if s.right else 0.0 for s in swipes])],
        [np.ones(len(swipes))],
    )
    for row, swipe in zip(x, swipes, strict=True):
        if swipe.right or not swipe.reason:
            continue
        blamed = space.blamed(swipe.reason)
        if not blamed:
            continue
        only = np.zeros_like(row)
        only[blamed] = row[blamed]
        rows.append(only[None, :])
        ys.append(np.zeros(1))
        ws.append(np.array([REASON_WEIGHT]))
    return np.vstack(rows), np.concatenate(ys), np.concatenate(ws)


def _log_posterior(
    start: Gaussian,
    precision0: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    w: np.ndarray,
    theta: np.ndarray,
) -> float:
    """The log of the posterior, up to a constant: the swipes' log likelihood plus the prior."""
    z = x @ theta
    # log p(y | z) for a logistic model, written so a large z does not overflow
    likelihood = -(w * (y * np.logaddexp(0, -z) + (1 - y) * np.logaddexp(0, z))).sum()
    d = theta - start.mean
    return float(likelihood - d @ precision0 @ d / 2)


def fit(start: Gaussian, x: np.ndarray, y: np.ndarray, w: np.ndarray, steps: int = 50) -> Gaussian:
    """The posterior by Laplace's method: Newton's method to its peak, its curvature there.

    Each Newton step is halved until it raises the posterior. A full step can overshoot: once
    the swipes are separated the predictions saturate, the curvature falls to the prior's
    alone, and the next full step lands far past the peak.
    """
    precision0 = np.linalg.inv(start.cov)
    theta = start.mean.copy()
    value = _log_posterior(start, precision0, x, y, w, theta)
    for _ in range(steps):
        p = sigmoid(x @ theta)
        gradient = x.T @ (w * (y - p)) - precision0 @ (theta - start.mean)
        hessian = x.T @ (x * (w * p * (1 - p))[:, None]) + precision0
        step = np.linalg.solve(hessian, gradient)
        size = 1.0
        while size > 1e-6:
            candidate = theta + size * step
            new = _log_posterior(start, precision0, x, y, w, candidate)
            if new >= value:
                break
            size /= 2
        else:
            break
        theta, value = candidate, new
        if np.max(np.abs(size * step)) < 1e-8:
            break
    p = sigmoid(x @ theta)
    hessian = x.T @ (x * (w * p * (1 - p))[:, None]) + precision0
    cov = np.linalg.inv(hessian)
    return Gaussian(theta, (cov + cov.T) / 2)


def sigmoid(z: np.ndarray) -> np.ndarray:
    """1 / (1 + e^-z), written so a large z does not overflow."""
    return np.exp(-np.logaddexp(0, -z))


@dataclass(frozen=True)
class Pick:
    row: int
    # The chance Thompson sampling picks this flat from the ones left at its turn
    propensity: float
    # Not among the best fifth by the current best guess: shown to learn, not because it is
    # thought best
    exploring: bool


def thompson(
    belief: Gaussian,
    x: np.ndarray,
    count: int,
    rng: np.random.Generator,
    draws: int = 200,
    exclude: Iterable[int] = (),
    temper: float = TEMPER,
) -> list[Pick]:
    """Choose up to count rows of x in turn, each the best under one draw from the belief.

    The draws come from the belief with its spread scaled by temper; the chance stored with
    each pick is the chance under those same draws.
    """
    belief = Gaussian(belief.mean, belief.cov * temper**2)
    left = [i for i in range(len(x)) if i not in set(exclude)]
    picks = []
    for _ in range(min(count, len(left))):
        pick = left[int(np.argmax(x[left] @ belief.sample(rng, 1)[0]))]
        picks.append(choice_stats(belief, x, left, pick, rng, draws))
        left.remove(pick)
    return picks


def choice_stats(
    belief: Gaussian,
    x: np.ndarray,
    left: list[int],
    pick: int,
    rng: np.random.Generator,
    draws: int,
) -> Pick:
    """How often Thompson sampling picks this row from those left, and whether it explores."""
    thetas = belief.sample(rng, draws)
    winners = np.argmax(x[left] @ thetas.T, axis=0)
    position = left.index(pick)
    # The draw that did pick it counts too, so a real pick is never estimated at zero (a
    # later evaluation divides by this chance)
    propensity = float((np.sum(winners == position) + 1) / (draws + 1))
    expected = x[left] @ belief.mean
    # The share of the other flats it beats by the best guess; alone, it beats them all
    others = len(left) - 1
    rank = float(np.sum(expected < expected[position]) / others) if others else 1.0
    return Pick(row=pick, propensity=propensity, exploring=rank < 0.8)


def contributions(space: Space, belief: Gaussian, row: np.ndarray) -> dict[str, float]:
    """How much each column adds to this flat's expected score, by the current best guess."""
    return {
        name: float(value * weight)
        for name, value, weight in zip(space.columns, row, belief.mean, strict=True)
        if name != "bias" and value != 0
    }


def describe(space: Space, belief: Gaussian) -> list[dict[str, Any]]:
    """The learnt weights against their starting points, for inspection and tests."""
    return [
        {"column": name, "weight": float(m), "sd": float(np.sqrt(v))}
        for name, m, v in zip(space.columns, belief.mean, np.diag(belief.cov), strict=True)
    ]
