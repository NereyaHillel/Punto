"""What the model may say about one bus: a small object built from transit's answers.
Every number in a reply must come from here (check.py)."""

from datetime import datetime

from assistant.state import ShownJourney, ShownOption
from assistant.words import lines_text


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


def _stop_name(reason: dict, lang: str) -> str | None:
    return (reason.get("stop_name_en") if lang == "en" else None) or reason.get("stop_name_he")


def facts_for_journey(
    journey: ShownJourney, leg: int, check: dict | None, reliability: dict, lang: str
) -> dict:
    """What the model may say about a shown option: the live check (or the plan's verdict
    when the check is unavailable) and the asked-about bus's reliability."""
    shown = journey.legs[leg]
    reason = (check["trust_reason"] if check else journey.reason) or None
    facts: dict = {
        "lines": lines_text([g.line for g in journey.legs], lang),
        "line": shown.line,
        "stop": (shown.stop_en if lang == "en" else None) or shown.stop_he,
        "board_time": _clock(shown.board_time),
        "trust": check["trust"] if check else journey.trust,
        "reason": reason
        and {
            **{k: _whole(v) for k, v in reason.items() if v is not None and "stop_" not in k},
            "stop": _stop_name(reason, lang),
        },
        "reliability": _reliability(reliability),
    }
    if check is None:
        facts["planned"] = True
        return facts
    facts["changes"] = [
        {"slack_min": c["slack_min"], "risk": c["risk"], "next_bus_in_min": c["fallback_min"]}
        for c in check["connections"]
    ]
    state = check["legs"][leg]
    facts["bus"] = {
        "minutes": state["minutes"],
        "expected_at": _clock(state["eta"]),
        "running": _running(state["delay_min"]),
        "gps_age_min": state["gps_age_min"],
        "how_known": state["source"],
    }
    facts["catchable"] = check["catchable"]
    return facts
