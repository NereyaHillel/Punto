"""The timetable in memory, kept current (transfers design §2).

One immutable `Snapshot` (network, all trips, which trips run on each date from
yesterday to today + plan_horizon_days) is swapped in as a whole: a search that holds
the old one finishes on it. A background task rebuilds when `gtfs.feed.loaded_at`
changes and moves the dates on after midnight; it also compiles the search once, so no
rider waits for that.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.journeys.raptor import Access, search
from transit.journeys.timetable import AllTrips, Network, build_network, build_trips
from transit.settings import Settings
from transit.trip_candidates import TZ

log = logging.getLogger(__name__)


@dataclass(frozen=True, eq=False)
class Snapshot:
    network: Network
    trips: AllTrips
    runs: dict[date, np.ndarray]  # service date -> bool per trip
    loaded_at: datetime | None  # gtfs.feed.loaded_at it was built from
    today: date
    footpaths_at: datetime | None = None  # walking.footpaths_run.computed_at it was built with


def _dates(today: date, horizon_days: int) -> list[date]:
    return [today + timedelta(days=k) for k in range(-1, horizon_days + 1)]


def _warm_up(snapshot: Snapshot) -> None:
    """Compile the search (or load it from numba's cache) before a rider needs it."""
    if snapshot.network.stops and snapshot.runs:
        days = [(d, 0) for d in list(snapshot.runs)[:1]]
        search(
            snapshot.network,
            snapshot.trips,
            days,
            access=[Access(0, 0)],
            egress=[Access(0, 0)],
            t0_s=0,
            t1_s=60,
            time_type="depart_at",
            max_buses=1,
            min_slack_s=0,
            max_runs=1,
        )


class JourneyStore:
    def __init__(self, engine: AsyncEngine, settings: Settings) -> None:
        self._engine = engine
        self._settings = settings
        self._snapshot: Snapshot | None = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    def snapshot(self) -> Snapshot | None:
        return self._snapshot

    async def _stamp(self) -> tuple[datetime | None, datetime | None]:
        """The feed's loaded_at and the last footpaths run's computed_at: a change in either
        means a rebuild (a new timetable, or real walks computed for it)."""
        async with self._engine.connect() as conn:
            loaded_at = (
                await conn.execute(text("SELECT loaded_at FROM gtfs.feed LIMIT 1"))
            ).scalar()
            footpaths_at = (
                await conn.execute(text("SELECT computed_at FROM walking.footpaths_run LIMIT 1"))
            ).scalar()
        return loaded_at, footpaths_at

    async def build_now(self, today: date) -> None:
        """Read the timetable and swap it in (first start, a new feed, tests)."""
        async with self._lock:
            loaded_at, footpaths_at = await self._stamp()
            network = await build_network(self._engine, self._settings)
            trips = await build_trips(
                self._engine, network, timeout_s=self._settings.journey_build_timeout_s
            )
            runs = {d: trips.runs(d) for d in _dates(today, self._settings.plan_horizon_days)}
            snapshot = Snapshot(network, trips, runs, loaded_at, today, footpaths_at)
            await asyncio.to_thread(_warm_up, snapshot)
            self._snapshot = snapshot
            log.info(
                "journey timetable ready: %d stops, %d patterns, %.0f MB",
                len(network.stops),
                len(trips.patterns),
                trips.nbytes() / 1e6,
            )

    def roll(self, today: date) -> None:
        """A new day: the same trips, the dates moved on (cheap: masks only)."""
        old = self._snapshot
        if old is None or old.today == today:
            return
        dates = _dates(today, self._settings.plan_horizon_days)
        runs = {d: old.runs.get(d) if d in old.runs else old.trips.runs(d) for d in dates}
        self._snapshot = replace(old, runs=runs, today=today)

    async def refresh(self, today: date) -> None:
        """Rebuild when the feed changed (or nothing is built yet), else move the dates on."""
        current = self._snapshot
        loaded_at, footpaths_at = await self._stamp()
        if current is None or (loaded_at, footpaths_at) != (
            current.loaded_at,
            current.footpaths_at,
        ):
            if loaded_at is None:
                return  # no timetable loaded yet: nothing to build
            await self.build_now(today)
        self.roll(today)

    async def start(self, today: Callable[[], date] | None = None) -> None:
        """Keep the snapshot current in the background."""
        today = today or (lambda: datetime.now(TZ).date())

        async def keep() -> None:
            while True:
                try:
                    await self.refresh(today())
                except Exception as exc:  # logged and retried (cancelling is not an Exception)
                    log.warning("journey timetable refresh failed: %s", type(exc).__name__)
                await asyncio.sleep(self._settings.journey_reload_check_minutes * 60)

        self._task = asyncio.create_task(keep())

    async def aclose(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
