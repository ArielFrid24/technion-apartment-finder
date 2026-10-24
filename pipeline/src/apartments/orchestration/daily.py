"""Run the daily update once a day: started at every login, it does nothing if today's is done.

The run is recorded in Dagster's history in data/dagster (kept out of git), so the web UI shows
every run, its steps, their logs and the quality check.

Usage: uv run python -m apartments.orchestration.daily [--force]
"""

import argparse
import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from apartments.db import connect

# Days begin and end on the user's clock, not the database's (UTC)
TIME_ZONE = "Asia/Jerusalem"
DAGSTER_HOME = Path(__file__).resolve().parents[4] / "data" / "dagster"


def ran_today(conn: psycopg.Connection, today: date | None = None) -> bool:
    """Whether a collection run whose sweep finished started today, in Israel."""
    return conn.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM collection_runs
            WHERE sweep_completed
              AND (started_at AT TIME ZONE %s)::date = %s
        )
        """,
        (TIME_ZONE, today or datetime.now(ZoneInfo(TIME_ZONE)).date()),
    ).fetchone()[0]


def prepare_dagster_home() -> None:
    """Point Dagster at data/dagster, with its usage reports to Dagster's makers turned off."""
    DAGSTER_HOME.mkdir(parents=True, exist_ok=True)
    settings = DAGSTER_HOME / "dagster.yaml"
    if not settings.exists():
        settings.write_text("telemetry:\n  enabled: false\n")
    # Dagster reads where to keep its history from the environment
    os.environ.setdefault("DAGSTER_HOME", str(DAGSTER_HOME))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="run even if today's run is done")
    args = parser.parse_args()

    with connect() as conn:
        if not args.force and ran_today(conn):
            print("Today's update has already run. Use --force to run it again.")
            return

    prepare_dagster_home()
    from dagster import DagsterInstance

    from apartments.orchestration import defs

    result = defs.resolve_job_def("daily_update").execute_in_process(
        instance=DagsterInstance.get(), raise_on_error=False
    )
    print("The update finished." if result.success else "The update had a failed step.")
    sys.exit(0 if result.success else 1)


if __name__ == "__main__":
    main()
