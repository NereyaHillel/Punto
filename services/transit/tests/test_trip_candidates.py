"""Candidate queries against the planner fixture (fixtures/gtfs/planner/)."""

from datetime import date, datetime, timedelta

import pytest

from transit.db import make_engine
from transit.planner import service_windows
from transit.trip_candidates import (
    TZ,
    Point,
    WalkRule,
    count_stops_near,
    find_candidates,
    find_next_departure,
    instant,
    timetable_loaded,
)

pytestmark = pytest.mark.anyio

ORIGIN, DEST = Point(32.0, 34.8), Point(32.045, 34.8)
RULE = WalkRule(1.3, 5)
MON, TUE = date(2026, 12, 7), date(2026, 12, 8)
FRI, SAT, SUN = date(2026, 12, 11), date(2026, 12, 12), date(2026, 12, 13)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def at(h: int, m: int, d: date = MON) -> datetime:
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


async def _connect(url):
    engine = make_engine(url)
    conn = await engine.connect()
    return engine, conn


@pytest.fixture
async def conn(planner_db):
    engine, conn = await _connect(planner_db)
    yield conn
    await conn.close()
    await engine.dispose()


async def trips(conn, start, end, time_type="depart_at", radius=500) -> set[str]:
    rows = await find_candidates(
        conn,
        origin=ORIGIN,
        destination=DEST,
        radius_m=radius,
        windows=service_windows(start, end),
        time_type=time_type,
    )
    return {r.trip_id for r in rows}


async def test_timetable_loaded(conn):
    assert await timetable_loaded(conn) is True


async def test_timetable_not_loaded(timetable_db):
    engine, conn = await _connect(timetable_db)
    try:
        assert await timetable_loaded(conn) is False
    finally:
        await conn.close()
        await engine.dispose()


@pytest.mark.parametrize(("radius", "n"), [(300, 1), (500, 2), (800, 4)])
async def test_count_stops_near(conn, radius, n):
    assert await count_stops_near(conn, ORIGIN, radius) == n


async def test_depart_at_window(conn):
    assert await trips(conn, at(8, 25), at(9, 0)) == {"L1x", "L1b", "L2b"}


async def test_arrive_by_window(conn):
    assert await trips(conn, at(8, 25), at(9, 0), "arrive_by") == {"L1x", "L1b", "L2a", "L2b"}


async def test_candidate_fields(conn):
    rows = await find_candidates(
        conn,
        origin=ORIGIN,
        destination=DEST,
        radius_m=500,
        windows=service_windows(at(8, 0), at(8, 10)),
        time_type="depart_at",
    )
    [l1a] = [r for r in rows if r.trip_id == "L1a"]
    assert (l1a.short_name, l1a.line_ref, l1a.agency_id, l1a.headsign) == ("1", 101, 3, "North")
    assert (l1a.board.code, l1a.board_s, l1a.alight.code, l1a.alight_s) == (
        30001,
        29400,
        30004,
        30000,
    )
    assert l1a.service_date == MON
    assert (l1a.board.lat, l1a.board.lon, l1a.board.name_en) == (32.0036, 34.8, None)


async def test_no_reverse_trip_no_drop_off_stop_no_other_destination(conn):
    found = await trips(conn, at(8, 0), at(9, 0))
    assert found == {"L1a", "L1b", "L1x", "L2a", "L2b"}  # not L2r, L1c, L3a, L4a


async def test_previous_service_date(conn):
    rows = await find_candidates(
        conn,
        origin=ORIGIN,
        destination=DEST,
        radius_m=500,
        windows=service_windows(at(0, 30, TUE), at(1, 30, TUE)),
        time_type="depart_at",
    )
    assert [(r.trip_id, r.service_date, r.board_s) for r in rows] == [("L2n", MON, 88800)]


async def test_calendar(conn):
    assert await trips(conn, at(9, 30, SAT), at(10, 30, SAT)) == set()
    assert await trips(conn, at(9, 30, FRI), at(10, 30, FRI)) == {"L2f"}


async def test_radius(conn):
    assert await trips(conn, at(8, 0), at(9, 0), radius=300) == {"L2a", "L2b"}
    assert "L4a" in await trips(conn, at(8, 0), at(9, 0), radius=800)


async def next_dep(conn, after, origin=ORIGIN, radius=500, max_s=79 * 60):
    found = await find_next_departure(
        conn,
        origin=origin,
        destination=DEST,
        radius_m=radius,
        after=after,
        until=after + timedelta(days=7),
        rule=RULE,
        max_door_to_door_s=max_s,
    )
    return found and found.candidate


async def test_next_departure_at_night(conn):
    night = await next_dep(conn, at(23, 0))
    assert (night.trip_id, instant(night.service_date, night.board_s)) == ("L2n", at(0, 40, TUE))


async def test_next_departure_after_shabbat(conn):
    nxt = await next_dep(conn, at(9, 30, SAT))
    assert (nxt.trip_id, nxt.service_date) == ("L2a", SUN)


async def test_next_departure_is_catchable(conn):
    assert (await next_dep(conn, at(8, 4), radius=300)).trip_id == "L2b"  # L2a 08:05 needs 08:06


async def test_next_departure_none_without_route(conn):
    assert await next_dep(conn, at(8, 0), origin=Point(32.1, 34.9)) is None


async def test_loop_trip_keeps_stop_order(conn):
    # L6a (Fridays): B1 09:00 -> A2 09:20 -> A1 09:40 -> FAR. A1 is near the origin too, but
    # comes after A2: boarding there to reach A2 is going backwards.
    rows = await find_candidates(
        conn,
        origin=ORIGIN,
        destination=DEST,
        radius_m=500,
        windows=service_windows(at(8, 30, FRI), at(9, 50, FRI)),
        time_type="depart_at",
    )
    assert {(r.trip_id, r.board.code, r.alight.code) for r in rows if r.trip_id == "L6a"} == {
        ("L6a", 30002, 30003)
    }


async def test_next_departure_prefers_rides_that_beat_walking(conn):
    # Monday 23:00 at radius 300: L2n (00:40, 2 + 25 + 2 = 29 min door to door).
    fast = await find_next_departure(
        conn,
        origin=ORIGIN,
        destination=DEST,
        radius_m=300,
        after=at(23, 0),
        until=at(23, 0) + timedelta(days=7),
        rule=RULE,
        max_door_to_door_s=29 * 60,
    )
    assert (fast.candidate.trip_id, fast.beats_walking) == ("L2n", True)
    slow = await find_next_departure(
        conn,
        origin=ORIGIN,
        destination=DEST,
        radius_m=300,
        after=at(23, 0),
        until=at(23, 0) + timedelta(days=7),
        rule=RULE,
        max_door_to_door_s=20 * 60,  # nothing that fast (L6a on Friday takes 24 min)
    )
    assert (slow.candidate.trip_id, slow.beats_walking) == ("L2n", False)


async def test_no_service_windows_means_no_candidates():
    point = Point(32.0, 34.8)
    found = await find_candidates(
        None, origin=point, destination=point, radius_m=500, windows=[], time_type="depart_at"
    )
    assert found == []
