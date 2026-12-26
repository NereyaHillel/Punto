"""Real first/last walks and walking the whole way in a plan (walking-routes design), on
the journeys fixture with OSRM mocked. Near ORIGIN: O1 (40001, 100 m) and O2 (40003,
200 m); near D: D1 (40002, 100 m)."""

from collections.abc import Callable
from datetime import date, datetime

import httpx
import pytest
import respx
from conftest import QuietStride

from transit.journeys.plan import plan_journeys
from transit.journeys.store import JourneyStore
from transit.planner import PlanRequest, Walk, distance_m, walk
from transit.reliability import ReliabilityService
from transit.trip_candidates import TZ, Point, WalkRule
from transit.walking import WalkingClient, walk_from_distance

pytestmark = pytest.mark.anyio

MON = date(2026, 12, 7)
ORIGIN, D = Point(32.0, 34.8), Point(32.1, 34.8)
O2 = 31.998201  # latitude of stop O2 (40003)
OSRM = "http://osrm.test"
RULE = WalkRule(1.3, 5)

type Real = Callable[[Point, Point], float | None]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def store(journeys_engine, journeys_settings):
    s = JourneyStore(journeys_engine, journeys_settings)
    await s.build_now(MON)
    return s


@pytest.fixture
def walking():
    return WalkingClient(base_url=OSRM, timeout_s=2, max_snap_m=75, max_points=1000)


def _points(request: httpx.Request) -> list[Point]:
    return [
        Point(float(c.split(",")[1]), float(c.split(",")[0]))
        for c in request.url.path.split("/")[-1].split(";")
    ]


def osrm(mock: respx.MockRouter, real: Real, route_m: float | None = None):
    """Table answers from `real`; route answers `route_m` metres."""

    def table(request: httpx.Request) -> httpx.Response:
        pts = _points(request)
        src = [int(i) for i in request.url.params["sources"].split(";")]
        dst = [int(i) for i in request.url.params["destinations"].split(";")]
        wp = {"location": [0, 0], "distance": 0.0}
        return httpx.Response(
            200,
            json={
                "code": "Ok",
                "distances": [[real(pts[s], pts[d]) for d in dst] for s in src],
                "sources": [wp for _ in src],
                "destinations": [wp for _ in dst],
            },
        )

    def route(request: httpx.Request) -> httpx.Response:
        a, b = _points(request)
        wp = {"location": [0, 0], "distance": 0.0}
        return httpx.Response(
            200,
            json={
                "code": "Ok",
                "routes": [
                    {
                        "distance": route_m,
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[a.lon, a.lat], [b.lon, b.lat]],
                        },
                    }
                ],
                "waypoints": [wp, wp],
            },
        )

    t = mock.get(url__startswith=f"{OSRM}/table/v1/foot/").mock(side_effect=table)
    r = mock.get(url__startswith=f"{OSRM}/route/v1/foot/").mock(side_effect=route)
    return t, r


def at(hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return datetime(2026, 12, 7, int(h), int(m), tzinfo=TZ)


async def plan(store, engine, settings, walking, origin=ORIGIN, destination=D, radius=500):
    req = PlanRequest(origin, destination, at("07:45"), "depart_at", "fastest", radius)
    return await plan_journeys(
        store,
        engine,
        req,
        settings=settings,
        now=at("07:30"),
        stride=QuietStride(),
        reliability=ReliabilityService(engine, settings),
        walking=walking,
    )


def twice(a: Point, b: Point) -> float:
    return 2 * distance_m(a, b)


def board(option) -> Point:
    s = option.journey.legs[0].board.stop
    return Point(s.lat, s.lon)


def alight(option) -> Point:
    s = option.journey.legs[-1].alight.stop
    return Point(s.lat, s.lon)


async def test_access_walk_is_real(store, journeys_engine, journeys_settings, walking):
    with respx.mock as mock:
        osrm(mock, twice)
        got = await plan(store, journeys_engine, journeys_settings, walking)
    assert got.options
    for o in got.options:
        real = walk_from_distance(twice(ORIGIN, board(o)), 5)
        assert o.journey.access == real
        assert (o.journey.legs[0].board.time - o.journey.leave_at).seconds == real.walk_min * 60


async def test_egress_walk_is_real(store, journeys_engine, journeys_settings, walking):
    with respx.mock as mock:
        osrm(mock, twice)
        got = await plan(store, journeys_engine, journeys_settings, walking)
    for o in got.options:
        assert o.journey.egress == walk_from_distance(twice(alight(o), D), 5)


async def test_far_real_walk_drops_the_stop(store, journeys_engine, journeys_settings, walking):
    def o2_far(a: Point, b: Point) -> float:
        return 800.0 if O2 in (a.lat, b.lat) else distance_m(a, b)  # 800 > 1.5 x 500

    with respx.mock as mock:
        osrm(mock, o2_far)
        got = await plan(store, journeys_engine, journeys_settings, walking)
    assert got.options
    assert all(o.journey.legs[0].board.stop.code != 40003 for o in got.options)


async def test_chosen_stop_never_dropped(store, journeys_engine, journeys_settings, walking):
    chosen = Point(O2, 34.8, stop_code=40003)
    with respx.mock as mock:
        osrm(mock, lambda a, b: 1500.0 if a.lat == O2 and b.lat == O2 else distance_m(a, b))
        got = await plan(store, journeys_engine, journeys_settings, walking, origin=chosen)
    assert got.options
    assert {o.journey.legs[0].board.stop.code for o in got.options} == {40003}
    assert all(o.journey.access == walk_from_distance(1500, 5) for o in got.options)


async def test_unanswered_stop_keeps_estimate(store, journeys_engine, journeys_settings, walking):
    with respx.mock as mock:
        osrm(mock, lambda a, b: None if O2 in (a.lat, b.lat) else twice(a, b))
        got = await plan(store, journeys_engine, journeys_settings, walking)
    from_o2 = [o for o in got.options if o.journey.legs[0].board.stop.code == 40003]
    assert from_o2
    assert all(o.journey.access == walk(distance_m(ORIGIN, board(o)), RULE) for o in from_o2)


async def test_walk_direct_is_real(store, journeys_engine, journeys_settings, walking):
    near = Point(32.02, 34.8)  # 2.2 km straight: 2.9 km estimated, 35 min
    with respx.mock as mock:
        osrm(mock, twice, route_m=700)
        got = await plan(store, journeys_engine, journeys_settings, walking, destination=near)
    assert got.walk_direct == walk_from_distance(700, 5) == Walk(700, 9)
    assert got.walk_suggested


async def test_walk_direct_no_route_is_estimate(store, journeys_engine, journeys_settings, walking):
    near = Point(32.02, 34.8)
    with respx.mock as mock:
        osrm(mock, twice)
        mock.get(url__startswith=f"{OSRM}/route/v1/foot/").respond(400, json={"code": "NoRoute"})
        got = await plan(store, journeys_engine, journeys_settings, walking, destination=near)
    assert got.walk_direct == walk(distance_m(ORIGIN, near), RULE)


async def test_walk_direct_over_3km_not_asked(store, journeys_engine, journeys_settings, walking):
    with respx.mock as mock:
        _, route = osrm(mock, twice, route_m=700)
        got = await plan(store, journeys_engine, journeys_settings, walking)
    assert not route.called
    assert got.walk_direct == walk(distance_m(ORIGIN, D), RULE)


async def test_plan_falls_back_when_osrm_times_out(
    store, journeys_engine, journeys_settings, walking, caplog
):
    near = Point(32.02, 34.8)
    with respx.mock as mock:
        mock.get(url__startswith=OSRM).mock(side_effect=httpx.ReadTimeout("slow"))
        got = await plan(store, journeys_engine, journeys_settings, walking)
        short = await plan(store, journeys_engine, journeys_settings, walking, destination=near)
    assert got.options
    for o in got.options:
        assert o.journey.access == walk(distance_m(ORIGIN, board(o)), RULE)
        assert o.journey.egress == walk(distance_m(alight(o), D), RULE)
    assert short.walk_direct == walk(distance_m(ORIGIN, near), RULE)
    assert "walking engine unavailable" in caplog.text


async def test_no_stops_left_after_dropping(store, journeys_engine, journeys_settings, walking):
    with respx.mock as mock:
        osrm(mock, lambda a, b: 5000.0)
        got = await plan(store, journeys_engine, journeys_settings, walking)
    assert got.options == [] and got.empty_reason == "no_stops_near_origin"


def test_v2_api_uses_the_walking_engine(journeys_client):
    journeys_client.app.state.walking = WalkingClient(
        base_url=OSRM, timeout_s=2, max_snap_m=75, max_points=1000
    )
    with respx.mock(assert_all_called=False) as mock:
        table, _ = osrm(mock, twice)
        r = journeys_client.post(
            "/v2/trip-plans",
            json={
                "origin": {"lat": 32.0, "lon": 34.8},
                "destination": {"lat": 32.1, "lon": 34.8},
                "time": "2026-12-07T07:45:00+02:00",
            },
        )
    assert r.status_code == 200, r.text
    assert table.called
    change = next(o for o in r.json()["options"] if o["legs"][0]["board"]["code"] == 40001)
    assert change["access_walk"] == {"walk_m": 200, "walk_min": 3}  # 100 m straight x 2
