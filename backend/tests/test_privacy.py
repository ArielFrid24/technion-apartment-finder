"""Contact details are removed from ad text; prices, sizes and dates are left alone."""

import pytest

from apartments_api.privacy import REMOVED, remove_contacts


@pytest.mark.parametrize(
    "number",
    [
        "0501234567",
        "050-123-4567",
        "050-123-45-67",
        "05-0-1234567",
        "0-5-0-1-2-3-4-5-6-7",
        "050 123 4567",
        "+972-50-123-4567",
        "+972501234567",
        "04-8123456",  # a landline in Haifa
    ],
)
def test_phone_numbers_in_every_shape_seen_are_removed(number):
    assert remove_contacts(f"דירה מקסימה, לפרטים {number} אחרי 17:00") == (
        f"דירה מקסימה, לפרטים {REMOVED} אחרי 17:00"
    )


def test_an_email_address_is_removed():
    assert remove_contacts("write to dana.levi+flat@example.co.il today") == (
        f"write to {REMOVED} today"
    )


@pytest.mark.parametrize(
    "text",
    [
        "3,500 ש״ח לחודש, 75 מ״ר, קומה 3",
        "כניסה ב-01.11.2026",
        "ועד בית 150, ארנונה 400",
        "מספר מודעה 123456789012",  # a long id is not a phone number
        "3 חדרים, 2 שירותים",
    ],
)
def test_ordinary_numbers_are_left_alone(text):
    assert remove_contacts(text) == text


def test_no_description_stays_none():
    assert remove_contacts(None) is None
