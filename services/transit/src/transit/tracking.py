"""Following one trip: its stops and where the bus is now, live or estimated (step 7
design: docs/superpowers/specs/2026-12-08-trip-tracking-design.md)."""

import math
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from transit.live import Located, TripStop, believed, match_rides
from transit.problems import Problem
from transit.reliability import ReliabilityService
from transit.route_line import LineCache, RouteLine, build_line
from transit.settings import Settings
from transit.stride import LivePosition, StrideClient, StrideUnavailable
from transit.trip_candidates import TZ, instant, runs_on
from transit.typical_delay import OnTheRoad, delays_at

type State = Literal["not_started", "on_route", "finished"]


def place_at(stops: list[TripStop], seconds: float) -> tuple[int, float, State]:
    """(leg, how far through it 0..1, state) at a timetable time. Leg i runs from stop i
    to stop i + 1; while the timetable has the bus waiting, it is at the leg's end."""
    if seconds < stops[0].departure_s:
        return 0, 0.0, "not_started"
    if seconds >= stops[-1].arrival_s:
        return len(stops) - 2, 1.0, "finished"
    leg = max(i for i in range(len(stops) - 1) if stops[i].departure_s <= seconds)
    start, end = stops[leg].departure_s, stops[leg + 1].arrival_s
    if seconds >= end:
        return leg, 1.0, "on_route"
    return leg, (seconds - start) / (end - start), "on_route"


def moved(stops: list[TripStop], delays: list[int]) -> list[TripStop]:
    """The stops at their expected times, never earlier than the stop before: one without
    a figure keeps the bus's delay now, which can be less than the last one's."""
    found, reached = [], -math.inf
    for s, delay in zip(stops, delays, strict=True):
        arrival = max(reached, s.arrival_s + delay)
        reached = max(arrival, s.departure_s + delay)
        found.append(replace(s, arrival_s=arrival, departure_s=reached))
    return found


@dataclass(frozen=True)
class TrackStop:
    code: int
    name_he: str
    name_en: str | None
    lat: float
    lon: float
    scheduled_at: datetime
    expected_at: datetime
    passed: bool


@dataclass(frozen=True)
class LastSeen:
    lat: float
    lon: float
    at: datetime


@dataclass(frozen=True)
class TrackBus:
    source: Literal["live", "estimated"]
    state: State
    lat: float
    lon: float
    delay_min: int | None
    gps_age_min: int | None
    last_seen: LastSeen | None


@dataclass(frozen=True)
class Tracking:
    line_ref: int
    short_name: str
    agency_id: int
    headsign: str
    live: Literal["ok", "unavailable"]
    bus: TrackBus
    stops: list[TrackStop]


_TRIP = f"""
    SELECT t.line_ref, r.short_name, r.agency_id, t.headsign, t.shape_id,
           (SELECT loaded_at FROM gtfs.feed LIMIT 1) AS loaded_at
    FROM gtfs.trips t
    JOIN gtfs.routes r ON r.line_ref = t.line_ref
    JOIN gtfs.calendar c ON c.service_id = t.service_id
    WHERE t.id = :trip AND {runs_on("CAST(:day AS date)")}
"""

_STOPS = """
    SELECT st.seq, s.code, s.lat, s.lon, st.arrival_s, st.departure_s, st.pickup_type,
           s.name, s.name_en
    FROM gtfs.stop_times st JOIN gtfs.stops s ON s.id = st.stop_id
    WHERE st.trip_id = :trip ORDER BY st.seq
"""


_SHAPE_OF = """
    SELECT t.shape_id, (SELECT loaded_at FROM gtfs.feed LIMIT 1) AS loaded_at
    FROM gtfs.trips t WHERE t.id = :trip
"""


def _unknown(trip_id: str) -> Problem:
    if "\x00" in trip_id:
        return Problem("NOT_FOUND", 404, "no such trip")
    return Problem("NOT_FOUND", 404, f"no trip {trip_id!r}")


async def _stops_of(conn: AsyncConnection, trip_id: str):
    rows = (await conn.execute(text(_STOPS), {"trip": trip_id})).all()
    return [TripStop(*row[:7]) for row in rows], [(row.name, row.name_en) for row in rows]


async def _line(
    conn: AsyncConnection,
    lines: LineCache,
    trip_id: str,
    trip,
    stops: list[TripStop],
    settings: Settings,
) -> RouteLine:
    """The trip's line, cached until the next timetable load."""
    shape = None
    if trip.shape_id:
        sql = text("SELECT lats, lons FROM gtfs.shapes WHERE id = :id")
        row = (await conn.execute(sql, {"id": trip.shape_id})).first()
        if row:
            shape = list(zip(row.lats, row.lons, strict=True))
    points = [(s.lat, s.lon) for s in stops]
    return await lines.get(
        (trip.loaded_at, trip_id),
        lambda: build_line(points, shape, max_m=settings.route_match_max_m),
    )


async def trip_line(
    engine: AsyncEngine, lines: LineCache, *, trip_id: str, settings: Settings
) -> RouteLine:
    """The line to draw for a trip, on whatever date it runs; NOT_FOUND if unknown."""
    if "\x00" in trip_id:  # Postgres text cannot hold NUL
        raise _unknown(trip_id)
    async with engine.connect() as conn:
        trip = (await conn.execute(text(_SHAPE_OF), {"trip": trip_id})).first()
        if trip is None:
            raise _unknown(trip_id)
        stops, _ = await _stops_of(conn, trip_id)
        return await _line(conn, lines, trip_id, trip, stops, settings)


async def tracking(
    engine: AsyncEngine,
    stride: StrideClient,
    lines: LineCache,
    reliability: ReliabilityService,
    *,
    trip_id: str,
    service_date: date,
    now: datetime,
    settings: Settings,
) -> Tracking:
    """The trip's stops and bus. The database connection is released while Stride
    (3-10 s) is asked; Stride failing only means the bus is estimated."""
    if "\x00" in trip_id:  # Postgres text cannot hold NUL
        raise _unknown(trip_id)
    async with engine.connect() as conn:
        trip = (await conn.execute(text(_TRIP), {"trip": trip_id, "day": service_date})).first()
        if trip is None:
            raise _unknown(trip_id)
        stops, names = await _stops_of(conn, trip_id)
        line = await _line(conn, lines, trip_id, trip, stops, settings)

    live: Literal["ok", "unavailable"] = "ok"
    positions: list[LivePosition] = []
    starts = instant(service_date, stops[0].departure_s)
    ends = instant(service_date, stops[-1].arrival_s)
    if (
        starts - timedelta(minutes=settings.live_lookback_minutes)
        <= now
        <= ends + timedelta(minutes=settings.live_max_delay_minutes)
    ):
        try:
            positions = await stride.live_positions(trip.line_ref)
        except StrideUnavailable:
            live = "unavailable"

    position: LivePosition | None = None
    located: Located | None = None
    if positions:
        async with engine.connect() as conn:
            matched = await match_rides(conn, trip.line_ref, positions, [service_date])
        position = matched.get((trip_id, service_date))
        if position:
            located = believed(stops, service_date, position, now, settings)

    delays = [0] * len(stops)
    if located:
        every = range(len(stops))
        late = await delays_at(
            reliability,
            OnTheRoad(trip.line_ref, stops, service_date, located, every),
            settings=settings,
            now=now,
        )
        delays = [late[i] for i in every]
    expected_stops = moved(stops, delays)
    leg, fraction, state = place_at(
        expected_stops, (now - instant(service_date, 0)).total_seconds()
    )
    if located and (leg, fraction) < (located.segment, located.fraction):
        leg, fraction = located.segment, located.fraction  # it was already there
    lat, lon = line.along(leg, fraction)
    seen = position if located else None
    bus = TrackBus(
        source="live" if located else "estimated",
        state=state,
        lat=lat,
        lon=lon,
        delay_min=round(located.delay_s / 60) if located else None,
        gps_age_min=int((now - seen.recorded_at).total_seconds() // 60) if seen else None,
        last_seen=LastSeen(seen.lat, seen.lon, seen.recorded_at.astimezone(TZ)) if seen else None,
    )

    def called(i: int, stop: TripStop) -> TrackStop:
        def at(s: TripStop) -> datetime:
            return instant(service_date, s.arrival_s if i == len(stops) - 1 else s.departure_s)

        scheduled, expected = at(stop), at(expected_stops[i])
        name, name_en = names[i]
        return TrackStop(
            stop.code, name, name_en, stop.lat, stop.lon, scheduled, expected, expected < now
        )

    return Tracking(
        line_ref=trip.line_ref,
        short_name=trip.short_name,
        agency_id=trip.agency_id,
        headsign=trip.headsign,
        live=live,
        bus=bus,
        stops=[called(i, s) for i, s in enumerate(stops)],
    )
