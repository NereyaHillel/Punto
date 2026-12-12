"""GET /v1/walk-paths (walking-routes design): a walk's real path for the map, OSRM mocked
(tests point OSRM_URL at http://osrm.invalid)."""

import json
from pathlib import Path

import httpx
import pytest
import respx
from test_problems import assert_problem

ROUTE = "http://osrm.invalid/route/v1/foot/"
FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "osrm" / "route__ok.json").read_text("utf-8")
)
A, B = "32.0853,34.7818", "32.087,34.785"


@pytest.fixture
def client(timetable_db, make_client):
    with make_client(timetable_db) as c:
        yield c


def get(client, frm=A, to=B):
    return client.get("/v1/walk-paths", params={"from": frm, "to": to})


def test_route(client):
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=ROUTE).respond(200, json=FIXTURE)
        r = get(client)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "source": "route",
        "distance_m": 818,  # 812.4 + the walks to the network at both ends (3.1 + 2.0)
        "points": [[32.0853, 34.7818], [32.0862, 34.7831], [32.087, 34.785]],
    }


def test_straight_when_osrm_down(client):
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=ROUTE).respond(503)
        r = get(client)
    body = r.json()
    assert r.status_code == 200
    assert body["source"] == "straight"
    assert body["points"] == [[32.0853, 34.7818], [32.087, 34.785]]
    assert 450 < body["distance_m"] < 475  # ~356 m straight x 1.3


def test_straight_when_no_route(client):
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=ROUTE).respond(400, json={"code": "NoRoute"})
        assert get(client).json()["source"] == "straight"


@pytest.mark.parametrize(
    ("frm", "to"),
    [("40.7,-74.0", B), (A, "51.5,-0.1")],
    ids=["from-abroad", "to-abroad"],
)
def test_outside_israel_is_422(client, frm, to):
    assert_problem(get(client, frm, to), 422, "VALIDATION")


def test_over_3km_is_422(client):
    assert_problem(get(client, A, "32.12,34.7818"), 422, "VALIDATION")  # ~3.9 km


@pytest.mark.parametrize("bad", ["", "32.08", "a,b", "32.08,34.78,1"])
def test_malformed_point_is_422(client, bad):
    assert_problem(get(client, bad, B), 422, "VALIDATION")


def test_cached(client):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(url__startswith=ROUTE).respond(200, json=FIXTURE)
        get(client)
        assert get(client, "32.085300001,34.7818", B).json()["source"] == "route"
    assert route.call_count == 1


def test_straight_not_cached(client):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(url__startswith=ROUTE)
        route.mock(return_value=httpx.Response(503))
        assert get(client).json()["source"] == "straight"
        route.mock(return_value=httpx.Response(200, json=FIXTURE))
        assert get(client).json()["source"] == "route"


@pytest.mark.anyio
async def test_cache_expires_and_keeps_the_newest():
    from transit.settings import Settings
    from transit.trip_candidates import Point
    from transit.walk_paths import WalkPaths
    from transit.walking import WalkRoute

    class Fake:
        calls = 0

        async def route(self, a, b):
            Fake.calls += 1
            return WalkRoute(100.0, [(a.lat, a.lon), (b.lat, b.lon)])

    now = [0.0]
    settings = Settings(_env_file=None, walk_paths_cache_entries=2, walk_paths_cache_hours=1)
    paths = WalkPaths(Fake(), settings, clock=lambda: now[0])
    p = [Point(32.0 + k / 100, 34.8) for k in range(4)]
    await paths.get(p[0], p[1])
    await paths.get(p[0], p[1])
    assert Fake.calls == 1
    now[0] = 3601
    await paths.get(p[0], p[1])
    assert Fake.calls == 2  # an hour old: asked again
    await paths.get(p[1], p[2])
    await paths.get(p[2], p[3])  # a third entry pushes out the oldest
    await paths.get(p[0], p[1])
    assert Fake.calls == 5


@pytest.fixture
def anyio_backend():
    return "asyncio"
