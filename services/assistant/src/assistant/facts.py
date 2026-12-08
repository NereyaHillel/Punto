"""What the model may say about one bus: a small object built from transit's answers.
Every number in a reply must come from here (check.py)."""

from datetime import datetime

from assistant.state import ShownOption


def _clock(iso: str) -> str:
    return f"{datetime.fromisoformat(iso):%H:%M}"


def _whole(value):
    """62.0 -> 62, so the model and the check see the same digits."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _running(minutes) -> dict | str | None:
    """A delay in words that can't be misread: "-13" is not something to show a rider."""
    if minutes is None:
        return None
    minutes = _whole(minutes)
    if minutes == 0:
        return "on time"
    return {"minutes_late": minutes} if minutes > 0 else {"minutes_early": -minutes}


def _reliability(answer: dict) -> dict:
    selected = answer["selected"]
    if answer["status"] != "ready":
        return {"status": answer["status"]}
    if not selected or selected["on_time_pct"] is None:
        return {"status": "not enough data"}
    return {
        "on_time_pct": _whole(selected["on_time_pct"]),
        "typical": _running(selected["median_delay_min"]),
        "bad_day": _running(selected["p90_delay_min"]),
        "n_buses": selected["n_buses"],
        "window_days": answer["window_days"],
    }


def _of_trip(buses: list[dict], option: ShownOption) -> dict | None:
    wanted = {"id": option.trip_id, "service_date": option.service_date}
    return next((b for b in buses if b["trip"] == wanted), None)


def facts_for(option: ShownOption, arrivals: dict, reliability: dict, lang: str) -> dict:
    bus = _of_trip(arrivals["buses"], option)
    gone = None if bus else _of_trip(arrivals["passed"], option)
    facts = {
        "line": option.line,
        "stop": (option.stop_en if lang == "en" else None) or option.stop_he,
        "board_time": _clock(option.board_time),
        "bus": bus
        and {
            "minutes": bus["minutes"],
            "expected_at": _clock(bus["eta"]),
            "scheduled_at": _clock(bus["scheduled_at"]),
            "colour": bus["colour"],
            "gps_age_min": bus["gps_age_min"],
            "running": _running(bus["delay_min"]),
            "on_time_pct": _whole(bus["on_time_pct"]),
        },
        "reliability": _reliability(reliability),
        "colour_rule": {k: _whole(v) for k, v in arrivals["colour_rule"].items()},
    }
    if gone:
        facts["passed"] = {
            "expected_at": _clock(gone["expected_at"]),
            "running": _running(gone["delay_min"]),
            "seen_past": gone["seen_past"],
        }
        if arrivals["buses"]:
            facts["next_expected_at"] = _clock(arrivals["buses"][0]["eta"])
    if arrivals["live"] != "ok":
        facts["live_data"] = arrivals["live"]
    return facts
