"""The taste model of the swipe deck, on made-up flats with no database."""

import numpy as np

from apartments_api import deck_model as model

VOCABULARY = ["balcony", "elevator"]


def flat(i, price=3000.0, walk=15.0, features=(), area="A"):
    return model.Flat(i, price, walk, 60.0, 0.0, frozenset(features), area, "apartment", 5)


def space(n=40):
    flats = [flat(i, price=2000 + 50 * i, walk=5 + i) for i in range(n)]
    return model.Space.from_flats(flats, VOCABULARY)


def test_percentile_is_the_share_of_the_reference_beaten():
    assert model.percentile([10, 20, 30, None], [10, 20, 30], True) == [1 / 6, 0.5, 5 / 6, 0.5]
    assert model.percentile([10], [10, 20, 30], False) == [5 / 6]


def test_the_prior_comes_from_the_form():
    s = space()
    belief = model.prior(s, {"price": 3, "walk": 0, "features": 2}, ["balcony"])
    weights = dict(zip(s.columns, belief.mean, strict=True))
    assert weights["aspect:price"] == 3 * model.ASPECT_STRENGTH
    assert weights["aspect:walk"] == 0
    assert weights["feature:balcony"] == 2 * model.NICE_STRENGTH
    assert weights["feature:elevator"] == 0  # never mentioned: starts at no effect


def test_fitting_moves_a_weight_and_makes_it_surer():
    s = space()
    start = model.prior(s, {}, [])
    history = [model.Swiped(flat(i, features=["elevator"]), True) for i in range(8)]
    history += [model.Swiped(flat(100 + i), False) for i in range(8)]
    belief = model.fit(start, *model.observations(s, history))
    i = s.index["feature:elevator"]
    assert belief.mean[i] > 1.0
    assert belief.cov[i, i] < start.cov[i, i]


def test_a_reason_pins_the_dislike_on_the_part_it_names():
    s = space()
    x, y, w = model.observations(s, [model.Swiped(flat(1, features=["balcony"]), False, "price")])
    assert len(x) == 2 and list(w) == [1.0, model.REASON_WEIGHT] and list(y) == [0, 0]
    blamed = {s.columns[i] for i in np.flatnonzero(x[1])}
    assert blamed <= {"aspect:price", "aspect:deal"} and "aspect:price" in blamed


def test_a_reason_the_model_cannot_see_adds_nothing():
    s = space()
    x, _, _ = model.observations(s, [model.Swiped(flat(1), False, "looks")])
    assert len(x) == 1


def test_a_sure_belief_always_picks_the_best_and_does_not_explore():
    s = space()
    belief = model.prior(s, {"price": 3}, [])
    sure = model.Gaussian(belief.mean, belief.cov * 1e-9)
    x = s.design([flat(1, price=4000), flat(2, price=2000), flat(3, price=3000)])
    picks = model.thompson(sure, x, 3, np.random.default_rng(0))
    assert [p.row for p in picks] == [1, 2, 0]
    assert picks[0].propensity == 1.0 and not picks[0].exploring


def test_an_unsure_belief_spreads_its_picks():
    # Flats that differ in several ways, as real ones do
    rng = np.random.default_rng(1)
    flats = [
        flat(
            i,
            price=float(rng.integers(2000, 5000)),
            walk=float(rng.integers(3, 40)),
            features=[k for k in VOCABULARY if rng.random() < 0.5],
        )
        for i in range(30)
    ]
    s = space()
    unsure = model.prior(s, {}, [])
    x = s.design(flats)
    firsts = {
        model.thompson(unsure, x, 1, np.random.default_rng(seed))[0].row for seed in range(30)
    }
    assert len(firsts) >= 4
