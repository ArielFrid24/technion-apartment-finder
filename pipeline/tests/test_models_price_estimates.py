"""Turning a price range into a deal flag."""

import math

from apartments.models.price_estimates import deal


def test_below_the_range_is_a_good_deal():
    assert deal(2000, low=2500, high=3500) == "good_deal"


def test_inside_the_range_is_fair_including_its_ends():
    assert deal(2500, low=2500, high=3500) == "fair"
    assert deal(3000, low=2500, high=3500) == "fair"
    assert deal(3500, low=2500, high=3500) == "fair"


def test_above_the_range_is_expensive():
    assert deal(4000, low=2500, high=3500) == "expensive"


def test_no_asking_price_gets_no_flag():
    assert deal(None, low=2500, high=3500) is None
    assert deal(math.nan, low=2500, high=3500) is None
