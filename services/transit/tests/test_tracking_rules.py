"""tracking.place_at: where on the trip the timetable has the bus at a given time."""

import pytest

from transit.live import TripStop
from transit.tracking import place_at


def stop(seq, arr, dep):
    return TripStop(seq, 1000 + seq, 32.0, 34.8, arr, dep, 0)


STOPS = [stop(1, 100, 100), stop(2, 200, 230), stop(3, 330, 330)]


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (50, (0, 0.0, "not_started")),
        (150, (0, 0.5, "on_route")),
        (215, (0, 1.0, "on_route")),  # waiting at stop 2
        (280, (1, 0.5, "on_route")),
        (330, (1, 1.0, "finished")),
        (999, (1, 1.0, "finished")),
    ],
)
def test_place_at(seconds, expected):
    assert place_at(STOPS, seconds) == expected


def test_no_travel_time_between_stops():
    stops = [stop(1, 100, 100), stop(2, 100, 100), stop(3, 200, 200)]
    assert place_at(stops, 100) == (1, 0.0, "on_route")
