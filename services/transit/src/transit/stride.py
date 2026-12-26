"""The Open Bus Stride API: the only code that knows its URLs and fields (CLAUDE.md,
skill .claude/skills/stride-api).

`stop_history` fetches past rides at one stop (for reliability) in the skill's three
calls; it is slow (about a minute) and meant for background jobs.

Live bus positions come from a background job (`start_polling`): once a minute it fetches
every bus's newest position into memory, so nobody waits for Stride. Until its first poll
lands, and when it has failed for `stale_max_seconds`, a line is asked for by itself.

Asking for one line takes Stride 0.2-12 s (slow the first time, then fast), so those
results are cached stale-while-revalidate: fresh for `cache_seconds`; up to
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
# Looking back (at start, or after an outage): buses report about once a minute, so one
# minute in every four finds nearly every bus without fetching the whole half hour.
_SAMPLE = timedelta(minutes=1)
_SAMPLE_EVERY = timedelta(minutes=4)
# Later polls start a little before the newest point we have: some arrive out of order.
_OVERLAP = timedelta(seconds=90)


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


class StrideTooWide(StrideUnavailable):
    """One request asked for too much: Stride gave up on it, or cut its answer short."""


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
        poll_max_pages: int = 4,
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
        self._poll_max_pages = poll_max_pages
        self._poll_task: asyncio.Task | None = None
        self._polled_at: float | None = None  # the last good poll
        self._newest: datetime | None = None  # the newest point the job has seen
        self._buses: dict[int, tuple[int, LivePosition]] = {}  # ride -> (line_ref, position)
        self._by_line: dict[int, list[LivePosition]] = {}
        self._stop_ids: dict[int, int] = {}  # sign code -> SIRI stop id (stable)

    @classmethod
    def from_settings(cls, settings: Settings, **clocks) -> StrideClient:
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
            poll_max_pages=settings.live_poll_max_pages,
            **clocks,
        )

    async def drain(self) -> None:
        """Wait for background requests to finish."""
        while self._refreshing or self._waiting:
            await asyncio.gather(*self._refreshing.values(), *self._waiting, return_exceptions=True)

    async def aclose(self) -> None:
        if self._poll_task:
            self._poll_task.cancel()
            await asyncio.gather(self._poll_task, return_exceptions=True)
            self._poll_task = None
        await self.drain()
        await self._http.aclose()

    async def live_positions(self, line_ref: int) -> list[LivePosition]:
        """The newest position of each of the line's rides, or StrideUnavailable."""
        if self._polled_recently():
            return self._by_line.get(line_ref, [])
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

    # --- every bus, in the background -----------------------------------------------

    def start_polling(self, every_s: float) -> None:
        """Keep every bus's position in memory until `aclose`."""

        async def keep() -> None:
            while True:
                try:
                    await self.poll()
                except StrideUnavailable as exc:
                    log.warning("live poll failed: %s", exc)
                except Exception:  # our bug: logged, and the next poll may still work
                    log.exception("live poll failed")
                await asyncio.sleep(every_s)

        self._poll_task = asyncio.create_task(keep())

    def _polled_recently(self) -> bool:
        return self._polled_at is not None and self._clock() - self._polled_at < self._stale_max

    async def poll(self) -> None:
        """Fetch the positions reported since the last poll. All or nothing: a failed
        request leaves what we had."""
        now = self._now()
        oldest = now - self._lookback
        if self._polled_recently():
            since = self._newest - _OVERLAP if self._newest else oldest
            windows = [(max(since, oldest), now)]
        else:  # the last minutes in full, samples of the rest
            samples = int(self._lookback / _SAMPLE_EVERY)
            ends = [now - k * _SAMPLE_EVERY for k in range(1, samples + 1)]
            windows = [(now - _SAMPLE_EVERY, now), *((end - _SAMPLE, end) for end in ends)]
        found: dict[int, tuple[int, LivePosition]] = {}
        for since, until in windows:
            _keep_newest(found, await self._window(since, until, now))
        _keep_newest(self._buses, found)
        self._buses = {r: bus for r, bus in self._buses.items() if bus[1].recorded_at >= oldest}
        by_line: dict[int, list[LivePosition]] = {}
        for line_ref, position in self._buses.values():
            by_line.setdefault(line_ref, []).append(position)
        self._by_line = by_line  # swapped whole: a reader never sees half of it
        self._newest = max((p.recorded_at for _, p in self._buses.values()), default=None)
        self._polled_at = self._clock()

    async def _window(
        self, since: datetime, until: datetime, now: datetime
    ) -> dict[int, tuple[int, LivePosition]]:
        found: dict[int, tuple[int, LivePosition]] = {}
        for page in range(self._poll_max_pages):
            params = {**self._positions_query(since, until, now), "offset": page * PAGE_LIMIT}
            rows = await self._list("/siri_vehicle_locations/list", params)
            # Up to 15,000 rows: read in a thread, so requests aren't held up.
            _keep_newest(found, await asyncio.to_thread(_buses, rows, now))
            if len(rows) < PAGE_LIMIT:
                return found
        log.warning("more live positions than %d pages hold", self._poll_max_pages)
        return found  # newest first, so only older points are missing

    def _positions_query(self, since: datetime, until: datetime, now: datetime) -> dict:
        return {
            "recorded_at_time_from": since.isoformat(timespec="seconds"),
            "recorded_at_time_to": until.isoformat(timespec="seconds"),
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

    async def _fetch(self, line_ref: int) -> list[LivePosition]:
        now = self._now()
        params = {
            "siri_routes__line_ref": line_ref,
            **self._positions_query(now - self._lookback, now, now),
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
        if response.status_code == 500 and "timeout" in response.text:
            raise StrideTooWide(f"{path}: statement timeout")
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
            rows = await self._list(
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
            ids += [row["id"] for row in rows]
            if len(rows) < PAGE_LIMIT:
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

    # --- the whole country's history (the nightly download) --------------------------

    async def positions_between(
        self, since: datetime, until: datetime, *, starting: tuple[datetime, datetime]
    ) -> list[tuple]:
        """(ride id, line_ref, scheduled start, recorded at, lat, lon) of every position in
        [since, until] of the rides scheduled in `starting`, times in Unix seconds. In rush
        hour ask for a minute at a time: more than one answer holds is StrideTooWide."""
        first, last = starting
        rows = await self._list(
            "/siri_vehicle_locations/list",
            {
                "recorded_at_time_from": since.isoformat(),
                "recorded_at_time_to": until.isoformat(),
                "siri_rides__scheduled_start_time_from": first.isoformat(),
                "siri_rides__scheduled_start_time_to": last.isoformat(),
                "limit": PAGE_LIMIT,
            },
        )
        if len(rows) >= PAGE_LIMIT:
            raise StrideTooWide("siri_vehicle_locations: more rows than one answer holds")
        return [p for p in map(_past_position, rows) if p is not None]


def _optional(parse: Callable, value):
    try:
        return None if value is None else parse(value)
    except TypeError, ValueError:
        return None


def _past_position(row: dict) -> tuple | None:
    try:
        return (
            int(row["siri_ride__id"]),
            int(row["siri_route__line_ref"]),
            int(_aware(row["siri_ride__scheduled_start_time"]).timestamp()),
            int(_aware(row["recorded_at_time"]).timestamp()),
            float(row["lat"]),
            float(row["lon"]),
        )
    except KeyError, TypeError, ValueError:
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
        position = _position(row, now)
        if position is None:
            continue
        old = newest.get(position.ride_id)
        if old is None or position.recorded_at > old.recorded_at:
            newest[position.ride_id] = position
    return list(newest.values())


def _position(row: dict, now: datetime) -> LivePosition | None:
    try:
        position = LivePosition(
            ride_id=int(row["siri_ride__id"]),
            scheduled_start=_aware(row["siri_ride__scheduled_start_time"]),
            recorded_at=_aware(row["recorded_at_time"]),
            lat=float(row["lat"]),
            lon=float(row["lon"]),
        )
    except KeyError, TypeError, ValueError:
        return None
    return position if position.recorded_at <= now else None


def _buses(rows: list, now: datetime) -> dict[int, tuple[int, LivePosition]]:
    """ride -> (line_ref, its newest usable position)."""
    found: dict[int, tuple[int, LivePosition]] = {}
    for row in rows:
        line_ref = _optional(int, row.get("siri_route__line_ref"))
        position = _position(row, now)
        if line_ref is not None and position is not None:
            _keep_newest(found, {position.ride_id: (line_ref, position)})
    return found


def _keep_newest(
    into: dict[int, tuple[int, LivePosition]], new: dict[int, tuple[int, LivePosition]]
) -> None:
    for ride, bus in new.items():
        if ride not in into or bus[1].recorded_at > into[ride][1].recorded_at:
            into[ride] = bus


def _aware(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timestamp without an offset")
    return parsed
