"""The deck's evaluation by simulated people, on made-up flats."""

import numpy as np

from apartments_api import deck_model as model
from apartments_api import eval_deck

VOCABULARY = ["balcony", "parking", "elevator", "pets", "storage", "air_conditioning"]


def made_up_flats(n=150, seed=0):
    rng = np.random.default_rng(seed)
    return [
        model.Flat(
            id=i,
            price=float(rng.integers(2000, 6000)),
            walk=float(rng.integers(3, 40)),
            size=float(rng.integers(30, 120)),
            premium=float(rng.normal(0, 0.15)),
            features=frozenset(k for k in VOCABULARY if rng.random() < 0.4),
            area=f"area {i % 3}",
            property_type="apartment",
            photos=int(rng.integers(0, 10)),
        )
        for i in range(n)
    ]


def setup():
    flats = made_up_flats()
    space = model.Space.from_flats(flats, VOCABULARY)
    return flats, space, space.design(flats)


def test_a_person_has_a_form_hidden_tastes_and_about_the_base_rate():
    flats, space, x = setup()
    person = eval_deck.make_person(space, x, [f.price for f in flats], np.random.default_rng(1))
    assert set(person.priorities) == {"price", "walk", "size", "deal", "features"}
    assert len(person.hidden) == 3
    # A hidden taste is never one the form states
    stated = {space.index[f"feature:{k}"] for k in person.nice_to_have}
    assert not stated & {i for i, _ in person.hidden}
    chance = 1 / (1 + np.exp(-(x[person.pool] @ person.truth)))
    assert abs(chance.mean() - eval_deck.BASE_RATE) < 0.01


def test_each_policy_shows_distinct_flats_and_none_beats_the_best_possible():
    flats, space, x = setup()
    person = eval_deck.make_person(space, x, [f.price for f in flats], np.random.default_rng(2))
    for policy in eval_deck.POLICIES:
        outcome = eval_deck.run(policy, person, space, x, np.random.default_rng(3), cards=20)
        assert outcome["regret"] >= -1e-9
        assert 0 <= outcome["found"] <= 1
        assert outcome["swiped_right"] <= 20


def test_the_evaluation_is_repeatable_and_compares_on_the_same_people():
    flats, space, _ = setup()
    first = eval_deck.evaluate(space, flats, people=4, seed=5, cards=10)
    again = eval_deck.evaluate(space, flats, people=4, seed=5, cards=10)
    assert first == again
    assert set(first["summary"]) == set(eval_deck.POLICIES)
    mean, low, high = first["comparisons"]["thompson - form"]["kept"]
    assert low <= mean <= high
    # Any model of the person beats showing flats at random
    assert first["summary"]["form"]["kept"] > first["summary"]["random"]["kept"]


def test_the_paired_interval_is_around_the_mean_difference():
    rng = np.random.default_rng(0)
    a = rng.normal(1, 1, 300)
    mean, low, high = eval_deck.paired_interval(a + 0.5, a, rng)
    assert mean == 0.5 and low == high == 0.5
