"""The fair-price model's building blocks, tested on small made-up data."""

import numpy as np
import pandas as pd

from apartments.models.price import (
    PLACE_COUNTS,
    MedianBaseline,
    PriceRange,
    add_features,
    building_key,
    scores,
)


def listings(n: int = 300, seed: int = 0) -> pd.DataFrame:
    """Made-up flats whose rent rises with size, with noise, in a few neighbourhoods."""
    rng = np.random.default_rng(seed)
    size = rng.uniform(30, 120, n)
    frame = pd.DataFrame(
        {
            "id": range(n),
            "price": np.round(np.exp(6.5 + 0.012 * size + rng.normal(0, 0.15, n))),
            "rooms": np.clip(np.round(size / 25), 1, 5),
            "size_sqm": size,
            "floor": rng.integers(0, 8, n),
            "building_floors": 8,
            "property_type": "apartment",
            "neighborhood": rng.choice(["A", "B", "C", "rare"], n, p=[0.4, 0.3, 0.29, 0.01]),
            "city": "חיפה",
            "advertiser_type": rng.choice(["private", "agency"], n),
            "location_precision": "exact",
            "street": [f"street {i // 2}" for i in range(n)],  # two listings per building
            "house_number": "1",
            "lat": 32.78 + rng.normal(0, 0.01, n),
            "lon": 35.02 + rng.normal(0, 0.01, n),
            "walk_minutes": rng.uniform(5, 60, n),
            "climb_m": rng.uniform(0, 150, n),
            "descent_m": rng.uniform(0, 150, n),
            "mentions_elevator": rng.integers(0, 2, n),
        }
    )
    for name in PLACE_COUNTS:
        frame[name] = rng.integers(0, 5, n)
    return frame


def test_a_building_is_its_address_or_else_its_map_point():
    frame = pd.DataFrame(
        {
            "street": ["הגליל", "הגליל", None],
            "house_number": ["12", "12", None],
            "lat": [32.0, 32.1, 32.12345],
            "lon": [35.0, 35.1, 35.06789],
        }
    )
    keys = building_key(frame)
    assert keys[0] == keys[1]  # same address, whatever the map point says
    assert keys[2] == "32.1234,35.0679"


def test_rare_and_missing_neighbourhoods_are_grouped():
    frame = listings()
    frame.loc[0, "neighborhood"] = None
    prepared = add_features(frame)
    groups = set(prepared.frame["neighbourhood_group"])
    assert {"A", "B", "C"} <= groups
    assert "rare" not in groups and "other" in groups
    assert prepared.frame.loc[0, "neighbourhood_group"] == "unknown"


def test_the_target_is_the_log_of_the_rent():
    prepared = add_features(listings())
    assert np.allclose(np.exp(prepared.target), prepared.frame["price"])


def test_mentioned_features_and_location_precision_are_binary_columns():
    prepared = add_features(listings())
    assert "mentions_elevator" in prepared.binary
    assert "street_level_location" in prepared.binary


def test_the_baseline_falls_back_when_a_combination_was_never_seen():
    frame = add_features(listings()).frame
    target = np.log(frame["price"])
    model = MedianBaseline().fit(frame, target)
    unseen = frame.iloc[[0]].copy()
    unseen["neighbourhood_group"] = "nowhere"
    assert model.predict(unseen)[0] == model.by_rooms[round(unseen["rooms"].iloc[0])]
    unseen["rooms"] = 99
    assert model.predict(unseen)[0] == model.overall


def test_perfect_predictions_score_zero_error():
    target = pd.Series(np.log([2000.0, 3000.0, 4000.0]))
    result = scores(target, target.to_numpy())
    assert result["mae_shekels"] == 0
    assert result["r2_log"] == 1


def test_a_calibrated_range_covers_about_the_share_asked_for():
    train = add_features(listings(600, seed=1))
    test = add_features(listings(400, seed=2))
    model = PriceRange(train.binary, 0.1, 0.9).fit(train.frame, train.target, train.groups)
    lower, upper = model.predict(test.frame)
    coverage = ((test.target >= lower) & (test.target <= upper)).mean()
    assert 0.7 < coverage < 0.92
    raw_lower, raw_upper = model.predict(test.frame, calibrated=False)
    assert (upper - lower).mean() != (raw_upper - raw_lower).mean()
