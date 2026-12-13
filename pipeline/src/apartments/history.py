"""Work out every listing's status and history from the raw evidence of the collection runs.

Status (active or gone), the gone date and listing_history are not remembered from run to
run: they are replayed from the start each time, from three kinds of raw evidence:
  - sightings: the listing was in a run's search results, at this price;
  - page fetches: its own page loaded, or answered "not found";
  - whether each run's sweep of the search pages completed.

Replaying keeps the clean layer rebuildable from the raw layer, and a fix to a rule
corrects the past as well as the future.

The rules, applied run by run in the order the runs started:
  - Seen in a run's search results: active. A listing that went because it was missing
    comes back. One whose page said "not found" stays gone until its page loads again
    (the collector loads it again), since search results can lag behind a removed ad.
  - Its page loaded: active.
  - Its page answered "not found": gone, at once and from this run.
  - Missing on MISSED_DAYS_TO_GONE separate days with no sighting between: gone, from the
    first miss. Several sweeps on one day (Israel time) count once, since a listing the site
    leaves out of one sweep is often left out of the next one minutes later. A sweep that did
    not complete says nothing about the listings it did not reach.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

import psycopg

from apartments.cleaning import ISRAEL

# Each completed sweep misses 1 to 2.5% of the listings that are really there, often the same
# ones twice. Replayed on 70 completed sweeps over 62 days (2026-12-13), the share of "gone"
# calls that came back: two days 11.6%, three 7.6%, four 6.2%, five 5.4%. Ariel chose four.
MISSED_DAYS_TO_GONE = 4


@dataclass(frozen=True)
class Run:
    """The evidence one collection run gathered."""

    id: int
    started_at: datetime
    sweep_completed: bool
    prices: dict[str, int | None]  # sighted listings and their advertised price
    loaded: frozenset[str] = frozenset()
    not_found: frozenset[str] = frozenset()


@dataclass
class State:
    status: str = "active"
    gone_at: datetime | None = None
    gone_because: str | None = None  # "missing" or "not_found"
    missed_days: int = 0
    first_miss: datetime | None = None
    last_missed_day: date | None = None
    price: int | None = None


@dataclass(frozen=True)
class Change:
    """One row of listing_history."""

    external_id: str
    run_id: int
    changed_at: datetime
    field: str  # "status" or "price"
    old_value: str | None
    new_value: str | None


@dataclass
class Replay:
    states: dict[str, State] = field(default_factory=dict)
    changes: list[Change] = field(default_factory=list)

    def _set(self, token: str, run: Run, status: str, gone_at=None, because=None) -> None:
        state = self.states[token]
        if state.status != status:
            self.changes.append(
                Change(token, run.id, run.started_at, "status", state.status, status)
            )
        state.status, state.gone_at, state.gone_because = status, gone_at, because

    def apply(self, run: Run) -> None:
        for token, price in run.prices.items():
            state = self.states.get(token)
            if state is None:
                self.states[token] = State(price=price)
                continue
            if price != state.price:
                self.changes.append(
                    Change(token, run.id, run.started_at, "price", _text(state.price), _text(price))
                )
                state.price = price
            state.missed_days, state.first_miss, state.last_missed_day = 0, None, None
            if state.status == "gone" and state.gone_because == "missing":
                self._set(token, run, "active")

        for token in run.loaded:
            if token in self.states:
                self._set(token, run, "active")

        for token in run.not_found:
            if token in self.states:
                self._set(token, run, "gone", run.started_at, "not_found")

        if run.sweep_completed:
            day = run.started_at.astimezone(ISRAEL).date()
            for token, state in self.states.items():
                if token in run.prices or state.status != "active":
                    continue
                if state.last_missed_day == day:
                    continue
                state.missed_days += 1
                state.last_missed_day = day
                state.first_miss = state.first_miss or run.started_at
                if state.missed_days >= MISSED_DAYS_TO_GONE:
                    self._set(token, run, "gone", state.first_miss, "missing")


def _text(price: int | None) -> str | None:
    return None if price is None else str(price)


def replay(runs: Iterable[Run]) -> Replay:
    result = Replay()
    for run in runs:
        result.apply(run)
    return result


def load_runs(conn: psycopg.Connection, source: str) -> list[Run]:
    """Every run of this source with its evidence, in the order the runs started."""
    runs = conn.execute(
        "SELECT id, started_at, sweep_completed FROM collection_runs "
        "WHERE source = %s ORDER BY started_at, id",
        (source,),
    ).fetchall()
    prices: dict[int, dict[str, int | None]] = {run_id: {} for run_id, _, _ in runs}
    for run_id, token, price in conn.execute(
        "SELECT run_id, external_id, price FROM sightings WHERE source = %s", (source,)
    ):
        prices[run_id][token] = price
    fetched: dict[tuple[int, str], set[str]] = {}
    for run_id, token, outcome in conn.execute(
        "SELECT run_id, external_id, outcome FROM page_fetches WHERE source = %s", (source,)
    ):
        fetched.setdefault((run_id, outcome), set()).add(token)
    return [
        Run(
            id=run_id,
            started_at=started_at,
            sweep_completed=sweep_completed,
            prices=prices[run_id],
            loaded=frozenset(fetched.get((run_id, "loaded"), ())),
            not_found=frozenset(fetched.get((run_id, "not_found"), ())),
        )
        for run_id, started_at, sweep_completed in runs
    ]


def update_history(conn: psycopg.Connection, source: str) -> Replay:
    """Replay the evidence and write status, gone date and history to the listings.

    Idempotent: running it twice changes nothing the second time. Does not commit.
    """
    result = replay(load_runs(conn, source))
    listing_ids = dict(
        conn.execute(
            "SELECT external_id, listing_id FROM listing_sources WHERE source = %s", (source,)
        ).fetchall()
    )
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE listings SET status = %s, gone_at = %s "
            "WHERE id = %s AND (status, gone_at) IS DISTINCT FROM (%s, %s)",
            [
                (state.status, state.gone_at, listing_ids[token], state.status, state.gone_at)
                for token, state in result.states.items()
                if token in listing_ids
            ],
        )
        cur.execute(
            "DELETE FROM listing_history WHERE listing_id = ANY(%s)", (list(listing_ids.values()),)
        )
        cur.executemany(
            "INSERT INTO listing_history "
            "(listing_id, changed_at, field, old_value, new_value, run_id) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (
                    listing_ids[c.external_id],
                    c.changed_at,
                    c.field,
                    c.old_value,
                    c.new_value,
                    c.run_id,
                )
                for c in result.changes
                if c.external_id in listing_ids
            ],
        )
    return result
