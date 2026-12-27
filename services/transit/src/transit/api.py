"""transit's /v1 REST endpoints (spec §4). Errors are problem+json (problems.py). The
answers are built in answers.py, which the MCP tools use too."""

from dataclasses import asdict
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import AwareDatetime, BaseModel, NaiveDatetime
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.answers import (
    MAX_INT,
    Q_MAX,
    Q_MIN,
    ArrivalsOut,
    PlacesOut,
    ReliabilityOut,
    StopOut,
    StopsOut,
    TrackingOut,
    TripPlanIn,
    arrivals_answer,
    check_q,
    get_now,
    places,
    reliability_answer,
    tracking_answer,
)
from transit.db import get_engine
from transit.journey_answers import (
    JourneyCheckIn,
    JourneyCheckOut,
    JourneyTrackingIn,
    JourneyTrackingOut,
    TripPlanV2Out,
    journey_check,
    journey_tracking,
    trip_plan_v2,
)
from transit.nominatim import Lang
from transit.planner import distance_m
from transit.problems import NOT_FOUND_RESPONSE, PROBLEM_RESPONSES, Problem
from transit.route_line import Source
from transit.stop_search import (
    parse_bbox,
    parse_near,
    parse_point,
    search_stops,
    stops_in_bbox,
)
from transit.tracking import trip_line
from transit.trip_candidates import Point
from transit.walk_paths import WalkPathOut

router = APIRouter(prefix="/v1", responses=PROBLEM_RESPONSES)
# A breaking change gets a new version (CLAUDE.md): trip plans with changes are /v2.
router_v2 = APIRouter(prefix="/v2", responses=PROBLEM_RESPONSES)

SEARCH_LIMIT = (1, 50, 10)  # min, max, default
BBOX_LIMIT = (1, 500, 200)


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
    lang: Annotated[Lang, Query(description="Language of place and address names")] = "he",
) -> PlacesOut:
    """Stops (up to 5) then Nominatim places and addresses (up to 5). If Nominatim is
    unavailable, the stops come back with `places_unavailable: true`."""
    state = request.app.state
    return await places(engine, state.nominatim, state.settings, q=q, near=near, lang=lang)


@router.get("/walk-paths", response_model=WalkPathOut)
async def get_walk_path(
    request: Request,
    from_: Annotated[
        str, Query(alias="from", description="lat,lon inside Israel: where the walk starts")
    ],
    to: Annotated[
        str, Query(description="lat,lon inside Israel, at most 3 km straight from `from`")
    ],
) -> WalkPathOut:
    """The walk from `from` to `to` along real footpaths (our OSRM), for drawing on the map.
    When OSRM is down or has no path: `source: "straight"`, the two points and the
    estimated distance."""
    state = request.app.state
    a, b = Point(*parse_point(from_, "from")), Point(*parse_point(to, "to"))
    if distance_m(a, b) > state.settings.walk_paths_max_m:
        raise Problem("VALIDATION", 422, "from and to are too far apart for a walk")
    return await state.walk_paths.get(a, b)


@router.get("/stops/{code}/arrivals", response_model=ArrivalsOut, responses=NOT_FOUND_RESPONSE)
async def get_arrivals(
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    now: Annotated[datetime, Depends(get_now)],
    code: Annotated[int, Path(ge=0, le=MAX_INT, description="The code on the stop's sign")],
    line: Annotated[int, Query(ge=0, le=MAX_INT, description="line_ref (one direction)")],
) -> ArrivalsOut:
    """The next buses of a line at a stop with a colour for how far to trust the minutes.
    If live data is unavailable the timetable times come back red, never an error."""
    state = request.app.state
    return await arrivals_answer(
        engine, state.stride, state.reliability, state.settings, code=code, line_ref=line, now=now
    )


@router.get("/reliability", response_model=ReliabilityOut, responses=NOT_FOUND_RESPONSE)
async def get_reliability(
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    now: Annotated[datetime, Depends(get_now)],
    line: Annotated[int, Query(ge=0, le=MAX_INT, description="line_ref (one direction)")],
    stop: Annotated[int, Query(ge=0, le=MAX_INT, description="The code on the stop's sign")],
    at: Annotated[
        AwareDatetime | NaiveDatetime | None,
        Query(description="When the rider boards; without an offset = local. Default: now"),
    ] = None,
) -> ReliabilityOut:
    """How often the line is on time at the stop over the last 30 days, from our own
    history. `unavailable` until enough days of it are here."""
    state = request.app.state
    return await reliability_answer(
        engine, state.reliability, state.settings, line_ref=line, code=stop, at=at, now=now
    )


@router.get("/trips/{trip_id}/tracking", response_model=TrackingOut, responses=NOT_FOUND_RESPONSE)
async def get_tracking(
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    now: Annotated[datetime, Depends(get_now)],
    trip_id: Annotated[str, Path(description="legs[].trip.id from trip-plans or arrivals")],
    service_date: Annotated[date, Query(description="trip.service_date from the same answer")],
) -> TrackingOut:
    """The trip's stops and where its bus should be now: `live` from recent GPS, else
    `estimated` from the timetable. Live data being unavailable is never an error."""
    state = request.app.state
    return await tracking_answer(
        engine,
        state.stride,
        state.route_lines,
        state.reliability,
        state.settings,
        trip_id=trip_id,
        service_date=service_date,
        now=now,
    )


# --- GET /v1/trips/{id}/shape (step 7) ------------------------------------------------


class ShapeTripOut(BaseModel):
    id: str


class ShapeOut(BaseModel):
    trip: ShapeTripOut
    source: Source
    points: list[tuple[float, float]]


@router.get("/trips/{trip_id}/shape", response_model=ShapeOut, responses=NOT_FOUND_RESPONSE)
async def get_shape(
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    trip_id: Annotated[str, Path(description="legs[].trip.id from trip-plans or arrivals")],
    first: Annotated[
        int | None,
        Query(alias="from", ge=0, le=MAX_INT, description="Cut from this stop_index (with to)"),
    ] = None,
    last: Annotated[
        int | None,
        Query(alias="to", ge=0, le=MAX_INT, description="Cut to this stop_index (with from)"),
    ] = None,
) -> ShapeOut:
    """The line to draw for a trip, as [lat, lon] points; fetch it once. `road` follows
    the streets, `stops` is straight lines between stops, `mixed` is some of each. With
    `from` and `to` (legs[].board/alight.stop_index), only the rider's part."""
    if (first is None) != (last is None):
        raise Problem("VALIDATION", 422, "give both from and to, or neither")
    line = await trip_line(
        engine,
        request.app.state.route_lines,
        trip_id=trip_id,
        settings=request.app.state.settings,
    )
    points = line.points
    if first is not None and last is not None:
        if not first < last < len(line.stop_m):
            raise Problem("VALIDATION", 422, f"need from < to < {len(line.stop_m)}")
        points = line.between(first, last)
    return ShapeOut(
        trip=ShapeTripOut(id=trip_id),
        source=line.source,
        points=[(round(lat, 6), round(lon, 6)) for lat, lon in points],
    )


# --- POST /v2/trip-plans (transfers) ---------------------------------------------------


@router_v2.post("/trip-plans", response_model=TripPlanV2Out)
async def create_trip_plan_v2(
    body: TripPlanIn,
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    now: Annotated[datetime, Depends(get_now)],
) -> TripPlanV2Out:
    """Up to 5 options with 1 to 3 buses and walks between stops, each with how much to
    trust the whole route (`trust`, `trust_reason`) and each change's risk. Walking all the
    way is in `walk_direct`; `walk_suggested` when it is short. No options come with
    `empty_reason` (and `next_departure` for `no_service`)."""
    state = request.app.state
    return await trip_plan_v2(
        state.journeys,
        engine,
        state.settings,
        body=body,
        now=now,
        stride=state.stride,
        reliability=state.reliability,
        walking=state.walking,
    )


# --- POST /v1/journey-checks (transfers) -----------------------------------------------------


@router.post("/journey-checks", response_model=JourneyCheckOut, responses=NOT_FOUND_RESPONSE)
async def create_journey_check(
    body: JourneyCheckIn,
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    now: Annotated[datetime, Depends(get_now)],
) -> JourneyCheckOut:
    """A shown route now: each bus's minutes and how they are known, each change's slack
    with expected times and its risk, and how much to trust the whole route. Call it for a
    card on screen every 30 s."""
    state = request.app.state
    return await journey_check(
        state.journeys, engine, state.stride, state.reliability, state.settings, body=body, now=now
    )


# --- POST /v1/journey-trackings (trip screen) ------------------------------------------------


@router.post("/journey-trackings", response_model=JourneyTrackingOut, responses=NOT_FOUND_RESPONSE)
async def create_journey_tracking(
    body: JourneyTrackingIn,
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    now: Annotated[datetime, Depends(get_now)],
) -> JourneyTrackingOut:
    """The trip screen for a chosen route, every 30 s: each bus's stops cut to the rider's
    part with where its bus is (step 7's tracking), which bus is current (`current_leg`,
    null once arrived), the journey check for the colour, and the arrival time."""
    state = request.app.state
    return await journey_tracking(
        state.journeys,
        engine,
        state.stride,
        state.reliability,
        state.route_lines,
        state.settings,
        body=body,
        now=now,
    )
