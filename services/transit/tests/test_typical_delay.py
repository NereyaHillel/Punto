"""The delay a bus is expected to have at each stop: its delay now plus most of what its
line usually loses on the way (typical-delay design)."""

from datetime import date, datetime, timedelta

import pytest

from transit.live import Located, TripStop
from transit.reliability import UNAVAILABLE, WHOLE_DAY, Cell, Report, Run
from transit.settings import Settings
from transit.trip_candidates import TZ
from transit.typical_delay import expected_delays, stops_needed

DAY = date(2026, 12, 14)  # a Monday
NOW = datetime(2026, 12, 14, 8, 7, tzinfo=TZ)
H8 = 8 * 3600
HALFWAY = Located(segment=0, fraction=0.5, delay_s=120)
MEDIANS = {1: 0, 2: 60, 3: 240, 4: 600, 5: 600}  # hour 8, by stop code


def trip(codes) -> list[TripStop]:
    """Stops ten minutes apart from 08:00."""
    return [
        TripStop(i + 1, code, 32 + i / 100, 34.8, H8 + i * 600, H8 + i * 600, 0)
        for i, code in enumerate(codes)
    ]


STOPS = trip([1, 2, 3, 4, 5])


def cell(hour: int, median_s: int, n: int = 20) -> Cell:
    return Cell("sun_thu", hour, 50.0, median_s, median_s + 300, n, 80.0)


def expected(
    *,
    targets,
    located=HALFWAY,
    codes=(1, 2, 3, 4, 5),
    medians=None,
    thin=frozenset(),
    whole_day=None,
    share=0.75,
    case=None,
) -> dict[int, int]:
    ended = DAY - timedelta(days=8 if case == "ended_8_days_ago" else 1)
    run = Run(NOW, ended - timedelta(days=29), ended)
    reports = {}
    for code, median in (MEDIANS | (medians or {})).items():
        few = code in thin or case == "too_few_buses"
        cells = [cell(8, median, 19 if few else 20)]
        if whole_day and code in whole_day:
            cells.append(cell(WHOLE_DAY, whole_day[code]))
        reports[code] = UNAVAILABLE if case == "unavailable" else Report("ready", run, cells)
    if case == "no_report":
        reports = {}
    settings = Settings(_env_file=None, eta_typical_loss_share=share)
    return expected_delays(trip(codes), DAY, located, targets, reports, settings=settings, now=NOW)


def test_a_bus_that_loses_time_on_the_way():
    # 120 + 0.75 * (240 - 30) and 120 + 0.75 * (600 - 30)
    assert expected(targets=[2, 3]) == {2: 278, 3: 548}


def test_a_line_that_catches_up():
    assert expected(targets=[2], medians={3: -120}) == {2: 8}  # 120 + 0.75 * (-120 - 30)


def test_stops_the_bus_has_passed_keep_its_delay():
    assert expected(targets=[0], located=Located(2, 0.5, 120)) == {0: 120}


def test_a_thin_hour_makes_every_stop_use_the_whole_day():
    # An hour is never compared with a day: 120 + 0.75 * (300 - 100)
    whole_day = {1: 100, 2: 100, 3: 300}
    assert expected(targets=[2], thin={3}, whole_day=whole_day) == {2: 270}


def test_one_thin_stop_does_not_change_the_others():
    found = expected(targets=[2, 3], thin={4}, whole_day={1: 0, 2: 0, 4: 400})
    assert found == {2: 278, 3: 420}


@pytest.mark.parametrize("case", ["no_report", "unavailable", "ended_8_days_ago", "too_few_buses"])
def test_without_usable_figures_the_delay_stays(case):
    assert expected(targets=[2], case=case) == {2: 120}


def test_share_zero_is_the_old_rule():
    assert expected(targets=[2, 3], share=0) == {2: 120, 3: 120}


def test_the_second_visit_of_a_stop_has_no_figure():
    # The last stop is the second one again: history holds a bus's first visit only.
    assert expected(targets=[4], codes=[1, 2, 3, 4, 2]) == {4: 120}


def test_a_bus_waiting_at_its_first_stop():
    waiting = Located(0, 0.0, 0, at_terminal=True)
    assert expected(targets=[0, 2], located=waiting) == {0: 0, 2: 180}


def test_a_bus_at_its_first_stop_is_not_expected_early():
    # The line catches up, but nobody knows when this bus will leave.
    waiting = Located(0, 0.0, 0, at_terminal=True)
    assert expected(targets=[2], located=waiting, medians={3: -120}) == {2: 0}


def test_stops_needed():
    assert stops_needed(STOPS, Located(1, 0.2, 0), [3]) == {2, 3, 4}
