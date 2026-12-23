"""The rules of the ride history (docs/superpowers/specs/2026-12-22-ride-history-design.md):
which days to have, which trip a bus ran, and when it was at each of the trip's stops. The
files are in history_store.py, the nightly run in download_history.py.

Stride has its own answer to the last question, but often fills it in days late or never.
Its raw positions are always there, so we work it out from them and the timetable.

A day is about six million positions, hence numpy arrays and a compiled inner loop.
"""

import math
from array import array
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import numpy as np
from numba import njit

from transit.gtfs_feed import Feed
from transit.trip_candidates import TZ, midnight

DAY_S = 86400
# One bus position; `start` (the ride's scheduled start) and `at` are Unix seconds.
POSITION = np.dtype(
    [("ride", "i8"), ("line", "i4"), ("start", "i4"), ("at", "i4"), ("lat", "f4"), ("lon", "f4")]
)
_NOT_SEEN = -1


def wanted_days(now: datetime, *, window_days: int, ready_hour: int) -> list[date]:
    """The window's full days whose last buses have arrived by now, newest first."""
    local = now.astimezone(TZ)
    first = 1 if local.hour >= ready_hour else 2
    return [local.date() - timedelta(days=n) for n in range(first, window_days + 1)]


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """The local day's start and end, in UTC (23 or 25 hours apart when clocks change)."""
    return midnight(day).astimezone(UTC), midnight(day + timedelta(days=1)).astimezone(UTC)


def local_day(at: datetime) -> date:
    return at.astimezone(TZ).date()


def clean(rows: list[tuple], day: date, *, early: timedelta, longest: timedelta) -> np.ndarray:
    """The positions of the day's own rides, each once, from `early` before the ride's start
    (a bus may wait at the terminal for hours) to `longest` after it."""
    since, until = (int(t.timestamp()) for t in day_bounds(day))
    before, after = int(early.total_seconds()), int(longest.total_seconds())
    kept = {
        (r[0], r[3]): r
        for r in rows
        if since <= r[2] < until and r[2] - before <= r[3] <= r[2] + after
    }
    return np.array([kept[key] for key in sorted(kept)], dtype=POSITION)


# --- the timetable ------------------------------------------------------------------------


class Timetable:
    """Every trip's stops in order, with the planned seconds after the trip's start: trip t's
    are at [first[t], first[t + 1]) of `code`, `lat`, `lon` and `offset`."""

    def __init__(self, feed: Feed) -> None:
        stop_no: dict[int, int] = {}
        code, lat, lon = array("i"), array("f"), array("f")
        for stop_id, stop_code, _, stop_lat, stop_lon, *_ in feed.stops():
            stop_no[stop_id] = len(code)
            code.append(stop_code)
            lat.append(stop_lat)
            lon.append(stop_lon)
        services = {c[0]: (c[1:8], c[8], c[9]) for c in feed.calendar()}
        trip_no: dict[str, int] = {}
        runs: list[tuple[int, int]] = []  # (line, service) of each trip
        for trip_id, line, service, *_ in feed.trips({r[0] for r in feed.routes()}):
            if service in services:
                trip_no[trip_id] = len(runs)
                runs.append((line, service))
        # 13 million rows: packed arrays, not Python objects.
        trip, seq, stop, arrives, leaves = (array("i") for _ in range(5))
        for trip_id, n, stop_id, arrival, departure, *_ in feed.stop_times(set(trip_no)):
            if stop_id in stop_no:
                trip.append(trip_no[trip_id])
                seq.append(n)
                stop.append(stop_no[stop_id])
                arrives.append(arrival)
                leaves.append(departure)
        trips = np.frombuffer(trip, dtype=np.int32) if trip else np.empty(0, np.int32)
        order = np.lexsort((np.array(seq, np.int32), trips))
        trips = trips[order]
        self.first = np.searchsorted(trips, np.arange(len(runs) + 1)).astype(np.int32)
        ridden = self.first[1:] > self.first[:-1]
        start = np.zeros(len(runs), np.int32)
        start[ridden] = np.array(leaves, np.int32)[order][self.first[:-1][ridden]]
        self.offset = np.array(arrives, np.int32)[order] - start[trips]
        # The first stop's arrival can be before the departure that starts the trip.
        np.maximum(self.offset, 0, out=self.offset)
        stops = np.array(stop, np.int32)[order]
        self.code = np.array(code, np.int32)[stops]
        self.lat, self.lon = np.array(lat, np.float32)[stops], np.array(lon, np.float32)[stops]
        self._services = services
        # line -> service -> [(start, trip)]
        self._runs: dict[int, dict[int, list[tuple[int, int]]]] = defaultdict(dict)
        for t, (line, service) in enumerate(runs):
            if ridden[t]:
                self._runs[line].setdefault(service, []).append((int(start[t]), t))

    def on(self, day: date, *, slack_s: int) -> DayTrips:
        """The day's trips. The file starts at about the day it was made, so a past day takes
        the services of its weekday that are closest to it."""
        today, night = _weekday(day), _weekday(day - timedelta(days=1))

        def away(service: int) -> int:
            _, since, until = self._services[service]
            return max((since - day).days, (day - until).days, 0)

        found, other = {}, {}
        for line, by_service in self._runs.items():
            nearest = {  # of the services of each of the two weekdays
                weekday: min(
                    (away(v) for v in by_service if self._services[v][0][weekday]), default=0
                )
                for weekday in (today, night)
            }
            runs: dict[int, int] = {}
            spare: dict[int, int] = {}  # another weekday's: a holiday runs like a Friday
            for service in sorted(by_service, key=away):
                days = self._services[service][0]
                for start, trip in by_service[service]:
                    # Past midnight it is a bus of the evening before.
                    weekday = night if start >= DAY_S else today
                    ran = days[weekday] and away(service) == nearest[weekday]
                    (runs if ran else spare).setdefault(start % DAY_S, trip)
            found[line], other[line] = sorted(runs.items()), sorted(spare.items())
        return DayTrips(found, other, slack_s)


def _weekday(day: date) -> int:
    return (day.weekday() + 1) % 7  # the timetable's weeks start on Sunday


@dataclass(frozen=True)
class DayTrips:
    _runs: dict[int, list[tuple[int, int]]]  # line -> [(start, trip)] in order
    _other: dict[int, list[tuple[int, int]]]
    _slack_s: int

    @property
    def trips(self) -> int:
        return sum(map(len, self._runs.values()))

    def trip(self, line: int, start_s: int) -> int | None:
        """The line's trip that starts then (seconds of the local clock), or else the
        nearest one within the slack: its stops and pace are the best guess."""
        for slack in (0, self._slack_s):
            for runs in (self._runs, self._other):
                some = runs.get(line, [])
                i = bisect_left(some, (start_s, 0))
                for start, trip in sorted(
                    some[max(i - 1, 0) : i + 1], key=lambda r: abs(r[0] - start_s)
                ):
                    if abs(start - start_s) <= slack:
                        return trip
        return None


# --- when a bus was at each stop ----------------------------------------------------------


@dataclass(frozen=True)
class Rules:
    max_distance_m: float  # further than this from the stop: not seen there
    max_gap_s: int  # positions further apart than this say nothing about the way between
    start_slack_s: int


@dataclass(frozen=True)
class DayTable:
    csv: str
    n_rows: int
    trips: int  # the timetable's, that day
    seen: int  # trips with a bus seen at one stop or more


@njit(cache=True, nogil=True)
def _passed(p_first, p_at, p_lat, p_lon, ride_trip, c_first, c_lat, c_lon, out_first, max_m, gap):
    """When each ride was at each of its trip's stops, in the unit of `p_at`; _NOT_SEEN where
    it never came within `max_m`.

    A stop is matched to the piece of road between two positions that passes closest to it.
    Lines often pass a stop twice, so the stops are matched all together: in the timetable's
    order, with the smallest total distance."""
    out = np.full(out_first[-1], _NOT_SEEN, np.int32)
    far = 2 * max_m  # a stop with no position near it doesn't pull the others
    for r in range(len(ride_trip)):
        p, k = p_first[r], p_first[r + 1] - p_first[r]
        c = c_first[ride_trip[r]]
        n = c_first[ride_trip[r] + 1] - c
        lat0, lon0 = float(p_lat[p]), float(p_lon[p])
        lat_m = 110_540.0
        lon_m = 111_320.0 * math.cos(math.radians(lat0))
        dist = np.empty((n, k))
        when = np.empty((n, k))
        best = np.zeros((n, k), np.int32)  # the piece used when only the first ones may be
        total = np.zeros(k)
        for y in range(n):
            sy = (float(c_lat[c + y]) - lat0) * lat_m
            sx = (float(c_lon[c + y]) - lon0) * lon_m
            least = np.inf
            for z in range(k):  # from position z to the next; the last one is a piece too
                q = p + z
                e = q + 1 if z < k - 1 else q
                ay, ax = (float(p_lat[q]) - lat0) * lat_m, (float(p_lon[q]) - lon0) * lon_m
                by, bx = (float(p_lat[e]) - lat0) * lat_m, (float(p_lon[e]) - lon0) * lon_m
                dy, dx = by - ay, bx - ax
                length = dy * dy + dx * dx
                u = 0.0
                if length > 0:
                    u = min(1.0, max(0.0, ((sy - ay) * dy + (sx - ax) * dx) / length))
                if p_at[e] - p_at[q] > gap:
                    u = 0.0  # only the position itself counts
                dist[y, z] = math.hypot(sy - ay - u * dy, sx - ax - u * dx)
                when[y, z] = p_at[q] + u * (p_at[e] - p_at[q])
                cost = total[z] + min(dist[y, z], far)
                if cost < least:
                    least = cost
                    best[y, z] = z
                else:
                    best[y, z] = best[y, z - 1]
                total[z] = least
        z = k - 1
        for y in range(n - 1, -1, -1):
            z = best[y, z]
            if dist[y, z] <= max_m:
                out[out_first[r] + y] = round(when[y, z])
    return out


def _starts(groups: np.ndarray) -> np.ndarray:
    """Where each run of equal values begins, and the end."""
    changes = np.flatnonzero(groups[1:] != groups[:-1]) + 1
    return np.concatenate(([0], changes, [len(groups)])) if len(groups) else np.zeros(1, np.int64)


def day_table(day: date, positions: np.ndarray, timetable: Timetable, rules: Rules) -> DayTable:
    """The day's file: a row per line and stop, ready for PostgreSQL's COPY, with a bus per
    place in its lists: the ride's scheduled start (minutes after local midnight), when it was
    seen at the stop and when it was planned there (seconds after that start). A bus counts at
    its first visit; one that wasn't seen at the stop isn't listed."""
    plans = timetable.on(day, slack_s=rules.start_slack_s)
    zero = int(day_bounds(day)[0].timestamp())
    order = np.lexsort((positions["at"], positions["ride"]))
    positions = positions[order]
    first = _starts(positions["ride"])
    rides = positions[first[:-1]]
    trips = np.full(len(rides), -1, np.int32)
    for r, (line, start) in enumerate(
        zip(rides["line"].tolist(), rides["start"].tolist(), strict=True)
    ):
        local = datetime.fromtimestamp(start, TZ)
        trip = plans.trip(line, local.hour * 3600 + local.minute * 60 + local.second)
        if trip is not None:
            trips[r] = trip
    known = trips >= 0
    positions = positions[np.repeat(known, np.diff(first))]
    first = np.concatenate(([0], np.cumsum(np.diff(first)[known]))).astype(np.int64)
    rides, trips = rides[known], trips[known]

    calls = timetable.first[trips + 1] - timetable.first[trips]
    out_first = np.concatenate(([0], np.cumsum(calls))).astype(np.int64)
    at = _passed(
        first, positions["at"], positions["lat"], positions["lon"], trips,
        timetable.first, timetable.lat, timetable.lon, out_first,
        float(rules.max_distance_m), rules.max_gap_s,
    )  # fmt: skip
    ride = np.repeat(np.arange(len(rides)), calls)
    call = np.arange(len(at)) - out_first[ride] + timetable.first[trips][ride]
    seen = at != _NOT_SEEN
    at, ride, call = at[seen], ride[seen], call[seen]

    line, start, code = rides["line"][ride], rides["start"][ride], timetable.code[call]
    order = np.lexsort((call, ride, start, code, line))
    at, ride, call = at[order], ride[order], call[order]
    line, start, code = line[order], start[order], code[order]
    new = np.ones(len(at), bool)  # the first visit of the ride at the stop
    new[1:] = (ride[1:] != ride[:-1]) | (code[1:] != code[:-1])
    at, call, line, start, code = at[new], call[new], line[new], start[new], code[new]
    minute = (start - zero) // 60
    seen_after = at - (zero + minute * 60)
    rows = _starts(line.astype(np.int64) << 32 | code)
    text = [
        f"{line[a]},{code[a]},{day},"
        f"{_list(minute[a:b])},{_list(seen_after[a:b])},{_list(timetable.offset[call[a:b]])}\n"
        for a, b in zip(rows[:-1].tolist(), rows[1:].tolist(), strict=True)
    ]
    runs = np.unique(line.astype(np.int64) << 32 | minute)
    return DayTable("".join(text), len(text), plans.trips, len(runs))


def _list(values: np.ndarray) -> str:
    inside = ",".join(map(str, values.tolist()))
    return f'"{{{inside}}}"' if len(values) > 1 else f"{{{inside}}}"
