# pipeline

The data pipeline, in three stages:

1. **Ingestion**: one collector per source. Saves exactly what it fetched, untouched.
2. **Extraction**: turns each raw post into the same structured listing format.
3. **Enrichment**: geocodes the address, computes walking time to the Technion and creates the description embedding.

## Setup

Needs [uv](https://docs.astral.sh/uv/) and the database running (`docker compose up -d` in the repository root).

```
cd pipeline
uv sync                            # create the environment from the lock file
uv run python -m apartments.db     # check the database connection
uv run pytest                      # run the tests
uv run ruff check .                # look for mistakes
uv run ruff format .               # format the code
```

## Sources and the daily update

Each listing source is a plug-in in `src/apartments/sources/`; the collection engine
(`collection.py`) and the build step (`build.py`) know nothing about any one site. The
demo source (`sources/demo`) is a made-up market in a format of our own, used by the synthetic
data and the tests. The daily update is the Dagster job `daily_update`, collecting from the
source named by `LISTING_SOURCE` in `.env`:

```
uv run python -m apartments.orchestration.daily --force    # or double-click update.bat
uv run dagster dev -m apartments.orchestration             # the job's graph and run history
```

A run does five things:

1. Sweeps the source's index pages.
2. Records a sighting for every listing, and a new raw version of any entry that changed.
3. Loads the own page of each listing that is new or whose price changed.
4. Rebuilds the `listings` table.
5. Marks a listing as gone when its page answers "not found", or when it was missing on four separate days with no sighting between (`MISSED_DAYS_TO_GONE` in `history.py`).

Then the job computes walking times for new listings (if Valhalla is running) and embeddings of their descriptions, reviews the fair-price model once a week, and refreshes every flat's estimate.

The other commands:

```
uv run python -m apartments.enrich.walking               # walking times for listings that lack them
uv run python -m apartments.enrich.walking --all         # recompute every walking time
uv run python -m apartments.enrich.embeddings            # embeddings for ads that lack one or whose text changed
uv run python -m apartments.reference.places             # reload every place in the area from the map file
uv run python -m apartments.reference.transit            # reload bus stops, lines and direct rides from the transit feed
uv run python -m apartments.models.price                 # compare the fair-price models
uv run python -m apartments.models.price_estimates       # store a price range and deal flag for every flat
uv run python -m apartments.evals.retrieval_sheet        # rebuild the sheet for judging search by meaning
```

All of them can be run again safely.

| File in `src/apartments/` | What it does |
|---|---|
| `collection.py` | The update run's logic. It asks a "fetcher" for pages and never touches a site itself |
| `build.py` | Runs a source's parser over the stored pages and saves the listings |
| `cleaning.py` | The cleaning rules every source's parser applies |
| `history.py` | Replays every run's evidence to set each listing's status and price history |
| `quality.py` | Compares each run's numbers with the runs before it |
| `sources/demo/` | The demo source: its format and parser |

| File in `src/apartments/enrich/` | What it does |
|---|---|
| `walking.py` | Asks Valhalla for the walking route from each listing to each destination and stores its time, distance, climb and descent |
| `embeddings.py` | Turns each ad's description into an embedding with a free model that runs on this machine |

| File in `src/apartments/reference/` | What it does |
|---|---|
| `places.py` | Reads every place in the area from the OpenStreetMap file and fills the `places` table |
| `transit.py` | Reads the Ministry of Transport feed and stores the area's stops, their lines, and direct rides to each destination |

| File | What it does |
|---|---|
| `src/apartments/models/price.py` | The fair-price model: data, three models, cross-validation by building, calibrated price ranges |
| `src/apartments/models/price_estimates.py` | Gives every active whole flat a price range, a deal flag and its three main reasons, judging each priced flat by a model that never saw its building |
| `notebooks/price_model.ipynb` | The price model explained step by step, with charts. Open it in VS Code; to rerun it: `uv run jupyter nbconvert --to notebook --execute --inplace notebooks/price_model.ipynb` |
| `src/apartments/evals/retrieval_sheet.py` | Builds the sheet of ads to judge for search by meaning |

The transit feed is not downloaded automatically. Save https://gtfs.mot.gov.il/gtfsfiles/israel-public-transportation.zip (140 MB) as `data/gtfs/israel-public-transportation.zip` before running the transit loader.
