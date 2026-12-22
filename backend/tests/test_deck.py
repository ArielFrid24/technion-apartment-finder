"""The swipe deck, on made-up listings in a city that does not exist.

As in test_search, everything is added inside a transaction that is rolled back, and every
deck is limited to the test city, so the real data and real swipes are left alone.
"""

import pytest
from fastapi.testclient import TestClient
from test_search import CITY, add_listing, conn  # noqa: F401  (conn is a fixture)

from apartments_api.db import get_conn, get_log_conn
from apartments_api.deck import DeckRequest, build_deck, goodness
from apartments_api.main import app

PRICE_ONLY = {"price": 3, "walk": 0, "size": 0, "deal": 0, "features": 0}
SIZE_ONLY = {"price": 0, "walk": 0, "size": 3, "deal": 0, "features": 0}


def deck(conn, priorities=None, **form):  # noqa: F811
    request = {"must": {"cities": [CITY]}} | form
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
    conn.execute("UPDATE listings SET status = 'gone' WHERE id = %s", (gone,))
    client.patch(f"/api/swipes/{gone_swipe}", json={"note": "call Sunday"})
    items = {item["listing_id"]: item for item in client.get("/api/shortlist").json()}
    assert set(items) >= {liked, gone} and disliked not in items
    assert items[gone]["status"] == "gone" and items[gone]["note"] == "call Sunday"


def test_moving_a_flat_to_the_shortlist_drops_its_left_reason(conn, client):  # noqa: F811
    a = add_listing(conn)
    swipe_id = swipe(client, a, "left", reason="size").json()["id"]
    assert client.patch(f"/api/swipes/{swipe_id}", json={"decision": "right"}).status_code == 200
    row = conn.execute("SELECT decision, reason FROM swipes WHERE id = %s", (swipe_id,)).fetchone()
    assert (row["decision"], row["reason"]) == ("right", None)
    assert client.patch("/api/swipes/999999999", json={"note": "x"}).status_code == 404
