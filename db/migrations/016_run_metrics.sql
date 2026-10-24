-- The health of each collection run: its numbers, and whether each looked as usual.
--
-- Filled by apartments.quality at the end of every update, and for past runs from the
-- evidence they stored. A number is "warn" when it falls outside the range of recent runs,
-- or breaks a fixed rule (a sweep that did not complete, too few listings seen).

BEGIN;

CREATE TABLE run_metrics (
    run_id        bigint  NOT NULL REFERENCES collection_runs (id),
    metric        text    NOT NULL,
    value         numeric,
    -- The usual range from recent runs; empty while there are too few runs to tell
    typical_low   numeric,
    typical_high  numeric,
    status        text    NOT NULL CHECK (status IN ('ok', 'warn', 'learning')),
    note          text,
    computed_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, metric)
);

COMMIT;
