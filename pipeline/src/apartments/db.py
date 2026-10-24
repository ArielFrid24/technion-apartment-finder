"""Connecting to the Postgres database.

The settings come from the .env file at the top of the repository, the same file Docker
Compose reads.
"""

import os

import psycopg
from dotenv import find_dotenv, load_dotenv


def connect(dbname: str | None = None) -> psycopg.Connection:
    """Open a connection to the project database, or to another database on the same server."""
    # Searches the current folder and its parents, so it works from pipeline/ and from the repo root
    load_dotenv(find_dotenv(usecwd=True))
    return psycopg.connect(
        # 127.0.0.1 and not "localhost": Compose publishes the port on IPv4 only, and "localhost"
        # is tried over IPv6 first, which waits out the whole timeout before IPv4 is tried
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        connect_timeout=10,
        port=os.environ["POSTGRES_PORT"],
        dbname=dbname or os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )


def main() -> None:
    """Print what the database contains, as a quick check that the connection works."""
    with connect() as conn:
        version = conn.execute("SELECT version()").fetchone()[0]
        print(version.split(" on ")[0])
        tables = conn.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_type = 'BASE TABLE'
              AND table_name <> 'spatial_ref_sys'
            ORDER BY table_name
            """
        ).fetchall()
        for (name,) in tables:
            # Table names come from the database itself, not from user input
            count = conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            print(f"  {name}: {count} rows")


if __name__ == "__main__":
    main()
