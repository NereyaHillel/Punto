"""Transit answers as the explain path sees them."""

from assistant.state import ShownJourney, ShownOption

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

RULE = {
    "gps_fresh_min": 15.0,
    "gps_stale_min": 25.0,
    "on_time_pct_green": 70.0,
    "steady_pct_green": 70.0,
    "green_max_min": 20.0,
}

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


# --- trips with changes (transfers designs) ------------------------------------------


def leg(
    line: str,
    trip: str,
    board: tuple,
    alight: tuple,
    *,
    time="2026-12-09T12:35:00+02:00",
    line_ref=None,
    service_date="2026-12-09",
) -> dict:
    """One leg in transit's v2 shape. board / alight: (code, name_he, stop_index)."""

    def call(stop, at):
        code, name, index = stop
        return {
            "code": code,
            "name_he": name,
            "name_en": None,
            "lat": 32.0,
            "lon": 34.9,
            "time": at,
            "scheduled_time": at,
            "stop_index": index,
        }

    return {
        "line": {
            "short_name": line,
            "line_ref": line_ref or int(line),
            "agency_id": 3,
            "headsign": "",
        },
        "trip": {"id": trip, "service_date": service_date},
        "board": call(board, time),
        "alight": call(alight, time),
        "delay_min": None,
        "gps_age_min": None,
        "source": "timetable",
    }


def connection(slack=4, risk="tight", fallback=55, walk_m=116, walk_min=2) -> dict:
    return {
        "walk_m": walk_m,
        "walk_min": walk_min,
        "slack_min": slack,
        "risk": risk,
        "basis": "default",
        "fallback_min": fallback,
    }


REASON = {
    "kind": "change_risk",
    "stop_code": 35537,
    "stop_name_he": "בן גוריון/האלה",
    "stop_name_en": None,
    "line": "173",
    "slack_min": 4,
    "delay_min": 6,
    "on_time_pct": None,
    "gps_age_min": None,
}


def journey(
    *legs,
    connections=None,
    trust="orange",
    reason=REASON,
    leave="2026-12-09T12:31:00+02:00",
    arrive="2026-12-09T12:56:00+02:00",
) -> dict:
    legs = legs or (
        leg("173", "T173", (39781, "הגפן/סמטת הרימון", 0), (35537, "בן גוריון/האלה", 4)),
        leg(
            "444",
            "T444",
            (35526, "בן גוריון/השקד", 2),
            (40001, "שוהם מרכז", 9),
            time="2026-12-09T12:51:00+02:00",
        ),
    )
    ids = "+".join(f"{g['trip']['id']}@{g['trip']['service_date']}" for g in legs)
    return {
        "id": ids,
        "legs": list(legs),
        "connections": connections if connections is not None else [connection() for _ in legs[1:]],
        "access_walk": {"walk_m": 300, "walk_min": 4},
        "egress_walk": {"walk_m": 130, "walk_min": 2},
        "leave_at": leave,
        "arrive_at": arrive,
        "total_min": 25,
        "walk_m": 546,
        "buses": len(legs),
        "slower_than_walking": False,
        "trust": trust,
        "trust_reason": reason,
    }


def plan_v2(
    *options, walk_min=32, walk_suggested=False, empty_reason=None, next_departure=None
) -> dict:
    return {
        "options": list(options),
        "walk_direct": {"walk_m": 2600, "walk_min": walk_min},
        "walk_suggested": walk_suggested,
        "empty_reason": empty_reason,
        "next_departure": next_departure,
    }


def journey_check(*legs, trust="orange", reason=REASON, connections=None, catchable=True) -> dict:
    legs = legs or (
        {
            "minutes": 6,
            "eta": "2026-12-09T12:35:00+02:00",
            "delay_min": 2,
            "gps_age_min": 9,
            "source": "live",
            "passed": "no",
        },
        {
            "minutes": 22,
            "eta": "2026-12-09T12:51:00+02:00",
            "delay_min": None,
            "gps_age_min": None,
            "source": "timetable",
            "passed": "no",
        },
    )
    return {
        "legs": list(legs),
        "connections": connections if connections is not None else [connection()],
        "trust": trust,
        "trust_reason": reason,
        "catchable": catchable,
    }


JOURNEY = ShownJourney.from_option(journey())
