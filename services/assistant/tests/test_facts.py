from dataclasses import replace

import pytest
from samples import BUS, OPTION, PASSED, RULE, arrivals, reliability

from assistant.facts import facts_for

NO_FIGURE = {"on_time_pct": None, "median_delay_min": None, "p90_delay_min": None, "n_buses": 3}


def test_facts():
    other = {**BUS, "trip": {"id": "T0", "service_date": "2026-12-08"}, "colour": "red"}
    assert facts_for(OPTION, arrivals(other, BUS), reliability(), "en") == {
        "line": "40",
        "stop": "Menahem Begin Road/Allenby",
        "board_time": "14:12",
        "bus": {
            "minutes": 7,
            "expected_at": "14:10",
            "scheduled_at": "14:12",
            "colour": "orange",
            "gps_age_min": 12,
            "running": {"minutes_early": 2},
            "on_time_pct": 62,
        },
        "reliability": {
            "on_time_pct": 62,
            "typical": {"minutes_late": 3},
            "bad_day": {"minutes_late": 11},
            "n_buses": 84,
            "window_days": 30,
        },
        "colour_rule": {
            "gps_fresh_min": 15,
            "gps_stale_min": 25,
            "on_time_pct_green": 70,
            "steady_pct_green": 70,
            "green_max_min": 20,
        },
    }
    assert isinstance(RULE["on_time_pct_green"], float)  # and shown as 70, not 70.0
    assert facts_for(OPTION, arrivals(BUS), reliability(), "he")["stop"] == OPTION.stop_he


def test_bus_not_among_the_next():
    assert facts_for(OPTION, arrivals(), reliability(), "en")["bus"] is None


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (reliability("calculating", None), "calculating"),
        (reliability("unavailable", None), "unavailable"),
        (reliability("ready", None), "not enough data"),
        (reliability("ready", NO_FIGURE), "not enough data"),
    ],
)
def test_reliability_without_figures(answer, status):
    assert facts_for(OPTION, arrivals(BUS), answer, "en")["reliability"] == {"status": status}


def test_a_bus_that_already_passed():
    later = {**BUS, "trip": {"id": "T9", "service_date": "2026-12-08"}}
    later["eta"] = "2026-12-08T14:31:00+02:00"
    facts = facts_for(OPTION, arrivals(later, passed=[PASSED]), reliability(), "en")
    assert facts["bus"] is None
    assert facts["passed"] == {
        "expected_at": "13:59",
        "running": {"minutes_early": 13},
        "seen_past": True,
    }
    assert facts["next_expected_at"] == "14:31"


def test_on_time_and_unknown_delay():
    on_time = facts_for(OPTION, arrivals({**BUS, "delay_min": 0}), reliability(), "en")
    assert on_time["bus"]["running"] == "on time"
    unknown = facts_for(OPTION, arrivals({**BUS, "delay_min": None}), reliability(), "en")
    assert unknown["bus"]["running"] is None


def test_live_data_unavailable_is_said():
    facts = facts_for(OPTION, arrivals(BUS, live="unavailable"), reliability(), "en")
    assert facts["live_data"] == "unavailable"


def test_another_days_run_of_the_same_trip_is_not_this_bus():
    tomorrow = replace(OPTION, service_date="2026-12-09")
    facts = facts_for(tomorrow, arrivals(BUS, passed=[PASSED]), reliability(), "en")
    assert facts["bus"] is None and "passed" not in facts


def test_facts_for_journey_keys():
    from samples import JOURNEY, journey_check

    from assistant.facts import facts_for_journey

    got = facts_for_journey(JOURNEY, 1, journey_check(), reliability(), "en")
    assert got["lines"] == "line 173, then line 444" and got["line"] == "444"
    assert got["trust"] == "orange" and got["reason"]["stop"] == "בן גוריון/האלה"
    assert "stop_code" not in got["reason"]
    assert got["changes"] == [{"slack_min": 4, "risk": "tight", "next_bus_in_min": 55}]
    assert got["bus"]["how_known"] == "timetable" and got["catchable"] is True
    planned = facts_for_journey(JOURNEY, 0, None, reliability(), "he")
    assert planned["planned"] is True and "bus" not in planned
