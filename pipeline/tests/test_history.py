"""Working out status and history from the runs' evidence, with no database."""

from datetime import UTC, datetime, timedelta

from apartments.history import MISSED_DAYS_TO_GONE, Run, replay

N = MISSED_DAYS_TO_GONE

DAY_1 = datetime(2030, 1, 1, 12, tzinfo=UTC)


def day(n: int) -> datetime:
    return DAY_1 + timedelta(days=n - 1)


def run(n: int, prices: dict, *, complete=True, loaded=(), not_found=()) -> Run:
    return Run(n, day(n), complete, prices, frozenset(loaded), frozenset(not_found))


def status(result, token):
    state = result.states[token]
    return state.status, state.gone_at


def missed(first: int, times: int, prices=None) -> list[Run]:
    """Completed sweeps numbered from first, each seeing only prices (by default nothing)."""
    return [run(first + i, prices or {}) for i in range(times)]


def test_missing_from_enough_completed_sweeps_is_gone_from_the_first():
    result = replay([run(1, {"a": 1, "b": 1}), *missed(2, N, {"a": 1})])
    assert status(result, "b") == ("gone", day(2))
    assert status(result, "a") == ("active", None)


def test_one_miss_fewer_is_not_yet_gone():
    result = replay([run(1, {"b": 1}), *missed(2, N - 1)])
    assert status(result, "b") == ("active", None)


def test_several_sweeps_on_one_day_count_once():
    # Three sweeps within 15 minutes are one day's evidence, not three
    same_day = [
        Run(100 + i, day(N) + timedelta(minutes=5 * i), True, {}, frozenset(), frozenset())
        for i in range(1, 4)
    ]
    runs = [run(1, {"b": 1}), *missed(2, N - 1), *same_day]
    assert status(replay(runs), "b") == ("active", None)
    assert status(replay([*runs, run(N + 1, {})]), "b") == ("gone", day(2))


def test_days_are_counted_in_israel_time():
    # 21:00 and 23:00 UTC are one date in UTC but two in Israel
    late = datetime(2030, 1, N, 21, tzinfo=UTC)
    sweeps = [
        Run(100 + i, late + timedelta(hours=2 * i), True, {}, frozenset(), frozenset())
        for i in range(2)
    ]
    runs = [run(1, {"b": 1}), *missed(2, N - 2), *sweeps]
    assert status(replay(runs), "b") == ("gone", day(2))


def test_a_sweep_that_did_not_complete_is_not_a_miss():
    runs = [run(1, {"b": 1}), *missed(2, N - 1), run(N + 1, {}, complete=False)]
    assert status(replay(runs), "b") == ("active", None)


def test_a_sighting_in_a_sweep_that_did_not_complete_resets_the_count():
    runs = [
        run(1, {"b": 1}),
        *missed(2, N - 1),
        run(N + 1, {"b": 1}, complete=False),
        *missed(N + 2, N - 1),
    ]
    assert status(replay(runs), "b") == ("active", None)


def test_a_listing_gone_for_being_missing_comes_back_when_seen():
    back = N + 2
    result = replay([run(1, {"b": 1}), *missed(2, N), run(back, {"b": 1})])
    assert status(result, "b") == ("active", None)
    assert [(c.run_id, c.new_value) for c in result.changes if c.field == "status"] == [
        (N + 1, "gone"),
        (back, "active"),
    ]


def test_not_found_is_gone_at_once():
    result = replay([run(1, {"a": 1}), run(2, {"a": 1}, not_found={"a"})])
    assert status(result, "a") == ("gone", day(2))


def test_not_found_stays_gone_while_only_the_search_results_still_show_it():
    # The bug this replaced: a stopped run brought a "not found" listing back to life
    runs = [
        run(1, {"a": 1}),
        run(2, {"a": 1}, not_found={"a"}),
        run(3, {"a": 1}, complete=False),
        run(4, {"a": 1}),
    ]
    assert status(replay(runs), "a") == ("gone", day(2))


def test_not_found_comes_back_when_its_page_loads_again():
    runs = [run(1, {"a": 1}), run(2, {"a": 1}, not_found={"a"}), run(3, {"a": 1}, loaded={"a"})]
    assert status(replay(runs), "a") == ("active", None)


def test_price_changes_are_the_history_of_sighted_prices():
    result = replay([run(1, {"a": 3000}), run(2, {"a": 3200}), run(3, {}), run(4, {"a": 3000})])
    prices = [(c.run_id, c.old_value, c.new_value) for c in result.changes if c.field == "price"]
    assert prices == [(2, "3000", "3200"), (4, "3200", "3000")]


def test_a_listing_is_only_followed_from_its_first_sighting():
    result = replay([run(1, {}), run(2, {}), run(3, {"new": 1})])
    assert status(result, "new") == ("active", None)
    assert result.changes == []
