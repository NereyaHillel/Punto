"""route_line: matching a trip's stops to its road shape. 0.001° of latitude ≈ 111 m."""

import pytest

from transit.route_line import LineCache, build_line

A, B = (32.000, 34.800), (32.010, 34.800)
BEND = (32.005, 34.806)


def near(p, q):
    assert p == pytest.approx(q, abs=2e-4)


def line(stops, shape):
    return build_line(stops, shape, max_m=100)


def test_follows_the_bend():
    got = line([A, B], [A, BEND, B])
    assert got.source == "road"
    assert BEND in got.points
    near(got.along(0, 0.5), BEND)
    near(got.along(0, 0.0), A)
    near(got.along(0, 1.0), B)


def test_no_shape_is_straight():
    got = line([A, B], None)
    assert (got.source, got.points) == ("stops", [A, B])
    near(got.along(0, 0.5), (32.005, 34.800))


def test_stop_far_from_the_road_makes_its_legs_straight():
    far = (32.010, 34.830)  # ~2.8 km off
    c = (32.020, 34.800)
    got = line([A, far, c], [A, BEND, B, c])
    assert got.source == "stops"
    near(got.along(0, 1.0), far)
    d = (32.030, 34.800)
    assert line([A, c, far, d], [A, c, d]).source == "mixed"


def test_two_way_street_uses_the_side_the_stop_is_on():
    # Up the street and back down the same coordinates. Right-hand traffic: going
    # north a stop is on the east side, coming back south it is on the west side.
    start, top, back = (32.000, 34.800), (32.020, 34.800), (32.000, 34.8001)
    east, west = (32.010, 34.8002), (32.010, 34.7998)
    shape = [start, top, start]
    assert line([start, east, back], shape).stop_m[1] == pytest.approx(1112, abs=30)
    assert line([start, west, back], shape).stop_m[1] == pytest.approx(3336, abs=30)


def test_loop_ends_at_the_end():
    shape = [A, (32.000, 34.810), (32.010, 34.810), B, A]
    got = line([A, (32.010, 34.810), A], shape)
    assert got.stop_m[0] == 0
    assert got.stop_m[2] == pytest.approx(got.stop_m[1] + 2055, abs=100)


def test_shape_in_the_wrong_direction_is_not_followed():
    mid = (32.005, 34.800)
    got = line([A, mid, B], [B, mid, A])
    assert got.source != "road"
    assert got.stop_m == sorted(got.stop_m)


def test_repeated_points_and_stops_on_one_spot():
    got = line([A, A, B], [A, A, B, B])
    assert got.stop_m[:2] == [0, 0]
    near(got.along(0, 0.5), A)


def test_a_stop_just_behind_the_previous_one_waits_there():
    first, behind = (32.0050, 34.800), (32.0049, 34.800)  # 11 m back along the road
    got = line([first, behind, B], [A, B])
    assert got.source == "road"
    assert got.stop_m[:2] == [0, 0]
    near(got.along(1, 0.0), first)


def test_inside_a_diagonal_roads_box_but_far_from_it():
    end = (32.010, 34.810)
    got = line([A, (32.001, 34.809), end], [A, end])
    assert got.source == "stops"


@pytest.mark.anyio
async def test_cache_builds_once_and_forgets_the_oldest():
    built = []

    def make(name):
        def build():
            built.append(name)
            return build_line([A, B], None, max_m=100)

        return build

    cache = LineCache(max_entries=1)
    for name in ("x", "x", "y", "x"):
        await cache.get(name, make(name))
    assert built == ["x", "y", "x"]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_stops_past_the_end_of_the_road():
    past, before = (32.01045, 34.800), (32.00991, 34.800)  # 50 m past B, 10 m short of it
    got = line([A, past, before], [A, B])
    assert got.source == "road"
    near(got.along(1, 1.0), B)


ROAD_STOPS = [(32.000, 34.800), (32.010, 34.800), (32.020, 34.800), (32.030, 34.800)]
ROAD = [
    (32.000, 34.800),
    (32.005, 34.803),
    (32.010, 34.800),
    (32.015, 34.803),
    (32.020, 34.800),
    (32.025, 34.803),
    (32.030, 34.800),
]


def test_between_road_line():
    got = line(ROAD_STOPS, ROAD)
    assert got.source == "road"
    cut = got.between(1, 3)
    assert cut[0] == got.along(1, 0.0)
    assert cut[-1] == got.along(2, 1.0)
    assert (32.015, 34.803) in cut and (32.025, 34.803) in cut
    assert (32.005, 34.803) not in cut


def test_between_straight_line():
    got = line(ROAD_STOPS, None)
    assert got.between(1, 3) == ROAD_STOPS[1:4]
    assert got.between(0, 1) == ROAD_STOPS[:2]
