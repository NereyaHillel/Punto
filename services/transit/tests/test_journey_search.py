"""The search (transfers design §3) on the journeys fixture."""

from datetime import date, timedelta

import pytest

from transit.journeys.raptor import Access, Found, search
from transit.journeys.timetable import build_network, build_trips, walk_seconds

pytestmark = pytest.mark.anyio

MON, TUE, SAT = date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 12)
ORIGIN, D, D3 = (32.0, 34.8), (32.1, 34.8), (32.12, 34.8)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def feed(journeys_engine, journeys_settings):
    network = await build_network(journeys_engine, journeys_settings)
    return network, await build_trips(journeys_engine, network), journeys_settings


def hms(text: str) -> int:
    h, m = text.split(":")
    return int(h) * 3600 + int(m) * 60


def ends(network, point, settings) -> list[Access]:
    return [Access(i, walk_seconds(m, settings)) for i, m in network.near(*point, 500)]


def plan_found(
    feed,
    *,
    depart: str | None = None,
    arrive_by: str | None = None,
    on: date = MON,
    to=D,
    window_min: int = 60,
    max_buses: int = 3,
) -> list[Found]:
    network, trips, settings = feed
    days = [(on + timedelta(days=k), k * 86400) for k in (-1, 0, 1)]
    if depart:
        t0, t1, kind = hms(depart), hms(depart) + window_min * 60, "depart_at"
    else:
        t0, t1, kind = hms(arrive_by) - window_min * 60, hms(arrive_by), "arrive_by"
    return search(
        network,
        trips,
        days,
        access=ends(network, ORIGIN, settings),
        egress=ends(network, to, settings),
        t0_s=t0,
        t1_s=t1,
        time_type=kind,
        max_buses=max_buses,
        min_slack_s=settings.transfer_min_slack_minutes * 60,
    )


def lines(f: Found) -> tuple[str, ...]:
    return tuple(r.line.short_name for r in f.rides)


async def test_direct_and_changes_are_found(feed):
    got = {lines(f) for f in plan_found(feed, depart="07:45")}
    assert {("10",), ("21", "22"), ("31", "32"), ("71", "72")} <= got


async def test_three_buses(feed):
    got = {lines(f) for f in plan_found(feed, depart="07:40", to=D3)}
    assert ("51", "52", "53") in got


async def test_max_buses(feed):
    assert plan_found(feed, depart="07:40", to=D3, max_buses=2) == []
    assert all(len(f.rides) <= 2 for f in plan_found(feed, depart="07:45", max_buses=2))


async def test_walk_longer_than_limit_is_not_a_change(feed):
    assert ("41", "42") not in {lines(f) for f in plan_found(feed, depart="07:45")}


async def test_minimum_slack(feed):
    # 21 reaches X1 at 08:15; 61 leaves X1 at 08:17: 2 min < 3 min
    assert ("21", "61") not in {lines(f) for f in plan_found(feed, depart="07:45")}


async def test_times_and_walks(feed):
    network, _, settings = feed
    f = next(f for f in plan_found(feed, depart="07:45") if lines(f) == ("31", "32"))
    assert f.walks == (walk_seconds(300, settings),)
    assert f.rides[0].board_s == hms("08:05") and f.rides[1].alight_s == hms("08:36")
    assert f.leave_s == hms("08:05") - f.access.walk_s
    assert f.arrive_s == hms("08:36") + f.egress.walk_s
    assert network.stops[f.access.stop].code == 40003


async def test_change_between_platforms(feed):
    _, _, settings = feed
    f = next(f for f in plan_found(feed, depart="07:45") if lines(f) == ("71", "72"))
    assert f.walks == (walk_seconds(60, settings),)


async def test_same_stop_change_has_no_walk(feed):
    f = next(f for f in plan_found(feed, depart="07:45") if lines(f) == ("21", "22"))
    assert f.walks == (0,)


async def test_loop_line(feed):
    found = plan_found(feed, depart="07:45")
    assert ("81",) in {lines(f) for f in found}
    for f in found:
        for r in f.rides:
            assert r.board_pos < r.alight_pos
            assert r.board_stop != r.alight_stop


async def test_search_across_midnight(feed):
    # Tuesday 00:30: Monday's trip at 24:40 (00:40 on Tuesday)
    found = plan_found(feed, depart="00:30", on=TUE)
    late = next(f for f in found if lines(f) == ("91",))
    assert late.rides[0].offset_s == -86400
    assert late.rides[0].board_s == hms("00:40")


async def test_arrive_by(feed):
    found = plan_found(feed, arrive_by="08:35")
    assert found and all(f.arrive_s <= hms("08:35") for f in found)
    assert ("21", "22") in {lines(f) for f in found}


async def test_saturday_is_empty(feed):
    assert plan_found(feed, depart="10:00", on=SAT) == []


async def test_nothing_after_the_window(feed):
    assert all(f.leave_s <= hms("07:50") for f in plan_found(feed, depart="07:40", window_min=10))


async def test_no_journey_back_to_the_start(feed):
    # Same point as origin and destination: the loop line 81 passes O1 twice, but
    # riding from O1 back to O1 is not a journey.
    assert plan_found(feed, depart="07:45", to=ORIGIN) == []
