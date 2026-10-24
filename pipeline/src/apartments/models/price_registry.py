"""Which fair-price model is live, and how a new one earns its place, recorded in MLflow.

Once a week a candidate model is trained and compared with the live one (the "champion") on
the newest week of flats, which neither has seen:

    weeks start on Sunday, Israel time; B is the start of the current week
    the candidate learns from every flat first seen before B - 7 days, with its price then
    the champion learnt the same way, a week or more earlier
    both estimate the flats first seen in [B - 7 days, B), at their price then

The candidate goes live only if its typical error on that week is lower than the champion's,
and its ranges contain the real price about as often as promised (80%, within COVERAGE_BAND).
The first candidate goes live if its ranges pass. So the live model always learnt from data up
to a week old: the price of testing every model on a week it never saw.

Every review is an MLflow run (settings, scores, drift, the decision), and every candidate a
version of the registered model "price"; the alias "champion" marks the live one. Drift is the
population stability index of each input between the candidate's training flats and the new
week's.

Usage: uv run python -m apartments.models.price_registry [--dry-run] [--today 2026-10-25]
See the runs and versions: models_ui.bat (the MLflow page)
"""

import argparse
import os
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd
import psycopg

from apartments.db import connect
from apartments.models.price import LGBM_PARAMETERS, add_features, load_listings
from apartments.models.price_estimates import MODEL_VERSION, PriceBundle, fit_bundle

# MLflow reports usage to its makers unless told not to; nothing leaves this machine
os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
os.environ.setdefault("DO_NOT_TRACK", "true")
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
import mlflow  # noqa: E402
from mlflow.exceptions import MlflowException  # noqa: E402
from mlflow.tracking import MlflowClient  # noqa: E402

TIME_ZONE = ZoneInfo("Asia/Jerusalem")
MLFLOW_DIR = Path(__file__).resolve().parents[4] / "data" / "mlflow"
EXPERIMENT = "price-model"
MODEL_NAME = "price"
CHAMPION = "champion"
# Share of new flats whose price must fall inside their range, in percent. The ranges promise
# 80%; a week holds a few hundred flats, so about 3 standard errors either side
COVERAGE_BAND = (72.0, 88.0)
# Fewer new priced flats than this in a week, and the comparison is too noisy to decide on
MIN_TEST_FLATS = 100
# Inputs watched for drift. Above 0.25 the usual reading is "a real shift"
DRIFT_FEATURES = ["log_price", "rooms", "size_sqm", "walk_minutes", "lat", "lon",
                  "neighbourhood_group", "property_type"]  # fmt: skip
DRIFT_WARNING = 0.25


def tracking_uri() -> str:
    """Where MLflow keeps its records: data/mlflow, unless MLFLOW_TRACKING_URI says otherwise."""
    if os.environ.get("MLFLOW_TRACKING_URI"):
        return os.environ["MLFLOW_TRACKING_URI"]
    MLFLOW_DIR.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{(MLFLOW_DIR / 'mlflow.db').as_posix()}"


def use_registry() -> MlflowClient:
    mlflow.set_tracking_uri(tracking_uri())
    if mlflow.get_experiment_by_name(EXPERIMENT) is None:
        artifacts = Path(os.environ.get("MLFLOW_ARTIFACTS", MLFLOW_DIR / "artifacts"))
        mlflow.create_experiment(EXPERIMENT, artifact_location=artifacts.resolve().as_uri())
    mlflow.set_experiment(EXPERIMENT)
    return MlflowClient()


# --- the week being reviewed --------------------------------------------------------------


def week_start(day: date) -> date:
    """The Sunday a day's week starts on (Israel's week starts on Sunday)."""
    return day - timedelta(days=(day.weekday() + 1) % 7)


def midnight(day: date) -> datetime:
    return datetime.combine(day, time(), TIME_ZONE)


# --- scoring --------------------------------------------------------------------------------


@dataclass
class Scores:
    flats: int
    mae_shekels: float
    median_error_percent: float
    coverage_percent: float
    median_width_shekels: float
    # The same error, only for flats in buildings the candidate never learnt from: an ad
    # posted again is easy to price, so this is the stricter number
    mae_new_buildings: float | None

    def as_metrics(self, prefix: str) -> dict[str, float]:
        return {f"{prefix}_{k}": v for k, v in self.__dict__.items() if v is not None}


def score(bundle: PriceBundle, week: pd.DataFrame, known_buildings: set[str]) -> Scores:
    """How well a bundle estimates the week's flats, at their own asking prices."""
    prepared = bundle.prepare(week)
    estimates = bundle.estimate(prepared, reasons=False).set_index("listing_id")
    rows = estimates.loc[prepared.frame["id"]]
    actual = prepared.frame["price"].astype(float).to_numpy()
    errors = np.abs(rows["mid"].to_numpy() - actual)
    inside = (rows["low"].to_numpy() <= actual) & (actual <= rows["high"].to_numpy())
    new = ~prepared.groups.isin(known_buildings).to_numpy()
    return Scores(
        flats=len(actual),
        mae_shekels=round(float(errors.mean()), 1),
        median_error_percent=round(float(np.median(errors / actual) * 100), 2),
        coverage_percent=round(float(inside.mean() * 100), 1),
        median_width_shekels=round(float(np.median(rows["high"] - rows["low"])), 1),
        mae_new_buildings=round(float(errors[new].mean()), 1) if new.any() else None,
    )


def psi(reference: pd.Series, current: pd.Series, bins: int = 10) -> float:
    """Population stability index: how far a column's distribution moved, 0 meaning not at all.

    Numbers are cut at the reference's deciles, categories counted as they are, and missing
    values are a bin of their own.
    """
    if not pd.api.types.is_numeric_dtype(reference):
        ref = reference.fillna("missing").astype(str).value_counts(normalize=True)
        cur = current.fillna("missing").astype(str).value_counts(normalize=True)
    else:
        edges = np.unique(np.nanquantile(reference.astype(float), np.linspace(0, 1, bins + 1)))
        edges = np.concatenate([[-np.inf], edges[1:-1], [np.inf]])

        def shares(values: pd.Series) -> pd.Series:
            cut = pd.cut(values.astype(float), edges, include_lowest=True).astype(str)
            return cut.where(values.notna(), "missing").value_counts(normalize=True)

        ref, cur = shares(reference), shares(current)
    ref, cur = ref.align(cur, fill_value=0)
    ref, cur = ref.clip(lower=1e-4), cur.clip(lower=1e-4)
    return round(float(((cur - ref) * np.log(cur / ref)).sum()), 4)


def drift(training: pd.DataFrame, week: pd.DataFrame) -> dict[str, float]:
    # Both grouped by the training flats' neighbourhoods, or the groups would not match
    common = add_features(training).common

    def columns(frame: pd.DataFrame) -> pd.DataFrame:
        frame = add_features(frame, common=common).frame
        return frame.assign(log_price=np.log(frame["price"].astype(float)))

    reference, current = columns(training), columns(week)
    return {name: psi(reference[name], current[name]) for name in DRIFT_FEATURES}


# --- the registry ---------------------------------------------------------------------------


class PricePyfunc(mlflow.pyfunc.PythonModel):
    """The bundle in MLflow's general model format: a table of flats in, their ranges out."""

    def load_context(self, context) -> None:
        self.bundle: PriceBundle = joblib.load(context.artifacts["bundle"])

    def predict(self, context, model_input: pd.DataFrame, params=None) -> pd.DataFrame:
        prepared = self.bundle.prepare(model_input)
        return self.bundle.estimate(prepared, reasons=False)[["listing_id", "low", "mid", "high"]]


def load_champion() -> tuple[PriceBundle, str] | None:
    """The live bundle and its version number, or None when no model has gone live yet."""
    client = use_registry()
    try:
        version = client.get_model_version_by_alias(MODEL_NAME, CHAMPION)
    except MlflowException:
        return None
    model = mlflow.pyfunc.load_model(f"models:/{MODEL_NAME}@{CHAMPION}")
    return model.unwrap_python_model().bundle, str(version.version)


def latest_review() -> dict | None:
    """The newest review run's tags and scores, for the pipeline's check."""
    use_registry()
    runs = mlflow.search_runs(
        experiment_names=[EXPERIMENT],
        filter_string="tags.decision != 'dry run'",
        order_by=["start_time DESC"],
        max_results=1,
        output_format="list",
    )
    if not runs:
        return None
    return {**runs[0].data.tags, **runs[0].data.metrics}


def reviewed(week: date) -> dict | None:
    use_registry()
    runs = mlflow.search_runs(
        experiment_names=[EXPERIMENT],
        filter_string=f"tags.week = '{week.isoformat()}'",
        output_format="list",
    )
    return {**runs[0].data.tags, **runs[0].data.metrics} if runs else None


# --- the weekly review ----------------------------------------------------------------------


@dataclass
class Review:
    week: date
    decision: str  # promoted, kept, rejected, skipped, already reviewed, dry run
    reasons: list[str] = field(default_factory=list)
    candidate: Scores | None = None
    champion: Scores | None = None
    champion_version: str | None = None
    new_version: str | None = None
    drift: dict[str, float] = field(default_factory=dict)

    def print(self) -> None:
        print(f"review of the week from {self.week}: {self.decision}")
        for reason in self.reasons:
            print(f"  - {reason}")
        for name, scores in (("candidate", self.candidate), ("champion", self.champion)):
            if scores:
                print(f"  {name:9} {scores}")
        if self.drift:
            print(f"  drift (PSI): {self.drift}")


def decide(candidate: Scores, champion: Scores | None) -> tuple[bool, list[str]]:
    """Whether the candidate goes live, and why."""
    low, high = COVERAGE_BAND
    reasons = []
    covered = low <= candidate.coverage_percent <= high
    reasons.append(
        f"its ranges held {candidate.coverage_percent}% of the new prices "
        f"({'inside' if covered else 'outside'} {low:.0f} to {high:.0f}%)"
    )
    if champion is None:
        reasons.append("no model is live yet")
        return covered, reasons
    better = candidate.mae_shekels < champion.mae_shekels
    reasons.append(
        f"typical error {candidate.mae_shekels:.0f} against the live model's "
        f"{champion.mae_shekels:.0f} shekels ({'lower' if better else 'not lower'})"
    )
    return covered and better, reasons


def review(conn: psycopg.Connection, today: date | None = None, dry_run: bool = False) -> Review:
    """Review the week before the current one, once: train, compare, and promote or keep."""
    boundary = week_start(today or datetime.now(TIME_ZONE).date())
    week = boundary - timedelta(days=7)
    if not dry_run and (done := reviewed(week)):
        return Review(week, "already reviewed", [f"decided then: {done.get('decision')}"])

    cutoff, week_end = midnight(week), midnight(boundary)
    training = load_listings(conn, as_of=cutoff, seen_before=cutoff)
    new_flats = load_listings(conn, as_of=week_end, seen_from=cutoff, seen_before=week_end)
    if len(new_flats) < MIN_TEST_FLATS:
        result = Review(week, "skipped", [f"only {len(new_flats)} new priced flats that week"])
        return result if dry_run else _record(result, None, training, new_flats)

    prepared = add_features(training)
    candidate = fit_bundle(prepared, cutoff)
    known = set(prepared.groups)
    result = Review(week, "", candidate=score(candidate, new_flats, known))
    live = load_champion()
    if live:
        bundle, result.champion_version = live
        result.champion = score(bundle, new_flats, known)
    promote, result.reasons = decide(result.candidate, result.champion)
    result.drift = drift(training, new_flats)
    if dry_run:
        result.decision = "dry run"
        return result
    result.decision = "promoted" if promote else ("rejected" if live is None else "kept")
    return _record(result, candidate, training, new_flats)


def _record(
    result: Review, candidate: PriceBundle | None, training: pd.DataFrame, week: pd.DataFrame
) -> Review:
    """Log the review as an MLflow run, register the candidate, and move the alias if it won."""
    client = use_registry()
    with mlflow.start_run(run_name=f"week of {result.week}"):
        mlflow.set_tags(
            {
                "week": result.week.isoformat(),
                "decision": result.decision,
                "recipe": MODEL_VERSION,
                "reasons": "; ".join(result.reasons),
            }
        )
        mlflow.log_params(
            {
                "cutoff": result.week.isoformat(),
                "training_flats": len(training),
                "week_flats": len(week),
                "champion_version": result.champion_version or "none",
                "coverage_band": f"{COVERAGE_BAND[0]}-{COVERAGE_BAND[1]}",
                **{f"lgbm_{k}": v for k, v in LGBM_PARAMETERS.items()},
            }
        )
        metrics = {f"psi_{k}": v for k, v in result.drift.items()}
        for prefix, scores in (("candidate", result.candidate), ("champion", result.champion)):
            if scores:
                metrics.update(scores.as_metrics(prefix))
        mlflow.log_metrics(metrics)
        if candidate is not None:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "bundle.joblib"
                joblib.dump(candidate, path)
                info = mlflow.pyfunc.log_model(
                    name="model",
                    python_model=PricePyfunc(),
                    artifacts={"bundle": str(path)},
                    # Runs only inside this project's environment, which pins every version
                    pip_requirements=[],
                )
            version = mlflow.register_model(info.model_uri, MODEL_NAME).version
            result.new_version = str(version)
            client.set_model_version_tag(MODEL_NAME, version, "decision", result.decision)
            client.set_model_version_tag(MODEL_NAME, version, "cutoff", result.week.isoformat())
            if result.decision == "promoted":
                client.set_registered_model_alias(MODEL_NAME, CHAMPION, version)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="compare, but record nothing")
    parser.add_argument("--today", type=date.fromisoformat, help="review as if on this day")
    args = parser.parse_args()
    with connect() as conn:
        review(conn, args.today, args.dry_run).print()


if __name__ == "__main__":
    main()
