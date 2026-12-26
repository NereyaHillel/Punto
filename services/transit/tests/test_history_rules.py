"""The rules of the nightly history download: which days, which trip, when at each stop."""

import csv
import io
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from gtfs_helpers import make_feed, tiny_text

from transit.gtfs_feed import Feed
from transit.history import (
    POSITION,
    Rules,
    Timetable,
    clean,
    day_bounds,
    day_table,
    local_day,
    wanted_days,
)
from transit.trip_candidates import TZ, midnight

DAY = date(2026, 12, 2)  # a Wednesday
RULES = Rules(max_distance_m=200, max_gap_s=300, start_slack_s=3600)


@pytest.mark.parametrize(("hour", "newest"), [(5, 20), (6, 21)])
def test_yesterday_is_ready_at_six(hour, newest):
    days = wanted_days(datetime(2026, 12, 22, hour, tzinfo=TZ), window_days=30, ready_hour=6)
    assert days[0] == date(2026, 12, newest)
    assert days[-1] == date(2026, 11, 22)  # 30 full days before the 22nd
    assert days == sorted(days, reverse=True)


def test_a_day_is_local_and_daylight_saving_days_are_whole():
    since, until = day_bounds(date(2026, 10, 25))  # clocks go back: 25 hours
    assert until - since == timedelta(hours=25)
    assert since == datetime(2026, 10, 24, 21, tzinfo=UTC)
    assert local_day(datetime(2026, 12, 2, 21, 59, tzinfo=UTC)) == DAY  # 23:59
    assert local_day(datetime(2026, 12, 2, 22, 0, tzinfo=UTC)) == date(2026, 12, 3)


# --- which trip a bus ran, and its plan ---------------------------------------------------


@pytest.fixture
def table(tmp_path):
    return Timetable(Feed(make_feed(tmp_path)))


def plan(table, line, at, day=DAY):
    """[(stop code, seconds after the start)] of the trip a bus with that start ran."""
    hour, minute = map(int, at.split(":"))
    trip = table.on(day, slack_s=3600).trip(line, hour * 3600 + minute * 60)
    if trip is None:
        return None
    calls = slice(table.first[trip], table.first[trip + 1])
    return list(zip(table.code[calls].tolist(), table.offset[calls].tolist(), strict=True))


T1 = [(21001, 0), (21002, 600), (21003, 1200)]
T2 = [(21001, 0), (21003, 1200)]


def test_the_trip_with_the_same_start(table):
    assert plan(table, 101, "08:00") == T1
    assert plan(table, 102, "23:50") == [(21004, 0), (21005, 2400)]
    assert plan(table, 101, "09:00", date(2026, 12, 4)) == T2  # Friday's timetable


def test_the_nearest_start_within_an_hour(table):
    assert plan(table, 101, "08:50") == T1
    assert plan(table, 101, "09:10") == T2  # nothing near on Wednesdays: another weekday's
    assert plan(table, 101, "12:00") is None
    assert plan(table, 900, "07:00") is None  # a train
    assert plan(table, 7, "08:00") is None


def test_a_trip_after_midnight_belongs_to_the_next_day(tmp_path):
    late = tiny_text("stop_times.txt").replace("23:50:00", "24:10:00")
    table = Timetable(Feed(make_feed(tmp_path, {"stop_times.txt": late})))
    assert plan(table, 102, "00:10") == [(21004, 0), (21005, 1200)]
    assert table.on(DAY, slack_s=0).trips == 2
    friday, sunday = date(2026, 12, 4), date(2026, 12, 6)
    assert table.on(friday, slack_s=0).trips == 2  # Thursday night's bus
    assert table.on(sunday, slack_s=0).trips == 1


def test_the_service_that_runs_on_the_day_wins(tmp_path):
    """The file often holds the coming weeks' timetable too."""
    calendar = tiny_text("calendar.txt").replace(
        "1,1,1,1,1,1,0,0,20261201,20270131",
        "1,1,1,1,1,1,0,0,20261210,20270131\r\n3,1,1,1,1,1,0,0,20261120,20261209",
    )
    trips = tiny_text("trips.txt").rstrip() + "\r\n101,3,old,North,0,,1\r\n"
    times = tiny_text("stop_times.txt").rstrip() + (
        "\r\nold,08:00:00,08:00:00,10,1,0,0,0\r\nold,08:15:00,08:15:00,12,2,0,0,0\r\n"
    )
    replace = {"calendar.txt": calendar, "trips.txt": trips, "stop_times.txt": times}
    table = Timetable(Feed(make_feed(tmp_path, replace)))
    assert plan(table, 101, "08:00") == [(21001, 0), (21003, 900)]
    assert plan(table, 101, "08:00", date(2026, 12, 16)) == T1
    assert plan(table, 101, "08:00", date(2026, 11, 18)) == [(21001, 0), (21003, 900)]  # closest


def test_another_weeks_trips_are_not_the_days(tmp_path):
    """Next month's 08:05 instead of 08:00 isn't one more trip today."""
    calendar = tiny_text("calendar.txt").rstrip() + "\r\n3,1,1,1,1,1,0,0,20270201,20270301\r\n"
    trips = tiny_text("trips.txt").rstrip() + "\r\n101,3,next,North,0,,1\r\n"
    times = tiny_text("stop_times.txt").rstrip() + (
        "\r\nnext,08:05:00,08:05:00,10,1,0,0,0\r\nnext,08:15:00,08:15:00,12,2,0,0,0\r\n"
    )
    replace = {"calendar.txt": calendar, "trips.txt": trips, "stop_times.txt": times}
    table = Timetable(Feed(make_feed(tmp_path, replace)))
    assert table.on(DAY, slack_s=0).trips == 2
    assert plan(table, 101, "08:04") == T1


def test_the_same_start_on_another_weekday_beats_a_near_one(table):
    """A holiday on a Friday's timetable: 09:00 is Friday's, 08:00 is an hour away."""
    assert plan(table, 101, "09:00") == T2


# --- when a bus was at each stop ----------------------------------------------------------

A, B, C = (32.07, 34.79), (32.0745, 34.792), (32.08, 34.795)  # line 101's stops, ~600 m apart


def between(p, q, share):
    return tuple(a + (b - a) * share for a, b in zip(p, q, strict=True))


def bus(*points, ride=1, line=101, start="08:00", day=DAY):
    """Positions: (seconds after the start, where)."""
    hour, minute = map(int, start.split(":"))
    zero = int(midnight(day).timestamp()) + hour * 3600 + minute * 60
    return [(ride, line, zero, zero + s, *where) for s, where in points]


def build(table, *buses, day=DAY, rules=RULES):
    positions = np.array([p for b in buses for p in b], dtype=POSITION)
    return day_table(day, positions, table, rules)


def read(found):
    return {
        (int(r[0]), int(r[1])): [[int(x) for x in v.strip("{}").split(",")] for v in r[3:]]
        for r in csv.reader(io.StringIO(found.csv))
    }


def test_the_time_at_a_stop_is_between_two_positions(table):
    before, after = between(A, B, 0.5), between(B, C, 0.5)
    found = build(table, bus((0, A), (600, before), (660, after), (900, C)))
    rows = read(found)
    assert rows[101, 21001] == [[480], [0], [0]]
    assert rows[101, 21002][0::2] == [[480], [600]]
    assert rows[101, 21002][1][0] == pytest.approx(630, abs=5)
    assert rows[101, 21003] == [[480], [900], [1200]]
    assert (found.n_rows, found.trips, found.seen) == (3, 2, 1)
    assert found.csv.startswith("101,21001,2026-12-02,{480},{0},{0}\n")


def test_a_long_gap_is_not_guessed(table):
    """Between two far apart positions nobody knows when the bus passed."""
    rows = read(build(table, bus((0, A), (900, C))))
    assert set(rows) == {(101, 21001), (101, 21003)}


def test_one_position_is_enough_for_its_stop(table):
    assert read(build(table, bus((620, B)))) == {(101, 21002): [[480], [620], [600]]}


def test_a_bus_far_from_its_stops_was_not_seen(table):
    found = build(table, bus((0, (31.0, 34.8)), (60, (31.0, 34.8))))
    assert (found.csv, found.n_rows, found.seen) == ("", 0, 0)


def test_stops_are_passed_in_order(tmp_path):
    """The way back passes the first stops again: the timetable's order tells them apart."""
    back = "t1,08:30:00,08:30:00,11,4,0,0,1\r\nt1,08:40:00,08:40:00,10,5,0,0,1\r\n"
    times = tiny_text("stop_times.txt").replace("t2,09:00:00", back + "t2,09:00:00")
    table = Timetable(Feed(make_feed(tmp_path, {"stop_times.txt": times})))
    there_and_back = bus((0, A), (280, B), (560, C), (840, B), (1120, A))
    rows = read(build(table, there_and_back))
    assert rows[101, 21002] == [[480], [280], [600]]  # its first visit
    assert rows[101, 21001] == [[480], [0], [0]]
    assert rows[101, 21003] == [[480], [560], [1200]]


def test_buses_of_a_stop_share_a_row(table):
    late = bus((60, A), ride=9, start="08:30")
    early = bus((30, A), ride=12)
    unknown = bus((0, A), ride=3, line=555)
    found = build(table, late, early, unknown)
    assert read(found)[101, 21001] == [[480, 510], [30, 60], [0, 0]]


def test_the_minute_counts_from_midnight_on_a_daylight_saving_day(table):
    day = date(2026, 10, 25)  # Sunday, 25 hours: 08:00 is nine hours after midnight
    eight = int(datetime(2026, 10, 25, 8, tzinfo=TZ).timestamp())
    found = build(table, [(1, 101, eight, eight + 5, *A)], day=day)
    assert read(found)[101, 21001] == [[540], [5], [0]]


def test_a_day_without_buses(table):
    found = build(table)
    assert (found.csv, found.n_rows, found.trips, found.seen) == ("", 0, 2, 0)


def test_only_positions_of_the_days_own_rides_are_kept():
    since, until = day_bounds(DAY)
    first, end = int(since.timestamp()), int(until.timestamp())
    good = (1, 7, first, first - 900, 32.0, 34.8)
    rows = [
        good,
        good,  # Stride repeats a position
        (2, 7, first - 60, first, 32.0, 34.8),  # yesterday's ride
        (3, 7, end, end, 32.0, 34.8),  # tomorrow's
        (4, 7, first, first - 901, 32.0, 34.8),  # long before it left
        (5, 7, first, first + 8 * 3600 + 1, 32.0, 34.8),  # long after
        (6, 7, first, 2**40, 32.0, 34.8),  # a broken clock
    ]
    kept = clean(rows, DAY, early=timedelta(minutes=15), longest=timedelta(hours=8))
    assert kept.tolist() == np.array([good], dtype=POSITION).tolist()
    assert len(clean([], DAY, early=timedelta(0), longest=timedelta(0))) == 0


def test_the_compiled_search_gives_the_same(table):
    """The other tests run it as plain Python (conftest.py)."""
    import os
    import subprocess
    import sys

    code = """
import numpy as np
from transit.history import _passed
f = lambda *v: np.array(v, dtype=np.float32)
i = lambda *v: np.array(v, dtype=np.int32)
print(_passed(i(0, 3), i(0, 60, 120), f(32, 32.01, 32.02), f(34.8, 34.8, 34.8), i(0), i(0, 2),
              f(32.005, 32.02), f(34.8, 34.8), i(0, 2), 200.0, 300).tolist())
"""
    env = os.environ | {"NUMBA_DISABLE_JIT": "0"}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert out.stdout.strip() == "[30, 120]", out.stderr
