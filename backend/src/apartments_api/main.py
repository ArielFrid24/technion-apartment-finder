"""The API the map calls.

Run it with:  uv run uvicorn apartments_api.main:app --reload
Then open:    http://127.0.0.1:8000/docs
"""

import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, Literal

import anthropic
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from apartments_api.agent import NOT_SET_UP, AgentAnswer, AgentRequest, run_agent
from apartments_api.agent_log import (
    OVER_BUDGET,
    RATE_LIMITED,
    ConnectionLimiter,
    forget_old_text,
    record,
    refusal_reason,
)
from apartments_api.db import get_agent_conn, get_conn, get_log_conn
from apartments_api.deck import (
    AlreadySwiped,
    AreaOrStreet,
    Deck,
    DeckRequest,
    LastSwipe,
    Learned,
    NoSuchListing,
    ShortlistItem,
    SwipeEdit,
    SwipeIn,
    areas_and_streets,
    build_deck,
    edit_swipe,
    forget_swipes,
    last_swipe,
    learned,
    record_swipe,
    shortlist,
    undo_swipe,
)
from apartments_api.listings import ListingDetail, Place, listing_detail, places_near
from apartments_api.search import (
    VOCABULARY,
    SearchError,
    SearchRequest,
    SearchResult,
    run_search,
)
from apartments_api.semantic import Embedder, get_embedder, rank_by_meaning, warm_up
from apartments_api.words import rank_by_words, rank_hybrid


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Loading the embedding model takes a while. Start it in the background as the server
    # comes up, so the first search by meaning does not have to wait for it.
    threading.Thread(target=warm_up, daemon=True).start()
    yield


app = FastAPI(title="Student Apartment Finder API", lifespan=lifespan)

# Only what the map needs to draw a point. The rest is fetched when a listing is clicked.
# walk_minutes is the walk to the nearest destination, empty until it has been computed.
MAP_POINTS = """
    SELECT id,
           ST_X(location::geometry) AS lon,
           ST_Y(location::geometry) AS lat,
           price,
           rooms::float AS rooms,
           size_sqm,
           property_type,
           rental_type,
           location_precision,
           quality_flags,
           neighborhood,
           published_at,
           -- The first photo, for a card in the list; empty when the ad has none
           image_urls ->> 0 AS image,
           -- The fair-price verdict: good_deal, fair or expensive; empty without an estimate
           (SELECT deal FROM price_estimates p WHERE p.listing_id = area_listings.id) AS deal,
           (SELECT min(w.walk_minutes)::float FROM listing_walks w
            WHERE w.listing_id = area_listings.id) AS walk_minutes
    FROM area_listings
    WHERE status = 'active' AND location IS NOT NULL
    ORDER BY id
"""


class PlaceKind(BaseModel):
    """One kind of place that exists in the area, and how many there are."""

    kind_key: str
    kind_value: str
    count: int


class FeatureName(BaseModel):
    """One entry of the feature vocabulary, and how many active listings state it."""

    key: str
    label_he: str
    label_en: str
    listings: int


class Destination(BaseModel):
    """A place that distances are measured to, such as a campus gate."""

    id: int
    group_key: str
    name_he: str
    name_en: str
    lon: float
    lat: float


@app.get("/api/health")
def health(conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """Is the server up and can it reach the database? Counts active and gone listings,
    and says when the data was last brought up to date and how its checks went."""
    row = conn.execute(
        "SELECT count(*) FILTER (WHERE status = 'active') AS active, "
        "count(*) FILTER (WHERE status = 'gone') AS gone FROM area_listings"
    ).fetchone()
    last = conn.execute(
        """
        SELECT r.id, r.finished_at,
               (SELECT count(*) FROM run_metrics m
                WHERE m.run_id = r.id AND m.status = 'warn') AS warnings
        FROM collection_runs r
        WHERE r.sweep_completed
        ORDER BY r.started_at DESC LIMIT 1
        """
    ).fetchone()
    return {
        "status": "ok",
        "listings": row["active"],
        "gone": row["gone"],
        # When the latest complete sweep of the site finished; empty before the first
        "updated_at": last and last["finished_at"],
        "checks_warnings": last and last["warnings"],
    }


@app.get("/api/features")
def list_features(conn: psycopg.Connection = Depends(get_conn)) -> list[FeatureName]:
    """The shared feature vocabulary, most stated first, so the page can label each feature
    key and offer the filters that narrow the most listings."""
    rows = conn.execute(
        """
        SELECT f.key, f.label_he, f.label_en,
               (SELECT count(*) FROM area_listings l
                WHERE l.status = 'active' AND l.features ? f.key) AS listings
        FROM features f
        ORDER BY listings DESC, f.label_en
        """
    )
    return [FeatureName(**row) for row in rows]


@app.get("/api/destinations")
def list_destinations(conn: psycopg.Connection = Depends(get_conn)) -> list[Destination]:
    """The places that distances are measured to: for now, the Technion's gates."""
    rows = conn.execute(
        """
        SELECT id, group_key, name_he, name_en,
               ST_X(location::geometry) AS lon, ST_Y(location::geometry) AS lat
        FROM destinations
        ORDER BY id
        """
    )
    return [Destination(**row) for row in rows]


@app.get("/api/walk-areas")
def walk_areas(conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """The areas reachable on foot from each destination group in 10, 15 and 20 minutes, as
    GeoJSON, largest first so the map draws the smaller ones on top."""
    rows = conn.execute(
        "SELECT group_key, minutes, engine, ST_AsGeoJSON(area, 5)::json AS shape "
        "FROM walk_areas ORDER BY minutes DESC"
    )
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": row["shape"],
                "properties": {
                    "group_key": row["group_key"],
                    "minutes": row["minutes"],
                    "engine": row["engine"],
                },
            }
            for row in rows
        ],
    }


@app.get("/api/places/kinds")
def list_place_kinds(conn: psycopg.Connection = Depends(get_conn)) -> list[PlaceKind]:
    """The catalogue of place kinds in the area, most common first.

    This is how a request such as "near a gym" can be matched to what the map really
    holds, without any kind being written into the code.
    """
    rows = conn.execute(
        "SELECT kind_key, kind_value, count(*) AS count FROM places "
        "GROUP BY kind_key, kind_value ORDER BY count DESC, kind_key, kind_value"
    )
    return [PlaceKind(**row) for row in rows]


@app.get("/api/listings")
def list_listings(conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """Every active listing as a point, in GeoJSON, the format map libraries read directly."""
    features = []
    for row in conn.execute(MAP_POINTS):
        lon, lat = row.pop("lon"), row.pop("lat")
        features.append(
            {
                "type": "Feature",
                "id": row["id"],
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": row,
            }
        )
    return {"type": "FeatureCollection", "features": features}


@app.get("/api/listings/{listing_id}")
def get_listing(listing_id: int, conn: psycopg.Connection = Depends(get_conn)) -> ListingDetail:
    """Everything about one listing, including the link to the original ad."""
    detail = listing_detail(conn, listing_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="No such listing")
    return detail


@app.get("/api/listings/{listing_id}/places")
def list_places_near_listing(
    listing_id: int,
    radius: int = Query(500, ge=1, le=5000, description="Metres, in a straight line"),
    kind_key: str | None = Query(None, description="For example: shop"),
    kind_value: str | None = Query(None, description="For example: supermarket"),
    limit: int = Query(100, ge=1, le=500),
    conn: psycopg.Connection = Depends(get_conn),
) -> list[Place]:
    """The places within a radius of a listing, nearest first, optionally of one kind."""
    places = places_near(conn, listing_id, radius, kind_key, kind_value, limit)
    if places is None:
        raise HTTPException(status_code=404, detail="No such listing")
    return places


@app.post("/api/search")
def search(request: SearchRequest, conn: psycopg.Connection = Depends(get_conn)) -> SearchResult:
    """Run a filled search form.

    A listing is a "match" when every condition holds, and "possible" when none fails but
    the ad does not say enough to decide one of them. Its `unknown` list names those.
    """
    try:
        return run_search(conn, request)
    except SearchError as e:
        # {field, problem, unknown, allowed}: enough for the agent to correct its form
        raise HTTPException(status_code=422, detail=e.detail) from e


@app.get("/api/deck/places")
def get_places(conn: psycopg.Connection = Depends(get_conn)) -> list[AreaOrStreet]:
    """Areas and streets to see more of, less of or never in the deck, with their flats."""
    return areas_and_streets(conn)


@app.post("/api/deck")
def deck(request: DeckRequest, conn: psycopg.Connection = Depends(get_conn)) -> Deck:
    """The next cards of the swipe deck: flats passing the must-haves, not swiped yet."""
    try:
        return build_deck(conn, request)
    except SearchError as e:
        raise HTTPException(status_code=422, detail=e.detail) from e


@app.post("/api/deck/learned")
def deck_learned(request: DeckRequest, conn: psycopg.Connection = Depends(get_conn)) -> Learned:
    """What the swipes say about the person's taste that their form did not."""
    try:
        return learned(conn, request)
    except SearchError as e:
        raise HTTPException(status_code=422, detail=e.detail) from e


@app.post("/api/swipes", status_code=201)
def add_swipe(swipe: SwipeIn, conn: psycopg.Connection = Depends(get_log_conn)) -> dict[str, int]:
    """Swipe a flat right (to the shortlist) or left."""
    try:
        return {"id": record_swipe(conn, swipe)}
    except AlreadySwiped as e:
        raise HTTPException(status_code=409, detail="This flat was already swiped") from e
    except NoSuchListing as e:
        raise HTTPException(status_code=404, detail="No such listing") from e


@app.patch("/api/swipes/{swipe_id}")
def change_swipe(
    swipe_id: int, edit: SwipeEdit, conn: psycopg.Connection = Depends(get_log_conn)
) -> dict[str, bool]:
    """Move a swipe to the other side, or give it a reason or a note."""
    if not edit_swipe(conn, swipe_id, edit):
        raise HTTPException(status_code=404, detail="No such swipe")
    return {"ok": True}


@app.get("/api/swipes/last")
def get_last_swipe(conn: psycopg.Connection = Depends(get_conn)) -> LastSwipe | None:
    """The latest swipe, so it can still be undone after the page is reloaded."""
    return last_swipe(conn)


@app.delete("/api/swipes")
def delete_all_swipes(conn: psycopg.Connection = Depends(get_log_conn)) -> dict[str, int]:
    """Start the deck over from nothing. Says how many swipes were forgotten."""
    return {"deleted": forget_swipes(conn)}


@app.delete("/api/swipes/{swipe_id}")
def delete_swipe(
    swipe_id: int, conn: psycopg.Connection = Depends(get_log_conn)
) -> dict[str, bool]:
    """Undo a swipe: its flat can come up in the deck again."""
    if not undo_swipe(conn, swipe_id):
        raise HTTPException(status_code=404, detail="No such swipe")
    return {"ok": True}


@app.get("/api/shortlist")
def get_shortlist(conn: psycopg.Connection = Depends(get_conn)) -> list[ShortlistItem]:
    """The flats swiped right, newest first, including any that have left the site."""
    return shortlist(conn)


class Vocabulary(BaseModel):
    """Every name a search form may use, read from the database."""

    features: list[str]
    property_types: list[str]
    cities: list[str]
    neighborhoods: list[str]
    walk_groups: list[str]
    bus_groups: list[str]
    rental_types: list[str]
    advertiser_types: list[str]


@app.get("/api/vocabulary")
def vocabulary(conn: psycopg.Connection = Depends(get_conn)) -> Vocabulary:
    """The names the search form accepts. Kinds of place are at /api/places/kinds."""
    names = {
        field: sorted(row["name"] for row in conn.execute(query))
        for field, query in VOCABULARY.items()
    }
    return Vocabulary(
        **names, rental_types=["whole", "room"], advertiser_types=["private", "agency"]
    )


class SemanticRequest(BaseModel):
    """A free text to match ad descriptions against."""

    text: str = Field(min_length=1, max_length=500)
    # Rank only these listings, for example the results of an exact search
    listing_ids: list[int] | None = Field(None, max_length=5000)
    limit: int = Field(20, ge=1, le=2000)
    # hybrid: words and meaning combined (the default, the best measured); meaning: by
    # embeddings only; words: by key words only
    mode: Literal["hybrid", "meaning", "words"] = "hybrid"


class SemanticHit(BaseModel):
    id: int
    description: str | None
    neighborhood: str | None
    price: int | None
    # Only the order means much, not the size: cosine similarity for meaning, a sum of word
    # weights for words, and a fused rank score for hybrid
    score: float


@app.post("/api/semantic")
def semantic_search(
    request: SemanticRequest,
    conn: psycopg.Connection = Depends(get_conn),
    embed: Embedder = Depends(get_embedder),
) -> list[SemanticHit]:
    """The ads whose description best matches the text, best first.

    The results are candidates to be read, not facts: neither method can tell "quiet" from
    "not quiet" for certain. The first call after a start may wait for the model to load.
    """
    ids = request.listing_ids
    if request.mode == "meaning":
        rows = rank_by_meaning(conn, embed(request.text), listing_ids=ids, limit=request.limit)
        return [SemanticHit(**row) for row in rows]

    if request.mode == "words":
        ranked = rank_by_words(conn, request.text, ids)[: request.limit]
    else:
        ranked = rank_hybrid(conn, request.text, embed(request.text), ids)[: request.limit]
    details = {
        row["id"]: row
        for row in conn.execute(
            "SELECT id, description, neighborhood, price FROM listings WHERE id = ANY(%s)",
            ([doc_id for doc_id, _ in ranked],),
        )
    }
    return [SemanticHit(**details[doc_id], score=score) for doc_id, score in ranked]


def get_agent_client() -> anthropic.Anthropic:
    """The model client. Without a key the agent is switched off, and nothing is spent."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(status_code=503, detail=NOT_SET_UP)
    return anthropic.Anthropic(timeout=60.0, max_retries=2)


connection_limiter = ConnectionLimiter()
# When conversation text whose time is up was last erased; checked at most once an hour
last_cleanup = [0.0]


@app.post("/api/agent", response_model=AgentAnswer)
def agent(
    request: AgentRequest,
    http: Request,
    log: psycopg.Connection = Depends(get_log_conn),
    conn: psycopg.Connection = Depends(get_agent_conn),
    embed: Embedder = Depends(get_embedder),
    client: anthropic.Anthropic = Depends(get_agent_client),
) -> AgentAnswer | JSONResponse:
    """Answer a student's message, using the search tools as the read-only database user.

    Every request is logged, including those turned away by the rate limits or the daily
    budget, which are checked before the model is called.
    """
    started = time.monotonic()
    who = {
        "user_id": request.user_id,
        "conversation_id": request.conversation_id,
        "user_text": request.messages[-1].text,
        "started": started,
    }
    if started - last_cleanup[0] > 3600:
        forget_old_text(log)
        last_cleanup[0] = started

    client_host = http.client.host if http.client else "unknown"
    reason = None if connection_limiter.allow(client_host) else "rate_limited"
    reason = reason or refusal_reason(log, request.user_id)
    if reason is not None:
        record(log, status=reason, **who)
        status, message = (429, RATE_LIMITED) if reason == "rate_limited" else (503, OVER_BUDGET)
        return JSONResponse(status_code=status, content={"detail": message})

    try:
        answer = run_agent(client, conn, embed, request)
    except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
        record(log, status="error", error=f"{type(e).__name__}: {e}"[:500], **who)
        return JSONResponse(status_code=503, content={"detail": NOT_SET_UP})
    record(log, status="answered", answer=answer, **who)
    return answer
