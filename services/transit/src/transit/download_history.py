"""Download the ride history: `python -m transit.download_history [--day YYYY-MM-DD]
[--dir PATH] [--max-hours N]`. Run nightly by .github/workflows/history.yml.

When every bus in Israel was at each of its stops, one file per day, for the days of the
window that are missing, newest first (docs/superpowers/specs/2026-12-22-ride-history-design.md).
Each block of a day is saved as it comes, so a run that was cut off goes on where it stopped.
Exit 0: nothing missing, or out of time (the next run goes on). Exit 1: something failed.
"""

import argparse
import asyncio
import gzip
import hashlib
import io
import logging
import sys
import tempfile
import time
import zlib
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path

import boto3
import numpy as np

from transit.gtfs_feed import DownloadError, Feed, FeedError, download
from transit.history import (
    POSITION,
    Rules,
    Timetable,
    clean,
    day_bounds,
    day_table,
    local_day,
    wanted_days,
)
from transit.history_store import DAYS, PARTS, DirStore, Manifest, S3Store, Store
from transit.settings import Settings, get_settings
from transit.stride import StrideClient, StrideTooWide, StrideUnavailable
from transit.trip_candidates import TZ

log = logging.getLogger(__name__)

RETRY_AFTER_S = (5, 30)  # Stride's odd HTTP 500s pass within seconds
FIRST_SLICE = timedelta(minutes=1)  # what one request asks for, until we know how full it is
MIN_SLICE = timedelta(seconds=15)  # still too wide at this length: a failure


class StrideDown(Exception):
    pass


class OutOfTime(Exception):
    def __init__(self, *, failed: bool) -> None:
        super().__init__()
        self.failed = failed  # something had failed before the time ran out


class HistoryDownload:
    def __init__(
        self,
        stride: StrideClient,
        store: Store,
        settings: Settings,
        *,
        load_timetable: Callable[[], Timetable],
        now: Callable[[], datetime] = lambda: datetime.now(TZ),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._stride = stride
        self._store = store
        self._settings = settings
        self._load_timetable = load_timetable
        self._now = now
        self._clock = clock
        self._sleep = sleep
        self._deadline = clock() + settings.history_max_hours * 3600
        self._failures = 0  # in a row

    async def run(self, only: date | None = None) -> int:
        """The exit code."""
        if only and (end := self._hours(only)[1]) > self._now():
            log.error(
                "%s isn't over: its last buses are in at %s", only, f"{end.astimezone(TZ):%F %H:%M}"
            )
            return 1
        days = [only] if only else self._missing()
        if not days:
            log.info("Nothing missing")
            return 0
        timetable = self._load_timetable()
        incomplete = False
        try:
            for day in days:
                incomplete |= not await self._day(day, timetable)
        except OutOfTime as exc:
            incomplete |= exc.failed
            log.info("Out of time: the next run goes on from here")
        except StrideDown as exc:
            log.error("Stride is down, giving up: %s", exc)
            return 1
        else:
            log.info("Went through every missing day")
        return 1 if incomplete else 0

    # --- which days ----------------------------------------------------------------------

    def _manifest(self, day: date) -> Manifest | None:
        data = self._store.get(f"{DAYS}{day}.json")
        return Manifest.read(data) if data else None

    def _missing(self) -> list[date]:
        s, now = self._settings, self._now()
        days = wanted_days(
            now, window_days=s.reliability_window_days, ready_hour=s.history_ready_hour
        )
        have = set(self._store.keys(DAYS))
        today = local_day(now)

        def wanted(day: date) -> bool:
            if f"{DAYS}{day}.json" not in have:
                return True
            if (today - day).days > s.history_thin_days:
                return False
            manifest = self._manifest(day)  # recent: Stride may have more of it by now
            tried = local_day(datetime.fromisoformat(manifest.downloaded_at))
            return manifest.seen_share < s.history_thin_share and tried < today

        return [day for day in days if wanted(day)]

    def _hours(self, day: date) -> tuple[datetime, datetime]:
        """When the day's buses are on the road, with the last ones' way after midnight."""
        since, until = day_bounds(day)
        s = self._settings
        return (
            since - timedelta(minutes=s.history_early_minutes),
            until + timedelta(hours=s.history_tail_hours),
        )

    # --- one day --------------------------------------------------------------------------

    async def _day(self, day: date, timetable: Timetable) -> bool:
        """False when something failed."""
        s, started = self._settings, self._clock()
        old = self._manifest(day)
        revision = old.revision + 1 if old else 1
        folder = f"{PARTS}{day}/r{revision}/"
        begin, end = self._hours(day)
        length = timedelta(minutes=s.history_block_minutes)
        blocks: dict[str, tuple[datetime, datetime]] = {}  # by its part's key
        while begin < end:
            stop = min(begin + length, end)
            blocks[f"{folder}{begin:%Y%m%dT%H%M%S}-{stop:%Y%m%dT%H%M%S}.npy.gz"] = begin, stop
            begin = stop
        for key in self._store.keys(f"{PARTS}{day}/"):
            if key not in blocks:  # left by the run that published the day, or cut otherwise
                self._store.delete(key)
        done = self._parts(folder).keys()
        left = iter([(key, *times) for key, times in blocks.items() if key not in done])
        failed, out_of_time = 0, False

        async def worker() -> None:
            nonlocal failed, out_of_time
            step = FIRST_SLICE
            for key, begin, stop in left:  # shared: each worker takes the next one
                if self._clock() >= self._deadline:
                    out_of_time = True
                    return  # the other workers' blocks are still saved
                try:
                    step = await self._block(day, key, begin, stop, step)
                except StrideUnavailable as exc:
                    failed += 1
                    log.warning("%s: %s-%s UTC failed: %s", day, f"{begin:%H:%M}",
                                f"{stop:%H:%M}", exc)  # fmt: skip

        down = None
        try:
            async with asyncio.TaskGroup() as tasks:
                for _ in range(s.history_parallel):
                    tasks.create_task(worker())
        except* StrideDown as errors:
            down = errors.exceptions[0]
        if down:
            raise down
        if out_of_time:
            raise OutOfTime(failed=failed > 0)
        if failed:
            return False
        self._publish(day, revision, folder, timetable)
        log.info("%s: done in %.0f minutes", day, (self._clock() - started) / 60)
        return True

    async def _block(
        self, day: date, key: str, begin: datetime, stop: datetime, step: timedelta
    ) -> timedelta:
        """Save the positions of [begin, stop]. Returns the slice length that fits now."""
        s = self._settings
        early = timedelta(minutes=s.history_early_minutes)
        longest = timedelta(hours=s.live_ride_max_hours)
        since, until = day_bounds(day)
        rows: list[np.ndarray] = []
        while begin < stop:
            end = min(begin + step, stop)
            starting = max(since, begin - longest), min(until, end + early)
            try:
                found = await self._ask(begin, end, starting, last=step <= MIN_SLICE)
            except StrideTooWide:
                if step <= MIN_SLICE:
                    raise
                step = max(step / 2, MIN_SLICE)
                continue
            rows.append(clean(found, day, early=early, longest=longest))
            # The next slice should bring about as many rows as we aim for.
            fits = (end - begin) * (s.history_answer_rows / max(len(found), 1))
            longer = min(step * 2, timedelta(minutes=s.history_slice_max_minutes))
            step = max(min(fits, longer), MIN_SLICE)
            begin = end
        positions = np.concatenate(rows)
        data = io.BytesIO()
        np.save(data, positions)
        self._store.put(key, gzip.compress(data.getvalue(), compresslevel=3, mtime=0))
        log.info("%s: %d positions until %s UTC", day, len(positions), f"{stop:%H:%M}")
        return step

    async def _ask(
        self, begin: datetime, end: datetime, starting: tuple[datetime, datetime], *, last: bool
    ) -> list[tuple]:
        """A failure is tried again after a pause; a request that was too wide isn't, because
        it would fail again (`last`: nor can it be made shorter). After too many failures in
        a row nothing more is asked."""
        for pause in (*RETRY_AFTER_S, None):
            if self._failures >= self._settings.history_max_failures:
                raise StrideDown("too many failures in a row")
            try:
                found = await self._stride.positions_between(begin, end, starting=starting)
            except StrideUnavailable as exc:
                too_wide = isinstance(exc, StrideTooWide)
                if too_wide and not last:
                    raise
                if too_wide or pause is None:
                    self._failures += 1
                    if self._failures >= self._settings.history_max_failures:
                        raise StrideDown(str(exc)) from exc
                    raise
                await self._sleep(pause)
            else:
                self._failures = 0
                return found
        raise AssertionError("unreachable")  # pragma: no cover

    def _parts(self, folder: str) -> dict[str, np.ndarray]:
        """The folder's readable parts by key; a broken one is dropped and downloaded again."""
        found = {}
        for key in self._store.keys(folder):
            try:
                found[key] = np.load(io.BytesIO(gzip.decompress(self._store.get(key))))
            except OSError, EOFError, ValueError, zlib.error:
                log.warning("%s is broken: downloading it again", key)
                self._store.delete(key)
        return found

    def _publish(self, day: date, revision: int, folder: str, timetable: Timetable) -> None:
        s = self._settings
        parts = self._parts(folder)
        keys = list(parts)
        positions = np.concatenate([parts.pop(key) for key in keys], dtype=POSITION)
        rules = Rules(
            max_distance_m=s.gps_max_distance_m,
            max_gap_s=int(s.history_max_gap_minutes * 60),
            start_slack_s=int(s.history_start_slack_minutes * 60),
        )
        found = day_table(day, positions, timetable, rules)
        data = gzip.compress(found.csv.encode(), mtime=0)
        manifest = Manifest(
            day=str(day),
            revision=revision,
            n_rows=found.n_rows,
            trips=found.trips,
            seen=found.seen,
            sha256=hashlib.sha256(data).hexdigest(),
            downloaded_at=self._now().astimezone(TZ).isoformat(timespec="seconds"),
        )
        self._store.put(manifest.key, data)
        self._store.put(f"{DAYS}{day}.json", manifest.write())  # last: now the day exists
        old = {k for k in self._store.keys(f"{DAYS}{day}.r") if k != manifest.key}
        for key in [*keys, *old]:
            self._store.delete(key)
        log.info(
            "%s: %d positions, %d rows, %d trips, %.0f%% seen, %.1f MB",
            day, len(positions), found.n_rows, found.trips, 100 * manifest.seen_share,
            len(data) / 1e6,
        )  # fmt: skip


def load_timetable(settings: Settings) -> Timetable:
    with tempfile.TemporaryDirectory(prefix="punto-gtfs-") as tmp:
        path = Path(tmp) / "gtfs.zip"
        download(settings.gtfs_url, path, if_modified_since=None, timeout_s=settings.gtfs_timeout_s)
        return Timetable(Feed(path))


async def _download(settings: Settings, store: Store, only: date | None) -> int:
    stride = StrideClient.from_settings(settings)
    try:
        job = HistoryDownload(
            stride, store, settings, load_timetable=lambda: load_timetable(settings)
        )
        return await job.run(only)
    except (DownloadError, FeedError) as exc:
        log.error("No timetable to match the buses with: %s", exc)
        return 1
    finally:
        await stride.aclose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m transit.download_history", description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, help="only this day, even if it exists")
    parser.add_argument("--dir", type=Path, help="save to this folder instead of S3")
    parser.add_argument("--max-hours", type=float, help="stop cleanly after this long")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every request
    settings = get_settings()
    if args.max_hours is not None:
        settings = settings.model_copy(update={"history_max_hours": args.max_hours})
    if args.dir:
        store: Store = DirStore(args.dir)
    elif settings.history_bucket:
        s3 = boto3.client("s3", region_name=settings.history_region)
        store = S3Store(settings.history_bucket, s3)
    else:
        print("Set HISTORY_BUCKET, or pass --dir", file=sys.stderr)
        return 1
    return asyncio.run(_download(settings, store, args.day))


if __name__ == "__main__":
    sys.exit(main())
