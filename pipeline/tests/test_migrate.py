"""The migration runner, tried on a throwaway database on the same server.

The whole schema is built from nothing, then the runner is run again and must do nothing.
"""

import uuid

import psycopg
import pytest

from apartments import migrate
from apartments.db import connect


@pytest.fixture
def scratch_database():
    try:
        admin = connect()
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    admin.autocommit = True
    name = f"migrate_test_{uuid.uuid4().hex[:8]}"
    admin.execute(f'CREATE DATABASE "{name}"')
    conn = connect(dbname=name)
    try:
        yield conn
    finally:
        conn.close()
        admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        admin.close()


def tables(conn) -> set[str]:
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
    )
    return {row[0] for row in rows}


def test_an_empty_database_is_built_and_a_second_run_does_nothing(scratch_database):
    conn = scratch_database
    new, edited = migrate.migrate(conn)

    files = [path.name for path in migrate.migration_files()]
    assert new == files
    assert edited == []
    assert {"listings", "agent_runs", "page_fetches", "schema_migrations"} <= tables(conn)
    # The features vocabulary seeded by a migration is there
    assert conn.execute("SELECT count(*) FROM features").fetchone()[0] > 10

    assert migrate.migrate(conn) == ([], [])


def test_a_failing_migration_leaves_nothing_behind(scratch_database, tmp_path):
    conn = scratch_database
    (tmp_path / "001_good.sql").write_text("BEGIN;\nCREATE TABLE good (id int);\nCOMMIT;\n")
    (tmp_path / "002_bad.sql").write_text(
        "BEGIN;\nCREATE TABLE half (id int);\nSELECT 1/0;\nCOMMIT;\n"
    )
    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate.migrate(conn, tmp_path)
    conn.rollback()
    assert "good" in tables(conn) and "half" not in tables(conn)
    assert migrate.applied(conn) == {"001_good.sql": migrate.checksum(tmp_path / "001_good.sql")}


def test_an_edited_migration_is_reported(scratch_database, tmp_path):
    conn = scratch_database
    path = tmp_path / "001_one.sql"
    path.write_text("BEGIN;\nCREATE TABLE one (id int);\nCOMMIT;\n")
    migrate.migrate(conn, tmp_path)
    path.write_text("BEGIN;\nCREATE TABLE one (id bigint);\nCOMMIT;\n")
    assert migrate.migrate(conn, tmp_path) == ([], ["001_one.sql"])


def test_a_baseline_records_without_running_and_only_once(scratch_database, tmp_path):
    conn = scratch_database
    (tmp_path / "001_one.sql").write_text("BEGIN;\nCREATE TABLE one (id int);\nCOMMIT;\n")
    assert migrate.baseline(conn, tmp_path) == ["001_one.sql"]
    assert "one" not in tables(conn)
    with pytest.raises(SystemExit):
        migrate.baseline(conn, tmp_path)
