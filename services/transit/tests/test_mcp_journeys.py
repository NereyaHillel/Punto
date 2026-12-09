"""MCP tools for trips with changes (transfers design §8): plan_journey and
check_journey give the same answers as their REST endpoints."""

from mcp_helpers import answer, error, list_tools
from test_journey_checks_api import LEGS, bus, fake_arrivals

from transit.journeys import check as check_module

PLAN = {
    "origin": {"lat": 32.0, "lon": 34.8},
    "destination": {"lat": 32.1, "lon": 34.8},
    "time": "2026-12-07T07:45:00+02:00",
}


def test_plan_journey_matches_rest(journeys_client):
    got = answer(journeys_client, "plan_journey", PLAN)
    assert got == journeys_client.post("/v2/trip-plans", json=PLAN).json()
    assert any(len(o["legs"]) == 2 for o in got["options"])


def test_plan_journey_errors(journeys_client):
    assert error(journeys_client, "plan_journey", {**PLAN, "sort": "best"}).startswith(
        "VALIDATION: "
    )
    far = {**PLAN, "origin": {"lat": 0, "lon": 0}}
    assert error(journeys_client, "plan_journey", far).startswith("VALIDATION: ")


def test_check_journey_matches_rest(journeys_client, monkeypatch):
    live = {
        1021: ([bus("T21a", "08:00", 2, 3)], []),
        1022: ([bus("T22b", "08:32", None, None)], []),
    }
    monkeypatch.setattr(check_module, "arrivals", fake_arrivals(live))
    got = answer(journeys_client, "check_journey", {"legs": LEGS})
    assert got == journeys_client.post("/v1/journey-checks", json={"legs": LEGS}).json()
    assert got["connections"][0]["slack_min"] == 3


def test_check_journey_errors(journeys_client, monkeypatch):
    monkeypatch.setattr(check_module, "arrivals", fake_arrivals({}))
    unknown = [{**LEGS[0], "trip_id": "nope"}]
    assert error(journeys_client, "check_journey", {"legs": unknown}).startswith("NOT_FOUND: ")
    assert error(journeys_client, "check_journey", {"legs": LEGS * 2}).startswith("VALIDATION: ")


def test_descriptions_say_where_the_numbers_are(journeys_client):
    tools = {t.name: t for t in list_tools(journeys_client)}
    for name in ("plan_journey", "check_journey"):
        text = tools[name].description
        assert all(word in text for word in ("trust", "trust_reason", "risk", "fallback_min"))
    assert "plan_journey" in tools["check_journey"].description
