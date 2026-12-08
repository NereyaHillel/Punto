"""stride.stop_history: the three-call recipe. Nothing here calls Stride; the rows in
siri_ride_stops__line2444_stop21426 were recorded once (line 40, 2026-12-02..03)."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx

from transit import stride as stride_module
from transit.stride import StrideClient, StrideUnavailable

pytestmark = pytest.mark.anyio

BASE = "https://stride.test"
STOPS, RIDES, RIDE_STOPS = (
    f"{BASE}/siri_stops/list",
    f"{BASE}/siri_rides/list",
    f"{BASE}/siri_ride_stops/list",
)
ROWS = json.loads(
    (
        Path(__file__).parent / "fixtures" / "stride" / "siri_ride_stops__line2444_stop21426.json"
    ).read_text("utf-8")
)
SINCE = datetime(2026, 11, 8, tzinfo=UTC)
UNTIL = datetime(2026, 12, 8, tzinfo=UTC)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def make_client(**extra) -> StrideClient:
    return StrideClient(
        base_url=BASE,
        user_agent="Punto/test",
        timeout_s=5,
        cache_seconds=60,
        stale_max_seconds=300,
        lookback_minutes=30,
        **extra,
    )


@pytest.fixture
async def client():
    c = make_client()
    yield c
    await c.aclose()


@pytest.fixture
def api():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(STOPS, name="stops").respond(200, json=[{"id": 879, "code": 21426}])
        mock.get(RIDES, name="rides").respond(200, json=[{"id": 1}, {"id": 2}])
        mock.get(RIDE_STOPS, name="ride_stops").respond(200, json=ROWS)
        yield mock


async def history(client):
    return await client.stop_history(2444, 21426, SINCE, UNTIL)


async def test_parses_recorded_rows(client, api):
    passages = await history(client)
    assert len(passages) == len(ROWS) == 6
    first = passages[0]
    assert (first.ride_id, first.order, first.distance_m) == (155788762, 18, 47)
    assert first.scheduled_start == datetime(2026, 12, 3, 12, 30, tzinfo=UTC)
    assert first.planned_arrival == datetime(2026, 12, 3, 12, 51, 28, tzinfo=UTC)
    assert first.observed_at == datetime(2026, 12, 3, 13, 5, 9, tzinfo=UTC)
    assert sum(p.planned_arrival is None for p in passages) == 1
    assert sum(p.observed_at is None for p in passages) == 1


async def test_the_three_requests(client, api):
    await history(client)
    assert api["stops"].calls.last.request.url.params["codes"] == "21426"
    rides = api["rides"].calls.last.request.url.params
    assert rides["siri_route__line_refs"] == "2444"
    assert rides["scheduled_start_time_from"] == "2026-11-08T00:00:00+00:00"
    assert rides["scheduled_start_time_to"] == "2026-12-08T00:00:00+00:00"
    assert (rides["order_by"], rides["limit"], rides["offset"]) == ("id asc", "15000", "0")
    stops = api["ride_stops"].calls.last.request.url.params
    assert (stops["siri_stop_ids"], stops["siri_ride_ids"]) == ("879", "1,2")
    assert stops["limit"] == "15000"


async def test_batches_of_batch_size(api):
    api["rides"].respond(200, json=[{"id": i} for i in range(1, 6)])
    client = make_client(batch_size=2)
    await history(client)
    asked = [c.request.url.params["siri_ride_ids"] for c in api["ride_stops"].calls]
    assert sorted(asked) == ["1,2", "3,4", "5"]
    await client.aclose()


async def test_ride_pages_followed(client, api, monkeypatch):
    monkeypatch.setattr(stride_module, "PAGE_LIMIT", 2)
    api["rides"].mock(
        side_effect=[
            httpx.Response(200, json=[{"id": 1}, {"id": 2}]),
            httpx.Response(200, json=[{"id": 3}]),
        ]
    )
    await history(client)
    assert [c.request.url.params["offset"] for c in api["rides"].calls] == ["0", "2"]
    assert api["ride_stops"].calls.last.request.url.params["siri_ride_ids"] == "1,2,3"


async def test_parallel_bounded(api):
    api["rides"].respond(200, json=[{"id": i} for i in range(1, 7)])
    running, most = 0, 0

    async def slow(request):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.02)
        running -= 1
        return httpx.Response(200, json=[])

    api["ride_stops"].mock(side_effect=slow)
    client = make_client(batch_size=1, parallel=2)
    await history(client)
    assert (api["ride_stops"].call_count, most) == (6, 2)
    await client.aclose()


async def test_stop_id_asked_once(client, api):
    await history(client)
    await history(client)
    assert api["stops"].call_count == 1


async def test_unknown_stop_is_empty(client, api):
    api["stops"].respond(200, json=[])
    assert await history(client) == []
    assert api["rides"].call_count == 0


async def test_no_rides_is_empty(client, api):
    api["rides"].respond(200, json=[])
    assert await history(client) == []
    assert api["ride_stops"].call_count == 0


async def test_statement_timeout_not_retried(client, api):
    api["ride_stops"].respond(500, text="canceling statement due to statement timeout")
    with pytest.raises(StrideUnavailable):
        await history(client)
    assert api["ride_stops"].call_count == 1


async def test_retries_once_on_503(client, api):
    api["rides"].mock(side_effect=[httpx.Response(503), httpx.Response(200, json=[{"id": 1}])])
    assert len(await history(client)) == 6
    assert api["rides"].call_count == 2


async def test_row_without_identity_skipped(client, api):
    broken = dict(ROWS[0], order=None)
    api["ride_stops"].respond(200, json=[broken, ROWS[1]])
    assert len(await history(client)) == 1


@pytest.mark.parametrize(
    "failure",
    [
        {"side_effect": httpx.ConnectError("refused")},
        {"return_value": httpx.Response(200, text="<html>")},
        {"return_value": httpx.Response(200, json={"detail": "nope"})},
    ],
    ids=["connect-error", "not-json", "not-a-list"],
)
async def test_broken_answer_is_unavailable(client, api, failure):
    api["rides"].mock(**failure)
    with pytest.raises(StrideUnavailable):
        await history(client)


async def test_unreadable_optional_field_is_none(client, api):
    field = "nearest_siri_vehicle_location__distance_from_siri_ride_stop_meters"
    api["ride_stops"].respond(200, json=[{**ROWS[0], field: "far"}])
    [passage] = await history(client)
    assert passage.distance_m is None
