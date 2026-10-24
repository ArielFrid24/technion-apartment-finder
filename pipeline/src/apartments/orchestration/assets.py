"""The daily update as Dagster assets: each one a table the run brings up to date.

The order comes from what each asset depends on, not from a list of steps:

    collected_listings ─> listing_walks ──> price_model ──> price_estimates
          └─────────> listing_embeddings

price_model is the weekly review of the live fair-price model (models/price_registry.py); on
other days it finds the week already reviewed and does nothing.

The walking areas hang off the destinations only, so they are not part of the daily job and are
recomputed by hand when the gates or the routing engine change.

The functions doing the work are the same ones the tests cover; this file only says what depends
on what, what to retry, and what to record about each run.
"""

import importlib

import dagster as dg

from apartments.db import connect
from apartments.quality import Finding, check_all, check_run

# The routing engine can still be starting when the run begins (Docker comes up at login), so a
# failed walk step is tried again a few times before the price estimates are given up for the day
ROUTING_RETRY = dg.RetryPolicy(max_retries=3, delay=60)


@dg.asset(
    group_name="collection",
    description="Every listing of the live source (LISTING_SOURCE in .env): raw pages, the "
    "listings table, and each listing's status and history.",
)
def collected_listings(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    from apartments.sources import live_source

    # Each source package has a collect module; imported here, when the job runs
    source = importlib.import_module(f"apartments.sources.{live_source()}.collect")
    with connect() as conn:
        report = source.collect(conn, progress=context.log.debug)
    if report.status != "completed":
        # What was fetched is stored and used; the next run picks up the rest
        context.log.warning(f"run {report.run_id} ended {report.status}: {report.error}")
    return dg.MaterializeResult(
        metadata={
            "run_id": report.run_id,
            "status": report.status,
            "listings_seen": report.listings_seen,
            "new_listings": report.new_listings,
            "price_changes": report.price_changes,
            "marked_gone": report.marked_gone,
            "back_again": report.back_again,
            "listing_pages_loaded": report.listing_pages_loaded,
        }
    )


@dg.asset(
    deps=[collected_listings],
    group_name="enrichment",
    retry_policy=ROUTING_RETRY,
    description="Walking time, climb and descent from every listing to each Technion gate, "
    "from the Valhalla routing engine.",
)
def listing_walks() -> dg.MaterializeResult:
    from apartments.enrich.walking import compute_walks

    with connect() as conn:
        done, no_route = compute_walks(conn)
    return dg.MaterializeResult(metadata={"computed": done, "no_route": no_route})


@dg.asset(
    deps=[collected_listings],
    group_name="enrichment",
    description="An embedding of each ad's description, for search by meaning.",
)
def listing_embeddings() -> dg.MaterializeResult:
    from apartments.enrich.embeddings import compute_embeddings

    with connect() as conn:
        computed = compute_embeddings(conn)
    return dg.MaterializeResult(metadata={"computed": computed})


@dg.asset(
    deps=[collected_listings, listing_walks],
    group_name="models",
    description="The live fair-price model, in the MLflow registry. Once a week a candidate is "
    "trained and goes live only if it beats the live model on the newest week of flats.",
)
def price_model() -> dg.MaterializeResult:
    from apartments.models.price_registry import review

    with connect() as conn:
        result = review(conn)
    metadata = {"week": result.week.isoformat(), "decision": result.decision}
    metadata.update({f"reason_{i}": reason for i, reason in enumerate(result.reasons, 1)})
    for prefix, scores in (("candidate", result.candidate), ("champion", result.champion)):
        if scores:
            metadata.update(scores.as_metrics(prefix))
    return dg.MaterializeResult(metadata=metadata)


@dg.asset(
    deps=[collected_listings, listing_walks, price_model],
    group_name="models",
    description="The fair-price range of every active whole flat, from the live model; the walk "
    "to campus is one of its inputs.",
)
def price_estimates() -> dg.MaterializeResult:
    from apartments.models import price_estimates as model
    from apartments.models.price_registry import load_champion

    live = load_champion()
    version = f"{model.MODEL_VERSION} v{live[1]}" if live else model.MODEL_VERSION
    with connect() as conn:
        # With no live model yet, one is trained on everything, as before the registry
        estimates = model.estimate(conn, live[0] if live else None)
        model.store(conn, estimates, version)
    counts = estimates["deal"].value_counts().to_dict()
    return dg.MaterializeResult(
        metadata={
            "flats": len(estimates),
            "model_version": version,
            **{f"deal_{name}": int(n) for name, n in counts.items()},
        }
    )


@dg.asset(
    group_name="reference",
    description="The areas within 10, 15 and 20 minutes' walk of the gates, for the map. Not in "
    "the daily job: it changes only with the gates or the routing engine.",
)
def walk_areas() -> dg.MaterializeResult:
    from apartments.enrich.walk_areas import compute

    with connect() as conn:
        engine = compute(conn)
    return dg.MaterializeResult(metadata={"engine": engine})


def model_check_result(review: dict | None) -> dg.AssetCheckResult:
    """Whether the live model still holds up on the newest reviewed week: its ranges contain
    about 80% of the new prices, and no input has drifted far from what it learnt."""
    from apartments.models.price_registry import COVERAGE_BAND, DRIFT_WARNING

    if review is None:
        return dg.AssetCheckResult(passed=True, metadata={"note": "no week reviewed yet"})
    # The live model's scores; on the week a model first goes live, the candidate's
    prefix = "champion" if "champion_coverage_percent" in review else "candidate"
    coverage = review.get(f"{prefix}_coverage_percent")
    drifted = {k: v for k, v in review.items() if k.startswith("psi_") and v > DRIFT_WARNING}
    problems = []
    if coverage is not None and not COVERAGE_BAND[0] <= coverage <= COVERAGE_BAND[1]:
        problems.append(f"ranges held {coverage}% of new prices")
    problems += [f"{k[4:]} drifted (PSI {v})" for k, v in drifted.items()]
    return dg.AssetCheckResult(
        passed=not problems,
        severity=dg.AssetCheckSeverity.WARN,
        metadata={
            "week": review.get("week", ""),
            "coverage_percent": coverage if coverage is not None else "-",
            "problems": "; ".join(problems) or "none",
        },
    )


@dg.asset_check(
    asset=price_model,
    description="The live model on the newest reviewed week: coverage of its ranges, and drift.",
)
def price_model_holds_up() -> dg.AssetCheckResult:
    from apartments.models.price_registry import latest_review

    return model_check_result(latest_review())


def check_result(findings: list[Finding]) -> dg.AssetCheckResult:
    """The run's quality findings as one Dagster check: failed, as a warning, if any is unusual."""
    warnings = [f for f in findings if f.status == "warn"]
    described = {}
    for f in warnings:
        described[f.metric] = f"{f.value} (usual {f.low} to {f.high})"
        if f.note:
            described[f.metric] += f"; {f.note}"
    return dg.AssetCheckResult(
        passed=not warnings,
        severity=dg.AssetCheckSeverity.WARN,
        metadata={"warnings": len(warnings), **described},
    )


@dg.asset_check(
    asset=collected_listings,
    description="The run's numbers compared with the last 7 completed runs (apartments.quality). "
    "A warning does not stop the job: the data is kept, and the warning says to look at it.",
)
def collection_run_as_usual() -> dg.AssetCheckResult:
    with connect() as conn:
        check_all(conn)  # stores the findings of every unchecked run, as before
        latest = conn.execute(
            "SELECT id FROM collection_runs WHERE status <> 'running' "
            "ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        findings = check_run(conn, latest[0], latest=True) if latest else []
    return check_result(findings)
