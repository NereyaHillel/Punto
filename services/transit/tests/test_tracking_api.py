"""GET /v1/trips/{id}/tracking on the planner fixture, Stride mocked.

Friday's loop L6a (line_ref 106): B1 30002 09:00 -> A2 30003 09:20 -> A1 30001 09:40
-> FAR 30005 09:50. Without a road shape the line is straight between the stops."""

from datetime import date

import pytest
from conftest import PLANNER_TODAY, road_feed
from test_arrivals_api import at, only_bus, ride, store_medians
from test_arrivals_api import get as card
from test_problems import assert_problem

from transit.timetable import load

URL = "/v1/trips/L6a/tracking?service_date=2026-12-11"


def get(client, now, url=URL) -> dict:
    client.set_now(now)
    r = client.get(url)
    assert r.status_code == 200, r.text
    return r.json()


def where(bus) -> tuple[float, float]:
    return bus["lat"], bus["lon"]


def test_live_bus(arrivals_client, stride):
    stride.respond(200, json=[ride("09:15")])
    body = get(arrivals_client, at(11, "09:30"))
    assert body["trip"] == {"id": "L6a", "service_date": "2026-12-11"}
    assert body["line"] == {"line_ref": 106, "short_name": "6", "headsign": "Loop"}
    assert (body["live"], body["as_of"]) == ("ok", "2026-12-11T09:30:00+02:00")
    bus = body["bus"]
    assert (bus["source"], bus["state"], bus["delay_min"], bus["gps_age_min"]) == (
        "live",
        "on_route",
        5,
        15,
    )
    assert bus["last_seen"] == {"lat": 32.0216, "lon": 34.8, "at": "2026-12-11T09:15:00+02:00"}
    assert where(bus) == pytest.approx((32.033975, 34.8), abs=1e-5)
    stops = body["stops"]
    assert [s["code"] for s in stops] == [30002, 30003, 30001, 30005]
    assert [s["scheduled_at"][11:16] for s in stops] == ["09:00", "09:20", "09:40", "09:50"]
    assert [s["expected_at"][11:16] for s in stops] == ["09:05", "09:25", "09:45", "09:55"]
    assert [s["passed"] for s in stops] == [True, True, False, False]
    assert stops[0]["name_he"] == "תחנה ב1" and stops[0]["lat"] == 31.9991


def test_stops_ahead_expect_the_usual_delay(arrivals_client, stride, planner_db):
    store_medians(planner_db, {30003: 0, 30001: 240, 30005: 480})
    stride.respond(200, json=[ride("09:15")])
    body = get(arrivals_client, at(11, "09:25"))
    assert body["bus"]["delay_min"] == 5  # now
    expected = [s["expected_at"][11:16] for s in body["stops"]]
    assert expected == ["09:05", "09:25", "09:48", "10:01"]
    assert only_bus(card(arrivals_client, at(11, "09:25")))["eta"][11:16] == "09:48"


def test_the_times_never_go_backwards(arrivals_client, stride, planner_db):
    store_medians(planner_db, {30003: 0, 30001: 1200})  # nothing known about the last stop
    stride.respond(200, json=[ride("09:15")])
    stops = get(arrivals_client, at(11, "09:25"))["stops"]
    assert [s["expected_at"][11:16] for s in stops[2:]] == ["10:00", "10:00"]


def test_the_bus_is_drawn_by_the_expected_times(arrivals_client, stride, planner_db):
    store_medians(planner_db, {30003: 0, 30001: 240, 30005: 480})
    # Halfway from A2 to A1 at 09:35: 5 minutes late, so due at A1 at 09:46:30.
    stride.respond(200, json=[ride("09:35", lat=32.02385)])
    before = get(arrivals_client, at(11, "09:46"))
    a1 = before["stops"][2]
    assert a1["expected_at"][11:19] == "09:46:30" and not a1["passed"]
    assert before["bus"]["lat"] > a1["lat"]  # still on its way there, from the north
    after = get(arrivals_client, at(11, "09:47"))
    assert after["stops"][2]["passed"] and after["bus"]["lon"] > a1["lon"]


def test_the_bus_is_never_drawn_behind_its_gps(arrivals_client, stride, planner_db):
    store_medians(planner_db, {30003: 0, 30001: 240, 30005: 480})
    stride.respond(200, json=[ride("09:35", lat=32.02385)])
    bus = get(arrivals_client, at(11, "09:35"))["bus"]
    assert where(bus) == pytest.approx((32.02385, 34.8), abs=1e-5)


def test_schedule_only_bus_is_estimated(arrivals_client, stride):
    bus = get(arrivals_client, at(11, "09:10"))["bus"]
    assert (bus["source"], bus["state"]) == ("estimated", "on_route")
    assert (bus["delay_min"], bus["gps_age_min"], bus["last_seen"]) == (None, None, None)
    assert where(bus) == pytest.approx((32.0216, 34.8), abs=1e-5)


def test_bus_follows_the_road(road_client, stride):
    bus = get(road_client, at(11, "09:10"))["bus"]
    assert where(bus) == pytest.approx((32.0214, 34.8094), abs=5e-4)


def test_stride_down(arrivals_client, stride):
    stride.respond(500)
    body = get(arrivals_client, at(11, "09:10"))
    assert (body["live"], body["bus"]["source"]) == ("unavailable", "estimated")


@pytest.mark.parametrize(
    "row",
    [ride("08:59"), ride("09:15", lon=34.9)],  # 31 min old; far off the route
    ids=["stale", "off-route"],
)
def test_unbelievable_gps_ignored(arrivals_client, stride, row):
    stride.respond(200, json=[row])
    assert get(arrivals_client, at(11, "09:30"))["bus"]["source"] == "estimated"


def test_not_started_and_finished(arrivals_client, stride):
    body = get(arrivals_client, at(11, "08:45"))
    assert body["bus"]["state"] == "not_started"
    assert where(body["bus"]) == pytest.approx((31.9991, 34.8), abs=1e-5)
    assert not any(s["passed"] for s in body["stops"])
    body = get(arrivals_client, at(11, "10:00"))
    assert body["bus"]["state"] == "finished"
    assert where(body["bus"]) == pytest.approx((32.0, 34.8074), abs=1e-5)
    assert all(s["passed"] for s in body["stops"])


def test_after_midnight(arrivals_client, stride):
    url = "/v1/trips/L2n/tracking?service_date=2026-12-07"
    body = get(arrivals_client, at(8, "00:50"), url)
    assert body["bus"]["state"] == "on_route"
    assert body["stops"][0]["passed"] is True
    assert body["stops"][0]["scheduled_at"] == "2026-12-08T00:40:00+02:00"


@pytest.mark.parametrize(
    "url",
    [
        "/v1/trips/nope/tracking?service_date=2026-12-11",
        "/v1/trips/L6a/tracking?service_date=2026-12-07",  # Fridays only
        "/v1/trips/L6a%00/tracking?service_date=2026-12-11",
    ],
)
def test_not_found(arrivals_client, stride, url):
    assert_problem(arrivals_client.get(url), 404, "NOT_FOUND")


@pytest.mark.parametrize("query", ["", "?service_date=tomorrow"])
def test_validation(arrivals_client, stride, query):
    assert_problem(arrivals_client.get(f"/v1/trips/L6a/tracking{query}"), 422, "VALIDATION")


def test_stride_only_asked_while_the_trip_could_run(arrivals_client, stride):
    assert get(arrivals_client, at(11, "06:00"))["live"] == "ok"
    assert stride.call_count == 0
    get(arrivals_client, at(11, "08:35"))
    assert stride.call_count == 1


def test_shape_endpoint(road_client):
    body = road_client.get("/v1/trips/L6a/shape").json()
    assert (body["trip"], body["source"]) == ({"id": "L6a"}, "road")
    assert [32.02, 34.81] in [[round(a, 4), round(b, 4)] for a, b in body["points"]]


def test_shape_without_a_road(arrivals_client):
    body = arrivals_client.get("/v1/trips/L6a/shape").json()
    assert body["source"] == "stops"
    assert body["points"][0] == [31.9991, 34.8]


@pytest.mark.parametrize("trip", ["nope", "L6a%00"])
def test_shape_unknown_trip(arrivals_client, trip):
    assert_problem(arrivals_client.get(f"/v1/trips/{trip}/shape"), 404, "NOT_FOUND")


def test_reloaded_timetable_gives_the_new_line(arrivals_client, timetable_db, tmp_path):
    assert arrivals_client.get("/v1/trips/L6a/shape").json()["source"] == "stops"
    load(timetable_db, road_feed(tmp_path), today=date(*PLANNER_TODAY))
    assert arrivals_client.get("/v1/trips/L6a/shape").json()["source"] == "road"


def test_shape_from_to(road_client, stride):
    full = road_client.get("/v1/trips/L6a/shape").json()["points"]
    cut = road_client.get("/v1/trips/L6a/shape?from=1&to=2").json()["points"]
    # The bus stands on stop 1 at 09:20 and on stop 2 at 09:40: the cut's ends.
    assert cut[0] == pytest.approx(where(get(road_client, at(11, "09:20"))["bus"]), abs=1e-6)
    assert cut[-1] == pytest.approx(where(get(road_client, at(11, "09:40"))["bus"]), abs=1e-6)
    assert 2 < len(cut) < len(full)
    assert all(p in full for p in cut[1:-1])
    assert road_client.get("/v1/trips/L6a/shape?from=0&to=3").json()["points"][-1] == full[-1]


@pytest.mark.parametrize(
    "query", ["from=3&to=1", "from=1&to=1", "from=0&to=4", "from=1", "to=2", "from=-1&to=2"]
)
def test_shape_from_to_invalid(road_client, query):
    assert_problem(road_client.get(f"/v1/trips/L6a/shape?{query}"), 422, "VALIDATION")
