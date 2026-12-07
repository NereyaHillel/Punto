"""Planner rules on plain lists (no database): walking, service days, choose()."""

from datetime import date, datetime

import pytest

from transit.planner import Choice, Walk, choose, distance_m, service_windows, walk
from transit.trip_candidates import (
    TZ,
    Candidate,
    Point,
    ServiceWindow,
    StopPoint,
    WalkRule,
    instant,
)

ORIGIN, DEST, DEST2 = Point(32.0, 34.8), Point(32.045, 34.8), Point(32.0054, 34.8)
RULE = WalkRule(1.3, 5)
MON = date(2026, 12, 7)
TUE = date(2026, 12, 8)
FAR_WALK = Walk(6505, 79)  # ORIGIN -> DEST, straight

STOPS = {
    "A1": StopPoint(30001, "א1", None, 32.0036, 34.8),
    "B1": StopPoint(30002, "ב1", None, 31.9991, 34.8),
    "A2": StopPoint(30003, "א2", None, 32.0441, 34.8),
    "B2": StopPoint(30004, "ב2", None, 32.0486, 34.8),
    "FAR": StopPoint(30005, "רחוקה", None, 32.0, 34.8074),
    "C": StopPoint(30007, "ג", None, 32.0054, 34.8),
}


def at(h: int, m: int, d: date = MON) -> datetime:
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


def secs(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 3600 + int(m) * 60


def cand(trip, short_name, board, board_t, alight, alight_t, line_ref=None) -> Candidate:
    return Candidate(
        trip_id=trip,
        service_date=MON,
        line_ref=line_ref or 100 + int(short_name),
        agency_id=3,
        short_name=short_name,
        headsign="North",
        board=STOPS[board],
        board_s=secs(board_t),
        alight=STOPS[alight],
        alight_s=secs(alight_t),
    )


L1A = cand("L1a", "1", "A1", "08:10", "B2", "08:20")
L1B = cand("L1b", "1", "A1", "08:40", "B2", "08:50")
L1X = cand("L1x", "1", "A1", "08:25", "B2", "08:35", line_ref=111)
L2A = cand("L2a", "2", "B1", "08:05", "A2", "08:30")
L2B = cand("L2b", "2", "B1", "08:35", "A2", "09:00")
L4A = cand("L4a", "4", "FAR", "08:15", "A2", "08:30")


def pick(candidates, time, time_type="depart_at", sort="fastest", *, dest=DEST, direct=FAR_WALK):
    return choose(
        candidates,
        origin=ORIGIN,
        destination=dest,
        time=time,
        time_type=time_type,
        sort=sort,
        rule=RULE,
        walk_direct=direct,
        max_options=5,
    )


def names(choice: Choice) -> list[str]:
    return [o.candidate.short_name for o in choice.options]


def test_distance_and_walk():
    assert distance_m(ORIGIN, Point(32.0036, 34.8)) == pytest.approx(400.3, abs=0.1)
    assert walk(distance_m(ORIGIN, Point(32.0036, 34.8)), RULE) == Walk(520, 7)
    assert walk(distance_m(ORIGIN, DEST), RULE) == Walk(6505, 79)
    assert walk(0, RULE) == Walk(0, 0)


def test_instant_past_midnight():
    assert instant(MON, 88800) == at(0, 40, TUE)


def test_service_windows_cover_previous_day():
    assert service_windows(at(0, 30, TUE), at(1, 30, TUE)) == [
        ServiceWindow(MON, 88200, 91800),
        ServiceWindow(TUE, 1800, 5400),
    ]


def test_one_option_per_line():
    choice = pick([L1A, L1X, L2A], at(8, 0))
    assert names(choice) == ["1", "2"]
    line1 = choice.options[0]
    assert line1.candidate.trip_id == "L1a"
    assert (line1.leave_at, line1.arrive_at) == (at(8, 3), at(8, 27))
    assert (line1.total_min, line1.walk_m) == (24, 1040)
    assert line1.board.walk == Walk(520, 7)
    assert line1.board.time == at(8, 10)
    assert line1.alight.time == at(8, 20)


def test_catchable_boundary():
    assert names(pick([L2A], at(8, 3))) == ["2"]  # reaches B1 at 08:05, bus at 08:05
    late = pick([L2A], at(8, 4))
    assert late.options == [] and late.any_catchable is False


def test_arrive_by_drops_late_arrival():
    choice = pick([L2A, L2B], at(9, 0), "arrive_by")
    assert [o.candidate.trip_id for o in choice.options] == ["L2a"]  # L2b: 09:00 + 2 min walk


def test_sorts():
    assert names(pick([L1A, L2A], at(8, 0))) == ["1", "2"]
    assert names(pick([L1A, L2A], at(8, 0), sort="least_walking")) == ["2", "1"]
    assert names(pick([L1B, L2A], at(9, 0), "arrive_by")) == ["1", "2"]
    assert names(pick([L1B, L2A], at(9, 0), "arrive_by", "least_walking")) == ["2", "1"]


def test_per_line_pick_follows_sort():
    # arrive_by fastest = latest leave_at: L1b (leave 08:33) beats L1a (08:03)
    [line1] = pick([L1A, L1B], at(9, 0), "arrive_by").options
    assert line1.candidate.trip_id == "L1b"


def test_tie_breaks_on_walking():
    assert names(pick([L4A, L2A], at(8, 0))) == ["2", "4"]  # both arrive 08:32


def test_slower_than_walking_dropped():
    l3a = cand("L3a", "3", "B1", "08:05", "C", "08:15")
    choice = pick([l3a], at(8, 0), dest=DEST2, direct=Walk(781, 10))
    assert choice.options == [] and choice.any_catchable is True


def test_top_n():
    many = [cand(f"T{i}", str(i), "B1", "08:05", "A2", "08:30") for i in range(1, 7)]
    assert len(pick(many, at(8, 0)).options) == 5


def test_least_walking_keeps_a_line_with_one_trip_faster_than_walking():
    # Line 9: P from B1 (little walking) is slower than walking; Q from A1 is not.
    # The line must stay, with Q (review I-4).
    p = cand("P", "9", "B1", "08:05", "A2", "08:40")
    q = cand("Q", "9", "A1", "08:10", "A2", "08:20")
    choice = pick([p, q], at(8, 0), sort="least_walking", direct=Walk(2500, 30))
    assert [o.candidate.trip_id for o in choice.options] == ["Q"]
