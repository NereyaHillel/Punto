"""The Open Bus Stride API: the only code that knows its URLs and fields (CLAUDE.md,
skill .claude/skills/stride-api).

`stop_history` fetches past rides at one stop (for reliability) in the skill's three
calls; it is slow (about a minute) and meant for background jobs.

Live bus positions for one line. Stride takes 3-10 s per line and its data is ~12 min
old, so results are cached stale-while-revalidate: fresh for `cache_seconds`; up to
`stale_max_seconds` the last good positions are returned at once while one background
refresh runs; beyond that the caller waits. A failure is remembered for
`cache_seconds`, so an outage is not hit again by every request. Positions carry
their own `recorded_at`, so serving old ones never makes them look newer.
"""

import asyncio
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from transit.settings import Settings

log = logging.getLogger(__name__)

PAGE_LIMIT = 15000  # Stride's maximum; one line over the lookback is far below it
_RETRY_STATUSES = {502, 503, 504}


@dataclass(frozen=True)
class LivePosition:
    ride_id: int
    scheduled_start: datetime  # aware (UTC)
    recorded_at: datetime  # aware (UTC)
    lat: float
    lon: float


@dataclass(frozen=True)
class Passage:
    """One past ride at one stop: when it was planned and when the bus was there."""

    ride_id: int
    order: int  # the stop's place on the ride
    scheduled_start: datetime  # aware
    planned_arrival: datetime | None
    observed_at: datetime | None  # the GPS point nearest the stop
    distance_m: float | None  # how far that point was


class StrideUnavailable(Exception):
    pass


@dataclass
class _Entry:
    positions: list[LivePosition] | None = None
    fetched_at: float = 0.0
    failed_at: float | None = None


class StrideClient:
    def __init__(
        self,
        *,
        base_url: str,
        user_agent: str,
        timeout_s: float,
        cache_seconds: float,
        stale_max_seconds: float,
        lookback_minutes: float,
        ride_max_hours: float = 8,
        history_timeout_s: float = 75,
        batch_size: int = 300,
        parallel: int = 4,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url, headers={"User-Agent": user_agent}, timeout=timeout_s
        )
        self._budget = timeout_s
        self._fresh = cache_seconds
        self._stale_max = stale_max_seconds
        self._lookback = timedelta(minutes=lookback_minutes)
        self._ride_max = timedelta(hours=ride_max_hours)
        self._clock = clock
        self._now = now
        self._entries: dict[int, _Entry] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._refreshing: dict[int, asyncio.Task] = {}
        self._waiting: set[asyncio.Task] = set()  # asked for, caller no longer waiting
        self._history_timeout = history_timeout_s
        self._batch_size = batch_size
        self._parallel = parallel
        self._stop_ids: dict[int, int] = {}  # sign code -> SIRI stop id (stable)

    @classmethod
    def from_settings(cls, settings: Settings) -> StrideClient:
        return cls(
            base_url=settings.stride_url,
            user_agent=settings.stride_user_agent,
            timeout_s=settings.stride_live_timeout_s,
            cache_seconds=settings.live_cache_seconds,
            stale_max_seconds=settings.live_stale_max_seconds,
            lookback_minutes=settings.live_lookback_minutes,
            ride_max_hours=settings.live_ride_max_hours,
            history_timeout_s=settings.reliability_stride_timeout_s,
            batch_size=settings.reliability_batch_size,
            parallel=settings.reliability_parallel,
        )

    async def drain(self) -> None:
        """Wait for background requests to finish."""
        while self._refreshing or self._waiting:
            await asyncio.gather(*self._refreshing.values(), *self._waiting, return_exceptions=True)

    async def aclose(self) -> None:
        await self.drain()
        await self._http.aclose()

    async def live_positions(self, line_ref: int) -> list[LivePosition]:
        """The newest position of each of the line's rides, or StrideUnavailable."""
        entry = self._entries.setdefault(line_ref, _Entry())
        age = self._clock() - entry.fetched_at
        if entry.positions is not None:
            if age < self._fresh:
                return entry.positions
            if age < self._stale_max:
                self._start_refresh(line_ref, entry)
                return entry.positions
        if entry.failed_at is not None:
            # It failed last time: answer now and retry behind the rider's back.
            self._start_refresh(line_ref, entry)
            raise StrideUnavailable("failing")
        async with self._locks.setdefault(line_ref, asyncio.Lock()):
            if running := self._refreshing.get(line_ref):
                await asyncio.shield(running)  # don't ask twice
            if entry.positions is not None and self._clock() - entry.fetched_at < self._fresh:
                return entry.positions  # another request fetched while we waited
            if self._failed_recently(entry):
                raise StrideUnavailable("failed recently")
            return await self._fetch_into(line_ref, entry)

    async def live_positions_within(
        self, line_refs: Iterable[int], seconds: float
    ) -> dict[int, list[LivePosition]]:
        """Positions for the lines that answer within `seconds` in total; the others are
        left out, never an error. A request still running carries on and fills the cache,
        so the next caller has it."""
        tasks = {line: asyncio.create_task(self.live_positions(line)) for line in set(line_refs)}
        if not tasks:
            return {}
        for task in tasks.values():
            self._waiting.add(task)
            task.add_done_callback(self._finished)
        done, _ = await asyncio.wait(tasks.values(), timeout=seconds)
        return {
            line: task.result()
            for line, task in tasks.items()
            if task in done and task.exception() is None
        }

    def _finished(self, task: asyncio.Task) -> None:
        self._waiting.discard(task)
        error = None if task.cancelled() else task.exception()
        if error and not isinstance(error, StrideUnavailable):  # those are logged already
            log.error("Stride request failed: %s", type(error).__name__)

    def _failed_recently(self, entry: _Entry) -> bool:
        return entry.failed_at is not None and self._clock() - entry.failed_at < self._fresh

    def _start_refresh(self, line_ref: int, entry: _Entry) -> None:
        if line_ref in self._refreshing or self._failed_recently(entry):
            return

        async def refresh() -> None:
            try:
                await self._fetch_into(line_ref, entry)
            except StrideUnavailable:
                pass  # keep the last good positions
            except Exception:
                log.exception("Stride refresh failed for line %s", line_ref)
            finally:
                self._refreshing.pop(line_ref, None)

        self._refreshing[line_ref] = asyncio.create_task(refresh())

    async def _fetch_into(self, line_ref: int, entry: _Entry) -> list[LivePosition]:
        try:
            positions = await self._fetch(line_ref)
        except StrideUnavailable as exc:
            entry.failed_at = self._clock()
            log.warning("Stride unavailable for line %s: %s", line_ref, exc)
            raise
        entry.positions, entry.fetched_at, entry.failed_at = positions, self._clock(), None
        return positions

    async def _fetch(self, line_ref: int) -> list[LivePosition]:
        now = self._now()
        params = {
            "siri_routes__line_ref": line_ref,
            "recorded_at_time_from": (now - self._lookback).isoformat(timespec="seconds"),
            "recorded_at_time_to": now.isoformat(timespec="seconds"),
            # Rides running now started at most ride_max ago (or are about to). Without
            # this bound a line with no data scanned for 26 s instead of 0.3 s.
            "siri_rides__scheduled_start_time_from": (now - self._ride_max).isoformat(
                timespec="seconds"
            ),
            "siri_rides__scheduled_start_time_to": (now + self._lookback).isoformat(
                timespec="seconds"
            ),
            "order_by": "recorded_at_time desc",
            "limit": PAGE_LIMIT,
        }
        try:
            async with asyncio.timeout(self._budget):
                response = await self._get_with_retry("/siri_vehicle_locations/list", params)
        except TimeoutError:
            raise StrideUnavailable("time budget exceeded") from None
        except httpx.HTTPError as exc:
            raise StrideUnavailable(type(exc).__name__) from exc
        if response.status_code != 200:
            raise StrideUnavailable(f"HTTP {response.status_code}")
        return _parse(response, now)

    async def _get_with_retry(
        self, path: str, params: dict, timeout: float | None = None
    ) -> httpx.Response:
        """One retry for transient failures. A 500 (e.g. a statement timeout) is not
        retried: the same query would fail again after another minute."""

        async def get() -> httpx.Response:
            return await self._http.get(path, params=params, timeout=timeout or self._budget)

        try:
            response = await get()
        except httpx.TimeoutException, httpx.ConnectError:
            return await get()
        if response.status_code in _RETRY_STATUSES:
            return await get()
        return response

    # --- history (reliability) ---------------------------------------------------

    async def _list(self, path: str, params: dict) -> list:
        try:
            response = await self._get_with_retry(path, params, self._history_timeout)
        except httpx.HTTPError as exc:
            raise StrideUnavailable(f"{path}: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise StrideUnavailable(f"{path}: HTTP {response.status_code}")
        try:
            rows = response.json()
        except ValueError:
            rows = None
        if not isinstance(rows, list):
            raise StrideUnavailable(f"{path}: body is not a JSON list")
        return rows

    async def _stop_id(self, code: int) -> int | None:
        if code not in self._stop_ids:
            rows = await self._list("/siri_stops/list", {"codes": code, "limit": 1})
            if not rows:
                return None
            self._stop_ids[code] = rows[0]["id"]
        return self._stop_ids[code]

    async def _ride_ids(self, line_ref: int, since: datetime, until: datetime) -> list[int]:
        ids: list[int] = []
        while True:
            page = await self._list(
                "/siri_rides/list",
                {
                    "siri_route__line_refs": line_ref,
                    "scheduled_start_time_from": since.astimezone(UTC).isoformat(),
                    "scheduled_start_time_to": until.astimezone(UTC).isoformat(),
                    "order_by": "id asc",
                    "limit": PAGE_LIMIT,
                    "offset": len(ids),
                },
            )
            ids += [row["id"] for row in page]
            if len(page) < PAGE_LIMIT:
                return ids

    async def stop_history(
        self, line_ref: int, stop_code: int, since: datetime, until: datetime
    ) -> list[Passage]:
        """Every ride of the line scheduled in [since, until] as seen at the stop.
        All or nothing: a failed request fails the whole call (no partial figures)."""
        stop_id = await self._stop_id(stop_code)
        if stop_id is None:
            return []
        ids = await self._ride_ids(line_ref, since, until)
        gate = asyncio.Semaphore(self._parallel)

        async def batch(rides: list[int]) -> list:
            async with gate:
                return await self._list(
                    "/siri_ride_stops/list",
                    {
                        "siri_stop_ids": stop_id,
                        "siri_ride_ids": ",".join(map(str, rides)),
                        "limit": PAGE_LIMIT,
                    },
                )

        try:
            async with asyncio.TaskGroup() as group:  # one failure cancels the rest
                tasks = [
                    group.create_task(batch(ids[i : i + self._batch_size]))
                    for i in range(0, len(ids), self._batch_size)
                ]
        except* StrideUnavailable as errors:
            raise StrideUnavailable(str(errors.exceptions[0])) from None
        rows = [row for task in tasks for row in task.result()]
        return [p for p in map(_passage, rows) if p is not None]


def _optional(parse: Callable, value):
    try:
        return None if value is None else parse(value)
    except TypeError, ValueError:
        return None


def _passage(row: dict) -> Passage | None:
    try:
        ride_id, order = int(row["siri_ride_id"]), int(row["order"])
        start = _aware(row["siri_ride__scheduled_start_time"])
    except KeyError, TypeError, ValueError:
        return None
    return Passage(
        ride_id=ride_id,
        order=order,
        scheduled_start=start,
        planned_arrival=_optional(_aware, row.get("gtfs_ride_stop__arrival_time")),
        observed_at=_optional(_aware, row.get("nearest_siri_vehicle_location__recorded_at_time")),
        distance_m=_optional(
            float, row.get("nearest_siri_vehicle_location__distance_from_siri_ride_stop_meters")
        ),
    )


def _parse(response: httpx.Response, now: datetime) -> list[LivePosition]:
    """The newest point per ride; points that are incomplete or in the future are dropped."""
    try:
        rows = response.json()
    except ValueError:
        rows = None
    if not isinstance(rows, list):
        raise StrideUnavailable("body is not a JSON list")
    newest: dict[int, LivePosition] = {}
    for row in rows:
        try:
            position = LivePosition(
                ride_id=int(row["siri_ride__id"]),
                scheduled_start=_aware(row["siri_ride__scheduled_start_time"]),
                recorded_at=_aware(row["recorded_at_time"]),
                lat=float(row["lat"]),
                lon=float(row["lon"]),
            )
        except KeyError, TypeError, ValueError:
            continue
        if position.recorded_at > now:
            continue
        old = newest.get(position.ride_id)
        if old is None or position.recorded_at > old.recorded_at:
            newest[position.ride_id] = position
    return list(newest.values())


def _aware(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timestamp without an offset")
    return parsed
