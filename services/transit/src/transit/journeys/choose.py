"""Journeys and the rules that pick the options (transfers design §4). Pure: the clock
and the settings come in as arguments.

Order: catchable -> buffer before minutes -> one per sequence of lines -> sort (slower
than walking last) -> top N, with a direct trip kept when it is close to the fastest.
"""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

import numpy as np

from transit.journeys.raptor import Found, Ride
from transit.journeys.timetable import AllTrips, LineInfo, Network, change_walk
from transit.planner import Sort, Walk
from transit.settings import Settings
from transit.trip_candidates import Live, StopPoint, TimeType, instant


@dataclass(frozen=True)
class LegCall:
    stop: StopPoint
    time: datetime  # expected when the leg has live data, else the timetable's
    scheduled_time: datetime


@dataclass(frozen=True)
class Leg:
    line: LineInfo
    headsign: str
    trip_id: str
    service_date: date
    board: LegCall
    alight: LegCall
    trip_start: datetime  # the trip's first departure: "should it be driving already?"
    live: Live | None = None
    board_index: int = 0  # position of the stop in the trip (a loop line passes a stop twice)
    alight_index: int = 0


@dataclass(frozen=True)
class Connection:
    walk: Walk
    slack_min: int
    fallback_min: int | None  # the next bus of the next leg's line there, minutes after


@dataclass(frozen=True)
class Journey:
    legs: tuple[Leg, ...]
    connections: tuple[Connection, ...]
    access: Walk
    egress: Walk
    leave_at: datetime
    arrive_at: datetime
    total_min: int
    walk_m: int
    slower_than_walking: bool

    @property
    def id(self) -> str:
        return "+".join(f"{leg.trip_id}@{leg.service_date.isoformat()}" for leg in self.legs)

    @property
    def lines(self) -> tuple[tuple[int, str], ...]:
        """What the rider sees as the lines: (agency, public number) of each leg."""
        return tuple((leg.line.agency_id, leg.line.short_name) for leg in self.legs)

    @property
    def min_slack(self) -> float:
        return min((c.slack_min for c in self.connections), default=float("inf"))


# --- from the search -----------------------------------------------------------------------


def _stop(network: Network, index: int) -> StopPoint:
    s = network.stops[index]
    return StopPoint(s.code, s.name_he, s.name_en, s.lat, s.lon)


def _leg(network: Network, ride: Ride, request_date: date) -> Leg:
    board_t = instant(request_date, ride.board_s)
    alight_t = instant(request_date, ride.alight_s)
    return Leg(
        line=ride.line,
        headsign=ride.headsign,
        trip_id=ride.trip_id,
        service_date=ride.service_date,
        board=LegCall(_stop(network, ride.board_stop), board_t, board_t),
        alight=LegCall(_stop(network, ride.alight_stop), alight_t, alight_t),
        trip_start=instant(request_date, ride.start_s),
        board_index=ride.board_pos,
        alight_index=ride.alight_pos,
    )


def next_bus_after(
    trips: AllTrips,
    runs: np.ndarray,
    stops: list[int],
    line: tuple[int, str],
    planned_s: int,
    *,
    ahead_min: float,
) -> int | None:
    """Minutes from planned_s (seconds on the service date) to the next bus of the public
    line (agency, number) from any of `stops` that day (any of the line's patterns), if
    within ahead_min. The plan's and the live check's "if you miss it" both come from here."""
    flat = trips.flat
    best: int | None = None
    for stop in stops:
        for idx in range(int(flat.s_start[stop]), int(flat.s_start[stop + 1])):
            p, pos = int(flat.s_pat[idx]), int(flat.s_pos[idx])
            pattern = trips.patterns[p]
            if (pattern.line.agency_id, pattern.line.short_name) != line:
                continue
            if not pattern.pickup[pos] or pos == len(pattern.stops) - 1:
                continue
            column = pattern.dep[:, pos]
            active = runs[int(flat.p_trip_start[p]) : int(flat.p_trip_start[p + 1])]
            later = column[(column > planned_s) & active]
            if len(later) and (best is None or int(later.min()) < best):
                best = int(later.min())
    if best is None or best - planned_s > ahead_min * 60:
        return None
    return (best - planned_s) // 60


def fallback_minutes(
    trips: AllTrips, runs: np.ndarray, ride: Ride, *, ahead_min: float
) -> int | None:
    """The next bus of `ride`'s public line from its boarding stop after it."""
    return next_bus_after(
        trips,
        runs,
        [ride.board_stop],
        (ride.line.agency_id, ride.line.short_name),
        int(ride.route.dep[ride.trip, ride.board_pos]),
        ahead_min=ahead_min,
    )


def to_journey(
    found: Found,
    network: Network,
    trips: AllTrips,
    *,
    request_date: date,
    access: dict[int, Walk],
    egress: dict[int, Walk],
    settings: Settings,
    walk_direct: Walk,
    runs: dict[date, np.ndarray],
) -> Journey:
    """`access` / `egress`: the walk from the origin to each first stop and from each last
    stop to the destination, as the search used them."""
    legs = tuple(_leg(network, r, request_date) for r in found.rides)
    first, last = legs[0], legs[-1]
    access_walk = access[found.rides[0].board_stop]
    egress_walk = egress[found.rides[-1].alight_stop]
    connections = []
    for i, w_s in enumerate(found.walks):
        between = change_walk(
            network, found.rides[i].alight_stop, found.rides[i + 1].board_stop, settings
        )
        gap = found.rides[i + 1].board_s - found.rides[i].alight_s - w_s
        nxt = found.rides[i + 1]
        connections.append(
            Connection(
                walk=between,
                slack_min=gap // 60,
                fallback_min=fallback_minutes(
                    trips,
                    runs[nxt.service_date],
                    nxt,
                    ahead_min=settings.journey_fallback_ahead_minutes,
                ),
            )
        )
    leave_at = first.board.time - timedelta(minutes=access_walk.walk_min)
    arrive_at = last.alight.time + timedelta(minutes=egress_walk.walk_min)
    total_min = int((arrive_at - leave_at).total_seconds() // 60)
    return Journey(
        legs=legs,
        connections=tuple(connections),
        access=access_walk,
        egress=egress_walk,
        leave_at=leave_at,
        arrive_at=arrive_at,
        total_min=total_min,
        walk_m=access_walk.walk_m + sum(c.walk.walk_m for c in connections) + egress_walk.walk_m,
        slower_than_walking=total_min > walk_direct.walk_min,
    )


# --- the rules -----------------------------------------------------------------------------


def is_catchable(x: Journey, time: datetime, time_type: TimeType, now: datetime) -> bool:
    if time_type == "depart_at":
        return x.legs[0].board.time >= time + timedelta(minutes=x.access.walk_min)
    return x.arrive_at <= time and x.leave_at >= now


def _key(sort: Sort, time_type: TimeType):
    def fastest(x: Journey) -> tuple:
        when = x.arrive_at.timestamp() if time_type == "depart_at" else -x.leave_at.timestamp()
        return (when, len(x.legs), x.walk_m, [leg.line.short_name for leg in x.legs])

    if sort == "fastest":
        return fastest
    return lambda x: (x.walk_m, *fastest(x))


def order(sort: Sort, time_type: TimeType):
    """The key the options are shown by: slower than walking last."""
    key = _key(sort, time_type)
    return lambda x: (x.slower_than_walking, key(x))


def _close(a: Journey, b: Journey, time_type: TimeType, minutes: float) -> bool:
    """a is within `minutes` of b on what the rider asked about."""
    if time_type == "depart_at":
        return a.arrive_at <= b.arrive_at + timedelta(minutes=minutes)
    return a.leave_at >= b.leave_at - timedelta(minutes=minutes)


def choose(
    journeys: list[Journey],
    *,
    time: datetime,
    time_type: TimeType,
    sort: Sort,
    settings: Settings,
    now: datetime,
) -> list[Journey]:
    key = _key(sort, time_type)
    fast = _key("fastest", time_type)
    ok = [x for x in journeys if is_catchable(x, time, time_type, now)]

    by_lines: dict[tuple, list[Journey]] = {}
    for x in ok:
        by_lines.setdefault(x.lines, []).append(x)
    kept: list[Journey] = []
    for group in by_lines.values():
        best = min(group, key=key)
        safer = [
            x
            for x in group
            if x.min_slack > best.min_slack
            and _close(x, best, time_type, settings.transfer_prefer_slack_minutes)
        ]
        if safer:  # leave a little earlier for a safer change
            best = max(sorted(safer, key=key), key=lambda x: x.min_slack)  # ties: the better
        kept.append(best)

    ranked = sorted(kept, key=order(sort, time_type))
    top = ranked[: settings.max_options]
    directs = [x for x in ranked if len(x.legs) == 1 and not x.slower_than_walking]
    quickest = min((x for x in ranked if not x.slower_than_walking), key=fast, default=None)
    if quickest and directs and not any(len(x.legs) == 1 for x in top):
        direct = min(directs, key=fast)
        if _close(direct, quickest, time_type, settings.direct_keep_minutes):
            top = [*top[: settings.max_options - 1], direct]
            top.sort(key=order(sort, time_type))
    return top


def with_times(x: Journey, legs: tuple[Leg, ...]) -> Journey:
    """The journey with new leg times (live delays): walks stay, the rest follows."""
    first, last = legs[0], legs[-1]
    leave_at = first.board.time - timedelta(minutes=x.access.walk_min)
    arrive_at = last.alight.time + timedelta(minutes=x.egress.walk_min)
    connections = tuple(
        replace(
            c,
            slack_min=int((legs[i + 1].board.time - legs[i].alight.time).total_seconds() // 60)
            - c.walk.walk_min,
        )
        for i, c in enumerate(x.connections)
    )
    return replace(
        x,
        legs=legs,
        connections=connections,
        leave_at=leave_at,
        arrive_at=arrive_at,
        total_min=int((arrive_at - leave_at).total_seconds() // 60),
    )
