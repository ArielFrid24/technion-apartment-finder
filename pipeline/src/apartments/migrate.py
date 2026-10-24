"""Bring the database schema up to date: apply the numbered SQL files in db/migrations/.

The table schema_migrations records which files have run, so running this again applies only
new ones. Each file runs in one transaction together with its record, so a migration is
either fully applied and recorded, or not applied at all. A file that was applied and then
edited is reported, since the database no longer matches it.

After the files, the agent's read-only user gets its password from .env, if one is set.

Usage (from pipeline/, with the database running):
  uv run python -m apartments.migrate              apply what is new
  uv run python -m apartments.migrate --baseline   record every file as applied without running
                                                   them: once, for a database set up by hand
"""

import hashlib
import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from apartments.db import connect

ROOT = Path(__file__).parents[3]
MIGRATIONS = ROOT / "db" / "migrations"
# The extensions the schema needs. Docker runs this on a database's first start; running it
# here too means any empty database can be brought up to date.
EXTENSIONS = ROOT / "db" / "init" / "20-extensions.sql"

TRACKING = """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        name       text        PRIMARY KEY,
        checksum   text        NOT NULL,
        applied_at timestamptz NOT NULL DEFAULT now()
    )
"""


def migration_files(folder: Path = MIGRATIONS) -> list[Path]:
    return sorted(folder.glob("[0-9][0-9][0-9]_*.sql"))


def checksum(path: Path) -> str:
    # Line endings are ignored, so the same file checked out on Windows or Linux matches
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def body(path: Path) -> str:
    """The file without its own BEGIN and COMMIT, so it runs inside the runner's transaction."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if line.strip() not in ("BEGIN;", "COMMIT;"))


def applied(conn: psycopg.Connection) -> dict[str, str]:
    conn.execute(TRACKING)
    return dict(conn.execute("SELECT name, checksum FROM schema_migrations").fetchall())


def migrate(conn: psycopg.Connection, folder: Path = MIGRATIONS) -> tuple[list[str], list[str]]:
    """Apply the files not yet applied. Returns (applied now, applied earlier but edited since)."""
    conn.execute(EXTENSIONS.read_text(encoding="utf-8"))
    done = applied(conn)
    conn.commit()
    edited = [
        f.name for f in migration_files(folder) if f.name in done and done[f.name] != checksum(f)
    ]
    new = []
    for path in migration_files(folder):
        if path.name in done:
            continue
        with conn.transaction():
            conn.execute(body(path))
            conn.execute(
                "INSERT INTO schema_migrations (name, checksum) VALUES (%s, %s)",
                (path.name, checksum(path)),
            )
        new.append(path.name)
    set_agent_password(conn)
    return new, edited


def baseline(conn: psycopg.Connection, folder: Path = MIGRATIONS) -> list[str]:
    """Record every file as applied, without running it. Refused if anything is recorded."""
    if applied(conn):
        raise SystemExit("schema_migrations is not empty: a baseline is only for the first time")
    names = []
    for path in migration_files(folder):
        conn.execute(
            "INSERT INTO schema_migrations (name, checksum) VALUES (%s, %s)",
            (path.name, checksum(path)),
        )
        names.append(path.name)
    conn.commit()
    return names


def set_agent_password(conn: psycopg.Connection) -> bool:
    """Give the agent's database user the password in .env. False if either is missing."""
    password = os.environ.get("POSTGRES_AGENT_PASSWORD")
    role = os.environ.get("POSTGRES_AGENT_USER", "apartments_agent")
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    if not password or not exists:
        return False
    conn.execute(
        sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
    )
    conn.commit()
    return True


def main() -> None:
    with connect() as conn:
        if "--baseline" in sys.argv:
            names = baseline(conn)
            print(f"recorded {len(names)} migrations as applied: {names[0]} to {names[-1]}")
            return
        new, edited = migrate(conn)
    print(f"applied {len(new)} new migrations" + (f": {', '.join(new)}" if new else ""))
    for name in edited:
        print(f"WARNING: {name} was edited after it was applied; the database may not match it")


if __name__ == "__main__":
    main()
