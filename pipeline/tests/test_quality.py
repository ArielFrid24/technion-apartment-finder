"""The checks on each collection run: the numbers from its evidence, and what counts as odd."""

import random
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from apartments import quality
from apartments.collection import run_collection
from apartments.db import connect
from apartments.sources.demo import FORMAT
from apartments.synthetic import DemoSite, make_listing

SOURCE = "test_quality"
DAY_1 = datetime(2030, 1, 1, 8, tzinfo=UTC)


def test_too_few_runs_is_still_learning():
    assert quality.judge(100, [100, 101, 99], floor=5).status == "learning"


def test_a_number_in_the_usual_range_is_ok_and_far_outside_it_warns():
    history = [2000, 1990, 2010, 2005, 1995, 2000]
    assert quality.judge(2003, history, floor=60).status == "ok"
    assert quality.judge(900, history, floor=60).status == "warn"


def test_some_numbers_warn_only_one_way():
    history = [20, 22, 18, 21, 19, 20]
    # Fewer price changes than usual is no problem; many more is worth a look
    assert quality.judge(2, history, floor=5, way="high").status == "ok"
    assert quality.judge(80, history, floor=5, way="high").status == "warn"
    # A faster run is fine; a much slower one is not
    assert quality.judge(60, history, floor=5, way="low").status == "ok"


def test_one_odd_run_does_not_widen_the_usual_range():
    low, high = quality.usual_range([100, 101, 99, 100, 102, 98, 5000], floor=5)
    assert high < 200


def test_the_floor_keeps_identical_runs_from_making_every_change_odd():
    low, high = quality.usual_range([50, 50, 50, 50, 50], floor=10)
    assert (low, high) == (40, 60)


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    connection.close()


def test_a_runs_numbers_come_from_its_evidence_and_a_collapse_is_caught(conn):
    rng = random.Random(5)
    site = DemoSite({})
    for n in range(40):
        site.listings[f"q{n}"] = make_listing(f"q{n}", rng, DAY_1.date())
    runs = []
    for day in range(6):
        if day == 3:
            site.listings["q_new"] = make_listing("q_new", rng, DAY_1.date())
        report = run_collection(
            conn, FORMAT, site, source=SOURCE, now=DAY_1 + timedelta(days=day), commit=False
        )
        runs.append(report.run_id)

    numbers = quality.run_numbers(conn, runs[3])
    assert numbers["listings_seen"] == 41 and numbers["new_listings"] == 1

    # The site now shows a quarter of its listings: the sweep surely missed pages
    for listing_id in list(site.listings)[10:]:
        del site.listings[listing_id]
    collapsed = run_collection(
        conn, FORMAT, site, source=SOURCE, now=DAY_1 + timedelta(days=6), commit=False
    )
    findings = {f.metric: f for f in quality.check_run(conn, collapsed.run_id, SOURCE)}
    assert findings["listings_seen"].status == "warn"
    assert "WARNING" in quality.report(collapsed.run_id, list(findings.values()))
