"""POST /v1/journey-trackings (trip screen design §1) on the journeys fixture.

Monday: T21a (line 21) O1 40001 08:00 -> X1 40010 08:15; T22a (line 22) X1 08:20 -> D1
40002 08:30; T81a loop O1 08:12 -> L1 -> O1 08:22 -> D1 08:55; T91a O1 24:40 -> D1 25:05.
Each bus comes from step 7's tracking (Stride faked here with no buses, so the timetable
moves them); the check comes from journey checks, its arrivals faked as in their tests."""

from datetime import datetime

import pytest
from test_journey_checks_api import (
    LEGS,
    MON,
    at,
    bus,
    fake_arrivals,
    make_every_line_steady,
)
from test_problems import assert_problem

from transit.api import get_now
from transit.journeys import check as check_module
from transit.live import Located, PassedBus
from transit.stride import StrideUnavailable
from transit.trip_candidates import TZ


class TrackStride:
    """Stride for step 7's tracking: no buses, or down."""

    def __init__(self, down: bool = False) -> None:
        self.down = down

    async def live_positions(self, line_ref):
        if self.down:
            raise StrideUnavailable("down")
        return []

    async def live_positions_within(self, line_refs, seconds):
        return {line: [] for line in line_refs}

    async def aclose(self):
        pass


@pytest.fixture
def follow(journeys_client, monkeypatch):
    def run(now: datetime, *, legs=LEGS, egress=4, by_line=None, down=False, started=None):
        monkeypatch.setattr(check_module, "arrivals", fake_arrivals(by_line or {}))
        journeys_client.app.state.stride = TrackStride(down)
        journeys_client.app.dependency_overrides[get_now] = lambda: now
        journeys_client.app.state.now = lambda: now
        body = {"legs": legs, "egress_walk_min": egress}
        if started:
            body["started_at"] = started.isoformat()
        return journeys_client.post("/v1/journey-trackings", json=body)

    run.client = journeys_client
    return run


def ok(r) -> dict:
    assert r.status_code == 200, r.text
    return r.json()


def test_before_the_first_bus(follow):
    body = ok(follow(at("07:55")))
    assert body["current_leg"] == 0
    first, second = body["legs"]
    assert (first["state"], first["bus_after"], first["stops_to_go"]) == ("waiting", -1, 2)
    assert (second["state"], second["bus_after"], second["stops_to_go"]) == ("waiting", -1, None)
    assert [(s["code"], s["role"]) for s in first["stops"]] == [
        (40001, "board"),
        (40010, "alight"),
    ]
    assert first["stops"][0]["name_he"] == "תחנה O1"
    assert first["stops"][0]["scheduled_at"] == "2026-12-07T08:00:00+02:00"
    assert first["line"] == {
        "short_name": "21",
        "line_ref": 1021,
        "agency_id": first["line"]["agency_id"],
        "headsign": "North",
    }
    assert first["trip"] == {"id": "T21a", "service_date": "2026-12-07"}
    assert first["bus"]["source"] == "estimated"
    assert set(body["check"]) >= {"legs", "connections", "trust", "trust_reason", "catchable"}
    assert body["as_of"] == "2026-12-07T07:55:00+02:00"


def test_riding_the_first_bus(follow):
    body = ok(follow(at("08:10"), started=at("07:55")))  # pressed start before boarding
    assert body["current_leg"] == 0
    first, second = body["legs"]
    assert (first["state"], first["bus_after"], first["stops_to_go"]) == ("riding", 0, 1)
    assert [s["passed"] for s in first["stops"]] == [True, False]
    assert second["state"] == "waiting"


def test_between_buses(follow):
    body = ok(follow(at("08:17")))
    assert body["current_leg"] == 1
    assert [leg["state"] for leg in body["legs"]] == ["done", "waiting"]
    assert body["legs"][0]["stops_to_go"] is None
    assert (body["legs"][1]["bus_after"], body["legs"][1]["stops_to_go"]) == (-1, 2)


def test_riding_the_second_bus(follow):
    body = ok(follow(at("08:25")))
    assert body["current_leg"] == 1
    assert [leg["state"] for leg in body["legs"]] == ["done", "riding"]
    assert body["legs"][1]["bus_after"] == 0


def test_arrived(follow):
    body = ok(follow(at("08:40")))
    assert body["current_leg"] is None
    assert [leg["state"] for leg in body["legs"]] == ["done", "done"]
    assert all(leg["stops_to_go"] is None for leg in body["legs"])
    assert body["legs"][1]["bus_after"] == 1
    assert body["arrive_at"] == "2026-12-07T08:34:00+02:00"  # 08:30 + 4 min walk


LOOP = [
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


def test_loop_line_keeps_the_right_visit(follow):
    body = ok(follow(at("08:15"), legs=LOOP, egress=0))
    leg = body["legs"][0]
    assert [s["scheduled_at"][11:16] for s in leg["stops"]] == ["08:22", "08:55"]
    assert (leg["state"], leg["bus_after"]) == ("waiting", -1)
    assert body["arrive_at"] == "2026-12-07T08:55:00+02:00"


def test_after_midnight_journey(follow):
    legs = [
        {
            "trip_id": "T91a",
            "service_date": "2026-12-07",
            "line_ref": 1091,
            "board_code": 40001,
            "alight_code": 40002,
        }
    ]
    started = datetime(2026, 12, 8, 0, 35, tzinfo=TZ)
    body = ok(follow(datetime(2026, 12, 8, 0, 45, tzinfo=TZ), legs=legs, egress=0, started=started))
    leg = body["legs"][0]
    assert (body["current_leg"], leg["state"], leg["bus_after"]) == (0, "riding", 0)
    assert [s["scheduled_at"] for s in leg["stops"]] == [
        "2026-12-08T00:40:00+02:00",
        "2026-12-08T01:05:00+02:00",
    ]


def test_a_long_ride_still_knows_its_bus_is_late(follow, monkeypatch):
    """Arrivals forgets a bus 90 minutes after its boarding time; the rider is still on it."""

    async def on_the_way(engine, stride, *, trip_id, **_):
        return Located(0, 0.5, 540) if trip_id == "T21a" else None

    async def late(reliability, bus, **_):
        return dict.fromkeys(bus.targets, 540)

    monkeypatch.setattr(check_module, "locate_trip", on_the_way)
    monkeypatch.setattr(check_module, "delays_at", late)
    body = ok(follow(at("08:10"), by_line={}, started=at("07:55")))
    assert body["missed"] == {"kind": "change", "fallback_min": 12}


GONE = PassedBus("T21a", MON, at("08:00"), at("08:00"), 0, True)


def test_late_start_shows_not_catchable(follow):
    body = ok(follow(at("08:05"), by_line={1021: ([], [GONE])}, started=at("08:05")))
    assert body["check"]["catchable"] is False
    assert body["check"]["legs"][0]["passed"] == "yes"
    # The rider isn't on it: no dot on it, and no stops "to go" on a bus they missed.
    leg = body["legs"][0]
    assert (leg["state"], leg["bus_after"], leg["stops_to_go"]) == ("waiting", -1, None)
    assert body["missed"] == {"kind": "first_bus", "fallback_min": None}
    # Without started_at the rider started now.
    assert ok(follow(at("08:05"), by_line={1021: ([], [GONE])}))["missed"]["kind"] == "first_bus"


def test_riding_the_first_bus_is_not_missing_it(follow):
    # On the bus: it passed the boarding stop after the rider pressed start.
    body = ok(follow(at("08:10"), by_line={1021: ([], [GONE])}, started=at("07:55")))
    assert body["check"]["catchable"] is False  # the check alone can't tell
    assert body["missed"] is None
    # Pressed start just after boarding: within the grace, still not missed.
    body = ok(follow(at("08:10"), by_line={1021: ([], [GONE])}, started=at("08:01")))
    assert body["missed"] is None
    maybe = PassedBus("T21a", MON, at("08:00"), at("08:00"), 0, False)
    # By its delay alone it may have passed, before the rider started: missed too (as with
    # no GPS at all: the rider can plan again; the screen never draws them on it).
    body = ok(follow(at("08:05"), by_line={1021: ([], [maybe])}, started=at("08:05")))
    assert body["missed"] == {"kind": "first_bus", "fallback_min": None}


def verdict(body: dict) -> tuple[str, str | None]:
    return body["check"]["trust"], (body["check"]["trust_reason"] or {}).get("kind")


def test_on_the_bus_it_is_not_missing(follow):
    # 38 minutes after the trip began, on the bus since 08:22.
    aboard = PassedBus("T81a", MON, at("08:22"), at("08:22"), 0, True)
    by_line = {1081: ([], [aboard])}
    body = ok(follow(at("08:50"), legs=LOOP, by_line=by_line, started=at("08:00")))
    assert body["legs"][0]["state"] == "riding" and body["missed"] is None
    assert verdict(body) == ("green", None)


def test_a_long_ride_is_still_on_the_bus(follow, monkeypatch):
    async def on_the_way(engine, stride, **_):
        return Located(2, 0.5, 0)  # past the boarding stop, the third of the trip

    monkeypatch.setattr(check_module, "locate_trip", on_the_way)
    body = ok(follow(at("08:50"), legs=LOOP, by_line={}, started=at("08:00")))
    assert verdict(body) == ("green", None)


def test_a_bus_nobody_saw_never_turns_green(follow, monkeypatch):
    # By the timetable the rider is on it; they may as well still be waiting.
    make_every_line_steady(follow.client, monkeypatch)
    body = ok(follow(at("08:50"), legs=LOOP, by_line={}, started=at("08:00")))
    assert body["legs"][0]["state"] == "riding"
    assert verdict(body) == ("orange", "first_bus_gps")


def test_a_bus_the_rider_missed_never_turns_green(follow):
    gone = PassedBus("T81a", MON, at("08:22"), at("08:22"), 0, True)
    by_line = {1081: ([], [gone])}
    body = ok(follow(at("08:50"), legs=LOOP, by_line=by_line, started=at("08:45")))
    assert body["missed"]["kind"] == "first_bus" and body["check"]["trust"] != "green"


@pytest.mark.parametrize(
    ("age", "expected"), [(5, ("green", None)), (19, ("orange", "first_bus_gps"))]
)
def test_after_the_change_the_next_bus_decides(follow, monkeypatch, age, expected):
    make_every_line_steady(follow.client, monkeypatch)
    by_line = {1021: ([], [GONE]), 1022: ([bus("T22a", "08:20", 0, age)], [])}
    body = ok(follow(at("08:17"), by_line=by_line, started=at("07:55")))
    assert body["current_leg"] == 1 and body["legs"][1]["state"] == "waiting"
    assert verdict(body) == expected
    assert len(body["check"]["connections"]) == 1  # the whole trip's, as before


def late_21(delay: int):
    return {
        1021: ([bus("T21a", "08:00", delay, 2)], []),
        1022: ([bus("T22a", "08:20", None, None), bus("T22b", "08:32", None, None)], []),
    }


def test_broken_change(follow):
    body = ok(follow(at("07:55"), by_line=late_21(9), started=at("07:50")))
    assert body["missed"] == {"kind": "change", "fallback_min": 12}
    assert ok(follow(at("07:55"), by_line=late_21(0)))["missed"] is None


def test_a_change_already_made_is_not_missed(follow):
    # On the second bus; the first's late figure would put the change behind it.
    body = ok(follow(at("08:25"), by_line=late_21(9), started=at("07:50")))
    assert body["current_leg"] == 1 and body["missed"] is None
    assert ok(follow(at("08:40"), by_line=late_21(9)))["missed"] is None  # arrived


def test_stride_down_estimates(follow):
    body = ok(follow(at("08:10"), down=True))
    assert all(leg["bus"]["source"] == "estimated" for leg in body["legs"])
    assert body["current_leg"] == 0


def test_errors(follow):
    assert_problem(follow(at("08:00"), legs=[{**LEGS[0], "trip_id": "nope"}]), 404, "NOT_FOUND")
    backwards = [{**LEGS[0], "board_code": 40010, "alight_code": 40001}]
    assert_problem(follow(at("08:00"), legs=backwards), 422, "VALIDATION")
    assert_problem(follow(at("08:00"), legs=LEGS * 2), 422, "VALIDATION")
    assert_problem(follow(at("08:00"), egress=61), 422, "VALIDATION")
    assert_problem(follow(at("08:00"), egress=-1), 422, "VALIDATION")
    naive = {"legs": LEGS, "egress_walk_min": 0, "started_at": "2026-12-07T08:00:00"}
    assert_problem(follow.client.post("/v1/journey-trackings", json=naive), 422, "VALIDATION")


def test_a_bus_without_gps_that_left_before_the_start_is_missed(follow):
    # No live data at all: the timetable says T21a left 08:00; the rider started 08:05.
    body = ok(follow(at("08:05"), by_line={}, started=at("08:05")))
    assert body["legs"][0]["bus"]["source"] == "estimated"
    assert body["missed"] == {"kind": "first_bus", "fallback_min": None}
    assert body["legs"][0]["state"] == "waiting"
    # Started before it left: not missed, even with no GPS.
    assert ok(follow(at("08:05"), by_line={}, started=at("07:58")))["missed"] is None
