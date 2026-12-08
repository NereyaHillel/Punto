"""Reliability rules on plain data (step 6 design): planned time, filtering,
statistics, the hour -> day-type fallback and where to measure."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from transit.reliability import (
    Cell,
    Figure,
    TripCall,
    aggregate,
    day_type_of,
    measure_plan,
    observations,
    select,
)
from transit.stride import Passage
from transit.trip_candidates import TZ

# Sunday-Thursday, 2026-11-08 .. 19 (spec §9 sample: 6 of 10 within 5 minutes)
WEEKDAYS = [date(2026, 11, d) for d in (8, 9, 10, 11, 12, 15, 16, 17, 18, 19)]
DELAYS = [0, 1, 2, -3, 4, 5, 8, 12, 20, -7]
OFFSETS = {32400: 1200}  # trips starting 09:00 reach the stop 20 minutes later

_ride = iter(range(1, 10_000))


def passage(
    day,
    start="09:00",
    delay_min=0,
    planned="stride",
    distance=30.0,
    gps=True,
    ride=None,
    order=2,
) -> Passage:
    h, m = start.split(":")
    scheduled = datetime(day.year, day.month, day.day, int(h), int(m), tzinfo=TZ)
    scheduled = scheduled.astimezone(UTC)
    arrival = scheduled + timedelta(seconds=1200)
    stride = {"stride": arrival, "+24h": arrival + timedelta(days=1), None: None}[planned]
    return Passage(
        ride_id=ride or next(_ride),
        order=order,
        scheduled_start=scheduled,
        planned_arrival=stride,
        observed_at=arrival + timedelta(minutes=delay_min) if gps else None,
        distance_m=distance,
    )


def obs(rows, offsets=OFFSETS):
    return observations(rows, offsets, max_ride_hours=8, max_distance_m=200, max_delay_minutes=90)


def delays(rows, offsets=OFFSETS) -> list[int]:
    return [delay for _, delay in obs(rows, offsets)]


def test_known_answer():
    rows = [passage(d, delay_min=m) for d, m in zip(WEEKDAYS, DELAYS, strict=True)]
    rows += [passage(WEEKDAYS[0], distance=250), passage(WEEKDAYS[1], gps=False)]
    cells = aggregate(obs(rows), on_time_window_minutes=5)
    hour = Cell("sun_thu", 9, 60.0, 180, 720, 10)
    assert cells == [replace(hour, hour=-1), hour]


def test_planned_time_sources():
    day = WEEKDAYS[0]
    assert delays([passage(day, delay_min=3, planned="stride")]) == [180]
    assert delays([passage(day, delay_min=3, planned=None)]) == [180]  # from our timetable
    assert delays([passage(day, delay_min=3, planned="+24h")]) == [180]  # impossible: ours
    # a start we don't know and no Stride time: dropped, not guessed
    assert delays([passage(day, start="09:07", planned=None)]) == []
    # a start we don't know but a sane Stride time: kept
    assert delays([passage(day, start="09:07", delay_min=2)]) == [120]


def test_only_first_visit_per_ride():
    day = WEEKDAYS[0]
    rows = [passage(day, delay_min=9, ride=7, order=9), passage(day, delay_min=1, ride=7, order=2)]
    assert delays(rows) == [60]


def test_absurd_delay_dropped():
    assert delays([passage(WEEKDAYS[0], delay_min=95)]) == []


def test_distance_unknown_dropped():
    assert delays([passage(WEEKDAYS[0], distance=None)]) == []


def test_day_types_and_hours():
    assert day_type_of(date(2026, 11, 13)) == "fri"
    assert day_type_of(date(2026, 11, 14)) == "sat"
    assert day_type_of(date(2026, 11, 15)) == "sun_thu"
    [(planned, _)] = obs([passage(date(2026, 11, 13), start="23:50")], {85800: 1200})
    assert (planned.date(), planned.hour) == (date(2026, 11, 14), 0)  # arrives after midnight


def test_start_after_midnight_uses_next_day_seconds():
    # a timetable trip starting 24:30 is a ride starting 00:30
    rows = [passage(date(2026, 11, 9), start="00:30", planned=None, delay_min=0)]
    [(planned, _)] = obs(rows, {88200: 600})
    assert (planned.hour, planned.minute) == (0, 40)


def test_select_hour_then_day_type():
    cells = [
        Cell("fri", -1, 45.0, 400, 900, 24),
        Cell("fri", 9, 50.0, 300, 600, 6),
        Cell("sun_thu", 9, 61.6, 170, 700, 20),
    ]
    assert select(cells, "sun_thu", 9, min_buses=20) == Figure("sun_thu", 9, "hour", 62, 3, 12, 20)
    assert select(cells, "fri", 9, min_buses=20) == Figure("fri", 9, "day_type", 45, 7, 15, 24)
    assert select(cells, "sat", 9, min_buses=20) == Figure("sat", 9, None, None, None, None, 0)
    short = select([Cell("fri", 9, 50.0, 300, 600, 6)], "fri", 9, min_buses=20)
    assert short == Figure("fri", 9, None, None, None, None, 6)


def test_measure_plan():
    trips = [[TripCall(1, 100, 0), TripCall(2, 400, 0), TripCall(3, 900, 1)]] * 3
    assert measure_plan(trips, 2) == (2, {100: 300})
    assert measure_plan(trips, 1) == (2, {100: 300})  # first stop: measured at the second


def test_measure_plan_loop_counts_first_visit():
    loop = [[TripCall(9, 0, 0), TripCall(5, 100, 0), TripCall(6, 200, 0), TripCall(5, 300, 0)]]
    assert measure_plan(loop, 5) == (5, {0: 100})


def test_planned_time_learned_from_the_days_stride_has_it():
    # Back then the stop was 24 min after the start (today's timetable says 20). A day
    # without Stride's time must use what the other days show, not today's timetable.
    then = timedelta(seconds=1440)
    known = passage(WEEKDAYS[0], delay_min=5)
    known = replace(known, planned_arrival=known.scheduled_start + then)
    missing = passage(WEEKDAYS[1], planned=None)
    missing = replace(missing, observed_at=missing.scheduled_start + then + timedelta(minutes=1))
    assert sorted(delays([known, missing])) == [60, 60]


def test_measure_plan_skips_trips_that_miss_the_stop():
    calls_there = [TripCall(1, 100, 0), TripCall(2, 160, 0)]
    elsewhere = [TripCall(1, 900, 0), TripCall(3, 960, 0)]
    assert measure_plan([calls_there, elsewhere], 2) == (2, {100: 60})
