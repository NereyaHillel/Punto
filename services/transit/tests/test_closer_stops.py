"""The same buses with less walking (closer-stops design), on tiny hand-made timetables."""

import pytest
from test_journey_kernel import DAY, H8, tiny

from transit.journeys.closer import Reach, closer_stops
from transit.journeys.raptor import Access, Found, Ride
from transit.planner import Walk
from transit.settings import Settings

S = Settings(_env_file=None, database_url="postgresql://x/x")
ANY_TIME = Reach(H8 - 3600)
NEAR, FAR = Walk(200, 3), Walk(600, 8)


def found(trips, rides, access, egress, walks=()) -> Found:
    """`rides`: (pattern, board_pos, alight_pos), each on the pattern's first trip."""
    made = tuple(Ride(trips, p, 0, b, a, DAY, 0) for p, b, a in rides)
    first = Access(made[0].board_stop, access[made[0].board_stop].walk_min * 60)
    last = Access(made[-1].alight_stop, egress[made[-1].alight_stop].walk_min * 60)
    leave, arrive = made[0].board_s - first.walk_s, made[-1].alight_s + last.walk_s
    return Found(first, made, tuple(walks), last, leave, arrive)


def tidy(network, x, access, egress, reach=ANY_TIME) -> Found:
    [got] = closer_stops([x], network, access=access, egress=egress, reach=reach, settings=S)
    return got


# --- the first and the last stop -------------------------------------------------------------


def one_bus(*, at_0=-120, at_2=600, at_3=780):
    """A line past stops 0-3, there at H8 + these seconds (stop 1: H8)."""
    return tiny(4, [([0, 1, 2, 3], [[H8 + at_0, H8, H8 + at_2, H8 + at_3]])], {})


def start(at_0: int, leave_from: int, access=None) -> Found:
    """The rider boards at 1 (600 m, 8 min); 0 is 200 m (3 min) away."""
    network, trips = one_bus(at_0=at_0)
    access, egress = access or {0: NEAR, 1: FAR}, {2: FAR}
    x = found(trips, [(0, 1, 2)], access, egress)
    return tidy(network, x, access, egress, Reach(leave_from))


def end(at_3: int, arrive_by: int | None = None, egress=None) -> Found:
    network, trips = one_bus(at_3=at_3)
    access, egress = {1: FAR}, egress or {2: FAR, 3: NEAR}
    x = found(trips, [(0, 1, 2)], access, egress)
    return tidy(network, x, access, egress, Reach(H8 - 3600, arrive_by))


def test_boards_at_the_closer_stop():
    got = start(-120, H8 - 3600)
    assert got.rides[0].board_stop == 0 and got.access == Access(0, 180)
    assert got.leave_s == H8 - 300
    assert got.rides[0].alight_stop == 2 and got.arrive_s == H8 + 1080


@pytest.mark.parametrize(
    ("at_0", "leave_from", "board"),
    [
        pytest.param(-420, H8 - 3600, 0, id="two-minutes-longer-is-allowed"),
        pytest.param(-480, H8 - 3600, 1, id="three-minutes-longer-is-not"),
        pytest.param(-420, H8 - 480, 1, id="never-before-the-rider-can-leave"),
        pytest.param(-420, H8, 1, id="a-missed-bus-may-not-leave-earlier"),
        pytest.param(-120, H8, 0, id="a-missed-bus-may-leave-later"),
    ],
)
def test_the_first_stop_is_still_reached(at_0, leave_from, board):
    assert start(at_0, leave_from).rides[0].board_stop == board


def test_gets_off_at_the_closer_stop():
    got = end(780)
    assert got.rides[0].alight_stop == 3 and got.egress == Access(3, 180)
    assert got.arrive_s == H8 + 960


@pytest.mark.parametrize(("arrive_by", "alight"), [(1080, 2), (1200, 3)])
def test_never_arrives_after_the_asked_time(arrive_by, alight):
    assert end(1020, H8 + arrive_by).rides[0].alight_stop == alight


def test_both_ends_share_the_two_minutes():
    # The start: 2 min longer, 400 m less. The end: 1 min longer, 300 m less.
    network, trips = one_bus(at_0=-420, at_3=960)
    access, egress = {0: NEAR, 1: FAR}, {2: Walk(500, 8), 3: NEAR}
    got = tidy(network, found(trips, [(0, 1, 2)], access, egress), access, egress)
    assert (got.rides[0].board_stop, got.rides[0].alight_stop) == (0, 2)


@pytest.mark.parametrize(("metres", "board"), [(551, 1), (550, 0)])
def test_a_small_saving_is_not_worth_it(metres, board):
    access = {0: Walk(metres, 7), 1: FAR}
    assert start(-120, H8 - 3600, access).rides[0].board_stop == board


def test_only_where_the_bus_lets_people_on_and_off():
    network, trips = one_bus()
    access, egress = {0: NEAR, 1: FAR}, {2: FAR, 3: NEAR}
    trips.patterns[0].pickup[0] = False
    trips.patterns[0].dropoff[3] = False
    x = found(trips, [(0, 1, 2)], access, egress)
    assert tidy(network, x, access, egress) is x


def test_a_stop_the_rider_chose_stays():
    network, trips = one_bus()
    access, egress = {1: FAR}, {2: FAR}  # the only ones the planner was given
    x = found(trips, [(0, 1, 2)], access, egress)
    assert tidy(network, x, access, egress) is x


def test_a_line_that_passes_a_stop_twice():
    times = [H8 - 120, H8, H8 + 300, H8 + 900]
    network, trips = tiny(3, [([0, 1, 0, 2], [times])], {})
    access, egress = {0: NEAR, 1: FAR}, {2: FAR}
    got = tidy(network, found(trips, [(0, 1, 3)], access, egress), access, egress)
    assert (got.rides[0].board_pos, got.rides[0].alight_pos) == (2, 3)  # the shorter trip


# --- changes ---------------------------------------------------------------------------------


HERE = Walk(0, 0)


def change(b_line, walks, *, a_at_2=720, no_drop=(), no_pick=()) -> tuple[Found, Found]:
    """Line A on stops 0-2 at 0, 600 and `a_at_2`; line B is `b_line` (stops, times). The
    rider leaves A at 1, walks to 3 and boards B there, to 4. (before, after)"""
    stops, times = b_line
    network, trips = tiny(
        6,
        [([0, 1, 2], [[H8, H8 + 600, H8 + a_at_2]]), (stops, [[H8 + t for t in times]])],
        walks,
    )
    for i in no_drop:
        trips.patterns[0].dropoff[i] = False
    for i in no_pick:
        trips.patterns[1].pickup[i] = False
    access, egress = {0: HERE}, {4: HERE}
    at = stops.index(3)
    x = found(trips, [(0, 0, 1), (1, at, at + 1)], access, egress, (walks[1, 3],))
    return x, tidy(network, x, access, egress)


def stops_of(x: Found) -> list[tuple[int, int]]:
    return [(r.board_stop, r.alight_stop) for r in x.rides]


SHARED = [2, 3, 4]  # line B also stops at 2, like line A


def test_changes_at_the_shared_stop():
    before, got = change((SHARED, [1020, 1200, 1800]), {(1, 3): 300})  # 300 s to spare, as before
    assert stops_of(got) == [(0, 2), (2, 4)] and got.walks == (0,)
    assert (got.leave_s, got.arrive_s) == (before.leave_s, before.arrive_s)


def test_a_change_never_gets_tighter():
    before, got = change((SHARED, [1019, 1200, 1800]), {(1, 3): 300})
    assert got is before


def test_a_shorter_walk_between_other_stops():
    _, got = change(([5, 3, 4], [1100, 1200, 1800]), {(1, 3): 300, (2, 5): 60})
    assert stops_of(got) == [(0, 2), (5, 4)] and got.walks == (60,)


def test_only_walks_the_planner_allows():
    before, got = change(([5, 3, 4], [1100, 1200, 1800]), {(1, 3): 300})
    assert got is before


@pytest.mark.parametrize(("metres", "moves"), [(49, False), (50, True)])
def test_a_change_saves_at_least_fifty_metres(metres, moves):
    before, got = change((SHARED, [1190, 1200, 1800]), {(1, 3): metres}, a_at_2=610)
    assert (got is not before) == moves


@pytest.mark.parametrize("closed", [{"no_drop": [2]}, {"no_pick": [0]}])
def test_a_change_respects_where_the_bus_stops_for_people(closed):
    before, got = change((SHARED, [1020, 1200, 1800]), {(1, 3): 300}, **closed)
    assert got is before


def test_the_roomier_of_two_equal_walks():
    # A passes 2 and then 5, B passes both too: changing at 2 leaves more time.
    network, trips = tiny(
        6,
        [
            ([0, 1, 2, 5], [[H8, H8 + 600, H8 + 660, H8 + 720]]),
            ([5, 2, 3, 4], [[H8 + 1100, H8 + 1190, H8 + 1200, H8 + 1800]]),
        ],
        {(1, 3): 300},
    )
    access, egress = {0: HERE}, {4: HERE}
    x = found(trips, [(0, 0, 1), (1, 2, 3)], access, egress, (300,))
    assert stops_of(tidy(network, x, access, egress)) == [(0, 2), (2, 4)]


def test_three_buses_keep_their_order():
    # A 0-1-2, B 2-3-4-5, C 5-6-7. Found: A to 1, walk to 3, B to 4, walk to 6, C to 7.
    network, trips = tiny(
        8,
        [
            ([0, 1, 2], [[H8, H8 + 600, H8 + 700]]),
            ([2, 3, 4, 5], [[H8 + 1100, H8 + 1200, H8 + 1800, H8 + 1900]]),
            ([5, 6, 7], [[H8 + 2300, H8 + 2400, H8 + 3000]]),
        ],
        {(1, 3): 300, (4, 6): 300},
    )
    access, egress = {0: HERE}, {7: HERE}
    x = found(trips, [(0, 0, 1), (1, 1, 2), (2, 1, 2)], access, egress, (300, 300))
    got = tidy(network, x, access, egress)
    assert stops_of(got) == [(0, 2), (2, 5), (5, 7)] and got.walks == (0, 0)
    assert all(r.board_pos < r.alight_pos for r in got.rides)
    assert (got.leave_s, got.arrive_s) == (x.leave_s, x.arrive_s)


def test_a_change_stays_before_the_next_one():
    # B goes 3, 4, 2: it reaches the stop it shares with A only after the rider left it.
    network, trips = tiny(
        6,
        [
            ([0, 1, 2], [[H8, H8 + 600, H8 + 700]]),
            ([3, 4, 2], [[H8 + 1200, H8 + 1800, H8 + 1900]]),
        ],
        {(1, 3): 300},
    )
    access, egress = {0: HERE}, {4: HERE}
    x = found(trips, [(0, 0, 1), (1, 0, 1)], access, egress, (300,))
    assert tidy(network, x, access, egress) is x
