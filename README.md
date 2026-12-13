# Student Apartment Finder

A map of rental flats around the Technion in Haifa and Nesher, with an assistant that turns a request in plain Hebrew or English into a search and shows the matches on the map.

![The assistant answering a request in Hebrew, with the flats it found highlighted on the map](docs/images/chat.png)

*The assistant on the demo data: "up to 3,500, with parking, up to 15 minutes' walk from the Technion, quiet". It filled in the search form, ranked the ads for "quiet", and the flats it found are highlighted. Every screenshot here shows made-up listings.*

## What it does

- **Collects** rental ads from a listings site at each update (daily) into a raw layer that is never edited, and rebuilds clean listings from it, with each listing's price history and the date it left the market.
- **Enriches** each flat with walking times and the climb to the Technion's gates (Haifa is a mountain), places nearby, direct buses, and a fair-price range with the reasons behind it.
- **Searches** with an exact form that never treats "not stated" as "no", and by words and meaning over the ads' text.
- **Answers** free-text requests through an agent (Claude Haiku) that can only call four read-only search tools, under guardrails enforced in code.

![The map: price tags coloured by the fair-price model, the areas within 10, 15 and 20 minutes' walk of the gates, and the list of flats in view with filters](docs/images/map.png)

![A listing's panel: rooms, size and floor, walks to both gates with the climb, the asking price against the usual range and what moves it, and the features the ad states](docs/images/listing.png)

## Results

| What | Result |
|---|---|
| Fair-price model, error on flats from buildings it never saw | 479 shekels mean error, 9.7% median error (LightGBM), against 685 for a neighbourhood median and 525 for ridge regression |
| Its 80% price ranges, share of held-out prices inside them | 56% from quantile models alone, 78.7% after conformal calibration |
| Agent, search forms read exactly right (34 cases, 3 runs each) | Haiku 96.1%, Sonnet 83.3%: paired difference +12.7 points (95% interval +3.9 to +23.5), at a sixteenth of the cost. After two measured prompt fixes, Haiku 97.1% |
| Agent cost and speed | about $0.001 and 7 seconds a request on Haiku |
| Search by meaning against key words (165 human judgements) | Key words at least as precise on these ads; hybrid search is used. The judged set turned out too easy to rank the methods, which is written up as a limit |
| Listings that left the market, wrongly called gone | 6% with the rule of four missed days, against 12% with two (counted as those that later came back, replaying 62 days of history) |
| Tests | Over 350 for the pipeline and the backend, run on every push |

How each number was measured, and its limits, are in [INTERVIEW_NOTES.md](INTERVIEW_NOTES.md).

## How it works

```mermaid
flowchart LR
    Y[Listings source<br/>a plug-in] --> C[Collection engine]
    C --> R[(Raw layer<br/>pages, sightings,<br/>page fetches)]
    R --> B[Parser and build<br/>history replayed<br/>from evidence]
    B --> L[(Clean layer<br/>listings)]
    O[OpenStreetMap,<br/>bus timetables] --> E
    L --> E[Enrichment<br/>walks, embeddings,<br/>price model]
    E --> A[FastAPI]
    D{{Dagster job<br/>daily, at login}} -.-> C
    D -.-> E
    A --> M[React map]
    A --> G[Agent: Claude Haiku<br/>4 read-only tools]
    G --> M
```

Ideas that run through it:

- **Raw is never edited; everything else is rebuilt.** Status, the gone date and the price history are replayed from stored evidence on every run, so a change to a rule corrects the past as well as the future.
- **Unknown is not no.** An ad that does not mention pets is "not stated" for pets, never "no pets". The search returns matches and possible matches, and names what the ad leaves open.
- **Nothing is hardcoded per amenity.** Features, kinds of place and destinations are rows in the database, so "near a dog park" needs no new code.
- **Guardrails live in code, not in the prompt.** The agent's tools connect as a database user that can only read, and only the tables they need. Listing ids no tool returned are dropped, every number in an answer is checked against the tool results, and caps on calls, length and daily spend are enforced by the server.
- **Measured before it is believed.** The price model is validated by building, not by row, so copies of one agency's ads do not leak between training and test. The agent was evaluated against a fixed set of requests before choosing its model.

## Run it on the demo data

The real data stays private (see below). A synthetic data set stands in: about 480 made-up listings that go through the real collector, parser and enrichment.

Needs Docker Desktop, [uv](https://docs.astral.sh/uv/) and Node 22.

```bash
cp .env.example .env               # then set the two passwords in it
docker compose up -d db            # the database: Postgres with PostGIS and pgvector

cd pipeline
uv run python -m apartments.synthetic          # builds the apartments_demo database (about 2 minutes)

cd ../backend
POSTGRES_DB=apartments_demo uv run uvicorn apartments_api.main:app
# PowerShell: $env:POSTGRES_DB="apartments_demo"; uv run uvicorn apartments_api.main:app

cd ../frontend                     # in a second terminal
npm ci
npm run dev                        # then open http://localhost:5173
```

- The first run downloads the embedding model (about 1 GB). Add `--fake-embeddings` to skip it; search by meaning then returns arbitrary results.
- Walking times come from the Valhalla routing engine if it is running (`docker compose up -d valhalla`; its first start builds a map of Israel in about 10 minutes), and are otherwise estimated from straight-line distance.
- The assistant needs an Anthropic API key as `ANTHROPIC_API_KEY` in `.env`. Without one the chat says it is unavailable, and nothing is spent.

With the real data, `start.bat` starts everything. The daily update is a [Dagster](https://dagster.io) job (`pipeline/src/apartments/orchestration`): collection, then walks and embeddings, then the price model, with the run's quality checks as an asset check. It starts at login (`update.bat daily`) or by hand (`update.bat`), and `pipeline_ui.bat` shows every run. Once a week a new price model is trained and scored, with the live one, on the newest week of flats neither has seen; it replaces the live model only if it is better, and both are recorded in [MLflow](https://mlflow.org) (`models_ui.bat`).

## Tests

```bash
cd pipeline && uv run pytest -q
cd backend && uv run pytest -q
```

GitHub Actions runs them on every push: it builds the database image, applies the migrations (`uv run python -m apartments.migrate`), fills the database with synthetic listings, then runs the linters, the format checks, the tests, and the frontend's build.

## Data and privacy

- The real listings were collected privately, for personal research, and never leave the owner's machine: neither the data nor the code that collects it is in this repository. Anything public runs on the synthetic data.
- The clean layer holds no personal details. The raw layer keeps each source's data as received, on that machine only; advertisers' names are never shown or sent to a language model, and phone numbers are removed from ad text before a model sees it.
- Conversations with the assistant are kept for 30 days, and for a year for a random 10% of users, who are known only by a random id their browser makes.

## Repository

| Folder | What it holds |
|---|---|
| `pipeline/` | Collection, parsing, enrichment, the price model, the migrations runner and the synthetic data |
| `backend/` | The FastAPI server: the map's API, the search, the agent and its evaluation |
| `frontend/` | The React and TypeScript map and chat (MapLibre) |
| `db/` | The database image and the numbered migrations |
| `evals/` | The request cases and judging instructions for the evaluations |
| `docs/images/` | The screenshots above, from the synthetic data |

[PROJECT_PLAN.md](PROJECT_PLAN.md) records every decision and the current status. [INTERVIEW_NOTES.md](INTERVIEW_NOTES.md) explains each part: the decision, the reason, the alternative, the numbers and the mistakes.

## Licence

The code is under the [MIT licence](LICENSE). The collected data is not part of this repository and is not licensed.
