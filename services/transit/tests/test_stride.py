"""stride.py: parsing, retry, time budget and the stale-while-revalidate cache.

The recorded fixture (siri_vehicle_locations__line2444, 2026-12-07 15:28 UTC) holds
18 points of 6 rides (up to 3 newest points each). Nothing here calls Stride.
"""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx

from transit.stride import LivePosition, StrideClient, StrideUnavailable

pytestmark = pytest.mark.anyio

BASE = "https://stride.test"
URL = f"{BASE}/siri_vehicle_locations/list"
FIXTURE = json.loads(
    (
        Path(__file__).parent / "fixtures" / "stride" / "siri_vehicle_locations__line2444.json"
    ).read_text("utf-8")
)
NOW = datetime(2026, 12, 7, 15, 28, 24, tzinfo=UTC)


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.now = NOW

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
async def client(clock):
    c = StrideClient(
        base_url=BASE,
        user_agent="Punto/test",
        timeout_s=5,
        cache_seconds=60,
        stale_max_seconds=300,
        lookback_minutes=30,
        clock=clock,
        now=lambda: clock.now,
    )
    yield c
    await c.aclose()


def point(ride=1, recorded="2026-12-07T15:20:00+00:00", lat=32.0, lon=34.8) -> dict:
    return {
        "siri_ride__id": ride,
        "siri_ride__scheduled_start_time": "2026-12-07T15:00:00+00:00",
        "recorded_at_time": recorded,
        "lat": lat,
        "lon": lon,
    }


@respx.mock
async def test_parses_recorded_fixture(client):
    respx.get(URL).respond(200, json=FIXTURE)
    positions = await client.live_positions(2444)
    assert len(positions) == 6
    assert len({p.ride_id for p in positions}) == 6
    for p in positions:
        newest = max(
            (x for x in FIXTURE if x["siri_ride__id"] == p.ride_id),
            key=lambda x: x["recorded_at_time"],
        )
        assert p.recorded_at == datetime.fromisoformat(newest["recorded_at_time"])
        assert (p.lat, p.lon) == (newest["lat"], newest["lon"])
        assert p.recorded_at.utcoffset() is not None and p.scheduled_start.utcoffset() is not None


@respx.mock
async def test_drops_future_and_garbage(client):
    rows = [
        point(ride=1, recorded="2026-12-07T15:33:00+00:00"),  # 5 min after now
        {k: v for k, v in point(ride=2).items() if k != "lat"},
        point(ride=3),
    ]
    respx.get(URL).respond(200, json=rows)
    assert await client.live_positions(7) == [
        LivePosition(
            3,
            datetime(2026, 12, 7, 15, 0, tzinfo=UTC),
            datetime(2026, 12, 7, 15, 20, tzinfo=UTC),
            32.0,
            34.8,
        )
    ]


@respx.mock
async def test_request_params(client):
    route = respx.get(URL).respond(200, json=[])
    await client.live_positions(2444)
    params = route.calls.last.request.url.params
    assert params["siri_routes__line_ref"] == "2444"
    assert params["recorded_at_time_from"] == "2026-12-07T14:58:24+00:00"
    assert params["recorded_at_time_to"] == "2026-12-07T15:28:24+00:00"
    assert params["order_by"] == "recorded_at_time desc"
    assert params["limit"] == "15000"
    # Bounding the rides' scheduled start too: without it a line with no data took 26 s.
    assert params["siri_rides__scheduled_start_time_from"] == "2026-12-07T07:28:24+00:00"
    assert params["siri_rides__scheduled_start_time_to"] == "2026-12-07T15:58:24+00:00"
    assert route.calls.last.request.headers["user-agent"] == "Punto/test"


@respx.mock
async def test_retries_once_on_503(client):
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=[point()])]
    )
    assert len(await client.live_positions(1)) == 1
    assert route.call_count == 2


@respx.mock
async def test_statement_timeout_not_retried(client):
    route = respx.get(URL).respond(500, text="QueryCanceled: statement timeout")
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)
    assert route.call_count == 1


@respx.mock
async def test_read_timeouts_retried_once(client):
    route = respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)
    assert route.call_count == 2


@respx.mock
async def test_overall_time_budget(clock):
    async def slow(request):
        await asyncio.sleep(1)
        return httpx.Response(200, json=[])

    respx.get(URL).mock(side_effect=slow)
    c = StrideClient(
        base_url=BASE,
        user_agent="x",
        timeout_s=0.05,
        cache_seconds=60,
        stale_max_seconds=300,
        lookback_minutes=30,
        clock=clock,
        now=lambda: clock.now,
    )
    with pytest.raises(StrideUnavailable):
        await c.live_positions(1)
    await c.aclose()


@respx.mock
async def test_unexpected_body_is_unavailable(client):
    respx.get(URL).respond(200, json={"detail": "nope"})
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)


@respx.mock
async def test_cache_fresh(client, clock):
    route = respx.get(URL).respond(200, json=[point()])
    await client.live_positions(1)
    clock.t += 30
    await client.live_positions(1)
    assert route.call_count == 1


@respx.mock
async def test_stale_served_then_refreshed(client, clock):
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(200, json=[point(ride=1)]),
            httpx.Response(200, json=[point(ride=2)]),
        ]
    )
    await client.live_positions(1)
    clock.t += 90
    old = await client.live_positions(1)
    assert [p.ride_id for p in old] == [1]
    await client.drain()
    assert route.call_count == 2
    assert [p.ride_id for p in await client.live_positions(1)] == [2]


@respx.mock
async def test_failed_refresh_keeps_old_and_waits_before_retrying(client, clock):
    route = respx.get(URL).respond(200, json=[point(ride=1)])
    await client.live_positions(1)
    route.respond(503)
    clock.t += 90
    assert [p.ride_id for p in await client.live_positions(1)] == [1]
    await client.drain()
    assert route.call_count == 3  # first fetch + refresh with its one retry
    clock.t += 30
    assert [p.ride_id for p in await client.live_positions(1)] == [1]
    await client.drain()
    assert route.call_count == 3  # not hammered again within 60 s of the failure


@respx.mock
async def test_too_stale_waits_for_new(client, clock):
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(200, json=[point(ride=1)]),
            httpx.Response(200, json=[point(ride=2)]),
        ]
    )
    await client.live_positions(1)
    clock.t += 400
    assert [p.ride_id for p in await client.live_positions(1)] == [2]


@respx.mock
async def test_too_stale_and_down_raises_without_waiting_again(client, clock):
    route = respx.get(URL).respond(200, json=[point()])
    await client.live_positions(1)
    route.respond(503)
    clock.t += 400
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)
    calls = route.call_count
    clock.t += 10
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)
    assert route.call_count == calls


@respx.mock
async def test_concurrent_one_fetch(client):
    async def slow(request):
        await asyncio.sleep(0.05)
        return httpx.Response(200, json=[point()])

    route = respx.get(URL).mock(side_effect=slow)
    a, b = await asyncio.gather(client.live_positions(1), client.live_positions(1))
    assert route.call_count == 1
    assert a == b and len(a) == 1


@respx.mock
async def test_failure_remembered(client, clock):
    route = respx.get(URL).respond(503)
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)
    clock.t += 30
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)
    assert route.call_count == 2  # the first request and its retry only
    clock.t += 31
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)
    await client.drain()
    assert route.call_count == 4  # retried, in the background


@respx.mock
async def test_outage_does_not_make_the_next_rider_wait(client, clock):
    release = asyncio.Event()

    async def hang(request):
        await release.wait()
        return httpx.Response(200, json=[point()])

    route = respx.get(URL).respond(503)
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)
    route.mock(side_effect=hang)
    clock.t += 61  # the remembered failure has expired
    with pytest.raises(StrideUnavailable):  # at once, not after the 12 s fetch
        await asyncio.wait_for(client.live_positions(1), 0.5)
    release.set()
    await client.drain()
    assert len(await client.live_positions(1)) == 1


@respx.mock
async def test_request_joins_a_refresh_already_running(client, clock):
    release = asyncio.Event()

    async def hang(request):
        await release.wait()
        return httpx.Response(200, json=[point(ride=2)])

    route = respx.get(URL).respond(200, json=[point(ride=1)])
    await client.live_positions(1)
    route.mock(side_effect=hang)
    clock.t += 290
    await client.live_positions(1)  # starts a background refresh
    clock.t += 20  # now too stale to serve: wait for that refresh, don't start another
    waiting = asyncio.create_task(client.live_positions(1))
    await asyncio.sleep(0.05)
    release.set()
    assert [p.ride_id for p in await waiting] == [2]
    assert route.call_count == 2


@respx.mock
async def test_waiting_request_does_not_repeat_a_failed_fetch(client):
    async def slow_503(request):
        await asyncio.sleep(0.02)
        return httpx.Response(503)

    route = respx.get(URL).mock(side_effect=slow_503)
    results = await asyncio.gather(
        client.live_positions(1), client.live_positions(1), return_exceptions=True
    )
    assert [type(r) for r in results] == [StrideUnavailable, StrideUnavailable]
    assert route.call_count == 2  # one request and its retry, not two of each


@respx.mock
async def test_unexpected_refresh_error_is_logged_and_keeps_old(client, clock, caplog):
    route = respx.get(URL).respond(200, json=[point(ride=1)])
    await client.live_positions(1)
    route.mock(side_effect=RuntimeError("boom"))
    clock.t += 90
    await client.live_positions(1)
    await client.drain()
    assert "Stride refresh failed for line 1" in caplog.text
    assert [p.ride_id for p in await client.live_positions(1)] == [1]
    await client.drain()


@respx.mock
async def test_html_body_is_unavailable(client):
    respx.get(URL).respond(200, text="<html>maintenance</html>")
    with pytest.raises(StrideUnavailable):
        await client.live_positions(1)


@respx.mock
async def test_timestamp_without_offset_dropped(client):
    respx.get(URL).respond(200, json=[point(ride=1, recorded="2026-12-07T15:20:00")])
    assert await client.live_positions(1) == []


def by_line(answers):
    """A respx side effect answering per `siri_routes__line_ref`."""

    async def answer(request):
        reply = answers[int(request.url.params["siri_routes__line_ref"])]
        if isinstance(reply, float):  # slow
            await asyncio.sleep(reply)
            return httpx.Response(200, json=[point(ride=9)])
        return reply

    return answer


@respx.mock
async def test_several_lines_at_once(client):
    ok = httpx.Response(200, json=[point(ride=1)])
    respx.get(URL).mock(side_effect=by_line({1: ok, 2: httpx.Response(503)}))
    got = await client.live_positions_within([1, 2], 1)
    assert list(got) == [1] and [p.ride_id for p in got[1]] == [1]
    assert await client.live_positions_within([], 1) == {}


@respx.mock
async def test_a_slow_line_is_left_out_but_still_fills_the_cache(client):
    route = respx.get(URL).mock(
        side_effect=by_line({1: httpx.Response(200, json=[point(ride=1)]), 2: 0.3})
    )
    start = asyncio.get_running_loop().time()
    got = await client.live_positions_within([1, 2], 0.05)
    assert list(got) == [1]
    assert asyncio.get_running_loop().time() - start < 0.2
    await client.drain()
    calls = route.call_count
    assert [p.ride_id for p in (await client.live_positions_within([2], 0.05))[2]] == [9]
    assert route.call_count == calls  # from the cache


@respx.mock
async def test_closing_while_a_slow_line_is_still_out(clock):
    respx.get(URL).mock(side_effect=by_line({1: 0.1}))
    c = StrideClient(
        base_url=BASE,
        user_agent="x",
        timeout_s=5,
        cache_seconds=60,
        stale_max_seconds=300,
        lookback_minutes=30,
        clock=clock,
        now=lambda: clock.now,
    )
    assert await c.live_positions_within([1], 0.01) == {}
    await c.aclose()


@respx.mock
async def test_an_unexpected_error_leaves_the_line_out_and_is_logged(client, caplog):
    respx.get(URL).mock(side_effect=RuntimeError("boom"))
    assert await client.live_positions_within([1], 1) == {}
    assert "Stride request failed: RuntimeError" in caplog.text
