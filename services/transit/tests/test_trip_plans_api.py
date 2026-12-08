"""POST /v1/trip-plans on the planner fixture (see the step 4 plan's fixture table).
The clock is fixed at Monday 2026-12-07 07:30 local."""

import pytest
from test_problems import assert_problem

ORIGIN = {"lat": 32.0, "lon": 34.8}
DEST = {"lat": 32.045, "lon": 34.8}
DEST2 = {"lat": 32.0054, "lon": 34.8}
MON_8 = "2026-12-07T08:00:00+02:00"


def plan(client, **body) -> dict:
    body = {"origin": ORIGIN, "destination": DEST, **body}
    r = client.post("/v1/trip-plans", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def lines(body: dict) -> list[str]:
    return [o["line"]["short_name"] for o in body["options"]]


def trip_ids(body: dict) -> list[str]:
    return [o["trip"]["id"] for o in body["options"]]


def test_direct(planner_client):
    body = plan(planner_client, time=MON_8)
    assert lines(body) == ["1", "2"]
    line1 = body["options"][0]
    assert line1["line"] == {
        "short_name": "1",
        "line_ref": 101,
        "agency_id": 3,
        "headsign": "North",
    }
    assert line1["trip"] == {"id": "L1a", "service_date": "2026-12-07"}
    assert line1["board"] == {
        "code": 30001,
        "name_he": "תחנה א1",
        "name_en": None,
        "lat": 32.0036,
        "lon": 34.8,
        "time": "2026-12-07T08:10:00+02:00",
        "scheduled_time": "2026-12-07T08:10:00+02:00",
        "walk_m": 520,
        "walk_min": 7,
    }
    assert line1["alight"]["code"] == 30004
    assert line1["alight"]["time"] == "2026-12-07T08:20:00+02:00"
    assert line1["leave_at"] == "2026-12-07T08:03:00+02:00"
    assert line1["arrive_at"] == "2026-12-07T08:27:00+02:00"
    assert (line1["total_min"], line1["walk_m"]) == (24, 1040)
    assert (line1["delay_min"], line1["gps_age_min"]) == (None, None)  # timetable only
    assert body["walk_direct"] == {"walk_m": 6505, "walk_min": 79}
    assert body["empty_reason"] is None and body["next_departure"] is None


def test_least_walking(planner_client):
    assert lines(plan(planner_client, time=MON_8, sort="least_walking")) == ["2", "1"]


def test_arrive_by(planner_client):
    body = plan(planner_client, time="2026-12-07T09:00:00+02:00", time_type="arrive_by")
    assert lines(body) == ["1", "2"]
    assert trip_ids(body) == ["L1b", "L2a"]  # L2b arrives 09:00 + 2 min walk
    assert body["options"][0]["leave_at"] == "2026-12-07T08:33:00+02:00"


def test_arrive_by_least_walking(planner_client):
    body = plan(
        planner_client,
        time="2026-12-07T09:00:00+02:00",
        time_type="arrive_by",
        sort="least_walking",
    )
    assert lines(body) == ["2", "1"]


def test_unreachable_bus_dropped(planner_client):
    body = plan(planner_client, time="2026-12-07T08:05:00+02:00")
    assert lines(body) == ["1", "2"]
    assert trip_ids(body) == ["L1x", "L2b"]
    assert body["options"][0]["line"]["line_ref"] == 111


@pytest.mark.parametrize(
    ("radius", "expected"), [(300, ["2"]), (None, ["1", "2"]), (800, ["1", "2", "4"])]
)
def test_walk_radius(planner_client, radius, expected):
    extra = {} if radius is None else {"walk_radius_m": radius}
    assert lines(plan(planner_client, time=MON_8, **extra)) == expected


def test_past_midnight(planner_client):
    body = plan(planner_client, time="2026-12-08T00:30:00+02:00")
    assert lines(body) == ["2"]
    assert body["options"][0]["trip"] == {"id": "L2n", "service_date": "2026-12-07"}
    assert body["options"][0]["board"]["time"] == "2026-12-08T00:40:00+02:00"


def test_no_service_night(planner_client):
    body = plan(planner_client, time="2026-12-07T23:00:00+02:00")
    assert body["options"] == []
    assert body["empty_reason"] == "no_service"
    assert body["next_departure"]["board"]["time"] == "2026-12-08T00:40:00+02:00"
    assert body["next_departure"]["line"]["short_name"] == "2"


def test_no_service_shabbat(planner_client):
    body = plan(planner_client, time="2026-12-12T09:30:00+02:00")
    assert body["options"] == [] and body["empty_reason"] == "no_service"
    assert body["next_departure"]["board"]["time"] == "2026-12-13T08:05:00+02:00"


def test_all_uncatchable(planner_client):
    body = plan(planner_client, time="2026-12-07T08:34:00+02:00", walk_radius_m=300)
    assert body["options"] == [] and body["empty_reason"] == "no_service"
    assert body["next_departure"]["trip"]["id"] == "L2n"


def test_no_route(planner_client):
    body = plan(planner_client, time=MON_8, origin={"lat": 32.1, "lon": 34.9})
    assert body["empty_reason"] == "no_route" and body["next_departure"] is None


def test_no_stops_near(planner_client):
    nowhere = {"lat": 31.5, "lon": 35.0}
    assert plan(planner_client, time=MON_8, origin=nowhere)["empty_reason"] == (
        "no_stops_near_origin"
    )
    assert plan(planner_client, time=MON_8, destination=nowhere)["empty_reason"] == (
        "no_stops_near_destination"
    )


def test_walk_faster(planner_client):
    body = plan(planner_client, time=MON_8, destination=DEST2)
    assert body["options"] == [] and body["empty_reason"] == "walk_faster"
    assert body["walk_direct"] == {"walk_m": 781, "walk_min": 10}


def test_same_point(planner_client):
    # Friday's loop L6a (B1 -> A2 -> A1) rides "from O to O", but no ride beats a
    # 0-minute walk: never offered, not even as the next departure.
    body = plan(planner_client, time=MON_8, destination=ORIGIN)
    assert body["options"] == [] and body["empty_reason"] == "walk_faster"
    assert body["walk_direct"] == {"walk_m": 0, "walk_min": 0}
    assert body["next_departure"] is None


def test_next_departure_not_slower_than_walking(planner_client):
    # Shabbat, O -> D2: the next bus (L3a Sunday, 12 min door to door) is slower than
    # the 10-minute walk.
    body = plan(planner_client, time="2026-12-12T09:30:00+02:00", destination=DEST2)
    assert body["empty_reason"] == "walk_faster" and body["next_departure"] is None


def test_arrive_by_drops_buses_already_gone(planner_client):
    from datetime import datetime

    from transit.api import get_now
    from transit.trip_candidates import TZ

    planner_client.app.dependency_overrides[get_now] = lambda: datetime(
        2026, 12, 7, 8, 12, tzinfo=TZ
    )
    # By 09:00: L1b (leave 08:33) still works; L2a would have meant leaving at 08:03.
    body = plan(planner_client, time="2026-12-07T09:00:00+02:00", time_type="arrive_by")
    assert trip_ids(body) == ["L1b"]
    # By 08:40: every bus that makes it left before 08:12; the next one is L1x (08:25).
    body = plan(planner_client, time="2026-12-07T08:40:00+02:00", time_type="arrive_by")
    assert body["options"] == [] and body["empty_reason"] == "no_service"
    assert body["next_departure"]["trip"]["id"] == "L1x"


def test_next_departure_radius_capped(planner_client, monkeypatch):
    # A week of departures at every stop within 1500 m times out on the real feed
    # (review I-1): the fallback searches within the default radius (500 m).
    import transit.planner as planner

    seen = []
    real = planner.find_next_departure

    async def spy(conn, **kw):
        seen.append(kw["radius_m"])
        return await real(conn, **kw)

    monkeypatch.setattr(planner, "find_next_departure", spy)
    body = plan(planner_client, time="2026-12-07T23:00:00+02:00", walk_radius_m=1500)
    assert seen == [500] and body["empty_reason"] == "no_service"


def test_default_time_is_now(planner_client):
    assert plan(planner_client)["options"] == plan(planner_client, time=MON_8)["options"]


@pytest.mark.parametrize("time", ["2026-12-07T08:00:00", "2026-12-07T06:00:00Z"])
def test_naive_and_utc_time(planner_client, time):
    assert plan(planner_client, time=time) == plan(planner_client, time=MON_8)


def test_no_timetable(timetable_db, make_client):
    with make_client(timetable_db) as client:
        r = client.post("/v1/trip-plans", json={"origin": ORIGIN, "destination": DEST})
    assert_problem(r, 503, "UNAVAILABLE")


@pytest.mark.parametrize(
    "change",
    [
        {"sort": "slowest"},
        {"time_type": "leave"},
        {"walk_radius_m": 99},
        {"walk_radius_m": 1501},
        {"sort_by": "fastest"},
        {"destination": None},
        {"origin": {"lat": 10, "lon": 10}},
        {"origin": {"lat": 32.0, "lon": 34.8, "alt": 5}},
        {"time": "2026-12-14T07:31:00+02:00"},
        {"time": "2026-12-07T06:29:00+02:00"},
        {"time": "tomorrow"},
    ],
)
def test_validation(planner_client, change):
    body = {"origin": ORIGIN, "destination": DEST, "time": MON_8, **change}
    body = {k: v for k, v in body.items() if v is not None}
    r = planner_client.post("/v1/trip-plans", json=body)
    assert_problem(r, 422, "VALIDATION")


def test_next_departure_may_take_longer_than_other_queries(planner_db, make_client, monkeypatch):
    """The week-ahead search took over the 2 s query limit on a cold real database, so a
    Saturday search answered 503. Here: a 100 ms limit and a search made 300 ms slow."""
    from datetime import datetime

    from conftest import PLANNER_NOW, NoLive
    from sqlalchemy import text

    from transit import db, trip_candidates
    from transit.api import get_now
    from transit.trip_candidates import TZ

    slow = trip_candidates._NEXT.replace(
        "FROM pairs p\n", "FROM pairs p CROSS JOIN (SELECT pg_sleep(0.3)) AS slow\n"
    )
    assert slow != trip_candidates._NEXT
    monkeypatch.setattr(trip_candidates, "_NEXT", slow)
    monkeypatch.setattr(db, "STATEMENT_TIMEOUT_MS", 100)
    with make_client(planner_db) as client:
        client.app.dependency_overrides[get_now] = lambda: datetime(*PLANNER_NOW, tzinfo=TZ)
        client.app.state.stride = NoLive()
        body = plan(client, time="2026-12-07T22:00:00")  # no more buses tonight
        assert body["empty_reason"] == "no_service" and body["next_departure"]

        async def limit():
            async with client.app.state.engine.connect() as conn:
                return (await conn.execute(text("SHOW statement_timeout"))).scalar_one()

        assert client.portal.call(limit) == "100ms"  # the longer limit did not stick
