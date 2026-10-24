"""Listing sources are plug-ins: one sub-package per source, each describing its own pages.

The collection engine (collection.py) and the build step (build.py) know nothing about any
one site. A source tells them where its pages are, how to find the listings in them and how
to turn one listing into our format, by providing a SourceFormat called FORMAT. The fetcher
that gets the pages is passed in separately, so tests and the demo can hand the engine
made-up pages.

The demo source (sources/demo) is a made-up site in a format of our own, used by the
synthetic data and the tests.
"""

import importlib
import os
from typing import Any, Protocol

import psycopg
from dotenv import find_dotenv, load_dotenv

from apartments.listing import Listing, Rejected


class UnknownPageShape(Exception):
    """A page matches no shape seen so far. Raised so the failure is loud, not an empty result."""


class StoppedBySource(Exception):
    """The source stopped serving pages and the run could not go on. The next run catches up."""


class Fetcher(Protocol):
    """Whatever gets pages for a run: a real client, or made-up pages in the tests and demo."""

    def index_page(self, area: Any, page: int) -> dict[str, Any]:
        """One page of the source's index of live listings in an area."""
        ...

    def detail_page(self, external_id: str) -> dict[str, Any] | None:
        """One listing's own page, or None if the source says it no longer exists."""
        ...


class SourceFormat(Protocol):
    """What the engine needs to know about one source's pages."""

    name: str  # the source's name in the database
    areas: dict[str, Any]  # what one sweep covers: {name: the source's code for it}
    # Paths in an index entry left out of its fingerprint, for values that change on every load
    ignored_in_hash: list[tuple[str, ...]]
    # The field of a listing page's data that holds its price, to see when it needs reloading
    detail_price_field: str

    def index_url(self, area: Any, page: int) -> str: ...

    def index_entries(self, document: dict[str, Any]) -> list[dict[str, Any]]: ...

    def entry_id(self, entry: dict[str, Any]) -> str: ...

    def entry_price(self, entry: dict[str, Any]) -> Any: ...

    def total_pages(self, document: dict[str, Any]) -> int: ...

    def detail_data(self, document: dict[str, Any]) -> dict[str, Any]:
        """The listing's data inside its own page."""
        ...

    def detail_url(self, external_id: str) -> str | None: ...

    def feature_names(self, conn: psycopg.Connection) -> dict[str, str | None]:
        """{the source's name for a feature: ours}, None for names deliberately ignored."""
        ...

    def parse(
        self, data: dict[str, Any], feature_names: dict[str, str | None], source: str
    ) -> Listing | Rejected: ...


def get_format(name: str) -> SourceFormat:
    """The FORMAT of the source package with this name."""
    return importlib.import_module(f"apartments.sources.{name}").FORMAT


def live_source() -> str:
    """The source the daily update collects from: LISTING_SOURCE in .env.

    There is no default on purpose: collecting from the wrong source would put its listings
    into the wrong database.
    """
    load_dotenv(find_dotenv(usecwd=True))
    name = os.environ.get("LISTING_SOURCE")
    if not name:
        raise RuntimeError("Set LISTING_SOURCE in .env to the source to collect from (e.g. demo)")
    return name
