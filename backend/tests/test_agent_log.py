"""The agent's log, budget, rate limits and retention, and the endpoint that uses them.

The log is written inside a transaction that is rolled back, so the real log is untouched.
The model is the same stand-in as in test_agent.py: nothing here is paid for.
"""

from types import SimpleNamespace
from uuid import uuid4

import anthropic
import httpx2
import psycopg
import pytest
from fastapi.testclient import TestClient

from apartments_api import agent_log
from apartments_api.agent_log import (
    ConnectionLimiter,
    forget_old_text,
    kept_long,
    refusal_reason,
)
from apartments_api.db import get_agent_conn, get_conn, get_log_conn
from apartments_api.main import app, connection_limiter, get_agent_client
from apartments_api.semantic import get_embedder


@pytest.fixture
def log():
    opened = get_conn()
    try:
        connection = next(opened)
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    yield connection
    connection.rollback()
    opened.close()


def add_run(log, user=None, *, ago="0 seconds", status="answered", cost=0.0, kept=False):
    return log.execute(
        """
        INSERT INTO agent_runs (started_at, user_id, conversation_id, kept_long, status,
                                cost_usd, input_tokens, user_text, answer_text)
        VALUES (now() - %s::interval, %s, %s, %s, %s, %s, 100, 'question', 'answer')
        RETURNING id
        """,
        (ago, user or uuid4(), uuid4(), kept, status, cost),
    ).fetchone()["id"]


def spent_today(log) -> float:
    return float(
        log.execute(
            "SELECT coalesce(sum(cost_usd), 0) AS s FROM agent_runs "
            "WHERE status IN ('answered', 'error') AND started_at >= %s",
            (agent_log._local_day_start(log),),
        ).fetchone()["s"]
    )


def test_the_sample_is_about_a_tenth_and_stable_for_each_user():
    users = [uuid4() for _ in range(10_000)]
    share = sum(kept_long(user) for user in users) / len(users)
    assert 0.08 < share < 0.12
    assert all(kept_long(user) == kept_long(user) for user in users[:100])


def test_a_connection_gets_twenty_a_minute():
    limiter = ConnectionLimiter(per_minute=20)
    assert all(limiter.allow("1.2.3.4", now=t) for t in range(20))
    assert not limiter.allow("1.2.3.4", now=30)
    assert limiter.allow("5.6.7.8", now=30)  # another connection is not affected
    assert limiter.allow("1.2.3.4", now=61)  # a minute after the first


def test_a_user_gets_five_a_minute(log):
    user = uuid4()
    for _ in range(agent_log.USER_PER_MINUTE):
        add_run(log, user)
    assert refusal_reason(log, user) == "rate_limited"
    assert refusal_reason(log, uuid4()) in (None, "over_budget")


def test_being_turned_away_does_not_count(log, monkeypatch):
    monkeypatch.setattr(agent_log, "DAILY_BUDGET_USD", spent_today(log) + 100)
    user = uuid4()
    for _ in range(10):
        add_run(log, user, status="rate_limited")
    assert refusal_reason(log, user) is None


def test_the_daily_budget_counts_todays_spending_only(log, monkeypatch):
    monkeypatch.setattr(agent_log, "DAILY_BUDGET_USD", spent_today(log) + 0.50)
    add_run(log, cost=0.40)
    add_run(log, ago="2 days", cost=5.00)  # another day
    assert refusal_reason(log, uuid4()) is None
    add_run(log, cost=0.20)
    assert refusal_reason(log, uuid4()) == "over_budget"


def test_text_is_erased_on_time_and_the_numbers_stay(log):
    recent = add_run(log, ago="10 days")
    old = add_run(log, ago="40 days")
    sampled = add_run(log, ago="40 days", kept=True)
    sampled_old = add_run(log, ago="400 days", kept=True)
    forget_old_text(log)
    rows = {
        row["id"]: row
        for row in log.execute(
            "SELECT id, user_text, answer_text, input_tokens FROM agent_runs WHERE id = ANY(%s)",
            ([recent, old, sampled, sampled_old],),
        )
    }
    assert rows[recent]["user_text"] == "question"
    assert rows[old]["user_text"] is None and rows[old]["answer_text"] is None
    assert rows[sampled]["user_text"] == "question"
    assert rows[sampled_old]["user_text"] is None
    assert all(row["input_tokens"] == 100 for row in rows.values())


def test_the_agent_cannot_read_the_log():
    opened = get_agent_conn()
    try:
        agent = next(opened)
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            agent.execute("SELECT user_text FROM agent_runs LIMIT 1")
    finally:
        opened.close()


# The endpoint


class StandIn:
    def __init__(self, error=None):
        self.calls = 0
        self.error = error
        self.messages = self

    def create(self, **request):
        self.calls += 1
        if self.error:
            raise self.error
        usage = SimpleNamespace(
            input_tokens=1000, output_tokens=100, cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        )  # fmt: skip
        answer = SimpleNamespace(type="tool_use", id="a", name="give_answer", input={"text": "Hi!"})
        return SimpleNamespace(content=[answer], stop_reason="tool_use", usage=usage)


@pytest.fixture
def endpoint(log):
    """Post to /api/agent with the log in the test's transaction and a stand-in model."""
    model = StandIn()
    app.dependency_overrides[get_log_conn] = lambda: log
    app.dependency_overrides[get_agent_client] = lambda: model
    app.dependency_overrides[get_embedder] = lambda: lambda text: [0.0] * 768
    connection_limiter.seen.clear()

    def post(user=None, text="hi"):
        body = {
            "user_id": str(user or uuid4()),
            "conversation_id": str(uuid4()),
            "messages": [{"role": "user", "text": text}],
        }
        return TestClient(app).post("/api/agent", json=body)

    yield SimpleNamespace(post=post, model=model)
    app.dependency_overrides.clear()


def last_row(log):
    return log.execute("SELECT * FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()


def test_an_answered_request_is_logged_with_its_cost_and_text(endpoint, log, monkeypatch):
    monkeypatch.setattr(agent_log, "DAILY_BUDGET_USD", spent_today(log) + 1)
    user = uuid4()
    response = endpoint.post(user, text="flat near the gate")
    assert response.status_code == 200
    row = last_row(log)
    assert (row["user_id"], row["status"]) == (user, "answered")
    assert (row["user_text"], row["answer_text"]) == ("flat near the gate", "Hi!")
    assert (row["input_tokens"], row["output_tokens"], row["model_calls"]) == (1000, 100, 1)
    assert float(row["cost_usd"]) == pytest.approx((1000 * 0.10 + 100 * 0.50) / 1e6)
    assert row["kept_long"] == kept_long(user)


def test_a_user_over_the_limit_is_turned_away_before_the_model(endpoint, log, monkeypatch):
    monkeypatch.setattr(agent_log, "DAILY_BUDGET_USD", spent_today(log) + 1)
    user = uuid4()
    for _ in range(agent_log.USER_PER_MINUTE):
        add_run(log, user)
    response = endpoint.post(user)
    assert response.status_code == 429
    assert endpoint.model.calls == 0
    assert last_row(log)["status"] == "rate_limited"


def test_over_the_daily_budget_nothing_more_is_spent(endpoint, log, monkeypatch):
    monkeypatch.setattr(agent_log, "DAILY_BUDGET_USD", spent_today(log))
    response = endpoint.post()
    assert response.status_code == 503
    assert endpoint.model.calls == 0
    assert last_row(log)["status"] == "over_budget"


def test_one_connection_cannot_flood_the_agent(endpoint, log, monkeypatch):
    monkeypatch.setattr(agent_log, "DAILY_BUDGET_USD", spent_today(log) + 1)
    codes = [endpoint.post().status_code for _ in range(agent_log.CONNECTION_PER_MINUTE + 1)]
    assert codes.count(200) == agent_log.CONNECTION_PER_MINUTE
    assert codes[-1] == 429


def test_a_failure_of_the_model_service_is_logged(endpoint, log, monkeypatch):
    monkeypatch.setattr(agent_log, "DAILY_BUDGET_USD", spent_today(log) + 1)
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    endpoint.model.error = anthropic.APIConnectionError(request=request)
    response = endpoint.post()
    assert response.status_code == 503
    row = last_row(log)
    assert row["status"] == "error" and "APIConnectionError" in row["error"]
