"""Live delays applied to the planner's candidates (design:
docs/superpowers/specs/2026-12-08-planner-live-design.md). A bus that has left is
removed; the others move to their expected times. The same matching and trust rules as
arrivals and tracking, so the three agree."""

import math
from dataclasses import replace
from datetime import date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from transit.live import Located, TripStop, believed, match_rides, trip_stops
from transit.reliability import ReliabilityService
from transit.settings import Settings
from transit.stride import StrideClient
from transit.trip_candidates import Candidate, Live, instant
from transit.typical_delay import OnTheRoad, delays_for


def _boards_at(c: Candidate, stops: list[TripStop]) -> int:
    return next(
        i for i, s in enumerate(stops) if s.code == c.board.code and s.departure_s == c.board_s
    )


def _alights_at(c: Candidate, stops: list[TripStop], boarding: int) -> int:
    return next(
        i
        for i, s in enumerate(stops)
        if i > boarding and s.code == c.alight.code and s.arrival_s == c.alight_s
    )


def shifted(
    c: Candidate,
    stops: list[TripStop],
    located: Located,
    *,
    board_delay_s: int,
    alight_delay_s: int,
    gps_age_min: int,
    now: datetime,
) -> Candidate | None:
    """The candidate at its expected times; None if the bus has left the boarding stop."""
    boarding = _boards_at(c, stops)
    if not located.at_terminal and located.segment >= boarding:
        return None  # its GPS is beyond the stop
    late_by = (now - instant(c.service_date, c.board_s)).total_seconds()
    if board_delay_s < late_by:  # by its delay it should have been here already
        # A bus still at the first stop is due now only for a rider boarding there:
        # further along, an old report says nothing about where it is.
        if not (located.at_terminal and boarding == 0):
            return None
        due = math.ceil(late_by)  # still at its first stop: it is due now
        alight_delay_s += due - board_delay_s
        board_delay_s = due
    return replace(
        c,
        board_s=c.board_s + board_delay_s,
        alight_s=c.alight_s + alight_delay_s,
        live=Live(board_delay_s, gps_age_min),
    )


def _boarding(c: Candidate) -> datetime:
    return instant(c.service_date, c.board_s)


def lookback_start(start: datetime, settings: Settings, now: datetime) -> datetime:
    """Search earlier departures too when the trip is about now: a late bus may still
    be on its way."""
    if start <= now + timedelta(minutes=settings.plan_live_ahead_minutes):
        return start - timedelta(minutes=settings.plan_late_lookback_minutes)
    return start


def _lines(candidates, limit: int, skip: tuple[int, ...] = ()) -> list[int]:
    found = dict.fromkeys(c.line_ref for c in candidates if c.line_ref not in skip)
    return list(found)[:limit]


async def with_live(
    engine: AsyncEngine,
    stride: StrideClient,
    reliability: ReliabilityService,
    candidates: list[Candidate],
    *,
    chosen: list[Candidate],
    missed: list[Candidate],
    settings: Settings,
    now: datetime,
) -> tuple[list[Candidate], set[tuple[str, date]]]:
    """(`candidates` with live delays, the trips whose bus has left). Asks about the lines
    of the `chosen` options, and a few whose timetable time looks `missed`, since a late
    bus can still be caught. Waits at most `plan_live_wait_s`, holding no database
    connection meanwhile; a line that doesn't answer keeps its timetable times."""
    soonest = now - timedelta(minutes=settings.plan_late_lookback_minutes)
    latest = now + timedelta(minutes=settings.plan_live_ahead_minutes)
    near = {c for c in candidates if soonest <= _boarding(c) <= latest}
    lines = _lines((c for c in chosen if c in near), settings.max_options)
    # The most recently missed first: those are the likeliest to be running late.
    recent = sorted(
        (c for c in missed if c in near),
        key=lambda c: (-_boarding(c).timestamp(), c.line_ref, c.trip_id),
    )
    lines += _lines(recent, settings.plan_live_late_lines, tuple(lines))
    gone: set[tuple[str, date]] = set()
    if not lines:
        return candidates, gone
    positions = await stride.live_positions_within(lines, settings.plan_live_wait_s)

    found: dict[tuple, tuple[list[TripStop], Located, int]] = {}
    if any(positions.values()):
        async with engine.connect() as conn:
            for line, line_positions in positions.items():
                of_line = {(c.trip_id, c.service_date) for c in near if c.line_ref == line}
                dates = sorted({day for _, day in of_line})
                matched = await match_rides(conn, line, line_positions, dates)
                for key, position in matched.items():
                    if key not in of_line:
                        continue
                    stops = await trip_stops(conn, key[0])
                    if located := believed(stops, key[1], position, now, settings):
                        age = int((now - position.recorded_at).total_seconds() // 60)
                        found[key] = (stops, located, age)

    ends: dict[tuple, dict[Candidate, tuple[int, int]]] = {key: {} for key in found}
    for c in candidates:
        key = (c.trip_id, c.service_date)
        if key in found:
            boarding = _boards_at(c, found[key][0])
            ends[key][c] = boarding, _alights_at(c, found[key][0], boarding)
    line_of = {(c.trip_id, c.service_date): c.line_ref for c in candidates}
    delays = await delays_for(
        reliability,
        {
            key: OnTheRoad(
                line_of[key],
                stops,
                key[1],
                located,
                {i for pair in ends[key].values() for i in pair},
            )
            for key, (stops, located, _) in found.items()
        },
        settings=settings,
        now=now,
    )

    adjusted = []
    for c in candidates:
        key = (c.trip_id, c.service_date)
        if live := found.get(key):
            stops, located, age = live
            board, alight = ends[key][c]
            c = shifted(
                c,
                stops,
                located,
                board_delay_s=delays[key][board],
                alight_delay_s=delays[key][alight],
                gps_age_min=age,
                now=now,
            )
        if c is None:
            gone.add(key)
        else:
            adjusted.append(c)
    return adjusted, gone
