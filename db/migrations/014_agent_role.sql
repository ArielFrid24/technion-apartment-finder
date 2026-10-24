-- A database user for the agent's tools that can read what the tools need and nothing else.
--
-- The agent itself never writes SQL; it calls fixed tools. This user is the second wall: even
-- if a tool had a bug, or the agent were talked into something, the database would refuse
-- any change, and the raw tables (which hold advertisers' names) are not visible at all.
--
-- The password is not in this file, which is in git: apartments.migrate sets it from
-- POSTGRES_AGENT_PASSWORD in .env.

BEGIN;

-- A role belongs to the whole server, not one database, so it may exist already (another
-- database on the same server, such as the migration test's)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'apartments_agent') THEN
        CREATE ROLE apartments_agent LOGIN;
    END IF;
END
$$;

-- Read only, even inside a transaction that asks for writes, and never a long query
ALTER ROLE apartments_agent SET default_transaction_read_only = on;
ALTER ROLE apartments_agent SET statement_timeout = '10s';

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO apartments_agent', current_database());
END
$$;

GRANT USAGE ON SCHEMA public TO apartments_agent;

-- Exactly the tables the tools read. Not granted: raw_posts, sightings, collection_runs,
-- page_fetches (raw layer), listing_history, feature_aliases.
GRANT SELECT ON
    listings,
    listing_sources,
    listing_walks,
    listing_embeddings,
    price_estimates,
    features,
    destinations,
    places,
    transit_stops,
    transit_routes,
    transit_connections
TO apartments_agent;

COMMIT;
