"""GET /v1/stops/{code}/arrivals on the planner fixture, Stride mocked.

Friday's loop L6a (line_ref 106): B1 09:00 -> A2 09:20 -> A1 09:40 -> FAR 09:50.
Line 2 (102) on weekdays: B1 08:05 (L2a), 08:35 (L2b), 24:40 (L2n)."""

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from history_helpers import figure_days, write_history
from test_problems import assert_problem

from transit import live
from transit.trip_candidates import TZ

L6A_START = "2026-12-11T07:00:00+00:00"  # Friday 09:00 local

HALFWAY_A2_A1 = 32.02385


def at(day: int, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return datetime(2026, 12, day, int(h), int(m), tzinfo=TZ)


def ride(recorded: str, lat=32.0216, lon=34.8, scheduled=L6A_START) -> dict:
    """A Stride row; `recorded` is local HH:MM on Friday the 11th."""
    return {
        "siri_ride__id": 1,
        "siri_ride__scheduled_start_time": scheduled,
        "recorded_at_time": at(11, recorded).isoformat(),
        "lat": lat,
        "lon": lon,
    }


def get(client, now: datetime, code: int = 30001, line: int = 106) -> dict:
    client.set_now(now)
    r = client.get(f"/v1/stops/{code}/arrivals?line={line}")
    assert r.status_code == 200, r.text
    return r.json()


def times(body: dict) -> list[tuple[str, str]]:
    return [(b["trip"]["id"], b["eta"][11:16]) for b in body["buses"]]


def test_live_bus(arrivals_client, stride):
    stride.respond(200, json=[ride("09:15")])
    body = get(arrivals_client, at(11, "09:25"))
    assert body == {
        "stop": {"code": 30001, "name_he": "תחנה א1", "name_en": None},
        "line": {"line_ref": 106, "short_name": "6", "headsign": "Loop"},
        "live": "ok",
        "as_of": "2026-12-11T09:25:00+02:00",
        "colour_rule": {
            "gps_fresh_min": 15,
            "gps_stale_min": 25,
            "on_time_pct_green": 70,
            "steady_pct_green": 70,
            "green_max_min": 20,
        },
        "passed": [],
        "buses": [
            {
                "trip": {"id": "L6a", "service_date": "2026-12-11"},
                "scheduled_at": "2026-12-11T09:40:00+02:00",
                "eta": "2026-12-11T09:45:00+02:00",
                "minutes": 20,
                "delay_min": 5,
                "gps_age_min": 10,
                "on_time_pct": None,
                "colour": "orange",
            }
        ],
    }


def only_bus(body: dict) -> dict:
    [bus] = body["buses"]
    return bus


def test_stale_gps_is_red_and_does_not_move_the_eta(arrivals_client, stride):
    stride.respond(200, json=[ride("08:59")])  # 26 min old
    bus = only_bus(get(arrivals_client, at(11, "09:25")))
    assert (bus["colour"], bus["eta"][11:16]) == ("red", "09:40")
    assert bus["delay_min"] is None and bus["gps_age_min"] is None


def test_stride_down_still_answers(arrivals_client, stride):
    stride.respond(500)
    body = get(arrivals_client, at(11, "09:25"))
    assert body["live"] == "unavailable"
    assert (only_bus(body)["colour"], only_bus(body)["eta"][11:16]) == ("red", "09:40")


def test_no_positions_is_ok_but_red(arrivals_client, stride):
    body = get(arrivals_client, at(11, "09:25"))
    assert body["live"] == "ok" and only_bus(body)["colour"] == "red"


def test_passed_bus_skipped(arrivals_client, stride):
    # Between A1 and FAR: it has left the rider's stop.
    stride.respond(200, json=[ride("09:41", lat=32.0018, lon=34.8037)])
    body = get(arrivals_client, at(11, "09:42"))
    assert body["buses"] == []
    [gone] = body["passed"]  # said, so a rider isn't left waiting for it
    assert gone["trip"] == {"id": "L6a", "service_date": "2026-12-11"}
    assert gone["scheduled_at"] == "2026-12-11T09:40:00+02:00"
    assert gone["delay_min"] is not None
    assert gone["seen_past"] is True  # its GPS is beyond the stop


def test_late_bus_still_shown(arrivals_client, stride):
    stride.respond(200, json=[ride("09:56", lat=32.001)])  # 55 min behind
    bus = only_bus(get(arrivals_client, at(11, "10:15")))
    assert (bus["eta"][11:16], bus["delay_min"], bus["minutes"]) == ("10:35", 55, 21)
    assert bus["colour"] == "orange"


def test_absurd_delay_ignored(arrivals_client, stride):
    # 104 min behind (>90): not believed. Used, it would give an ETA of 11:24; ignored,
    # the bus is just its 09:40 timetable time, which has passed.
    stride.respond(200, json=[ride("10:45", lat=32.001)])
    assert get(arrivals_client, at(11, "10:50"))["buses"] == []


def test_timetable_only_order(arrivals_client, stride):
    body = get(arrivals_client, at(7, "08:00"), code=30002, line=102)
    assert times(body) == [("L2a", "08:05"), ("L2b", "08:35")]
    assert {b["colour"] for b in body["buses"]} == {"red"}
    assert body["line"]["short_name"] == "2"


def test_arrivals_count_is_a_setting(arrivals_client, stride):
    arrivals_client.app.state.settings = arrivals_client.app.state.settings.model_copy(
        update={"arrivals_count": 1}
    )
    assert times(get(arrivals_client, at(7, "08:00"), code=30002, line=102)) == [("L2a", "08:05")]


def test_crosses_midnight(arrivals_client, stride):
    [bus] = get(arrivals_client, at(7, "23:30"), code=30002, line=102)["buses"]
    assert bus["trip"] == {"id": "L2n", "service_date": "2026-12-07"}
    assert bus["scheduled_at"] == "2026-12-08T00:40:00+02:00"


def test_night_is_empty_not_an_error(arrivals_client, stride):
    # 02:00: the 00:40 bus has passed (but could have been running late, so Stride is asked)
    assert get(arrivals_client, at(8, "02:00"), code=30002, line=102)["buses"] == []
    stride.reset()
    body = get(arrivals_client, at(8, "04:00"), code=30002, line=102)
    assert body["buses"] == [] and body["line"]["headsign"] is None
    assert not stride.called  # nothing due or recently due: no reason to ask Stride


def test_future_point_not_green(arrivals_client, stride):
    stride.respond(200, json=[ride("09:30")])
    assert only_bus(get(arrivals_client, at(11, "09:25")))["colour"] == "red"


@pytest.mark.parametrize(("code", "line"), [(99999, 102), (30004, 102), (30004, 101)])
def test_not_found(arrivals_client, stride, code, line):
    # unknown stop; line 2 never calls at B2; line 1 only lets riders off at B2
    r = arrivals_client.get(f"/v1/stops/{code}/arrivals?line={line}")
    assert_problem(r, 404, "NOT_FOUND")


@pytest.mark.parametrize(
    "url",
    [
        "/v1/stops/30002/arrivals",
        "/v1/stops/30002/arrivals?line=abc",
        "/v1/stops/30002/arrivals?line=99999999999",
        "/v1/stops/99999999999/arrivals?line=102",
        "/v1/stops/abc/arrivals?line=102",
    ],
)
def test_validation(arrivals_client, url):
    assert_problem(arrivals_client.get(url), 422, "VALIDATION")


@pytest.mark.parametrize("lat", [31.9991, 31.99915, 31.9993])  # on the pole, 5 m, 22 m past
def test_bus_waiting_at_the_terminal_is_shown(arrivals_client, stride, lat):
    # Seen 15 min before departure at the first stop: GPS jitter must not turn
    # "waiting" into "15 min early and already gone" (review C1).
    stride.respond(200, json=[ride("08:45", lat=lat)])
    bus = only_bus(get(arrivals_client, at(11, "08:57"), code=30002))
    assert (bus["eta"][11:16], bus["delay_min"], bus["colour"]) == ("09:00", 0, "orange")


def test_point_far_off_the_route_is_not_believed(arrivals_client, stride):
    # 5 km east of the route (a depot run, a wrong ride): timetable only (review I1).
    stride.respond(200, json=[ride("08:50", lat=32.0, lon=34.85)])
    bus = only_bus(get(arrivals_client, at(11, "09:02"), code=30003))
    assert (bus["eta"][11:16], bus["colour"], bus["delay_min"]) == ("09:20", "red", None)


def store_figure(db_url: str, last: date, late: int) -> None:
    """25 buses of line 106 at stop 30001 on a Friday at 09:40, `late` of them by 10 min, in
    a week of history that ends on `last`."""
    friday = last - timedelta(days=(last.weekday() - 4) % 7)
    delays = [600] * late + [60] * (25 - late)
    days = figure_days((106, 30001), friday, 540, 2400, delays, last)
    write_history(db_url, days, imported_at=at(11, "08:00"))


def store_medians(db_url: str, medians: dict[int, int]) -> None:
    """Line 106 is this many seconds late at these stops on Friday mornings. (The figure of
    a line's first stop is measured at its second: 30002 has that of 30003.)"""
    planned = {30003: 1200, 30001: 2400, 30005: 3000}
    friday, last = date(2026, 12, 4), date(2026, 12, 10)
    days: dict = {}
    for code, late in medians.items():
        week = figure_days((106, code), friday, 540, planned[code], [late] * 25, last)
        for day, pairs in week.items():
            days.setdefault(day, {}).update(pairs)
    write_history(db_url, days, imported_at=at(11, "08:00"))


@pytest.mark.parametrize(
    ("late", "on_time", "expected"),
    [(5, 80, "green"), (15, 40, "orange"), (25, 0, "green")],  # 25 of 25: always 10 min late
)
def test_a_steady_line_turns_green(arrivals_client, stride, planner_db, late, on_time, expected):
    store_figure(planner_db, date(2026, 12, 10), late=late)
    stride.respond(200, json=[ride("09:35", lat=HALFWAY_A2_A1)])
    bus = only_bus(get(arrivals_client, at(11, "09:36")))
    assert (bus["colour"], bus["on_time_pct"]) == (expected, on_time)


def test_a_far_bus_of_a_steady_line_is_orange(arrivals_client, stride, planner_db):
    store_figure(planner_db, date(2026, 12, 10), late=5)
    stride.respond(200, json=[ride("09:15")])  # expected 09:45, 30 minutes after it was seen
    assert only_bus(get(arrivals_client, at(11, "09:25")))["colour"] == "orange"


def test_old_figure_is_not_green(arrivals_client, stride, planner_db):
    store_figure(planner_db, date(2026, 12, 3), late=5)  # ended 8 days ago
    stride.respond(200, json=[ride("09:35", lat=HALFWAY_A2_A1)])
    bus = only_bus(get(arrivals_client, at(11, "09:36")))
    assert (bus["colour"], bus["on_time_pct"]) == ("orange", None)


def test_the_usual_delay_on_the_way_is_expected(arrivals_client, stride, planner_db):
    store_medians(planner_db, {30003: 0, 30001: 240})
    stride.respond(200, json=[ride("09:15")])
    bus = only_bus(get(arrivals_client, at(11, "09:25")))
    # 5 minutes late now, and 75% of the usual 4 on the way
    assert (bus["eta"][11:16], bus["delay_min"]) == ("09:48", 8)


def test_a_bus_that_may_have_passed_did_so_by_the_expected_delay(
    arrivals_client, stride, planner_db
):
    store_medians(planner_db, {30003: 0, 30001: 240})
    # Halfway from A2 to A1, 5 minutes late; 75% of the usual 2 on the rest of the way.
    stride.respond(200, json=[ride("09:35", lat=HALFWAY_A2_A1)])
    assert only_bus(get(arrivals_client, at(11, "09:46")))["minutes"] == 1
    body = get(arrivals_client, at(11, "09:48"))
    [gone] = body["passed"]
    assert body["buses"] == [] and gone["delay_min"] == 6


def test_line_without_history_is_orange(arrivals_client, stride):
    stride.respond(200, json=[ride("09:15")])
    assert only_bus(get(arrivals_client, at(11, "09:25")))["colour"] == "orange"


def test_early_bus_whose_eta_has_passed_is_not_listed(arrivals_client, stride):
    # Halfway from A2 to A1 (due there 09:30) already at 09:25: 5 min early, so it was
    # due at the rider's stop at 09:35.
    stride.respond(200, json=[ride("09:25", lat=HALFWAY_A2_A1)])
    body = get(arrivals_client, at(11, "09:40"))
    assert body["buses"] == []
    [gone] = body["passed"]
    assert (gone["expected_at"][11:16], gone["delay_min"]) == ("09:35", -5)
    assert gone["seen_past"] is False  # only the estimate says so: it was seen before it


def test_ride_of_a_trip_outside_the_window_is_ignored(arrivals_client, stride):
    # Tonight's 24:40 bus already reports at 07:55: it is not one of the next three hours'.
    night = {**ride("08:00", scheduled="2026-12-07T22:40:00+00:00")}
    night["recorded_at_time"] = at(7, "07:55").isoformat()
    stride.respond(200, json=[night])
    body = get(arrivals_client, at(7, "08:00"), code=30002, line=102)
    assert times(body) == [("L2a", "08:05"), ("L2b", "08:35")]


def test_colour_rule_follows_the_settings(arrivals_client, stride):
    state = arrivals_client.app.state
    changed = {"on_time_pct_green": 80, "green_max_minutes": 30}
    state.settings = state.settings.model_copy(update=changed)
    rule = get(arrivals_client, at(11, "09:25"))["colour_rule"]
    assert (rule["on_time_pct_green"], rule["green_max_min"]) == (80, 30)


def test_a_late_bus_still_at_the_first_stop_has_not_passed(arrivals_client, stride):
    # Boarding at the first stop (B1): the bus is parked there past its 09:00 departure.
    stride.respond(200, json=[ride("09:02", lat=31.9991)])
    body = get(arrivals_client, at(11, "09:03"), code=30002)
    assert body["passed"] == []


def test_a_timetable_that_changed_meanwhile_drops_the_position(
    arrivals_client, stride, monkeypatch
):
    # The new timetable may be loaded while Stride is asked: riders no longer board here.
    read = live.trip_stops

    async def changed(conn, trip_id):
        return [replace(s, pickup_type=1) for s in await read(conn, trip_id)]

    monkeypatch.setattr(live, "trip_stops", changed)
    stride.respond(200, json=[ride("09:15")])
    bus = only_bus(get(arrivals_client, at(11, "09:25")))
    assert (bus["eta"][11:16], bus["gps_age_min"], bus["colour"]) == ("09:40", None, "red")


# --- where one trip's bus is (journey checks ask it of a bus arrivals no longer lists) ----


@pytest.fixture
def locate_l6a(arrivals_client):
    now = at(11, "09:25")
    arrivals_client.set_now(now)
    state = arrivals_client.app.state

    async def ask(trip_id="L6a"):
        async with state.engine.connect() as conn:
            stops = await live.trip_stops(conn, "L6a")
        return await live.locate_trip(
            state.engine,
            state.stride,
            line_ref=106,
            trip_id=trip_id,
            service_date=date(2026, 12, 11),
            stops=stops,
            now=now,
            settings=state.settings,
        )

    return lambda *args: arrivals_client.portal.call(ask, *args)


def test_locate_trip(locate_l6a, stride):
    stride.respond(200, json=[ride("09:15")])
    located = locate_l6a()
    assert (located.segment, round(located.delay_s / 60)) == (0, 5)


def test_locate_trip_of_another_bus(locate_l6a, stride):
    stride.respond(200, json=[ride("09:15")])
    assert locate_l6a("another trip") is None


def test_locate_trip_when_stride_is_down(locate_l6a, stride):
    stride.respond(503)
    assert locate_l6a() is None
