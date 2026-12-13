"""The collection engine's logic, tested with a made-up site against the local database.

The site speaks the demo source's format. Each test runs under its own source name inside a
transaction that is rolled back, so the real data is never touched. Skipped when the database
is not running.
"""

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from apartments.collection import run_collection
from apartments.db import connect
from apartments.history import MISSED_DAYS_TO_GONE, update_history
from apartments.sources import StoppedBySource, UnknownPageShape
from apartments.sources.demo import FORMAT

SOURCE = "test_collection"
N = MISSED_DAYS_TO_GONE
DAY_1 = datetime(2030, 1, 1, 12, tzinfo=UTC)


def day(n: int) -> datetime:
    return DAY_1 + timedelta(days=n - 1)


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    connection.close()


class FakeSite:
    """A made-up site: a dict of {id: rent} that the test changes between runs."""

    def __init__(self, listings: dict[str, int]):
        self.listings = dict(listings)
        self.not_found: set[str] = set()
        self.broken: set[str] = set()
        self.stopped = False
        self.stopped_on_listing_pages = False
        self.listing_pages_asked: list[str] = []

    def index_page(self, area: str, page: int) -> dict:
        if self.stopped:
            raise StoppedBySource("the site stopped serving pages")
        # Everything is in Haifa; Nesher is empty
        rows = [{"id": i, "rent": p} for i, p in self.listings.items()] if area == "חיפה" else []
        return {"results": rows, "page_count": 1}

    def detail_page(self, listing_id: str) -> dict | None:
        self.listing_pages_asked.append(listing_id)
        if self.stopped_on_listing_pages:
            raise StoppedBySource("the site stopped serving pages")
        if listing_id in self.broken:
            raise UnknownPageShape("no listing data")
        if listing_id in self.not_found:
            return None
        data = {
            "id": listing_id,
            "rent": self.listings[listing_id],
            "kind": "apartment",
            "advertiser": "private",
            "rooms": 2,
            "city": "חיפה",
            "lat": 32.78,
            "lon": 35.02,
        }
        return {"listing": data}


def run(conn, site: FakeSite, n: int):
    return run_collection(conn, FORMAT, site, source=SOURCE, now=day(n), commit=False)


def runs(conn, site: FakeSite, first: int, times: int):
    """Runs on the days first, first + 1, ...; returns the last report."""
    for n in range(first, first + times):
        report = run(conn, site, n)
    return report


def listings(conn) -> dict[str, tuple]:
    rows = conn.execute(
        """
        SELECT ls.external_id, l.status, l.price, l.gone_at
        FROM listings l JOIN listing_sources ls ON ls.listing_id = l.id
        WHERE ls.source = %s
        """,
        (SOURCE,),
    )
    return {token: (status, price, gone_at) for token, status, price, gone_at in rows}


def count(conn, table: str, where: str = "TRUE") -> int:
    if table == "listing_history":
        query = (
            "SELECT count(*) FROM listing_history h "
            "JOIN listing_sources ls ON ls.listing_id = h.listing_id "
            f"WHERE ls.source = %s AND {where}"
        )
    else:
        query = f"SELECT count(*) FROM {table} WHERE source = %s AND {where}"
    return conn.execute(query, (SOURCE,)).fetchone()[0]


def test_a_first_run_stores_everything_it_sees(conn):
    site = FakeSite({"a": 3000, "b": 4000, "c": 5000})
    report = run(conn, site, 1)

    assert report.status == "completed"
    assert (report.listings_seen, report.new_listings) == (3, 3)
    assert report.pages_loaded == 2 + 3  # one index page per city, then three listing pages
    assert count(conn, "sightings") == 3
    assert count(conn, "raw_posts", "kind = 'search_row'") == 3
    assert count(conn, "raw_posts", "kind = 'listing_page'") == 3
    assert listings(conn) == {
        "a": ("active", 3000, None),
        "b": ("active", 4000, None),
        "c": ("active", 5000, None),
    }


def test_an_unchanged_site_costs_only_the_index_pages(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    run(conn, site, 1)
    site.listing_pages_asked.clear()
    report = run(conn, site, 2)

    assert report.pages_loaded == 2
    assert site.listing_pages_asked == []
    assert (report.new_listings, report.changed_entries) == (0, 0)
    assert count(conn, "raw_posts") == 4  # nothing new stored
    assert count(conn, "sightings") == 4  # but both were sighted again


def test_only_a_new_listing_gets_its_page_loaded(conn):
    site = FakeSite({"a": 3000})
    run(conn, site, 1)
    site.listing_pages_asked.clear()
    site.listings["b"] = 4000
    report = run(conn, site, 2)

    assert site.listing_pages_asked == ["b"]
    assert report.new_listings == 1
    assert set(listings(conn)) == {"a", "b"}


def test_a_price_change_is_stored_and_written_to_the_history(conn):
    site = FakeSite({"a": 3000})
    run(conn, site, 1)
    site.listing_pages_asked.clear()
    site.listings["a"] = 3200
    report = run(conn, site, 2)

    assert report.price_changes == 1
    assert site.listing_pages_asked == ["a"]  # its page is loaded again
    assert listings(conn)["a"] == ("active", 3200, None)
    assert count(conn, "raw_posts", "kind = 'search_row'") == 2
    history = conn.execute(
        "SELECT h.old_value, h.new_value, h.changed_at FROM listing_history h "
        "JOIN listing_sources ls ON ls.listing_id = h.listing_id "
        "WHERE ls.source = %s AND h.field = 'price'",
        (SOURCE,),
    ).fetchall()
    assert history == [("3000", "3200", day(2))]


def test_a_price_that_goes_back_is_stored_as_a_third_version(conn):
    site = FakeSite({"a": 3000})
    run(conn, site, 1)
    site.listings["a"] = 3200
    run(conn, site, 2)
    site.listings["a"] = 3000
    run(conn, site, 3)

    assert count(conn, "raw_posts", "kind = 'search_row'") == 3
    assert listings(conn)["a"] == ("active", 3000, None)
    assert count(conn, "listing_history", "h.field = 'price'") == 2


def test_one_miss_fewer_than_the_rule_is_not_yet_gone(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    run(conn, site, 1)
    del site.listings["b"]
    report = runs(conn, site, 2, N - 1)

    assert report.marked_gone == 0
    assert listings(conn)["b"] == ("active", 4000, None)


def test_missing_from_enough_sweeps_in_a_row_is_gone_from_the_first_of_them(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    run(conn, site, 1)
    del site.listings["b"]
    report = runs(conn, site, 2, N)

    assert report.marked_gone == 1
    assert listings(conn)["b"] == ("gone", 4000, day(2))
    assert listings(conn)["a"] == ("active", 3000, None)
    assert count(conn, "listing_history", "h.field = 'status' AND h.new_value = 'gone'") == 1


def test_a_listing_that_comes_back_is_active_again(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    run(conn, site, 1)
    del site.listings["b"]
    runs(conn, site, 2, N)
    site.listings["b"] = 4000
    report = run(conn, site, N + 2)

    assert report.back_again == 1
    assert listings(conn)["b"] == ("active", 4000, None)
    assert count(conn, "listing_history", "h.field = 'status'") == 2


def test_a_new_listing_whose_page_is_not_found_does_not_become_a_listing(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    site.not_found.add("b")
    report = run(conn, site, 1)

    assert report.status == "completed"
    assert report.not_found == 1
    assert set(listings(conn)) == {"a"}


def test_a_known_listing_whose_page_is_not_found_is_gone_at_once(conn):
    site = FakeSite({"a": 3000})
    run(conn, site, 1)
    site.listings["a"] = 3100  # a price change makes the run load its page again
    site.not_found.add("a")
    report = run(conn, site, 2)

    assert report.marked_gone == 1
    status, _, gone_at = listings(conn)["a"]
    assert (status, gone_at) == ("gone", day(2))


def test_a_run_stopped_by_the_site_marks_nothing_gone(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    run(conn, site, 1)
    site.stopped = True
    stopped = [run(conn, site, n) for n in range(2, N + 3)]

    assert {r.status for r in stopped} == {"stopped_early"}
    assert all(r.marked_gone == 0 for r in stopped)
    assert {status for status, _, _ in listings(conn).values()} == {"active"}
    assert count(conn, "collection_runs", "status = 'stopped_early'") == N + 1


def test_a_stopped_run_does_not_count_towards_the_missing_sweeps(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    run(conn, site, 1)
    del site.listings["b"]
    runs(conn, site, 2, N - 1)  # b missing one time fewer than the rule
    site.stopped = True
    run(conn, site, N + 1)  # no evidence either way
    assert listings(conn)["b"][0] == "active"
    site.stopped = False
    run(conn, site, N + 2)  # b missing from enough completed sweeps
    assert listings(conn)["b"] == ("gone", 4000, day(2))


def test_a_broken_page_fails_the_run_without_raising(conn):
    site = FakeSite({"a": 3000})
    site.index_page = lambda area, page: {"items": []}
    report = run(conn, site, 1)

    assert report.status == "failed"
    assert "UnknownPageShape" in report.error


def test_a_not_found_listing_stays_gone_after_a_stopped_run(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    run(conn, site, 1)
    site.listings["a"] = 3100  # a price change makes the run load its page again
    site.not_found.add("a")
    run(conn, site, 2)
    site.stopped_on_listing_pages = True  # the sweep still sees "a" in the index
    run(conn, site, 3)

    assert listings(conn)["a"][:1] == ("gone",)
    assert listings(conn)["a"][2] == day(2)


def test_a_not_found_listing_is_asked_for_again_and_comes_back_if_it_loads(conn):
    site = FakeSite({"a": 3000})
    run(conn, site, 1)
    site.listings["a"] = 3100
    site.not_found.add("a")
    run(conn, site, 2)
    site.not_found.clear()
    site.listing_pages_asked.clear()
    report = run(conn, site, 3)

    assert site.listing_pages_asked == ["a"]
    assert report.back_again == 1
    assert listings(conn)["a"] == ("active", 3100, None)


def test_a_price_change_cut_short_by_a_stopped_run_is_loaded_next_time(conn):
    site = FakeSite({"a": 3000})
    run(conn, site, 1)
    site.listings["a"] = 3200
    site.stopped_on_listing_pages = True
    assert run(conn, site, 2).status == "stopped_early"
    site.stopped_on_listing_pages = False
    site.listing_pages_asked.clear()
    run(conn, site, 3)

    assert site.listing_pages_asked == ["a"]
    assert listings(conn)["a"] == ("active", 3200, None)


def test_one_broken_listing_page_does_not_fail_the_run(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    site.broken.add("a")
    report = run(conn, site, 1)

    assert (report.status, report.page_errors) == ("completed", 1)
    assert set(listings(conn)) == {"b"}
    assert count(conn, "page_fetches", "outcome = 'error'") == 1
    site.broken.clear()
    site.listing_pages_asked.clear()
    run(conn, site, 2)
    assert site.listing_pages_asked == ["a"]  # tried again


def test_many_broken_pages_stop_the_run_but_its_sweep_still_counts(conn):
    site = FakeSite({"a": 3000, "b": 3000, "c": 3000, "d": 4000})
    run(conn, site, 1)
    del site.listings["d"]
    runs(conn, site, 2, N - 1)  # d missing one time fewer than the rule
    site.listings.update({"x": 3000, "y": 3000, "z": 3000})
    site.broken.update({"x", "y", "z"})
    report = run(conn, site, N + 1)  # d missing again, in a sweep that completed

    assert report.status == "failed"
    assert "UnknownPageShape" in report.error
    assert report.marked_gone == 1
    assert listings(conn)["d"] == ("gone", 4000, day(2))


def test_a_database_error_is_recorded_without_raising(conn):
    site = FakeSite({"a": 3000})

    def broken_database(token):
        conn.execute("SELECT 1 / 0")

    site.detail_page = broken_database
    report = run(conn, site, 1)

    assert report.status == "failed"
    assert "DivisionByZero" in report.error


def test_a_run_that_never_finished_is_marked_failed(conn):
    stale = conn.execute(
        "INSERT INTO collection_runs (source, started_at) VALUES (%s, %s) RETURNING id",
        (SOURCE, day(1)),
    ).fetchone()[0]
    run(conn, FakeSite({"a": 1}), 2)

    status, error = conn.execute(
        "SELECT status, error FROM collection_runs WHERE id = %s", (stale,)
    ).fetchone()
    assert (status, error) == ("failed", "never finished")


def test_history_is_rebuilt_from_raw_and_rebuilding_changes_nothing(conn):
    site = FakeSite({"a": 3000, "b": 4000})
    run(conn, site, 1)
    site.listings["a"] = 3200
    del site.listings["b"]
    runs(conn, site, 2, N)
    query = (
        "SELECT ls.external_id, h.field, h.old_value, h.new_value, h.changed_at "
        "FROM listing_history h JOIN listing_sources ls ON ls.listing_id = h.listing_id "
        "WHERE ls.source = %s ORDER BY 1, 2, 5"
    )
    before = conn.execute(query, (SOURCE,)).fetchall(), listings(conn)
    conn.execute(
        "UPDATE listings SET status = 'active', gone_at = NULL WHERE id IN "
        "(SELECT listing_id FROM listing_sources WHERE source = %s)",
        (SOURCE,),
    )
    update_history(conn, SOURCE)
    update_history(conn, SOURCE)

    assert (conn.execute(query, (SOURCE,)).fetchall(), listings(conn)) == before
    assert len(before[0]) == 2  # a's price change and b going
