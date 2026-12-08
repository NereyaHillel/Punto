"""Storage and background jobs on the planner fixture. Line 106 (Friday loop L6a):
B1 30002 09:00 -> A2 30003 09:20 -> A1 30001 09:40 -> FAR."""

import asyncio
from datetime import date, datetime, timedelta

import psycopg
import pytest
from reliability_fakes import FakeStride

from transit import reliability
from transit.db import make_engine
from transit.migrate import plain_url
from transit.reliability import Cell, ReliabilityService
from transit.settings import Settings
from transit.trip_candidates import TZ

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 7, 7, 30, tzinfo=TZ)
A2 = 30003
KNOWN = [Cell("sun_thu", -1, 60.0, 180, 720, 10), Cell("sun_thu", 9, 60.0, 180, 720, 10)]


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Clock:
    now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def fake():
    return FakeStride()


@pytest.fixture
async def service(planner_db, fake, clock):
    with psycopg.connect(plain_url(planner_db), autocommit=True) as conn:
        conn.execute("TRUNCATE stop_stats, stop_stats_runs")
    engine = make_engine(planner_db)
    s = ReliabilityService(engine, fake, Settings(_env_file=None), now=clock)
    yield s
    await s.aclose()
    await engine.dispose()


async def computed(service, line=106, code=A2):
    await service.get(line, code)
    await service.drain()
    return await service.get(line, code)


async def test_first_call_calculates_then_ready(service, fake):
    first = await service.get(106, A2)
    assert (first.status, first.run, first.cells) == ("calculating", None, [])
    await service.drain()
    report = await service.get(106, A2)
    assert (report.status, report.cells) == ("ready", KNOWN)
    assert (report.run.window_from, report.run.window_to) == (date(2026, 11, 7), date(2026, 12, 6))
    assert report.run.computed_at == NOW
    assert fake.windows == [(datetime(2026, 11, 7, tzinfo=TZ), datetime(2026, 12, 7, tzinfo=TZ))]


async def test_stored_result_reused(service, fake):
    await computed(service)
    await service.get(106, A2)
    assert fake.calls == [(106, A2)]


async def test_older_than_a_day_recomputed_while_serving_old(service, fake, clock):
    await computed(service)
    clock.now = NOW + timedelta(hours=25)
    fake.passages = fake.passages[:6]
    old = await service.get(106, A2)
    assert (old.status, old.cells) == ("ready", KNOWN)
    await service.drain()
    new = await service.get(106, A2)
    assert len(fake.calls) == 2
    assert new.run.computed_at == clock.now and new.cells[-1].n_buses == 6


async def test_failed_recompute_keeps_old(service, fake, clock):
    await computed(service)
    clock.now = NOW + timedelta(hours=25)
    fake.fail = True
    await service.get(106, A2)
    await service.drain()
    report = await service.get(106, A2)
    assert (report.status, report.cells, report.run.computed_at) == ("ready", KNOWN, NOW)
    assert len(fake.calls) == 2  # not retried within 5 minutes


async def test_failure_is_unavailable_and_remembered(service, fake, clock):
    fake.fail = True
    assert (await computed(service)).status == "unavailable"
    assert len(fake.calls) == 1
    clock.now = NOW + timedelta(minutes=6)
    fake.fail = False
    assert (await service.get(106, A2)).status == "calculating"
    await service.drain()
    assert (await service.get(106, A2)).status == "ready"


async def test_one_job_per_pair(service, fake):
    fake.gate = asyncio.Event()
    await asyncio.gather(service.get(106, A2), service.get(106, A2))
    assert (await service.get(106, A2)).status == "calculating"
    fake.gate.set()
    await service.drain()
    assert fake.calls == [(106, A2)]


async def test_at_most_two_jobs(service, fake):
    fake.gate = asyncio.Event()
    for line, code in [(106, A2), (106, 30001), (102, 30003)]:
        await service.get(line, code)
    await asyncio.sleep(0.1)
    assert len(fake.calls) == 2
    fake.gate.set()
    await service.drain()
    assert len(fake.calls) == 3


async def test_nothing_usable_is_ready_and_not_recomputed(service, fake):
    fake.passages = []
    report = await computed(service)
    assert (report.status, report.cells) == ("ready", [])
    await service.get(106, A2)
    assert len(fake.calls) == 1


async def test_first_stop_measured_at_second(service, fake):
    report = await computed(service, code=30002)  # B1 starts the line
    assert fake.calls == [(106, A2)]
    assert report.cells == KNOWN  # stored under the stop the rider asked about


async def test_job_timeout_is_a_failure(planner_db, fake, clock):
    fake.gate = asyncio.Event()
    engine = make_engine(planner_db)
    with psycopg.connect(plain_url(planner_db), autocommit=True) as conn:
        conn.execute("TRUNCATE stop_stats, stop_stats_runs")
    settings = Settings(_env_file=None, reliability_job_timeout_s=0.05)
    s = ReliabilityService(engine, fake, settings, now=clock)
    await s.get(106, A2)
    await s.drain()
    assert (await s.get(106, A2)).status == "unavailable"
    await s.aclose()
    await engine.dispose()


async def test_aclose_cancels_a_running_job(service, fake):
    fake.gate = asyncio.Event()
    await service.get(106, A2)
    await asyncio.sleep(0.05)
    await asyncio.wait_for(service.aclose(), 1)


async def test_queue_is_capped(planner_db, fake, clock):
    fake.gate = asyncio.Event()
    engine = make_engine(planner_db)
    settings = Settings(_env_file=None, reliability_max_pending=2)
    s = ReliabilityService(engine, fake, settings, now=clock)
    assert (await s.get(106, A2)).status == "calculating"
    assert (await s.get(106, 30001)).status == "calculating"
    assert (await s.get(102, A2)).status == "unavailable"  # busy: not queued
    fake.gate.set()
    await s.drain()
    assert len(fake.calls) == 2
    assert (await s.get(102, A2)).status == "calculating"  # room again
    await s.aclose()
    await engine.dispose()


async def test_stale_read_does_not_compute_again(service, fake, monkeypatch):
    # A request that read "nothing stored" just before the job committed.
    await computed(service)
    real, first = reliability.stored, [True]

    async def stale_once(conn, line, code):
        if first.pop() if first else False:
            return None, []
        return await real(conn, line, code)

    monkeypatch.setattr(reliability, "stored", stale_once)
    await service.get(106, A2)
    await service.drain()
    assert len(fake.calls) == 1


async def test_suddenly_empty_history_keeps_the_old_figures(service, fake, clock):
    await computed(service)
    clock.now = NOW + timedelta(hours=25)
    fake.passages = []  # Stride answered 200 [] (its ingestion lagging)
    await service.get(106, A2)
    await service.drain()
    report = await service.get(106, A2)
    assert (report.cells, report.run.computed_at) == (KNOWN, NOW)
