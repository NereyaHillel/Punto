"""How often a line is on time at a stop (step 6 design:
docs/superpowers/specs/2026-12-08-reliability-design.md).

The rules here are plain Python over Stride's passages; the storage and the
background jobs are below them.
"""

import asyncio
import logging
import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from transit.models import DAY_TYPES
from transit.settings import Settings
from transit.stride import Passage, StrideClient, StrideUnavailable
from transit.trip_candidates import TZ, midnight

log = logging.getLogger(__name__)

WHOLE_DAY = -1  # a Cell.hour meaning "every hour of this day type"
DAY_SECONDS = 86400


@dataclass(frozen=True)
class TripCall:
    code: int
    departure_s: int
    pickup_type: int


@dataclass(frozen=True)
class Cell:
    day_type: str
    hour: int  # 0-23, or WHOLE_DAY
    on_time_pct: float
    median_delay_s: int
    p90_delay_s: int
    n_buses: int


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


def measure_plan(trips: list[list[TripCall]], code: int) -> tuple[int, dict[int, int]]:
    """Where to measure for a rider at `code`, and how long after its start a trip
    gets there: {first departure_s: offset_s}.

    At a line's first stop a waiting bus reports before it leaves, so the line is
    measured at its second stop instead. A trip calling twice counts its first
    boardable call."""
    measure = code
    first_codes = Counter(t[0].code for t in trips if len(t) > 1)
    if first_codes and first_codes.most_common(1)[0][0] == code:
        seconds = Counter(t[1].code for t in trips if len(t) > 1 and t[0].code == code)
        measure = seconds.most_common(1)[0][0]
    offsets: dict[int, list[int]] = defaultdict(list)
    for trip in trips:
        calls = [c for c in trip if c.code == measure]
        if not calls:
            continue
        call = next((c for c in calls if c.pickup_type != 1), calls[0])
        offsets[trip[0].departure_s].append(call.departure_s - trip[0].departure_s)
    return measure, {start: round(statistics.median(v)) for start, v in offsets.items()}


def _start_seconds(p: Passage) -> int:
    local = p.scheduled_start.astimezone(TZ)
    return local.hour * 3600 + local.minute * 60 + local.second


def _stride_time(p: Passage, max_ride: timedelta) -> datetime | None:
    """Stride's planned time when it is possible: it is often missing, and sometimes a
    day off."""
    if p.planned_arrival and timedelta(0) <= p.planned_arrival - p.scheduled_start <= max_ride:
        return p.planned_arrival
    return None


def _planned(p: Passage, offsets: dict[int, int], max_ride: timedelta) -> datetime | None:
    if planned := _stride_time(p, max_ride):
        return planned
    start = _start_seconds(p)
    for seconds in (start, start + DAY_SECONDS):  # 00:30 may be a trip starting "24:30"
        if seconds in offsets:
            return p.scheduled_start + timedelta(seconds=offsets[seconds])
    return None


def observations(
    passages: list[Passage],
    offsets: dict[int, int],
    *,
    max_ride_hours: float,
    max_distance_m: float,
    max_delay_minutes: float,
) -> list[tuple[datetime, int]]:
    """(planned local time, delay in seconds, + late) of each bus that can be judged.

    A day without Stride's planned time borrows what the other days of the window show
    for the same start time: that is the timetable the rides actually had. Ours, which
    starts today, is only the last resort."""
    max_ride = timedelta(hours=max_ride_hours)
    first_visit: dict[int, Passage] = {}
    for p in passages:
        if p.ride_id not in first_visit or p.order < first_visit[p.ride_id].order:
            first_visit[p.ride_id] = p
    seen: dict[int, list[float]] = defaultdict(list)
    for p in first_visit.values():
        if planned := _stride_time(p, max_ride):
            seen[_start_seconds(p)].append((planned - p.scheduled_start).total_seconds())
    offsets = offsets | {start: round(statistics.median(v)) for start, v in seen.items()}
    found = []
    for p in first_visit.values():
        if p.observed_at is None or p.distance_m is None or p.distance_m > max_distance_m:
            continue
        planned = _planned(p, offsets, max_ride)
        if planned is None:
            continue
        delay = round((p.observed_at - planned).total_seconds())
        if abs(delay) <= max_delay_minutes * 60:
            found.append((planned.astimezone(TZ), delay))
    return found


def day_type_of(day: date) -> str:
    return {4: "fri", 5: "sat"}.get(day.weekday(), "sun_thu")


def aggregate(observed: list[tuple[datetime, int]], *, on_time_window_minutes: float) -> list[Cell]:
    """One cell per (day type, hour) and one per day type, ordered."""
    groups: dict[tuple[str, int], list[int]] = defaultdict(list)
    for planned, delay in observed:
        day_type = day_type_of(planned.date())
        groups[day_type, planned.hour].append(delay)
        groups[day_type, WHOLE_DAY].append(delay)
    cells = []
    for day_type, hour in sorted(groups, key=lambda k: (DAY_TYPES.index(k[0]), k[1])):
        delays = sorted(groups[day_type, hour])
        n = len(delays)
        on_time = sum(abs(d) <= on_time_window_minutes * 60 for d in delays)
        cells.append(
            Cell(
                day_type=day_type,
                hour=hour,
                on_time_pct=100 * on_time / n,
                median_delay_s=round(statistics.median(delays)),
                p90_delay_s=delays[math.ceil(n * 9 / 10) - 1],
                n_buses=n,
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
            )
    cell = by_key.get((day_type, hour))
    return Figure(day_type, hour, None, None, None, None, cell.n_buses if cell else 0)


# --- storage ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Run:
    computed_at: datetime
    window_from: date
    window_to: date


async def stored(conn: AsyncConnection, line_ref: int, code: int) -> tuple[Run | None, list[Cell]]:
    key = {"line": line_ref, "code": code}
    row = (
        await conn.execute(
            text("""SELECT computed_at, window_from, window_to FROM stop_stats_runs
                    WHERE line_ref = :line AND stop_id = :code"""),
            key,
        )
    ).first()
    if row is None:
        return None, []
    rows = await conn.execute(
        text("""SELECT day_type, hour, on_time_pct, median_delay_s, p90_delay_s, n_buses
                FROM stop_stats WHERE line_ref = :line AND stop_id = :code"""),
        key,
    )
    cells = sorted((Cell(*r) for r in rows), key=lambda c: (DAY_TYPES.index(c.day_type), c.hour))
    return Run(*row), cells


async def _store(
    engine: AsyncEngine, line_ref: int, code: int, run: Run, cells: list[Cell]
) -> None:
    """Replace the pair's figures and run row in one transaction."""
    key = {"line": line_ref, "code": code}
    async with engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM stop_stats WHERE line_ref = :line AND stop_id = :code"), key
        )
        if cells:
            await conn.execute(
                text("""INSERT INTO stop_stats (line_ref, stop_id, hour, day_type,
                            on_time_pct, median_delay_s, p90_delay_s, n_buses, computed_at)
                        VALUES (:line, :code, :hour, :day_type, :on_time_pct,
                            :median_delay_s, :p90_delay_s, :n_buses, :computed_at)"""),
                [{**key, **asdict(c), "computed_at": run.computed_at} for c in cells],
            )
        await conn.execute(
            text("""INSERT INTO stop_stats_runs
                        (line_ref, stop_id, computed_at, window_from, window_to)
                    VALUES (:line, :code, :computed_at, :window_from, :window_to)
                    ON CONFLICT (line_ref, stop_id) DO UPDATE SET
                        computed_at = excluded.computed_at,
                        window_from = excluded.window_from,
                        window_to = excluded.window_to"""),
            {**key, **asdict(run)},
        )


async def _line_trips(conn: AsyncConnection, line_ref: int) -> list[list[TripCall]]:
    rows = await conn.execute(
        text("""SELECT t.id, p.code, st.departure_s, st.pickup_type
                FROM gtfs.trips t
                JOIN gtfs.stop_times st ON st.trip_id = t.id
                JOIN gtfs.stops p ON p.id = st.stop_id
                WHERE t.line_ref = :line ORDER BY t.id, st.seq"""),
        {"line": line_ref},
    )
    trips: dict[str, list[TripCall]] = defaultdict(list)
    for trip_id, code, departure_s, pickup_type in rows:
        trips[trip_id].append(TripCall(code, departure_s, pickup_type))
    return list(trips.values())


# --- background jobs ---------------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    status: Literal["ready", "calculating", "unavailable"]
    run: Run | None
    cells: list[Cell]


class ReliabilityService:
    """Serves stored figures and computes missing or old ones in the background: a
    request never waits for Stride (about a minute per line and stop). One job per
    pair, a few at a time. Jobs live in this process and are lost on restart."""

    def __init__(
        self,
        engine: AsyncEngine,
        stride: StrideClient,
        settings: Settings,
        now: Callable[[], datetime] = lambda: datetime.now(TZ),
    ) -> None:
        self._engine = engine
        self._stride = stride
        self._settings = settings
        self._now = now
        self._gate = asyncio.Semaphore(settings.reliability_max_jobs)
        self._jobs: dict[tuple[int, int], asyncio.Task] = {}
        self._failed: dict[tuple[int, int], datetime] = {}

    async def get(self, line_ref: int, code: int) -> Report:
        async with self._engine.connect() as conn:
            run, cells = await stored(conn, line_ref, code)
        if run:
            if self._now() - run.computed_at >= timedelta(hours=self._settings.stats_max_age_hours):
                self._start((line_ref, code))  # serve the old figures meanwhile
            return Report("ready", run, cells)
        if self._start((line_ref, code)):
            return Report("calculating", None, [])
        return Report("unavailable", None, [])

    def _start(self, key: tuple[int, int]) -> bool:
        """True if a job for the pair is running now; False if it failed too recently."""
        if key in self._jobs:
            return True
        failed = self._failed.get(key)
        retry = timedelta(minutes=self._settings.reliability_retry_minutes)
        if failed and self._now() - failed < retry:
            return False
        if len(self._jobs) >= self._settings.reliability_max_pending:
            return False  # busy: say so rather than queue for an hour
        self._jobs[key] = asyncio.create_task(self._job(key))
        return True

    async def _job(self, key: tuple[int, int]) -> None:
        try:
            async with self._gate, asyncio.timeout(self._settings.reliability_job_timeout_s):
                await self._compute(*key)
            self._failed.pop(key, None)
        except Exception as exc:
            self._failed[key] = self._now()
            log.warning("Reliability for line %s stop %s failed: %r", *key, exc)
        finally:
            self._jobs.pop(key, None)

    async def _compute(self, line_ref: int, code: int) -> None:
        s = self._settings
        async with self._engine.connect() as conn:  # not held while Stride is asked
            old_run, old_cells = await stored(conn, line_ref, code)
            if old_run and self._now() - old_run.computed_at < timedelta(
                hours=s.stats_max_age_hours
            ):
                return  # computed since the request that asked for this looked
            measure, offsets = measure_plan(await _line_trips(conn, line_ref), code)
        today = self._now().astimezone(TZ).date()
        first = today - timedelta(days=s.reliability_window_days)
        passages = await self._stride.stop_history(
            line_ref, measure, midnight(first), midnight(today)
        )
        observed = observations(
            passages,
            offsets,
            max_ride_hours=s.live_ride_max_hours,
            max_distance_m=s.gps_max_distance_m,
            max_delay_minutes=s.live_max_delay_minutes,
        )
        before = sum(c.n_buses for c in old_cells if c.hour == WHOLE_DAY)
        if len(observed) < before * s.reliability_keep_share:
            # Stride answered, but with far less than last time: its data is lagging.
            raise StrideUnavailable(f"only {len(observed)} buses, {before} before")
        cells = aggregate(observed, on_time_window_minutes=s.on_time_window_minutes)
        run = Run(self._now(), first, today - timedelta(days=1))
        await _store(self._engine, line_ref, code, run, cells)

    async def drain(self) -> None:
        """Wait for the running jobs."""
        while self._jobs:
            await asyncio.gather(*self._jobs.values())

    async def aclose(self) -> None:
        jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
