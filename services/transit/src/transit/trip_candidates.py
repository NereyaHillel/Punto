"""Trip planner queries over the `gtfs` timetable (step 4 design:
docs/superpowers/specs/2026-12-07-trip-planner-design.md).

Finds every (trip, boarding stop, alighting stop) that works in a time window and
the next catchable departure. The rules that pick options live in planner.py.
Times in `gtfs.stop_times` are seconds since the service date's local midnight
and may exceed 24 h. All values are bind parameters.
"""

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

TZ = ZoneInfo("Asia/Jerusalem")
EARTH_RADIUS_M = 6_371_000

type TimeType = Literal["depart_at", "arrive_by"]


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float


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
class NextDeparture:
    candidate: Candidate
    beats_walking: bool  # walk + bus + walk no longer than walking all the way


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


# --- SQL -------------------------------------------------------------------------

_M_PER_DEG_LAT = EARTH_RADIUS_M * math.pi / 180


def _near(prefix: str) -> str:
    """Stops within :{prefix}_r metres of (:{prefix}_lat, :{prefix}_lon): a box prefilter
    on ix_stops_lat_lon, then the equirectangular distance (as planner.distance_m)."""
    lat, lon = f"CAST(:{prefix}_lat AS float8)", f"CAST(:{prefix}_lon AS float8)"
    dist = (
        f"{EARTH_RADIUS_M} * sqrt(power(radians(s.lat - {lat}), 2)"
        f" + power(radians(s.lon - {lon}) * cos(radians({lat})), 2))"
    )
    return f"""
        SELECT s.id, s.code, s.name, s.name_en, s.lat, s.lon, {dist} AS dist
        FROM gtfs.stops s
        WHERE s.lat BETWEEN {lat} - CAST(:{prefix}_dlat AS float8)
                        AND {lat} + CAST(:{prefix}_dlat AS float8)
          AND s.lon BETWEEN {lon} - CAST(:{prefix}_dlon AS float8)
                        AND {lon} + CAST(:{prefix}_dlon AS float8)
          AND {dist} <= CAST(:{prefix}_r AS float8)
    """


def _near_params(prefix: str, point: Point, radius_m: float) -> dict:
    dlat = radius_m / _M_PER_DEG_LAT * 1.01
    dlon = dlat / max(0.1, math.cos(math.radians(point.lat)))
    return {
        f"{prefix}_lat": point.lat,
        f"{prefix}_lon": point.lon,
        f"{prefix}_r": radius_m,
        f"{prefix}_dlat": dlat,
        f"{prefix}_dlon": dlon,
    }


def runs_on(day: str) -> str:
    """The calendar row `c` runs on date expression `day` (date range + weekday flag)."""
    return f"""{day} BETWEEN c.start_date AND c.end_date
        AND CASE extract(isodow FROM {day})
            WHEN 1 THEN c.mon WHEN 2 THEN c.tue WHEN 3 THEN c.wed WHEN 4 THEN c.thu
            WHEN 5 THEN c.fri WHEN 6 THEN c.sat ELSE c.sun END"""


# The time-filtered end ("anchor": boarding for depart_at, alighting for arrive_by) is
# found first and MATERIALIZED, then the other end is joined to it by trip. Without the
# fences Postgres guesses ~1 stop near the far end (there are 10-30), puts that end
# outside, and redoes the anchor search per stop (~450 ms on the real feed). y (the
# anchor trips' later/earlier stops) is fenced too, then matched to the far end by hash.
_ANCHOR = {
    # time_type: (near CTE, its stop_times time column, can board/alight flag)
    "depart_at": ("o", "departure_s", "pickup_type"),
    "arrive_by": ("d", "arrival_s", "drop_off_type"),
}


def _candidates_sql(time_type: str) -> str:
    near, col, flag = _ANCHOR[time_type]
    other, other_col, other_flag, seq_cmp = (
        ("d", "arrival_s", "drop_off_type", ">")
        if time_type == "depart_at"
        else ("o", "departure_s", "pickup_type", "<")
    )
    days = (
        "SELECT * FROM unnest(CAST(:days AS date[]), CAST(:s0 AS int[]),"
        " CAST(:s1 AS int[])) AS w(day, s0, s1)"
    )
    b, a = ("x", "z") if time_type == "depart_at" else ("z", "x")
    return f"""
    WITH o AS MATERIALIZED ({_near("o")}),
    d AS MATERIALIZED ({_near("d")}),
    w AS ({days}),
    x AS MATERIALIZED (
        SELECT st.trip_id, st.seq, st.{col} AS t_s, n.code, n.name, n.name_en, n.lat, n.lon,
               w.day, t.line_ref, t.headsign
        FROM {near} n
        JOIN gtfs.stop_times st ON st.stop_id = n.id AND st.{flag} <> 1
        JOIN w ON st.{col} BETWEEN w.s0 AND w.s1
        JOIN gtfs.trips t ON t.id = st.trip_id
        JOIN gtfs.calendar c ON c.service_id = t.service_id AND {runs_on("w.day")}
    ),
    y AS MATERIALIZED (
        SELECT x.trip_id, x.seq AS x_seq, x.day, st.stop_id, st.{other_col} AS t_s
        FROM x
        JOIN gtfs.stop_times st ON st.trip_id = x.trip_id AND st.seq {seq_cmp} x.seq
             AND st.{other_flag} <> 1
    ),
    z AS (
        SELECT y.trip_id, y.x_seq, y.day, y.t_s, m.code, m.name, m.name_en, m.lat, m.lon
        FROM y JOIN {other} m ON m.id = y.stop_id
    )
    SELECT x.trip_id, x.day AS service_date, x.line_ref, r.agency_id, r.short_name, x.headsign,
           {b}.code AS b_code, {b}.name AS b_name, {b}.name_en AS b_name_en, {b}.lat AS b_lat,
           {b}.lon AS b_lon, {b}.t_s AS board_s,
           {a}.code AS a_code, {a}.name AS a_name, {a}.name_en AS a_name_en, {a}.lat AS a_lat,
           {a}.lon AS a_lon, {a}.t_s AS alight_s
    FROM x JOIN z ON z.trip_id = x.trip_id AND z.x_seq = x.seq AND z.day = x.day
    JOIN gtfs.routes r ON r.line_ref = x.line_ref
    """


_CANDIDATES = {tt: _candidates_sql(tt) for tt in _ANCHOR}

# The earliest catchable boarding over many service dates, in one query: pair every
# boarding at an origin stop with a later alighting at a destination stop of the same
# trip (any date; a hash join of two small index scans), then keep the pairs whose
# calendar runs on a date and whose departure is ≥ that date's :s_min + the walk.
# A per-date loop instead cost up to ~4.7 s for a "no route" answer on the real feed.
_NEXT = f"""
    WITH o AS MATERIALIZED ({_near("o")}),
    d AS MATERIALIZED ({_near("d")}),
    bo AS MATERIALIZED (
        SELECT st.trip_id, st.seq, st.departure_s, n.code, n.name, n.name_en, n.lat, n.lon,
               60 * ceil(n.dist * CAST(:factor AS float8) / CAST(:m_per_min AS float8))
                   AS walk_s
        FROM o n JOIN gtfs.stop_times st ON st.stop_id = n.id AND st.pickup_type <> 1
    ),
    al AS MATERIALIZED (
        SELECT st.trip_id, st.seq, st.arrival_s, m.code, m.name, m.name_en, m.lat, m.lon,
               60 * ceil(m.dist * CAST(:factor AS float8) / CAST(:m_per_min AS float8))
                   AS walk_a_s
        FROM d m JOIN gtfs.stop_times st ON st.stop_id = m.id AND st.drop_off_type <> 1
    ),
    pairs AS MATERIALIZED (
        SELECT bo.trip_id, bo.departure_s, bo.walk_s,
               bo.code AS b_code, bo.name AS b_name, bo.name_en AS b_name_en,
               bo.lat AS b_lat, bo.lon AS b_lon,
               al.arrival_s, al.code AS a_code, al.name AS a_name, al.name_en AS a_name_en,
               al.lat AS a_lat, al.lon AS a_lon,
               (al.arrival_s + al.walk_a_s) - (bo.departure_s - bo.walk_s)
                   <= CAST(:max_s AS int) AS beats_walking
        FROM bo JOIN al ON al.trip_id = bo.trip_id AND al.seq > bo.seq
    ),
    w AS (
        SELECT * FROM unnest(CAST(:days AS date[]), CAST(:s_min AS int[]),
                             CAST(:s_max AS int[])) AS w(day, s_min, s_max)
    )
    SELECT p.trip_id, w.day AS service_date, t.line_ref, r.agency_id, r.short_name,
           t.headsign, p.b_code, p.b_name, p.b_name_en, p.b_lat, p.b_lon,
           p.departure_s AS board_s, p.a_code, p.a_name, p.a_name_en, p.a_lat, p.a_lon,
           p.arrival_s AS alight_s, p.beats_walking
    FROM pairs p
    JOIN gtfs.trips t ON t.id = p.trip_id
    JOIN gtfs.calendar c ON c.service_id = t.service_id
    JOIN w ON {runs_on("w.day")}
         AND p.departure_s >= w.s_min + p.walk_s AND p.departure_s <= w.s_max
    JOIN gtfs.routes r ON r.line_ref = t.line_ref
    WHERE NOT EXISTS (
        SELECT 1 FROM unnest(CAST(:gone_ids AS text[]), CAST(:gone_days AS date[])) g(id, day)
        WHERE g.id = p.trip_id AND g.day = w.day)
    ORDER BY p.beats_walking DESC,
             (w.day - CAST(:day0 AS date)) * 86400 + p.departure_s, r.short_name, p.trip_id
    LIMIT 1
"""


def _candidate(row) -> Candidate:
    return Candidate(
        trip_id=row.trip_id,
        service_date=row.service_date,
        line_ref=row.line_ref,
        agency_id=row.agency_id,
        short_name=row.short_name,
        headsign=row.headsign,
        board=StopPoint(row.b_code, row.b_name, row.b_name_en, row.b_lat, row.b_lon),
        board_s=row.board_s,
        alight=StopPoint(row.a_code, row.a_name, row.a_name_en, row.a_lat, row.a_lon),
        alight_s=row.alight_s,
    )


async def timetable_loaded(conn: AsyncConnection) -> bool:
    return (await conn.execute(text("SELECT EXISTS (SELECT 1 FROM gtfs.feed)"))).scalar_one()


async def count_stops_near(conn: AsyncConnection, point: Point, radius_m: float) -> int:
    sql = text(f"SELECT count(*) FROM ({_near('o')}) n")
    return (await conn.execute(sql, _near_params("o", point, radius_m))).scalar_one()


async def find_candidates(
    conn: AsyncConnection,
    *,
    origin: Point,
    destination: Point,
    radius_m: float,
    windows: list[ServiceWindow],
    time_type: TimeType,
) -> list[Candidate]:
    """Every (trip, service date, boarding stop, alighting stop) running in the windows."""
    if not windows:
        return []
    params = {
        **_near_params("o", origin, radius_m),
        **_near_params("d", destination, radius_m),
        "days": [w.service_date for w in windows],
        "s0": [w.s0 for w in windows],
        "s1": [w.s1 for w in windows],
    }
    rows = await conn.execute(text(_CANDIDATES[time_type]), params)
    return [_candidate(r) for r in rows]


async def find_next_departure(
    conn: AsyncConnection,
    *,
    origin: Point,
    destination: Point,
    radius_m: float,
    after: datetime,
    until: datetime,
    rule: WalkRule,
    max_door_to_door_s: int,
    gone: set[tuple[str, date]] = frozenset(),
    timeout_s: float = 10,
) -> NextDeparture | None:
    """The earliest boarding the rider can still walk to (departure ≥ `after` + walk to
    that stop), up to `until`, on any service date, among rides whose walk + bus + walk
    takes at most `max_door_to_door_s` (walking there); if there are none, the earliest
    slower ride with `beats_walking=False`. None if no ride at all."""
    day0 = after.astimezone(TZ).date() - timedelta(days=1)
    days = [day0 + timedelta(days=i) for i in range((until.astimezone(TZ).date() - day0).days + 1)]
    params = {
        **_near_params("o", origin, radius_m),
        **_near_params("d", destination, radius_m),
        "factor": rule.detour_factor,
        "m_per_min": rule.speed_kmh * 1000 / 60,
        "day0": day0,
        "max_s": max_door_to_door_s,
        "gone_ids": [trip for trip, _ in gone],
        "gone_days": [day for _, day in gone],
        "days": days,
        "s_min": [int((after - midnight(d)).total_seconds()) for d in days],
        "s_max": [int((until - midnight(d)).total_seconds()) for d in days],
    }
    # It pairs a week of departures: 1-2.4 s on the real feed, more than the limit for
    # ordinary queries (db.py), and in 4 MB of working memory it spills to disk. Both
    # are raised for this transaction only.
    await conn.execute(
        text(
            "SELECT set_config('statement_timeout', :timeout, true),"
            " set_config('work_mem', '64MB', true)"
        ),
        {"timeout": f"{int(timeout_s * 1000)}ms"},
    )
    row = (await conn.execute(text(_NEXT), params)).first()
    return NextDeparture(_candidate(row), row.beats_walking) if row else None
