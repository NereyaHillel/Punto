"""Timetable time and the shapes shared by live data, tracking and the journey planner.

Times in `gtfs.stop_times` are seconds since the service date's local midnight and may
exceed 24 h (step 4 design: docs/superpowers/specs/2026-12-07-trip-planner-design.md).
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Jerusalem")
EARTH_RADIUS_M = 6_371_000

type TimeType = Literal["depart_at", "arrive_by"]


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float
    stop_code: int | None = None  # the rider chose this stop: board or get off only here


@dataclass(frozen=True)
class WalkRule:
    detour_factor: float
    speed_kmh: float


@dataclass(frozen=True)
class StopPoint:
    code: int
    name_he: str
    name_en: str | None
    lat: float
    lon: float


@dataclass(frozen=True)
class Live:
    delay_s: int  # + late, - early
    gps_age_min: int


@dataclass(frozen=True)
class Candidate:
    trip_id: str
    service_date: date
    line_ref: int
    agency_id: int
    short_name: str
    headsign: str
    board: StopPoint
    board_s: int  # boarding departure_s on service_date
    alight: StopPoint
    alight_s: int  # alighting arrival_s on service_date
    live: Live | None = None  # set: board_s and alight_s already include its delay


@dataclass(frozen=True)
class ServiceWindow:
    service_date: date
    s0: int  # inclusive seconds after the service date's local midnight
    s1: int


def midnight(service_date: date) -> datetime:
    return datetime.combine(service_date, time(0), tzinfo=TZ)


def instant(service_date: date, seconds: int) -> datetime:
    """A timetable time as a local instant. Counted from local midnight: on the two
    DST nights a few night trips are an hour off (design, accepted)."""
    return midnight(service_date) + timedelta(seconds=seconds)


def service_windows(start: datetime, end: datetime) -> list[ServiceWindow]:
    """The [start, end] instants as seconds on each service date that can have trips
    then: the previous date too, since its trips run past midnight."""
    first = start.astimezone(TZ).date() - timedelta(days=1)
    last = end.astimezone(TZ).date()
    windows = []
    day = first
    while day <= last:
        base = midnight(day)
        s0 = max(0, int((start - base).total_seconds()))
        s1 = int((end - base).total_seconds())
        if s1 >= s0:
            windows.append(ServiceWindow(day, s0, s1))
        day += timedelta(days=1)
    return windows


def runs_on(day: str) -> str:
    """The calendar row `c` runs on date expression `day` (date range + weekday flag)."""
    return f"""{day} BETWEEN c.start_date AND c.end_date
        AND CASE extract(isodow FROM {day})
            WHEN 1 THEN c.mon WHEN 2 THEN c.tue WHEN 3 THEN c.wed WHEN 4 THEN c.thu
            WHEN 5 THEN c.fri WHEN 6 THEN c.sat ELSE c.sun END"""
