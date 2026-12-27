"""The background job that keeps every bus's last position in memory (StrideFeed). Stride is
mocked; the shape of a row is the recorded fixture's, plus the line the job needs."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from transit import stride
from transit.settings import Settings
from transit.stride import StrideClient, StrideUnavailable

pytestmark = pytest.mark.anyio

BASE = "https://stride.test"
URL = f"{BASE}/siri_vehicle_locations/list"
NOW = datetime(2026, 12, 7, 15, 30, tzinfo=UTC)


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Clock:
    """One clock for both: monotonic seconds and the time of day."""

    t = 0.0

    def __call__(self) -> float:
        return self.t

    def now(self) -> datetime:
        return NOW + timedelta(seconds=self.t)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
async def client(clock):
    settings = Settings(_env_file=None, stride_url=BASE)
    c = StrideClient.from_settings(settings, clock=clock, now=clock.now)
    yield c
    await c.aclose()


def row(ride: int, line: int, at: datetime, lat=32.0) -> dict:
    return {
        "siri_ride__id": ride,
        "siri_route__line_ref": line,
        "siri_ride__scheduled_start_time": "2026-12-07T15:00:00+00:00",
        "recorded_at_time": at.isoformat(),
        "lat": lat,
        "lon": 34.8,
    }


class FakeStride:
    """Answers a query from `rows` by its time window, newest first, like Stride."""

    def __init__(self, *rows) -> None:
        self.rows, self.requests, self.down = list(rows), [], False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        q = request.url.params
        self.requests.append(q)
        if self.down:
            return httpx.Response(500, text="statement timeout")
        since = datetime.fromisoformat(q["recorded_at_time_from"])
        until = datetime.fromisoformat(q["recorded_at_time_to"])
        found = [
            r
            for r in sorted(self.rows, key=lambda r: r["recorded_at_time"], reverse=True)
            if since <= datetime.fromisoformat(r["recorded_at_time"]) <= until
            and q.get("siri_routes__line_ref") in (None, str(r["siri_route__line_ref"]))
        ]
        start = int(q.get("offset", 0))
        return httpx.Response(200, json=found[start : start + int(q["limit"])])

    def per_line(self) -> list:
        return [q for q in self.requests if "siri_routes__line_ref" in q]


@pytest.fixture
def fake():
    with respx.mock:
        answers = FakeStride()
        respx.get(URL).mock(side_effect=answers)
        yield answers


def ago(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


async def test_one_poll_answers_every_line_without_asking_again(client, fake):
    fake.rows = [row(1, 40, ago(1)), row(2, 40, ago(2)), row(3, 5, ago(1))]
    await client.poll()
    asked = len(fake.requests)
    assert {p.ride_id for p in await client.live_positions(40)} == {1, 2}
    assert [p.ride_id for p in await client.live_positions(5)] == [3]
    assert await client.live_positions(999) == []  # no bus on the road: known, not unknown
    assert len(fake.requests) == asked and fake.per_line() == []


async def test_the_first_poll_looks_back_as_far_as_a_line_query(client, fake):
    """A bus last seen long ago must not look like one that was never seen (that is red)."""
    reports = [row(1, 40, ago(m)) for m in range(16, 30)]  # every minute, then silent
    fake.rows = [*reports, row(2, 5, ago(1))]
    await client.poll()
    [old] = await client.live_positions(40)
    assert old.recorded_at > ago(20)
    assert len(fake.requests) <= 10  # samples of the half hour, not all of it


async def test_later_polls_ask_only_for_what_is_new(client, fake, clock):
    fake.rows = [row(1, 40, ago(12))]  # Stride is sometimes 12 minutes behind
    await client.poll()
    fake.requests.clear()
    clock.t = 60
    fake.rows.append(row(1, 40, ago(11), lat=32.5))
    await client.poll()
    [query] = fake.requests
    since = datetime.fromisoformat(query["recorded_at_time_from"])
    assert ago(15) < since < ago(12)  # from the newest point we have, with an overlap
    assert [p.lat for p in await client.live_positions(40)] == [32.5]


async def test_a_bus_ahead_of_the_others_hides_nobody(client, fake, clock):
    """Stride is ~12 minutes behind, but a few buses report minutes ahead of the rest. The
    others must still be asked for, or they age until no bus in the country is live."""
    fake.rows = [row(n, 40, ago(12)) for n in range(1, 10)] + [row(99, 5, ago(2))]
    await client.poll()
    for minute in range(1, 6):
        clock.t = minute * 60
        fake.rows += [row(n, 40, ago(12 - minute)) for n in range(1, 10)]
        fake.rows.append(row(99, 5, ago(2 - minute)))
        await client.poll()
        positions = await client.live_positions(40)
        assert {p.recorded_at for p in positions} == {ago(12 - minute)}
    assert len(positions) == 9


async def test_a_full_page_is_followed_by_the_next(client, fake, clock, monkeypatch):
    monkeypatch.setattr(stride, "PAGE_LIMIT", 2)
    await client.poll()
    fake.requests.clear()
    clock.t = 60
    fake.rows = [row(n, 40, clock.now()) for n in range(5)]
    await client.poll()
    assert [q["offset"] for q in fake.requests] == ["0", "2", "4"]
    assert len(await client.live_positions(40)) == 5


async def test_pages_are_limited(client, fake, clock, monkeypatch, caplog):
    monkeypatch.setattr(stride, "PAGE_LIMIT", 1)
    await client.poll()
    fake.requests.clear()
    clock.t = 60
    fake.rows = [row(n, 40, clock.now()) for n in range(9)]
    await client.poll()
    assert len(fake.requests) == 4
    assert "more live positions than" in caplog.text


async def test_old_positions_are_forgotten(client, fake, clock):
    fake.rows = [row(1, 40, ago(1))]
    await client.poll()
    for minute in range(1, 33):
        clock.t = minute * 60
        await client.poll()
    assert await client.live_positions(40) == []


async def test_a_short_outage_keeps_the_positions_then_lines_are_asked_for(client, fake, clock):
    fake.rows = [row(1, 40, ago(1))]
    await client.poll()
    fake.down = True
    clock.t = 60
    with pytest.raises(StrideUnavailable):
        await client.poll()
    assert len(await client.live_positions(40)) == 1
    clock.t = 301  # too old to stand for "now"
    with pytest.raises(StrideUnavailable):
        await client.live_positions(40)
    assert fake.per_line()
    fake.down = False
    fake.rows.append(row(2, 40, ago(-5)))
    fake.requests.clear()
    await client.poll()
    assert len(fake.requests) > 1  # looks back again: positions were missed meanwhile
    assert {p.ride_id for p in await client.live_positions(40)} == {1, 2}


async def test_before_the_first_poll_a_line_is_asked_for(client, fake):
    fake.rows = [row(1, 40, ago(1))]
    assert len(await client.live_positions(40)) == 1
    assert len(fake.per_line()) == 1


async def test_bad_rows_are_skipped(client, fake):
    fake.rows = [row(1, 40, ago(1)), {**row(2, 40, ago(1)), "lat": None}, row(3, 40, ago(-1))]
    await client.poll()
    assert [p.ride_id for p in await client.live_positions(40)] == [1]


async def test_the_job_survives_failures_and_stops(client, fake, monkeypatch, caplog):
    calls = []

    async def poll():
        calls.append(1)
        if len(calls) == 1:
            raise StrideUnavailable("down")
        if len(calls) == 2:
            raise RuntimeError("a bug")

    monkeypatch.setattr(client, "poll", poll)
    client.start_polling(0)
    while len(calls) < 3:
        await asyncio.sleep(0)
    await client.aclose()
    count = len(calls)
    await asyncio.sleep(0.01)
    assert len(calls) == count
    assert "live poll failed" in caplog.text and "RuntimeError" in caplog.text


@pytest.mark.parametrize("on", [True, False])
def test_transit_starts_the_job_unless_it_is_off(monkeypatch, on):
    from fastapi.testclient import TestClient

    from transit.main import create_app

    started = []
    monkeypatch.setattr(StrideClient, "start_polling", lambda self, every: started.append(every))
    settings = Settings(_env_file=None, journey_store_autostart=False, live_poll=on)
    with TestClient(create_app(settings)):
        pass
    assert started == ([60] if on else [])
