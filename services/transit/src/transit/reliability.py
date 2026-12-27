"""How often a line is on time at a stop, from the ride history in our own database
(docs/superpowers/specs/2026-12-22-ride-history-design.md).

The rules are plain Python over (planned time, delay) pairs. The service below them reads a
line and stop's 30 days and keeps the result in memory until a new day arrives, so a plan
that has judged its options has every card's figures ready.
"""

import asyncio
import contextlib
import logging
import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from transit.history import day_bounds
from transit.models import DAY_TYPES
from transit.settings import Settings
from transit.trip_candidates import TZ

log = logging.getLogger(__name__)

WHOLE_DAY = -1  # a Cell.hour meaning "every hour of this day type"

type Pair = tuple[int, int]  # (line_ref, the stop's sign code)


@dataclass(frozen=True)
class Cell:
    day_type: str
    hour: int  # 0-23, or WHOLE_DAY
    on_time_pct: float
    median_delay_s: int
    p90_delay_s: int
    n_buses: int
    steady_pct: float  # buses close to the median delay, however late that is


@dataclass(frozen=True)
class Figure:
    """What to tell the rider for one (day type, hour)."""

    day_type: str
    hour: int
    scope: Literal["hour", "day_type"] | None  # None: not enough data
    on_time_pct: int | None
    median_delay_min: int | None
    p90_delay_min: int | None
    n_buses: int
    steady_pct: int | None


def measure_at(firsts: list[tuple[int, int, int]], code: int) -> int:
    """Where to measure for a rider at `code`, from the line's (first stop, second stop,
    number of trips).

    At a line's first stop a waiting bus reports before it leaves, so the line is measured
    at its second stop instead."""
    starts, seconds = Counter(), Counter()
    for first, second, trips in firsts:
        starts[first] += trips
        if first == code:
            seconds[second] += trips
    if starts and starts.most_common(1)[0][0] == code:
        return seconds.most_common(1)[0][0]
    return code


def day_type_of(day: date) -> str:
    return {4: "fri", 5: "sat"}.get(day.weekday(), "sun_thu")


def aggregate(observed: list[tuple[datetime, int]], *, on_time_window_minutes: float) -> list[Cell]:
    """One cell per (day type, hour) and one per day type, ordered."""
    groups: dict[tuple[str, int], list[int]] = defaultdict(list)
    for planned, delay in observed:
        day_type = day_type_of(planned.date())
        groups[day_type, planned.hour].append(delay)
        groups[day_type, WHOLE_DAY].append(delay)
    window_s = on_time_window_minutes * 60
    cells = []
    for day_type, hour in sorted(groups, key=lambda k: (DAY_TYPES.index(k[0]), k[1])):
        delays = sorted(groups[day_type, hour])
        n = len(delays)
        median = statistics.median(delays)
        on_time = sum(abs(d) <= window_s for d in delays)
        steady = sum(abs(d - median) <= window_s for d in delays)
        cells.append(
            Cell(
                day_type=day_type,
                hour=hour,
                on_time_pct=100 * on_time / n,
                median_delay_s=round(median),
                p90_delay_s=delays[math.ceil(n * 9 / 10) - 1],
                n_buses=n,
                steady_pct=100 * steady / n,
            )
        )
    return cells


def select(cells: list[Cell], day_type: str, hour: int, *, min_buses: int) -> Figure:
    """The rider's hour if it has enough buses, else the whole day type, else nothing."""
    by_key = {(c.day_type, c.hour): c for c in cells}
    for scope, key in (("hour", (day_type, hour)), ("day_type", (day_type, WHOLE_DAY))):
        cell = by_key.get(key)
        if cell and cell.n_buses >= min_buses:
            return Figure(
                day_type,
                hour,
                scope,
                round(cell.on_time_pct),
                round(cell.median_delay_s / 60),
                round(cell.p90_delay_s / 60),
                cell.n_buses,
                round(cell.steady_pct),
            )
    cell = by_key.get((day_type, hour))
    return Figure(day_type, hour, None, None, None, None, cell.n_buses if cell else 0, None)


# --- from the database -------------------------------------------------------------------


@dataclass(frozen=True)
class Run:
    computed_at: datetime  # when the newest day came in
    window_from: date
    window_to: date


@dataclass(frozen=True)
class Report:
    status: Literal["ready", "calculating", "unavailable"]  # "calculating" is no longer sent
    run: Run | None
    cells: list[Cell]


UNAVAILABLE = Report("unavailable", None, [])


def fresh(report: Report, *, settings: Settings, now: datetime) -> bool:
    """Whether the history is recent enough to say something about the line today."""
    if report.run is None:
        return False
    age = now.astimezone(TZ).date() - report.run.window_to
    return age.days <= settings.reliability_colour_max_age_days


def usable_figure(
    report: Report, at: datetime, *, settings: Settings, now: datetime
) -> Figure | None:
    """The figure for the day type and hour of `at`; None when there is none, it has too few
    buses, or the history ends too long ago to vouch for the line."""
    if not fresh(report, settings=settings, now=now):
        return None
    local = at.astimezone(TZ)
    figure = select(
        report.cells,
        day_type_of(local.date()),
        local.hour,
        min_buses=settings.reliability_min_buses,
    )
    return figure if figure.scope is not None else None


# What the figures depend on: the days that are in, and the timetable.
_STAMP = """
    SELECT (SELECT loaded_at FROM gtfs.feed LIMIT 1) AS timetable,
           count(*) AS days, min(day) AS first, max(day) AS last, max(imported_at) AS imported_at
    FROM history_days"""

_HISTORY = """
    SELECT h.line_ref, h.stop_code, h.day, h.start_min, h.observed_s, h.planned_s
    FROM unnest(CAST(:lines AS int[]), CAST(:codes AS int[])) AS w(line_ref, stop_code)
    JOIN ride_history h ON h.line_ref = w.line_ref AND h.stop_code = w.stop_code"""

_FIRST_STOPS = """
    SELECT line_ref, first_code, second_code, n_trips
    FROM gtfs.line_first_stops WHERE line_ref = ANY(:lines)"""

_PARTITIONS = """
    SELECT inhrelid::regclass::text FROM pg_inherits
    WHERE inhparent = 'ride_history'::regclass"""


@dataclass
class _Memory:
    """What was read under one stamp. A new stamp starts a new one, so a slow read never
    puts old figures among new ones."""

    stamp: tuple
    cells: dict[Pair, list[Cell]] = field(default_factory=dict)
    first_stops: dict[int, list[tuple[int, int, int]]] = field(default_factory=dict)


class ReliabilityService:
    def __init__(self, engine: AsyncEngine, settings: Settings) -> None:
        self._engine = engine
        self._settings = settings
        self._memory = _Memory(())
        self._warming: asyncio.Task | None = None

    async def get(self, line_ref: int, code: int) -> Report:
        return (await self.reports([(line_ref, code)]))[line_ref, code]

    async def reports(self, pairs: Iterable[Pair]) -> dict[Pair, Report]:
        """Every pair's figures; what isn't in memory is read in one go."""
        wanted = list(dict.fromkeys(pairs))
        if not wanted:
            return {}
        async with self._engine.connect() as conn:
            # Before the rows: figures may be newer than their stamp, never older.
            stamp = (await conn.execute(text(_STAMP))).one()
            if tuple(stamp) != self._memory.stamp:
                self._memory = _Memory(tuple(stamp))
            memory = self._memory
            if stamp.days < self._settings.history_min_days:
                return dict.fromkeys(wanted, UNAVAILABLE)
            cells = {pair: memory.cells[pair] for pair in wanted if pair in memory.cells}
            missing = [pair for pair in wanted if pair not in cells]
            if missing:
                try:
                    cells |= await self._read(conn, memory, missing)
                except DBAPIError as exc:  # a plan doesn't fail for its figures
                    log.warning("reading the ride history failed: %s", type(exc.orig).__name__)
        run = Run(stamp.imported_at, stamp.first, stamp.last)
        return {p: Report("ready", run, cells[p]) if p in cells else UNAVAILABLE for p in wanted}

    async def _read(
        self, conn: AsyncConnection, memory: _Memory, pairs: list[Pair]
    ) -> dict[Pair, list[Cell]]:
        s = self._settings
        if lines := {line for line, _ in pairs} - memory.first_stops.keys():
            stops = defaultdict(list)
            for line, *trips in await conn.execute(text(_FIRST_STOPS), {"lines": sorted(lines)}):
                stops[line].append(tuple(trips))
            memory.first_stops |= {line: stops[line] for line in lines}
        measured = {p: (p[0], measure_at(memory.first_stops[p[0]], p[1])) for p in pairs}
        places = sorted(set(measured.values()))
        rows = await conn.execute(
            text(_HISTORY), {"lines": [p[0] for p in places], "codes": [p[1] for p in places]}
        )
        observed: dict[Pair, list[tuple[datetime, int]]] = defaultdict(list)
        most = s.live_max_delay_minutes * 60
        for line, code, day, starts, seen, planned in rows:
            midnight = int(day_bounds(day)[0].timestamp())
            observed[line, code] += [
                (datetime.fromtimestamp(midnight + start * 60 + plan, TZ), at - plan)
                for start, at, plan in zip(starts, seen, planned, strict=True)
                if abs(at - plan) <= most
            ]
        figures = {
            place: aggregate(observed[place], on_time_window_minutes=s.on_time_window_minutes)
            for place in places
        }
        found = {pair: figures[place] for pair, place in measured.items()}
        memory.cells |= found
        while len(memory.cells) > s.history_cache_entries:
            del memory.cells[next(iter(memory.cells))]  # the oldest
        return found

    async def start(self) -> None:
        """Read the whole history once in the background, so that after a boot no plan waits
        for the disk."""
        self._warming = asyncio.create_task(self._warm_up())

    async def _warm_up(self) -> None:
        try:
            async with self._engine.connect() as conn:
                for (table,) in (await conn.execute(text(_PARTITIONS))).all():
                    await conn.execute(text("SET LOCAL statement_timeout = 0"))
                    await conn.execute(text(f"SELECT sum(cardinality(planned_s)) FROM {table}"))
                    await conn.execute(text("SET LOCAL enable_seqscan = off"))  # now its index
                    await conn.execute(text(f"SELECT count(*) FROM {table}"))
                    await conn.commit()  # let go of the day: the import may want to drop it
        except Exception as exc:  # the first plans are only slower
            log.warning("ride history warm-up failed: %s", type(exc).__name__)

    async def aclose(self) -> None:
        if self._warming:
            self._warming.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._warming
