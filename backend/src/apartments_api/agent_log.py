"""The agent's log, its daily budget, its rate limits, and how long conversations are kept.

Every request to the agent becomes one row of agent_runs (db/migrations/015_agent_runs.sql),
including the ones that were turned away. Those rows are the source of truth for:
  - the daily budget: the cost of today's requests, from the API's own token counts;
  - the per-user limits: requests in the last minute and the last day;
  - what is kept: numbers indefinitely, text for 30 days, or a year for a 10% sample of users.
The limit per connection is kept in memory instead, so IP addresses are never stored.

The log is written as the backend's own database user. The agent's read-only user cannot
read it.
"""

import hashlib
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from apartments_api.agent import AgentAnswer

DAILY_BUDGET_USD = float(os.environ.get("AGENT_DAILY_BUDGET_USD", "1.00"))
USER_PER_MINUTE = 5
USER_PER_DAY = 60
CONNECTION_PER_MINUTE = 20
TEXT_KEPT_DAYS = 30
SAMPLE_PERCENT = 10
SAMPLE_KEPT_DAYS = 365
# The budget's day, and the per-user day, follow the clock in Israel
LOCAL_TIME = "Asia/Jerusalem"

RATE_LIMITED = "Too many questions at once. Please wait a minute and try again."
OVER_BUDGET = "The assistant has answered all it can for today. Please try again tomorrow."


def kept_long(user_id: UUID) -> bool:
    """Whether a user is in the sample kept for a year. Always the same answer for one user,
    so every conversation of a sampled user is kept, which lets users be compared later."""
    digest = hashlib.sha256(str(user_id).encode()).hexdigest()
    return int(digest, 16) % 100 < SAMPLE_PERCENT


class ConnectionLimiter:
    """Requests per connection in the last minute, in memory only."""

    def __init__(self, per_minute: int = CONNECTION_PER_MINUTE):
        self.per_minute = per_minute
        self.seen: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, client: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self.lock:
            times = self.seen[client]
            while times and times[0] <= now - 60:
                times.popleft()
            if len(times) >= self.per_minute:
                return False
            times.append(now)
            return True


def refusal_reason(conn: psycopg.Connection, user_id: UUID) -> str | None:
    """Why this request may not reach the model ("rate_limited", "over_budget"), or None.

    Only requests that reached the model count: being turned away does not extend the wait.
    """
    row = conn.execute(
        """
        SELECT
            count(*) FILTER (WHERE user_id = %(user)s
                             AND started_at > now() - interval '1 minute') AS last_minute,
            count(*) FILTER (WHERE user_id = %(user)s
                             AND started_at >= %(day_start)s) AS today_by_user,
            coalesce(sum(cost_usd) FILTER (WHERE started_at >= %(day_start)s), 0) AS spent
        FROM agent_runs
        WHERE status IN ('answered', 'error') AND started_at >= %(day_start)s - interval '1 minute'
        """,
        {"user": user_id, "day_start": _local_day_start(conn)},
    ).fetchone()
    if row["last_minute"] >= USER_PER_MINUTE or row["today_by_user"] >= USER_PER_DAY:
        return "rate_limited"
    # The database adds exact decimals; compare as the same kind of number as the setting
    if float(row["spent"]) >= DAILY_BUDGET_USD:
        return "over_budget"
    return None


def _local_day_start(conn: psycopg.Connection) -> datetime:
    return conn.execute(
        "SELECT date_trunc('day', now() AT TIME ZONE %(zone)s) AT TIME ZONE %(zone)s AS start",
        {"zone": LOCAL_TIME},
    ).fetchone()["start"]


def record(
    conn: psycopg.Connection,
    *,
    user_id: UUID,
    conversation_id: UUID,
    status: str,
    user_text: str,
    started: float,
    answer: AgentAnswer | None = None,
    error: str | None = None,
) -> None:
    """Write one row. Does not commit."""
    values: dict[str, Any] = {
        "user_id": user_id,
        "conversation_id": conversation_id,
        "kept_long": kept_long(user_id),
        "status": status,
        "duration_ms": round((time.monotonic() - started) * 1000),
        "user_text": user_text,
        "error": error,
    }
    if answer is not None:
        values |= {
            "model": answer.model,
            "model_calls": answer.usage.model_calls,
            "input_tokens": answer.usage.input_tokens,
            "output_tokens": answer.usage.output_tokens,
            "cache_read_tokens": answer.usage.cache_read_tokens,
            "cache_write_tokens": answer.usage.cache_write_tokens,
            "cost_usd": answer.usage.cost_usd,
            "tool_calls": answer.tool_calls,
            "listing_ids": answer.listing_ids,
            "dropped_ids": answer.dropped_ids,
            "unchecked_numbers": answer.unchecked_numbers,
            "search_forms": Jsonb(answer.search_forms),
            "stopped": answer.stopped,
            "answer_text": answer.text,
        }
    columns = ", ".join(values)
    placeholders = ", ".join(f"%({name})s" for name in values)
    conn.execute(f"INSERT INTO agent_runs ({columns}) VALUES ({placeholders})", values)


def forget_old_text(conn: psycopg.Connection, now: datetime | None = None) -> int:
    """Erase conversation text whose time is up; the numbers stay. Returns rows changed."""
    return conn.execute(
        """
        UPDATE agent_runs SET user_text = NULL, answer_text = NULL
        WHERE (user_text IS NOT NULL OR answer_text IS NOT NULL)
          AND started_at < coalesce(%(now)s, now())
                           - CASE WHEN kept_long THEN %(long)s ELSE %(short)s END
        """,
        {
            "now": now,
            "long": timedelta(days=SAMPLE_KEPT_DAYS),
            "short": timedelta(days=TEXT_KEPT_DAYS),
        },
    ).rowcount
