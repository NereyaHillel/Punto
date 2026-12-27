"""Planning and showing routes, the map card, and what may be said about a shown route.
Code only: the tools (the model asked) and the gates (the rider tapped) share it."""

import uuid
from datetime import datetime
from typing import Any

from assistant.facts import facts_for, facts_for_journey
from assistant.state import Card, Place, ShownJourney, ShownOption, Trip
from assistant.transit_tools import TransitRefused, TransitUnavailable
from assistant.turn import Turn, emit
from assistant.words import lines_text, say


def clock(iso: str) -> str:
    return f"{datetime.fromisoformat(iso):%H:%M}"


def _lines(journey: dict, lang: str) -> str:
    return lines_text([g["line"]["short_name"] for g in journey["legs"]], lang)


# --- gate 1: the map card ---------------------------------------------------------------


def approved(turn: Turn, trip: Trip) -> bool:
    """Did the rider approve these places on the map? Their own position needs no new
    approval while they ride, or when the origin they approved was their position."""
    known, chat = turn.chat.trip, turn.chat
    if known.origin is None or not trip.destination.same(known.destination):
        return False
    if trip.origin.gps:
        return known.origin.gps or chat.riding is not None
    return trip.origin.same(known.origin)


def show_map(turn: Turn, trip: Trip) -> None:
    chat = turn.chat
    chat.card, chat.gate = Card(uuid.uuid4().hex, trip), "places"
    turn.tell("confirm")
    emit(
        "confirm_places",
        {
            "confirmation": chat.card.id,
            "origin": [trip.origin.shown()],
            "destination": [trip.destination.shown()],
        },
    )


def set_next(turn: Turn, place: Place | None) -> None:
    """Remember (or forget) where the rider goes after this trip; web offers it on arrival."""
    turn.chat.next = place
    emit("next_destination", {"name": place.name if place else None})


# --- gate 2: the route cards --------------------------------------------------------------


def _point(place: Place) -> dict:
    point: dict[str, Any] = {"lat": place.lat, "lon": place.lon}
    if place.stop_code is not None:
        point["stop_code"] = place.stop_code
    return point


def _summarise(turn: Turn, result: dict) -> None:
    """One sentence about transit's answer, with its values only."""
    options, later, lang = result["options"], result["next_departure"], turn.chat.lang
    if options:
        first = options[0]
        turn.tell(
            "options_one" if len(options) == 1 else "options_many",
            count=len(options),
            lines=_lines(first, lang),
            time=clock(first["leave_at"]),
        )
    elif result["empty_reason"] == "no_service" and later:
        turn.tell(
            "no_service",
            lines=_lines(later, lang),
            date=f"{datetime.fromisoformat(later['leave_at']):%d/%m}",
            time=clock(later["leave_at"]),
        )
    else:
        turn.tell("no_route")


async def show_routes(turn: Turn, trip: Trip, *, lead: str | None = None) -> dict:
    """Plans `trip`, whose places are approved, and shows the route cards. `lead`: a
    sentence to say first. Returns what the model should know of it. TransitRefused:
    nothing has changed."""
    chat = turn.chat
    now = trip.time == "now"
    time_type = "depart_at" if now else trip.time_type
    result = await turn.transit.plan_journey(
        {
            "origin": _point(trip.origin),
            "destination": _point(trip.destination),
            "time": None if now else trip.time,
            "time_type": time_type,
            "sort": trip.sort,
            "walk_radius_m": trip.walk_radius_m,
        }
    )
    chat.trip, chat.card, chat.riding, chat.gate = trip, None, None, "route"
    chat.shown = []
    chat.sentences = {k: v for k, v in chat.sentences.items() if not k.startswith("r")}
    if trip.destination.same(chat.next):
        set_next(turn, None)  # this is that trip
    if lead:
        turn.tell(lead)
    walk_min = result["walk_direct"]["walk_min"]
    if result["walk_suggested"] and not trip.prefers_bus and not trip.walk_offered:
        trip.walk_offered = True
        turn.tell("walk_only", minutes=walk_min)
        emit("walk_suggestion", {"walk_min": walk_min})
        return {"shown": "a suggestion to walk, with a button to see the buses anyway"}
    cards = result["options"] or ([later] if (later := result["next_departure"]) else [])
    trip.latest_leave = max((o["leave_at"] for o in result["options"]), default=None)
    chat.shown = [ShownJourney.from_option(o) for o in cards]
    short = walk_min <= turn.settings.walk_line_max_minutes
    emit(
        "options",
        {
            **result,
            "options": cards,
            "sort": trip.sort,
            "time": trip.time,
            "time_type": time_type,
            "walk_line": walk_min if short else None,
        },
    )
    _summarise(turn, result)
    if not result["options"] and trip.prefers_bus:  # no bus now (a later one may be shown)
        turn.tell("walk_too", minutes=walk_min)
    return {"shown": _cards_for_model(turn, cards), "empty_reason": result["empty_reason"]}


def _cards_for_model(turn: Turn, cards: list[dict]) -> list[dict]:
    out = []
    for n, option in enumerate(cards, 1):
        leave, arrive = clock(option["leave_at"]), clock(option["arrive_at"])
        lines = _lines(option, turn.chat.lang)
        turn.chat.sentences[f"r{n}"] = turn.say(
            "route", n=n, lines=lines, leave=leave, arrive=arrive
        )
        out.append(
            {
                "option": n,
                "lines": [g["line"]["short_name"] for g in option["legs"]],
                "leave": leave,
                "arrive": arrive,
                "walk_m": option["walk_m"],
                "trust": option["trust"],
                "marker": f"[r{n}]",
            }
        )
    return out


async def start(turn: Turn, option_id: str) -> None:
    """The rider tapped "התחלה": start if the route can still be caught, live. transit
    down: start on the plan, and say so. Gone: say so, and show fresh routes."""
    chat = turn.chat
    journey = next((j for j in chat.shown if j.id == option_id), None)
    if journey is None:
        turn.tell("start_old")
        return
    try:
        catchable = (await turn.transit.check_journey(journey.leg_refs())).get("catchable")
    except TransitUnavailable:
        turn.tell("start_as_planned")
        catchable = True
    except TransitRefused:  # no longer in the timetable
        catchable = False
    if not catchable:
        fresh = await show_routes(turn, chat.trip, lead="start_gone")
        turn.note("The rider tapped Start, but that bus is gone; fresh routes are shown", **fresh)
        return
    chat.riding = journey.id
    emit("trip_started", {"option_id": journey.id})
    turn.note("The rider started a route and is on the way", option=chat.shown.index(journey) + 1)


# --- what may be said about a shown route --------------------------------------------------


def find_shown(turn: Turn, option: int | None, line: str | None) -> tuple[ShownJourney, int] | None:
    """The route and the bus asked about. A named line must have been shown: never explain
    a different bus. Nothing named: the route being ridden, else the open card, else the
    first; and its first bus."""
    chat = turn.chat
    if option is not None:
        if not 1 <= option <= len(chat.shown):
            return None
        shown = [chat.shown[option - 1]]
    else:
        shown = sorted(
            chat.shown, key=lambda j: (j.id != chat.riding, j.id != turn.selected)
        )  # stable: the first card stays first
    if line:
        wanted = line.strip().casefold()
        return next(
            (
                (j, i)
                for j in shown
                for i, leg in enumerate(j.legs)
                if leg.line.casefold() == wanted
            ),
            None,
        )
    return (shown[0], 0) if shown else None


def _no_bus(facts: dict, lang: str) -> list[str]:
    """The option's bus isn't among the arrivals: it has gone, or it is far off."""
    line, gone = facts["line"], facts.get("passed")
    if gone:
        key = "explain_passed" if gone["seen_past"] else "explain_maybe_passed"
        parts = [say(key, lang, line=line, time=gone["expected_at"])]
        if next_at := facts.get("next_expected_at"):
            parts.append(say("explain_next", lang, time=next_at))
    else:
        parts = [say("explain_not_yet", lang, line=line)]
    if (pct := facts["reliability"].get("on_time_pct")) is not None:
        parts.append(say("explain_history", lang, pct=pct))
    return parts


def _reason(trust: str, reason: dict, lang: str) -> str:
    """The one fact that decided the colour."""
    kind, stop, line = reason["kind"], reason.get("stop"), reason.get("line")
    slack, delay = reason.get("slack_min"), reason.get("delay_min")
    if kind == "change_risk":
        if slack is not None and slack < 0:  # a late bus already broke it: no "-3 min"
            return say("reason_change_broken", lang, stop=stop, line=line)
        if delay is None:
            return say("reason_change_tight_default", lang, stop=stop, slack=slack)
        key = "reason_change_miss" if trust == "red" else "reason_change_tight"
        return say(key, lang, stop=stop, line=line, delay=delay, slack=slack)
    if kind == "line_reliability":
        return say("reason_line", lang, line=line, stop=stop, pct=reason.get("on_time_pct"))
    if kind == "line_varies":
        return say("reason_line_varies", lang, line=line, stop=stop)
    if kind == "bus_far":
        return say("reason_bus_far", lang)
    if kind == "first_bus_gps":
        age = reason.get("gps_age_min")
        return say("reason_gps_none", lang) if age is None else say("reason_gps_old", lang, age=age)
    if kind == "no_history":
        return say("reason_no_history", lang, line=line, stop=stop)
    return say(
        {"first_bus_missing": "reason_missing", "live_unavailable": "reason_live_unavailable"}[
            kind
        ],
        lang,
    )


def _about(journey: ShownJourney, facts: dict, lang: str) -> list[str]:
    """Every sentence the facts support: the verdict and its reason first."""
    line, stop = facts["line"], facts["stop"]
    trust = facts["trust"]
    verdict = say("explain_route", lang, lines=facts["lines"], verdict=say(f"trust_{trust}", lang))
    planned = facts.get("planned")
    parts = [f"{say('as_planned', lang)} {verdict}" if planned else verdict]
    if facts["reason"]:
        parts.append(_reason(trust, facts["reason"], lang))
    if planned:
        parts.append(say("bus_planned", lang, line=line, stop=stop, time=facts["board_time"]))
    else:
        at = facts["bus"]["expected_at"]
        parts.append(say("bus_expected", lang, line=line, stop=stop, time=at))
    figures = facts["reliability"]
    if (pct := figures.get("on_time_pct")) is not None:
        parts.append(say("reason_line", lang, line=line, stop=stop, pct=pct))
        typical, bad = figures["typical"], figures["bad_day"]
        if isinstance(typical, dict) and "minutes_late" in typical and isinstance(bad, dict):
            late = {"typical": typical["minutes_late"], "bad": bad["minutes_late"]}
            parts.append(say("usually_late", lang, line=line, **late))
    else:
        parts.append(say("reason_no_history", lang, line=line, stop=stop))
    for change, leg in zip(facts.get("changes", []), journey.legs[1:], strict=False):
        at = (leg.stop_en if lang == "en" else None) or leg.stop_he
        if change["slack_min"] >= 0:
            parts.append(say("change", lang, slack=change["slack_min"], stop=at))
        if change["next_bus_in_min"] is not None:
            parts.append(say("change_fallback", lang, stop=at, next=change["next_bus_in_min"]))
    return list(dict.fromkeys(parts))  # the reason may repeat a figure


async def about(turn: Turn, journey: ShownJourney, index: int) -> list[str]:
    """A shown route as it is now, in ready sentences. TransitRefused: it is no longer in
    the timetable."""
    lang, transit, leg = turn.chat.lang, turn.transit, journey.legs[index]
    try:
        check = await transit.check_journey(journey.leg_refs())
    except TransitUnavailable:
        check = None  # say what the plan said, and that it is the plan's
    if check and check["legs"][index]["passed"] != "no":
        option = ShownOption(
            leg.line,
            leg.line_ref,
            leg.board_code,
            leg.stop_he,
            leg.stop_en,
            leg.trip_id,
            leg.service_date,
            leg.board_time,
        )
        arrivals = await transit.next_buses(leg.board_code, leg.line_ref)
        reliability = await transit.stop_reliability(leg.line_ref, leg.board_code, leg.board_time)
        return _no_bus(facts_for(option, arrivals, reliability, lang), lang)
    reliability = await transit.stop_reliability(leg.line_ref, leg.board_code, leg.board_time)
    return _about(journey, facts_for_journey(journey, index, check, reliability, lang), lang)
