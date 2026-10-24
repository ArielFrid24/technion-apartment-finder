# Postgres 17 with pgvector 0.8.7 (embeddings for semantic search)
FROM pgvector/pgvector:0.8.7-pg17-bookworm

# Add PostGIS (maps and distances), then clear the package lists to keep the image small
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-17-postgis-3 \
    && rm -rf /var/lib/apt/lists/*
