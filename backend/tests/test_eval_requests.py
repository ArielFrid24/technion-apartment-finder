"""The evaluation set of requests must stay valid as the search form changes.

Every expected form must be one the search form accepts, and must name only features and
kinds of place that exist. Otherwise the evaluation would quietly measure the wrong thing.
"""

from pathlib import Path

import psycopg
import pytest
import yaml

from apartments_api.db import get_conn
from apartments_api.search import SearchRequest

CASES_FILE = Path(__file__).parents[2] / "evals" / "search_requests.yaml"
CASES = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))
KINDS = {"plain", "convention", "ambiguous", "limitation"}


def test_every_case_has_the_required_fields_and_a_unique_id():
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    for case in CASES:
        assert case["request"].strip(), case["id"]
        assert isinstance(case["form"], dict), case["id"]
        assert isinstance(case["fuzzy"], list), case["id"]
        assert case["kind"] in KINDS, case["id"]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_every_expected_form_is_a_valid_search_form(case):
    SearchRequest(**case["form"])
    for alternative in case.get("also_accept", []):
        SearchRequest(**alternative)


@pytest.fixture(scope="module")
def known_names():
    opened = get_conn()
    try:
        conn = next(opened)
    except psycopg.OperationalError:
        pytest.skip("the database is not running")
    features = {row["key"] for row in conn.execute("SELECT key FROM features")}
    kinds = {
        (row["kind_key"], row["kind_value"])
        for row in conn.execute("SELECT DISTINCT kind_key, kind_value FROM places")
    }
    neighborhoods = {
        row["neighborhood"]
        for row in conn.execute("SELECT DISTINCT neighborhood FROM listings")
        if row["neighborhood"]
    }
    opened.close()
    return features, kinds, neighborhoods


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_every_name_in_an_expected_form_exists_in_the_data(case, known_names):
    features, kinds, neighborhoods = known_names
    form = SearchRequest(**case["form"])
    assert set(form.features) <= features
    for near in form.nearby:
        assert {(kind.key, kind.value) for kind in near.kinds} <= kinds
    assert set(form.neighborhoods or []) <= neighborhoods
