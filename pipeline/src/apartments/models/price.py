"""The fair-price model: what a flat would usually rent for, as a range, with reasons.

The steps, each used by the notebook in pipeline/notebooks/price_model.ipynb:
  1. load_listings   one row per priced whole flat, with its location features
  2. add_features    the columns the models use
  3. three models, simplest first: a median baseline, a linear model, gradient-boosted trees
  4. cross_validate  scored with the data split by building, so near-copies of one ad never
                     sit on both sides of the split

The target is the logarithm of the monthly rent. Rents are skewed and errors scale with the
price, and effects on a logarithm read as percentages.

Usage: uv run python -m apartments.models.price     (prints the comparison)
"""

from dataclasses import dataclass
from datetime import datetime

import lightgbm as lgb
import numpy as np
import pandas as pd
import psycopg
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold, GroupShuffleSplit, KFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from apartments.db import connect

# Kinds of place counted around each flat, and the radius in metres. A modelling choice:
# everyday places that plausibly move rents.
PLACE_COUNTS = {
    "supermarkets_400m": ("shop", "supermarket", 400),
    "bus_stops_300m": ("highway", "bus_stop", 300),
    "parks_400m": ("leisure", "park", 400),
    "cafes_restaurants_400m": ("amenity", "cafe", 400),
}
# A neighbourhood with fewer listings than this is grouped as "other"
MIN_NEIGHBOURHOOD_SIZE = 20
SEED = 7

LISTINGS = """
    SELECT l.id, l.status, l.first_seen_at,
           CASE WHEN later.found THEN NULLIF(later.old_value, '')::int ELSE l.price END AS price,
           l.rooms::float AS rooms, l.size_sqm, l.floor,
           l.building_floors, l.property_type, l.neighborhood, l.city, l.advertiser_type,
           l.location_precision, l.features, l.street, l.house_number,
           ST_X(l.location::geometry) AS lon, ST_Y(l.location::geometry) AS lat,
           w.walk_minutes, w.climb_m, w.descent_m
           {place_columns}
    FROM listings l
    LEFT JOIN LATERAL (
        SELECT walk_minutes::float, climb_m, descent_m
        FROM listing_walks
        WHERE listing_id = l.id AND walk_minutes IS NOT NULL
        ORDER BY walk_minutes
        LIMIT 1
    ) w ON TRUE
    -- The price as it stood at as_of: the old value of the first change after it, if any
    LEFT JOIN LATERAL (
        SELECT true AS found, old_value
        FROM listing_history
        WHERE listing_id = l.id AND field = 'price' AND changed_at >= %(as_of)s
        ORDER BY changed_at
        LIMIT 1
    ) later ON TRUE
    WHERE {where}
      AND l.first_seen_at >= %(seen_from)s AND l.first_seen_at < %(seen_before)s
    ORDER BY l.id
"""
# The flats a model learns from: priced whole flats, active or gone. Gone listings are kept,
# since their asking price is as informative as a current one. Sublets and listings whose
# price is per roommate or impossible are left out.
TRAINING = """l.price IS NOT NULL
      AND l.rental_type = 'whole'
      AND l.property_type <> 'sublet'
      AND NOT l.quality_flags && ARRAY['price_per_room_low', 'price_out_of_range']"""
# The flats that get an estimate: active whole flats, with or without a price
ESTIMATED = """l.status = 'active'
      AND l.rental_type = 'whole'
      AND l.property_type <> 'sublet'
      AND NOT 'price_per_room_low' = ANY(l.quality_flags)"""
PLACE_COLUMN = """,
           (SELECT count(*) FROM places p
            WHERE p.kind_key = '{key}' AND p.kind_value = '{value}'
              AND ST_DWithin(p.geom, l.location, {metres})) AS {name}"""


def load_listings(
    conn: psycopg.Connection,
    where: str = TRAINING,
    *,
    as_of: datetime | None = None,
    seen_from: datetime | None = None,
    seen_before: datetime | None = None,
) -> pd.DataFrame:
    """One row per flat chosen by `where`, with its walk and nearby places.

    For testing a model on later data: as_of takes each price as it stood then, and seen_from
    and seen_before keep only the flats first seen in that window.
    """
    place_columns = "".join(
        PLACE_COLUMN.format(key=key, value=value, metres=metres, name=name)
        for name, (key, value, metres) in PLACE_COUNTS.items()
    )
    feature_keys = [row[0] for row in conn.execute("SELECT key FROM features ORDER BY key")]
    cursor = conn.execute(
        LISTINGS.format(place_columns=place_columns, where=where),
        {
            "as_of": as_of or "infinity",
            "seen_from": seen_from or "-infinity",
            "seen_before": seen_before or "infinity",
        },
    )
    frame = pd.DataFrame(cursor.fetchall(), columns=[c.name for c in cursor.description])
    if where == TRAINING:
        # A flat priced now may have had no price, or a placeholder 0, at as_of
        frame = frame[frame["price"].fillna(0) > 0].reset_index(drop=True)
    # One 0/1 column per vocabulary feature: 1 when the ad mentions it. 0 means "not
    # mentioned", never "the flat does not have it".
    for key in feature_keys:
        frame[f"mentions_{key}"] = frame["features"].map(
            lambda f, k=key: int(bool((f or {}).get(k)))
        )
    return frame.drop(columns=["features"])


def building_key(frame: pd.DataFrame) -> pd.Series:
    """Which building each listing is in, for splitting the data.

    The street and house number when the ad gives them; otherwise the map point, which for
    an ad without a house number is a point on its street.
    """
    by_address = frame["street"].fillna("") + " " + frame["house_number"].fillna("")
    by_point = frame["lat"].round(4).astype(str) + "," + frame["lon"].round(4).astype(str)
    has_address = frame["street"].notna() & frame["house_number"].notna()
    return by_address.where(has_address, by_point)


NUMERIC = [
    "rooms",
    "size_sqm",
    "floor",
    "building_floors",
    "walk_minutes",
    "climb_m",
    "descent_m",
    "lat",
    "lon",
    *PLACE_COUNTS,
]
CATEGORICAL = ["property_type", "neighbourhood_group", "city", "advertiser_type"]


@dataclass
class Prepared:
    frame: pd.DataFrame  # the listings with every model column added
    target: pd.Series  # the logarithm of the monthly rent
    groups: pd.Series  # the building of each listing
    binary: list[str]  # the 0/1 columns
    common: list[str]  # the neighbourhoods kept by name; the rest are "other"


def add_features(frame: pd.DataFrame, common: list[str] | None = None) -> Prepared:
    """Add the columns the models use.

    common is the list of neighbourhoods kept by name. It is worked out from the data unless
    given; flats to be estimated must use the list of the data the model learned from.
    """
    frame = frame.copy()
    if common is None:
        counts = frame["neighborhood"].value_counts()
        common = sorted(counts[counts >= MIN_NEIGHBOURHOOD_SIZE].index)
    frame["neighbourhood_group"] = np.where(
        frame["neighborhood"].isna(),
        "unknown",
        np.where(frame["neighborhood"].isin(common), frame["neighborhood"], "other"),
    )
    frame["street_level_location"] = (frame["location_precision"] == "street").astype(int)
    binary = [c for c in frame.columns if c.startswith("mentions_")] + ["street_level_location"]
    for column in CATEGORICAL:
        frame[column] = frame[column].fillna("unknown").astype(str)
    target = np.log(frame["price"].astype(float))
    return Prepared(frame, target, building_key(frame), binary, list(common))


# --- the three models -------------------------------------------------------------------


class MedianBaseline:
    """The median rent of flats with the same room count in the same neighbourhood.

    Falls back to the same room count anywhere, then to the overall median.
    """

    def fit(self, frame: pd.DataFrame, target: pd.Series) -> "MedianBaseline":
        data = pd.DataFrame(
            {"rooms": frame["rooms"].round(), "hood": frame["neighbourhood_group"], "y": target}
        )
        self.by_both = data.groupby(["hood", "rooms"])["y"].median()
        self.by_rooms = data.groupby("rooms")["y"].median()
        self.overall = float(np.median(target))
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        out = []
        for hood, rooms in zip(frame["neighbourhood_group"], frame["rooms"].round(), strict=True):
            out.append(self.by_both.get((hood, rooms), self.by_rooms.get(rooms, self.overall)))
        return np.array(out, dtype=float)


def linear_model(binary: list[str]):
    """Ridge regression. Missing numbers are filled with the median and flagged."""
    columns = ColumnTransformer(
        [
            (
                "numbers",
                make_pipeline(
                    SimpleImputer(strategy="median", add_indicator=True), StandardScaler()
                ),
                NUMERIC,
            ),
            ("categories", OneHotEncoder(handle_unknown="ignore", min_frequency=5), CATEGORICAL),
            ("flags", "passthrough", binary),
        ]
    )
    return make_pipeline(columns, Ridge(alpha=3.0))


LGBM_PARAMETERS = {
    "n_estimators": 500,
    "learning_rate": 0.03,
    "num_leaves": 31,
    "min_child_samples": 20,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "random_state": SEED,
    "verbose": -1,
}


class Trees:
    """Gradient-boosted trees (LightGBM). With alpha, a quantile model instead of the median."""

    def __init__(self, binary: list[str], alpha: float | None = None):
        self.columns = NUMERIC + CATEGORICAL + binary
        objective = {"objective": "quantile", "alpha": alpha} if alpha else {}
        self.model = lgb.LGBMRegressor(**LGBM_PARAMETERS, **objective)

    def _x(self, frame: pd.DataFrame) -> pd.DataFrame:
        x = frame[self.columns].copy()
        for column in CATEGORICAL:
            x[column] = x[column].astype("category")
        return x

    def fit(self, frame: pd.DataFrame, target: pd.Series) -> "Trees":
        self.model.fit(self._x(frame), target)
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        x = self._x(frame)
        # The categories must be the ones seen in training. A value never seen in training
        # becomes missing, explicitly: pandas will stop doing that silently
        for column in CATEGORICAL:
            seen = self.model.booster_.pandas_categorical[CATEGORICAL.index(column)]
            values = x[column].astype(object)
            x[column] = pd.Categorical(values.where(values.isin(seen)), categories=seen)
        return self.model.predict(x)


def make_model(name: str, binary: list[str]):
    return {
        "baseline": MedianBaseline,
        "linear": lambda: linear_model(binary),
        "trees": lambda: Trees(binary),
    }[name]()


# --- scoring ----------------------------------------------------------------------------


def scores(target: pd.Series, predicted: np.ndarray) -> dict[str, float]:
    """Errors on the shekel scale, and the share of variation explained on the log scale."""
    actual, guess = np.exp(target), np.exp(predicted)
    errors = np.abs(guess - actual)
    residual = ((target - predicted) ** 2).sum()
    total = ((target - target.mean()) ** 2).sum()
    return {
        "mae_shekels": float(errors.mean()),
        "median_error_percent": float(np.median(errors / actual) * 100),
        "r2_log": float(1 - residual / total),
    }


def splitter(by_building: bool, folds: int = 5):
    return (
        GroupKFold(n_splits=folds) if by_building else KFold(folds, shuffle=True, random_state=SEED)
    )


def cross_validate(
    prepared: Prepared, name: str, *, by_building: bool = True, folds: int = 5
) -> tuple[dict[str, float], np.ndarray]:
    """Out-of-fold predictions for every listing, and their scores."""
    frame, target = prepared.frame, prepared.target
    predicted = np.zeros(len(frame))
    for train, test in splitter(by_building, folds).split(frame, target, prepared.groups):
        model = make_model(name, prepared.binary).fit(frame.iloc[train], target.iloc[train])
        predicted[test] = model.predict(frame.iloc[test])
    return scores(target, predicted), predicted


class PriceRange:
    """A predicted range for the rent: two quantile models, widened by conformal calibration.

    Quantile models alone tend to give ranges that are too narrow: on our data the 10th to
    90th percentile models contained only about 60% of held-out prices, not 80%. Conformal
    calibration fixes this with data the models never saw. Part of the training data is held
    back; on it we measure how far outside its range each price falls, and widen every
    range by the amount that brings the held-back prices to the coverage asked for. The
    guarantee holds whatever the models get wrong, as long as new flats resemble old ones.
    """

    def __init__(self, binary: list[str], low: float = 0.1, high: float = 0.9):
        self.binary, self.low, self.high = binary, low, high
        self.widen = 0.0

    def fit(self, frame: pd.DataFrame, target: pd.Series, groups: pd.Series) -> "PriceRange":
        # Hold back a fifth of the buildings for calibration
        fit_part, calibration = next(
            GroupShuffleSplit(n_splits=1, test_size=0.2, random_state=SEED).split(
                frame, target, groups
            )
        )
        self.lower = Trees(self.binary, self.low).fit(frame.iloc[fit_part], target.iloc[fit_part])
        self.upper = Trees(self.binary, self.high).fit(frame.iloc[fit_part], target.iloc[fit_part])
        held_back = frame.iloc[calibration]
        actual = target.iloc[calibration].to_numpy()
        # How far each held-back price falls outside its range (negative when inside)
        outside = np.maximum(
            self.lower.predict(held_back) - actual, actual - self.upper.predict(held_back)
        )
        n = len(outside)
        level = min(1.0, np.ceil((n + 1) * (self.high - self.low)) / n)
        self.widen = float(np.quantile(outside, level))
        return self

    def predict(
        self, frame: pd.DataFrame, calibrated: bool = True
    ) -> tuple[np.ndarray, np.ndarray]:
        """The range on the log scale: (lower, upper)."""
        widen = self.widen if calibrated else 0.0
        return self.lower.predict(frame) - widen, self.upper.predict(frame) + widen


def cross_validate_range(
    prepared: Prepared, low: float = 0.1, high: float = 0.9, folds: int = 5
) -> dict[str, dict[str, float]]:
    """How often a flat's asking price falls inside its predicted range, out of fold,
    before and after calibration."""
    frame, target = prepared.frame, prepared.target
    bounds = {name: (np.zeros(len(frame)), np.zeros(len(frame))) for name in ("raw", "calibrated")}
    for train, test in splitter(True, folds).split(frame, target, prepared.groups):
        model = PriceRange(prepared.binary, low, high).fit(
            frame.iloc[train], target.iloc[train], prepared.groups.iloc[train]
        )
        for name, calibrated in (("raw", False), ("calibrated", True)):
            lower, upper = model.predict(frame.iloc[test], calibrated=calibrated)
            bounds[name][0][test], bounds[name][1][test] = lower, upper
    report = {}
    for name, (lower, upper) in bounds.items():
        report[name] = {
            "coverage_percent": float(((target >= lower) & (target <= upper)).mean() * 100),
            "target_percent": (high - low) * 100,
            "median_width_shekels": float(np.median(np.exp(upper) - np.exp(lower))),
            "below_range_percent": float((target < lower).mean() * 100),
            "above_range_percent": float((target > upper).mean() * 100),
        }
    return report


def main() -> None:
    with connect() as conn:
        prepared = add_features(load_listings(conn))
    print(
        f"{len(prepared.frame)} flats in {prepared.groups.nunique()} buildings; "
        f"median rent {prepared.frame['price'].median():.0f}"
    )
    for name in ("baseline", "linear", "trees"):
        for by_building in (True, False):
            result, _ = cross_validate(prepared, name, by_building=by_building)
            split = "by building" if by_building else "at random  "
            print(
                f"{name:9} split {split}: MAE {result['mae_shekels']:6.0f} shekels, "
                f"median error {result['median_error_percent']:4.1f}%, R2 {result['r2_log']:.3f}"
            )
    for name, result in cross_validate_range(prepared).items():
        print(f"price range, {name}:", {k: round(v, 1) for k, v in result.items()})


if __name__ == "__main__":
    main()
