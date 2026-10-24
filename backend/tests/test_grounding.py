"""Every number in an answer must come from a tool result or the conversation."""

from apartments_api.grounding import numbers_in, ungrounded_numbers

TOOL_RESULT = '{"id": 1234, "price": 3500, "walk_minutes": 12.4, "effect_pct": -3.2, "entrance_date": "2026-11-01"}'


def known() -> set[float]:
    return numbers_in(TOOL_RESULT) | numbers_in("something under 4,000 please")


def test_numbers_are_read_with_or_without_thousands_separators():
    assert numbers_in("3,500 or 3500 or 12.5 shekels") == {3500.0, 12.5}


def test_numbers_from_the_sources_pass():
    answer = "Listing 1234 asks 3,500 a month, a 12 minute walk, 3% below similar flats."
    assert ungrounded_numbers(answer, known()) == []


def test_a_number_the_student_wrote_passes():
    assert ungrounded_numbers("All are under 4,000.", known()) == []


def test_an_invented_price_or_time_is_caught():
    answer = "It asks 3,200 a month and is a 7.5 minute walk, 45 metres from a park."
    assert ungrounded_numbers(answer, known()) == ["3,200", "7.5", "45"]


def test_small_counts_are_always_allowed():
    assert ungrounded_numbers("Here are 3 flats with 2 rooms on floor 4.", set()) == []


def test_dates_from_a_tool_result_pass():
    assert ungrounded_numbers("Free from 01.11.2026", known()) == []


def test_hebrew_text_is_checked_the_same_way():
    assert ungrounded_numbers("הדירה ב-3,500 ש״ח, 12 דקות הליכה", known()) == []
    assert ungrounded_numbers("הדירה ב-2,900 ש״ח", known()) == ["2,900"]
