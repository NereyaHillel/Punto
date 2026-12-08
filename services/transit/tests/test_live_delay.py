"""Position on a trip, delay and ride matching (step 5 design)."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from transit.db import make_engine
from transit.live import Located, TripStop, match_rides, next_stop_index, trip_stops
from transit.live import locate as live_locate
from transit.stride import LivePosition, _parse

pytestmark = pytest.mark.anyio

FRI = date(2026, 12, 11)


def secs(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 3600 + int(m) * 60


def stop(seq, code, lat, lon, t, pickup=0) -> TripStop:
    return TripStop(seq, code, lat, lon, secs(t), secs(t), pickup)


# The planner fixture's Friday loop L6a: out along lon 34.8 and back along the same line.
L6A = [
    stop(1, 30002, 31.9991, 34.8, "09:00"),
    stop(2, 30003, 32.0441, 34.8, "09:20"),
    stop(3, 30001, 32.0036, 34.8, "09:40"),
    stop(4, 30005, 32.0, 34.8074, "09:50"),
]


def pos(lat=32.0216, lon=34.8, recorded="2026-12-11T07:15:00Z") -> LivePosition:
    return LivePosition(
        1,
        datetime(2026, 12, 11, 7, 0, tzinfo=UTC),
        datetime.fromisoformat(recorded),
        lat,
        lon,
    )


def locate(stops, service_date, position):
    return live_locate(
        stops,
        service_date,
        position,
        off_route_m=300,
        off_route_share=0.25,
        terminal_radius_m=50,
    )


def test_mid_segment_delay():
    loc = locate(L6A, FRI, pos())
    assert (loc.segment, round(loc.fraction, 2), loc.delay_s) == (0, 0.5, 300)


def test_early_bus_negative_delay():
    assert locate(L6A, FRI, pos(recorded="2026-12-11T07:08:00Z")).delay_s == -120


def test_out_and_back_street_uses_the_time():
    # Same point at 09:30 local: the way back (scheduled ~09:31), not the way out (09:10).
    loc = locate(L6A, FRI, pos(recorded="2026-12-11T07:30:00Z"))
    assert loc.segment == 1 and -120 < loc.delay_s < 0


def test_before_first_stop():
    assert locate(L6A, FRI, pos(lat=31.998, recorded="2026-12-11T06:50:00Z")).delay_s == 0
    late = locate(L6A, FRI, pos(lat=31.998, recorded="2026-12-11T07:03:00Z"))
    assert (late.segment, late.fraction, late.delay_s) == (0, 0.0, 180)


def test_just_past_the_terminal_is_still_waiting():
    loc = locate(L6A, FRI, pos(lat=31.9993, recorded="2026-12-11T06:45:00Z"))  # 22 m
    assert (loc.at_terminal, loc.delay_s) == (True, 0)


def test_loop_end_at_the_terminal_is_the_end_not_the_start():
    ring = [*L6A, stop(5, 30002, 31.9991, 34.8, "10:10")]  # ends where it started
    loc = locate(ring, FRI, pos(lat=31.9992, recorded="2026-12-11T08:10:00Z"))  # 10:10
    assert loc.at_terminal is False and loc.segment == 3 and abs(loc.delay_s) < 120


def test_off_route_is_nothing():
    assert locate(L6A, FRI, pos(lat=32.0, lon=34.85)) is None


def test_long_segment_allows_a_curving_road():
    # Two stops ~22 km apart: 3 km off the straight line is still on the way.
    far = [stop(1, 1, 32.0, 34.8, "09:00"), stop(2, 2, 32.2, 34.8, "09:30")]
    loc = locate(far, FRI, pos(lat=32.1, lon=34.832, recorded="2026-12-11T07:15:00Z"))
    assert loc is not None and loc.segment == 0


def test_after_last_stop_clamped():
    loc = locate(L6A, FRI, pos(lat=32.0, lon=34.809, recorded="2026-12-11T07:51:00Z"))
    assert (loc.segment, loc.fraction) == (2, 1.0)


def test_next_stop_index():
    assert next_stop_index(L6A, 30001, Located(0, 0.5, 300)) == 2  # A1 still ahead
    assert next_stop_index(L6A, 30003, Located(1, 0.2, 0)) is None  # A2 passed
    assert next_stop_index(L6A, 30002, Located(0, 0.0, 0, at_terminal=True)) == 0
    assert next_stop_index(L6A, 30002, Located(0, 0.1, 0)) is None
    assert next_stop_index(L6A, 30001, None) == 2
    loop = [*L6A, stop(5, 30001, 32.0036, 34.8, "10:10")]
    assert next_stop_index(loop, 30001, Located(2, 0.5, 0)) == 4


def test_no_boarding_is_not_a_next_stop():
    assert next_stop_index([stop(1, 30001, 32.0, 34.8, "09:00", pickup=1)], 30001, None) is None


# --- the saved ride (spec §9 "Live matching") ----------------------------------------

LINE_REF = 2444
REC_DATE = date(2026, 12, 7)
TRIP_ID = "2603998_071226"  # starts 16:40 local; ride 156130498 in the recording
RIDE_ID = 156130498
# Newest point 17:15:57 local, 5 m off the 12th->13th stop segment, scheduled 16:55:30.
EXPECTED_DELAY_S = 1226

RECORDING = json.loads(
    (
        Path(__file__).parent / "fixtures" / "stride" / "siri_vehicle_locations__line2444.json"
    ).read_text("utf-8")
)
POSITIONS = _parse(httpx.Response(200, json=RECORDING), datetime(2026, 12, 7, 15, 28, tzinfo=UTC))


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def conn(live_db):
    engine = make_engine(live_db)
    async with engine.connect() as connection:
        yield connection
    await engine.dispose()


async def test_saved_ride_matches_its_trip(conn):
    dates = [REC_DATE - timedelta(days=1), REC_DATE]
    matched = await match_rides(conn, LINE_REF, POSITIONS, dates)
    assert list(matched) == [(TRIP_ID, REC_DATE)]  # the fixture holds only this trip
    position = matched[(TRIP_ID, REC_DATE)]
    assert position.ride_id == RIDE_ID
    stops = await trip_stops(conn, TRIP_ID)
    assert len(stops) == 45
    loc = locate(stops, REC_DATE, position)
    assert loc.segment == 11
    assert loc.delay_s == pytest.approx(EXPECTED_DELAY_S, abs=5)
    assert stops[next_stop_index(stops, 21426, loc)].departure_s == secs("17:01") + 28


async def test_unknown_ride_and_other_line_ignored(conn):
    stray = replace(
        POSITIONS[0], scheduled_start=POSITIONS[0].scheduled_start + timedelta(minutes=7)
    )
    assert await match_rides(conn, LINE_REF, [stray], [REC_DATE]) == {}
    assert await match_rides(conn, 9999, POSITIONS, [REC_DATE]) == {}
    assert await match_rides(conn, LINE_REF, [], [REC_DATE]) == {}
