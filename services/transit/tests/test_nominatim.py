import asyncio
import json
from pathlib import Path

import httpx
import pytest
import respx

from transit.nominatim import NamedPlace, NominatimClient, NominatimUnavailable

pytestmark = pytest.mark.anyio

BASE = "https://nominatim.test"
SEARCH = f"{BASE}/search"
FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "nominatim" / "search__azrieli.json").read_text("utf-8")
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        # Records only: time stands still, as in a burst of requests arriving together.
        self.sleeps.append(round(seconds, 3))


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def client(clock):
    return NominatimClient(
        base_url=BASE,
        user_agent="Punto/test",
        timeout_s=5,
        max_wait_s=1,
        cache_hours=24,
        clock=clock,
        sleep=clock.sleep,
    )


@respx.mock
async def test_search_parses_places(client):
    route = respx.get(SEARCH).respond(200, json=FIXTURE)
    places = await client.search("Azrieli")
    assert places[0] == NamedPlace(
        name=FIXTURE[0]["display_name"], category="shop/mall", lat=32.789659, lon=34.9650131
    )
    assert len(places) == 2
    request = route.calls.last.request
    assert request.url.params["countrycodes"] == "il"
    assert request.url.params["format"] == "jsonv2"
    assert request.url.params["q"] == "Azrieli"
    assert request.headers["User-Agent"] == "Punto/test"


@respx.mock
async def test_same_query_cached(client):
    route = respx.get(SEARCH).respond(200, json=FIXTURE)
    await client.search("Azrieli")
    await client.search("  azrieli ")
    assert route.call_count == 1


@respx.mock
async def test_cache_expires(client, clock):
    route = respx.get(SEARCH).respond(200, json=FIXTURE)
    await client.search("Azrieli")
    clock.now += 25 * 3600
    await client.search("Azrieli")
    assert route.call_count == 2


@respx.mock
async def test_rate_limit_waits_one_second(client, clock):
    respx.get(SEARCH).respond(200, json=FIXTURE)
    await client.search("Azrieli")
    await client.search("Dizengoff")
    assert clock.sleeps == [1.0]


@respx.mock
async def test_wait_over_max_skips(client, clock):
    route = respx.get(SEARCH).respond(200, json=FIXTURE)
    await client.search("one")  # slot now; next allowed at +1 s
    clock.sleeps.clear()
    # Two more at the same moment: the next waits 1 s (allowed), the one after 2 s (skipped).
    results = await asyncio.gather(
        client.search("two"), client.search("three"), return_exceptions=True
    )
    assert isinstance(results[1], NominatimUnavailable)
    assert route.call_count == 2


@respx.mock
async def test_500_unavailable(client):
    respx.get(SEARCH).respond(500)
    with pytest.raises(NominatimUnavailable):
        await client.search("Azrieli")


@respx.mock
async def test_timeout_unavailable(client):
    respx.get(SEARCH).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(NominatimUnavailable):
        await client.search("Azrieli")


@respx.mock
@pytest.mark.parametrize("body", [[{"display_name": "x"}], [{"lat": "x", "lon": "1"}], ["x"]])
async def test_malformed_items_skipped(client, body):
    respx.get(SEARCH).respond(200, json=body)
    assert await client.search("Azrieli") == []


@respx.mock
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"error": "Unable to geocode"}),
        httpx.Response(200, text="<html>proxy error</html>"),
    ],
)
async def test_bad_body_unavailable_and_not_cached(client, clock, response):
    # A whole body that is not a JSON list is a failure, not "no places": it must not
    # hide every place for that query for the next 24 h.
    route = respx.get(SEARCH).mock(return_value=response)
    with pytest.raises(NominatimUnavailable):
        await client.search("Azrieli")
    route.mock(return_value=httpx.Response(200, json=FIXTURE))
    clock.now += 2
    assert len(await client.search("Azrieli")) == 2


@respx.mock
async def test_cache_drops_the_oldest_query_when_full(client, clock, monkeypatch):
    monkeypatch.setattr("transit.nominatim.CACHE_MAX_ENTRIES", 1)
    route = respx.get(SEARCH).respond(200, json=FIXTURE)
    for query in ("first", "second", "first"):
        await client.search(query)
        clock.now += 5  # past the one-per-second limit
    assert route.call_count == 3


@respx.mock
async def test_language_order_and_cache_per_language(client, clock):
    route = respx.get(SEARCH).respond(200, json=FIXTURE)
    await client.search("Azrieli")
    assert route.calls.last.request.url.params["accept-language"] == "he,en"
    clock.now += 5
    await client.search("Azrieli", "en")
    assert route.calls.last.request.url.params["accept-language"] == "en,he"
    assert route.call_count == 2
