"""Trip planner rules (step 4 design: docs/superpowers/specs/2026-12-07-trip-planner-design.md).

Plain Python over the candidates trip_candidates.py finds: walking, catchable,
one option per line, sorts, not slower than walking. No clock or database here
except in plan_trip(), so the rules are tested on plain lists.
"""

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncEngine

from transit.planner_live import lookback_start, with_live
from transit.problems import Problem
from transit.settings import Settings
from transit.stride import StrideClient
from transit.trip_candidates import (
    EARTH_RADIUS_M,
    Candidate,
    Point,
    StopPoint,
    TimeType,
    WalkRule,
    count_stops_near,
    find_candidates,
    find_next_departure,
    instant,
    service_windows,
    timetable_loaded,
)

type Sort = Literal["fastest", "least_walking"]


@dataclass(frozen=True)
class Walk:
    walk_m: int
    walk_min: int


@dataclass(frozen=True)
class Call:
    """Boarding or alighting: the stop, the bus's time there, and the walk to/from it."""

    stop: StopPoint
    time: datetime
    walk: Walk


@dataclass(frozen=True)
class Option:
    candidate: Candidate
    board: Call
    alight: Call
    leave_at: datetime
    arrive_at: datetime
    total_min: int
    walk_m: int


@dataclass(frozen=True)
class Choice:
    options: list[Option]
    any_catchable: bool  # some candidate could be caught (before "not slower than walking")
    missed: tuple[Candidate, ...] = ()  # can't be caught at these times


def distance_m(a: Point, b: Point) -> float:
    """Equirectangular distance; the SQL in trip_candidates.py uses the same formula."""
    dlat = math.radians(b.lat - a.lat)
    dlon = math.radians(b.lon - a.lon) * math.cos(math.radians(a.lat))
    return EARTH_RADIUS_M * math.hypot(dlat, dlon)


def walk(distance: float, rule: WalkRule) -> Walk:
    walked = distance * rule.detour_factor
    return Walk(round(walked), math.ceil(walked / (rule.speed_kmh * 1000 / 60)))


def to_option(c: Candidate, *, origin: Point, destination: Point, rule: WalkRule) -> Option:
    to_stop = walk(distance_m(origin, Point(c.board.lat, c.board.lon)), rule)
    # distance_m(point, stop) everywhere, as the SQL radius filter measures it
    from_stop = walk(distance_m(destination, Point(c.alight.lat, c.alight.lon)), rule)
    board = Call(c.board, instant(c.service_date, c.board_s), to_stop)
    alight = Call(c.alight, instant(c.service_date, c.alight_s), from_stop)
    leave_at = board.time - timedelta(minutes=to_stop.walk_min)
    arrive_at = alight.time + timedelta(minutes=from_stop.walk_min)
    return Option(
        candidate=c,
        board=board,
        alight=alight,
        leave_at=leave_at,
        arrive_at=arrive_at,
        total_min=int((arrive_at - leave_at).total_seconds() // 60),
        walk_m=to_stop.walk_m + from_stop.walk_m,
    )


def _catchable(o: Option, time: datetime, time_type: TimeType, now: datetime | None) -> bool:
    if time_type == "depart_at":
        return o.board.time >= time + timedelta(minutes=o.board.walk.walk_min)
    # arrive_by: there in time, and not a bus the rider had to leave for already
    return o.alight.time + timedelta(minutes=o.alight.walk.walk_min) <= time and (
        now is None or o.leave_at >= now
    )


def _not_slower_than_walking(o: Option, time: datetime, time_type: TimeType, direct: Walk):
    if time_type == "depart_at":
        return o.arrive_at <= time + timedelta(minutes=direct.walk_min)
    return o.leave_at >= time - timedelta(minutes=direct.walk_min)


def _sort_key(sort: Sort, time_type: TimeType):
    def fastest(o: Option) -> tuple:
        if time_type == "depart_at":
            return (o.arrive_at, o.walk_m, o.candidate.short_name)
        return (-o.leave_at.timestamp(), o.walk_m, o.candidate.short_name)

    if sort == "fastest":
        return fastest
    return lambda o: (o.walk_m, *fastest(o))


def choose(
    candidates: list[Candidate],
    *,
    origin: Point,
    destination: Point,
    time: datetime,
    time_type: TimeType,
    sort: Sort,
    rule: WalkRule,
    walk_direct: Walk,
    max_options: int,
    now: datetime | None = None,
) -> Choice:
    """walking -> catchable -> not slower than walking -> best per line -> sort -> top N.
    (Walking filter before the per-line pick: under least_walking a line's least-walking
    trip may be slower than walking while another of its trips is not.)"""
    key = _sort_key(sort, time_type)
    options = [to_option(c, origin=origin, destination=destination, rule=rule) for c in candidates]
    missed = tuple(o.candidate for o in options if not _catchable(o, time, time_type, now))
    options = [o for o in options if _catchable(o, time, time_type, now)]
    kept = [o for o in options if _not_slower_than_walking(o, time, time_type, walk_direct)]
    best: dict[tuple[int, str], Option] = {}
    for o in kept:
        line = (o.candidate.agency_id, o.candidate.short_name)  # what the rider sees as a line
        if line not in best or key(o) < key(best[line]):
            best[line] = o
    ranked = sorted(best.values(), key=key)[:max_options]
    return Choice(ranked, any_catchable=bool(options), missed=missed)


type EmptyReason = Literal[
    "no_stops_near_origin", "no_stops_near_destination", "walk_faster", "no_service", "no_route"
]


@dataclass(frozen=True)
class PlanRequest:
    origin: Point
    destination: Point
    time: datetime  # aware
    time_type: TimeType
    sort: Sort
    walk_radius_m: int


@dataclass(frozen=True)
class TripPlan:
    options: list[Option]
    walk_direct: Walk
    empty_reason: EmptyReason | None
    next_departure: Option | None


async def plan_trip(
    engine: AsyncEngine,
    req: PlanRequest,
    *,
    settings: Settings,
    now: datetime,
    stride: StrideClient | None = None,
) -> TripPlan:
    """Query -> rules -> live delays -> rules again -> empty reason, in the design order:
    no stops near origin or destination, walk faster, no service (with the next
    departure), no route."""
    rule = WalkRule(settings.walk_detour_factor, settings.walk_speed_kmh)
    walk_direct = walk(distance_m(req.origin, req.destination), rule)
    radius = req.walk_radius_m

    def empty(reason: EmptyReason, next_departure: Option | None = None) -> TripPlan:
        return TripPlan([], walk_direct, reason, next_departure)

    def pick(candidates):
        return choose(
            candidates,
            origin=req.origin,
            destination=req.destination,
            time=req.time,
            time_type=req.time_type,
            sort=req.sort,
            rule=rule,
            walk_direct=walk_direct,
            max_options=settings.max_options,
            now=now,
        )

    async with engine.connect() as conn:
        if not await timetable_loaded(conn):
            raise Problem("UNAVAILABLE", 503, "timetable not loaded")
        if not await count_stops_near(conn, req.origin, radius):
            return empty("no_stops_near_origin")
        if not await count_stops_near(conn, req.destination, radius):
            return empty("no_stops_near_destination")
        window = timedelta(minutes=settings.plan_window_minutes)
        start, end = (
            (req.time, req.time + window)
            if req.time_type == "depart_at"
            else (req.time - window, req.time)
        )
        searched_from = start
        if stride and req.time_type == "depart_at":
            searched_from = lookback_start(start, settings, now)
        candidates = await find_candidates(
            conn,
            origin=req.origin,
            destination=req.destination,
            radius_m=radius,
            windows=service_windows(searched_from, end),
            time_type=req.time_type,
        )

    choice = pick(candidates)
    gone: set[tuple[str, date]] = set()
    if stride:  # no connection is held while Stride is asked
        adjusted, gone = await with_live(
            engine,
            stride,
            candidates,
            chosen=[o.candidate for o in choice.options],
            missed=list(choice.missed),
            settings=settings,
            now=now,
        )
        choice = pick(adjusted)
    if choice.options:
        return TripPlan(choice.options, walk_direct, None, None)
    if choice.any_catchable:
        return empty("walk_faster")
    async with engine.connect() as conn:
        # The fallback searches a week of departures: within the default radius only
        # (at 1500 m it timed out on the real feed), from no earlier than now, and only
        # rides that beat walking; if just slower ones exist, walking is the answer.
        search = dict(
            origin=req.origin,
            destination=req.destination,
            radius_m=min(radius, settings.stop_radius_m),
            after=max(start, now),
            until=req.time + timedelta(days=settings.plan_horizon_days),
            rule=rule,
            gone=gone,  # a bus that has left is not the next one
        )
        nxt = await find_next_departure(
            conn,
            **search,
            max_door_to_door_s=walk_direct.walk_min * 60,
            timeout_s=settings.plan_next_departure_timeout_s,
        )
    if nxt is None:
        return empty("no_route")
    if not nxt.beats_walking:
        return empty("walk_faster")
    option = to_option(nxt.candidate, origin=req.origin, destination=req.destination, rule=rule)
    return empty("no_service", option)
