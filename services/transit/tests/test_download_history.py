"""The nightly history download, with a fake Stride and a folder instead of S3."""

import csv
import gzip
import hashlib
import io
from datetime import UTC, date, datetime, timedelta

import pytest
from gtfs_helpers import make_feed

from transit import download_history
from transit.download_history import MIN_SLICE, HistoryDownload, load_timetable, main
from transit.gtfs_feed import DownloadError, Feed
from transit.history import Timetable, day_bounds
from transit.history_store import DAYS, PARTS, DirStore, Manifest, S3Store
from transit.settings import Settings
from transit.stride import StrideTooWide, StrideUnavailable
from transit.trip_candidates import TZ

pytestmark = pytest.mark.anyio
NOW = datetime(2026, 12, 22, 7, 0, tzinfo=TZ)
D21, D20, D19 = (date(2026, 12, d) for d in (21, 20, 19))  # Monday, Sunday, Saturday
EIGHT = datetime(2026, 12, 21, 8, 0, tzinfo=TZ)


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeStride:
    """Every day at 08:00 line 101 passes its three stops, and at 23:50 line 102 its two."""

    def __init__(self):
        self.asked = []  # (since, until, first start, last start)
        self.fail = lambda since, until: None  # an exception to raise
        self.seen = True
        self.crowd = 1  # how often each position is repeated

    @property
    def days(self):
        """The days asked for, in order."""
        starts = [
            (first + timedelta(minutes=30)).astimezone(TZ).date() for *_, first, _ in self.asked
        ]
        return list(dict.fromkeys(starts))

    async def positions_between(self, since, until, *, starting):
        self.asked.append((since, until, *starting))
        if error := self.fail(since, until):
            raise error
        found = []
        for d in range(15, 23):
            at_eight = datetime(2026, 12, d, 8, tzinfo=TZ)
            at_night = datetime(2026, 12, d, 23, 50, tzinfo=TZ)
            for ride, line, start, points in (
                (d, 101, at_eight, [(0, 32.07, 34.79), (10, 32.0745, 34.792), (20, 32.08, 34.795)]),
                (d + 100, 102, at_night, [(0, 32.8, 34.99), (40, 32.795, 34.985)]),
            ):
                for minutes, lat, lon in points if self.seen else []:
                    at = start + timedelta(minutes=minutes)
                    if since <= at <= until and starting[0] <= start <= starting[1]:
                        times = int(start.timestamp()), int(at.timestamp())
                        found.append((ride, line, *times, lat, lon))
        return found * self.crowd


@pytest.fixture
def stride():
    return FakeStride()


@pytest.fixture
def store(tmp_path):
    return DirStore(tmp_path / "s3")


@pytest.fixture
def job(tmp_path):
    timetable = Timetable(Feed(make_feed(tmp_path)))

    async def no_sleep(_):
        pass

    def make(stride, store, *, now=NOW, load=lambda: timetable, clock=lambda: 0.0, **settings):
        values = {"reliability_window_days": 2, "history_block_minutes": 360, **settings}
        return HistoryDownload(
            stride, store, Settings(_env_file=None, **values),
            load_timetable=load, now=lambda: now, clock=clock, sleep=no_sleep,
        )  # fmt: skip

    return make


def manifest(store, day=D21) -> Manifest | None:
    data = store.get(f"{DAYS}{day}.json")
    return Manifest.read(data) if data else None


def table(store, day=D21):
    text = gzip.decompress(store.get(manifest(store, day).key)).decode()
    return [(int(r[0]), int(r[1])) for r in csv.reader(io.StringIO(text))]


ALL = [(101, 21001), (101, 21002), (101, 21003), (102, 21004), (102, 21005)]


def at_eight(since, until):
    return since <= EIGHT <= until


async def test_a_night(stride, store, job):
    assert await job(stride, store).run() == 0
    assert stride.days == [D21, D20]  # newest first, never today
    assert table(store) == table(store, D20) == ALL
    m = manifest(store)
    assert (m.revision, m.n_rows, m.trips, m.seen) == (1, 5, 2, 2)
    assert m.sha256 == hashlib.sha256(store.get(m.key)).hexdigest()
    assert store.keys(PARTS) == []


async def test_the_whole_day_is_asked_for_and_its_last_buses(stride, store, job):
    await job(stride, store).run(D21)
    since, until = day_bounds(D21)
    asked = sorted(stride.asked)
    assert asked[0][0] == since - timedelta(minutes=15)
    assert asked[-1][1] == until + timedelta(hours=3)
    ends = [until for _, until, *_ in asked]
    assert [since for since, *_ in asked[1:]] == ends[:-1]  # no hole
    assert all(first >= since and last <= until for *_, first, last in asked)
    # A bus can't be on the road for more than 8 hours, nor long before its start.
    assert all(first >= a - timedelta(hours=8) for a, _, first, _ in asked)
    assert all(last <= b + timedelta(minutes=15) for _, b, _, last in asked)
    assert all(a.tzinfo == UTC for a, *_ in asked)


async def test_quiet_hours_take_fewer_requests(stride, store, job):
    await job(stride, store, history_parallel=1).run(D21)
    lengths = [until - since for since, until, *_ in stride.asked]
    assert lengths[0] == timedelta(minutes=1)
    assert max(lengths) == timedelta(minutes=10)


async def test_busy_hours_take_shorter_ones(stride, store, job):
    """A fuller answer than we aim for makes the next request shorter, before one is cut."""
    stride.crowd = 8
    settings = {"history_answer_rows": 2, "history_parallel": 1}
    await job(stride, store, **settings).run(D21)
    lengths = [(b - a, at_eight(a, b)) for a, b, *_ in stride.asked]
    [i] = [i for i, (_, busy) in enumerate(lengths) if busy]
    assert lengths[i + 1][0] == lengths[i][0] / 4
    assert table(store) == ALL


async def test_nothing_missing_asks_nothing(stride, store, job):
    await job(stride, store).run()
    again = FakeStride()

    def never():
        raise AssertionError("the timetable isn't needed")

    assert await job(again, store, load=never).run() == 0
    assert again.asked == []


async def test_a_skipped_night_is_made_up(stride, store, job):
    await job(stride, store, now=NOW - timedelta(days=3), reliability_window_days=5).run()
    later = FakeStride()
    await job(later, store, reliability_window_days=5).run()
    assert later.days == [D21, D20, D19]


async def test_a_cut_off_run_goes_on_from_its_parts(stride, store, job):
    ticks = iter([0, 0, 0, 0, *[10**6] * 500])
    late = job(stride, store, clock=lambda: next(ticks), history_parallel=1)
    assert await late.run() == 0  # out of time
    assert manifest(store) is None
    saved = store.keys(PARTS)
    assert 0 < len(saved) < 5
    done = {since for since, *_ in stride.asked}
    again = FakeStride()
    assert await job(again, store).run(D21) == 0
    assert not done & {since for since, *_ in again.asked}
    assert table(store) == ALL


async def test_a_run_cut_off_before_the_manifest_is_finished(stride, store, job, monkeypatch):
    monkeypatch.setattr(HistoryDownload, "_publish", lambda *_: None)
    await job(stride, store).run(D21)
    monkeypatch.undo()
    again = FakeStride()
    assert await job(again, store).run(D21) == 0
    assert (again.asked, table(store)) == ([], ALL)


@pytest.mark.parametrize("broken", [b"not gzip", gzip.compress(b"not numpy")])
async def test_a_broken_part_is_downloaded_again(stride, store, job, broken, monkeypatch):
    monkeypatch.setattr(HistoryDownload, "_publish", lambda *_: None)
    await job(stride, store).run(D21)
    monkeypatch.undo()
    store.put(store.keys(PARTS)[1], broken)
    again = FakeStride()
    assert await job(again, store).run(D21) == 0
    assert any(at_eight(a, b) for a, b, *_ in again.asked)
    assert table(store) == ALL


async def test_parts_of_another_block_length_are_not_mixed_in(stride, store, job):
    stride.fail = lambda since, until: StrideTooWide("slow") if at_eight(since, until) else None
    assert await job(stride, store).run(D21) == 1
    stride.fail = lambda since, until: None
    assert await job(stride, store, history_block_minutes=240).run(D21) == 0
    assert table(store) == ALL


async def test_a_thin_day_is_downloaded_again_until_three_days_old(stride, store, job):
    stride.seen = False
    await job(stride, store).run(D21)
    assert manifest(store).seen == 0
    same_day = FakeStride()
    await job(same_day, store, reliability_window_days=1).run()
    assert same_day.days == []  # once a night is enough
    store.put(f"{PARTS}{D21}/r1/left-over.npy.gz", b"left over")
    next_night = FakeStride()
    await job(next_night, store, now=NOW + timedelta(days=1)).run()
    assert D21 in next_night.days
    assert (manifest(store).revision, manifest(store).seen) == (2, 2)
    assert store.keys(PARTS) == []

    await job(stride, store).run(D20)
    stride.asked = []
    await job(stride, store, now=NOW + timedelta(days=2), reliability_window_days=4).run()
    assert D20 not in stride.days  # four days old: left as it is


async def test_too_wide_is_halved(stride, store, job):
    def fail(since, until):
        return StrideTooWide("slow") if until - since > timedelta(seconds=40) else None

    stride.fail = fail
    assert await job(stride, store, history_max_failures=1).run(D21) == 0
    assert table(store) == ALL


async def test_a_stuck_feed_is_asked_for_a_few_seconds_at_a_time(stride, store, job):
    # 14 December 2026: for 20 seconds Stride's feed repeated the same positions, and 15
    # seconds held more than one answer does.
    def fail(since, until):
        stuck = at_eight(since, until) and until - since > timedelta(seconds=4)
        return StrideTooWide("full") if stuck else None

    stride.fail = fail
    assert await job(stride, store).run(D21) == 0
    assert table(store) == ALL


async def test_always_too_wide_leaves_the_day_for_the_next_run(stride, store, job):
    stride.fail = lambda since, until: StrideTooWide("slow") if at_eight(since, until) else None
    assert await job(stride, store).run() == 1
    assert min(b - a for a, b, *_ in stride.asked) >= MIN_SLICE / 2
    assert manifest(store) is None
    assert manifest(store, D20) is not None  # the other day goes on
    assert len(store.keys(f"{PARTS}{D21}/")) == 4  # and so do the day's other hours
    stride.fail = lambda since, until: None
    assert await job(stride, store).run() == 0
    assert table(store) == ALL


async def test_a_passing_error_is_tried_again(stride, store, job):
    errors = [StrideUnavailable("HTTP 500"), StrideUnavailable("HTTP 500")]
    stride.fail = lambda since, until: errors.pop() if errors else None
    assert await job(stride, store).run(D21) == 0
    assert table(store) == ALL


async def test_stride_down_ends_the_run(stride, store, job):
    stride.fail = lambda since, until: StrideUnavailable("HTTP 503")
    assert await job(stride, store, history_max_failures=2).run() == 1
    assert stride.days == [D21]


async def test_nothing_more_is_asked_once_stride_is_down(stride, store, job):
    stride.fail = lambda since, until: StrideUnavailable("HTTP 503")
    assert await job(stride, store, history_max_failures=1, history_parallel=1).run() == 1
    assert len(stride.asked) == 3  # one request, three tries


async def test_a_second_download_goes_on_from_its_own_parts(stride, store, job):
    await job(stride, store).run(D21)
    stride.fail = lambda since, until: StrideTooWide("slow") if at_eight(since, until) else None
    assert await job(stride, store).run(D21) == 1
    assert manifest(store).revision == 1  # the first one still stands
    stride.asked, stride.fail = [], lambda since, until: None
    assert await job(stride, store).run(D21) == 0
    assert all(b - a < timedelta(hours=6) for a, b, *_ in stride.asked)
    assert max(b for _, b, *_ in stride.asked) < EIGHT + timedelta(hours=6)  # one block
    assert (manifest(store).revision, table(store)) == (2, ALL)
    assert store.keys(PARTS) == []


async def test_out_of_time_does_not_hide_a_failure(stride, store, job):
    stride.fail = lambda since, until: StrideTooWide("slow")
    late = iter([0, 0, 0, *[10**6] * 500])
    assert await job(stride, store, clock=lambda: next(late), history_parallel=1).run() == 1


@pytest.mark.parametrize("day", [date(2026, 12, 22), date(2026, 12, 23)])
async def test_a_day_that_is_not_over_is_refused(stride, store, job, day, caplog):
    """Its missing hours would be published as hours without buses."""
    assert await job(stride, store).run(day) == 1
    assert (stride.asked, store.keys("")) == ([], [])
    assert "isn't over" in caplog.text


async def test_a_day_is_over_when_its_last_buses_are_in(stride, store, job):
    at = datetime(2026, 12, 22, 3, 0, tzinfo=TZ)
    assert await job(stride, store, now=at - timedelta(minutes=1)).run(D21) == 1
    assert await job(stride, store, now=at).run(D21) == 0


async def test_cut_off_between_the_new_file_and_its_manifest(stride, store, job, monkeypatch):
    """The day's old file and manifest still belong together."""
    await job(stride, store).run(D21)
    put = DirStore.put

    def cut(self, key, data):
        if key == f"{DAYS}{D21}.json":
            raise KeyboardInterrupt
        put(self, key, data)

    monkeypatch.setattr(DirStore, "put", cut)
    with pytest.raises(KeyboardInterrupt):
        await job(stride, store).run(D21)
    monkeypatch.undo()
    m = manifest(store)
    assert (m.revision, hashlib.sha256(store.get(m.key)).hexdigest()) == (1, m.sha256)
    assert await job(stride, store).run(D21) == 0
    assert store.keys(DAYS) == [f"{DAYS}{D21}.json", f"{DAYS}{D21}.r2.csv.gz"]


async def test_no_timetable_no_download(stride, store, job):
    def broken():
        raise DownloadError("HTTP 403")

    with pytest.raises(DownloadError):
        await job(stride, store, load=broken).run(D21)
    assert stride.asked == []


# --- the command --------------------------------------------------------------------------


@pytest.fixture
def ran(monkeypatch):
    seen = {}

    async def run(self, only):
        seen.update(only=only, store=self._store, settings=self._settings)
        seen["timetable"] = self._load_timetable()
        return 0

    monkeypatch.setattr(HistoryDownload, "run", run)
    monkeypatch.setattr(download_history, "load_timetable", lambda settings: "a timetable")
    monkeypatch.delenv("HISTORY_BUCKET", raising=False)
    return seen


def test_the_command_with_a_folder(ran, tmp_path):
    assert main(["--day", "2026-12-21", "--dir", str(tmp_path), "--max-hours", "0.5"]) == 0
    assert (ran["only"], ran["settings"].history_max_hours) == (D21, 0.5)
    assert isinstance(ran["store"], DirStore) and ran["timetable"] == "a timetable"


def test_the_command_with_s3(ran, monkeypatch):
    monkeypatch.setenv("HISTORY_BUCKET", "punto-history")
    assert main([]) == 0
    assert isinstance(ran["store"], S3Store) and ran["only"] is None


def test_the_command_needs_somewhere_to_save(ran, capsys):
    assert main([]) == 1
    assert "HISTORY_BUCKET" in capsys.readouterr().err


def test_the_command_without_any_timetable(ran, monkeypatch, tmp_path):
    def broken(settings):
        raise DownloadError("HTTP 403")

    monkeypatch.setattr(download_history, "load_timetable", broken)
    assert main(["--dir", str(tmp_path)]) == 1


def test_the_timetable_comes_from_the_ministry_file(monkeypatch, tmp_path):
    feed = make_feed(tmp_path)
    monkeypatch.setattr(
        download_history, "download", lambda url, dest, **_: dest.write_bytes(feed.read_bytes())
    )
    assert load_timetable(Settings(_env_file=None)).on(D21, slack_s=0).trips == 2
