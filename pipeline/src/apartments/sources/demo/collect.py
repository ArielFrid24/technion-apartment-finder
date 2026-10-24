"""One demo update run: another day on the made-up market (see apartments.synthetic)."""

from collections.abc import Callable

import psycopg

from apartments.collection import RunReport


def collect(conn: psycopg.Connection, progress: Callable[[str], None] = print) -> RunReport:
    from apartments.synthetic import next_day

    return next_day(conn, progress)
