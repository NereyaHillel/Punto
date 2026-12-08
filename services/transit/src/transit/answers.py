"""What transit answers, as REST endpoints (api.py) and MCP tools (mcp_server.py) both
give it: the response models and the function behind each. Input checks that REST and
MCP share raise Problem here."""

import asyncio
import logging
from dataclasses import asdict
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, NaiveDatetime
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.live import Colour, arrivals, line_at_stop
from transit.nominatim import Lang, NamedPlace, NominatimClient, NominatimUnavailable
from transit.planner import Option, PlanRequest, Sort, plan_trip
from transit.problems import Problem
from transit.reliability import Figure, ReliabilityService, day_type_of, select
from transit.route_line import LineCache
from transit.settings import Settings
from transit.stop_search import in_israel, is_stop_code, parse_near, search_stops
from transit.stride import StrideClient
from transit.tracking import State, tracking
from transit.trip_candidates import TZ, Point, TimeType

log = logging.getLogger(__name__)

Q_MIN, Q_MAX = 2, 100
PLACES_STOPS = 5  # Nominatim returns up to 5 places too


def get_now() -> datetime:
    """The current local time; a dependency so tests can fix the clock."""
    return datetime.now(TZ)


# --- places ---------------------------------------------------------------------------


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


async def _named_places(nominatim: NominatimClient, q: str, lang: Lang) -> list[NamedPlace] | None:
    """Nominatim results, or None when it is down, slow or busy (never an error).
    A stop code is not looked up: Nominatim would spend its rate limit on house numbers."""
    if is_stop_code(q):
        return []
    try:
        return await nominatim.search(q, lang)
    except NominatimUnavailable as exc:
        log.warning("Nominatim unavailable: %s", exc)
        return None


async def places(
    engine: AsyncEngine,
    nominatim: NominatimClient,
    settings: Settings,
    *,
    q: str,
    near: str | None,
    lang: Lang = "he",
) -> PlacesOut:
    q = check_q(q)
    near_point = parse_near(near) if near else None
    stops, named = await asyncio.gather(
        search_stops(
            engine,
            q,
            limit=PLACES_STOPS,
            near=near_point,
            min_similarity=settings.stop_search_min_similarity,
        ),
        _named_places(nominatim, q, lang),
    )
    items: list[StopPlaceOut | NamedPlaceOut] = [StopPlaceOut(**asdict(s)) for s in stops]
    items += [NamedPlaceOut(**asdict(p)) for p in named or []]
    return PlacesOut(items=items, places_unavailable=named is None)


# --- trip plans -----------------------------------------------------------------------

WALK_RADIUS_M = (100, 1500)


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
    time: datetime  # expected: the timetable time shifted by a live bus's delay
    scheduled_time: datetime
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
    delay_min: int | None  # null (with gps_age_min) = timetable times only
    gps_age_min: int | None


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


def _call_out(call, delay: timedelta) -> CallOut:
    s = call.stop
    return CallOut(
        code=s.code,
        name_he=s.name_he,
        name_en=s.name_en,
        lat=s.lat,
        lon=s.lon,
        time=call.time,
        scheduled_time=call.time - delay,
        walk_m=call.walk.walk_m,
        walk_min=call.walk.walk_min,
    )


def _option_out(o: Option) -> OptionOut:
    c = o.candidate
    delay = timedelta(seconds=c.live.delay_s if c.live else 0)
    return OptionOut(
        line=LineOut(
            short_name=c.short_name, line_ref=c.line_ref, agency_id=c.agency_id, headsign=c.headsign
        ),
        trip=TripOut(id=c.trip_id, service_date=c.service_date),
        board=_call_out(o.board, delay),
        alight=_call_out(o.alight, delay),
        leave_at=o.leave_at,
        arrive_at=o.arrive_at,
        total_min=o.total_min,
        walk_m=o.walk_m,
        delay_min=round(c.live.delay_s / 60) if c.live else None,
        gps_age_min=c.live.gps_age_min if c.live else None,
    )


async def trip_plan(
    engine: AsyncEngine,
    settings: Settings,
    *,
    body: TripPlanIn,
    now: datetime,
    stride: StrideClient | None = None,
) -> TripPlanOut:
    req = PlanRequest(
        origin=_point(body.origin, "origin"),
        destination=_point(body.destination, "destination"),
        time=_plan_time(body.time, now, settings.plan_past_minutes, settings.plan_horizon_days),
        time_type=body.time_type,
        sort=body.sort,
        walk_radius_m=body.walk_radius_m or int(settings.stop_radius_m),
    )
    plan = await plan_trip(engine, req, settings=settings, now=now, stride=stride)
    nxt = plan.next_departure
    return TripPlanOut(
        options=[_option_out(o) for o in plan.options],
        walk_direct=WalkOut(walk_m=plan.walk_direct.walk_m, walk_min=plan.walk_direct.walk_min),
        empty_reason=plan.empty_reason,
        next_departure=_option_out(nxt) if nxt else None,
    )


# --- arrivals -------------------------------------------------------------------------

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


class PassedBusOut(BaseModel):
    """A bus that has left this stop (`seen_past`), or by its delay should have: its
    last GPS was still before the stop, so say "may have passed", not "passed"."""

    trip: TripOut
    scheduled_at: datetime
    expected_at: datetime
    delay_min: int
    seen_past: bool


class ColourRuleOut(BaseModel):
    """The thresholds behind `colour`: green needs GPS no older than `gps_fresh_min` and
    `on_time_pct` of at least `on_time_pct_green`; red means no GPS within `gps_stale_min`."""

    gps_fresh_min: float
    gps_stale_min: float
    on_time_pct_green: float


class ArrivalsOut(BaseModel):
    stop: ArrivalStopOut
    line: ArrivalLineOut
    live: Literal["ok", "unavailable"]
    as_of: datetime
    colour_rule: ColourRuleOut
    buses: list[BusOut]
    passed: list[PassedBusOut]


async def arrivals_answer(
    engine: AsyncEngine,
    stride: StrideClient,
    settings: Settings,
    *,
    code: int,
    line_ref: int,
    now: datetime,
) -> ArrivalsOut:
    found = await arrivals(engine, stride, code=code, line_ref=line_ref, now=now, settings=settings)
    return ArrivalsOut(
        stop=ArrivalStopOut(code=found.code, name_he=found.name_he, name_en=found.name_en),
        line=ArrivalLineOut(
            line_ref=found.line_ref, short_name=found.short_name, headsign=found.headsign
        ),
        live=found.live,
        as_of=now,
        colour_rule=ColourRuleOut(
            gps_fresh_min=settings.gps_fresh_minutes,
            gps_stale_min=settings.gps_stale_minutes,
            on_time_pct_green=settings.on_time_pct_green,
        ),
        buses=[
            BusOut(
                trip=TripOut(id=b.trip_id, service_date=b.service_date),
                **{k: v for k, v in asdict(b).items() if k not in ("trip_id", "service_date")},
            )
            for b in found.buses
        ],
        passed=[
            PassedBusOut(
                trip=TripOut(id=b.trip_id, service_date=b.service_date),
                scheduled_at=b.scheduled_at,
                expected_at=b.expected_at,
                delay_min=b.delay_min,
                seen_past=b.seen_past,
            )
            for b in found.passed
        ],
    )


# --- reliability ----------------------------------------------------------------------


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
    window_days: int  # how many days of history the figures cover
    selected: SelectedOut | None
    hours: list[HourOut]


def _hour_out(figure: Figure) -> dict:
    return {k: v for k, v in asdict(figure).items() if k != "scope"}


async def reliability_answer(
    engine: AsyncEngine,
    reliability: ReliabilityService,
    settings: Settings,
    *,
    line_ref: int,
    code: int,
    at: datetime | None,
    now: datetime,
) -> ReliabilityOut:
    async with engine.connect() as conn:
        found = await line_at_stop(conn, code, line_ref)
    report = await reliability.get(line_ref, code)
    when = now if at is None else at if at.tzinfo else at.replace(tzinfo=TZ)
    local = when.astimezone(TZ)
    out = ReliabilityOut(
        line=ReliabilityLineOut(line_ref=line_ref, short_name=found.short_name),
        stop=ArrivalStopOut(code=code, name_he=found.name, name_en=found.name_en),
        status=report.status,
        retry_after_s=settings.reliability_poll_seconds if report.status == "calculating" else None,
        computed_at=None,
        window=None,
        window_days=settings.reliability_window_days,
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


# --- tracking -------------------------------------------------------------------------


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


async def tracking_answer(
    engine: AsyncEngine,
    stride: StrideClient,
    lines: LineCache,
    settings: Settings,
    *,
    trip_id: str,
    service_date: date,
    now: datetime,
) -> TrackingOut:
    found = await tracking(
        engine,
        stride,
        lines,
        trip_id=trip_id,
        service_date=service_date,
        now=now,
        settings=settings,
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


class BusPositionOut(BaseModel):
    """Tracking for an AI: the next few stops instead of the whole trip."""

    trip: TripOut
    line: ArrivalLineOut
    live: Literal["ok", "unavailable"]
    as_of: datetime
    bus: TrackBusOut
    next_stops: list[TrackStopOut]
    stops_remaining: int


def next_stops_only(found: TrackingOut, count: int) -> BusPositionOut:
    ahead = [s for s in found.stops if not s.passed]
    return BusPositionOut(
        **{name: getattr(found, name) for name in ("trip", "line", "live", "as_of", "bus")},
        next_stops=ahead[:count],
        stops_remaining=len(ahead),
    )
