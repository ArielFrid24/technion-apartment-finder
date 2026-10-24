"""Database access for the API.

The settings come from the .env file at the top of the repository, the same file Docker
Compose reads.
"""

import os
from collections.abc import Iterator

import psycopg
from dotenv import find_dotenv, load_dotenv
from psycopg.rows import dict_row

load_dotenv(find_dotenv(usecwd=True))

# A query that runs longer than this is cancelled by the database itself. Without it, a
# heavy request keeps running after the caller has given up (seen: one ran for minutes).
STATEMENT_TIMEOUT_MS = 10_000


def _connect(user: str, password: str) -> psycopg.Connection:
    return psycopg.connect(
        # 127.0.0.1 and not "localhost": Compose publishes the port on IPv4 only, and "localhost"
        # is tried over IPv6 first, which waits out the whole timeout before IPv4 is tried
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=os.environ["POSTGRES_PORT"],
        dbname=os.environ["POSTGRES_DB"],
        user=user,
        password=password,
        connect_timeout=10,
        options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
        row_factory=dict_row,
    )


def get_conn() -> Iterator[psycopg.Connection]:
    """Open a connection for one request and close it afterwards. Rows come back as dicts."""
    conn = _connect(os.environ["POSTGRES_USER"], os.environ["POSTGRES_PASSWORD"])
    try:
        yield conn
    finally:
        conn.close()


def get_log_conn() -> Iterator[psycopg.Connection]:
    """A connection whose writes are saved when the request ends: for the agent's log."""
    conn = _connect(os.environ["POSTGRES_USER"], os.environ["POSTGRES_PASSWORD"])
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_agent_conn() -> Iterator[psycopg.Connection]:
    """A connection as the agent's read-only user (db/migrations/014_agent_role.sql).

    It can read only the tables the agent's tools need and can change nothing, so a bug in a
    tool or a manipulated agent still cannot alter data or see the raw layer.
    """
    conn = _connect(os.environ["POSTGRES_AGENT_USER"], os.environ["POSTGRES_AGENT_PASSWORD"])
    try:
        yield conn
    finally:
        conn.close()
