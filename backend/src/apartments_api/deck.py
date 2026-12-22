"""The swipe deck: flats one at a time, best first, to swipe right (shortlist) or left.

Stage 1 orders the deck by a fixed score from the person's preferences; nothing is learnt
from the swipes yet, but every swipe is stored with how the card was chosen, so that a
learning order can later be judged against this one on the same swipes.

Two kinds of preference:
  - must-haves are the search form (search.py): a flat that fails one never appears, and a
    flat whose ad does not say comes after every flat known to pass;
  - priorities say how much each of five things matters, from 0 (not at all) to 3: a lower
    price, a shorter walk, a bigger flat, a price below the fair-price estimate, and the
    nice-to-have features.

Each priority becomes a goodness between 0 and 1, measured against the other flats in the
deck: the share of them this flat beats. Shekels, minutes and square metres then compare
without choosing units, and one flat far off the scale cannot swamp the rest. A value the ad
does not give counts as average (0.5), neither rewarded nor punished. The features' goodness
is the share of the nice-to-haves the ad states. The score is the mean of the goodnesses,
weighted by the priorities.

Nothing here names a feature: the nice-to-haves are checked against the vocabulary in the
database, as the search form's features are.
"""

from bisect import bisect_left, bisect_right
from datetime import datetime
from typing import Literal

import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from apartments_api.search import SearchError, SearchRequest, _unique, run_search

POLICY = "fixed-1"
# The cleaning step's flag for a price under 500 a room (pipeline/src/apartments/cleaning.py)
PER_ROOM_FLAG = "price_per_room_low"
# A priority's goodness must be at least this for it to be given as a reason for the card
REASON_AT_LEAST = 0.6
MAX_REASONS = 3

Aspect = Literal["price", "walk", "size", "deal", "features"]


class Priorities(BaseModel):
    """How much each aspect matters: 0 not at all, 3 a lot."""

    price: int = Field(2, ge=0, le=3, description="A lower rent")
    walk: int = Field(2, ge=0, le=3, description="A shorter walk to campus")
    size: int = Field(1, ge=0, le=3, description="More square metres")
    deal: int = Field(2, ge=0, le=3, description="Cheaper than the fair-price estimate")
    features: int = Field(1, ge=0, le=3, description="The nice-to-have features")


class DeckRequest(BaseModel):
    must: SearchRequest = Field(default_factory=SearchRequest)
    priorities: Priorities = Field(default_factory=Priorities)
    nice_to_have: list[str] = Field(default_factory=list, max_length=30)
    count: int = Field(10, ge=1, le=50)

    drop_repeats = field_validator("nice_to_have")(staticmethod(_unique))


class Reason(BaseModel):
    """One aspect the card does well on: why it is shown."""

    aspect: Aspect
    goodness: float
    # For the features aspect: the nice-to-haves the ad states
    features: list[str] = []


class Card(BaseModel):
    id: int
    status: Literal["match", "possible"]
    unknown: list[str]
    score: float
    rank: int
    reasons: list[Reason]


class Deck(BaseModel):
    policy: str
    # Flats that pass the must-haves and have not been swiped yet
    pool_size: int
    swiped: int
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


ASPECTS = """
    SELECT l.id, l.features, l.quality_flags, p.mid
    FROM listings l
    LEFT JOIN price_estimates p ON p.listing_id = l.id
    WHERE l.id = ANY(%s)
"""


def build_deck(conn: psycopg.Connection, request: DeckRequest) -> Deck:
    """The next cards: flats passing the must-haves, not yet swiped, best score first."""
    _check_features(conn, request.nice_to_have)
    # Every flat that passes: the form's own limit (at most 2,000, for the agent) does not
    # apply here, and model_copy does not re-check it
    every = request.must.model_copy(update={"limit": 1_000_000})
    found = run_search(conn, every).listings
    swiped = {row["listing_id"] for row in conn.execute("SELECT listing_id FROM swipes")}
    pool = [listing for listing in found if listing.id not in swiped]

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
    good: dict[Aspect, list[float]] = {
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
        score = (
            sum(weights[a] * good[a][i] for a in good) / total if total else 0.5  # type: ignore[index]
        )
        strengths = sorted(
            (a for a in good if weights[a] and good[a][i] >= REASON_AT_LEAST),  # type: ignore[index]
            key=lambda a: -weights[a] * (good[a][i] - 0.5),
        )[:MAX_REASONS]
        reasons = [
            Reason(
                aspect=a,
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
    return Deck(policy=POLICY, pool_size=len(pool), swiped=len(swiped), cards=cards)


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
    # "gone" once the ad has left the site
    status: str
    price: int | None
    rooms: float | None
    neighborhood: str | None
    walk_minutes: float | None
    deal: str | None
    image: str | None
    quality_flags: list[str]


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
                "pool_size, preferences) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (
                    swipe.listing_id,
                    swipe.decision,
                    swipe.reason if swipe.decision == "left" else None,
                    swipe.policy,
                    swipe.score,
                    swipe.deck_rank,
                    swipe.pool_size,
                    Jsonb(swipe.preferences.model_dump(mode="json")),
                ),
            ).fetchone()
    except psycopg.errors.UniqueViolation as e:
        raise AlreadySwiped from e
    except psycopg.errors.ForeignKeyViolation as e:
        raise NoSuchListing from e
    assert row is not None
    return row["id"]


def undo_swipe(conn: psycopg.Connection, swipe_id: int) -> bool:
    """Forget a swipe, so its flat can come up again. False if there was no such swipe."""
    return conn.execute("DELETE FROM swipes WHERE id = %s", (swipe_id,)).rowcount == 1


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
           l.status, l.price, l.rooms::float AS rooms, l.neighborhood,
           (SELECT min(w.walk_minutes)::float FROM listing_walks w
            WHERE w.listing_id = l.id) AS walk_minutes,
           (SELECT deal FROM price_estimates p WHERE p.listing_id = l.id) AS deal,
           l.image_urls ->> 0 AS image, l.quality_flags
    FROM swipes s
    JOIN listings l ON l.id = s.listing_id
    WHERE s.decision = 'right'
    ORDER BY s.swiped_at DESC, s.id DESC
"""


def shortlist(conn: psycopg.Connection) -> list[ShortlistItem]:
    """The flats swiped right, newest first, including those that have left the site."""
    return [ShortlistItem(**row) for row in conn.execute(SHORTLIST)]
