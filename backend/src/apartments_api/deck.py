"""The swipe deck: flats one at a time, to swipe right (shortlist) or left.

Two kinds of preference:
  - must-haves are the search form (search.py): a flat that fails one never appears, and a
    flat whose ad does not say comes after every flat known to pass;
  - priorities say how much each of five things matters, from 0 (not at all) to 3: a lower
    price, a shorter walk, a bigger flat, a price below the fair-price estimate, and the
    nice-to-have features.

Two orders ("policies"):
  - learning (thompson-0.25, the default): a model of the person's taste, started from the form
    and updated from every swipe, chooses each card by Thompson sampling (deck_model.py). It
    sees every feature, area and property type, not only those in the form, so it can find
    tastes the person never stated. About one card in ten is a near miss: a flat just outside
    one must-have (up to 10% over the rent limit, 5 more minutes' walk, or half a room),
    labelled as such, to learn whether a limit is firmer than it needs to be.
  - fixed (fixed-1, stage 1): the priorities' weighted mean of each aspect's goodness, the
    share of the other flats in the deck this one beats. Kept as the baseline the learning
    has to beat.

Every swipe is stored with how its card was chosen (the policy, the score, the chance the
policy had of picking it, whether it was a near miss), so policies can be compared on the
swipes already made.

Nothing here names a feature: the nice-to-haves are checked against the vocabulary in the
database, as the search form's features are.
"""

from bisect import bisect_left, bisect_right
from datetime import datetime
from typing import Literal

import numpy as np
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator, model_validator

from apartments_api import deck_model as model
from apartments_api.search import (
    Found,
    Range,
    SearchError,
    SearchRequest,
    Walk,
    _unique,
    run_search,
)

FIXED = "fixed-1"
# thompson-1 until 2026-12-22: the full posterior spread; now a quarter of it (model.TEMPER)
LEARNING = "thompson-0.25"
# The cleaning step's flag for a price under 500 a room (pipeline/src/apartments/cleaning.py)
PER_ROOM_FLAG = "price_per_room_low"
# A priority's goodness must be at least this for it to be given as a reason for the card
REASON_AT_LEAST = 0.6
# A learnt contribution must add at least this much log-odds to be given as a reason
CONTRIBUTION_AT_LEAST = 0.25
MAX_REASONS = 3
# One near miss in this many cards, and how far outside a limit it may be
NEAR_MISS_EVERY = 10
NEAR_PRICE = 0.10
NEAR_WALK_MINUTES = 5
NEAR_ROOMS = 0.5

Aspect = Literal["price", "walk", "size", "deal", "features", "area"]


class Priorities(BaseModel):
    """How much each aspect matters: 0 not at all, 3 a lot."""

    price: int = Field(2, ge=0, le=3, description="A lower rent")
    walk: int = Field(2, ge=0, le=3, description="A shorter walk to campus")
    size: int = Field(1, ge=0, le=3, description="More square metres")
    deal: int = Field(2, ge=0, le=3, description="Cheaper than the fair-price estimate")
    features: int = Field(1, ge=0, le=3, description="The nice-to-have features")


class PlacePreference(BaseModel):
    """An area or a street to see more of, less of, or never, in the deck only."""

    kind: Literal["area", "street"]
    name: str = Field(min_length=1, max_length=100)
    # Needed for a street, since some street names are in more than one city
    city: str | None = Field(None, max_length=100)
    want: Literal["more", "less", "never"]

    @model_validator(mode="after")
    def _street_has_city(self) -> "PlacePreference":
        if self.kind == "street" and not self.city:
            raise ValueError("a street needs its city")
        return self

    @property
    def column(self) -> str:
        return f"area:{self.name}" if self.kind == "area" else f"street:{self.city}/{self.name}"


class DeckRequest(BaseModel):
    must: SearchRequest = Field(default_factory=SearchRequest)
    priorities: Priorities = Field(default_factory=Priorities)
    nice_to_have: list[str] = Field(default_factory=list, max_length=30)
    count: int = Field(10, ge=1, le=50)
    policy: Literal["learning", "fixed"] = "learning"
    # Learnt tastes the person said are wrong, by column (feature:balcony, area:..., aspect:walk):
    # they stay where the form put them
    ignore: list[str] = Field(default_factory=list, max_length=200)
    places: list[PlacePreference] = Field(default_factory=list, max_length=60)

    @field_validator("ignore")
    @classmethod
    def _columns(cls, names: list[str]) -> list[str]:
        for name in names:
            if not name.startswith(("aspect:", "feature:", "area:", "type:", "photos")):
                raise ValueError(f"not a column of the taste model: {name}")
        return list(dict.fromkeys(names))

    drop_repeats = field_validator("nice_to_have")(staticmethod(_unique))


class Reason(BaseModel):
    """Something the card does well on: why it is shown."""

    aspect: Aspect
    # For the fixed order the aspect's goodness (0.6 to 1); for the learning one, how much it
    # adds to the model's expectation, in log-odds
    goodness: float
    # For the features aspect: the features meant
    features: list[str] = []
    # For the area aspect: its name
    area: str | None = None


class NearMiss(BaseModel):
    """The one must-have this flat is just outside, and by how much."""

    limit: Literal["price", "walk", "rooms"]
    by: float


class Card(BaseModel):
    id: int
    status: Literal["match", "possible"]
    unknown: list[str]
    score: float
    rank: int
    reasons: list[Reason]
    # The chance the policy had of picking this card at its turn; 1 for the fixed order
    propensity: float = 1.0
    # Shown to learn rather than because it is thought best
    exploring: bool = False
    near_miss: NearMiss | None = None
    # Every photo of the ad, in its order; the first is the one the map and list show
    images: list[str] = []


class Deck(BaseModel):
    policy: str
    # Flats that pass the must-haves and have not been swiped yet
    pool_size: int
    swiped: int
    # The swipes the learning order learnt from; 0 for the fixed order
    learned_from: int = 0
    cards: list[Card]


def goodness(values: list[float | None], higher_is_better: bool) -> list[float]:
    """For each value, the share of the other known values it beats; 0.5 when not known.

    Ties count half, so equal values get equal goodness.
    """
    known = sorted(v for v in values if v is not None)
    if len(known) < 2:
        return [0.5] * len(values)
    result = []
    for value in values:
        if value is None:
            result.append(0.5)
            continue
        below = bisect_left(known, value)
        equal = bisect_right(known, value) - below
        share_below = (below + 0.5 * (equal - 1)) / (len(known) - 1)
        result.append(share_below if higher_is_better else 1 - share_below)
    return result


def _check_features(conn: psycopg.Connection, names: list[str]) -> None:
    known = {row["key"] for row in conn.execute("SELECT key FROM features")}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise SearchError("nice_to_have", "unknown names", unknown, sorted(known))


def _passing(conn: psycopg.Connection, form: SearchRequest) -> list[Found]:
    # Every flat that passes: the form's own limit (at most 2,000, for the agent) does not
    # apply here, and model_copy does not re-check it
    return run_search(conn, form.model_copy(update={"limit": 1_000_000})).listings


def build_deck(
    conn: psycopg.Connection, request: DeckRequest, rng: np.random.Generator | None = None
) -> Deck:
    """The next cards: flats passing the must-haves that have not been swiped yet."""
    _check_features(conn, request.nice_to_have)
    swiped = {row["listing_id"] for row in conn.execute("SELECT listing_id FROM swipes")}
    never = _never(conn, request.places)
    pool = [f for f in _passing(conn, request.must) if f.id not in swiped and f.id not in never]
    if request.policy == "fixed":
        deck = _fixed_deck(conn, request, pool, len(swiped))
    else:
        deck = _learning_deck(conn, request, pool, swiped, never, rng or np.random.default_rng())
    return _with_images(conn, deck)


NEVER = """
    SELECT id FROM listings
    WHERE neighborhood = ANY(%(areas)s)
       OR (city || '/' || street) = ANY(%(streets)s)
"""


class AreaOrStreet(BaseModel):
    """An area or a street with active flats, for the deck's form to offer."""

    kind: Literal["area", "street"]
    name: str
    city: str
    flats: int


PLACES = """
    SELECT 'area' AS kind, neighborhood AS name, min(city) AS city, count(*) AS flats
    FROM area_listings
    WHERE status = 'active' AND neighborhood IS NOT NULL
    GROUP BY neighborhood
    UNION ALL
    SELECT 'street', street, city, count(*)
    FROM area_listings
    WHERE status = 'active' AND street IS NOT NULL
    GROUP BY city, street
    ORDER BY flats DESC, name
"""


def areas_and_streets(conn: psycopg.Connection) -> list[AreaOrStreet]:
    """Every area and street with active flats, the most flats first."""
    return [AreaOrStreet(**row) for row in conn.execute(PLACES)]


def _never(conn: psycopg.Connection, places: list[PlacePreference]) -> set[int]:
    """The flats in an area or on a street the person never wants in their deck."""
    areas = [p.name for p in places if p.want == "never" and p.kind == "area"]
    streets = [f"{p.city}/{p.name}" for p in places if p.want == "never" and p.kind == "street"]
    if not areas and not streets:
        return set()
    return {row["id"] for row in conn.execute(NEVER, {"areas": areas, "streets": streets})}


def _with_images(conn: psycopg.Connection, deck: Deck) -> Deck:
    """Give each card all the photos of its ad."""
    rows = conn.execute(
        "SELECT id, image_urls FROM listings WHERE id = ANY(%s)", ([c.id for c in deck.cards],)
    )
    images = {row["id"]: row["image_urls"] or [] for row in rows}
    for card in deck.cards:
        card.images = images.get(card.id, [])
    return deck


ASPECTS = """
    SELECT l.id, l.features, l.quality_flags, p.mid
    FROM listings l
    LEFT JOIN price_estimates p ON p.listing_id = l.id
    WHERE l.id = ANY(%s)
"""


def _fixed_deck(
    conn: psycopg.Connection, request: DeckRequest, pool: list[Found], swiped: int
) -> Deck:
    """Stage 1: the priorities' weighted mean of each aspect's goodness, best first."""
    extra = {row["id"]: row for row in conn.execute(ASPECTS, ([f.id for f in pool],))}
    # A price that is probably one roommate's share says nothing about the flat's rent, so it
    # counts as unknown rather than as a bargain
    prices: list[float | None] = [
        None if PER_ROOM_FLAG in extra[f.id]["quality_flags"] else f.price or None for f in pool
    ]
    premiums = []
    for listing, price in zip(pool, prices, strict=True):
        mid = extra[listing.id]["mid"]
        premiums.append(price / mid - 1 if price and mid else None)
    stated = [
        [key for key in request.nice_to_have if extra[f.id]["features"].get(key) is True]
        for f in pool
    ]
    good: dict[str, list[float]] = {
        "price": goodness(prices, higher_is_better=False),
        "walk": goodness([f.walk_minutes for f in pool], higher_is_better=False),
        "size": goodness([f.size_sqm for f in pool], higher_is_better=True),
        "deal": goodness(premiums, higher_is_better=False),
        "features": [
            len(keys) / len(request.nice_to_have) if request.nice_to_have else 0.5
            for keys in stated
        ],
    }
    weights = request.priorities.model_dump()
    if not request.nice_to_have:
        weights["features"] = 0
    total = sum(weights.values())

    scored = []
    for i, listing in enumerate(pool):
        score = sum(weights[a] * good[a][i] for a in good) / total if total else 0.5
        strengths = sorted(
            (a for a in good if weights[a] and good[a][i] >= REASON_AT_LEAST),
            key=lambda a: -weights[a] * (good[a][i] - 0.5),
        )[:MAX_REASONS]
        reasons = [
            Reason(
                aspect=a,  # type: ignore[arg-type]
                goodness=round(good[a][i], 3),
                features=stated[i] if a == "features" else [],
            )
            for a in strengths
        ]
        scored.append((listing, score, reasons))

    # Flats known to pass every must-have come first, as in the search; then the best score
    scored.sort(key=lambda item: (item[0].status != "match", -item[1], item[0].id))
    cards = [
        Card(
            id=listing.id,
            status=listing.status,
            unknown=listing.unknown,
            score=round(score, 4),
            rank=rank,
            reasons=reasons,
        )
        for rank, (listing, score, reasons) in enumerate(scored[: request.count], start=1)
    ]
    return Deck(policy=FIXED, pool_size=len(pool), swiped=swiped, cards=cards)


FLATS = """
    SELECT l.id, l.price, l.size_sqm, l.features, l.quality_flags, l.neighborhood,
           l.city, l.street, l.property_type,
           jsonb_array_length(coalesce(l.image_urls, '[]'::jsonb)) AS photos,
           l.status = 'active' AS active, p.mid,
           (SELECT min(w.walk_minutes)::float FROM listing_walks w
            WHERE w.listing_id = l.id) AS walk
    FROM listings l
    LEFT JOIN price_estimates p ON p.listing_id = l.id
    -- New cards only from the area; every swiped flat still teaches, wherever it is
    WHERE (l.status = 'active' AND l.id IN (SELECT id FROM area_listings))
       OR l.id IN (SELECT listing_id FROM swipes)
"""


def _flat(row: dict) -> model.Flat:
    # A price that is probably one roommate's share says nothing about the flat's rent
    price = None if PER_ROOM_FLAG in row["quality_flags"] else row["price"] or None
    return model.Flat(
        id=row["id"],
        price=price,
        walk=row["walk"],
        size=row["size_sqm"],
        premium=price / row["mid"] - 1 if price and row["mid"] else None,
        features=frozenset(key for key, value in row["features"].items() if value is True),
        area=row["neighborhood"],
        property_type=row["property_type"],
        photos=row["photos"],
        street=f"{row['city']}/{row['street']}" if row["street"] else None,
    )


def _near_misses(
    conn: psycopg.Connection, must: SearchRequest, passing: set[int], swiped: set[int]
) -> dict[int, tuple[Found, NearMiss]]:
    """Flats just outside exactly one of the rent, walk and rooms limits, and by how much."""
    relaxed: dict = {}
    if must.price and must.price.max is not None:
        relaxed["price"] = Range(min=must.price.min, max=must.price.max * (1 + NEAR_PRICE))
    if must.walk:
        relaxed["walk"] = Walk(
            group_key=must.walk.group_key, max_minutes=must.walk.max_minutes + NEAR_WALK_MINUTES
        )
    if must.rooms:
        relaxed["rooms"] = Range(
            min=None if must.rooms.min is None else must.rooms.min - NEAR_ROOMS,
            max=None if must.rooms.max is None else must.rooms.max + NEAR_ROOMS,
        )
    if not relaxed:
        return {}
    found = {}
    for flat in _passing(conn, must.model_copy(update=relaxed)):
        if flat.id in passing or flat.id in swiped:
            continue
        broken = []
        if "price" in relaxed and flat.price is not None and flat.price > must.price.max:  # type: ignore[union-attr,operator]
            broken.append(NearMiss(limit="price", by=flat.price - must.price.max))  # type: ignore[union-attr,operator]
        if "walk" in relaxed and flat.walk_minutes is not None:
            if flat.walk_minutes > must.walk.max_minutes:  # type: ignore[union-attr]
                broken.append(
                    NearMiss(limit="walk", by=round(flat.walk_minutes - must.walk.max_minutes, 1))  # type: ignore[union-attr]
                )
        if "rooms" in relaxed and flat.rooms is not None and must.rooms:
            if must.rooms.min is not None and flat.rooms < must.rooms.min:
                broken.append(NearMiss(limit="rooms", by=must.rooms.min - flat.rooms))
            if must.rooms.max is not None and flat.rooms > must.rooms.max:
                broken.append(NearMiss(limit="rooms", by=flat.rooms - must.rooms.max))
        # Outside two limits at once, or by something else the relaxed form does not see
        if len(broken) == 1 and flat.status == "match":
            found[flat.id] = (flat, broken[0])
    return found


def _near_miss_slot(conn: psycopg.Connection, count: int) -> int | None:
    """Where in this batch the next near miss goes: about one card in NEAR_MISS_EVERY."""
    since = 0
    for row in conn.execute("SELECT near_miss FROM swipes ORDER BY swiped_at DESC, id DESC"):
        if row["near_miss"] is not None:
            break
        since += 1
    slot = max(0, NEAR_MISS_EVERY - 1 - since)
    return slot if slot < count else None


def _learnt_reasons(space: model.Space, belief: model.Gaussian, row: np.ndarray) -> list[Reason]:
    parts = model.contributions(space, belief, row)
    reasons: list[tuple[float, Reason]] = []
    features = [
        (value, name.removeprefix("feature:"))
        for name, value in parts.items()
        if name.startswith("feature:") and value >= CONTRIBUTION_AT_LEAST
    ]
    if features:
        features.sort(reverse=True)
        reasons.append(
            (
                sum(v for v, _ in features),
                Reason(
                    aspect="features",
                    goodness=round(sum(v for v, _ in features), 3),
                    features=[k for _, k in features[:3]],
                ),
            )
        )
    for name, value in parts.items():
        if value < CONTRIBUTION_AT_LEAST:
            continue
        if name.startswith("aspect:"):
            aspect = name.removeprefix("aspect:")
            reasons.append((value, Reason(aspect=aspect, goodness=round(value, 3))))  # type: ignore[arg-type]
        elif name.startswith("area:"):
            area = name.removeprefix("area:")
            reasons.append((value, Reason(aspect="area", goodness=round(value, 3), area=area)))
    reasons.sort(key=lambda item: -item[0])
    return [reason for _, reason in reasons[:MAX_REASONS]]


def _taste(conn: psycopg.Connection, request: DeckRequest):
    """The taste model fitted to every swipe: its columns, the flats, the swipes, the prior
    from the form and the posterior."""
    rows = {row["id"]: row for row in conn.execute(FLATS)}
    flats = {flat_id: _flat(row) for flat_id, row in rows.items()}
    vocabulary = [row["key"] for row in conn.execute("SELECT key FROM features")]
    places = {p.column: p for p in request.places if p.want != "never"}
    space = model.Space.from_flats(
        (flats[i] for i, row in rows.items() if row["active"]), vocabulary, places
    )
    history = [
        model.Swiped(flats[s["listing_id"]], s["decision"] == "right", s["reason"])
        for s in conn.execute("SELECT listing_id, decision, reason FROM swipes ORDER BY id")
        if s["listing_id"] in flats
    ]
    start = model.prior(
        space,
        request.priorities.model_dump(),
        request.nice_to_have,
        request.ignore,
        {
            column: model.PLACE_STRENGTH if p.want == "more" else -model.PLACE_STRENGTH
            for column, p in places.items()
        },
    )
    belief = model.fit(start, *model.observations(space, history))
    return space, flats, history, start, belief


def _learning_deck(
    conn: psycopg.Connection,
    request: DeckRequest,
    pool: list[Found],
    swiped: set[int],
    never: set[int],
    rng: np.random.Generator,
) -> Deck:
    """The learning order: Thompson sampling from a taste model fitted to every swipe."""
    space, flats, history, start, belief = _taste(conn, request)

    near = _near_misses(conn, request.must, {f.id for f in pool}, swiped | never)
    near_slot = _near_miss_slot(conn, request.count) if near else None
    # Flats known to pass every must-have are chosen from first, as in the search
    matches = [f for f in pool if f.status == "match"]
    possible = [f for f in pool if f.status == "possible"]
    groups = [matches, possible]
    xs = [space.design([flats[f.id] for f in group]) for group in groups]
    near_list = list(near.values())
    near_x = space.design([flats[f.id] for f, _ in near_list]) if near_list else None

    taken: list[set[int]] = [set(), set()]
    cards: list[Card] = []
    for slot in range(request.count):
        if slot == near_slot and near_x is not None:
            pick = model.thompson(belief, near_x, 1, rng)[0]
            found, miss = near_list[pick.row]
            cards.append(_learnt_card(space, belief, near_x[pick.row], found, pick, slot, miss))
            continue
        for g, (group, x) in enumerate(zip(groups, xs, strict=True)):
            if len(taken[g]) < len(group):
                pick = model.thompson(belief, x, 1, rng, exclude=taken[g])[0]
                taken[g].add(pick.row)
                cards.append(_learnt_card(space, belief, x[pick.row], group[pick.row], pick, slot))
                break
        else:
            break
    return Deck(
        policy=LEARNING,
        pool_size=len(pool),
        swiped=len(swiped),
        learned_from=len(history),
        cards=cards,
    )


def _learnt_card(
    space: model.Space,
    belief: model.Gaussian,
    row: np.ndarray,
    found: Found,
    pick: model.Pick,
    slot: int,
    near_miss: NearMiss | None = None,
) -> Card:
    return Card(
        id=found.id,
        status=found.status,
        unknown=found.unknown,
        # The model's chance of a right swipe, by its current best guess
        score=round(float(1 / (1 + np.exp(-(row @ belief.mean)))), 4),
        rank=slot + 1,
        reasons=_learnt_reasons(space, belief, row),
        propensity=round(pick.propensity, 4),
        exploring=pick.exploring,
        near_miss=near_miss,
    )


# What I learned: a learnt taste is worth saying once there are this many swipes, the taste
# has been seen on enough of them, it moved this far from where the form put it, and the model
# is this sure of its sign
MIN_SWIPES_TO_LEARN = 8
MIN_SEEN = 3
MIN_SHIFT = 0.4
MIN_SURE = 1.5
MAX_INSIGHTS = 8


class Insight(BaseModel):
    """One thing the swipes say that the form did not."""

    column: str
    kind: Literal["feature", "area", "type", "aspect"]
    key: str
    # likes / dislikes for a feature, area or type; more / less for an aspect's priority
    direction: Literal["likes", "dislikes", "more", "less"]
    weight: float
    sd: float
    start: float
    # The swipes on flats with it, and on the others: how many were kept, of how many
    kept_with: int = 0
    seen_with: int = 0
    kept_without: int = 0
    seen_without: int = 0
    # For an aspect: the priority the swipes point to
    suggested_priority: int | None = None


class Learned(BaseModel):
    learned_from: int
    # Below MIN_SWIPES_TO_LEARN nothing is said yet
    needed: int
    insights: list[Insight]


def learned(conn: psycopg.Connection, request: DeckRequest) -> Learned:
    """What the swipes say about the person's taste that the form did not."""
    _check_features(conn, request.nice_to_have)
    space, _, history, start, belief = _taste(conn, request)
    result = Learned(learned_from=len(history), needed=MIN_SWIPES_TO_LEARN, insights=[])
    if len(history) < MIN_SWIPES_TO_LEARN:
        return result
    x = space.design([s.flat for s in history])
    kept = np.array([s.right for s in history])
    stated = request.priorities.model_dump()
    # An area or a street the person set is no news
    set_by_person = {p.column for p in request.places}
    found = []
    for i, column in enumerate(space.columns):
        if column in request.ignore or column in ("bias", "photos") or column in set_by_person:
            continue
        if column.startswith("street:"):
            continue
        kind, _, key = column.partition(":")
        weight, start_weight = float(belief.mean[i]), float(start.mean[i])
        sd = float(np.sqrt(belief.cov[i, i]))
        shift = weight - start_weight
        if abs(shift) < MIN_SHIFT:
            continue
        if kind == "aspect":
            implied = int(np.clip(round(weight / model.ASPECT_STRENGTH), 0, 3))
            if implied == stated[key] or abs(shift) / sd < 1:
                continue
            found.append(
                Insight(
                    column=column,
                    kind="aspect",
                    key=key,
                    direction="more" if implied > stated[key] else "less",
                    weight=round(weight, 3),
                    sd=round(sd, 3),
                    start=start_weight,
                    suggested_priority=implied,
                )
            )
            continue
        has = x[:, i] > 0
        if has.sum() < MIN_SEEN or abs(weight) / sd < MIN_SURE:
            continue
        # Already said: a liked nice-to-have is no news
        if kind == "feature" and weight > 0 and key in request.nice_to_have:
            continue
        found.append(
            Insight(
                column=column,
                kind=kind,  # type: ignore[arg-type]
                key=key,
                direction="likes" if weight > 0 else "dislikes",
                weight=round(weight, 3),
                sd=round(sd, 3),
                start=start_weight,
                kept_with=int(kept[has].sum()),
                seen_with=int(has.sum()),
                kept_without=int(kept[~has].sum()),
                seen_without=int((~has).sum()),
            )
        )
    found.sort(key=lambda insight: -abs(insight.weight - insight.start))
    result.insights = found[:MAX_INSIGHTS]
    return result


LeftReason = Literal["price", "location", "looks", "size", "other"]


class SwipeIn(BaseModel):
    """A swipe, with what the deck said about the card when it was shown."""

    listing_id: int
    decision: Literal["right", "left"]
    reason: LeftReason | None = None
    policy: str = Field(max_length=40)
    score: float | None = Field(None, allow_inf_nan=False)
    deck_rank: int | None = None
    pool_size: int | None = None
    propensity: float | None = Field(None, ge=0, le=1)
    near_miss: NearMiss | None = None
    preferences: DeckRequest


class SwipeEdit(BaseModel):
    """A change to a swipe already made: move it to the other side, give a reason, a note."""

    decision: Literal["right", "left"] | None = None
    reason: LeftReason | None = None
    note: str | None = Field(None, max_length=2000)


class ShortlistItem(BaseModel):
    swipe_id: int
    listing_id: int
    note: str | None
    swiped_at: datetime
    # "gone" once the ad has left the site, and since when
    status: str
    gone_at: datetime | None
    price: int | None
    rooms: float | None
    neighborhood: str | None
    walk_minutes: float | None
    deal: str | None
    image: str | None
    quality_flags: list[str]
    # Where the ad was found, and a link to it there
    source: str | None
    source_url: str | None


class AlreadySwiped(Exception):
    pass


class NoSuchListing(Exception):
    pass


def record_swipe(conn: psycopg.Connection, swipe: SwipeIn) -> int:
    """Store a swipe and return its id. Does not commit."""
    try:
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO swipes (listing_id, decision, reason, policy, score, deck_rank, "
                "pool_size, propensity, near_miss, preferences) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (
                    swipe.listing_id,
                    swipe.decision,
                    swipe.reason if swipe.decision == "left" else None,
                    swipe.policy,
                    swipe.score,
                    swipe.deck_rank,
                    swipe.pool_size,
                    swipe.propensity,
                    swipe.near_miss and Jsonb(swipe.near_miss.model_dump()),
                    Jsonb(swipe.preferences.model_dump(mode="json")),
                ),
            ).fetchone()
    except psycopg.errors.UniqueViolation as e:
        raise AlreadySwiped from e
    except psycopg.errors.ForeignKeyViolation as e:
        raise NoSuchListing from e
    assert row is not None
    return row["id"]


class LastSwipe(BaseModel):
    """The latest swipe, with how its card was chosen, so it can be undone after a reload."""

    id: int
    listing_id: int
    decision: Literal["right", "left"]
    policy: str
    score: float | None
    deck_rank: int | None
    pool_size: int | None
    propensity: float | None
    near_miss: NearMiss | None


def last_swipe(conn: psycopg.Connection) -> LastSwipe | None:
    row = conn.execute(
        "SELECT id, listing_id, decision, policy, score, deck_rank, pool_size, propensity, "
        "near_miss FROM swipes ORDER BY swiped_at DESC, id DESC LIMIT 1"
    ).fetchone()
    return LastSwipe(**row) if row else None


def undo_swipe(conn: psycopg.Connection, swipe_id: int) -> bool:
    """Forget a swipe, so its flat can come up again. False if there was no such swipe."""
    return conn.execute("DELETE FROM swipes WHERE id = %s", (swipe_id,)).rowcount == 1


def forget_swipes(conn: psycopg.Connection) -> int:
    """Start over: forget every swipe, and with them the shortlist and what was learned."""
    return conn.execute("DELETE FROM swipes").rowcount


def edit_swipe(conn: psycopg.Connection, swipe_id: int, edit: SwipeEdit) -> bool:
    """Change the fields given. A flat moved to the right loses its left reason."""
    changes = edit.model_dump(exclude_unset=True)
    if edit.decision == "right":
        changes["reason"] = None
    if not changes:
        return (
            conn.execute("SELECT 1 FROM swipes WHERE id = %s", (swipe_id,)).fetchone() is not None
        )
    columns = ", ".join(f"{name} = %s" for name in changes)
    return (
        conn.execute(
            f"UPDATE swipes SET {columns} WHERE id = %s", [*changes.values(), swipe_id]
        ).rowcount
        == 1
    )


SHORTLIST = """
    SELECT s.id AS swipe_id, s.listing_id, s.note, s.swiped_at,
           l.status, l.gone_at, l.price, l.rooms::float AS rooms, l.neighborhood,
           (SELECT min(w.walk_minutes)::float FROM listing_walks w
            WHERE w.listing_id = l.id) AS walk_minutes,
           (SELECT deal FROM price_estimates p WHERE p.listing_id = l.id) AS deal,
           l.image_urls ->> 0 AS image, l.quality_flags,
           src.source, src.url AS source_url
    FROM swipes s
    JOIN listings l ON l.id = s.listing_id
    -- The same source the listing panel links to: the first by name
    LEFT JOIN LATERAL (
        SELECT source, url FROM listing_sources
        WHERE listing_id = l.id ORDER BY source LIMIT 1
    ) src ON true
    WHERE s.decision = 'right'
    ORDER BY s.swiped_at DESC, s.id DESC
"""


def shortlist(conn: psycopg.Connection) -> list[ShortlistItem]:
    """The flats swiped right, newest first, including those that have left the site."""
    return [ShortlistItem(**row) for row in conn.execute(SHORTLIST)]
