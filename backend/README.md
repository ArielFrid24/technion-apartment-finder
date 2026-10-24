# backend

The FastAPI server. It reads from the database and serves the map, and later the agent.

## Setup

Needs [uv](https://docs.astral.sh/uv/) and the database running (`docker compose up -d` in the repository root).

```
cd backend
uv sync                                            # create the environment from the lock file
uv run uvicorn apartments_api.main:app --reload    # start the server; --reload restarts it when code changes
uv run pytest                                      # run the tests (they need the database)
```

With the server running, open http://127.0.0.1:8000/docs for a page that lists every endpoint and lets you try each one.

## Endpoints

| Address | Returns |
|---|---|
| `GET /api/health` | Whether the server can reach the database, and how many listings it holds |
| `GET /api/listings` | Every active listing as a map point (GeoJSON), with only what the map needs |
| `GET /api/listings/{id}` | Everything about one listing, including its walking times, the direct buses that beat walking, and the link to the original ad |
| `GET /api/listings/{id}/places` | The places within `radius` metres of a listing, nearest first, optionally of one kind (`kind_key`, `kind_value`) |
| `GET /api/places/kinds` | Every kind of place that exists in the area, with a count |
| `POST /api/search` | Runs a filled search form (`search.py`). Each listing comes back as a `match`, or as `possible` with the conditions its ad does not answer |
| `POST /api/semantic` | Ranks ads by how close their description is in meaning to a free text (`semantic.py`), over all active ads or only the listings given. The embedding model loads in the background when the server starts |
| `GET /api/destinations` | The places distances are measured to: the Technion's gates |
| `GET /api/features` | The shared feature vocabulary, with Hebrew and English labels |
