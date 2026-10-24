"""Shared helpers for the raw layer, used by every source."""

import hashlib
import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

# A path into a payload, such as ("advertiser", "logo_link")
KeyPath = tuple[str, ...]


def _without(payload: Any, path: KeyPath) -> Any:
    """A copy of the payload with the value at this path left out. The original is not changed."""
    if not isinstance(payload, dict) or path[0] not in payload:
        return payload
    copy = dict(payload)
    if len(path) == 1:
        del copy[path[0]]
    else:
        copy[path[0]] = _without(copy[path[0]], path[1:])
    return copy


def content_hash(payload: Any, ignore: Iterable[KeyPath] = ()) -> str:
    """Fingerprint of a payload: the same content always gives the same value.

    The keys are sorted first, so two payloads that differ only in key order count as equal.
    Paths in ignore are left out of the fingerprint, for values a source changes on every
    load without the listing itself changing. The payload is still stored whole.
    """
    for path in ignore:
        payload = _without(payload, path)
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def latest_hashes(conn: psycopg.Connection, source: str, kind: str) -> dict[str, str]:
    """The fingerprint of the newest stored version of every entry of this source and kind."""
    rows = conn.execute(
        """
        SELECT DISTINCT ON (external_id) external_id, content_hash
        FROM raw_posts
        WHERE source = %s AND kind = %s
        ORDER BY external_id, first_fetched_at DESC, id DESC
        """,
        (source, kind),
    )
    return dict(rows.fetchall())


def store_versions(
    conn: psycopg.Connection,
    source: str,
    kind: str,
    entries: Iterable[tuple[str, str, Any, datetime]],
    run_id: int,
    ignore: Iterable[KeyPath] = (),
    known: dict[str, str] | None = None,
) -> int:
    """Store each entry whose content differs from its latest stored version.

    An entry is (external id, url, payload, when it was fetched). An unchanged entry costs
    nothing, and a change back to an earlier state is stored too. Returns how many were stored.
    known is the result of latest_hashes, passed in when storing one entry at a time so it
    is not read again for each; it is kept up to date here.
    """
    if known is None:
        known = latest_hashes(conn, source, kind)
    rows = []
    for external_id, url, payload, fetched_at in entries:
        fingerprint = content_hash(payload, ignore)
        if known.get(external_id) != fingerprint:
            known[external_id] = fingerprint
            rows.append(
                (source, kind, external_id, url, Jsonb(payload), fingerprint, fetched_at, run_id)
            )
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO raw_posts
                (source, kind, external_id, url, payload, content_hash, first_fetched_at, run_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            rows,
        )
    return len(rows)


def rehash(conn: psycopg.Connection, source: str, ignore: Iterable[KeyPath]) -> int:
    """Recompute the stored fingerprint of every entry of a source, after its ignore list
    changed. Without this the next run would see every entry as changed once. Returns how
    many fingerprints changed.
    """
    ignore = list(ignore)
    rows = conn.execute(
        "SELECT id, payload, content_hash FROM raw_posts WHERE source = %s", (source,)
    ).fetchall()
    changed = [
        (new, row_id)
        for row_id, payload, old in rows
        if (new := content_hash(payload, ignore)) != old
    ]
    with conn.cursor() as cur:
        cur.executemany("UPDATE raw_posts SET content_hash = %s WHERE id = %s", changed)
    return len(changed)
