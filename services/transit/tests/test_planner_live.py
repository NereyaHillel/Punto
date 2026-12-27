"""Trip options follow the live buses (POST /v2/trip-plans: the first bus of each option
is checked live). Planner fixture, Stride mocked per line.

Friday's loop L6a (line_ref 106): B1 09:00 -> A2 09:20 -> A1 09:40 -> FAR 09:50; a point
at lat 32.0216 on its first leg is due there at 09:10. Monday line 2 (102) from B1:
L2a 08:05 and L2b 08:35 to A2 25 minutes later, L2n at 24:40."""

import asyncio
from datetime import date, datetime

import httpx
import pytest
from mcp_helpers import answer, list_tools
from test_arrivals_api import store_medians
from test_reliability_service import history_reads

from transit.live import Located, TripStop
from transit.planner_live import shifted
from transit.trip_candidates import TZ, Candidate, StopPoint

A2 = {"lat": 32.0441, "lon": 34.8}
B1 = {"lat": 31.9991, "lon": 34.8}
FAR = {"lat": 32.0, "lon": 34.8074}
ORIGIN, DEST = {"lat": 32.0, "lon": 34.8}, {"lat": 32.045, "lon": 34.8}
HALFWAY = 32.0216


def at(day: int, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return datetime(2026, 12, day, int(h), int(m), tzinfo=TZ)


def seen(ride, start, recorded, lat=HALFWAY) -> dict:
    return {
        "siri_ride__id": ride,
        "siri_ride__scheduled_start_time": start.isoformat(),
        "recorded_at_time": recorded.isoformat(),
        "lat": lat,
        "lon": 34.8,
    }


def positions(route, by_line: dict[int, list[dict]]) -> None:
    def reply(request):
        line = int(request.url.params["siri_routes__line_ref"])
        return httpx.Response(200, json=by_line.get(line, []))

    route.mock(side_effect=reply)


def plan(client, now, origin=ORIGIN, destination=DEST, **body) -> dict:
    client.set_now(now)
    r = client.post("/v2/trip-plans", json={"origin": origin, "destination": destination, **body})
    assert r.status_code == 200, r.text
    return r.json()


def flat(journey: dict) -> dict:
    """A one-bus journey with its bus's fields at the top, as these tests read them."""
    leg = journey["legs"][0]
    keep = ("line", "trip", "board", "alight", "delay_min", "gps_age_min")
    return {**journey, **{k: leg[k] for k in keep}}


def option(body: dict, line: str) -> dict | None:
    found = (o for o in body["options"] if [g["line"]["short_name"] for g in o["legs"]] == [line])
    journey = next(found, None)
    return flat(journey) if journey else None


def clock(value: str) -> str:
    return value[11:16]


EARLY = {106: [seen(1, at(11, "09:00"), at(11, "09:05"))]}  # 5 min ahead
LATE = {106: [seen(1, at(11, "09:00"), at(11, "09:15"))]}  # 5 min behind


def test_departed_bus_is_replaced(arrivals_client, stride):
    # L2a (08:05 from B1) has left already: L2b (08:35) is offered instead.
    positions(stride, {102: [seen(1, at(7, "08:05"), at(7, "07:58"))]})
    body = plan(arrivals_client, at(7, "08:00"), B1, DEST)
    got = option(body, "2")
    assert got["trip"]["id"] == "L2b" and clock(got["board"]["time"]) == "08:35"
    assert (got["delay_min"], got["gps_age_min"]) == (None, None)


def test_early_bus_shows_the_earlier_time(arrivals_client, stride):
    positions(stride, EARLY)
    got = option(plan(arrivals_client, at(11, "09:08"), A2, FAR), "6")
    assert clock(got["board"]["time"]) == "09:15"
    assert clock(got["board"]["scheduled_time"]) == "09:20"
    assert (got["delay_min"], got["gps_age_min"]) == (-5, 3)
    assert clock(got["alight"]["time"]) == "09:45"
    assert clock(got["alight"]["scheduled_time"]) == "09:50"
    assert clock(got["leave_at"]) <= "09:15"


def test_late_bus_is_still_offered(arrivals_client, stride):
    positions(stride, LATE)
    got = option(plan(arrivals_client, at(11, "09:22"), A2, FAR), "6")
    assert (clock(got["board"]["time"]), got["delay_min"]) == ("09:25", 5)


def test_without_positions_the_passed_time_is_not_offered(arrivals_client, stride):
    assert option(plan(arrivals_client, at(11, "09:22"), A2, FAR), "6") is None


@pytest.mark.parametrize(("late", "offered"), [(True, False), (False, True)])
def test_arrive_by_drops_a_bus_too_late(arrivals_client, stride, late, offered):
    row = seen(1, at(11, "09:00"), at(11, "09:06"), lat=32.00135)  # due there 09:01
    positions(stride, {106: [row]} if late else {})
    body = plan(
        arrivals_client,
        at(11, "09:08"),
        A2,
        FAR,
        time="2026-12-11T09:52:00",
        time_type="arrive_by",
    )
    assert (option(body, "6") is not None) is offered


def test_waiting_at_the_first_stop(arrivals_client, stride):
    positions(stride, {106: [seen(1, at(11, "09:00"), at(11, "09:01"), lat=31.9991)]})
    got = option(plan(arrivals_client, at(11, "09:02"), B1, A2), "6")  # FAR is a short walk
    assert (clock(got["board"]["time"]), got["delay_min"]) == ("09:02", 2)


def test_stale_gps_is_ignored(arrivals_client, stride):
    positions(stride, {106: [seen(1, at(11, "09:00"), at(11, "08:38"))]})
    got = option(plan(arrivals_client, at(11, "09:08"), A2, FAR), "6")
    assert (clock(got["board"]["time"]), got["delay_min"]) == ("09:20", None)


def test_two_trips_of_a_line_each_get_their_own_delay(arrivals_client, stride):
    gone = seen(1, at(7, "08:05"), at(7, "08:25"))
    waiting = seen(2, at(7, "08:35"), at(7, "08:25"), lat=31.9991)
    positions(stride, {102: [gone, waiting]})
    got = option(plan(arrivals_client, at(7, "08:30"), B1, DEST), "2")
    assert (got["trip"]["id"], got["delay_min"], got["gps_age_min"]) == ("L2b", 0, 5)


def test_after_midnight(arrivals_client, stride):
    start = at(8, "00:40")
    positions(stride, {102: [seen(1, start, at(8, "00:36"), lat=31.9991)]})
    got = option(plan(arrivals_client, at(8, "00:38"), B1, DEST), "2")
    assert got["trip"] == {"id": "L2n", "service_date": "2026-12-07"}
    assert (clock(got["board"]["time"]), got["delay_min"]) == ("00:40", 0)


def test_stride_down_gives_the_timetable(arrivals_client, stride):
    stride.respond(500)
    got = option(plan(arrivals_client, at(11, "09:08"), A2, FAR), "6")
    assert (clock(got["board"]["time"]), got["delay_min"]) == ("09:20", None)


def test_slow_stride_does_not_hold_up_the_plan(arrivals_client, stride):
    async def slow(request):
        await asyncio.sleep(0.5)
        return httpx.Response(200, json=EARLY[106])

    stride.mock(side_effect=slow)
    state = arrivals_client.app.state
    state.settings = state.settings.model_copy(update={"plan_live_wait_s": 0.1})
    plan(arrivals_client, at(11, "06:00"), A2, FAR)  # warm up the database
    first = option(plan(arrivals_client, at(11, "09:08"), A2, FAR), "6")
    assert first["delay_min"] is None
    arrivals_client.portal.call(state.stride.drain)
    assert option(plan(arrivals_client, at(11, "09:08"), A2, FAR), "6")["delay_min"] == -5
    assert stride.call_count == 1


def test_tomorrow_asks_nothing(arrivals_client, stride):
    plan(arrivals_client, at(7, "08:00"), time="2026-12-08T08:00:00")
    assert stride.call_count == 0


def test_the_mcp_tool_is_live_too(arrivals_client, stride):
    positions(stride, EARLY)
    arrivals_client.set_now(at(11, "09:08"))  # REST's clock and Stride's
    arrivals_client.app.state.now = lambda: at(11, "09:08")
    got = answer(arrivals_client, "plan_journey", {"origin": A2, "destination": FAR})
    assert got == plan(arrivals_client, at(11, "09:08"), A2, FAR)
    assert option(got, "6")["delay_min"] == -5


def test_no_connection_is_held_while_waiting(arrivals_client):
    held = []

    class Spy:
        async def live_positions_within(self, lines, seconds):
            held.append(arrivals_client.app.state.engine.pool.checkedout())
            return {}

        async def aclose(self):
            pass

    arrivals_client.app.state.stride = Spy()
    plan(arrivals_client, at(11, "09:08"), A2, FAR)
    assert held == [0]


# A loop: stop 5 is called at twice. The bus is between the first call and stop 6.
LOOP = [
    TripStop(1, 5, 32.0, 34.8, 100, 100, 0),
    TripStop(2, 6, 32.01, 34.8, 200, 200, 0),
    TripStop(3, 5, 32.0, 34.8, 300, 300, 0),
    TripStop(4, 7, 32.02, 34.8, 400, 400, 0),
]


@pytest.mark.parametrize(("board_s", "kept"), [(100, False), (300, True)])
def test_a_loop_bus_is_gone_only_for_the_call_it_passed(board_s, kept):
    stop = StopPoint(5, "x", None, 32.0, 34.8)
    c = Candidate("t", date(2026, 12, 7), 1, 1, "1", "h", stop, board_s, stop, 400)
    now = datetime(2026, 12, 7, 0, 1, tzinfo=TZ)
    got = shifted(
        c, LOOP, Located(0, 0.5, 0), board_delay_s=0, alight_delay_s=0, gps_age_min=1, now=now
    )
    assert (got is not None) is kept


def test_a_bus_that_should_have_arrived_by_now_is_not_offered(arrivals_client, stride):
    # 5 min early means 09:15 at A2; it is 09:18 and its last GPS was still before A2.
    positions(stride, EARLY)
    assert option(plan(arrivals_client, at(11, "09:18"), A2, FAR), "6") is None


def test_a_report_for_a_much_later_trip_changes_nothing(arrivals_client, stride):
    # At 07:30 only L2a (08:05) is about now; L2b's bus already waits for 08:35.
    positions(stride, {102: [seen(2, at(7, "08:35"), at(7, "07:25"), lat=31.9991)]})
    got = option(plan(arrivals_client, at(7, "07:30"), B1, DEST), "2")
    assert (got["trip"]["id"], got["delay_min"]) == ("L2a", None)


def test_a_departed_bus_is_not_the_next_departure_either(arrivals_client, stride):
    # Tonight's only bus, L2n (00:40), is already halfway to A2 at 00:28.
    positions(stride, {102: [seen(1, at(8, "00:40"), at(8, "00:28"))]})
    body = plan(arrivals_client, at(8, "00:30"), B1, DEST)
    assert body["options"] == []
    nxt = body["next_departure"]
    assert nxt is None or flat(nxt)["trip"] != {"id": "L2n", "service_date": "2026-12-07"}


def test_next_departure_is_never_before_the_time_asked_for(arrivals_client, stride):
    body = plan(arrivals_client, at(8, "00:00"), B1, DEST, time="2026-12-08T00:41:00")
    board = flat(body["next_departure"])["board"]
    assert clock(board["time"]) != "00:40"
    assert board["time"] >= "2026-12-08T00:41:00+02:00"


def test_a_bus_left_at_the_first_stop_is_not_due_now_further_along(arrivals_client, stride):
    # Last seen at B1 at 09:12; at 09:35 that says nothing about it being at A2 now.
    positions(stride, {106: [seen(1, at(11, "09:00"), at(11, "09:12"), lat=31.9991)]})
    assert option(plan(arrivals_client, at(11, "09:35"), A2, FAR), "6") is None


def test_a_late_bus_whose_timetable_time_is_a_short_walk_away(arrivals_client, stride):
    # 7 minutes' walk from A2 and it is 09:16: the 09:20 looks missed, but it is 10 late.
    positions(stride, {106: [seen(1, at(11, "09:00"), at(11, "09:12"), lat=32.0036)]})
    near_a2 = {"lat": 32.0405, "lon": 34.8}
    got = option(plan(arrivals_client, at(11, "09:16"), near_a2, FAR), "6")
    assert (clock(got["board"]["time"]), got["delay_min"]) == ("09:30", 10)


def test_the_tool_says_what_live_means(arrivals_client):
    [tool] = [t for t in list_tools(arrivals_client) if t.name == "plan_journey"]
    assert "delay_min" in tool.description


def test_the_plan_and_the_card_agree(arrivals_client, stride, planner_db):
    store_medians(planner_db, {30003: 0, 30001: 240, 30005: 480})
    positions(stride, LATE)
    got = option(plan(arrivals_client, at(11, "09:22"), A2, FAR), "6")
    assert (clock(got["board"]["time"]), got["delay_min"]) == ("09:25", 5)
    assert clock(got["alight"]["time"]) == "10:01"  # 09:50, 5 late now, 6 on the way
    for code in (got["board"]["code"], 30001):
        card = arrivals_client.get(f"/v1/stops/{code}/arrivals?line=106").json()["buses"][0]
        expected = {30003: ("09:25", 5), 30001: ("09:48", 8)}[code]
        assert (clock(card["eta"]), card["delay_min"]) == expected


def test_all_live_buses_are_read_in_one_go(arrivals_client, stride, planner_db):
    """Two live trips of a line: one question about the history's state, not one each."""
    two = {102: [seen(1, at(7, "08:05"), at(7, "08:12")), seen(2, at(7, "08:35"), at(7, "08:12"))]}
    positions(stride, two)
    engine = arrivals_client.app.state.engine
    with history_reads(engine, "history_days") as reads:
        plan(arrivals_client, at(7, "08:14"), B1, A2)
    assert len(reads) == 2  # the live buses, then the cards' figures


RIDE = Candidate(
    "t",
    date(2026, 12, 7),
    1,
    1,
    "1",
    "h",
    StopPoint(5, "x", None, 32.0, 34.8),
    100,
    StopPoint(7, "y", None, 32.02, 34.8),
    400,
)


def test_each_end_has_its_own_delay():
    on_time = datetime(2026, 12, 7, 0, 1, tzinfo=TZ)
    waiting = Located(0, 0.0, 0, at_terminal=True)
    got = shifted(
        RIDE, LOOP, waiting, board_delay_s=300, alight_delay_s=480, gps_age_min=1, now=on_time
    )
    assert (got.board_s, got.alight_s, got.live.delay_s) == (400, 880, 300)


def test_a_bus_due_now_at_its_first_stop_keeps_the_ride_length():
    late = datetime(2026, 12, 7, 0, 5, tzinfo=TZ)  # 300 s; it was due at 100
    waiting = Located(0, 0.0, 0, at_terminal=True)
    got = shifted(RIDE, LOOP, waiting, board_delay_s=0, alight_delay_s=60, gps_age_min=1, now=late)
    assert (got.board_s, got.alight_s) == (300, 660)
