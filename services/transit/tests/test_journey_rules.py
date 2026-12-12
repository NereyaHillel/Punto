"""Journeys and the rules that pick them (transfers design §4)."""

from datetime import date, datetime, timedelta

import numpy as np
import pytest

from transit.journeys.choose import Connection, Journey, Leg, LegCall, choose, to_journey
from transit.journeys.raptor import Access, search
from transit.journeys.timetable import LineInfo, build_network, build_trips, walk_seconds
from transit.planner import Walk, walk
from transit.settings import Settings
from transit.trip_candidates import TZ, Point, StopPoint, WalkRule

MON = date(2026, 12, 7)
SETTINGS = Settings(_env_file=None)
STOP = StopPoint(1, "תחנה", None, 32.0, 34.8)


def at(text: str) -> datetime:
    h, m = text.split(":")
    return datetime(2026, 12, 7, int(h), int(m), tzinfo=TZ)


def j(
    lines: tuple[str, ...],
    leave: str,
    arrive: str,
    *,
    walk_m: int = 300,
    slack: tuple[int, ...] = (),
    slower: bool = False,
) -> Journey:
    """A journey with only what the rules read."""
    legs = tuple(
        Leg(
            line=LineInfo(1000 + i, 3, name),
            headsign="",
            trip_id=f"{name}-{leave}",
            service_date=MON,
            board=LegCall(STOP, at(leave), at(leave)),
            alight=LegCall(STOP, at(arrive), at(arrive)),
            trip_start=at(leave),
        )
        for i, name in enumerate(lines)
    )
    slacks = slack or tuple(5 for _ in lines[1:])
    connections = tuple(Connection(Walk(0, 0), s, None) for s in slacks)
    leave_at, arrive_at = at(leave), at(arrive)
    return Journey(
        legs=legs,
        connections=connections,
        access=Walk(100, 2),
        egress=Walk(100, 2),
        leave_at=leave_at,
        arrive_at=arrive_at,
        total_min=int((arrive_at - leave_at).total_seconds() // 60),
        walk_m=walk_m,
        slower_than_walking=slower,
    )


def names(journeys: list[Journey]) -> list[tuple[str, ...]]:
    return [tuple(leg.line.short_name for leg in x.legs) for x in journeys]


def pick(journeys, *, sort="fastest", time_type="depart_at", time="07:30", now="07:30"):
    return choose(
        journeys, time=at(time), time_type=time_type, sort=sort, settings=SETTINGS, now=at(now)
    )


def test_one_per_line_sequence():
    got = pick([j(("21", "22"), "08:00", "08:40"), j(("21", "22"), "08:05", "08:30")])
    assert len(got) == 1 and got[0].arrive_at == at("08:30")


def test_buffer_before_minutes():
    tight = j(("21", "22"), "08:00", "08:30", slack=(3,))
    safe = j(("21", "22"), "07:55", "08:33", slack=(9,))
    assert pick([tight, safe]) == [safe]


def test_buffer_rule_respects_its_limit():
    tight = j(("21", "22"), "08:00", "08:30", slack=(3,))
    late = j(("21", "22"), "07:55", "08:36", slack=(9,))  # 6 min > transfer_prefer_slack_minutes
    assert pick([tight, late]) == [tight]


def test_direct_is_kept():
    changes = [j((f"{n}", "9"), "08:00", f"08:{20 + n}") for n in range(5)]
    direct = j(("10",), "08:00", "08:30")  # 10 min after the fastest (08:20)
    got = pick([*changes, direct])
    assert len(got) == 5 and ("10",) in names(got)


def test_direct_too_slow_is_not_forced():
    changes = [j((f"{n}", "9"), "08:00", f"08:{20 + n}") for n in range(5)]
    direct = j(("10",), "08:00", "08:40")  # 20 min after the fastest
    assert ("10",) not in names(pick([*changes, direct]))


def test_slower_than_walking_goes_last_but_stays():
    slow = j(("10",), "08:00", "08:10", slower=True)
    other = j(("21", "22"), "08:00", "08:30")
    assert names(pick([slow, other])) == [("21", "22"), ("10",)]


def test_fewer_buses_break_a_tie():
    assert names(pick([j(("21", "22"), "08:00", "08:30"), j(("10",), "08:00", "08:30")]))[0] == (
        "10",
    )


def test_least_walking_sort():
    near = j(("10",), "08:00", "08:40", walk_m=100)
    fast = j(("21", "22"), "08:00", "08:30", walk_m=900)
    assert names(pick([fast, near], sort="least_walking")) == [("10",), ("21", "22")]


def test_arrive_by_sort():
    early = j(("10",), "07:40", "08:20")
    late = j(("21", "22"), "07:50", "08:25")
    got = pick([early, late], time_type="arrive_by", time="08:30", now="07:00")
    assert names(got) == [("21", "22"), ("10",)]


def test_not_catchable_dropped():
    gone = j(("10",), "07:20", "07:50")  # leaves before now (07:30) for an arrive-by search
    assert pick([gone], time_type="arrive_by", time="08:30") == []


def test_max_options():
    many = [j((f"{n}",), "08:00", f"08:{10 + n}") for n in range(8)]
    assert len(pick(many)) == SETTINGS.max_options


def test_journey_id():
    x = j(("21", "22"), "08:00", "08:30")
    assert x.id == "21-08:00@2026-12-07+22-08:00@2026-12-07"


# --- to_journey on the fixture -------------------------------------------------------------


@pytest.fixture
def anyio_backend():
    return "asyncio"


ORIGIN, DEST = Point(32.0, 34.8), Point(32.1, 34.8)


async def _journeys(engine, settings, depart="07:45"):
    network = await build_network(engine, settings)
    trips = await build_trips(engine, network)
    days = [(MON + timedelta(days=k), k * 86400) for k in (-1, 0, 1)]
    runs = {d: trips.runs(d) for d, _ in days}
    h, m = depart.split(":")
    t0 = int(h) * 3600 + int(m) * 60
    found = search(
        network,
        trips,
        days,
        access=[Access(i, walk_seconds(d, settings)) for i, d in network.near(32.0, 34.8, 500)],
        egress=[Access(i, walk_seconds(d, settings)) for i, d in network.near(32.1, 34.8, 500)],
        t0_s=t0,
        t1_s=t0 + 3600,
        time_type="depart_at",
        max_buses=3,
        min_slack_s=180,
        runs=np.vstack([runs[d] for d, _ in days]),
    )
    walk_direct = Walk(14300, 172)
    rule = WalkRule(settings.walk_detour_factor, settings.walk_speed_kmh)
    access = {i: walk(d, rule) for i, d in network.near(32.0, 34.8, 500)}
    egress = {i: walk(d, rule) for i, d in network.near(32.1, 34.8, 500)}
    return [
        to_journey(
            f,
            network,
            trips,
            request_date=MON,
            access=access,
            egress=egress,
            settings=settings,
            walk_direct=walk_direct,
            runs=runs,
        )
        for f in found
    ]


@pytest.mark.anyio
async def test_to_journey_on_fixture(journeys_engine, journeys_settings):
    journeys = await _journeys(journeys_engine, journeys_settings)
    x = next(x for x in journeys if names([x]) == [("31", "32")])
    assert x.access == Walk(260, 4)  # 200 m x 1.3 at 5 km/h
    assert x.connections[0].walk == Walk(390, 5)  # 300 m between Y1 and Y2
    assert x.connections[0].slack_min == 24 - 15 - 5
    assert x.legs[0].board.stop.code == 40003 and x.legs[1].alight.stop.code == 40002
    assert x.legs[0].board.time == at("08:05") == x.legs[0].board.scheduled_time
    assert x.leave_at == at("08:01") and x.arrive_at == at("08:38")
    assert x.total_min == 37
    assert x.walk_m == 260 + 390 + 130
    assert x.legs[0].trip_id == "T31a" and x.legs[0].trip_start == at("08:05")
    assert not x.slower_than_walking


@pytest.mark.anyio
async def test_to_journey_uses_the_real_change_walk(
    journeys_engine, journeys_settings, journeys_db
):
    from conftest import write_footpaths

    write_footpaths(journeys_db, {(40011, 40012): 450, (40012, 40011): 450})
    journeys = await _journeys(journeys_engine, journeys_settings)
    x = next(x for x in journeys if names([x]) == [("31", "32")])
    assert x.connections[0].walk == Walk(450, 6)  # the footpath's distance, as searched
    assert x.connections[0].slack_min == 24 - 15 - 6


@pytest.mark.anyio
async def test_fallback_minutes(journeys_engine, journeys_settings):
    journeys = await _journeys(journeys_engine, journeys_settings)
    x = next(x for x in journeys if names([x]) == [("21", "22")])
    assert x.connections[0].fallback_min == 12  # the next 22 leaves X1 at 08:32
    y = next(x for x in journeys if names([x]) == [("31", "32")])
    assert y.connections[0].fallback_min is None  # no later 32


def test_buffer_rule_for_arrive_by():
    tight = j(("21", "22"), "08:00", "08:20", slack=(3,))
    safe = j(("21", "22"), "07:57", "08:15", slack=(9,))  # leaves 3 min earlier: within 5
    got = pick([tight, safe], time_type="arrive_by", time="08:30", now="07:00")
    assert got == [safe]


@pytest.mark.anyio
async def test_no_next_bus_from_the_last_stop(journeys_engine, journeys_settings):
    from transit.journeys.choose import next_bus_after

    network = await build_network(journeys_engine, journeys_settings)
    trips = await build_trips(journeys_engine, network)
    d1 = network.index_of_code(40002)
    # Line 22 ends at D1: nobody boards it there.
    assert next_bus_after(trips, trips.runs(MON), d1, (3, "22"), 0, ahead_min=1440) is None
