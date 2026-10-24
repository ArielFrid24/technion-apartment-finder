"""The weekly review of the price model: the weeks, drift, the promotion rule and the registry."""

from datetime import date

import numpy as np
import pandas as pd
import psycopg
import pytest

from apartments.db import connect
from apartments.models import price_registry as registry
from apartments.models.price import add_features, load_listings
from apartments.models.price_estimates import fit_bundle
from apartments.orchestration.assets import model_check_result


def test_weeks_start_on_sunday():
    assert registry.week_start(date(2026, 10, 25)) == date(2026, 10, 25)  # a Sunday
    assert registry.week_start(date(2026, 10, 24)) == date(2026, 10, 18)  # Saturday
    assert registry.week_start(date(2026, 10, 19)) == date(2026, 10, 18)  # Monday


def test_drift_is_zero_for_the_same_data_and_large_for_a_shift():
    rng = np.random.default_rng(1)
    before = pd.Series(rng.normal(3000, 400, 2000))
    assert registry.psi(before, before) == 0
    assert registry.psi(before, pd.Series(rng.normal(3000, 400, 500))) < 0.1
    assert registry.psi(before, pd.Series(rng.normal(3800, 400, 500))) > 0.25


def test_drift_counts_categories_and_missing_values():
    before = pd.Series(["a"] * 50 + ["b"] * 50)
    assert registry.psi(before, pd.Series(["a"] * 50 + ["b"] * 50)) == 0
    assert registry.psi(before, pd.Series(["a"] * 10 + [None] * 90)) > 1


def scores(mae: float, coverage: float) -> registry.Scores:
    return registry.Scores(300, mae, 10, coverage, 1400, None)


def test_the_first_model_goes_live_if_its_ranges_hold():
    assert registry.decide(scores(500, 81), None)[0]
    assert not registry.decide(scores(500, 65), None)[0]


def test_a_candidate_must_be_better_and_keep_its_promise():
    live = scores(500, 80)
    assert registry.decide(scores(480, 79), live)[0]
    # Lower error, but ranges too narrow to trust
    assert not registry.decide(scores(400, 70), live)[0]
    # Ranges fine, but no better
    promote, reasons = registry.decide(scores(500, 80), live)
    assert not promote
    assert "not lower" in reasons[-1]


def test_the_model_check_warns_on_coverage_or_drift():
    assert model_check_result(None).passed
    fine = {"week": "2026-10-11", "champion_coverage_percent": 80.0, "psi_rooms": 0.05}
    assert model_check_result(fine).passed
    assert not model_check_result({**fine, "champion_coverage_percent": 60.0}).passed
    assert not model_check_result({**fine, "psi_rooms": 0.4}).passed
    # On the week the first model went live, its own scores are the live ones
    assert not model_check_result({"candidate_coverage_percent": 95.0}).passed


def made_up_flats(n: int, seed: int) -> pd.DataFrame:
    """Flats with the columns load_listings returns, priced by size and walk."""
    rng = np.random.default_rng(seed)
    size = rng.integers(40, 120, n)
    walk = rng.uniform(3, 40, n)
    return pd.DataFrame(
        {
            "id": np.arange(seed * 10_000, seed * 10_000 + n),
            "status": "active",
            "price": (1200 + 30 * size - 25 * walk) * rng.lognormal(0, 0.08, n),
            "rooms": np.round(size / 25),
            "size_sqm": size,
            "floor": rng.integers(0, 8, n),
            "building_floors": 8,
            "property_type": "apartment",
            "neighborhood": rng.choice(["a", "b", "c"], n),
            "city": "Haifa",
            "advertiser_type": "private",
            "location_precision": "exact",
            "street": [f"street {i % 150}" for i in range(n)],
            "house_number": "1",
            "lon": 35.0 + rng.uniform(0, 0.03, n),
            "lat": 32.77 + rng.uniform(0, 0.03, n),
            "walk_minutes": walk,
            "climb_m": rng.uniform(0, 40, n),
            "descent_m": rng.uniform(0, 40, n),
            "supermarkets_400m": rng.integers(0, 4, n),
            "bus_stops_300m": rng.integers(0, 6, n),
            "parks_400m": rng.integers(0, 3, n),
            "cafes_restaurants_400m": rng.integers(0, 6, n),
            "mentions_parking": rng.integers(0, 2, n),
        }
    )


def test_a_reviewed_candidate_is_registered_and_the_winner_is_loaded_back(tmp_path, monkeypatch):
    # A throwaway registry, so the real one in data/mlflow is untouched
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    monkeypatch.setenv("MLFLOW_ARTIFACTS", str(tmp_path / "artifacts"))
    training, week = made_up_flats(600, 1), made_up_flats(150, 2)
    prepared = add_features(training)
    bundle = fit_bundle(prepared)
    result = registry.Review(
        date(2026, 10, 11), "promoted", candidate=registry.score(bundle, week, set(prepared.groups))
    )
    assert 60 < result.candidate.coverage_percent <= 100
    assert registry.load_champion() is None

    registry._record(result, bundle, training, week)
    live, version = registry.load_champion()
    assert version == result.new_version == "1"
    # The bundle that comes back estimates exactly as the one that went in
    again = live.estimate(live.prepare(week), reasons=False)
    original = bundle.estimate(bundle.prepare(week), reasons=False)
    pd.testing.assert_frame_equal(again, original)
    assert registry.reviewed(date(2026, 10, 11))["decision"] == "promoted"
    assert registry.latest_review()["candidate_flats"] == 150


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    connection.close()


def test_a_flat_is_priced_as_it_was_before_a_later_change(conn):
    change = conn.execute(
        "SELECT h.listing_id, h.changed_at, h.old_value, l.price FROM listing_history h "
        "JOIN listings l ON l.id = h.listing_id "
        "WHERE h.field = 'price' AND NULLIF(h.old_value, '')::int > 0 "
        "AND NULLIF(h.new_value, '')::int = l.price "
        "AND h.old_value <> h.new_value AND l.rental_type = 'whole' "
        "AND NOT EXISTS (SELECT 1 FROM listing_history later WHERE later.listing_id = h.listing_id "
        "    AND later.field = 'price' AND later.changed_at > h.changed_at) "
        "LIMIT 1"
    ).fetchone()
    if change is None:
        pytest.skip("no price change in this database")
    listing, changed_at, old, now = change
    where = f"l.id = {listing}"
    assert load_listings(conn, where)["price"].tolist() == [now]
    assert load_listings(conn, where, as_of=changed_at)["price"].tolist() == [int(old)]
