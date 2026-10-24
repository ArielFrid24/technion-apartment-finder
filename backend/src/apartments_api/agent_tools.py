"""The agent's tools: fixed functions over the read-only database user, and nothing else.

The agent never writes SQL. It can call these four tools, plus give_answer to finish:
  search_listings   the search form (exact conditions: price, rooms, walk, buses, places)
  search_ad_text    hybrid search over the ads' own text (fuzzy wishes: quiet, bright)
  get_listing       everything about one listing
  places_near       places of a kind near one listing

What each tool returns is kept short, since every token is paid for: at most 20 listings
from a search, and ad text cut to a length. Contact details are removed from ad text, and
ad text is labelled as written by the advertiser, so the agent treats it as data.

Every listing id a tool returns is recorded. The final answer may only name those ids:
that is what stops the agent from showing a listing that does not exist.
"""

import json
from dataclasses import dataclass, field
from typing import Any

import psycopg
from pydantic import BaseModel, Field, ValidationError

from apartments_api.listings import listing_detail, places_near
from apartments_api.privacy import remove_contacts
from apartments_api.search import SearchError, SearchRequest, run_search
from apartments_api.semantic import Embedder
from apartments_api.words import rank_hybrid

# How many listings a search shows the agent; the counts still cover all of them
LISTINGS_SHOWN = 20
# Ad text is cut to this many characters in search results, and in one listing's details
AD_TEXT_SHORT = 400
AD_TEXT_FULL = 1500


class ToolError(Exception):
    """A mistake the agent can correct, returned to it as an error result."""


@dataclass
class ToolContext:
    """What the tools share during one request."""

    conn: psycopg.Connection
    embed: Embedder
    # Every listing id any tool returned in this request
    seen_ids: set[int] = field(default_factory=set)
    # Every search form the agent ran, as it ran them, so the answer can show them
    forms: list[dict[str, Any]] = field(default_factory=list)


class AdTextSearch(BaseModel):
    text: str = Field(min_length=1, max_length=200)
    listing_ids: list[int] | None = Field(None, max_length=2000)
    limit: int = Field(5, ge=1, le=10)


class ListingRequest(BaseModel):
    listing_id: int


class PlacesRequest(BaseModel):
    listing_id: int
    kind_key: str | None = None
    kind_value: str | None = None
    radius_m: int = Field(500, ge=50, le=1000)
    limit: int = Field(5, ge=1, le=10)


class FinalAnswer(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    listing_ids: list[int] = Field(default_factory=list, max_length=20)


def _ad_text(description: str | None, limit: int) -> str | None:
    text = remove_contacts(description)
    if text is None or len(text) <= limit:
        return text
    return text[:limit] + "…"


def search_listings(ctx: ToolContext, form: SearchRequest) -> dict[str, Any]:
    try:
        result = run_search(ctx.conn, form.model_copy(update={"limit": LISTINGS_SHOWN}))
    except SearchError as e:
        raise ToolError(json.dumps(e.detail, ensure_ascii=False)) from e
    ctx.forms.append(form.model_dump(mode="json", exclude_defaults=True))
    shown = [
        listing.model_dump(exclude={"lon", "lat"}, exclude_none=True) for listing in result.listings
    ]
    ctx.seen_ids.update(listing["id"] for listing in shown)
    return {
        "matches": result.matches,
        "possible": result.possible,
        "unknown_counts": result.unknown_counts,
        "shown": f"the first {len(shown)}, matches first",
        "listings": shown,
    }


def search_ad_text(ctx: ToolContext, request: AdTextSearch) -> dict[str, Any]:
    ranked = rank_hybrid(ctx.conn, request.text, ctx.embed(request.text), request.listing_ids)
    top = [doc_id for doc_id, _ in ranked[: request.limit]]
    rows = {
        row["id"]: row
        for row in ctx.conn.execute(
            "SELECT id, price, rooms::float AS rooms, neighborhood, description "
            "FROM listings WHERE id = ANY(%s)",
            (top,),
        )
    }
    ctx.seen_ids.update(top)
    return {
        "note": "best match first; read ad_text to judge whether each really fits",
        "results": [
            {
                "id": doc_id,
                "price": rows[doc_id]["price"],
                "rooms": rows[doc_id]["rooms"],
                "neighborhood": rows[doc_id]["neighborhood"],
                "ad_text": _ad_text(rows[doc_id]["description"], AD_TEXT_SHORT),
            }
            for doc_id in top
        ],
    }


def get_listing(ctx: ToolContext, request: ListingRequest) -> dict[str, Any]:
    detail = listing_detail(ctx.conn, request.listing_id)
    if detail is None:
        raise ToolError(f"There is no listing {request.listing_id}.")
    ctx.seen_ids.add(detail.id)
    shown = detail.model_dump(
        mode="json",
        exclude={"lon", "lat", "image_urls", "source", "source_url", "description"},
        exclude_none=True,
    )
    shown["ad_text"] = _ad_text(detail.description, AD_TEXT_FULL)
    shown["walks"] = [
        {key: walk[key] for key in ("name_en", "minutes", "metres", "climb_m", "descent_m")}
        for walk in shown["walks"]
    ]
    return shown


def get_places_near(ctx: ToolContext, request: PlacesRequest) -> dict[str, Any]:
    places = places_near(
        ctx.conn,
        request.listing_id,
        request.radius_m,
        request.kind_key,
        request.kind_value,
        request.limit,
    )
    if places is None:
        raise ToolError(f"There is no listing {request.listing_id}.")
    return {
        "places": [
            {
                "name": place.name or place.name_en,
                "kind": f"{place.kind_key}={place.kind_value}",
                "distance_m": place.distance_m,
            }
            for place in places
        ]
    }


# name: (input model, function, description for the agent)
TOOLS = {
    "search_listings": (
        SearchRequest,
        search_listings,
        "Search active listings with exact conditions. Every field is optional. Each listing "
        "comes back as a 'match' (every condition holds) or 'possible' (none fails, but the ad "
        "does not say enough to decide some; 'unknown' names them). Names must come from the "
        "vocabulary in your instructions; a wrong name returns an error listing the right ones.",
    ),
    "search_ad_text": (
        AdTextSearch,
        search_ad_text,
        "Rank listings by how well their ad text fits a wish the form cannot express, such as "
        "'quiet' or 'suitable for a couple'. Pass listing_ids from a search to rank only those. "
        "A high rank is not proof: read ad_text and say what the ad actually states.",
    ),
    "get_listing": (
        ListingRequest,
        get_listing,
        "Everything about one listing: price, size, floor, features, ad text, walks to the "
        "Technion gates with the climb, direct buses, and the fair-price estimate.",
    ),
    "places_near": (
        PlacesRequest,
        get_places_near,
        "Places near one listing, nearest first, optionally of one OpenStreetMap kind "
        "(kind_key and kind_value from the vocabulary), within radius_m metres.",
    ),
}

GIVE_ANSWER = {
    "name": "give_answer",
    "description": (
        "Finish: your reply to the student, and the ids of the listings to show on the map, "
        "best first. Only ids that a tool returned in this conversation can be shown."
    ),
    "input_schema": FinalAnswer.model_json_schema(),
}


def tool_definitions() -> list[dict[str, Any]]:
    """The tools as the API expects them, always in the same order so they can be cached."""
    tools = [
        {"name": name, "description": description, "input_schema": model.model_json_schema()}
        for name, (model, _, description) in TOOLS.items()
    ]
    return [*tools, GIVE_ANSWER]


def run_tool(ctx: ToolContext, name: str, arguments: dict[str, Any]) -> str:
    """Run one tool and return its result as JSON text. Raises ToolError on a fixable mistake."""
    if name not in TOOLS:
        raise ToolError(f"There is no tool called {name}.")
    model, function, _ = TOOLS[name]
    try:
        request = model.model_validate(arguments)
    except ValidationError as e:
        problems = [
            {"field": ".".join(str(part) for part in error["loc"]), "problem": error["msg"]}
            for error in e.errors()
        ]
        raise ToolError(json.dumps(problems, ensure_ascii=False)) from e
    return json.dumps(function(ctx, request), ensure_ascii=False, default=str)
