from apartments.raw import content_hash


def test_same_content_gives_same_hash():
    assert content_hash({"price": 3000, "rooms": 2.5}) == content_hash(
        {"price": 3000, "rooms": 2.5}
    )


def test_key_order_does_not_matter():
    assert content_hash({"price": 3000, "rooms": 2.5}) == content_hash(
        {"rooms": 2.5, "price": 3000}
    )


def test_nested_key_order_does_not_matter():
    a = {"address": {"street": "הגליל", "number": 12}}
    b = {"address": {"number": 12, "street": "הגליל"}}
    assert content_hash(a) == content_hash(b)


def test_a_changed_value_gives_a_different_hash():
    assert content_hash({"price": 3000}) != content_hash({"price": 3100})


def test_an_ignored_path_does_not_affect_the_hash():
    ignore = [("advertiser", "logo_link")]
    a = {"price": 3000, "advertiser": {"name": "x", "logo_link": "logo?v=1"}}
    b = {"price": 3000, "advertiser": {"name": "x", "logo_link": "logo?v=2"}}
    assert content_hash(a) != content_hash(b)
    assert content_hash(a, ignore) == content_hash(b, ignore)


def test_everything_next_to_an_ignored_path_still_counts():
    ignore = [("advertiser", "logo_link")]
    a = {"price": 3000, "advertiser": {"name": "x", "logo_link": "logo"}}
    assert content_hash(a, ignore) != content_hash(a | {"price": 3100}, ignore)
    renamed = a | {"advertiser": {"name": "y", "logo_link": "logo"}}
    assert content_hash(a, ignore) != content_hash(renamed, ignore)


def test_ignoring_a_path_that_is_absent_changes_nothing_and_leaves_the_payload_alone():
    payload = {"price": 3000, "advertiser": {"logo_link": "logo"}}
    assert content_hash({"price": 3000}, [("advertiser", "logo_link")]) == content_hash(
        {"price": 3000}
    )
    content_hash(payload, [("advertiser", "logo_link")])
    assert payload == {"price": 3000, "advertiser": {"logo_link": "logo"}}


def test_list_order_matters():
    # The order of images is content: the first one is the cover
    assert content_hash({"images": ["a", "b"]}) != content_hash({"images": ["b", "a"]})
