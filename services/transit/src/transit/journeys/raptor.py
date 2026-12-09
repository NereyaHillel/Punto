"""The search: RAPTOR over the timetable in memory (transfers design §3). Pure: no
database, no clock.

Round k finds where one can be with k buses: it rides the patterns that serve a stop
improved in round k-1, then walks to nearby stops. Times are seconds after the
*request* date's midnight; a ride on yesterday's service date has offset -86400.

The inner loop is compiled with numba (`cache=True`: compiled once, then loaded from
disk). It reads the all-trips table (`timetable.Flat`) with a mask per service date of
the trips that run; nothing is copied per request.

A window of departures is covered by running the earliest-arrival search again from
just after the last journey found leaves, until the window ends. `arrive_by` runs the
same search backwards in time: latest departures, labels stored negated so that
"smaller is better" holds in both directions.
"""

from dataclasses import dataclass
from datetime import date
from typing import Literal

import numpy as np
from numba import njit

from transit.journeys.timetable import AllTrips, LineInfo, Network, Pattern

INF = np.iinfo(np.int64).max // 4
MAX_RUNS = 12  # earliest-arrival searches per window (one per distinct leave time found)


@dataclass(frozen=True)
class Access:
    """A walk between the origin (or destination) point and a stop."""

    stop: int
    walk_s: int


@dataclass(frozen=True, eq=False)
class Ride:
    trips: AllTrips
    pattern: int
    trip: int  # within the pattern
    board_pos: int
    alight_pos: int
    service_date: date
    offset_s: int

    @property
    def route(self) -> Pattern:
        return self.trips.patterns[self.pattern]

    @property
    def line(self) -> LineInfo:
        return self.route.line

    @property
    def trip_id(self) -> str:
        return self.route.trip_ids[self.trip]

    @property
    def headsign(self) -> str:
        return self.route.headsigns[self.trip]

    @property
    def board_stop(self) -> int:
        return int(self.route.stops[self.board_pos])

    @property
    def alight_stop(self) -> int:
        return int(self.route.stops[self.alight_pos])

    @property
    def board_s(self) -> int:
        return int(self.route.dep[self.trip, self.board_pos]) + self.offset_s

    @property
    def alight_s(self) -> int:
        return int(self.route.arr[self.trip, self.alight_pos]) + self.offset_s

    @property
    def start_s(self) -> int:
        """The trip's first departure (request-date seconds)."""
        return int(self.route.dep[self.trip, 0]) + self.offset_s

    @property
    def key(self) -> tuple:
        return (self.service_date, self.pattern, self.trip, self.board_pos, self.alight_pos)


@dataclass(frozen=True, eq=False)
class Found:
    access: Access
    rides: tuple[Ride, ...]
    walks: tuple[int, ...]  # walk seconds between rides[i] and rides[i + 1] (0: same stop)
    egress: Access
    leave_s: int
    arrive_s: int

    @property
    def key(self) -> tuple:
        return tuple(r.key for r in self.rides)


# --- the compiled earliest-arrival search ------------------------------------------------


@njit(cache=True, nogil=True)  # nogil: plans run in threads, side by side
def _earliest(
    p_stop_start,
    p_stops,
    p_pick,
    p_drop,
    p_time_start,
    p_trip_start,
    dep,
    arr,
    runs,
    offsets,
    s_start,
    s_pat,
    s_pos,
    fp_start,
    fp_to,
    fp_walk,
    acc_stop,
    acc_walk,
    egr_walk,
    t,
    max_buses,
    slack,
    reverse,
):
    """Labels per round: `tau` (best way to be at a stop, by bus or on foot, used to
    board), `tride` (arrived by bus: the only way to walk on, or to get off for good).
    One walk between two rides, never two."""
    n_stops = s_start.shape[0] - 1
    n_pat = p_time_start.shape[0]
    n_days = offsets.shape[0]
    rounds = max_buses + 1
    tau = np.full((rounds, n_stops), INF, np.int64)
    tride = np.full((rounds, n_stops), INF, np.int64)
    best = np.full(n_stops, INF, np.int64)
    best_ride = np.full(n_stops, INF, np.int64)
    access = np.full(n_stops, -1, np.int64)  # walk seconds from the origin, round 0
    walked = np.zeros((rounds, n_stops), np.bool_)  # tau[k, s] is a walk's
    wfrom = np.zeros((rounds, n_stops), np.int64)
    wsec = np.zeros((rounds, n_stops), np.int64)
    pa = np.zeros((rounds, n_stops), np.int64)  # ride parents: route, trip, from, to
    pb = np.zeros((rounds, n_stops), np.int64)
    pc = np.zeros((rounds, n_stops), np.int64)
    pd = np.zeros((rounds, n_stops), np.int64)
    found_stop = np.full(rounds, -1, np.int64)

    marked = np.empty(n_stops, np.int64)
    is_marked = np.zeros(n_stops, np.bool_)
    n_marked = 0
    for j in range(acc_stop.shape[0]):
        s = acc_stop[j]
        v = t + acc_walk[j]
        if v < tau[0, s]:
            tau[0, s] = v
            best[s] = v  # reached already: never "arrive" here later
            best_ride[s] = v
            access[s] = acc_walk[j]
            if not is_marked[s]:
                is_marked[s] = True
                marked[n_marked] = s
                n_marked += 1

    qpos = np.full(n_pat * n_days, -1, np.int64)
    qlist = np.empty(n_pat * n_days, np.int64)
    by_ride = np.empty(n_stops, np.int64)
    is_ride = np.zeros(n_stops, np.bool_)
    improved = np.empty(n_stops, np.int64)
    is_improved = np.zeros(n_stops, np.bool_)
    target = INF

    for k in range(1, rounds):
        n_queue = 0
        for m in range(n_marked):
            s = marked[m]
            is_marked[s] = False
            for idx in range(s_start[s], s_start[s + 1]):
                p = s_pat[idx]
                n = p_stop_start[p + 1] - p_stop_start[p]
                pos = n - 1 - s_pos[idx] if reverse else s_pos[idx]
                for d in range(n_days):
                    r = p * n_days + d
                    if qpos[r] == -1:
                        qlist[n_queue] = r
                        n_queue += 1
                        qpos[r] = pos
                    elif pos < qpos[r]:
                        qpos[r] = pos
        slack_k = slack if k > 1 else 0
        n_ride = 0
        n_imp = 0
        for qi in range(n_queue):
            r = qlist[qi]
            start = qpos[r]
            qpos[r] = -1
            p = r // n_days
            d = r % n_days
            off = offsets[d]
            ps = p_stop_start[p]
            n = p_stop_start[p + 1] - ps
            tb = p_time_start[p]
            t0 = p_trip_start[p]
            n_trips = p_trip_start[p + 1] - t0
            # A pattern whose buses all run before (after) the search time is skipped.
            if reverse:
                if -(dep[tb] + off) < t:
                    continue
            elif arr[tb + (n_trips - 1) * n + n - 1] + off < t:
                continue
            cur = -1
            boarded = -1
            for i_s in range(start, n):
                i = n - 1 - i_s if reverse else i_s
                s = p_stops[ps + i]
                if cur >= 0 and (p_pick[ps + i] if reverse else p_drop[ps + i]):
                    a = -(dep[tb + cur * n + i] + off) if reverse else arr[tb + cur * n + i] + off
                    if a < tride[k, s] and a < best_ride[s] and a < target:
                        tride[k, s] = a
                        best_ride[s] = a
                        pa[k, s] = r
                        pb[k, s] = cur
                        pc[k, s] = boarded
                        pd[k, s] = i
                        if not is_ride[s]:
                            is_ride[s] = True
                            by_ride[n_ride] = s
                            n_ride += 1
                        if a < tau[k, s] and a < best[s]:
                            tau[k, s] = a
                            best[s] = a
                            walked[k, s] = False
                            if not is_improved[s]:
                                is_improved[s] = True
                                improved[n_imp] = s
                                n_imp += 1
                if i_s == n - 1 or not (p_drop[ps + i] if reverse else p_pick[ps + i]):
                    continue
                ready = tau[k - 1, s]
                if ready >= INF:
                    continue
                if not reverse:
                    need = ready + slack_k - off  # earliest departure we can catch here
                    hi = cur if cur >= 0 else n_trips
                    lo = 0
                    h = hi
                    while lo < h:
                        mid = (lo + h) // 2
                        if dep[tb + mid * n + i] < need:
                            lo = mid + 1
                        else:
                            h = mid
                    tt = lo
                    while tt < hi and not runs[d, t0 + tt]:
                        tt += 1
                    if tt < hi:
                        cur = tt
                        boarded = i
                    elif cur >= 0 and dep[tb + cur * n + i] >= need:
                        boarded = i  # the same bus, boarded later: less riding
                else:
                    need = -ready - slack_k - off  # latest arrival we can use here
                    lo = cur + 1 if cur >= 0 else 0
                    l2 = lo
                    h = n_trips
                    while l2 < h:
                        mid = (l2 + h) // 2
                        if arr[tb + mid * n + i] <= need:
                            l2 = mid + 1
                        else:
                            h = mid
                    tt = l2 - 1
                    while tt >= lo and not runs[d, t0 + tt]:
                        tt -= 1
                    if tt >= lo:
                        cur = tt
                        boarded = i
                    elif cur >= 0 and arr[tb + cur * n + i] <= need:
                        boarded = i
        # Getting off for good: only from a bus.
        winner = -1
        for m in range(n_ride):
            s = by_ride[m]
            if egr_walk[s] >= 0:
                v = tride[k, s] + egr_walk[s]
                if v < target:
                    target = v
                    winner = s
        found_stop[k] = winner
        # One walk after a bus, from where the bus got there.
        for m in range(n_ride):
            s = by_ride[m]
            is_ride[s] = False
            for e in range(fp_start[s], fp_start[s + 1]):
                o = fp_to[e]
                v = tride[k, s] + fp_walk[e]
                if v < tau[k, o] and v < best[o] and v < target:
                    tau[k, o] = v
                    best[o] = v
                    walked[k, o] = True
                    wfrom[k, o] = s
                    wsec[k, o] = fp_walk[e]
                    if not is_improved[o]:
                        is_improved[o] = True
                        improved[n_imp] = o
                        n_imp += 1
        n_marked = 0
        for m in range(n_imp):
            s = improved[m]
            is_improved[s] = False
            if not is_marked[s]:
                is_marked[s] = True
                marked[n_marked] = s
                n_marked += 1
        if n_marked == 0:
            break
    return access, walked, wfrom, wsec, pa, pb, pc, pd, found_stop


# --- around it ------------------------------------------------------------------------


def _chain(parents, flat, n_days: int, k: int, stop: int) -> tuple[int, list[tuple]]:
    """From the found stop (reached by bus in round k) back to the origin: (first walk,
    rides in search order as (pattern, day, trip, from, to, walk after it to the next
    ride's stop))."""
    access, walked, wfrom, wsec, pa, pb, pc, pd = parents
    steps: list[tuple] = []
    walk = 0
    while True:
        r, trip, frm, to = int(pa[k, stop]), int(pb[k, stop]), int(pc[k, stop]), int(pd[k, stop])
        p, d = divmod(r, n_days)
        steps.append((p, d, trip, frm, to, walk))
        board = int(flat.p_stops[flat.p_stop_start[p] + frm])
        k -= 1
        if k == 0:
            first = int(access[board])
            break
        if walked[k, board]:  # walked there from where the previous bus stopped
            walk = int(wsec[k, board])
            stop = int(wfrom[k, board])
        else:
            walk = 0
            stop = board
    steps.reverse()
    return first, steps


def _to_found(trips: AllTrips, days, first: int, steps, last: Access, reverse: bool) -> Found:
    rides: list[Ride] = []
    walks: list[int] = []
    for i, (p, d, trip, frm, to, walk_after) in enumerate(steps):
        service_date, offset = days[d]
        board, alight = (to, frm) if reverse else (frm, to)
        rides.append(Ride(trips, p, trip, board, alight, service_date, offset))
        if i < len(steps) - 1:
            walks.append(walk_after)  # the walk from this ride's stop to the next ride's
    if reverse:
        rides.reverse()
        walks.reverse()
        access = Access(rides[0].board_stop, last.walk_s)
        egress = Access(rides[-1].alight_stop, first)
    else:
        access = Access(rides[0].board_stop, first)
        egress = last
    leave = rides[0].board_s - access.walk_s
    arrive = rides[-1].alight_s + egress.walk_s
    return Found(access, tuple(rides), tuple(walks), egress, leave, arrive)


def search(
    network: Network,
    trips: AllTrips,
    days: list[tuple[date, int]],
    *,
    access: list[Access],
    egress: list[Access],
    t0_s: int,
    t1_s: int,
    time_type: Literal["depart_at", "arrive_by"],
    max_buses: int,
    min_slack_s: float,
    runs: np.ndarray | None = None,
    max_runs: int = MAX_RUNS,
) -> list[Found]:
    """Journeys leaving in [t0_s, t1_s] (`depart_at`) or arriving in it (`arrive_by`),
    each the earliest arrival (latest departure) for its leave (arrive) time and number
    of buses. `days`: (service date, offset seconds) to search; `runs` (optional, one
    row per day) is trips.runs(date) stacked, for callers that cache it. A change needs
    arrival + walk + min_slack_s <= departure."""
    if not access or not egress or not days:
        return []
    reverse = time_type == "arrive_by"
    flat = trips.flat
    if runs is None:
        runs = np.vstack([trips.runs(d) for d, _ in days])
    offsets = np.array([o for _, o in days], dtype=np.int64)
    first, last = (egress, access) if reverse else (access, egress)
    acc_stop = np.array([a.stop for a in first], dtype=np.int64)
    acc_walk = np.array([a.walk_s for a in first], dtype=np.int64)
    egr_walk = np.full(len(network.stops), -1, dtype=np.int64)
    last_by_stop: dict[int, Access] = {}
    for e in last:
        if egr_walk[e.stop] < 0 or e.walk_s < egr_walk[e.stop]:
            egr_walk[e.stop] = e.walk_s
            last_by_stop[e.stop] = e
    start, end = (-t1_s, -t0_s) if reverse else (t0_s, t1_s)
    results: dict[tuple, Found] = {}
    t = start
    for _ in range(max_runs):
        if t > end:
            break
        *parents, found_stop = _earliest(
            flat.p_stop_start,
            flat.p_stops,
            flat.p_pick,
            flat.p_drop,
            flat.p_time_start,
            flat.p_trip_start,
            flat.dep,
            flat.arr,
            runs,
            offsets,
            flat.s_start,
            flat.s_pat,
            flat.s_pos,
            network.fp_start,
            network.fp_to,
            network.fp_walk,
            acc_stop,
            acc_walk,
            egr_walk,
            t,
            max_buses,
            int(min_slack_s),
            reverse,
        )
        inside = []
        for k in range(1, max_buses + 1):
            stop = int(found_stop[k])
            if stop < 0:
                continue
            first_walk, steps = _chain(parents, flat, len(days), k, stop)
            f = _to_found(trips, days, first_walk, steps, last_by_stop[stop], reverse)
            if (-f.arrive_s if reverse else f.leave_s) <= end:
                inside.append(f)
        if not inside:
            break
        for f in inside:
            results.setdefault(f.key, f)
        t = min(-f.arrive_s if reverse else f.leave_s for f in inside) + 60
    return list(results.values())
