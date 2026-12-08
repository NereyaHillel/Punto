"""Transit answers as the explain path sees them."""

from assistant.state import ShownOption

OPTION = ShownOption(
    line="40",
    line_ref=2444,
    stop_code=21426,
    stop_he="דרך מנחם בגין/אלנבי",
    stop_en="Menahem Begin Road/Allenby",
    trip_id="T1",
    service_date="2026-12-08",
    board_time="2026-12-08T14:12:00+02:00",
)

RULE = {"gps_fresh_min": 15.0, "gps_stale_min": 25.0, "on_time_pct_green": 70.0}

BUS = {
    "trip": {"id": "T1", "service_date": "2026-12-08"},
    "scheduled_at": "2026-12-08T14:12:00+02:00",
    "eta": "2026-12-08T14:10:00+02:00",
    "minutes": 7,
    "delay_min": -2,
    "gps_age_min": 12,
    "on_time_pct": 62.0,
    "colour": "orange",
}


def arrivals(*buses, live="ok", passed=()) -> dict:
    return {"live": live, "colour_rule": RULE, "buses": list(buses), "passed": list(passed)}


PASSED = {
    "trip": {"id": "T1", "service_date": "2026-12-08"},
    "scheduled_at": "2026-12-08T14:12:00+02:00",
    "expected_at": "2026-12-08T13:59:00+02:00",
    "delay_min": -13,
    "seen_past": True,
}


FIGURES = {
    "on_time_pct": 62,
    "median_delay_min": 3,
    "p90_delay_min": 11,
    "n_buses": 84,
}


def reliability(status="ready", selected=FIGURES) -> dict:
    return {"status": status, "window_days": 30, "selected": selected}
