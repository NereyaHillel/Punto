"""The timetable in memory, per service date (transfers design §2).

Built from the `gtfs` tables. A `Network` is what doesn't depend on the date: the stops
and the walks between them. A `DayTimetable` holds one service date's trips grouped in
patterns (same line, same stops, same pickup/drop-off rules), with their times as numpy
arrays. Stops are numbered internally (one per GTFS stop_id); answers use their `code`.
"""

import asyncio
import functools
import math
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.planner import Walk, distance_m, walk
from transit.settings import Settings
from transit.trip_candidates import EARTH_RADIUS_M, Point, WalkRule
from transit.walking import walk_from_distance

_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180


@dataclass(frozen=True)
class LineInfo:
    line_ref: int
    agency_id: int
    short_name: str


@dataclass(frozen=True)
class StopInfo:
    code: int
    name_he: str
    name_en: str | None
    lat: float
    lon: float


def walk_seconds(distance_m: float, settings: Settings) -> int:
    """Walking time by the planner's rule (straight line x detour, whole minutes up)."""
    rule = WalkRule(settings.walk_detour_factor, settings.walk_speed_kmh)
    return walk(distance_m, rule).walk_min * 60


def _estimate(distance_m: float, settings: Settings) -> Walk:
    return walk(distance_m, WalkRule(settings.walk_detour_factor, settings.walk_speed_kmh))


@dataclass(frozen=True, eq=False)
class Network:
    stops: list[StopInfo]
    footpaths: list[list[tuple[int, int]]]  # stop -> [(other stop, walk seconds)]
    lats: np.ndarray
    lons: np.ndarray
    by_code: dict[int, list[int]]
    stop_ids: dict[int, int]  # GTFS stop_id -> internal stop number (inside journeys only)
    # The footpaths again as flat arrays, for the compiled search: walks from stop s are
    # fp_to[fp_start[s]:fp_start[s + 1]], taking fp_walk seconds.
    fp_start: np.ndarray
    fp_to: np.ndarray
    fp_walk: np.ndarray
    fp_dist: np.ndarray  # metres of each walk: real (walking.footpaths) or the estimate

    def index_of_code(self, code: int) -> list[int]:
        return self.by_code.get(code, [])

    def index_at(self, code: int, lat: float, lon: float) -> int | None:
        """The stop with this code at this position (a station's platforms share a code)."""
        return next(
            (i for i in self.index_of_code(code) if (self.lats[i], self.lons[i]) == (lat, lon)),
            None,
        )

    def footpath(self, a: int, b: int) -> tuple[int, int] | None:
        """(metres, seconds) of the walk from stop a to stop b, None if it isn't one."""
        for e in range(int(self.fp_start[a]), int(self.fp_start[a + 1])):
            if int(self.fp_to[e]) == b:
                return int(self.fp_dist[e]), int(self.fp_walk[e])
        return None

    def near(self, lat: float, lon: float, radius_m: float) -> list[tuple[int, float]]:
        """(stop, metres) within radius_m of the point, nearest first; the distance as
        planner.distance_m(point, stop)."""
        dlat = np.radians(self.lats - lat)
        dlon = np.radians(self.lons - lon) * math.cos(math.radians(lat))
        dist = EARTH_RADIUS_M * np.hypot(dlat, dlon)
        found = np.nonzero(dist <= radius_m)[0]
        return sorted(((int(i), float(dist[i])) for i in found), key=lambda x: (x[1], x[0]))


@dataclass(frozen=True, eq=False)
class Pattern:
    line: LineInfo
    stops: np.ndarray  # int32 [n_stops]
    pickup: np.ndarray  # bool [n_stops]
    dropoff: np.ndarray  # bool [n_stops]
    trip_ids: list[str]  # sorted by first departure
    headsigns: list[str]
    arr: np.ndarray  # int32 [n_trips, n_stops], seconds after the service date's midnight
    dep: np.ndarray  # int32 [n_trips, n_stops]


@dataclass(frozen=True, eq=False)
class DayTimetable:
    service_date: date
    patterns: list[Pattern]
    by_stop: list[list[tuple[int, int]]]  # stop -> [(pattern, position in pattern)]

    def nbytes(self) -> int:
        return sum(p.arr.nbytes + p.dep.nbytes + p.stops.nbytes for p in self.patterns)


# --- network ------------------------------------------------------------------------------


def near_cells(
    lats: np.ndarray, lons: np.ndarray, radius_m: float
) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """The stops in grid cells of radius_m: per cell, (its stops, the stops of it and its 8
    neighbours). Every pair within radius_m is a (stop, other) of some cell."""
    n = len(lats)
    if n == 0:
        return
    lat0 = float(np.mean(lats))
    cell_lat = radius_m / _M_PER_DEG
    cell_lon = radius_m / (_M_PER_DEG * math.cos(math.radians(lat0)))
    gy = np.floor(lats / cell_lat).astype(np.int64)
    gx = np.floor(lons / cell_lon).astype(np.int64)
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i in range(n):
        cells[(int(gy[i]), int(gx[i]))].append(i)
    cell_arrays = {k: np.array(v) for k, v in cells.items()}
    for (y, x), members in cell_arrays.items():
        around = [
            cell_arrays[k]
            for dy in (-1, 0, 1)
            for dx in (-1, 0, 1)
            if (k := (y + dy, x + dx)) in cell_arrays
        ]
        yield members, np.concatenate(around)


def close_pairs(
    lats: np.ndarray, lons: np.ndarray, members: np.ndarray, others: np.ndarray, radius_m: float
) -> Iterator[tuple[int, int, float]]:
    """(stop, other stop, straight metres) for the cell's pairs within radius_m."""
    for i in members:
        dlat = np.radians(lats[others] - lats[i])
        dlon = np.radians(lons[others] - lons[i]) * math.cos(math.radians(lats[i]))
        dist = EARTH_RADIUS_M * np.hypot(dlat, dlon)
        for j, d in zip(others.tolist(), dist.tolist(), strict=True):
            if j != i and d <= radius_m:
                yield int(i), j, d


def _footpaths(
    lats: np.ndarray, lons: np.ndarray, settings: Settings
) -> list[list[tuple[int, int]]]:
    """The estimated walks: (other stop, seconds) for every pair within transfer_walk_max_m."""
    return [[(o, sec) for o, sec, _ in f] for f in _estimated_footpaths(lats, lons, settings)]


def _estimated_footpaths(
    lats: np.ndarray, lons: np.ndarray, settings: Settings
) -> list[list[tuple[int, int, int]]]:
    radius = settings.transfer_walk_max_m
    paths: list[list[tuple[int, int, int]]] = [[] for _ in range(len(lats))]
    for members, others in near_cells(lats, lons, radius):
        for i, j, d in close_pairs(lats, lons, members, others, radius):
            w = _estimate(d, settings)
            paths[i].append((j, w.walk_min * 60, w.walk_m))
    return paths


# The real walks, when they were computed for this very feed (walking-routes design): a
# run for another feed holds another feed's stop_ids, so then every walk is the estimate.
_REAL_FOOTPATHS = """
SELECT f.from_stop, f.to_stop, f.distance_m FROM walking.footpaths f
WHERE EXISTS (
    SELECT 1 FROM walking.footpaths_run r, gtfs.feed g WHERE r.feed_loaded_at = g.loaded_at
)
ORDER BY f.from_stop, f.to_stop
"""


def change_walk(network: Network, a: int, b: int, settings: Settings) -> Walk:
    """The walk of a change from stop a to stop b: the footpath the search used, else (a
    change it didn't search, e.g. one the rider is following) the estimate."""
    if a == b or (network.lats[a], network.lons[a]) == (network.lats[b], network.lons[b]):
        return Walk(0, 0)
    found = network.footpath(a, b)
    if found is not None:
        return Walk(found[0], found[1] // 60)
    pa = Point(float(network.lats[a]), float(network.lons[a]))
    pb = Point(float(network.lats[b]), float(network.lons[b]))
    return _estimate(distance_m(pa, pb), settings)


async def build_network(engine: AsyncEngine, settings: Settings) -> Network:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT id, code, name, name_en, lat, lon FROM gtfs.stops ORDER BY id")
            )
        ).all()
        # Up to ~500k rows: past make_engine's 2 s statement limit, like the trips below.
        await conn.execute(
            text("SELECT set_config('statement_timeout', :t, true)"),
            {"t": str(int(settings.journey_build_timeout_s * 1000))},
        )
        real = (await conn.execute(text(_REAL_FOOTPATHS))).all()
    stops = [StopInfo(r.code, r.name, r.name_en, r.lat, r.lon) for r in rows]
    lats = np.array([s.lat for s in stops], dtype=np.float64)
    lons = np.array([s.lon for s in stops], dtype=np.float64)
    by_code: dict[int, list[int]] = defaultdict(list)
    for i, s in enumerate(stops):
        by_code[s.code].append(i)
    stop_ids = {r.id: i for i, r in enumerate(rows)}
    if real:
        paths: list[list[tuple[int, int, int]]] = [[] for _ in stops]
        for r in real:
            if r.from_stop in stop_ids and r.to_stop in stop_ids:
                w = walk_from_distance(r.distance_m, settings.walk_speed_kmh)
                paths[stop_ids[r.from_stop]].append(
                    (stop_ids[r.to_stop], w.walk_min * 60, w.walk_m)
                )
    else:
        paths = await asyncio.to_thread(_estimated_footpaths, lats, lons, settings)
    fp_start = np.zeros(len(stops) + 1, dtype=np.int64)
    fp_start[1:] = np.cumsum([len(f) for f in paths])
    fp_to = np.array([o for f in paths for o, _, _ in f], dtype=np.int32)
    fp_walk = np.array([w for f in paths for _, w, _ in f], dtype=np.int32)
    fp_dist = np.array([d for f in paths for _, _, d in f], dtype=np.int32)
    return Network(
        stops,
        [[(o, w) for o, w, _ in f] for f in paths],
        lats,
        lons,
        dict(by_code),
        stop_ids,
        fp_start,
        fp_to,
        fp_walk,
        fp_dist,
    )


# --- one service date ---------------------------------------------------------------------

# Every trip once, whatever its days: times don't depend on the date, only which trips run.
_ALL_TRIPS = """
SELECT t.id, t.line_ref, t.service_id, r.agency_id, r.short_name, t.headsign,
       array_agg(st.stop_id ORDER BY st.seq) AS stops,
       array_agg(st.arrival_s ORDER BY st.seq) AS arr,
       array_agg(st.departure_s ORDER BY st.seq) AS dep,
       array_agg(st.pickup_type <> 1 ORDER BY st.seq) AS pickup,
       array_agg(st.drop_off_type <> 1 ORDER BY st.seq) AS dropoff
FROM gtfs.trips t
JOIN gtfs.routes r ON r.line_ref = t.line_ref
JOIN gtfs.stop_times st ON st.trip_id = t.id
GROUP BY t.id, t.line_ref, t.service_id, r.agency_id, r.short_name, t.headsign
"""
_CALENDAR = (
    "SELECT service_id, mon, tue, wed, thu, fri, sat, sun, start_date, end_date FROM gtfs.calendar"
)


@dataclass
class _Trip:
    trip_id: str
    headsign: str
    service_id: int
    arr: np.ndarray
    dep: np.ndarray


@dataclass(frozen=True, eq=False)
class Flat:
    """All patterns as flat arrays, for the compiled search. Pattern p's stops are
    p_stops[p_stop_start[p]:p_stop_start[p + 1]]; its times are a row-major block
    (trips x stops) at p_time_start[p] in `dep` and `arr`; its trips are numbered from
    p_trip_start[p] in `trip_service`. Patterns serving stop s: s_pat / s_pos over
    s_start[s]:s_start[s + 1]."""

    p_stop_start: np.ndarray
    p_stops: np.ndarray
    p_pick: np.ndarray
    p_drop: np.ndarray
    p_time_start: np.ndarray
    p_trip_start: np.ndarray
    dep: np.ndarray
    arr: np.ndarray
    trip_service: np.ndarray
    s_start: np.ndarray
    s_pat: np.ndarray
    s_pos: np.ndarray


def _flatten(
    patterns: list[Pattern], services: list[np.ndarray], n_stops: int
) -> tuple[Flat, list[Pattern]]:
    """The flat arrays, and the patterns again with their times as views into them
    (so the times are held once)."""
    sizes = [len(p.stops) for p in patterns]
    trips = [len(p.trip_ids) for p in patterns]
    p_stop_start = np.zeros(len(patterns) + 1, dtype=np.int64)
    p_stop_start[1:] = np.cumsum(sizes)
    p_trip_start = np.zeros(len(patterns) + 1, dtype=np.int64)
    p_trip_start[1:] = np.cumsum(trips)
    blocks = [t * n for t, n in zip(trips, sizes, strict=True)]
    p_time_start = np.zeros(len(patterns), dtype=np.int64)
    if patterns:
        p_time_start[1:] = np.cumsum(blocks)[:-1]
    dep = np.concatenate([p.dep.ravel() for p in patterns]) if patterns else np.zeros(0, np.int32)
    arr = np.concatenate([p.arr.ravel() for p in patterns]) if patterns else np.zeros(0, np.int32)
    viewed = []
    for i, p in enumerate(patterns):
        a, t, n = int(p_time_start[i]), trips[i], sizes[i]
        viewed.append(
            Pattern(
                p.line,
                p.stops,
                p.pickup,
                p.dropoff,
                p.trip_ids,
                p.headsigns,
                arr[a : a + t * n].reshape(t, n),
                dep[a : a + t * n].reshape(t, n),
            )
        )
    serving: list[list[tuple[int, int]]] = [[] for _ in range(n_stops)]
    for i, p in enumerate(patterns):
        for pos, stop in enumerate(p.stops.tolist()):
            serving[stop].append((i, pos))
    s_start = np.zeros(n_stops + 1, dtype=np.int64)
    s_start[1:] = np.cumsum([len(x) for x in serving])
    flat = Flat(
        p_stop_start=p_stop_start,
        p_stops=np.concatenate([p.stops for p in patterns]) if patterns else np.zeros(0, np.int32),
        p_pick=np.concatenate([p.pickup for p in patterns]) if patterns else np.zeros(0, bool),
        p_drop=np.concatenate([p.dropoff for p in patterns]) if patterns else np.zeros(0, bool),
        p_time_start=p_time_start,
        p_trip_start=p_trip_start,
        dep=dep,
        arr=arr,
        trip_service=np.concatenate(services) if services else np.zeros(0, np.int32),
        s_start=s_start,
        s_pat=np.array([i for x in serving for i, _ in x], dtype=np.int32),
        s_pos=np.array([pos for x in serving for _, pos in x], dtype=np.int32),
    )
    return flat, viewed


@dataclass(frozen=True, eq=False)
class AllTrips:
    """Every trip of the feed in patterns, with each trip's service_id: the source every
    service date is cut from."""

    patterns: list[Pattern]
    services: list[np.ndarray]  # per pattern: int32 service_id of each trip
    calendar: dict[int, tuple[tuple[bool, ...], date, date]]  # (Mon..Sun flags, start, end)
    flat: Flat

    @functools.cached_property
    def lines(self) -> dict[int, LineInfo]:
        """line_ref -> the line (its agency and public number)."""
        return {p.line.line_ref: p.line for p in self.patterns}

    @functools.cached_property
    def boarding(self) -> frozenset[int]:
        """The stops where some bus takes riders on: not a trip's last stop, nor a stop
        that only lets them off."""
        ends = np.zeros(len(self.flat.p_stops), dtype=bool)
        ends[self.flat.p_stop_start[1:] - 1] = True
        return frozenset(self.flat.p_stops[self.flat.p_pick & ~ends].tolist())

    @functools.cached_property
    def alighting(self) -> frozenset[int]:
        """The stops where some bus lets riders off: not a trip's first stop, nor a stop
        that only takes them on (a bus station's departure platforms)."""
        starts = np.zeros(len(self.flat.p_stops), dtype=bool)
        starts[self.flat.p_stop_start[:-1]] = True
        return frozenset(self.flat.p_stops[self.flat.p_drop & ~starts].tolist())

    def runs(self, service_date: date) -> np.ndarray:
        """bool per trip (numbered as in `flat`): does it run on this service date?"""
        active = self.active_services(service_date)
        size = max(int(self.flat.trip_service.max(initial=0)), int(active.max(initial=0))) + 1
        lookup = np.zeros(size, dtype=bool)
        lookup[active] = True
        return lookup[self.flat.trip_service]

    def active_services(self, service_date: date) -> np.ndarray:
        weekday = service_date.weekday()
        return np.array(
            [
                sid
                for sid, (days, start, end) in self.calendar.items()
                if days[weekday] and start <= service_date <= end
            ],
            dtype=np.int32,
        )

    def nbytes(self) -> int:
        return sum(p.arr.nbytes + p.dep.nbytes + p.stops.nbytes for p in self.patterns)


def _split_fifo(trips: list[_Trip]) -> list[list[_Trip]]:
    """Trips sorted by first departure, split so no trip overtakes another inside a
    pattern: every column of a pattern's times is then sorted (the search relies on it).
    Any subset of such a group keeps the property, so a service date's slice does too."""
    groups: list[list[_Trip]] = []
    for t in sorted(trips, key=lambda t: (int(t.dep[0]), t.trip_id)):
        for g in groups:
            last = g[-1]
            if (t.dep >= last.dep).all() and (t.arr >= last.arr).all():
                g.append(t)
                break
        else:
            groups.append([t])
    return groups


def _group(rows, network: Network, grouped: dict) -> None:
    index = network.stop_ids
    for r in rows:
        stops = tuple(index[s] for s in r.stops)
        key = (r.line_ref, stops, tuple(r.pickup), tuple(r.dropoff))
        if key not in grouped:
            grouped[key] = (LineInfo(r.line_ref, r.agency_id, r.short_name), [])
        grouped[key][1].append(
            _Trip(
                r.id,
                r.headsign,
                r.service_id,
                np.array(r.arr, dtype=np.int32),
                np.array(r.dep, dtype=np.int32),
            )
        )


def _patterns(grouped: dict) -> tuple[list[Pattern], list[np.ndarray]]:
    patterns: list[Pattern] = []
    services: list[np.ndarray] = []
    for key in sorted(grouped, key=lambda k: (k[0], k[1])):
        line, trips = grouped[key]
        _, stops, pickup, dropoff = key
        for group in _split_fifo(trips):
            patterns.append(
                Pattern(
                    line=line,
                    stops=np.array(stops, dtype=np.int32),
                    pickup=np.array(pickup, dtype=bool),
                    dropoff=np.array(dropoff, dtype=bool),
                    trip_ids=[t.trip_id for t in group],
                    headsigns=[t.headsign for t in group],
                    arr=np.vstack([t.arr for t in group]),
                    dep=np.vstack([t.dep for t in group]),
                )
            )
            services.append(np.array([t.service_id for t in group], dtype=np.int32))
    return patterns, services


async def build_trips(engine: AsyncEngine, network: Network, *, timeout_s: float = 120) -> AllTrips:
    grouped: dict = {}
    async with engine.connect() as conn:
        # The whole feed's 13 M stop times take longer than the 2 s other queries get.
        await conn.execute(
            text(
                "SELECT set_config('statement_timeout', :t, true),"
                " set_config('work_mem', '256MB', true)"
            ),
            {"t": f"{int(timeout_s * 1000)}ms"},
        )
        calendar = {
            r.service_id: (
                (r.mon, r.tue, r.wed, r.thu, r.fri, r.sat, r.sun),
                r.start_date,
                r.end_date,
            )
            for r in await conn.execute(text(_CALENDAR))
        }
        result = await conn.stream(text(_ALL_TRIPS))
        async for part in result.partitions(5000):  # rows become arrays as they arrive
            await asyncio.to_thread(_group, part, network, grouped)
    patterns, services = await asyncio.to_thread(_patterns, grouped)
    flat, patterns = await asyncio.to_thread(_flatten, patterns, services, len(network.stops))
    return AllTrips(patterns, services, calendar, flat)


def day_of(trips: AllTrips, network: Network, service_date: date) -> DayTimetable:
    """The service date's trips: each pattern cut to the trips that run that day."""
    active = trips.active_services(service_date)
    top = max((int(x.max()) for x in trips.services if len(x)), default=0)
    runs = np.zeros(max(top, int(active.max(initial=0))) + 1, dtype=bool)  # service_id -> runs?
    runs[active] = True
    patterns: list[Pattern] = []
    for p, services in zip(trips.patterns, trips.services, strict=True):
        keep = np.nonzero(runs[services])[0]
        if len(keep) == 0:
            continue
        if len(keep) == len(services):
            patterns.append(p)
            continue
        patterns.append(
            Pattern(
                line=p.line,
                stops=p.stops,
                pickup=p.pickup,
                dropoff=p.dropoff,
                trip_ids=[p.trip_ids[i] for i in keep],
                headsigns=[p.headsigns[i] for i in keep],
                arr=p.arr[keep],
                dep=p.dep[keep],
            )
        )
    by_stop: list[list[tuple[int, int]]] = [[] for _ in network.stops]
    for p_i, p in enumerate(patterns):
        for pos, stop in enumerate(p.stops.tolist()):
            by_stop[stop].append((p_i, pos))
    return DayTimetable(service_date, patterns, by_stop)


async def build_day(
    engine: AsyncEngine, network: Network, service_date: date, *, timeout_s: float = 300
) -> DayTimetable:
    """One service date straight from the database (tests and tools; the store cuts
    every date from one build_trips)."""
    return day_of(await build_trips(engine, network, timeout_s=timeout_s), network, service_date)
