"""Give every active whole flat a fair-price range, a deal flag and its main reasons.

The models are the ones in price.py. One subtlety decides how they are applied:

A flat the model learned from must not be judged by that same model. A model that has seen a
flat's asking price leans towards it, so the flat would look fairly priced more often than it
should. So each priced flat is judged by a model trained without its building (the same
five-way split by building used to score the models). Flats that are not in the training data,
such as ads with no price, are judged by a model trained on everything. All of these together
are one PriceBundle: the unit the model registry (price_registry.py) stores and makes live.

Then:
  - below the range  -> good_deal
  - inside it        -> fair
  - above it         -> expensive
  - no asking price  -> no flag, but still a range

The reasons are the three largest SHAP contributions of the middle estimate, as percentages.
The longitude and latitude are added together as one reason, "location".

Usage: uv run python -m apartments.models.price_estimates
"""

from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd
import psycopg
import shap
from psycopg.types.json import Jsonb
from sklearn.model_selection import GroupKFold

from apartments.db import connect
from apartments.models.price import (
    ESTIMATED,
    Prepared,
    PriceRange,
    Trees,
    add_features,
    load_listings,
)

MODEL_VERSION = "price-1"
FOLDS = 5
REASONS = 3


def deal(price: float | None, low: float, high: float) -> str | None:
    if price is None or pd.isna(price):
        return None
    if price < low:
        return "good_deal"
    if price > high:
        return "expensive"
    return "fair"


def _reasons(explainer: shap.TreeExplainer, x: pd.DataFrame) -> list[list[dict]]:
    """The largest contributions to each prediction, with the value behind each."""
    values = pd.DataFrame(explainer.shap_values(x), columns=x.columns, index=x.index)
    values["location"] = values.pop("lat") + values.pop("lon")
    out = []
    for index, row in values.iterrows():
        top = row.abs().sort_values(ascending=False).head(REASONS).index
        reasons = []
        for feature in top:
            if feature == "location":
                value = None
            else:
                raw = x.at[index, feature]
                value = None if pd.isna(raw) else (raw if isinstance(raw, str) else float(raw))
            effect = float(np.expm1(row[feature]) * 100)
            reasons.append({"feature": feature, "value": value, "effect_pct": round(effect, 1)})
        out.append(reasons)
    return out


@dataclass
class Fitted:
    """One fitted pair: the range model and the middle model, from the same rows."""

    price_range: PriceRange
    middle: Trees

    @classmethod
    def fit(cls, train: Prepared, rows) -> "Fitted":
        frame, target, groups = (
            train.frame.iloc[rows],
            train.target.iloc[rows],
            train.groups.iloc[rows],
        )
        return cls(
            PriceRange(train.binary).fit(frame, target, groups),
            Trees(train.binary).fit(frame, target),
        )

    def judge(self, judged: Prepared) -> pd.DataFrame:
        lower, upper = self.price_range.predict(judged.frame)
        mid = self.middle.predict(judged.frame)
        low, high = np.exp(lower), np.exp(upper)
        return pd.DataFrame(
            {
                "listing_id": judged.frame["id"].to_numpy(),
                "low": low,
                # The middle comes from a different model, so keep it inside the range
                "mid": np.clip(np.exp(mid), low, high),
                "high": high,
                "price": judged.frame["price"].to_numpy(),
            }
        )


@dataclass
class PriceBundle:
    """Everything needed to estimate any flat: one fitted pair per fold, and one on all rows.

    A flat the bundle learned from is judged by the fold that never saw its building; any
    other flat, by the pair trained on everything. This is what the registry stores as one
    model version.
    """

    common: list[str]  # the neighbourhoods kept by name, from the training data
    binary: list[str]
    folds: list[Fitted]
    fold_of: dict[int, int]  # listing id -> the fold that held its building out
    everything: Fitted
    cutoff: datetime | None = None  # trained on flats first seen before this
    training_rows: int = 0

    def prepare(self, frame: pd.DataFrame) -> Prepared:
        return add_features(frame, common=self.common)

    def estimate(self, targets: Prepared, reasons: bool = True) -> pd.DataFrame:
        fold = targets.frame["id"].map(self.fold_of)
        parts = []
        for number, fitted in [*enumerate(self.folds), (None, self.everything)]:
            mask = (fold.isna() if number is None else fold == number).to_numpy()
            if not mask.any():
                continue
            judged = _subset(targets, mask)
            part = fitted.judge(judged)
            if reasons:
                explainer = shap.TreeExplainer(fitted.middle.model)
                part["reasons"] = _reasons(explainer, fitted.middle._x(judged.frame))
            parts.append(part)
        result = pd.concat(parts, ignore_index=True)
        result["deal"] = [
            deal(p, lo, hi)
            for p, lo, hi in zip(result["price"], result["low"], result["high"], strict=True)
        ]
        return result


def fit_bundle(train: Prepared, cutoff: datetime | None = None) -> PriceBundle:
    """Fit every pair a bundle holds, on the training flats given."""
    folds, fold_of = [], {}
    splits = GroupKFold(n_splits=FOLDS).split(train.frame, train.target, train.groups)
    for number, (fit_rows, held_out) in enumerate(splits):
        folds.append(Fitted.fit(train, fit_rows))
        fold_of.update({int(i): number for i in train.frame["id"].iloc[held_out]})
    everything = Fitted.fit(train, np.arange(len(train.frame)))
    return PriceBundle(
        train.common, train.binary, folds, fold_of, everything, cutoff, len(train.frame)
    )


def estimate(conn: psycopg.Connection, bundle: PriceBundle | None = None) -> pd.DataFrame:
    """The estimates for every active whole flat, as a table.

    With no bundle given, one is trained on all the data now (the demo data, and a machine
    with no live model yet).
    """
    if bundle is None:
        bundle = fit_bundle(add_features(load_listings(conn)))
    return bundle.estimate(bundle.prepare(load_listings(conn, ESTIMATED)))


def _subset(prepared: Prepared, mask) -> Prepared:
    return Prepared(
        prepared.frame[mask],
        prepared.target[mask],
        prepared.groups[mask],
        prepared.binary,
        prepared.common,
    )


def store(conn: psycopg.Connection, estimates: pd.DataFrame, version: str = MODEL_VERSION) -> None:
    """Replace the stored estimates. version names the model that made them."""
    conn.execute("TRUNCATE price_estimates")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO price_estimates "
            "(listing_id, model_version, low, mid, high, deal, reasons) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    int(row.listing_id),
                    version,
                    int(round(row.low, -1)),
                    int(round(row.mid, -1)),
                    int(round(row.high, -1)),
                    # pandas stores a missing flag as NaN, which is not a valid value here
                    row.deal if isinstance(row.deal, str) else None,
                    Jsonb(row.reasons),
                )
                for row in estimates.itertuples()
            ],
        )


def main() -> None:
    with connect() as conn:
        estimates = estimate(conn)
        store(conn, estimates)
    flags = estimates["deal"].value_counts(dropna=False)
    print(f"price estimates stored for {len(estimates)} flats: {flags.to_dict()}")


if __name__ == "__main__":
    main()
