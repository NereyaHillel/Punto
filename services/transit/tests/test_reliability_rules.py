"""Reliability rules on plain data (step 6 design): statistics, the hour -> day-type
fallback and where to measure."""

from dataclasses import replace
from datetime import date, datetime, timedelta

from transit.reliability import (
    UNAVAILABLE,
    Cell,
    Figure,
    Report,
    Run,
    aggregate,
    day_type_of,
    fresh,
    measure_at,
    select,
)
from transit.settings import Settings
from transit.trip_candidates import TZ

# Sunday-Thursday, 2026-11-08 .. 19 (spec §9 sample: 6 of 10 within 5 minutes)
WEEKDAYS = [date(2026, 11, d) for d in (8, 9, 10, 11, 12, 15, 16, 17, 18, 19)]
DELAYS = [0, 1, 2, -3, 4, 5, 8, 12, 20, -7]


def test_known_answer():
    planned = [datetime(d.year, d.month, d.day, 9, 20, tzinfo=TZ) for d in WEEKDAYS]
    cells = aggregate(
        [(p, m * 60) for p, m in zip(planned, DELAYS, strict=True)], on_time_window_minutes=5
    )
    hour = Cell("sun_thu", 9, 60.0, 180, 720, 10, 60.0)
    assert cells == [replace(hour, hour=-1), hour]


def cell_of(minutes: list[int]) -> Cell:
    planned = datetime(2026, 11, 8, 9, 20, tzinfo=TZ)
    return aggregate([(planned, m * 60) for m in minutes], on_time_window_minutes=5)[0]


def test_always_late_is_steady():
    cell = cell_of([10] * 8 + [16, 4])
    assert (cell.on_time_pct, cell.steady_pct) == (10, 80)


def test_on_time_on_average_but_scattered_is_not_steady():
    cell = cell_of([-9, -8, -7, 0, 0, 0, 7, 8, 9, 10])
    assert (cell.median_delay_s, cell.steady_pct) == (0, 30)


def test_steady_includes_exactly_five_minutes_from_the_median():
    assert cell_of([0, 5, 5, 5, 10]).steady_pct == 100


def test_day_types():
    days = [date(2026, 11, 12) + timedelta(days=n) for n in range(4)]
    assert [day_type_of(d) for d in days] == ["sun_thu", "fri", "sat", "sun_thu"]


def test_select_hour_then_day_type():
    cells = [
        Cell("fri", -1, 45.0, 400, 900, 24, 71.4),
        Cell("fri", 9, 50.0, 300, 600, 6, 80.0),
        Cell("sun_thu", 9, 61.6, 170, 700, 20, 66.6),
    ]
    assert select(cells, "sun_thu", 9, min_buses=20) == Figure(
        "sun_thu", 9, "hour", 62, 3, 12, 20, 67
    )
    assert select(cells, "fri", 9, min_buses=20) == Figure("fri", 9, "day_type", 45, 7, 15, 24, 71)
    assert select(cells, "sat", 9, min_buses=20) == Figure(
        "sat", 9, None, None, None, None, 0, None
    )
    short = select([Cell("fri", 9, 50.0, 300, 600, 6, 80.0)], "fri", 9, min_buses=20)
    assert short == Figure("fri", 9, None, None, None, None, 6, None)


def test_measure_at():
    trips = [(1, 2, 30), (5, 6, 2), (1, 3, 4)]  # (first stop, second stop, trips)
    assert measure_at(trips, 2) == 2
    assert measure_at(trips, 1) == 2  # the first stop: measured at the second
    assert measure_at(trips, 5) == 5  # only a few trips start here
    assert measure_at([], 1) == 1  # a line with no trips today


def test_fresh():
    now = datetime(2026, 12, 20, 9, 0, tzinfo=TZ)
    settings = Settings(_env_file=None)

    def ended(days_ago: int) -> Report:
        last = now.date() - timedelta(days=days_ago)
        return Report("ready", Run(now, last - timedelta(days=29), last), [])

    assert fresh(ended(7), settings=settings, now=now)
    assert not fresh(ended(8), settings=settings, now=now)
    assert not fresh(UNAVAILABLE, settings=settings, now=now)
