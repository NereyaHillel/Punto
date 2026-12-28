"""The same lines with more time to change (roomier-changes design), on tiny hand-made
timetables."""

import numpy as np
import pytest
from test_journey_kernel import DAY, H8, tiny

from transit.journeys.raptor import Access, Found, Ride
from transit.journeys.roomier import roomier
from transit.journeys.trust import ChangeFacts, connection_risk, room_needed
from transit.reliability import Figure
from transit.settings import Settings

S = Settings(_env_file=None, database_url="postgresql://x/x")
MIN = 60


def trips_at(ride_min: int, *starts: int) -> list[list[int]]:
    return [[H8 + s * MIN, H8 + (s + ride_min) * MIN] for s in starts]


def two_buses(firsts, seconds, first: int, second: int, walk_min: int = 0):
    """Line 0 (10 min) to the change, `walk_min` on foot, line 1 (10 min) to the end; both
    leave at these minutes after 8:00. The route takes buses number `first` and `second`."""
    lines = [([0, 1], trips_at(10, *firsts)), ([2, 3], trips_at(10, *seconds))]
    _, trips = tiny(4, lines, {(1, 2): walk_min * MIN})
    return route(trips, (first, second), (walk_min * MIN,))


def route(trips, taken, walks) -> Found:
    rides = tuple(Ride(trips, p, t, 0, 1, DAY, 0) for p, t in enumerate(taken))
    access, egress = Access(0, 120), Access(rides[-1].alight_stop, 180)
    return Found(access, rides, walks, egress, rides[0].board_s - 120, rides[-1].alight_s + 180)


def running(x: Found, *not_today: tuple[int, int]) -> dict:
    trips = x.rides[0].trips
    active = np.ones(int(trips.flat.p_trip_start[-1]), dtype=bool)
    for pattern, trip in not_today:
        active[int(trips.flat.p_trip_start[pattern]) + trip] = False
    return {DAY: active}


def taken(x: Found, minutes: int, *off, arrive_by=False, late_min=0) -> list[int] | None:
    got = roomier(
        x, running(x, *off), lambda _: minutes * MIN, arrive_by=arrive_by, late_s=late_min * MIN
    )
    return got and [r.trip for r in got.rides]


# The first bus is at the change at 8:10; the next ones leave there at 8:13, 8:18 and 8:28.
LATER = ([0], [13, 18, 28], 0, 0)


@pytest.mark.parametrize(
    ("room", "late", "walk", "expected"),
    [
        pytest.param(3, 0, 0, None, id="enough-already"),
        pytest.param(4, 0, 0, [0, 1], id="the-next-bus"),
        pytest.param(8, 0, 0, [0, 1], id="just-enough"),
        pytest.param(9, 0, 0, [0, 2], id="the-one-after"),
        pytest.param(8, 1, 0, [0, 2], id="the-first-bus-is-late-now"),
        pytest.param(8, 0, 1, [0, 2], id="the-walk-comes-off"),
        pytest.param(19, 0, 0, None, id="no-such-bus"),
    ],
)
def test_a_later_bus_after_the_change(room, late, walk, expected):
    assert taken(two_buses(*LATER, walk_min=walk), room, late_min=late) == expected


def test_a_bus_that_does_not_run_today_is_not_taken():
    assert taken(two_buses(*LATER), 4, (1, 1)) == [0, 2]


def test_the_times_follow():
    x = two_buses(*LATER)
    got = roomier(x, running(x), lambda _: 4 * MIN, arrive_by=False)
    assert (got.leave_s, got.arrive_s) == (x.leave_s, H8 + 28 * MIN + 180)


# The rider must take the 8:33 bus; these get to the change at 8:10, 8:20 and 8:30.
EARLIER = ([0, 10, 20], [33], 2, 0)


@pytest.mark.parametrize(("room", "expected"), [(3, None), (4, [1, 0]), (14, [0, 0]), (24, None)])
def test_an_earlier_bus_when_the_arrival_is_fixed(room, expected):
    assert taken(two_buses(*EARLIER), room, arrive_by=True) == expected


def test_leaving_earlier_shows():
    x = two_buses(*EARLIER)
    got = roomier(x, running(x), lambda _: 4 * MIN, arrive_by=True)
    assert (got.leave_s, got.arrive_s) == (H8 + 10 * MIN - 120, x.arrive_s)


def test_a_later_bus_moves_the_next_change_too():
    lines = [
        ([0, 1], trips_at(10, 0)),
        ([1, 2], trips_at(10, 13, 20)),
        ([2, 3], trips_at(10, 28, 36)),
    ]
    _, trips = tiny(4, lines, {})
    assert taken(route(trips, (0, 0, 0), (0, 0)), 5) == [0, 1, 1]


# --- how much room ---------------------------------------------------------------------------


def figure(median: int | None, p90: int | None) -> Figure:
    return Figure("sun_thu", 8, "hour", 80, median, p90, 40, 80)


@pytest.mark.parametrize(
    ("fig", "bad_day", "needed", "risk"),
    [
        (figure(6, 11), True, 11, "safe"),
        (figure(6, 11), False, 6, "tight"),
        (figure(0, 1), True, 3, "safe"),  # never less than transfer_min_slack_minutes
        (None, True, 5, "unknown"),  # no history: transfer_tight_minutes
    ],
)
def test_room_needed_is_what_the_risk_asks(fig, bad_day, needed, risk):
    assert room_needed(fig, S, bad_day=bad_day) == needed
    assert connection_risk(ChangeFacts(needed, "21", 1, fig), S)[0] == risk
