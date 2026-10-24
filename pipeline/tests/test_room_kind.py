"""Telling a whole flat from a room: the rules, and what the model is shown."""

from pathlib import Path

from apartments import privacy
from apartments.models.room_kind import Ad, model_prompt, phrase_rule, price_rule


def ad(price, rooms, text=""):
    return Ad(price=price, rooms=rooms, size_sqm=70, description=text)


def test_one_or_two_rooms_is_always_a_whole_flat():
    # Ariel's rule: at most one bedroom, so nothing to share
    assert price_rule(ad(700, 2)) == "W"
    assert phrase_rule(ad(1900, 2, "שכר דירה 1900 לשותף")) == "W"


def test_a_low_price_per_room_is_a_room():
    assert price_rule(ad(1400, 4)) == "R"  # 350 a room
    assert price_rule(ad(4200, 4)) == "W"


def test_suiting_roommates_is_not_a_room_but_a_room_phrase_is():
    assert phrase_rule(ad(4500, 4, "דירה מתאימה לשותפים")) == "W"
    assert phrase_rule(ad(4500, 4, "חדר בדירת שותפים")) == "R"


def test_the_model_never_sees_a_phone_number():
    prompt = model_prompt(ad(3000, 3, "לפרטים 050-123-4567"))
    assert "050" not in prompt and privacy.REMOVED in prompt


def test_the_contact_rules_match_the_agents():
    backend = Path(__file__).parents[2] / "backend" / "src" / "apartments_api" / "privacy.py"
    text = backend.read_text(encoding="utf-8")
    assert privacy.PHONE.pattern in text and privacy.EMAIL.pattern in text
