"""The Dagster definitions: they load, the order is right, and the checks and the once-a-day rule work."""

from datetime import UTC, date, datetime

import dagster as dg
import psycopg
import pytest

from apartments.db import connect
from apartments.orchestration import daily_update, defs
from apartments.orchestration.assets import check_result
from apartments.orchestration.daily import ran_today
from apartments.quality import Finding


def test_the_definitions_load():
    dg.Definitions.validate_loadable(defs)


def test_the_daily_job_runs_each_step_after_what_it_needs():
    job = defs.resolve_job_def(daily_update.name)
    graph = defs.resolve_asset_graph()
    keys = {key.to_user_string() for key in job.asset_layer.executable_asset_keys}
    assert keys == {
        "collected_listings",
        "listing_walks",
        "listing_embeddings",
        "price_model",
        "price_estimates",
    }
    # The price model uses the walk to campus, so it waits for the walks; the estimates come
    # from the live model
    model_parents = graph.get(dg.AssetKey("price_model")).parent_keys
    assert dg.AssetKey("listing_walks") in model_parents
    assert dg.AssetKey("price_model") in graph.get(dg.AssetKey("price_estimates")).parent_keys
    # The walking areas change only with the gates, so they are not part of the daily run
    assert "walk_areas" not in keys


def test_a_usual_run_passes_and_an_unusual_one_warns_without_stopping_the_job():
    usual = [Finding("listings_seen", 2000, 1900, 2100, "ok")]
    assert check_result(usual).passed

    odd = usual + [Finding("new_listings", 900, 20, 120, "warn", "far more than usual")]
    result = check_result(odd)
    assert not result.passed
    assert result.severity == dg.AssetCheckSeverity.WARN
    assert result.metadata["warnings"].value == 1
    assert "far more than usual" in result.metadata["new_listings"].value


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    connection.close()


def test_a_run_counts_for_the_day_it_started_in_israel(conn):
    conn.execute("DELETE FROM collection_runs WHERE source = 'test-daily'")
    # 22:30 UTC on 1 March is already 2 March in Israel
    conn.execute(
        "INSERT INTO collection_runs (source, started_at, status, sweep_completed) "
        "VALUES ('test-daily', %s, 'completed', true)",
        (datetime(2001, 3, 1, 22, 30, tzinfo=UTC),),
    )
    assert ran_today(conn, date(2001, 3, 2))
    assert not ran_today(conn, date(2001, 3, 1))


def test_a_run_that_did_not_finish_its_sweep_does_not_count(conn):
    conn.execute(
        "INSERT INTO collection_runs (source, started_at, status, sweep_completed) "
        "VALUES ('test-daily', %s, 'stopped_early', false)",
        (datetime(2001, 4, 1, 9, 0, tzinfo=UTC),),
    )
    assert not ran_today(conn, date(2001, 4, 1))
