"""walking.py against saved OSRM answers (walking-routes design): never the real OSRM."""

import json
from pathlib import Path

import httpx
import pytest
import respx

from transit.planner import Walk
from transit.trip_candidates import Point
from transit.walking import WalkingClient, WalkingUnavailable, WalkRoute, walk_from_distance

pytestmark = pytest.mark.anyio

BASE = "http://osrm.test"
FIXTURES = Path(__file__).parent / "fixtures" / "osrm"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text("utf-8"))


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def client():
    return WalkingClient(base_url=BASE, timeout_s=2, max_snap_m=75, max_points=1000)


A = Point(32.0853, 34.7818)
B = Point(32.0870, 34.7850)
C = Point(32.0900, 34.7900)


@respx.mock
async def test_table_distances_include_snaps(client):
    respx.get(url__startswith=f"{BASE}/table/v1/foot/").respond(
        200, json=fixture("table__three_stops.json")
    )
    got = await client.table([A], [A, B, C])
    assert got == [[pytest.approx(5.0), pytest.approx(412.0 + 2.5 + 4.0), None]]


@respx.mock
async def test_table_far_snap_is_none(client):
    respx.get(url__startswith=f"{BASE}/table/v1/foot/").respond(
        200, json=fixture("table__far_snap.json")
    )
    got = await client.table([A], [A, B, C])
    assert got[0][1] is None  # snapped 120 m away: a fenced yard, not a walk
    assert got[0][2] == pytest.approx(525.0)


@respx.mock
async def test_table_url_is_lon_lat_with_sources_and_destinations(client):
    route = respx.get(url__startswith=f"{BASE}/table/v1/foot/").respond(
        200, json=fixture("table__three_stops.json")
    )
    await client.table([A], [A, B, C])
    url = route.calls.last.request.url
    assert url.path == "/table/v1/foot/34.7818,32.0853;34.7818,32.0853;34.785,32.087;34.79,32.09"
    assert url.params["sources"] == "0"
    assert url.params["destinations"] == "1;2;3"
    assert url.params["annotations"] == "distance"


def _echo_table(request: httpx.Request) -> httpx.Response:
    """A table answer for any request: distance = 100 x (source n) + destination n."""
    coords = request.url.path.split("/")[-1].split(";")
    sources = [int(i) for i in request.url.params["sources"].split(";")]
    dests = [int(i) for i in request.url.params["destinations"].split(";")]

    def n(i: int) -> int:  # the point's own number, carried in its longitude's last digits
        return round(float(coords[i].split(",")[0]) * 1000) % 1000

    waypoint = {"location": [0, 0], "distance": 0.0}
    return httpx.Response(
        200,
        json={
            "code": "Ok",
            "distances": [[100.0 * n(s) + n(d) for d in dests] for s in sources],
            "sources": [waypoint for _ in sources],
            "destinations": [waypoint for _ in dests],
        },
    )


@respx.mock
async def test_table_splits_over_max_points():
    small = WalkingClient(base_url=BASE, timeout_s=2, max_snap_m=75, max_points=3)
    route = respx.get(url__startswith=f"{BASE}/table/v1/foot/").mock(side_effect=_echo_table)
    sources = [Point(32.0, 34.001), Point(32.0, 34.002)]
    dests = [Point(32.0, 34.0 + k / 1000) for k in (5, 6, 7, 8)]
    got = await small.table(sources, dests)
    assert got == [[105, 106, 107, 108], [205, 206, 207, 208]]
    assert route.call_count > 1
    for call in route.calls:
        assert len(call.request.url.path.split("/")[-1].split(";")) <= 3


@respx.mock
async def test_route_points_are_lat_lon(client):
    route = respx.get(url__startswith=f"{BASE}/route/v1/foot/").respond(
        200, json=fixture("route__ok.json")
    )
    got = await client.route(A, B)
    assert got == WalkRoute(
        distance_m=pytest.approx(812.4 + 3.1 + 2.0),
        points=[(32.0853, 34.7818), (32.0862, 34.7831), (32.087, 34.785)],
    )
    url = route.calls.last.request.url
    assert url.path == "/route/v1/foot/34.7818,32.0853;34.785,32.087"
    assert url.params["overview"] == "full"
    assert url.params["geometries"] == "geojson"


@respx.mock
async def test_route_far_snap_is_none(client):
    answer = fixture("route__ok.json")
    answer["waypoints"][1]["distance"] = 200.0
    respx.get(url__startswith=f"{BASE}/route/v1/foot/").respond(200, json=answer)
    assert await client.route(A, B) is None


@respx.mock
async def test_route_no_route_is_none(client):
    respx.get(url__startswith=f"{BASE}/route/v1/foot/").respond(
        400, json=fixture("route__no_route.json")
    )
    assert await client.route(A, B) is None


@respx.mock
async def test_table_no_route_code_is_unavailable(client):
    respx.get(url__startswith=f"{BASE}/table/v1/foot/").respond(400, json={"code": "NoTable"})
    with pytest.raises(WalkingUnavailable):
        await client.table([A], [B])


@pytest.mark.parametrize(
    "fail",
    [
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("down"),
        httpx.Response(503),
        httpx.Response(400, json={"code": "InvalidQuery"}),
        httpx.Response(200, text="not json"),
    ],
    ids=["timeout", "connect", "503", "invalid-query", "not-json"],
)
@respx.mock
async def test_failures_raise_unavailable(client, fail):
    for kind in ("route", "table"):
        mock = respx.get(url__startswith=f"{BASE}/{kind}/v1/foot/")
        if isinstance(fail, Exception):
            mock.mock(side_effect=fail)
        else:
            mock.mock(return_value=fail)
    with pytest.raises(WalkingUnavailable):
        await client.route(A, B)
    with pytest.raises(WalkingUnavailable):
        await client.table([A], [B])


async def test_empty_table_asks_nothing(client):
    assert await client.table([], [A]) == []
    assert await client.table([A], []) == [[]]


async def test_from_settings_and_close():
    from transit.settings import Settings

    c = WalkingClient.from_settings(Settings(_env_file=None))
    await c.aclose()


def test_walk_from_distance():
    assert walk_from_distance(412.0, 5) == Walk(412, 5)
    assert walk_from_distance(0.0, 5) == Walk(0, 0)


@respx.mock
async def test_table_answered_no_route_is_unavailable(client):
    respx.get(url__startswith=f"{BASE}/table/v1/foot/").respond(400, json={"code": "NoRoute"})
    with pytest.raises(WalkingUnavailable):
        await client.table([A], [B])


@respx.mock
async def test_malformed_answers_are_unavailable(client):
    respx.get(url__startswith=f"{BASE}/table/v1/foot/").respond(200, json={"code": "Ok"})
    respx.get(url__startswith=f"{BASE}/route/v1/foot/").respond(
        200, json={"code": "Ok", "routes": []}
    )
    with pytest.raises(WalkingUnavailable):
        await client.table([A], [B])
    with pytest.raises(WalkingUnavailable):
        await client.route(A, B)
