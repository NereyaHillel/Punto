"""Live buses: colour, position on a trip, delay, ride matching and arrivals (step 5
design: docs/superpowers/specs/2026-12-07-live-buses-design.md)."""

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from transit.problems import Problem
from transit.reliability import ReliabilityService, usable_figure
from transit.settings import Settings
from transit.stride import LivePosition, StrideClient, StrideUnavailable
from transit.trip_candidates import (
    EARTH_RADIUS_M,
    TZ,
    instant,
    runs_on,
    service_windows,
)
from transit.typical_delay import OnTheRoad, delays_for

# Segments within this of the nearest one are a tie (a street driven both ways): the
# one whose timetable time is closest to now wins.
NEAR_TIE_M = 30

type Colour = Literal["green", "orange", "red"]


def colour(
    gps_age_min: float | None,
    on_time_pct: float | None,
    *,
    fresh: float,
    stale: float,
    on_time_green: float,
) -> Colour:
    """Red: no GPS or too old. Green: fresh GPS and a line usually on time. Else orange
    (including no reliability data: nothing vouches for the line)."""
    if gps_age_min is None or gps_age_min > stale:
        return "red"
    if gps_age_min <= fresh and on_time_pct is not None and on_time_pct >= on_time_green:
        return "green"
    return "orange"


@dataclass(frozen=True)
class TripStop:
    seq: int
    code: int
    lat: float
    lon: float
    arrival_s: int
    departure_s: int
    pickup_type: int


@dataclass(frozen=True)
class Located:
    segment: int  # index of the stop the bus has left (0-based)
    fraction: float  # how far it is towards the next stop, 0..1
    delay_s: int  # + late, - early
    at_terminal: bool = False  # still at the first stop: it has not been passed


def _project(a: TripStop, b: TripStop, lat: float, lon: float) -> tuple[float, float, float]:
    """(distance in metres to the segment a->b, fraction along it, its length in metres),
    in an equirectangular plane."""
    k = math.cos(math.radians((a.lat + b.lat) / 2))
    dx, dy = (b.lon - a.lon) * k, b.lat - a.lat
    px, py = (lon - a.lon) * k, lat - a.lat
    length = dx * dx + dy * dy
    f = 0.0 if length == 0 else max(0.0, min(1.0, (px * dx + py * dy) / length))
    metres = EARTH_RADIUS_M * math.pi / 180
    return math.hypot(px - f * dx, py - f * dy) * metres, f, math.sqrt(length) * metres


def locate(
    stops: list[TripStop],
    service_date: date,
    pos: LivePosition,
    *,
    off_route_m: float,
    off_route_share: float,
    terminal_radius_m: float,
) -> Located | None:
    """Where on the trip the bus was, and how late, from its GPS point; None if the point
    is not on this trip. `stops` are the trip's stops in order (at least two).

    The route is drawn as straight lines between stops, so how far off counts as "on
    it" grows with the distance between the two stops (a road between towns curves)."""

    def delay(i: int, f: float) -> int:
        scheduled = stops[i].departure_s + f * (stops[i + 1].arrival_s - stops[i].departure_s)
        late = (pos.recorded_at - instant(service_date, scheduled)).total_seconds()
        if i == 0 and f == 0.0:  # waiting at the terminal is not "early"
            late = max(0.0, late)
        return round(late)

    segments = [_project(stops[i], stops[i + 1], pos.lat, pos.lon) for i in range(len(stops) - 1)]
    on_route = [
        (i, d, f)
        for i, (d, f, length) in enumerate(segments)
        if d <= max(off_route_m, off_route_share * length)
    ]
    candidates = []
    if on_route:
        nearest = min(d for _, d, _ in on_route)
        candidates = [
            Located(i, f, delay(i, f), at_terminal=i == 0 and f == 0.0)
            for i, d, f in on_route
            if d <= nearest + NEAR_TIE_M
        ]
    first = stops[0]
    if _project(first, first, pos.lat, pos.lon)[0] <= terminal_radius_m:
        # GPS jitter a few metres along the route is not "left early".
        candidates.append(Located(0, 0.0, delay(0, 0.0), at_terminal=True))
    if not candidates:
        return None
    return min(candidates, key=lambda c: (abs(c.delay_s), not c.at_terminal))


def next_stop_index(stops: list[TripStop], code: int, after: Located | None) -> int | None:
    """The index of the first boardable call at `code` the bus has not left yet; None if
    it has passed. Without a position, the first boardable call."""
    start = 0 if after is None or after.at_terminal else after.segment + 1
    for i in range(start, len(stops)):
        if stops[i].code == code and stops[i].pickup_type != 1:
            return i
    return None


async def trip_stops(conn: AsyncConnection, trip_id: str) -> list[TripStop]:
    rows = await conn.execute(
        text("""SELECT st.seq, s.code, s.lat, s.lon, st.arrival_s, st.departure_s, st.pickup_type
                FROM gtfs.stop_times st JOIN gtfs.stops s ON s.id = st.stop_id
                WHERE st.trip_id = :trip ORDER BY st.seq"""),
        {"trip": trip_id},
    )
    return [TripStop(*row) for row in rows]


def believed(
    stops: list[TripStop],
    service_date: date,
    position: LivePosition,
    now: datetime,
    settings: Settings,
) -> Located | None:
    """Where the bus was on this trip, if its GPS point can be trusted: recent, not from
    the future, on the route and not absurdly early or late. Arrivals and tracking both
    ask here, so they never disagree about a bus."""
    if position.recorded_at > now or _age_min(position, now) > settings.gps_stale_minutes:
        return None
    located = locate(
        stops,
        service_date,
        position,
        off_route_m=settings.live_off_route_m,
        off_route_share=settings.live_off_route_share,
        terminal_radius_m=settings.live_terminal_radius_m,
    )
    if located and abs(located.delay_s) <= settings.live_max_delay_minutes * 60:
        return located
    return None


_MATCH = f"""
    WITH w AS (
        SELECT * FROM unnest(CAST(:days AS date[]), CAST(:secs AS int[]),
                             CAST(:rides AS bigint[])) AS w(day, secs, ride)
    ),
    active AS (
        SELECT t.id, d.day,
               (SELECT st.departure_s FROM gtfs.stop_times st
                WHERE st.trip_id = t.id ORDER BY st.seq LIMIT 1) AS first_s
        FROM (SELECT DISTINCT day FROM w) d
        JOIN gtfs.trips t ON t.line_ref = :line
        JOIN gtfs.calendar c ON c.service_id = t.service_id AND {runs_on("d.day")}
    )
    SELECT a.id, w.day, w.ride FROM w JOIN active a ON a.day = w.day AND a.first_s = w.secs
"""


def _seconds_on(day: date, moment: datetime) -> int:
    """`moment` as timetable seconds on service date `day` (local wall clock, as instant())."""
    local = moment.astimezone(TZ)
    return (local.date() - day).days * 86400 + local.hour * 3600 + local.minute * 60 + local.second


async def match_rides(
    conn: AsyncConnection, line_ref: int, positions: list[LivePosition], dates: list[date]
) -> dict[tuple[str, date], LivePosition]:
    """(trip_id, service_date) -> position, matching by line and scheduled start time:
    live and timetable trip ids don't match (spec §4)."""
    wanted = [
        (day, _seconds_on(day, p.scheduled_start), p.ride_id) for day in dates for p in positions
    ]
    wanted = [w for w in wanted if w[1] >= 0]
    if not wanted:
        return {}
    by_ride = {p.ride_id: p for p in positions}
    days, secs, rides = (list(column) for column in zip(*wanted, strict=True))
    rows = await conn.execute(
        text(_MATCH), {"line": line_ref, "days": days, "secs": secs, "rides": rides}
    )
    matched: dict[tuple[str, date], LivePosition] = {}
    for trip_id, day, ride in rows:
        old = matched.get((trip_id, day))
        if old is None or by_ride[ride].recorded_at > old.recorded_at:
            matched[(trip_id, day)] = by_ride[ride]
    return matched


@dataclass(frozen=True)
class PassedBus:
    """A live bus that has, or may have, left the rider's stop."""

    trip_id: str
    service_date: date
    scheduled_at: datetime
    expected_at: datetime  # when it got there, by its delay
    delay_min: int
    seen_past: bool  # its GPS was beyond the stop; else only the estimate says it passed
    located: Located | None = None  # where that GPS was on the trip


@dataclass(frozen=True)
class Bus:
    trip_id: str
    service_date: date
    scheduled_at: datetime
    eta: datetime
    minutes: int
    delay_min: int | None
    gps_age_min: int | None
    on_time_pct: float | None
    colour: Colour
    located: Located | None = None  # where its GPS was on the trip


@dataclass(frozen=True)
class Arrivals:
    code: int
    name_he: str
    name_en: str | None
    line_ref: int
    short_name: str
    headsign: str | None
    live: Literal["ok", "unavailable"]
    buses: list[Bus]
    passed: list[PassedBus]


@dataclass(frozen=True)
class _Call:
    """A trip's boardable call(s) at the rider's stop in the window."""

    headsign: str
    times: list[datetime]  # scheduled, in stop order


_LINE_AT_STOP = """
    SELECT s.name, s.name_en,
           (SELECT r.short_name FROM gtfs.routes r WHERE r.line_ref = :line) AS short_name,
           EXISTS (
               SELECT 1 FROM gtfs.stops p
               JOIN gtfs.stop_times st ON st.stop_id = p.id AND st.pickup_type <> 1
               JOIN gtfs.trips t ON t.id = st.trip_id AND t.line_ref = :line
               WHERE p.code = :code
           ) AS served
    FROM gtfs.stops s WHERE s.code = :code ORDER BY s.id LIMIT 1
"""

_CALLS = f"""
    WITH w AS (
        SELECT * FROM unnest(CAST(:days AS date[]), CAST(:s0 AS int[]), CAST(:s1 AS int[]))
            AS w(day, s0, s1)
    )
    SELECT t.id, w.day, st.departure_s, t.headsign
    FROM gtfs.stops p
    JOIN gtfs.stop_times st ON st.stop_id = p.id AND st.pickup_type <> 1
    JOIN w ON st.departure_s BETWEEN w.s0 AND w.s1
    JOIN gtfs.trips t ON t.id = st.trip_id AND t.line_ref = :line
    JOIN gtfs.calendar c ON c.service_id = t.service_id AND {runs_on("w.day")}
    WHERE p.code = :code
    ORDER BY t.id, w.day, st.seq
"""


async def line_at_stop(conn: AsyncConnection, code: int, line_ref: int):
    """The stop's names and the line's number; NOT_FOUND unless riders can board that
    line at that stop code."""
    stop = (await conn.execute(text(_LINE_AT_STOP), {"code": code, "line": line_ref})).first()
    if stop is None:
        raise Problem("NOT_FOUND", 404, f"no stop with code {code}")
    if not stop.served:
        raise Problem("NOT_FOUND", 404, f"line {line_ref} does not stop at {code}")
    return stop


async def locate_trip(
    engine: AsyncEngine,
    stride: StrideClient,
    *,
    line_ref: int,
    trip_id: str,
    service_date: date,
    stops: list[TripStop],
    now: datetime,
    settings: Settings,
) -> Located | None:
    """Where one trip's bus was last seen; None if it wasn't, or Stride is down."""
    try:
        positions = await stride.live_positions(line_ref)
    except StrideUnavailable:
        return None
    if not positions:
        return None
    async with engine.connect() as conn:
        matched = await match_rides(conn, line_ref, positions, [service_date])
    position = matched.get((trip_id, service_date))
    return believed(stops, service_date, position, now, settings) if position else None


@dataclass(frozen=True)
class _Seen:
    """A live bus and the rider's stop on its trip."""

    position: LivePosition
    located: Located
    stops: list[TripStop]
    index: int  # the rider's stop in `stops`
    passed: bool  # its GPS was already beyond that stop
    delay_s: int  # expected there


async def arrivals(
    engine: AsyncEngine,
    stride: StrideClient,
    reliability: ReliabilityService,
    *,
    code: int,
    line_ref: int,
    now: datetime,
    settings: Settings,
) -> Arrivals:
    """The next buses of a line at a stop: timetable, shifted by each live bus's delay.
    The database connection is released while Stride (3-10 s) is asked."""
    late = timedelta(minutes=settings.live_max_delay_minutes)  # a late bus is still coming
    ahead = timedelta(minutes=settings.arrivals_ahead_minutes)
    windows = service_windows(now - late, now + ahead)
    async with engine.connect() as conn:
        stop = await line_at_stop(conn, code, line_ref)
        rows = await conn.execute(
            text(_CALLS),
            {
                "code": code,
                "line": line_ref,
                "days": [w.service_date for w in windows],
                "s0": [w.s0 for w in windows],
                "s1": [w.s1 for w in windows],
            },
        )
        calls: dict[tuple[str, date], _Call] = {}
        for trip_id, day, departure_s, headsign in rows:
            call = calls.setdefault((trip_id, day), _Call(headsign, []))
            call.times.append(instant(day, departure_s))

    report = await reliability.get(line_ref, code)
    live: Literal["ok", "unavailable"] = "ok"
    positions: list[LivePosition] = []
    if calls:
        try:
            positions = await stride.live_positions(line_ref)
        except StrideUnavailable:
            live = "unavailable"
    positions = [p for p in positions if p.recorded_at <= now]

    found: dict[tuple[str, date], tuple[LivePosition, Located, list[TripStop]]] = {}
    if positions:
        async with engine.connect() as conn:
            dates = sorted({day for _, day in calls})
            matched = await match_rides(conn, line_ref, positions, dates)
            for key, position in matched.items():
                if key not in calls:
                    continue
                stops = await trip_stops(conn, key[0])
                located = believed(stops, key[1], position, now, settings)
                if located:
                    found[key] = (position, located, stops)

    # Where the rider's stop is on each live bus's trip, and how late it is expected there.
    asked: dict[tuple[str, date], tuple[int, bool]] = {}
    for key, (_, located, stops) in found.items():
        index = next_stop_index(stops, code, located)
        passed_it = index is None  # already left the rider's stop
        if passed_it:
            index = next_stop_index(stops, code, None)
            if index is None:
                continue
        asked[key] = index, passed_it
    late = await delays_for(
        reliability,
        {
            key: OnTheRoad(line_ref, found[key][2], key[1], found[key][1], [index])
            for key, (index, _) in asked.items()
        },
        settings=settings,
        now=now,
    )
    delays = {
        key: _Seen(*found[key], index, passed_it, late[key][index])
        for key, (index, passed_it) in asked.items()
    }

    buses: list[tuple[Bus, str]] = []
    passed: list[PassedBus] = []

    def gone(key: tuple[str, date], *, seen_past: bool) -> None:
        bus = delays[key]
        scheduled = instant(key[1], bus.stops[bus.index].departure_s)
        passed.append(
            PassedBus(
                key[0],
                key[1],
                scheduled,
                scheduled + timedelta(seconds=bus.delay_s),
                round(bus.delay_s / 60),
                seen_past,
                bus.located,
            )
        )

    for key, call in calls.items():
        trip_id, day = key
        age = delay_min = None
        seen = delays.get(key)
        if seen:
            if seen.passed:
                gone(key, seen_past=True)
                continue
            scheduled = instant(day, seen.stops[seen.index].departure_s)
            eta = scheduled + timedelta(seconds=seen.delay_s)
            age, delay_min = _age_min(seen.position, now), round(seen.delay_s / 60)
        else:
            upcoming = [t for t in call.times if t >= now]
            if not upcoming:
                continue
            scheduled = eta = upcoming[0]
        if eta < now:
            # Its last GPS was still before the stop. Say it may have passed, except at
            # the first stop, where a bus that reported from there hasn't gone yet.
            if seen and not seen.located.at_terminal:
                gone(key, seen_past=False)
            continue
        figure = usable_figure(report, scheduled, settings=settings, now=now)
        on_time = figure.on_time_pct if figure else None
        bus = Bus(
            trip_id=trip_id,
            service_date=day,
            scheduled_at=scheduled,
            eta=eta,
            minutes=math.ceil((eta - now).total_seconds() / 60),
            delay_min=delay_min,
            gps_age_min=age,
            on_time_pct=on_time,
            colour=colour(
                age,
                on_time,
                fresh=settings.gps_fresh_minutes,
                stale=settings.gps_stale_minutes,
                on_time_green=settings.on_time_pct_green,
            ),
            located=seen.located if seen else None,
        )
        buses.append((bus, call.headsign))
    buses.sort(key=lambda item: (item[0].eta, item[0].trip_id))
    buses = buses[: settings.arrivals_count]
    return Arrivals(
        code=code,
        name_he=stop.name,
        name_en=stop.name_en,
        line_ref=line_ref,
        short_name=stop.short_name,
        headsign=buses[0][1] if buses else None,
        live=live,
        buses=[bus for bus, _ in buses],
        passed=sorted(passed, key=lambda b: (b.expected_at, b.trip_id)),
    )


def _age_min(position: LivePosition, now: datetime) -> int:
    return int((now - position.recorded_at).total_seconds() // 60)
