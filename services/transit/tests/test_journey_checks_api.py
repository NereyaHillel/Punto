"""POST /v1/journey-checks (transfers design §5) on the journeys fixture. Each leg's live
state comes from live.arrivals, which has its own tests; here it is replaced by a fake so
these tests are about putting the legs together."""

from datetime import date, datetime, timedelta

import pytest
from test_problems import assert_problem

from transit.journeys import check as check_module
from transit.live import Arrivals, Bus, Located, PassedBus, colour
from transit.reliability import Cell, Report, Run
from transit.settings import Settings
from transit.trip_candidates import TZ

MON = date(2026, 12, 7)
NOW = datetime(2026, 12, 7, 7, 30, tzinfo=TZ)
LEGS = [
    {
        "trip_id": "T21a",
        "service_date": "2026-12-07",
        "line_ref": 1021,
        "board_code": 40001,
        "alight_code": 40010,
    },
    {
        "trip_id": "T22a",
        "service_date": "2026-12-07",
        "line_ref": 1022,
        "board_code": 40010,
        "alight_code": 40002,
    },
]


def at(hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return datetime(2026, 12, 7, int(h), int(m), tzinfo=TZ)


def bus(trip: str, scheduled: str, delay: int | None, age: int | None, located=None) -> Bus:
    eta = at(scheduled) + timedelta(minutes=delay or 0)
    return Bus(
        trip,
        MON,
        at(scheduled),
        eta,
        int((eta - NOW).total_seconds() // 60),
        delay,
        age,
        None,
        "red",
        located,
    )


def fake_arrivals(by_line: dict[int, tuple[list[Bus], list[PassedBus]]], live="ok", calls=None):
    async def fake(engine, stride, reliability, *, code, line_ref, now, settings):
        if calls is not None:
            calls.append((code, line_ref))
        buses, passed = by_line.get(line_ref, ([], []))
        return Arrivals(code, "", None, line_ref, "", None, live, buses, passed)

    return fake


@pytest.fixture
def check(journeys_client, monkeypatch):
    def run(by_line, *, live="ok", legs=LEGS, open_card=False, calls=None):
        monkeypatch.setattr(check_module, "arrivals", fake_arrivals(by_line, live, calls))
        return journeys_client.post("/v1/journey-checks", json={"legs": legs, "open": open_card})

    return run


def test_check_two_legs_live_first(check):
    r = check(
        {
            1021: ([bus("T21a", "08:00", 0, 3)], []),
            1022: ([bus("T22a", "08:20", None, None), bus("T22b", "08:32", None, None)], []),
        }
    )
    assert r.status_code == 200, r.text
    body = r.json()
    first, second = body["legs"]
    assert (first["source"], first["delay_min"], first["passed"]) == ("live", 0, "no")
    assert first["minutes"] == 30 and first["eta"].startswith("2026-12-07T08:00")
    assert (second["source"], second["minutes"]) == ("timetable", 50)
    c = body["connections"][0]
    assert (c["slack_min"], c["walk_m"], c["fallback_min"]) == (5, 0, 12)
    assert (c["risk"], c["basis"]) == ("unknown", "default")
    # No figures yet: orange, never lowered by the second bus having no GPS.
    assert body["trust"] == "orange" and body["trust_reason"]["kind"] == "no_history"
    assert body["trust_reason"]["stop_name_he"] == "תחנה X1"
    assert body["catchable"] is True


def make_every_line_steady(client, monkeypatch) -> None:
    """Always 10 minutes late: never on time, but steady."""
    always_late = Cell("sun_thu", 8, 0.0, 600, 660, 25, 100.0)
    report = Report("ready", Run(NOW, MON - timedelta(days=7), MON), [always_late])

    async def reports(pairs):
        return dict.fromkeys(pairs, report)

    monkeypatch.setattr(client.app.state.reliability, "reports", reports)


@pytest.mark.parametrize(
    ("expected_at", "age", "trust"),
    [("07:36", 14, "green"), ("07:37", 14, "orange"), ("07:50", 2, "orange")],
)
def test_the_first_bus_has_the_colour_of_its_stops_list(
    check, journeys_client, monkeypatch, expected_at, age, trust
):
    make_every_line_steady(journeys_client, monkeypatch)
    coming = bus("T21a", expected_at, 0, age)
    body = check({1021: ([coming], [])}, legs=LEGS[:1]).json()
    assert body["trust"] == trust
    assert colour(age, coming.minutes, 100, Settings(_env_file=None)) == trust


def test_live_delay_breaks_change(check):
    r = check(
        {
            1021: ([bus("T21a", "08:00", 9, 2)], []),
            1022: ([bus("T22a", "08:20", None, None), bus("T22b", "08:32", None, None)], []),
        }
    )
    body = r.json()
    c = body["connections"][0]
    assert c["slack_min"] == 5 - 9 and c["risk"] == "likely_miss" and c["fallback_min"] == 12
    assert body["trust"] == "red" and body["trust_reason"]["kind"] == "change_risk"
    assert body["catchable"] is False


SECOND_BUSES = [bus("T22a", "08:20", None, None), bus("T22b", "08:32", None, None)]


@pytest.fixture
def late_at_the_change(monkeypatch):
    """How late the first bus is expected where the rider gets off, in minutes."""

    def set_to(minutes: int):
        async def fake(reliability, bus, **_):
            assert bus.line_ref == 1021 and [bus.stops[i].code for i in bus.targets] == [40010]
            return dict.fromkeys(bus.targets, minutes * 60)

        monkeypatch.setattr(check_module, "delays_at", fake)

    return set_to


@pytest.mark.parametrize(("late", "catchable"), [(0, True), (9, False)])
def test_a_change_breaks_by_the_expected_delay(check, late_at_the_change, late, catchable):
    late_at_the_change(late)
    on_time_now = bus("T21a", "08:00", 0, 2, Located(0, 0.0, 0, at_terminal=True))
    body = check({1021: ([on_time_now], []), 1022: (SECOND_BUSES, [])}).json()
    assert body["legs"][0]["delay_min"] == 0
    assert body["connections"][0]["slack_min"] == 5 - late
    assert body["catchable"] is catchable


def test_riding_a_late_bus_counts_for_the_change(check, late_at_the_change):
    late_at_the_change(9)
    riding = PassedBus("T21a", MON, at("08:00"), at("08:04"), 4, True, Located(0, 0.5, 240))
    body = check({1021: ([], [riding]), 1022: (SECOND_BUSES, [])}).json()
    assert body["legs"][0]["passed"] == "yes"
    assert body["connections"][0]["slack_min"] == 5 - 9


def test_a_change_already_made_stays_fine(check, late_at_the_change):
    # Both buses run 9 minutes late. The first is past the change stop: how late it is now
    # says nothing about when it got there.
    late_at_the_change(9)
    first = PassedBus("T21a", MON, at("08:00"), at("08:09"), 9, True, Located(50, 0.5, 540))
    second = PassedBus("T22a", MON, at("08:20"), at("08:29"), 9, True)
    body = check({1021: ([], [first]), 1022: ([], [second])}).json()
    assert body["connections"][0]["slack_min"] >= 5
    assert (body["trust_reason"] or {}).get("kind") != "change_risk"


def test_the_next_bus_may_be_late_too(check, late_at_the_change):
    # Still on the first bus; the second is due 9 minutes late and may just have left.
    late_at_the_change(9)
    first = PassedBus("T21a", MON, at("08:00"), at("08:09"), 9, True, Located(0, 0.5, 540))
    second = PassedBus("T22a", MON, at("08:20"), at("08:29"), 9, False)
    body = check({1021: ([], [first]), 1022: ([], [second])}).json()
    assert body["connections"][0]["slack_min"] == 5


def test_without_a_position_the_boarding_delay_is_used(check):
    body = check({1021: ([bus("T21a", "08:00", 3, 2)], []), 1022: (SECOND_BUSES, [])}).json()
    assert body["connections"][0]["slack_min"] == 5 - 3


def test_passed_first_bus(check):
    gone = PassedBus("T21a", MON, at("08:00"), at("08:00"), 0, True)
    body = check({1021: ([], [gone])}).json()
    assert body["legs"][0]["passed"] == "yes" and body["catchable"] is False


def test_maybe_passed(check, journeys_client, monkeypatch):
    make_every_line_steady(journeys_client, monkeypatch)
    maybe = PassedBus("T21a", MON, at("07:25"), at("07:29"), 4, False, gps_age_min=14)
    body = check({1021: ([], [maybe])}, legs=LEGS[:1]).json()
    assert body["legs"][0]["passed"] == "maybe"
    # It was seen, 14 minutes ago: not "isn't seen", and not green either.
    assert (body["trust"], body["trust_reason"]["kind"]) == ("orange", "first_bus_gps")
    assert body["trust_reason"]["gps_age_min"] == 14


def test_live_unavailable(check):
    body = check({}, live="unavailable").json()
    assert all(leg["source"] == "timetable" for leg in body["legs"])
    assert body["trust"] == "orange" and body["trust_reason"]["kind"] in (
        "live_unavailable",
        "no_history",
    )
    assert body["trust"] != "red"


def test_open_is_accepted_and_changes_nothing(check):
    assert check({}, open_card=True).json() == check({}, open_card=False).json()


def test_each_leg_asks_its_boarding_stop(check):
    calls = []
    check({}, calls=calls)
    assert sorted(calls) == [(40001, 1021), (40010, 1022)]


def test_one_leg(check):
    body = check(
        {1010: ([bus("T10a", "08:10", 1, 4)], [])},
        legs=[
            {
                "trip_id": "T10a",
                "service_date": "2026-12-07",
                "line_ref": 1010,
                "board_code": 40001,
                "alight_code": 40002,
            }
        ],
    ).json()
    assert body["connections"] == [] and body["legs"][0]["delay_min"] == 1


def test_unknown_trip_404(check):
    legs = [{**LEGS[0], "trip_id": "nope"}]
    assert_problem(check({}, legs=legs), 404, "NOT_FOUND")


def test_bad_stop_422(check):
    assert_problem(check({}, legs=[{**LEGS[0], "alight_code": 40002}]), 422, "VALIDATION")
    backwards = [{**LEGS[0], "board_code": 40010, "alight_code": 40001}]
    assert_problem(check({}, legs=backwards), 422, "VALIDATION")


def test_four_legs_422(check):
    assert_problem(check({}, legs=LEGS * 2), 422, "VALIDATION")
    assert_problem(check({}, legs=[]), 422, "VALIDATION")


def test_a_trip_arrivals_did_not_list_is_not_missing(check, journeys_client):
    # 08:40: T21a started 40 min ago, and arrivals (3 buses) simply didn't list it.
    later = datetime(2026, 12, 7, 8, 40, tzinfo=TZ)
    journeys_client.app.state.now = lambda: later
    from transit.api import get_now

    journeys_client.app.dependency_overrides[get_now] = lambda: later
    body = check({1021: ([bus("T99", "08:45", None, None)], [])}).json()
    assert body["trust"] != "red"


def test_fallback_comes_from_the_timetable(check):
    # arrivals for 22 lists only the planned bus: the next one (08:32) comes from the timetable.
    body = check({1022: ([bus("T22a", "08:20", None, None)], [])}).json()
    assert body["connections"][0]["fallback_min"] == 12


def test_loop_line_boards_at_the_stop_index_given(check):
    legs = [
        {
            "trip_id": "T81a",
            "service_date": "2026-12-07",
            "line_ref": 1081,
            "board_code": 40001,
            "alight_code": 40002,
            "board_index": 2,
            "alight_index": 3,
        }
    ]
    body = check({}, legs=legs).json()
    assert body["legs"][0]["eta"].startswith("2026-12-07T08:22")  # the second visit, not 08:12
    wrong = [{**legs[0], "board_index": 1}]  # index 1 is L1, not 40001
    assert_problem(check({}, legs=wrong), 422, "VALIDATION")


def test_no_fallback_without_the_timetable_in_memory():
    from transit.journeys.check import LegRef, _fallback
    from transit.settings import Settings

    class Empty:
        def snapshot(self):
            return None

    ref = LegRef("T22a", MON, 1022, 40010, 40002)
    assert _fallback(Empty(), ref, ([], 0, 1), Settings(_env_file=None)) is None
    assert _fallback(None, ref, ([], 0, 1), Settings(_env_file=None)) is None


def test_no_fallback_for_an_unknown_line(journeys_client):
    from transit.journeys.check import LegRef, _fallback
    from transit.settings import Settings

    ref = LegRef("T22a", MON, 999999, 40010, 40002)
    store = journeys_client.app.state.journeys
    assert _fallback(store, ref, ([], 0, 1), Settings(_env_file=None)) is None


def test_reason_out_of_a_green_route():
    from transit.journey_answers import reason_out

    assert reason_out(None) is None


def test_check_change_walk_reads_the_footpath(check, journeys_client, journeys_db):
    from conftest import write_footpaths

    write_footpaths(journeys_db, {(40011, 40012): 450, (40012, 40011): 450})
    journeys_client.portal.call(journeys_client.app.state.journeys.build_now, MON)
    legs = [
        {
            "trip_id": "T31a",
            "service_date": "2026-12-07",
            "line_ref": 1031,
            "board_code": 40003,
            "alight_code": 40011,
        },
        {
            "trip_id": "T32a",
            "service_date": "2026-12-07",
            "line_ref": 1032,
            "board_code": 40012,
            "alight_code": 40002,
        },
    ]
    r = check({}, legs=legs)
    assert r.status_code == 200, r.text
    c = r.json()["connections"][0]
    assert (c["walk_m"], c["walk_min"]) == (450, 6)
    assert c["slack_min"] == 24 - 15 - 6


def test_change_walk_without_the_timetable_in_memory_is_the_estimate():
    from transit.journeys.check import _between
    from transit.planner import Walk
    from transit.settings import Settings
    from transit.trip_candidates import StopPoint, WalkRule

    a = StopPoint(40011, "Y1", None, 32.05, 34.8)
    b = StopPoint(40012, "Y2", None, 32.052698, 34.8)
    got = _between(None, a, b, Settings(_env_file=None), WalkRule(1.3, 5))
    assert got == Walk(390, 5)  # 300 m x 1.3
