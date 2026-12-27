"""When a live bus is green (colour rules design)."""

from datetime import datetime, timedelta

import pytest

from transit.green import minutes_until, why_not_green
from transit.settings import Settings
from transit.trip_candidates import TZ

S = Settings(_env_file=None)  # steady 70%, 20 minutes, GPS at most 25


@pytest.mark.parametrize(
    ("age", "minutes", "steady", "expected"),
    [
        (14, 5, 70, None),
        (14, 6, 70, None),  # 20: just green
        (14, 7, 70, "first_bus_gps"),  # over it: the older half of the sum is the reason
        (5, 16, 70, "bus_far"),
        (10, 11, 70, "bus_far"),
        (20, 0, 90, None),
        (19, 2, 90, "first_bus_gps"),
        (26, 0, 90, "first_bus_gps"),
        (None, 5, 90, "first_bus_gps"),
        (5, 5, 69, "line_varies"),
        (5, 5, None, "no_history"),
        (20, 20, 50, "line_varies"),  # the line before the distance
        (None, 60, None, "no_history"),
    ],
)
def test_why_not_green(age, minutes, steady, expected):
    assert why_not_green(age, minutes, steady, S) == expected


def test_minutes_until():
    now = datetime(2026, 12, 27, 14, 0, tzinfo=TZ)
    waits = [timedelta(minutes=-3), timedelta(0), timedelta(seconds=61)]
    assert [minutes_until(now + w, now) for w in waits] == [0, 0, 2]
