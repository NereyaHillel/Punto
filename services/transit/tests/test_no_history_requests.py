"""While a rider waits, nothing asks Stride for history: the figures come from our own
database (ride-history design). The live positions endpoint is the only one called."""

from history_helpers import write_history
from test_arrivals_api import at, ride
from test_reliability_service import history_reads, sample


def test_only_live_positions_are_asked_for(arrivals_client, stride, planner_db):
    write_history(planner_db, sample(code=30001), imported_at=at(11, "06:00"))
    stride.respond(200, json=[ride("08:50", lat=31.9991)])
    arrivals_client.set_now(at(11, "08:50"))
    plan = arrivals_client.post(
        "/v2/trip-plans",
        json={
            "origin": {"lat": 31.9991, "lon": 34.8},
            "destination": {"lat": 32.0441, "lon": 34.8},
            "time": "2026-12-11T08:55:00",
            "time_type": "depart_at",
        },
    )
    assert plan.status_code == 200, plan.text
    leg = plan.json()["options"][0]["legs"][0]
    line, stop = leg["line"]["line_ref"], leg["board"]["code"]
    with history_reads(arrivals_client.app.state.engine) as reads:
        card = arrivals_client.get(f"/v1/reliability?line={line}&stop={stop}")
    assert card.json()["status"] == "ready"
    assert reads == []  # in memory since the plan
    check = {
        "trip_id": leg["trip"]["id"],
        "service_date": leg["trip"]["service_date"],
        "line_ref": line,
        "board_code": stop,
        "alight_code": leg["alight"]["code"],
    }
    r = arrivals_client.post("/v1/journey-checks", json={"legs": [check], "open": True})
    assert r.status_code == 200, r.text
    assert arrivals_client.get(f"/v1/stops/{stop}/arrivals?line={line}").status_code == 200
    # respx refuses any address that isn't mocked, so another Stride call would have failed.
    assert {c.request.url.path for c in stride.calls} == {"/siri_vehicle_locations/list"}
