"""Figures read from the ride history, on the planner feed. Line 106 (Friday loop L6a):
B1 30002 09:00 -> A2 30003 09:20 -> A1 30001 09:40 -> FAR."""

import csv
import gzip
import hashlib
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import numpy as np
import psycopg
import pytest
from gtfs_helpers import PLANNER, make_feed
from history_helpers import write_history
from sqlalchemy import event
from test_reliability_rules import DELAYS, WEEKDAYS

from transit import reliability
from transit.db import make_engine
from transit.gtfs_feed import Feed
from transit.history import POSITION, Rules, Timetable, day_table
from transit.history_store import DAYS, DirStore, Manifest
from transit.import_history import import_days
from transit.migrate import plain_url
from transit.reliability import WHOLE_DAY, Cell, ReliabilityService, aggregate, usable_figure
from transit.settings import Settings
from transit.trip_candidates import TZ

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 7, 7, 30, tzinfo=TZ)
B1, A2, A1 = 30002, 30003, 30001
KNOWN = [
    Cell("sun_thu", -1, 60.0, 180, 720, 10, 60.0),
    Cell("sun_thu", 9, 60.0, 180, 720, 10, 60.0),
]


def sample(code=A2, line=106) -> dict:
    """The spec §9 sample: ten weekday buses planned at 09:20, 6 of them within 5 minutes."""
    return {
        d: {(line, code): [(540, 1200 + m * 60, 1200)]}
        for d, m in zip(WEEKDAYS, DELAYS, strict=True)
    }


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def engine(planner_db):
    engine = make_engine(planner_db)
    yield engine
    await engine.dispose()


@pytest.fixture
async def make(engine):
    made = []

    def _make(**settings):
        made.append(ReliabilityService(engine, Settings(_env_file=None, **settings)))
        return made[-1]

    yield _make
    for service in made:
        await service.aclose()


@pytest.fixture
def write(planner_db):
    return lambda days, **more: write_history(planner_db, days, imported_at=NOW, **more)


@contextmanager
def history_reads(engine, table="ride_history"):
    """The statements that read `table`."""
    seen: list[str] = []

    def note(conn, cursor, statement, *rest):
        if table in statement:
            seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", note)


async def test_known_sample(make, write):
    write(sample())
    report = await make().get(106, A2)
    assert (report.status, report.cells) == ("ready", KNOWN)
    assert (report.run.window_from, report.run.window_to) == (WEEKDAYS[0], WEEKDAYS[-1])
    assert report.run.computed_at == NOW


async def test_same_figures_through_file_import_and_read(make, planner_db, tmp_path):
    """Positions -> the day's file -> Postgres -> cells, against the file's own rows."""
    timetable = Timetable(Feed(make_feed(tmp_path, source=PLANNER, name="t.zip")))
    store, observed = DirStore(tmp_path / "s3"), []
    fridays = [date(2026, 12, 4) - timedelta(weeks=n) for n in range(3)]
    for late, day in enumerate(fridays):
        start = int(datetime(day.year, day.month, day.day, 9, tzinfo=TZ).timestamp())
        points = [(0, 31.9991, 34.8), (1200 + late * 240, 32.0441, 34.8)]
        rows = [(1, 106, start, start + at, lat, lon) for at, lat, lon in points]
        found = day_table(day, np.array(rows, dtype=POSITION), timetable, Rules(200, 3600, 3600))
        data = gzip.compress(found.csv.encode())
        manifest = Manifest(
            str(day), 1, found.n_rows, 1, 1, hashlib.sha256(data).hexdigest(), "now"
        )
        store.put(manifest.key, data)
        store.put(f"{DAYS}{day}.json", manifest.write())
        for line, code, _, _, seen, planned in csv.reader(found.csv.splitlines()):
            if (int(line), int(code)) == (106, A2):
                planned_s = int(planned.strip("{}"))
                observed.append(
                    (
                        datetime.fromtimestamp(start + planned_s, TZ),
                        int(seen.strip("{}")) - planned_s,
                    )
                )
    settings = Settings(_env_file=None)
    import_days(planner_db, store, settings, now=lambda: NOW, free_gb=lambda: 100)
    report = await make(history_min_days=3).get(106, A2)
    assert len(observed) == 3
    assert report.cells == aggregate(observed, on_time_window_minutes=5)


async def test_first_stop_is_measured_at_the_second(make, write):
    write(sample())
    assert (await make().get(106, B1)).cells == KNOWN


async def test_line_without_trips_today_still_answers(make, write):
    write(sample(line=999))
    assert (await make().get(999, A2)).cells == KNOWN


async def test_no_buses_is_ready_with_no_cells(make, write):
    write(sample())
    report = await make().get(102, A2)
    assert (report.status, report.cells) == ("ready", [])


async def test_too_few_days_is_unavailable(make, write):
    days = list(sample().items())
    write(dict(days[:6]))
    service = make()
    report = await service.get(106, A2)
    assert (report.status, report.run, report.cells) == ("unavailable", None, [])
    write(dict(days[6:7]))
    assert (await service.get(106, A2)).status == "ready"


async def test_more_than_90_minutes_off_is_left_out(make, write):
    days = sample()
    days[WEEKDAYS[0]][106, A2] += [(545, 1200 + 5401, 1200), (550, 1200 - 5401, 1200)]
    write(days)
    assert (await make().get(106, A2)).cells == KNOWN


async def test_bus_after_midnight_counts_on_its_own_day(make, write):
    thursday = date(2026, 11, 12)
    write(sample() | {thursday: {(106, A1): [(1430, 1260, 1200)]}})  # 23:50, there at 00:10
    [whole, hour] = (await make().get(106, A1)).cells
    assert (whole.day_type, hour.day_type, hour.hour) == ("fri", "fri", 0)


async def test_clock_change_day(make, write):
    # The clock goes back at 02:00 on 2026-10-25: 600 minutes after midnight it is 09:00.
    write(sample() | {date(2026, 10, 25): {(106, A1): [(600, 1260, 1200)]}})
    assert [c.hour for c in (await make().get(106, A1)).cells] == [WHOLE_DAY, 9]


async def test_second_read_is_from_memory(make, write, engine):
    write(sample())
    service = make()
    first = await service.get(106, A2)
    with history_reads(engine) as reads:
        assert await service.get(106, A2) == first
    assert reads == []


async def test_new_day_refreshes_the_memory(make, write):
    write(sample())
    service = make()
    await service.get(106, A2)
    write({date(2026, 12, 6): {(106, A2): [(540, 1200, 1200)]}})
    report = await service.get(106, A2)
    assert report.cells[0].n_buses == 11
    assert report.run.window_to == date(2026, 12, 6)


async def test_new_timetable_refreshes_the_first_stops(make, write, planner_db):
    write(sample())
    service = make()
    assert (await service.get(106, B1)).cells == KNOWN
    with psycopg.connect(plain_url(planner_db), autocommit=True) as conn:
        conn.execute("DELETE FROM gtfs.line_first_stops WHERE line_ref = 106")
        conn.execute("UPDATE gtfs.feed SET loaded_at = loaded_at + interval '1 day'")
    assert (await service.get(106, B1)).cells == []  # no longer the first stop


async def test_many_pairs_are_one_query(make, write, engine):
    write(sample())
    with history_reads(engine) as reads:
        found = await make().reports([(106, A2), (106, B1), (102, A2), (106, A2)])
    assert len(reads) == 1
    assert {pair: len(r.cells) for pair, r in found.items()} == {
        (106, A2): 2,
        (106, B1): 2,
        (102, A2): 0,
    }


async def test_never_reads_the_stop_times(make, write, engine):
    # 13 million rows: from the disk, one plan's lines took over a second.
    write(sample())
    with history_reads(engine, "stop_times") as reads:
        found = await make().reports([(106, A2), (106, B1)])
    assert [r.cells for r in found.values()] == [KNOWN, KNOWN]
    assert reads == []


async def test_no_pairs_ask_nothing(make):
    assert await make().reports([]) == {}


async def test_memory_is_capped(make, write, engine):
    write(sample())
    service = make(history_cache_entries=1)
    found = await service.reports([(106, A2), (102, A2)])
    assert len(found) == 2
    with history_reads(engine) as reads:
        await service.reports([(106, A2), (102, A2)])
    assert len(reads) == 1  # one of the two was forgotten


async def test_a_failed_read_is_unavailable_and_tried_again(make, write, monkeypatch):
    write(sample())
    service = make()
    good = reliability._HISTORY
    monkeypatch.setattr(reliability, "_HISTORY", "SELECT 1/0 FROM ride_history")
    assert (await service.get(106, A2)).status == "unavailable"
    monkeypatch.setattr(reliability, "_HISTORY", good)
    assert (await service.get(106, A2)).cells == KNOWN


async def test_old_history_gives_no_usable_figure(make, write):
    write(sample())  # to 19 November
    service = make(reliability_min_buses=10)
    report, settings = (
        await service.get(106, A2),
        Settings(_env_file=None, reliability_min_buses=10),
    )
    at = datetime(2026, 12, 7, 9, 20, tzinfo=TZ)

    def figure(now):
        return usable_figure(report, at, settings=settings, now=now)

    assert figure(datetime(2026, 11, 26, 23, 0, tzinfo=TZ)).on_time_pct == 60
    assert figure(datetime(2026, 11, 27, 1, 0, tzinfo=TZ)) is None  # imported just now or not


async def test_usable_figure_needs_enough_buses(make, write):
    write(sample())
    service, settings = make(), Settings(_env_file=None)
    now = datetime(2026, 11, 20, 9, 0, tzinfo=TZ)
    for pair in [(106, A2), (102, A2)]:
        assert usable_figure(await service.get(*pair), now, settings=settings, now=now) is None


async def test_warm_up_reads_every_day(make, write, engine):
    write(sample())
    service = make()
    with history_reads(engine) as reads:
        await service.start()
        await service._warming
    assert len({s.split()[-1] for s in reads if "count(*)" in s}) == 10


async def test_warm_up_failure_is_only_logged(make, write, monkeypatch, caplog):
    write(sample())
    monkeypatch.setattr(reliability, "_PARTITIONS", "SELECT 'no_such_table'")
    service = make()
    await service.start()
    await service._warming
    assert "warm-up failed" in caplog.text
    assert (await service.get(106, A2)).cells == KNOWN
