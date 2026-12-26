"""The MCP tools: each answers what its REST endpoint answers, from the same code.
Planner fixture, clock fixed at Monday 2026-12-07 07:30 unless a test sets it."""

from datetime import datetime
from urllib.parse import quote

import pytest
import respx
from conftest import PLANNER_NOW
from mcp_helpers import answer, error, list_tools
from test_arrivals_api import at, ride
from test_places_api import FIXTURE, NOMINATIM
from test_problems import assert_problem

from transit.answers import WalkOut
from transit.trip_candidates import TZ

MCP_HEADERS = {"Host": "127.0.0.1:8001", "Accept": "application/json, text/event-stream"}
ORIGIN, DEST = {"lat": 32.0, "lon": 34.8}, {"lat": 32.045, "lon": 34.8}
PLAN = {"origin": ORIGIN, "destination": DEST}


@pytest.fixture
def client(planner_client):
    from datetime import date

    from conftest import PLANNER_TODAY

    planner_client.app.state.now = lambda: datetime(*PLANNER_NOW, tzinfo=TZ)
    planner_client.portal.call(planner_client.app.state.journeys.build_now, date(*PLANNER_TODAY))
    return planner_client


@pytest.fixture
def nominatim():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(NOMINATIM)
        route.respond(200, json=FIXTURE)
        yield route


def test_find_place_matches_rest(client, nominatim):
    got = answer(client, "find_place", {"text": "תחנה א1"})
    assert got == client.get(f"/v1/places?q={quote('תחנה א1')}").json()
    assert {"stop", "place"} <= {item["kind"] for item in got["items"]}


def test_find_place_without_nominatim(client, nominatim):
    nominatim.respond(500)
    got = answer(client, "find_place", {"text": "תחנה א1"})
    assert got["places_unavailable"] is True and got["items"]


@pytest.mark.parametrize("args", [{"text": "a"}, {"text": "תחנה", "near": "0,0"}, {}])
def test_find_place_errors(client, nominatim, args):
    assert error(client, "find_place", args).startswith("VALIDATION: ")


def test_plan_journey_matches_rest_on_the_planner_feed(client):
    args = {**PLAN, "time": "2026-12-07T08:00:00+02:00", "sort": "least_walking"}
    got = answer(client, "plan_journey", args)
    assert got == client.post("/v2/trip-plans", json=args).json()
    assert got["options"]


def test_plan_journey_time_without_offset_is_local(client):
    local = answer(client, "plan_journey", {**PLAN, "time": "2026-12-07T08:00:00"})
    offset = answer(client, "plan_journey", {**PLAN, "time": "2026-12-07T08:00:00+02:00"})
    assert local == offset


@pytest.mark.parametrize(
    "change",
    [
        {"origin": {"lat": 0, "lon": 0}},
        {"origin": {**ORIGIN, "name": "home"}},
        {"time": "tomorrow 8"},
        {"walk_radius_m": 50},
        {"sort": "best"},
        {"arrive_by": True},  # not a parameter: must not be silently ignored
    ],
    ids=["outside-israel", "extra-key", "bad-time", "small-radius", "bad-sort", "unknown-arg"],
)
def test_plan_journey_errors(client, change):
    assert error(client, "plan_journey", {**PLAN, **change}).startswith("VALIDATION: ")


def test_database_down(make_client):
    url = "postgresql+psycopg://punto@127.0.0.1:1/punto_test"
    with make_client(url) as down:
        text = error(down, "next_buses", {"stop_code": 30001, "line_ref": 101})
    assert text == "UNAVAILABLE: Database unavailable"
    assert "psycopg" not in text and "127.0.0.1" not in text


def test_planning_before_the_timetable_is_built(planner_client):
    """The assistant tells riders to wait a minute by these very words (transit_tools.py)."""
    text = error(planner_client, "plan_journey", PLAN)
    assert text == "UNAVAILABLE: journey planner is loading the timetable"


def test_http_endpoint(client):
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    ok = client.post("/mcp", json=request, headers=MCP_HEADERS)
    assert ok.status_code == 200, ok.text
    assert "plan_journey" in {t["name"] for t in ok.json()["result"]["tools"]}
    foreign = client.post("/mcp", json=request, headers={**MCP_HEADERS, "Host": "evil.example"})
    assert foreign.status_code == 421


@pytest.mark.parametrize("path", ["/mcp/nope", "/nope"])
def test_other_paths_are_still_problems(client, path):
    assert_problem(client.get(path), 404, "NOT_FOUND")


@pytest.fixture
def live(arrivals_client, stride):
    """arrivals_client on Friday with one bus of L6a, its tools on the same clock."""
    stride.respond(200, json=[ride("09:15")])
    arrivals_client.stride_route = stride

    def set_now(now):
        arrivals_client.set_now(now)
        arrivals_client.app.state.now = lambda: now

    arrivals_client.at = set_now
    set_now(at(11, "09:30"))
    return arrivals_client


BUSES = {"stop_code": 30001, "line_ref": 106}
TRIP = {"trip_id": "L6a", "service_date": "2026-12-11"}
TRACKING = "/v1/trips/L6a/tracking?service_date=2026-12-11"


def test_tool_list(client):
    tools = {t.name: t for t in list_tools(client)}
    assert set(tools) == {
        "find_place",
        "stop_reliability",
        "next_buses",
        "bus_position",
        "plan_journey",
        "check_journey",
    }
    assert all(t.description and t.output_schema for t in tools.values())
    for name in ("next_buses", "stop_reliability"):
        assert "line_ref" in tools[name].description
        assert "plan_journey" in tools[name].description


def test_next_buses_matches_rest(live):
    got = answer(live, "next_buses", BUSES)
    assert got == live.get("/v1/stops/30001/arrivals?line=106").json()
    assert got["buses"][0]["gps_age_min"] == 15


def test_next_buses_stride_down(live):
    live.stride_route.respond(500)
    assert answer(live, "next_buses", BUSES)["live"] == "unavailable"


def test_next_buses_bus_number_is_not_a_line_ref(live):
    text = error(live, "next_buses", {"stop_code": 30001, "line_ref": 6})
    assert text.startswith("NOT_FOUND: ") and "6" in text and "30001" in text


def test_bus_position(live):
    got = answer(live, "bus_position", TRIP)
    rest = live.get(TRACKING).json()
    assert (got["bus"], got["line"], got["trip"]) == (rest["bus"], rest["line"], rest["trip"])
    assert got["bus"]["source"] == "live"
    assert [s["code"] for s in got["next_stops"]] == [30001, 30005]
    assert got["stops_remaining"] == 2
    assert "stops" not in got


def test_bus_position_next_stops_is_a_setting(live):
    state = live.app.state
    state.settings = state.settings.model_copy(update={"mcp_next_stops": 1})
    live.at(at(11, "08:45"))
    got = answer(live, "bus_position", TRIP)
    assert (len(got["next_stops"]), got["stops_remaining"]) == (1, 4)


@pytest.mark.parametrize(
    ("change", "code"),
    [({"trip_id": "nope"}, "NOT_FOUND: "), ({"service_date": "today"}, "VALIDATION: ")],
)
def test_bus_position_errors(live, change, code):
    assert error(live, "bus_position", {**TRIP, **change}).startswith(code)


def test_stop_reliability(reliability_client):
    client = reliability_client
    client.app.state.now = lambda: datetime(*PLANNER_NOW, tzinfo=TZ)
    args = {"line_ref": 106, "stop_code": 30003, "at": "2026-12-07T09:20:00"}
    got = answer(client, "stop_reliability", args)
    url = "/v1/reliability?line=106&stop=30003&at=2026-12-07T09:20:00"
    assert got == client.get(url).json()
    assert got["status"] == "ready" and got["window"]["from"]


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ({"line_ref": 106, "stop_code": 99999}, "NOT_FOUND: "),
        ({"line_ref": -1, "stop_code": 30003}, "VALIDATION: "),
    ],
)
def test_stop_reliability_errors(reliability_client, args, code):
    assert error(reliability_client, "stop_reliability", args).startswith(code)


def test_unknown_tool(client):
    assert error(client, "drop_tables", {}) == "NOT_FOUND: no such tool"


def test_a_crash_is_not_blamed_on_the_caller(client, monkeypatch, caplog):
    async def broken(*args, **kwargs):
        WalkOut(walk_m="secret-internals", walk_min=1)  # bad data of ours, not theirs

    monkeypatch.setattr("transit.mcp_server.trip_plan_v2", broken)
    assert error(client, "plan_journey", PLAN) == "Error executing tool plan_journey"
    assert "Tool 'plan_journey' raised an unexpected exception" in caplog.text


def test_find_place_lang(client, nominatim):
    answer(client, "find_place", {"text": "Azrieli", "lang": "en"})
    assert nominatim.calls.last.request.url.params["accept-language"] == "en,he"
    text = error(client, "find_place", {"text": "Azrieli", "lang": "fr"})
    assert text.startswith("VALIDATION: ")
