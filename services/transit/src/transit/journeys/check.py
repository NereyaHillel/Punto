"""The live check of a route on screen (transfers design §5): each bus from arrivals, the
changes with expected times, and how much to trust the route now. Called every 30 s
for each card."""

import asyncio
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.journeys.choose import Connection, Journey, Leg, LegCall, next_bus_after
from transit.journeys.plan import PlannedOption, judge, pairs_of
from transit.journeys.timetable import LineInfo, change_walk
from transit.live import Arrivals, Bus, PassedBus, arrivals, locate_trip, trip_stops
from transit.planner import Walk, distance_m, walk
from transit.problems import Problem
from transit.reliability import Pair, ReliabilityService, Report
from transit.settings import Settings
from transit.stride import StrideClient
from transit.trip_candidates import Live, Point, StopPoint, WalkRule, instant
from transit.typical_delay import OnTheRoad, delays_at


@dataclass(frozen=True)
class LegRef:
    trip_id: str
    service_date: date
    line_ref: int
    board_code: int
    alight_code: int
    board_index: int | None = None  # the stop's position in the trip (loop lines)
    alight_index: int | None = None


@dataclass(frozen=True)
class LegState:
    minutes: int | None
    eta: datetime
    delay_min: int | None
    gps_age_min: int | None
    passed: Literal["no", "maybe", "yes"]
    passed_at: datetime | None = None  # when it left the stop, by its delay (if passed)
    boarded: bool = False  # its GPS was past the boarding stop: a rider who took it is on it
    looked_for: bool = True  # live data was looked at for this very bus
    live_available: bool = True


@dataclass(frozen=True)
class JourneyState:
    legs: list[LegState]
    option: PlannedOption  # its connections carry the live slack, risk and fallback
    catchable: bool
    reports: dict[Pair, Report]


async def _scheduled(engine: AsyncEngine, ref: LegRef):
    async with engine.connect() as conn:
        stops = await trip_stops(conn, ref.trip_id)
    if not stops:
        raise Problem("NOT_FOUND", 404, f"no trip {ref.trip_id}")

    def at(index: int | None, code: int, after: int) -> int | None:
        if index is not None:  # where the plan said: it must be that stop
            ok = after < index < len(stops) and stops[index].code == code
            return index if ok else None
        return next((i for i, s in enumerate(stops) if i > after and s.code == code), None)

    board = at(ref.board_index, ref.board_code, -1)
    if board is None:
        raise Problem("VALIDATION", 422, f"trip {ref.trip_id} does not stop at {ref.board_code}")
    alight = at(ref.alight_index, ref.alight_code, board)
    if alight is None:
        raise Problem(
            "VALIDATION",
            422,
            f"trip {ref.trip_id} does not reach {ref.alight_code} after {ref.board_code}",
        )
    return stops, board, alight


def _point(s, names: dict[int, tuple[str, str | None]]) -> StopPoint:
    name_he, name_en = names.get(s.code, ("", None))
    return StopPoint(s.code, name_he, name_en, s.lat, s.lon)


async def _names(engine: AsyncEngine, codes: set[int]) -> dict[int, tuple[str, str | None]]:
    """Stop names by code (a station's platforms share one: any of them will do)."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT code, name, name_en FROM gtfs.stops WHERE code = ANY(:codes)"),
            {"codes": sorted(codes)},
        )
        return {r.code: (r.name, r.name_en) for r in rows}


async def check_journey(
    store,
    engine: AsyncEngine,
    stride: StrideClient,
    reliability: ReliabilityService,
    legs: list[LegRef],
    *,
    now: datetime,
    settings: Settings,
) -> JourneyState:
    scheduled = [await _scheduled(engine, ref) for ref in legs]
    names = await _names(engine, {r.board_code for r in legs} | {r.alight_code for r in legs})
    found: list[Arrivals] = await asyncio.gather(
        *(
            arrivals(
                engine,
                stride,
                reliability,
                code=ref.board_code,
                line_ref=ref.line_ref,
                now=now,
                settings=settings,
            )
            for ref in legs
        )
    )
    rule = WalkRule(settings.walk_detour_factor, settings.walk_speed_kmh)
    states: list[LegState] = []
    built: list[Leg] = []
    for ref, (stops, b, a), live in zip(legs, scheduled, found, strict=True):
        board_s, alight_s = stops[b].departure_s, stops[a].arrival_s
        sched_board = instant(ref.service_date, board_s)
        sched_alight = instant(ref.service_date, alight_s)
        bus: Bus | None = None
        gone: PassedBus | None = None
        if live.live == "ok":
            bus = next(
                (
                    x
                    for x in live.buses
                    if x.trip_id == ref.trip_id and x.service_date == ref.service_date
                ),
                None,
            )
            gone = next(
                (
                    x
                    for x in live.passed
                    if x.trip_id == ref.trip_id and x.service_date == ref.service_date
                ),
                None,
            )
        delay = (
            timedelta(minutes=bus.delay_min) if bus and bus.delay_min is not None else timedelta(0)
        )
        # Where the rider gets off it may be later still. A bus they are already on counts
        # too, until it gets there: after that the change is behind them.
        alight_delay = delay
        seen_bus = bus or gone
        located = seen_bus.located if seen_bus else None
        if seen_bus is None and live.live == "ok" and sched_board < now:
            # A long ride: arrivals forgets a bus some time after its boarding time.
            located = await locate_trip(
                engine,
                stride,
                line_ref=ref.line_ref,
                trip_id=ref.trip_id,
                service_date=ref.service_date,
                stops=stops,
                now=now,
                settings=settings,
            )
        if located and (located.at_terminal or located.segment < a):
            late = await delays_at(
                reliability,
                OnTheRoad(ref.line_ref, stops, ref.service_date, located, [a]),
                settings=settings,
                now=now,
            )
            alight_delay = timedelta(seconds=late[a])
        eta = bus.eta if bus else sched_board
        boards = gone.expected_at if gone else eta
        states.append(
            LegState(
                minutes=bus.minutes if bus else max(0, int((eta - now).total_seconds() // 60)),
                eta=eta,
                delay_min=bus.delay_min if bus else None,
                gps_age_min=bus.gps_age_min if bus else None,
                passed="no" if gone is None else ("yes" if gone.seen_past else "maybe"),
                passed_at=gone.expected_at if gone else None,
                boarded=bool(gone and gone.seen_past)
                or bool(located and not located.at_terminal and located.segment >= b),
                # Arrivals lists a few buses only: a trip it didn't list was not looked for.
                looked_for=seen_bus is not None,
                live_available=live.live == "ok",
            )
        )
        # Also for a bus that may have passed: it was seen, if only before the stop.
        age = bus.gps_age_min if bus else gone.gps_age_min if gone and not gone.seen_past else None
        built.append(
            Leg(
                line=LineInfo(ref.line_ref, 0, live.short_name),
                headsign=live.headsign or "",
                trip_id=ref.trip_id,
                service_date=ref.service_date,
                board=LegCall(_point(stops[b], names), boards, sched_board),
                alight=LegCall(_point(stops[a], names), sched_alight + alight_delay, sched_alight),
                trip_start=instant(ref.service_date, stops[0].departure_s),
                live=None if age is None else Live(int(delay.total_seconds()), age),
                board_index=b,
                alight_index=a,
            )
        )

    connections = []
    for i in range(len(built) - 1):
        a, b = built[i].alight.stop, built[i + 1].board.stop
        between = _between(store, a, b, settings, rule)
        gap = (built[i + 1].board.time - built[i].alight.time).total_seconds() // 60
        slack = int(gap) - between.walk_min
        connections.append(
            Connection(between, slack, _fallback(store, legs[i + 1], scheduled[i + 1], settings))
        )

    journey = Journey(
        legs=tuple(built),
        connections=tuple(connections),
        access=Walk(0, 0),
        egress=Walk(0, 0),
        leave_at=built[0].board.time,
        arrive_at=built[-1].alight.time,
        total_min=int((built[-1].alight.time - built[0].board.time).total_seconds() // 60),
        walk_m=sum(c.walk.walk_m for c in connections),
        slower_than_walking=False,
    )
    reports = await reliability.reports(pairs_of(journey))
    option = _judge(journey, states, reports, settings=settings, now=now)
    broken = any(c.slack_min < 0 for c in connections)
    return JourneyState(states, option, states[0].passed != "yes" and not broken, reports)


def _judge(
    journey: Journey,
    states: list[LegState],
    reports: dict[Pair, Report],
    *,
    settings: Settings,
    now: datetime,
    boarded: bool = False,
) -> PlannedOption:
    first = states[0]
    return judge(
        journey,
        reports,
        settings=settings,
        now=now,
        live_available=first.live_available,
        checked=first.looked_for,
        broken=tuple(c.slack_min < 0 for c in journey.connections),
        may_have_passed=first.passed == "maybe",
        boarded=boarded,
    )


def judge_ahead(
    state: JourneyState, current: int, *, riding: bool, settings: Settings, now: datetime
) -> PlannedOption:
    """The whole trip, coloured by what is still ahead of a rider at leg `current`: the bus
    they wait for, or, `riding` one that was seen past their stop, the changes after it."""
    journey = state.option.journey
    ahead = replace(journey, legs=journey.legs[current:], connections=journey.connections[current:])
    states = state.legs[current:]
    boarded = riding and states[0].boarded
    judged = _judge(ahead, states, state.reports, settings=settings, now=now, boarded=boarded)
    return replace(state.option, trust=judged.trust, reason=judged.reason)


def _between(store, a: StopPoint, b: StopPoint, settings: Settings, rule: WalkRule) -> Walk:
    """The change's walk: the planner's footpath (real when known), else the estimate."""
    if a.code == b.code and (a.lat, a.lon) == (b.lat, b.lon):
        return Walk(0, 0)
    snapshot = store.snapshot() if store is not None else None
    if snapshot is not None:
        net = snapshot.network
        ia, ib = net.index_at(a.code, a.lat, a.lon), net.index_at(b.code, b.lat, b.lon)
        if ia is not None and ib is not None:
            return change_walk(net, ia, ib, settings)
    return walk(distance_m(Point(a.lat, a.lon), Point(b.lat, b.lon)), rule)


def _fallback(store, ref: LegRef, scheduled, settings: Settings) -> int | None:
    """The bus after the planned one, of the next line at the change stop: from the
    timetable in memory, the same way the plan found it."""
    snapshot = store.snapshot() if store is not None else None
    if snapshot is None or ref.service_date not in snapshot.runs:
        return None
    line = snapshot.trips.lines.get(ref.line_ref)
    if line is None:
        return None
    stops, board, _ = scheduled
    return next_bus_after(
        snapshot.trips,
        snapshot.runs[ref.service_date],
        snapshot.network.index_of_code(ref.board_code),
        (line.agency_id, line.short_name),
        stops[board].departure_s,
        ahead_min=settings.journey_fallback_ahead_minutes,
    )
