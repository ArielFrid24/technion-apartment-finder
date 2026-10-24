-- One row per request to the agent: what it cost and did, and (for a while) what was said.
--
-- Written by the backend as apartments_app. The agent's own database user cannot read it, so
-- the agent can never see other people's conversations.
--
-- Retention (decided by Ariel, 2026-10-20): the numbers are kept, since they say nothing
-- about a person; the text is erased after 30 days, except for a random 10% of users whose
-- text is kept for a year as a standing sample. Users are known only by a random id their
-- browser makes, never by name.

BEGIN;

CREATE TABLE agent_runs (
    id                 bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at         timestamptz NOT NULL DEFAULT now(),
    duration_ms        integer,
    user_id            uuid        NOT NULL,
    conversation_id    uuid        NOT NULL,
    -- Whether this user is in the sample whose text is kept for a year
    kept_long          boolean     NOT NULL,
    -- answered, rate_limited, over_budget, error
    status             text        NOT NULL
                       CHECK (status IN ('answered', 'rate_limited', 'over_budget', 'error')),
    model              text,
    model_calls        integer     NOT NULL DEFAULT 0,
    input_tokens       integer     NOT NULL DEFAULT 0,
    output_tokens      integer     NOT NULL DEFAULT 0,
    cache_read_tokens  integer     NOT NULL DEFAULT 0,
    cache_write_tokens integer     NOT NULL DEFAULT 0,
    cost_usd           numeric(10, 6) NOT NULL DEFAULT 0,
    tool_calls         text[]      NOT NULL DEFAULT '{}',
    listing_ids        bigint[]    NOT NULL DEFAULT '{}',
    dropped_ids        bigint[]    NOT NULL DEFAULT '{}',
    unchecked_numbers  text[]      NOT NULL DEFAULT '{}',
    search_forms       jsonb       NOT NULL DEFAULT '[]',
    -- Why the agent stopped early, if it did (tool_limit, refusal, answer_refused, ...)
    stopped            text,
    error              text,
    -- The conversation text; set to NULL when its time is up
    user_text          text,
    answer_text        text
);

CREATE INDEX agent_runs_by_user ON agent_runs (user_id, started_at);
CREATE INDEX agent_runs_by_time ON agent_runs (started_at);
CREATE INDEX agent_runs_by_conversation ON agent_runs (conversation_id, started_at);

COMMIT;
