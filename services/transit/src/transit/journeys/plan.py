"""A trip plan with changes (transfers design §3-§6): search the timetable in memory,
pick the options, check the first bus against live data, and say how much to trust each
route from the figures already computed."""

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal

import numpy as np
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.green import minutes_until
from transit.journeys.choose import (
    Journey,
    Leg,
    LegCall,
    choose,
    is_catchable,
    order,
    to_journey,
    with_times,
)
from transit.journeys.closer import Reach, closer_stops
from transit.journeys.raptor import Access, Found, Ride, search
from transit.journeys.roomier import roomier
from transit.journeys.store import JourneyStore, Snapshot
from transit.journeys.timetable import Network
from transit.journeys.trust import (
    RISKS,
    Basis,
    ChangeFacts,
    FirstBus,
    LineFacts,
    Reason,
    Risk,
    Trust,
    connection_risk,
    room_needed,
    route_trust,
)
from transit.planner import PlanRequest, Walk, distance_m, walk
from transit.planner_live import lookback_start, with_live
from transit.problems import Problem
from transit.reliability import Pair, ReliabilityService, Report, usable_figure
from transit.settings import Settings
from transit.stride import StrideClient
from transit.trip_candidates import TZ, Candidate, Point, WalkRule, instant, midnight
from transit.walking import WalkingClient, WalkingUnavailable, walk_from_distance

log = logging.getLogger(__name__)

type JourneyEmpty = Literal[
    "no_stops_near_origin", "no_stops_near_destination", "no_service", "no_route"
]


@dataclass(frozen=True)
class PlannedOption:
    journey: Journey
    risks: tuple[tuple[Risk, Basis], ...]  # one per connection
    trust: Trust
    reason: Reason | None


@dataclass(frozen=True)
class JourneyPlan:
    options: list[PlannedOption]
    walk_direct: Walk
    walk_suggested: bool
    empty_reason: JourneyEmpty | None
    next_departure: PlannedOption | None


# --- how much to trust it --------------------------------------------------------------------


def pairs_of(journey: Journey) -> set[Pair]:
    """The figures `judge` needs: each bus where it is boarded, and the incoming bus of each
    change where the rider gets off it."""
    boards = {(leg.line.line_ref, leg.board.stop.code) for leg in journey.legs}
    changes = {(leg.line.line_ref, leg.alight.stop.code) for leg in journey.legs[:-1]}
    return boards | changes


def judge(
    journey: Journey,
    reports: dict[Pair, Report],
    *,
    settings: Settings,
    now: datetime,
    live_available: bool,
    checked: bool = True,
    broken: tuple[bool, ...] | None = None,
    may_have_passed: bool = False,
    boarded: bool = False,
) -> PlannedOption:
    """Risk of each change and the route's colour, from what is known now."""

    def figure(leg: Leg, call: LegCall):
        report = reports[leg.line.line_ref, call.stop.code]
        return usable_figure(report, call.scheduled_time, settings=settings, now=now)

    first = journey.legs[0]
    lines = []
    for leg in journey.legs:
        fig = figure(leg, leg.board)
        lines.append(
            LineFacts(
                leg.line.short_name,
                leg.board.stop.code,
                fig.on_time_pct if fig else None,
                leg.board.stop.name_he,
                leg.board.stop.name_en,
                steady_pct=fig.steady_pct if fig else None,
            )
        )
    changes = []
    for i, c in enumerate(journey.connections):
        incoming = journey.legs[i]
        fig = figure(incoming, incoming.alight)
        changes.append(
            ChangeFacts(
                c.slack_min,
                incoming.line.short_name,
                incoming.alight.stop.code,
                fig,
                live_broken=bool(broken and broken[i]),
                stop_name_he=incoming.alight.stop.name_he,
                stop_name_en=incoming.alight.stop.name_en,
            )
        )
    first_bus = FirstBus(
        gps_age_min=first.live.gps_age_min if first.live else None,
        started_min_ago=(now - first.trip_start).total_seconds() / 60,
        live_available=live_available,
        checked=checked,
        minutes=minutes_until(first.board.time, now),
        may_have_passed=may_have_passed,
        boarded=boarded,
    )
    trust, reason = route_trust(first_bus, lines, changes, settings)
    risks = tuple(connection_risk(c, settings) for c in changes)
    return PlannedOption(journey, risks, trust, reason)


def _worst(o: PlannedOption) -> int:
    return max((RISKS.index(risk) for risk, _ in o.risks), default=0)


async def _safer(o: PlannedOption, with_room, *, time_type, settings: Settings) -> PlannedOption:
    """The option, or when a change will probably be missed, the same lines with a safer one:
    the rider would end up waiting for that later bus anyway."""
    if RISKS[_worst(o)] != "likely_miss":
        return o
    extra = timedelta(minutes=settings.transfer_safer_max_extra_minutes)
    # Room for the line's bad day; if that takes too long, at least for its usual delay.
    for bad_day in (True, False):
        other = await with_room(o, bad_day=bad_day)
        if other is None or _worst(other) >= _worst(o):
            continue
        if time_type == "depart_at":
            longer = other.journey.arrive_at - o.journey.arrive_at
        else:
            longer = o.journey.leave_at - other.journey.leave_at
        if longer <= extra:
            return other
    return o


# --- live first bus ----------------------------------------------------------------------------


class _Recorder:
    """Stride as with_live sees it, remembering which lines it asked and which answered."""

    def __init__(self, stride: StrideClient):
        self._stride = stride
        self.asked: set[int] = set()
        self.answered: set[int] = set()

    async def live_positions_within(self, line_refs, seconds):
        lines = list(line_refs)
        self.asked |= set(lines)
        got = await self._stride.live_positions_within(lines, seconds)
        self.answered |= set(got)
        return got


def _candidate(leg: Leg) -> Candidate:
    base = midnight(leg.service_date)
    return Candidate(
        trip_id=leg.trip_id,
        service_date=leg.service_date,
        line_ref=leg.line.line_ref,
        agency_id=leg.line.agency_id,
        short_name=leg.line.short_name,
        headsign=leg.headsign,
        board=leg.board.stop,
        board_s=int((leg.board.time - base).total_seconds()),
        alight=leg.alight.stop,
        alight_s=int((leg.alight.time - base).total_seconds()),
    )


def _ride(leg: Leg) -> tuple[str, date, int, int]:
    return leg.trip_id, leg.service_date, leg.board.stop.code, leg.alight.stop.code


def _rides(x: Journey) -> tuple:
    return tuple(map(_ride, x.legs))


def _shift(leg: Leg, c: Candidate) -> Leg:
    return replace(
        leg,
        board=LegCall(leg.board.stop, instant(c.service_date, c.board_s), leg.board.scheduled_time),
        alight=LegCall(
            leg.alight.stop, instant(c.service_date, c.alight_s), leg.alight.scheduled_time
        ),
        live=c.live,
    )


async def _live_first_bus(
    engine,
    stride,
    reliability,
    journeys: list[Journey],
    chosen: list[Journey],
    missed: list[Journey],
    *,
    settings,
    now,
) -> tuple[list[Journey], _Recorder]:
    recorder = _Recorder(stride)
    # Two routes can take the same bus between different stops: each keeps its own times.
    firsts = {_ride(x.legs[0]): _candidate(x.legs[0]) for x in journeys}
    adjusted, gone = await with_live(
        engine,
        recorder,
        reliability,
        list(firsts.values()),
        chosen=[firsts[_ride(x.legs[0])] for x in chosen],
        missed=[firsts[_ride(x.legs[0])] for x in missed],
        settings=settings,
        now=now,
    )
    by_ride = {(c.trip_id, c.service_date, c.board.code, c.alight.code): c for c in adjusted}
    kept = []
    for x in journeys:
        first = x.legs[0]
        c = by_ride.get(_ride(first))
        if c is None and (first.trip_id, first.service_date) in gone:
            continue  # its first bus has left
        if c is not None and c.live is not None:
            x = with_times(x, (_shift(x.legs[0], c), *x.legs[1:]))
            if x.connections and x.connections[0].slack_min < settings.transfer_min_slack_minutes:
                continue  # the late first bus breaks the change
        kept.append(x)
    return kept, recorder


# --- the plan ----------------------------------------------------------------------------------


def _days(snapshot: Snapshot, day: date) -> list[tuple[date, int]]:
    return [
        (day + timedelta(days=k), k * 86400)
        for k in (-1, 0, 1)
        if day + timedelta(days=k) in snapshot.runs
    ]


def _search(snapshot, day, access, egress, t0, t1, time_type, settings, max_runs=None):
    days = _days(snapshot, day)
    if not days:
        return []
    kwargs = {} if max_runs is None else {"max_runs": max_runs}
    return search(
        snapshot.network,
        snapshot.trips,
        days,
        access=access,
        egress=egress,
        t0_s=t0,
        t1_s=t1,
        time_type=time_type,
        max_buses=settings.journey_max_buses,
        min_slack_s=settings.transfer_min_slack_minutes * 60,
        runs=np.vstack([snapshot.runs[d] for d, _ in days]),
        **kwargs,
    )


@dataclass(frozen=True)
class EndWalks:
    access: dict[int, Walk]  # stop -> the walk from the origin to it
    egress: dict[int, Walk]  # stop -> the walk from it to the destination
    direct: Walk  # walking the whole way


async def real_walks(
    walking: WalkingClient | None,
    req: PlanRequest,
    network,
    access: list[tuple[int, float]],
    egress: list[tuple[int, float]],
    settings: Settings,
) -> EndWalks:
    """The walks at both ends and the whole way, along real footpaths where OSRM answers
    (walking-routes design), else the straight-line estimate. A stop whose real walk is
    over walk_real_drop_factor x the walking radius is dropped, unless the rider chose it."""
    rule = WalkRule(settings.walk_detour_factor, settings.walk_speed_kmh)
    straight = distance_m(req.origin, req.destination)
    failed: list[str] = []

    async def table(sources: list[Point], destinations: list[Point]):
        if walking is None or not sources or not destinations:
            return None
        try:
            return await walking.table(sources, destinations)
        except WalkingUnavailable as exc:
            failed.append(str(exc))
            return None

    async def route():
        if walking is None or straight > settings.walk_paths_max_m:
            return None
        try:
            return await walking.route(req.origin, req.destination)
        except WalkingUnavailable as exc:
            failed.append(str(exc))
            return None

    def stop_point(i: int) -> Point:
        st = network.stops[i]
        return Point(st.lat, st.lon)

    to_stops, from_stops, direct = await asyncio.gather(
        table([req.origin], [stop_point(i) for i, _ in access]),
        table([stop_point(i) for i, _ in egress], [req.destination]),
        route(),
    )
    if failed:
        log.warning("walking engine unavailable (%s): estimated walks", failed[0])
    limit = settings.walk_real_drop_factor * req.walk_radius_m

    def pick(cands, reals, chosen: bool) -> dict[int, Walk]:
        out: dict[int, Walk] = {}
        for k, (i, metres) in enumerate(cands):
            real = reals[k] if reals is not None else None
            if real is None:
                out[i] = walk(metres, rule)
            elif chosen or real <= limit:
                out[i] = walk_from_distance(real, settings.walk_speed_kmh)
        return out

    return EndWalks(
        pick(access, to_stops[0] if to_stops else None, req.origin.stop_code is not None),
        pick(
            egress,
            [row[0] for row in from_stops] if from_stops else None,
            req.destination.stop_code is not None,
        ),
        walk_from_distance(direct.distance_m, settings.walk_speed_kmh)
        if direct is not None
        else walk(straight, rule),
    )


def usable_end(point: Point, network: Network, serving: frozenset[int]) -> Point:
    """The point without its `stop_code` when no bus serves that stop the way the rider needs
    (`serving`: where they can board, or get off). A bus station has separate platforms for
    each, so the stops near it are used instead."""
    if point.stop_code is None:
        return point
    platforms = network.index_of_code(point.stop_code)
    if not platforms or any(i in serving for i in platforms):
        return point  # an unknown code is refused later
    return replace(point, stop_code=None)


def _seconds(moment: datetime, day: date) -> int:
    return int((moment - midnight(day)).total_seconds())


async def plan_journeys(
    store: JourneyStore,
    engine: AsyncEngine,
    req: PlanRequest,
    *,
    settings: Settings,
    now: datetime,
    stride: StrideClient | None,
    reliability: ReliabilityService,
    walking: WalkingClient | None = None,
) -> JourneyPlan:
    snapshot = store.snapshot()

    window = timedelta(minutes=settings.plan_window_minutes)
    start, end = (
        (req.time, req.time + window)
        if req.time_type == "depart_at"
        else (req.time - window, req.time)
    )
    if stride and req.time_type == "depart_at":
        start = lookback_start(start, settings, now)
    day = start.astimezone(TZ).date()
    if snapshot is None or day not in snapshot.runs:
        raise Problem("UNAVAILABLE", 503, "journey planner is loading the timetable")
    network = snapshot.network
    radius = req.walk_radius_m
    req = replace(
        req,
        origin=usable_end(req.origin, network, snapshot.trips.boarding),
        destination=usable_end(req.destination, network, snapshot.trips.alighting),
    )

    def ends(point: Point, what: str) -> list[tuple[int, float]]:
        """(stop, straight metres) the rider may walk to or from."""
        if point.stop_code is not None:  # that stop's platforms only, each walked to
            found = [
                (i, distance_m(point, Point(st.lat, st.lon)))
                for i in network.index_of_code(point.stop_code)
                for st in [network.stops[i]]
            ]
            if not found:
                raise Problem("VALIDATION", 422, f"{what} stop_code is not a bus stop")
            return found
        return network.near(point.lat, point.lon, radius)

    walks = await real_walks(
        walking,
        req,
        network,
        ends(req.origin, "origin"),
        ends(req.destination, "destination"),
        settings,
    )
    walk_direct = walks.direct
    walk_suggested = walk_direct.walk_min <= settings.walk_only_max_minutes

    def empty(reason: JourneyEmpty, nxt: PlannedOption | None = None) -> JourneyPlan:
        return JourneyPlan([], walk_direct, walk_suggested, reason, nxt)

    access = [Access(i, w.walk_min * 60) for i, w in walks.access.items()]
    egress = [Access(i, w.walk_min * 60) for i, w in walks.egress.items()]
    if not access:
        return empty("no_stops_near_origin")
    if not egress:
        return empty("no_stops_near_destination")

    async def closer(found: list[Found], reach: Reach) -> list[Found]:
        """The same buses, from the stops with the least walking."""
        return await asyncio.to_thread(
            closer_stops,
            found,
            network,
            access=walks.access,
            egress=walks.egress,
            reach=reach,
            settings=settings,
        )

    def journeys_of(found, on: date) -> list[Journey]:
        return [
            to_journey(
                f,
                network,
                snapshot.trips,
                request_date=on,
                access=walks.access,
                egress=walks.egress,
                settings=settings,
                walk_direct=walk_direct,
                runs=snapshot.runs,
            )
            for f in found
        ]

    found = await asyncio.to_thread(
        _search,
        snapshot,
        day,
        access,
        egress,
        _seconds(start, day),
        _seconds(end, day),
        req.time_type,
        settings,
    )
    reach = (
        Reach(_seconds(req.time, day))  # not `start`, which looks back for late buses
        if req.time_type == "depart_at"
        else Reach(_seconds(now, day), _seconds(req.time, day))
    )
    found = await closer(found, reach)
    journeys = journeys_of(found, day)
    found_of = {_rides(x): f for x, f in zip(journeys, found, strict=True)}

    def pick(xs: list[Journey]) -> list[Journey]:
        return choose(
            xs, time=req.time, time_type=req.time_type, sort=req.sort, settings=settings, now=now
        )

    chosen = pick(journeys)
    live_lines: set[int] | None = None
    recorder = None
    if stride and journeys:
        missed = [x for x in journeys if not is_catchable(x, req.time, req.time_type, now)]
        journeys, recorder = await _live_first_bus(
            engine, stride, reliability, journeys, chosen, missed, settings=settings, now=now
        )
        live_lines = recorder.answered
        chosen = pick(journeys)

    def available(x: Journey) -> bool:
        line = x.legs[0].line.line_ref
        if stride is None:
            return False
        if recorder is None or line not in recorder.asked:
            return True  # not asked (not about now): nothing says live data is down
        return line in (live_lines or set())

    def checked(x: Journey) -> bool:
        return recorder is not None and x.legs[0].line.line_ref in recorder.asked

    if chosen:
        # All in one go: this is also what has every card's figures in memory before a tap.
        reports = await reliability.reports(set().union(*map(pairs_of, chosen)))

        def judged(x: Journey) -> PlannedOption:
            return judge(
                x,
                reports,
                settings=settings,
                now=now,
                live_available=available(x),
                checked=checked(x),
            )

        async def with_room(o: PlannedOption, *, bad_day: bool) -> PlannedOption | None:
            """The route on the same lines with more time to change, if there is one."""

            def room(ride: Ride) -> int:
                code = network.stops[ride.alight_stop].code
                fig = usable_figure(
                    reports[ride.line.line_ref, code],
                    instant(day, ride.alight_s),
                    settings=settings,
                    now=now,
                )
                return int(room_needed(fig, settings, bad_day=bad_day) * 60)

            first = o.journey.legs[0]
            late = first.alight.time - first.alight.scheduled_time
            arrive_by = req.time_type == "arrive_by"
            other = roomier(
                found_of[_rides(o.journey)],
                snapshot.runs,
                room,
                arrive_by=arrive_by,
                late_s=int(late.total_seconds()),
            )
            if other is None:
                return None
            [x] = journeys_of([other], day)
            if not arrive_by:  # the same first bus, as it is now
                x = with_times(x, (first, *x.legs[1:]))
            elif stride:
                kept, _ = await _live_first_bus(
                    engine, stride, reliability, [x], [x], [], settings=settings, now=now
                )
                if not kept:
                    return None
                [x] = kept
            return judged(x) if is_catchable(x, req.time, req.time_type, now) else None

        options = [
            await _safer(judged(x), with_room, time_type=req.time_type, settings=settings)
            for x in chosen
        ]
        shown = order(req.sort, req.time_type)
        options.sort(key=lambda o: shown(o.journey))
        return JourneyPlan(options, walk_direct, walk_suggested, None, None)

    # Nothing in the window: the first journey after it, a service date at a time.
    after = max(end if req.time_type == "depart_at" else start, now)
    for k in range(settings.plan_horizon_days + 1):
        on = after.astimezone(TZ).date() + timedelta(days=k)
        if on not in snapshot.runs:
            break
        t0 = _seconds(after, on) if k == 0 else 0
        found = await asyncio.to_thread(
            _search, snapshot, on, access, egress, max(t0, 0), 30 * 3600, "depart_at", settings, 1
        )
        found = await closer(found, Reach(_seconds(after, on)))
        later = [x for x in journeys_of(found, on) if x.leave_at >= after]
        if later:
            first = min(later, key=lambda x: (x.arrive_at, len(x.legs)))
            reports = await reliability.reports(pairs_of(first))
            nxt = judge(
                first, reports, settings=settings, now=now, live_available=True, checked=False
            )
            return empty("no_service", nxt)
    return empty("no_route")
