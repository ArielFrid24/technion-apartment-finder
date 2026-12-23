"""The swipe deck, on made-up listings in a city that does not exist.

As in test_search, everything is added inside a transaction that is rolled back, and every
deck is limited to the test city, so the real data and real swipes are left alone.
"""

import numpy as np
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from test_search import CITY, add_listing, conn  # noqa: F401  (conn is a fixture)

from apartments_api.db import get_conn, get_log_conn
from apartments_api.deck import DeckRequest, build_deck, goodness
from apartments_api.main import app

PRICE_ONLY = {"price": 3, "walk": 0, "size": 0, "deal": 0, "features": 0}
SIZE_ONLY = {"price": 0, "walk": 0, "size": 3, "deal": 0, "features": 0}


def deck(conn, priorities=None, **form):  # noqa: F811
    """The fixed order of stage 1: what the learning order is judged against."""
    request = {"must": {"cities": [CITY]}, "policy": "fixed"} | form
    if priorities:
        request["priorities"] = priorities
    return build_deck(conn, DeckRequest.model_validate(request))


def order(result) -> list[int]:
    return [card.id for card in result.cards]


@pytest.fixture
def client(conn):  # noqa: F811
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_log_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def swipe(client, listing, decision="right", **extra):
    body = {
        "listing_id": listing,
        "decision": decision,
        "policy": "fixed-1",
        "preferences": {"must": {"cities": [CITY]}},
    } | extra
    return client.post("/api/swipes", json=body)


def test_goodness_is_the_share_of_others_beaten():
    assert goodness([10, 20, 30], higher_is_better=True) == [0.0, 0.5, 1.0]
    assert goodness([10, 20, 30], higher_is_better=False) == [1.0, 0.5, 0.0]


def test_goodness_gives_ties_the_same_value_and_unknowns_the_middle():
    assert goodness([10, 10, None, 30], higher_is_better=True) == [0.25, 0.25, 0.5, 1.0]
    assert goodness([None, 5], higher_is_better=True) == [0.5, 0.5]


def test_the_priorities_decide_the_order(conn):  # noqa: F811
    small_cheap = add_listing(conn, price=2500, size_sqm=40)
    big_dear = add_listing(conn, price=4500, size_sqm=90)
    assert order(deck(conn, PRICE_ONLY)) == [small_cheap, big_dear]
    assert order(deck(conn, SIZE_ONLY)) == [big_dear, small_cheap]


def test_a_card_says_what_it_does_well_on(conn):  # noqa: F811
    cheap = add_listing(conn, price=2500, features='{"balcony": true}')
    add_listing(conn, price=4500)
    card = deck(conn, PRICE_ONLY | {"features": 1}, nice_to_have=["balcony"]).cards[0]
    assert card.id == cheap
    assert [r.aspect for r in card.reasons] == ["price", "features"]
    assert card.reasons[1].features == ["balcony"]


def test_a_price_per_roommate_is_not_counted_as_cheap(conn):  # noqa: F811
    share = add_listing(conn, price=1200, rooms=4, quality_flags=["price_per_room_low"])
    whole = add_listing(conn, price=3000, rooms=4)
    dear = add_listing(conn, price=4000, rooms=4)
    result = deck(conn, PRICE_ONLY)
    assert order(result) == [whole, share, dear]
    assert result.cards[1].reasons == []


def test_must_haves_leave_out_and_unknowns_come_last(conn):  # noqa: F811
    unknown_price = add_listing(conn, price=None)
    known = add_listing(conn, price=3000)
    add_listing(conn, price=9000)
    result = deck(conn, must={"cities": [CITY], "price": {"max": 4000}})
    assert order(result) == [known, unknown_price]
    assert result.cards[1].status == "possible"


def test_an_unknown_nice_to_have_is_refused(client):
    response = client.post(
        "/api/deck", json={"must": {"cities": [CITY]}, "nice_to_have": ["balconyy"]}
    )
    assert response.status_code == 422
    assert response.json()["detail"]["unknown"] == ["balconyy"]


def test_a_swiped_flat_leaves_the_deck_and_undo_brings_it_back(conn, client):  # noqa: F811
    a = add_listing(conn)
    b = add_listing(conn)
    swipe_id = swipe(client, a, "left", reason="price").json()["id"]
    assert order(deck(conn)) == [b]
    assert swipe(client, a).status_code == 409
    assert client.delete(f"/api/swipes/{swipe_id}").status_code == 200
    assert set(order(deck(conn))) == {a, b}


def test_a_swipe_records_how_the_card_was_chosen(conn, client):  # noqa: F811
    a = add_listing(conn)
    swipe(client, a, "left", reason="looks", score=0.7, deck_rank=1, pool_size=5)
    row = conn.execute("SELECT * FROM swipes WHERE listing_id = %s", (a,)).fetchone()
    assert (row["policy"], row["score"], row["deck_rank"], row["pool_size"]) == (
        "fixed-1",
        0.7,
        1,
        5,
    )
    assert row["reason"] == "looks"
    assert row["preferences"]["must"]["cities"] == [CITY]


def test_the_shortlist_holds_right_swipes_including_gone_flats(conn, client):  # noqa: F811
    liked = add_listing(conn)
    gone = add_listing(conn)
    disliked = add_listing(conn)
    swipe(client, liked)
    gone_swipe = swipe(client, gone).json()["id"]
    swipe(client, disliked, "left")
    conn.execute("UPDATE listings SET status = 'gone', gone_at = now() WHERE id = %s", (gone,))
    client.patch(f"/api/swipes/{gone_swipe}", json={"note": "call Sunday"})
    items = {item["listing_id"]: item for item in client.get("/api/shortlist").json()}
    assert set(items) >= {liked, gone} and disliked not in items
    assert items[gone]["status"] == "gone" and items[gone]["note"] == "call Sunday"
    assert items[gone]["gone_at"] is not None and items[liked]["gone_at"] is None


def test_moving_a_flat_to_the_shortlist_drops_its_left_reason(conn, client):  # noqa: F811
    a = add_listing(conn)
    swipe_id = swipe(client, a, "left", reason="size").json()["id"]
    assert client.patch(f"/api/swipes/{swipe_id}", json={"decision": "right"}).status_code == 200
    row = conn.execute("SELECT decision, reason FROM swipes WHERE id = %s", (swipe_id,)).fetchone()
    assert (row["decision"], row["reason"]) == ("right", None)
    assert client.patch("/api/swipes/999999999", json={"note": "x"}).status_code == 404


# The learning order. Each test starts with no swipes at all (inside the rolled-back
# transaction), so real swipes made on this computer do not change what it learns.


@pytest.fixture
def fresh(conn):  # noqa: F811
    conn.execute("DELETE FROM swipes")
    return conn


def learning(conn, seed=0, **form):  # noqa: F811
    request = {"must": {"cities": [CITY]}} | form
    return build_deck(conn, DeckRequest.model_validate(request), rng=np.random.default_rng(seed))


def test_the_learning_order_records_its_chances(fresh, client):
    for _ in range(5):
        add_listing(fresh)
    result = learning(fresh, count=5)
    assert result.policy == "thompson-0.25" and result.learned_from == 0
    assert len({card.id for card in result.cards}) == 5
    assert all(0 <= card.propensity <= 1 for card in result.cards)


def test_swipes_teach_a_taste_the_form_never_stated(fresh, client):
    with_balcony = [add_listing(fresh, features='{"balcony": true}') for _ in range(6)]
    without = [add_listing(fresh) for _ in range(6)]
    for i in range(4):
        swipe(client, with_balcony[i], "right")
        swipe(client, without[i], "left")
    # Nobody asked for a balcony, yet it now comes first, and is given as the reason
    firsts = [learning(fresh, seed=seed, count=1).cards[0] for seed in range(20)]
    assert sum(card.id in with_balcony for card in firsts) >= 16
    reasons = [r for card in firsts for r in card.reasons if r.aspect == "features"]
    assert reasons and all("balcony" in r.features for r in reasons)


def test_a_near_miss_comes_about_once_in_ten_and_says_by_how_much(fresh, client):
    inside = [add_listing(fresh, price=2500 + i) for i in range(12)]
    just_over = add_listing(fresh, price=3200)
    add_listing(fresh, price=3400)  # more than 10% over: never shown
    form = {"must": {"cities": [CITY], "price": {"max": 3000}}, "count": 10}
    cards = learning(fresh, **form).cards
    near = [card for card in cards if card.near_miss]
    assert [(c.id, c.rank, c.near_miss.limit, c.near_miss.by) for c in near] == [
        (just_over, 10, "price", 200)
    ]
    swipe(client, inside[0], near_miss=None)
    assert [c.rank for c in learning(fresh, **form).cards if c.near_miss] == [9]


def test_a_reason_for_a_left_swipe_is_stored(fresh, client):
    a = add_listing(fresh)
    swipe_id = swipe(client, a, "left").json()["id"]
    assert client.patch(f"/api/swipes/{swipe_id}", json={"reason": "price"}).status_code == 200
    row = fresh.execute("SELECT reason FROM swipes WHERE id = %s", (swipe_id,)).fetchone()
    assert row["reason"] == "price"


def test_the_last_swipe_can_be_found_again_to_undo_it(fresh, client):
    assert client.get("/api/swipes/last").json() is None
    a, b = add_listing(fresh), add_listing(fresh)
    swipe(client, a, "right")
    swipe(client, b, "left", deck_rank=3, propensity=0.25)
    last = client.get("/api/swipes/last").json()
    assert (last["listing_id"], last["decision"], last["deck_rank"], last["propensity"]) == (
        b,
        "left",
        3,
        0.25,
    )


def learnt(client, **request):
    body = {"must": {"cities": [CITY]}} | request
    return client.post("/api/deck/learned", json=body).json()


def test_nothing_is_said_before_enough_swipes(fresh, client):
    a = add_listing(fresh, features='{"balcony": true}')
    swipe(client, a)
    result = learnt(client)
    assert result["learned_from"] == 1 and result["insights"] == []


def test_a_taste_the_swipes_show_is_said_with_its_evidence(fresh, client):
    with_balcony = [add_listing(fresh, features='{"balcony": true}') for _ in range(6)]
    without = [add_listing(fresh) for _ in range(6)]
    for flat in with_balcony:
        swipe(client, flat, "right")
    for flat in without:
        swipe(client, flat, "left")
    insights = {i["column"]: i for i in learnt(client)["insights"]}
    balcony = insights["feature:balcony"]
    assert balcony["direction"] == "likes"
    assert (balcony["kept_with"], balcony["seen_with"]) == (6, 6)
    assert (balcony["kept_without"], balcony["seen_without"]) == (0, 6)


def test_a_taste_said_to_be_wrong_stays_where_the_form_put_it(fresh, client):
    with_balcony = [add_listing(fresh, features='{"balcony": true}') for _ in range(6)]
    without = [add_listing(fresh) for _ in range(6)]
    for flat in with_balcony:
        swipe(client, flat, "right")
    for flat in without:
        swipe(client, flat, "left")
    columns = [i["column"] for i in learnt(client, ignore=["feature:balcony"])["insights"]]
    assert "feature:balcony" not in columns
    columns = [i["column"] for i in learnt(client, nice_to_have=["balcony"])["insights"]]
    assert "feature:balcony" not in columns


def test_an_unknown_column_cannot_be_ignored(client):
    response = client.post("/api/deck/learned", json={"ignore": ["balcony"]})
    assert response.status_code == 422


def test_starting_over_forgets_every_swipe(fresh, client):
    a, b = add_listing(fresh), add_listing(fresh)
    swipe(client, a, "right")
    swipe(client, b, "left")
    assert client.delete("/api/swipes").json() == {"deleted": 2}
    assert client.get("/api/swipes/last").json() is None
    assert client.get("/api/shortlist").json() == []


def test_a_card_carries_every_photo_of_its_ad(conn, client):  # noqa: F811
    a = add_listing(conn)
    conn.execute(
        "UPDATE listings SET image_urls = %s WHERE id = %s",
        (Jsonb(["https://example.invalid/1.jpg", "https://example.invalid/2.jpg"]), a),
    )
    card = next(c for c in deck(conn).cards if c.id == a)
    assert card.images == ["https://example.invalid/1.jpg", "https://example.invalid/2.jpg"]


def test_a_saved_flat_links_to_its_original_ad(conn, client):  # noqa: F811
    linked = add_listing(conn)
    unlinked = add_listing(conn)
    conn.execute(
        "INSERT INTO listing_sources (source, external_id, listing_id, url)"
        " VALUES ('demo', %s, %s, 'https://example.invalid/ad')",
        (f"test-{linked}", linked),
    )
    swipe(client, linked)
    swipe(client, unlinked)
    items = {item["listing_id"]: item for item in client.get("/api/shortlist").json()}
    assert items[linked]["source"] == "demo"
    assert items[linked]["source_url"] == "https://example.invalid/ad"
    assert items[unlinked]["source_url"] is None


def test_never_leaves_an_area_and_a_street_out_of_the_deck(fresh, client):
    near = add_listing(fresh, neighborhood="קרוב", street="הגפן")
    far = add_listing(fresh, neighborhood="רחוק", street="הגפן")
    noisy = add_listing(fresh, neighborhood="קרוב", street="הראשי")
    places = [
        {"kind": "area", "name": "רחוק", "want": "never"},
        {"kind": "street", "name": "הראשי", "city": CITY, "want": "never"},
    ]
    for result in (learning(fresh, places=places), deck(fresh, places=places)):
        assert order(result) == [near]
    # Without them, all three are in the deck
    assert set(order(learning(fresh))) == {near, far, noisy}


def test_more_and_less_tilt_the_deck_towards_a_street(fresh, client):
    liked = [add_listing(fresh, street="האהוב") for _ in range(5)]
    for _ in range(20):
        add_listing(fresh, street="אחר")
    places = [{"kind": "street", "name": "האהוב", "city": CITY, "want": "more"}]
    first = [learning(fresh, seed=s, count=5, places=places).cards[0].id for s in range(20)]
    # A quarter of the flats, yet most first cards come from the liked street
    assert sum(card in liked for card in first) >= 15


def test_a_street_needs_its_city(client):
    response = client.post(
        "/api/deck", json={"places": [{"kind": "street", "name": "הגפן", "want": "never"}]}
    )
    assert response.status_code == 422


def test_the_places_list_counts_flats_by_area_and_street(conn, client):  # noqa: F811
    add_listing(conn, neighborhood="שכונת בדיקה", street="רחוב בדיקה")
    add_listing(conn, neighborhood="שכונת בדיקה", street="רחוב בדיקה")
    found = {(p["kind"], p["name"]): p for p in client.get("/api/deck/places").json()}
    assert found[("area", "שכונת בדיקה")]["flats"] == 2
    assert found[("street", "רחוב בדיקה")] == {
        "kind": "street",
        "name": "רחוב בדיקה",
        "city": CITY,
        "flats": 2,
    }
