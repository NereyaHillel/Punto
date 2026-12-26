"""Stride's bulk call for the nightly history download. Nothing here calls Stride."""

from datetime import UTC, datetime

import httpx
import pytest
import respx

from transit import stride as stride_module
from transit.stride import StrideClient, StrideTooWide, StrideUnavailable

pytestmark = pytest.mark.anyio

BASE = "https://stride.test"
SINCE, UNTIL = datetime(2026, 12, 2, 6, tzinfo=UTC), datetime(2026, 12, 2, 6, 1, tzinfo=UTC)
FIRST, LAST = datetime(2026, 12, 1, 22, tzinfo=UTC), datetime(2026, 12, 2, 6, 16, tzinfo=UTC)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    c = StrideClient(
        base_url=BASE,
        user_agent="Punto/test",
        timeout_s=5,
        cache_seconds=60,
        stale_max_seconds=300,
        lookback_minutes=30,
    )
    yield c
    await c.aclose()


@pytest.fixture
def api():
    with respx.mock() as mock:
        yield mock.get(f"{BASE}/siri_vehicle_locations/list")


def row(**changes):
    return {
        "siri_ride__id": 5,
        "siri_route__line_ref": 7,
        "siri_ride__scheduled_start_time": "2026-12-02T05:30:00+00:00",
        "recorded_at_time": "2026-12-02T06:00:20+00:00",
        "lat": 32.1,
        "lon": 34.8,
    } | changes


async def ask(client):
    return await client.positions_between(SINCE, UNTIL, starting=(FIRST, LAST))


async def test_positions_of_every_bus(client, api):
    broken = [row(siri_route__line_ref=None), row(lat=None), row(recorded_at_time="soon"), {}]
    api.respond(200, json=[row(), *broken])
    start = int(datetime(2026, 12, 2, 5, 30, tzinfo=UTC).timestamp())
    assert await ask(client) == [(5, 7, start, start + 1820, 32.1, 34.8)]
    asked = dict(api.calls.last.request.url.params)
    assert asked == {
        "recorded_at_time_from": "2026-12-02T06:00:00+00:00",
        "recorded_at_time_to": "2026-12-02T06:01:00+00:00",
        "siri_rides__scheduled_start_time_from": "2026-12-01T22:00:00+00:00",
        "siri_rides__scheduled_start_time_to": "2026-12-02T06:16:00+00:00",
        "limit": "15000",
    }


async def test_a_statement_timeout_is_too_wide_and_not_retried(client, api):
    api.respond(500, text="QueryCanceled: canceling statement due to timeout")
    with pytest.raises(StrideTooWide):
        await ask(client)
    assert api.call_count == 1


async def test_a_full_page_is_too_wide(client, api, monkeypatch):
    monkeypatch.setattr(stride_module, "PAGE_LIMIT", 2)
    api.respond(200, json=[row(), row()])
    with pytest.raises(StrideTooWide):
        await ask(client)


async def test_another_failure_is_not_too_wide(client, api):
    api.respond(500, text="boom")
    with pytest.raises(StrideUnavailable) as error:
        await ask(client)
    assert not isinstance(error.value, StrideTooWide)


async def test_a_moment_of_trouble_is_tried_once_more(client, api):
    api.side_effect = [httpx.Response(503), httpx.Response(200, json=[row()])]
    assert len(await ask(client)) == 1
    api.side_effect = [httpx.ReadTimeout("slow"), httpx.Response(200, json=[row()])]
    assert len(await ask(client)) == 1


@pytest.mark.parametrize(
    "answer",
    [httpx.ConnectError("down"), httpx.Response(200, text="<html>"), httpx.Response(200, json={})],
)
async def test_no_usable_answer_is_unavailable(client, api, answer):
    api.side_effect = [answer, answer]
    with pytest.raises(StrideUnavailable):
        await ask(client)


def test_a_bus_with_an_unreadable_line_is_skipped():
    rows = [row(siri_route__line_ref="seven"), row(siri_ride__id=6)]
    assert list(stride_module._buses(rows, UNTIL)) == [6]
