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
