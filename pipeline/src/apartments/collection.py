"""One update run of a listing source: see what is listed now and bring the database up to date.

The steps of a run:
  1. Sweep the source's index pages: the cheap list of everything listed now.
  2. Record a sighting for every listing, and a new raw version of any whose entry changed.
  3. Load the own page of each listing that needs it: new, its price differs from the
     price on its stored page, or its page last answered "not found" or broke. Every
     load and its outcome is recorded.
  4. Rebuild the listings table from the raw data.
  5. Replay the evidence of every run to set each listing's status and history (history.py).

What is still to do is worked out from the stored data, not remembered from the run before,
so a run that stops halfway leaves nothing behind: the next run picks up the rest.

The engine knows nothing about any one site: the source's format says where its pages are
and how to read them, and a fetcher gets the pages, so tests and the demo hand it made-up ones.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import psycopg

from apartments.build import BuildReport, build
from apartments.history import update_history
from apartments.raw import latest_hashes, store_versions
from apartments.sources import Fetcher, SourceFormat, StoppedBySource, UnknownPageShape

# Listing pages in a row that come back in a shape the parser does not know before the run
# stops: one is a broken ad, several mean the site changed its pages
BROKEN_PAGES_TO_STOP = 3


@dataclass
class RunReport:
    run_id: int
    status: str = "running"
    error: str | None = None
    sweep_completed: bool = False
    pages_loaded: int = 0
    listings_seen: int = 0
    new_listings: int = 0
    changed_entries: int = 0
    price_changes: int = 0
    listing_pages_loaded: int = 0
    not_found: int = 0
    page_errors: int = 0
    marked_gone: int = 0
    back_again: int = 0
    build: BuildReport = field(default_factory=BuildReport)

    def print(self) -> None:
        print(f"run {self.run_id}: {self.status}" + (f" ({self.error})" if self.error else ""))
        print(f"  sweep completed:       {'yes' if self.sweep_completed else 'no'}")
        print(f"  pages loaded:          {self.pages_loaded}")
        print(f"  listings on the site:  {self.listings_seen}")
        print(f"  new listings:          {self.new_listings}")
        print(f"  changed entries:       {self.changed_entries}")
        print(f"  price changes:         {self.price_changes}")
        print(
            f"  listing pages loaded:  {self.listing_pages_loaded} "
            f"({self.not_found} not found, {self.page_errors} broken)"
        )
        print(f"  marked gone:           {self.marked_gone}")
        print(f"  back after being gone: {self.back_again}")
        self.build.print()


def sweep(
    fmt: SourceFormat, fetcher: Fetcher, progress: Callable[[str], None] = lambda message: None
) -> tuple[dict[str, tuple[dict[str, Any], str]], int]:
    """Read every index page. Returns ({id: (entry, page url)}, pages loaded).

    A listing can repeat across pages, so only its first copy is kept.
    """
    ads: dict[str, tuple[dict[str, Any], str]] = {}
    loaded = 0
    for name, area in fmt.areas.items():
        page, last_page, previous = 1, 1, None
        while page <= last_page:
            document = fetcher.index_page(area, page)
            loaded += 1
            entries = fmt.index_entries(document)
            ids = [fmt.entry_id(entry) for entry in entries]
            if page == 1:
                last_page = fmt.total_pages(document)
            progress(f"index pages, {name}: {page} of {last_page}")
            if ids and ids == previous:
                raise UnknownPageShape(f"page {page} of {name} repeats the page before it")
            previous = ids
            for entry in entries:
                ads.setdefault(fmt.entry_id(entry), (entry, fmt.index_url(area, page)))
            page += 1
    return ads, loaded


def run_collection(
    conn: psycopg.Connection,
    fmt: SourceFormat,
    fetcher: Fetcher,
    *,
    source: str | None = None,
    now: datetime | None = None,
    commit: bool = True,
    progress: Callable[[str], None] = lambda message: None,
) -> RunReport:
    """Do one update run of a source.

    source (the name stored in the database; the format's own name by default), now and
    commit exist so the tests can run in isolation.
    """
    source = source or fmt.name
    started_at = now or datetime.now(UTC)

    def checkpoint() -> None:
        # Save progress as we go, so a crash late in a run does not lose what was fetched
        if commit:
            conn.commit()

    # A run that crashed or was killed never recorded how it ended
    conn.execute(
        "UPDATE collection_runs SET status = 'failed', error = 'never finished' "
        "WHERE source = %s AND status = 'running'",
        (source,),
    )
    run_id = conn.execute(
        "INSERT INTO collection_runs (source, started_at) VALUES (%s, %s) RETURNING id",
        (source, started_at),
    ).fetchone()[0]
    report = RunReport(run_id)
    checkpoint()

    def record_fetch(token: str, outcome: str, error: str | None = None) -> None:
        conn.execute(
            "INSERT INTO page_fetches (run_id, source, external_id, fetched_at, outcome, error) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (run_id, source, token, started_at if now else datetime.now(UTC), outcome, error),
        )

    interrupted: BaseException | None = None
    try:
        ads, report.pages_loaded = sweep(fmt, fetcher, progress)
        report.listings_seen = len(ads)
        report.sweep_completed = True

        last_price = dict(
            conn.execute(
                """
                SELECT DISTINCT ON (s.external_id) s.external_id, s.price
                FROM sightings s
                JOIN collection_runs r ON r.id = s.run_id
                WHERE s.source = %s
                ORDER BY s.external_id, r.started_at DESC
                """,
                (source,),
            ).fetchall()
        )
        # The price on each listing's newest stored page
        page_price = dict(
            conn.execute(
                """
                SELECT DISTINCT ON (external_id) external_id, payload -> %s
                FROM raw_posts
                WHERE source = %s AND kind = 'listing_page'
                ORDER BY external_id, first_fetched_at DESC, id DESC
                """,
                (fmt.detail_price_field, source),
            ).fetchall()
        )
        # Pages whose last load answered "not found" or broke are asked for again
        failed_last = {
            row[0]
            for row in conn.execute(
                """
                SELECT external_id FROM (
                    SELECT DISTINCT ON (external_id) external_id, outcome
                    FROM page_fetches
                    WHERE source = %s
                    ORDER BY external_id, fetched_at DESC
                ) latest
                WHERE outcome <> 'loaded'
                """,
                (source,),
            )
        }

        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO sightings (run_id, source, external_id, price) "
                "VALUES (%s, %s, %s, %s)",
                [(run_id, source, i, fmt.entry_price(entry)) for i, (entry, _) in ads.items()],
            )
        report.changed_entries = store_versions(
            conn,
            source,
            "search_row",
            [(token, url, entry, started_at) for token, (entry, url) in ads.items()],
            run_id,
            fmt.ignored_in_hash,
        )
        report.new_listings = sum(token not in last_price for token in ads)
        report.price_changes = sum(
            token in last_price and fmt.entry_price(entry) != last_price[token]
            for token, (entry, _) in ads.items()
        )
        checkpoint()

        # Compared with the stored page, not with the run before: a price change whose page
        # load was cut short by a stopped run is still loaded next time
        to_load = [
            token
            for token, (entry, _) in ads.items()
            if token not in page_price
            or page_price[token] != fmt.entry_price(entry)
            or token in failed_last
        ]
        known = latest_hashes(conn, source, "listing_page")
        broken_in_a_row = 0
        for number, token in enumerate(to_load, 1):
            progress(f"listing pages: {number} of {len(to_load)}")
            try:
                document = fetcher.detail_page(token)
            except UnknownPageShape as e:
                # One odd page should not cost the run; several in a row mean the site changed
                record_fetch(token, "error", f"{e}"[:500])
                report.page_errors += 1
                broken_in_a_row += 1
                if broken_in_a_row >= BROKEN_PAGES_TO_STOP:
                    raise
                continue
            broken_in_a_row = 0
            report.pages_loaded += 1
            report.listing_pages_loaded += 1
            if document is None:
                record_fetch(token, "not_found")
                report.not_found += 1
                continue
            record_fetch(token, "loaded")
            fetched_at = started_at if now else datetime.now(UTC)
            entry = (token, fmt.detail_url(token), fmt.detail_data(document), fetched_at)
            store_versions(
                conn, source, "listing_page", [entry], run_id, fmt.ignored_in_hash, known=known
            )
            if report.listing_pages_loaded % 25 == 0:
                checkpoint()
        report.status = "completed"
    except StoppedBySource as e:
        report.status = "stopped_early"
        report.error = str(e) or "the source stopped serving pages"
    except Exception as e:  # a broken run is recorded, and what was fetched is still used
        report.status = "failed"
        report.error = f"{type(e).__name__}: {e}"[:500]
    except KeyboardInterrupt as e:
        report.status = "failed"
        report.error = "stopped by hand"
        interrupted = e

    if conn.info.transaction_status == psycopg.pq.TransactionStatus.INERROR:
        # A database error spoils the open transaction. What was saved at the last
        # checkpoint stays, and the run can still record how it ended.
        conn.rollback()
    conn.execute(
        """
        UPDATE collection_runs
        SET status = %s, error = %s, finished_at = %s, sweep_completed = %s,
            pages_loaded = %s, listings_seen = %s, new_listings = %s
        WHERE id = %s
        """,
        (
            report.status,
            report.error,
            started_at if now else datetime.now(UTC),
            report.sweep_completed,
            report.pages_loaded,
            report.listings_seen,
            report.new_listings,
            run_id,
        ),
    )
    checkpoint()
    if interrupted is not None:
        raise interrupted

    report.build = build(conn, fmt, source)
    history = update_history(conn, source)
    statuses = [c for c in history.changes if c.run_id == run_id and c.field == "status"]
    report.back_again = sum(c.new_value == "active" for c in statuses)
    report.marked_gone = sum(c.new_value == "gone" for c in statuses)
    checkpoint()
    return report
