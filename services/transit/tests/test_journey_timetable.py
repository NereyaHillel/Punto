"""The timetable in memory (transfers design §2) on the journeys fixture."""

from datetime import date

import numpy as np
import pytest

from transit.journeys.timetable import build_day, build_network, walk_seconds

pytestmark = pytest.mark.anyio

MON, FRI, SAT = date(2026, 12, 7), date(2026, 12, 11), date(2026, 12, 12)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def first(net, code: int) -> int:
    return net.index_of_code(code)[0]


async def test_network_has_every_stop_and_footpaths(journeys_engine, journeys_settings):
    net = await build_network(journeys_engine, journeys_settings)
    assert {s.code for s in net.stops} >= {40001, 40002, 40010, 40011, 40012, 40020}
    y1, y2 = first(net, 40011), first(net, 40012)
    assert dict(net.footpaths[y1])[y2] == walk_seconds(300, journeys_settings)
    assert dict(net.footpaths[y2])[y1] == walk_seconds(300, journeys_settings)
    z1, z2 = first(net, 40013), first(net, 40014)
    assert z2 not in dict(net.footpaths[z1])  # 500 m > transfer_walk_max_m
    assert all(other != i for i, paths in enumerate(net.footpaths) for other, _ in paths)


async def test_platforms_of_one_station_are_a_real_walk(journeys_engine, journeys_settings):
    net = await build_network(journeys_engine, journeys_settings)
    a, b = net.index_of_code(40020)
    walk = dict(net.footpaths[a])[b]
    assert walk == walk_seconds(60, journeys_settings) > 0


async def test_walk_seconds_rule(journeys_settings):
    # 300 m x 1.3 = 390 m at 5 km/h = 4.68 min -> 5 min
    assert walk_seconds(300, journeys_settings) == 300


async def test_near(journeys_engine, journeys_settings):
    net = await build_network(journeys_engine, journeys_settings)
    near = {net.stops[i].code: round(m) for i, m in net.near(32.0, 34.8, 500)}
    assert near == {40001: 100, 40003: 200}


async def test_day_has_only_that_days_trips(journeys_engine, journeys_settings):
    net = await build_network(journeys_engine, journeys_settings)
    monday = await build_day(journeys_engine, net, MON)
    saturday = await build_day(journeys_engine, net, SAT)
    friday = await build_day(journeys_engine, net, FRI)
    assert {p.line.short_name for p in monday.patterns} >= {"10", "21", "22", "31", "91"}
    assert saturday.patterns == []
    assert {p.line.short_name for p in friday.patterns} == {"10"}
    assert monday.service_date == MON
    assert monday.nbytes() > 0


async def test_patterns_keep_stop_order_and_sorted_trips(journeys_engine, journeys_settings):
    net = await build_network(journeys_engine, journeys_settings)
    monday = await build_day(journeys_engine, net, MON)
    loop = next(p for p in monday.patterns if p.line.short_name == "81")
    assert [net.stops[i].code for i in loop.stops] == [40001, 40030, 40001, 40002]
    two = next(p for p in monday.patterns if p.line.short_name == "22")
    assert two.trip_ids == ["T22a", "T22b"]
    assert (np.diff(two.dep[:, 0]) >= 0).all()
    late = next(p for p in monday.patterns if p.line.short_name == "91")
    assert late.dep[0, 0] == 24 * 3600 + 40 * 60  # seconds after the service date's midnight
    assert late.line.line_ref == 1091
    assert not late.pickup[-1] and not late.dropoff[0]


async def test_by_stop_index(journeys_engine, journeys_settings):
    net = await build_network(journeys_engine, journeys_settings)
    monday = await build_day(journeys_engine, net, MON)
    x1 = first(net, 40010)
    served = {monday.patterns[p].line.short_name for p, _ in monday.by_stop[x1]}
    assert served == {"21", "22", "51", "52", "61"}
    for p, pos in monday.by_stop[x1]:
        assert monday.patterns[p].stops[pos] == x1


# --- real change walks (walking-routes design) ---------------------------------------------

Y_REAL = {(40011, 40012): 450, (40012, 40011): 450}


async def test_store_uses_footpaths_of_this_feed(journeys_engine, journeys_settings, journeys_db):
    from conftest import write_footpaths

    from transit.walking import walk_from_distance

    write_footpaths(journeys_db, Y_REAL)
    net = await build_network(journeys_engine, journeys_settings)
    y1, y2 = first(net, 40011), first(net, 40012)
    assert net.footpath(y1, y2) == (450, walk_from_distance(450, 5).walk_min * 60)
    assert dict(net.footpaths[y1])[y2] == walk_from_distance(450, 5).walk_min * 60


async def test_store_ignores_footpaths_of_another_feed(
    journeys_engine, journeys_settings, journeys_db
):
    from conftest import write_footpaths

    write_footpaths(journeys_db, Y_REAL, same_feed=False)
    net = await build_network(journeys_engine, journeys_settings)
    y1, y2 = first(net, 40011), first(net, 40012)
    assert net.footpath(y1, y2) == (390, walk_seconds(300, journeys_settings))  # 300 m x 1.3
    o1, o2 = first(net, 40001), first(net, 40003)
    assert net.footpath(o1, o2) is not None


async def test_dropped_pair_stays_dropped(journeys_engine, journeys_settings, journeys_db):
    from conftest import write_footpaths

    write_footpaths(journeys_db, Y_REAL)  # O1-O2 (300 m straight) is not in the table
    net = await build_network(journeys_engine, journeys_settings)
    assert net.footpath(first(net, 40001), first(net, 40003)) is None
    assert net.footpath(first(net, 40001), first(net, 40011)) is None


async def test_store_rebuilds_when_footpaths_change(
    journeys_engine, journeys_settings, journeys_db
):
    from conftest import touch_footpaths, write_footpaths

    from transit.journeys.store import JourneyStore

    write_footpaths(journeys_db, Y_REAL)
    store = JourneyStore(journeys_engine, journeys_settings)
    await store.build_now(MON)
    held = store.snapshot()
    await store.refresh(MON)
    assert store.snapshot() is held
    touch_footpaths(journeys_db)
    await store.refresh(MON)
    assert store.snapshot() is not held
    assert store.snapshot().footpaths_at > held.footpaths_at


async def test_change_walk(journeys_engine, journeys_settings, journeys_db):
    from conftest import write_footpaths

    from transit.journeys.timetable import change_walk
    from transit.planner import Walk

    write_footpaths(journeys_db, Y_REAL)
    net = await build_network(journeys_engine, journeys_settings)
    y1, y2 = first(net, 40011), first(net, 40012)
    p1, p2 = net.index_of_code(40020)
    assert change_walk(net, y1, y2, journeys_settings) == Walk(450, 6)
    assert change_walk(net, y1, y1, journeys_settings) == Walk(0, 0)
    # Not a footpath (the table has no P pair): the estimate, as before.
    assert change_walk(net, p1, p2, journeys_settings) == Walk(78, 1)
    assert net.index_at(40011, 32.05, 34.8) == y1
    assert net.index_at(40020, 32.04054, 34.8) == p2
    assert net.index_at(40020, 31.0, 34.8) is None


async def test_reading_the_footpaths_has_no_statement_timeout(
    journeys_engine, journeys_settings, journeys_db
):
    from conftest import write_footpaths
    from sqlalchemy import event

    write_footpaths(journeys_db, Y_REAL)
    seen: list[str] = []
    event.listen(journeys_engine.sync_engine, "before_cursor_execute", lambda *a: seen.append(a[2]))
    await build_network(journeys_engine, journeys_settings)
    off = next(i for i, s in enumerate(seen) if "statement_timeout" in s)
    assert off < next(i for i, s in enumerate(seen) if "FROM walking.footpaths f" in s)
