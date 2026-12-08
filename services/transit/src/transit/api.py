"""transit's /v1 REST endpoints (spec §4). Errors are problem+json (problems.py)."""

import asyncio
import logging
from dataclasses import asdict
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, NaiveDatetime
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.db import get_engine
from transit.live import Colour, arrivals, line_at_stop
from transit.nominatim import NamedPlace, NominatimUnavailable
from transit.planner import Option, PlanRequest, Sort, plan_trip
from transit.problems import NOT_FOUND_RESPONSE, PROBLEM_RESPONSES, Problem
from transit.reliability import Figure, day_type_of, select
from transit.route_line import Source
from transit.stop_search import (
    in_israel,
    is_stop_code,
    parse_bbox,
    parse_near,
    search_stops,
    stops_in_bbox,
)
from transit.tracking import State, tracking, trip_line
from transit.trip_candidates import TZ, Point, TimeType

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


# --- POST /v1/trip-plans (step 4) ---------------------------------------------------

WALK_RADIUS_M = (100, 1500)


def get_now() -> datetime:
    """The current local time; a dependency so tests can fix the clock."""
    return datetime.now(TZ)


class PointIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lat: float
    lon: float


class TripPlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: PointIn
    destination: PointIn
    time: AwareDatetime | NaiveDatetime | None = Field(
        None, description="ISO 8601; without an offset = Asia/Jerusalem local time. Default: now"
    )
    time_type: TimeType = "depart_at"
    sort: Sort = "fastest"
    walk_radius_m: int | None = Field(
        None,
        ge=WALK_RADIUS_M[0],
        le=WALK_RADIUS_M[1],
        description="Straight-line radius for stops at each end; default 500",
    )


class LineOut(BaseModel):
    short_name: str
    line_ref: int
    agency_id: int
    headsign: str


class TripOut(BaseModel):
    id: str
    service_date: date


class CallOut(BaseModel):
    code: int
    name_he: str
    name_en: str | None
    lat: float
    lon: float
    time: datetime
    walk_m: int
    walk_min: int


class OptionOut(BaseModel):
    line: LineOut
    trip: TripOut
    board: CallOut
    alight: CallOut
    leave_at: datetime
    arrive_at: datetime
    total_min: int
    walk_m: int


class WalkOut(BaseModel):
    walk_m: int
    walk_min: int


class TripPlanOut(BaseModel):
    options: list[OptionOut]
    walk_direct: WalkOut
    empty_reason: (
        Literal[
            "no_stops_near_origin",
            "no_stops_near_destination",
            "walk_faster",
            "no_service",
            "no_route",
        ]
        | None
    )
    next_departure: OptionOut | None


def _point(p: PointIn, what: str) -> Point:
    if not in_israel(p.lat, p.lon):
        raise Problem("VALIDATION", 422, f"{what} must be inside Israel")
    return Point(p.lat, p.lon)


def _plan_time(raw: datetime | None, now: datetime, past_min: float, horizon_days: int):
    t = now if raw is None else raw if raw.tzinfo else raw.replace(tzinfo=TZ)
    earliest, latest = now - timedelta(minutes=past_min), now + timedelta(days=horizon_days)
    if not earliest <= t <= latest:
        raise Problem(
            "VALIDATION",
            422,
            f"time must be between {earliest.isoformat(timespec='minutes')}"
            f" and {latest.isoformat(timespec='minutes')}",
        )
    return t.astimezone(TZ)


def _call_out(call) -> CallOut:
    s = call.stop
    return CallOut(
        code=s.code,
        name_he=s.name_he,
        name_en=s.name_en,
        lat=s.lat,
        lon=s.lon,
        time=call.time,
        walk_m=call.walk.walk_m,
        walk_min=call.walk.walk_min,
    )


def _option_out(o: Option) -> OptionOut:
    c = o.candidate
    return OptionOut(
        line=LineOut(
            short_name=c.short_name, line_ref=c.line_ref, agency_id=c.agency_id, headsign=c.headsign
        ),
        trip=TripOut(id=c.trip_id, service_date=c.service_date),
        board=_call_out(o.board),
        alight=_call_out(o.alight),
        leave_at=o.leave_at,
        arrive_at=o.arrive_at,
        total_min=o.total_min,
        walk_m=o.walk_m,
    )


@router.post("/trip-plans", response_model=TripPlanOut)
async def create_trip_plan(
    body: TripPlanIn,
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    now: Annotated[datetime, Depends(get_now)],
) -> TripPlanOut:
    """Up to 5 direct bus options, one per line, for leaving at or arriving by `time`.
    Empty `options` come with `empty_reason` (and `next_departure` for `no_service`)."""
    settings = request.app.state.settings
    req = PlanRequest(
        origin=_point(body.origin, "origin"),
        destination=_point(body.destination, "destination"),
        time=_plan_time(body.time, now, settings.plan_past_minutes, settings.plan_horizon_days),
        time_type=body.time_type,
        sort=body.sort,
        walk_radius_m=body.walk_radius_m or int(settings.stop_radius_m),
    )
    plan = await plan_trip(engine, req, settings=settings, now=now)
    nxt = plan.next_departure
    return TripPlanOut(
        options=[_option_out(o) for o in plan.options],
        walk_direct=WalkOut(walk_m=plan.walk_direct.walk_m, walk_min=plan.walk_direct.walk_min),
        empty_reason=plan.empty_reason,
        next_departure=_option_out(nxt) if nxt else None,
    )


# --- GET /v1/stops/{code}/arrivals (step 5) -------------------------------------------

MAX_INT = 2_147_483_647  # Postgres integer


class ArrivalStopOut(BaseModel):
    code: int
    name_he: str
    name_en: str | None


class ArrivalLineOut(BaseModel):
    line_ref: int
    short_name: str
    headsign: str | None


class BusOut(BaseModel):
    trip: TripOut
    scheduled_at: datetime
    eta: datetime
    minutes: int
    delay_min: int | None
    gps_age_min: int | None
    on_time_pct: float | None
    colour: Colour


class ArrivalsOut(BaseModel):
    stop: ArrivalStopOut
    line: ArrivalLineOut
    live: Literal["ok", "unavailable"]
    as_of: datetime
    buses: list[BusOut]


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
    found = await arrivals(
        engine,
        request.app.state.stride,
        code=code,
        line_ref=line,
        now=now,
        settings=request.app.state.settings,
    )
    return ArrivalsOut(
        stop=ArrivalStopOut(code=found.code, name_he=found.name_he, name_en=found.name_en),
        line=ArrivalLineOut(
            line_ref=found.line_ref, short_name=found.short_name, headsign=found.headsign
        ),
        live=found.live,
        as_of=now,
        buses=[
            BusOut(
                trip=TripOut(id=b.trip_id, service_date=b.service_date),
                **{k: v for k, v in asdict(b).items() if k not in ("trip_id", "service_date")},
            )
            for b in found.buses
        ],
    )


# --- GET /v1/reliability (step 6) -----------------------------------------------------


class ReliabilityLineOut(BaseModel):
    line_ref: int
    short_name: str


class WindowOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_: date = Field(alias="from")
    to: date


class HourOut(BaseModel):
    day_type: Literal["sun_thu", "fri", "sat"]
    hour: int
    on_time_pct: int | None
    median_delay_min: int | None
    p90_delay_min: int | None
    n_buses: int


class SelectedOut(HourOut):
    scope: Literal["hour", "day_type"] | None


class ReliabilityOut(BaseModel):
    line: ReliabilityLineOut
    stop: ArrivalStopOut
    status: Literal["ready", "calculating", "unavailable"]
    retry_after_s: int | None
    computed_at: datetime | None
    window: WindowOut | None
    selected: SelectedOut | None
    hours: list[HourOut]


def _hour_out(figure: Figure) -> dict:
    return {k: v for k, v in asdict(figure).items() if k != "scope"}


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
    """How often the line is on time at the stop (last 30 days). The first request for a
    pair answers `calculating` at once; ask again after `retry_after_s`."""
    settings = request.app.state.settings
    async with engine.connect() as conn:
        found = await line_at_stop(conn, stop, line)
    report = await request.app.state.reliability.get(line, stop)
    when = now if at is None else at if at.tzinfo else at.replace(tzinfo=TZ)
    local = when.astimezone(TZ)
    out = ReliabilityOut(
        line=ReliabilityLineOut(line_ref=line, short_name=found.short_name),
        stop=ArrivalStopOut(code=stop, name_he=found.name, name_en=found.name_en),
        status=report.status,
        retry_after_s=settings.reliability_poll_seconds if report.status == "calculating" else None,
        computed_at=None,
        window=None,
        selected=None,
        hours=[],
    )
    if report.run is None:
        return out
    minimum = settings.reliability_min_buses
    picked = select(report.cells, day_type_of(local.date()), local.hour, min_buses=minimum)
    out.computed_at = report.run.computed_at.astimezone(TZ)
    out.window = WindowOut(from_=report.run.window_from, to=report.run.window_to)
    out.selected = SelectedOut(**asdict(picked))
    out.hours = [
        HourOut(**_hour_out(select(report.cells, c.day_type, c.hour, min_buses=minimum)))
        for c in report.cells
        if c.hour >= 0 and c.n_buses >= minimum
    ]
    return out


# --- GET /v1/trips/{id}/tracking (step 7) ---------------------------------------------


class TrackStopOut(BaseModel):
    code: int
    name_he: str
    name_en: str | None
    lat: float
    lon: float
    scheduled_at: datetime
    expected_at: datetime
    passed: bool


class LastSeenOut(BaseModel):
    lat: float
    lon: float
    at: datetime


class TrackBusOut(BaseModel):
    source: Literal["live", "estimated"]
    state: State
    lat: float
    lon: float
    delay_min: int | None
    gps_age_min: int | None
    last_seen: LastSeenOut | None


class TrackingOut(BaseModel):
    trip: TripOut
    line: ArrivalLineOut
    live: Literal["ok", "unavailable"]
    as_of: datetime
    bus: TrackBusOut
    stops: list[TrackStopOut]


@router.get("/trips/{trip_id}/tracking", response_model=TrackingOut, responses=NOT_FOUND_RESPONSE)
async def get_tracking(
    request: Request,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    now: Annotated[datetime, Depends(get_now)],
    trip_id: Annotated[str, Path(description="trip.id from trip-plans or arrivals")],
    service_date: Annotated[date, Query(description="trip.service_date from the same answer")],
) -> TrackingOut:
    """The trip's stops and where its bus should be now: `live` from recent GPS, else
    `estimated` from the timetable. Live data being unavailable is never an error."""
    found = await tracking(
        engine,
        request.app.state.stride,
        request.app.state.route_lines,
        trip_id=trip_id,
        service_date=service_date,
        now=now,
        settings=request.app.state.settings,
    )
    return TrackingOut(
        trip=TripOut(id=trip_id, service_date=service_date),
        line=ArrivalLineOut(
            line_ref=found.line_ref, short_name=found.short_name, headsign=found.headsign
        ),
        live=found.live,
        as_of=now,
        bus=TrackBusOut(**asdict(found.bus)),
        stops=[TrackStopOut(**asdict(s)) for s in found.stops],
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
    trip_id: Annotated[str, Path(description="trip.id from trip-plans or arrivals")],
) -> ShapeOut:
    """The line to draw for a trip, as [lat, lon] points; fetch it once. `road` follows
    the streets, `stops` is straight lines between stops, `mixed` is some of each."""
    line = await trip_line(
        engine,
        request.app.state.route_lines,
        trip_id=trip_id,
        settings=request.app.state.settings,
    )
    return ShapeOut(
        trip=ShapeTripOut(id=trip_id),
        source=line.source,
        points=[(round(lat, 6), round(lon, 6)) for lat, lon in line.points],
    )
