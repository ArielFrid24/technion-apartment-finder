"""The pipeline as Dagster definitions: what the daily update brings up to date, and in what order.

See the run history and the graph of assets:  uv run dagster dev -m apartments.orchestration
Run the daily update once:                    uv run python -m apartments.orchestration.daily
"""

import dagster as dg

from apartments.orchestration.assets import (
    collected_listings,
    collection_run_as_usual,
    listing_embeddings,
    listing_walks,
    price_estimates,
    price_model,
    price_model_holds_up,
    walk_areas,
)

daily_update = dg.define_asset_job(
    "daily_update",
    selection=dg.AssetSelection.assets(
        collected_listings, listing_walks, listing_embeddings, price_model, price_estimates
    ),
    description="Collect from the live source, then bring everything built on the listings up "
    "to date.",
)

defs = dg.Definitions(
    assets=[
        collected_listings,
        listing_walks,
        listing_embeddings,
        price_model,
        price_estimates,
        walk_areas,
    ],
    asset_checks=[collection_run_as_usual, price_model_holds_up],
    jobs=[daily_update],
)
