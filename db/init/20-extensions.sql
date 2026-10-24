-- Runs once, the first time the database starts with an empty volume.
-- Installing an extension in the image only makes it available; this switches it on in our database.
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS vector;
