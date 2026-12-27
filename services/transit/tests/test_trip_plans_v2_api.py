"""POST /v2/trip-plans: trips with changes (transfers design §7) on the journeys fixture."""

from test_problems import assert_problem

BODY = {"origin": {"lat": 32.0, "lon": 34.8}, "destination": {"lat": 32.1, "lon": 34.8}}


def plan(client, **body):
    return client.post("/v2/trip-plans", json={**BODY, "time": "2026-12-07T07:45:00+02:00", **body})


def lines(option: dict) -> list[str]:
    return [leg["line"]["short_name"] for leg in option["legs"]]


def test_v2_answer_shape(journeys_client):
    r = plan(journeys_client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["empty_reason"] is None and body["walk_suggested"] is False
    assert body["walk_direct"]["walk_min"] > 0
    change = next(o for o in body["options"] if lines(o) == ["21", "22"])
    assert change["id"] == "T21a@2026-12-07+T22a@2026-12-07"
    assert change["buses"] == 2 and len(change["connections"]) == 1
    leg = change["legs"][0]
    assert leg["board"]["code"] == 40001 and leg["alight"]["code"] == 40010
    assert (leg["board"]["stop_index"], leg["alight"]["stop_index"]) == (0, 1)
    assert leg["trip"] == {"id": "T21a", "service_date": "2026-12-07"}
    assert leg["line"]["line_ref"] == 1021 and leg["source"] == "timetable"
    assert leg["delay_min"] is None and leg["gps_age_min"] is None
    c = change["connections"][0]
    assert c == {
        "walk_m": 0,
        "walk_min": 0,
        "slack_min": 5,
        "risk": "unknown",
        "basis": "default",
        "fallback_min": 12,
    }
    assert change["trust"] == "orange" and change["trust_reason"]["kind"] == "no_history"
    assert change["access_walk"] == {"walk_m": 130, "walk_min": 2}
    assert change["slower_than_walking"] is False


def test_v2_times_are_local_iso(journeys_client):
    option = plan(journeys_client).json()["options"][0]
    assert option["leave_at"].endswith("+02:00")
    assert option["legs"][0]["board"]["time"].endswith("+02:00")


def test_v2_validation(journeys_client):
    assert_problem(plan(journeys_client, sort="x"), 422, "VALIDATION")
    assert_problem(plan(journeys_client, time="2026-12-30T08:00:00+02:00"), 422, "VALIDATION")
    assert_problem(plan(journeys_client, origin={"lat": 40.0, "lon": 34.8}), 422, "VALIDATION")


def test_v2_unavailable_before_build(journeys_db, make_client):
    with make_client(journeys_db) as client:  # no time: now, whatever the real date is
        assert_problem(client.post("/v2/trip-plans", json=BODY), 503, "UNAVAILABLE")


def test_v2_no_service(journeys_client):
    body = plan(journeys_client, time="2026-12-12T10:00:00+02:00").json()
    assert body["options"] == [] and body["empty_reason"] == "no_service"
    assert body["next_departure"]["leave_at"].startswith("2026-12-13")


def test_reason_names_its_stop(journeys_client):
    change = next(o for o in plan(journeys_client).json()["options"] if lines(o) == ["21", "22"])
    reason = change["trust_reason"]
    assert reason["stop_code"] == 40010 and reason["stop_name_he"] == "תחנה X1"  # the change


def test_v1_trip_plans_is_gone(journeys_client):
    assert_problem(journeys_client.post("/v1/trip-plans", json=BODY), 404, "NOT_FOUND")


def test_a_stop_code_boards_only_there(journeys_client):
    r = plan(journeys_client, origin={"lat": 32.0, "lon": 34.8, "stop_code": 40003})
    assert r.status_code == 200, r.text
    options = r.json()["options"]
    assert options
    for o in options:
        assert o["legs"][0]["board"]["code"] == 40003
        # the walk from the point to that stop is still the real one (~200 m x 1.3)
        assert 250 <= o["access_walk"]["walk_m"] <= 270


def test_a_stop_code_destination_gets_off_only_there(journeys_client):
    r = plan(journeys_client, destination={"lat": 32.1, "lon": 34.8, "stop_code": 40002})
    assert r.status_code == 200, r.text
    options = r.json()["options"]
    assert options
    for o in options:
        assert o["legs"][-1]["alight"]["code"] == 40002
        assert 120 <= o["egress_walk"]["walk_m"] <= 140  # ~100 m x 1.3


def test_a_destination_where_nobody_gets_off_uses_the_stops_near_it(journeys_client):
    # Buses only pick up at 40003, like a bus station's platforms. Line 81 lets riders off
    # at 40001, 300 m away.
    r = plan(
        journeys_client,
        origin={"lat": 32.015, "lon": 34.8},
        destination={"lat": 31.998201, "lon": 34.8, "stop_code": 40003},
    )
    assert r.status_code == 200, r.text
    [option] = r.json()["options"]
    assert lines(option) == ["81"] and option["legs"][-1]["alight"]["code"] == 40001
    assert 380 <= option["egress_walk"]["walk_m"] <= 400  # 300 m x 1.3


def test_an_origin_where_nobody_boards_uses_the_stops_near_it(journeys_client):
    # Buses only let riders off at 40013; line 42 leaves from 40014, near it.
    r = plan(journeys_client, origin={"lat": 32.0715, "lon": 34.8, "stop_code": 40013})
    assert r.status_code == 200, r.text
    [option] = r.json()["options"]
    assert lines(option) == ["42"] and option["legs"][0]["board"]["code"] == 40014


def test_unknown_stop_code_is_422(journeys_client):
    r = plan(journeys_client, origin={"lat": 32.0, "lon": 34.8, "stop_code": 99999})
    assert_problem(r, 422, "VALIDATION")
    assert "origin" in r.json()["detail"]


def test_a_stop_code_with_several_platforms_uses_any(journeys_client):
    # 40020 has platforms P-a and P-b; the point is at P-a, line 72 leaves from P-b.
    r = plan(journeys_client, origin={"lat": 32.04, "lon": 34.8, "stop_code": 40020})
    assert r.status_code == 200, r.text
    boards = {o["legs"][0]["board"]["code"] for o in r.json()["options"]}
    assert boards == {40020}
    line72 = next(o for o in r.json()["options"] if lines(o)[0] == "72")
    # boards at P-b, ~60 m from the point: never shown as no walk
    assert line72["access_walk"]["walk_m"] > 0
