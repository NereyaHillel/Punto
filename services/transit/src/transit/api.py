"""transit's /v1 REST endpoints (spec §4). Errors are problem+json (problems.py)."""

import asyncio
import logging
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.db import get_engine
from transit.nominatim import NamedPlace, NominatimUnavailable
from transit.problems import PROBLEM_RESPONSES, Problem
from transit.stop_search import (
    is_stop_code,
    parse_bbox,
    parse_near,
    search_stops,
    stops_in_bbox,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", responses=PROBLEM_RESPONSES)

Q_MIN, Q_MAX = 2, 100
SEARCH_LIMIT = (1, 50, 10)  # min, max, default
BBOX_LIMIT = (1, 500, 200)
PLACES_STOPS = 5  # Nominatim returns up to 5 places too


class StopOut(BaseModel):
    code: int
    name_he: str
    name_en: str | None
    city_he: str | None
    city_en: str | None
    lat: float
    lon: float
    platforms: int


class StopsOut(BaseModel):
    items: list[StopOut]
    truncated: bool = False


def check_q(q: str) -> str:
    q = q.strip()
    if not Q_MIN <= len(q) <= Q_MAX:
        raise Problem("VALIDATION", 422, f"q must be {Q_MIN}-{Q_MAX} characters")
    if "\x00" in q:  # Postgres text cannot hold NUL
        raise Problem("VALIDATION", 422, "q must not contain NUL")
    return q


def _limit(value: int | None, bounds: tuple[int, int, int]) -> int:
    low, high, default = bounds
    if value is None:
        return default
    if not low <= value <= high:
        raise Problem("VALIDATION", 422, f"limit must be {low}-{high}")
    return value


@router.get("/stops", response_model=StopsOut)
async def get_stops(
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    q: Annotated[
        str | None,
        Query(description=f"Stop name (Hebrew or English) or code, {Q_MIN}-{Q_MAX} characters"),
    ] = None,
    bbox: Annotated[
        str | None,
        Query(description="west,south,east,north; clamped to Israel, must overlap it"),
    ] = None,
    near: Annotated[
        str | None, Query(description="lat,lon inside Israel: prefer stops near here (q only)")
    ] = None,
    limit: Annotated[
        int | None,
        Query(description="With q: 1-50, default 10. With bbox: 1-500, default 200."),
    ] = None,
) -> StopsOut:
    """Search stops by text or code (`q`), or list the stops in a map box (`bbox`)."""
    if (q is None) == (bbox is None):
        raise Problem("VALIDATION", 422, "give exactly one of q and bbox")
    if bbox is not None:
        if near is not None:
            raise Problem("VALIDATION", 422, "near only applies to q")
        stops, truncated = await stops_in_bbox(
            engine, parse_bbox(bbox), limit=_limit(limit, BBOX_LIMIT)
        )
        return StopsOut(items=[StopOut(**asdict(s)) for s in stops], truncated=truncated)
    stops = await search_stops(
        engine,
        check_q(q),
        limit=_limit(limit, SEARCH_LIMIT),
        near=parse_near(near) if near else None,
        min_similarity=request.app.state.settings.stop_search_min_similarity,
    )
    return StopsOut(items=[StopOut(**asdict(s)) for s in stops])


class StopPlaceOut(StopOut):
    kind: Literal["stop"] = "stop"


class NamedPlaceOut(BaseModel):
    kind: Literal["place"] = "place"
    name: str
    category: str
    lat: float
    lon: float


class PlacesOut(BaseModel):
    items: list[Annotated[StopPlaceOut | NamedPlaceOut, Field(discriminator="kind")]]
    places_unavailable: bool


async def _named_places(request: Request, q: str) -> list[NamedPlace] | None:
    """Nominatim results, or None when it is down, slow or busy (never an error).
    A stop code is not looked up: Nominatim would spend its rate limit on house numbers."""
    if is_stop_code(q):
        return []
    try:
        return await request.app.state.nominatim.search(q)
    except NominatimUnavailable as exc:
        log.warning("Nominatim unavailable: %s", exc)
        return None


@router.get("/places", response_model=PlacesOut)
async def get_places(
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    q: Annotated[
        str,
        Query(description=f"What the rider typed: a stop, place or address, {Q_MIN}-{Q_MAX} chars"),
    ],
    near: Annotated[
        str | None, Query(description="lat,lon inside Israel: prefer stops near here")
    ] = None,
) -> PlacesOut:
    """Stops (up to 5) then Nominatim places and addresses (up to 5). If Nominatim is
    unavailable, the stops come back with `places_unavailable: true`."""
    q = check_q(q)
    near_point = parse_near(near) if near else None
    stops, named = await asyncio.gather(
        search_stops(
            engine,
            q,
            limit=PLACES_STOPS,
            near=near_point,
            min_similarity=request.app.state.settings.stop_search_min_similarity,
        ),
        _named_places(request, q),
    )
    items: list[StopPlaceOut | NamedPlaceOut] = [StopPlaceOut(**asdict(s)) for s in stops]
    items += [NamedPlaceOut(**asdict(p)) for p in named or []]
    return PlacesOut(items=items, places_unavailable=named is None)
