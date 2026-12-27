"""Trust: connection risk, the route's colour and its reason (transfers design §5)."""

import pytest

from transit.journeys.trust import (
    ChangeFacts,
    FirstBus,
    LineFacts,
    Reason,
    connection_risk,
    route_trust,
    source,
)
from transit.reliability import Figure
from transit.settings import Settings

S = Settings(_env_file=None)  # GPS + minutes 20, steady and on time 70%, tight default 5


def figure(median: int, p90: int, pct: int = 80) -> Figure:
    return Figure("weekday", 8, "hour", pct, median, p90, 40, 80)


def change(slack: int, median: int | None = 2, p90: int | None = 6, **kw) -> ChangeFacts:
    fig = figure(median, p90) if median is not None else None
    return ChangeFacts(slack_min=slack, incoming_line="71", stop_code=40010, figure=fig, **kw)


LIVE = FirstBus(gps_age_min=3, started_min_ago=10, live_available=True, minutes=10)
GOOD = LineFacts("71", 40001, 80, steady_pct=80)


@pytest.mark.parametrize(
    ("slack", "median", "p90", "expected"),
    [
        (9, 2, 6, ("safe", "history")),
        (6, 2, 6, ("safe", "history")),
        (5, 2, 6, ("tight", "history")),
        (2, 2, 6, ("tight", "history")),
        (1, 2, 6, ("likely_miss", "history")),
        (4, None, None, ("tight", "default")),
        (5, None, None, ("unknown", "default")),
    ],
)
def test_connection_risk(slack, median, p90, expected):
    assert connection_risk(change(slack, median, p90), S) == expected


def test_figure_without_enough_buses_is_no_history():
    thin = ChangeFacts(9, "71", 40010, Figure("weekday", 8, None, None, None, None, 3, None))
    assert connection_risk(thin, S) == ("unknown", "default")


def test_live_broken_is_likely_miss():
    assert connection_risk(change(9, live_broken=True), S)[0] == "likely_miss"


def test_green_needs_live_first_bus_good_lines_safe_changes():
    assert route_trust(LIVE, [GOOD, LineFacts("22", 40010, 75)], [change(9)], S) == ("green", None)


def test_direct_trip_green_and_orange():
    assert route_trust(LIVE, [GOOD], [], S) == ("green", None)
    trust, reason = route_trust(LIVE, [LineFacts("71", 40001, 90, steady_pct=60)], [], S)
    assert (trust, reason) == ("orange", Reason("line_varies", stop_code=40001, line="71"))


def test_an_always_late_line_is_green_when_steady():
    assert route_trust(LIVE, [LineFacts("71", 40001, 5, steady_pct=90)], [], S) == ("green", None)


def test_a_far_bus_is_orange():
    far = FirstBus(gps_age_min=14, started_min_ago=30, live_available=True, minutes=15)
    assert route_trust(far, [GOOD], [], S) == ("orange", Reason("bus_far", gps_age_min=14))


def test_on_the_bus_only_what_is_ahead_counts():
    aboard = FirstBus(gps_age_min=None, started_min_ago=40, live_available=True, boarded=True)
    unknown = LineFacts("71", 40001, None)
    assert route_trust(aboard, [unknown], [], S) == ("green", None)
    assert route_trust(aboard, [unknown, GOOD], [change(4)], S)[1].kind == "change_risk"
    late_line = LineFacts("22", 40010, 50)
    assert route_trust(aboard, [unknown, late_line], [change(9)], S)[1].kind == "line_reliability"


def test_a_bus_that_may_have_passed_is_not_green():
    maybe = FirstBus(gps_age_min=14, started_min_ago=40, live_available=True, may_have_passed=True)
    assert route_trust(maybe, [GOOD], [], S) == ("orange", Reason("first_bus_gps", gps_age_min=14))


def test_a_later_line_still_has_to_be_on_time():
    later = LineFacts("22", 40010, 65, steady_pct=95)
    trust, reason = route_trust(LIVE, [GOOD, later], [change(9)], S)
    assert trust == "orange"
    assert reason == Reason("line_reliability", stop_code=40010, line="22", on_time_pct=65)


def test_later_bus_without_gps_stays_green():
    # Only the first bus's GPS counts; the second leg's line just needs a good record.
    assert route_trust(LIVE, [GOOD, LineFacts("22", 40010, 90)], [change(12)], S)[0] == "green"


def test_tight_change_is_orange_with_its_numbers():
    trust, reason = route_trust(LIVE, [GOOD, GOOD], [change(4)], S)
    assert trust == "orange"
    assert reason == Reason("change_risk", stop_code=40010, line="71", slack_min=4, delay_min=6)


def test_likely_miss_is_red_with_the_median():
    trust, reason = route_trust(LIVE, [GOOD, GOOD], [change(1)], S)
    assert trust == "red"
    assert reason == Reason("change_risk", stop_code=40010, line="71", slack_min=1, delay_min=2)


def test_unknown_is_orange_never_red():
    trust, reason = route_trust(LIVE, [GOOD, GOOD], [change(8, None, None)], S)
    assert (trust, reason.kind) == ("orange", "no_history")


def test_line_without_figures_is_orange():
    trust, reason = route_trust(LIVE, [LineFacts("71", 40001, None)], [], S)
    assert (trust, reason.kind, reason.line) == ("orange", "no_history", "71")


def test_live_unavailable_is_orange_not_red():
    first = FirstBus(gps_age_min=None, started_min_ago=40, live_available=False)
    trust, reason = route_trust(first, [GOOD], [], S)
    assert (trust, reason.kind) == ("orange", "live_unavailable")


def test_first_bus_missing_is_red():
    first = FirstBus(gps_age_min=None, started_min_ago=30, live_available=True)
    trust, reason = route_trust(first, [GOOD], [], S)
    assert (trust, reason.kind) == ("red", "first_bus_missing")


def test_first_bus_not_started_yet_is_orange_for_gps():
    first = FirstBus(gps_age_min=None, started_min_ago=-20, live_available=True)
    trust, reason = route_trust(first, [GOOD], [], S)
    assert (trust, reason.kind) == ("orange", "first_bus_gps")


def test_old_gps_is_orange():
    first = FirstBus(gps_age_min=26, started_min_ago=30, live_available=True)
    trust, reason = route_trust(first, [GOOD], [], S)
    assert (trust, reason) == ("orange", Reason("first_bus_gps", gps_age_min=26))


def test_reason_order():
    old = FirstBus(gps_age_min=26, started_min_ago=30, live_available=True)
    assert route_trust(old, [GOOD, GOOD], [change(4)], S)[1].kind == "change_risk"
    bad_line = [LineFacts("71", 40001, 50, steady_pct=50), LineFacts("22", 40010, 50)]
    assert route_trust(old, bad_line, [change(9)], S)[1].kind == "line_varies"
    late_line = [GOOD, LineFacts("22", 40010, 50)]
    assert route_trust(old, late_line, [change(9)], S)[1].kind == "line_reliability"
    # red beats everything
    assert route_trust(old, bad_line, [change(4), change(1)], S)[0] == "red"


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (0, "live"),
        (15, "live"),
        (16, "old_gps"),
        (25, "old_gps"),
        (26, "timetable"),
        (None, "timetable"),
    ],
)
def test_source(age, expected):
    assert source(age, S) == expected


def test_a_first_bus_nobody_looked_for_is_not_missing():
    # Its trip started long ago, but live data was never asked about it: unknown, not red.
    unchecked = FirstBus(gps_age_min=None, started_min_ago=40, live_available=True, checked=False)
    trust, reason = route_trust(unchecked, [GOOD], [], S)
    assert (trust, reason.kind) == ("orange", "first_bus_gps")
