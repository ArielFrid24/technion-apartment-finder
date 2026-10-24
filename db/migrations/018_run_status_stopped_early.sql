-- A run that the source stopped before it finished is "stopped_early", whatever the source.
--
-- The collection engine became source-neutral (one plug-in per source), so the status no
-- longer names what stopped it; the run's error says that.

BEGIN;

ALTER TABLE collection_runs DROP CONSTRAINT collection_runs_status_check;
UPDATE collection_runs SET status = 'stopped_early'
    WHERE status NOT IN ('running', 'completed', 'failed');
ALTER TABLE collection_runs ADD CONSTRAINT collection_runs_status_check
    CHECK (status IN ('running', 'completed', 'failed', 'stopped_early'));

COMMIT;
