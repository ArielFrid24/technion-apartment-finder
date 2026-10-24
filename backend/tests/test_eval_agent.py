"""The evaluation's comparison of forms: equal meaning scores equal, real differences do not."""

from apartments_api.eval_agent import bootstrap_interval, compare


def test_list_order_and_number_types_do_not_matter():
    expected = {"features": ["parking", "elevator"], "price": {"max": 4000}}
    predicted = {"features": ["elevator", "parking"], "price": {"max": 4000.0}}
    assert compare(expected, predicted)["exact"]


def test_a_missing_or_extra_field_is_caught():
    expected = {"walk": {"max_minutes": 15}, "features": ["parking"]}
    missing = compare(expected, {"walk": {"max_minutes": 15}})
    assert not missing["exact"]
    assert (missing["fields_right"], missing["fields_expected"]) == (1, 2)
    extra = compare(expected, {**expected, "rooms": {"min": 2}})
    assert not extra["exact"] and extra["wrong_fields"] == ["rooms"]


def test_a_different_radius_or_kind_nearby_is_wrong():
    expected = {"nearby": [{"kinds": [{"key": "shop", "value": "supermarket"}], "within_m": 400}]}
    assert not compare(expected, {"nearby": [{**expected["nearby"][0], "within_m": 500}]})["exact"]
    kinds = [{"key": "shop", "value": "convenience"}]
    assert not compare(expected, {"nearby": [{"kinds": kinds, "within_m": 400}]})["exact"]


def test_sort_counts_only_when_the_case_asks_for_an_order():
    assert compare({"price": {"max": 3000}}, {"price": {"max": 3000}, "sort": "walk"})["exact"]
    assert not compare({"sort": "newest"}, {"sort": "price"})["exact"]


def test_no_search_matches_an_empty_expected_form():
    assert compare({}, None)["exact"]
    assert not compare({"walk": {"max_minutes": 15}}, None)["exact"]


def test_the_interval_contains_the_mean():
    values = [1.0] * 30 + [0.0] * 10
    low, high = bootstrap_interval(values)
    assert low < 0.75 < high
