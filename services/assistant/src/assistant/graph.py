"""The chat's path (spec §4), as a LangGraph graph that code drives: understand a typed
message (or apply a button), then do the one next thing the trip still needs. Planning is
only reachable once the rider has confirmed both places.

Events are emitted as (name, data); every sentence comes from words.py."""

import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any, Literal, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field

from assistant import check
from assistant.facts import facts_for
from assistant.settings import Settings
from assistant.state import Conversation, Place, ShownOption
from assistant.tracing import Trace, TracedTransit
from assistant.transit_tools import Transit, TransitRefused
from assistant.understand import Model, ModelUnavailable, Understanding
from assistant.words import say


class PlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=300)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class ConfirmPlaces(BaseModel):
    """The map's Confirm button, with the points as the rider left them."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["confirm_places"]
    confirmation: str = Field(max_length=64, description="from the confirm_places event")
    origin: PlaceIn
    destination: PlaceIn


class SetSort(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["set_sort"]
    sort: Literal["fastest", "least_walking"]


type Action = ConfirmPlaces | SetSort


class Turn(TypedDict, total=False):
    conversation: Conversation
    message: str | None
    action: Action | None
    location: tuple[float, float] | None
    selected: str | None  # trip id of the card the rider has open
    explaining: bool  # the message is a question about a shown bus
    line: str | None  # the line number it names
    model: Model
    transit: Transit
    settings: Settings
    now: datetime
    trace: Trace
    done: bool  # the reply is complete: nothing else to do


def _emit(name: str, data: dict[str, Any]) -> None:
    get_stream_writer()((name, data))


def _tell(conversation: Conversation, key: str, **values) -> None:
    _emit("text", {"text": say(key, conversation.lang, **values)})


# --- understand / buttons -------------------------------------------------------------


def _merge(conversation: Conversation, said: Understanding, settings: Settings) -> None:
    trip = conversation.trip
    new_destination = said.destination and said.destination != trip.destination_text
    if said.intent == "plan_trip" and new_destination and trip.destination_text:
        # A new trip: the old time and preferences don't carry over.
        trip.time, trip.time_type, trip.latest_leave = None, "depart_at", None
        trip.sort, trip.walk_radius_m = "fastest", None
    if new_destination and not trip.origin_text:
        trip.origin = None  # it was the GPS: the rider may have moved
    if said.origin and said.origin != trip.origin_text:
        trip.origin_text, trip.origin = said.origin, None  # to be confirmed again
        conversation.confirmation = None
    if new_destination:
        trip.destination_text, trip.destination = said.destination, None
        conversation.confirmation = None
    if said.time:
        trip.time, trip.time_type, trip.latest_leave = said.time, "depart_at", None
    if said.time_type:
        trip.time_type = said.time_type
    match said.change:
        case "less_walking":
            trip.sort = "least_walking"
        case "fastest":
            trip.sort = "fastest"
        case "more_walking":
            trip.walk_radius_m = settings.more_walking_radius_m
        case "later" if trip.latest_leave:
            after = datetime.fromisoformat(trip.latest_leave) + timedelta(minutes=1)
            trip.time, trip.time_type = f"{after:%Y-%m-%dT%H:%M}", "depart_at"
            trip.latest_leave = None


async def understand(turn: Turn) -> Turn:
    conversation = turn["conversation"]
    said = await turn["model"].understand(
        turn["message"],
        now=turn["now"],
        asked=conversation.asked,
        trip=conversation.trip,
        trace=turn["trace"],
    )
    if said.language:
        conversation.lang = said.language
    if said.intent == "off_topic":
        _tell(conversation, "off_topic")
        return {"done": True}
    if said.intent == "explain":  # the trip, and what we asked for, stay as they are
        return {"explaining": True, "line": said.line}
    conversation.asked = None
    _merge(conversation, said, turn["settings"])
    return {}


async def apply_action(turn: Turn) -> Turn:
    conversation, action = turn["conversation"], turn["action"]
    trip = conversation.trip
    conversation.asked = None
    if isinstance(action, SetSort):
        trip.sort = action.sort
        return {}
    if action.confirmation != conversation.confirmation:
        return {}  # an old map's button: show where the trip stands now instead
    trip.origin = Place(**action.origin.model_dump())
    trip.destination = Place(**action.destination.model_dump())
    trip.destination_text = trip.destination_text or action.destination.name
    return {}


# --- what next ------------------------------------------------------------------------


def _gps(turn: Turn) -> tuple[float, float] | None:
    """Where the rider is, unless transit already said it can't plan from there."""
    location = turn["location"]
    return None if location == turn["conversation"].refused_gps else location


def next_step(turn: Turn) -> str:
    if turn.get("done"):
        return END
    if turn.get("explaining"):
        return "explain"
    trip = turn["conversation"].trip
    has_origin = trip.origin or trip.origin_text or _gps(turn)
    if not (trip.destination or trip.destination_text) or not trip.time or not has_origin:
        return "ask"
    if not (trip.origin and trip.destination):
        return "confirm"
    return "plan"


async def ask(turn: Turn) -> Turn:
    conversation = turn["conversation"]
    trip = conversation.trip
    if not (trip.destination or trip.destination_text):
        conversation.asked = "destination"
    elif not trip.time:
        conversation.asked = "time"
    else:
        conversation.asked = "origin"
    _tell(conversation, f"ask_{conversation.asked}")
    return {}


# --- confirm on the map ---------------------------------------------------------------


def _candidate(item: dict, lang: str) -> dict:
    """A name that tells places apart: stops share names across cities."""
    if item["kind"] == "stop":
        name = (item.get("name_en") if lang == "en" else None) or item["name_he"]
        city = (item.get("city_en") if lang == "en" else None) or item.get("city_he")
        if city and city not in name:
            name = f"{name}, {city}"
    else:
        name = item["name"]
    return {"name": name, "lat": item["lat"], "lon": item["lon"]}


def _choose(items: list[dict], text: str, lang: str, shown: int) -> list[dict]:
    """Up to `shown` places for the map. Stops and addresses both get room (transit lists
    stops first, which would crowd the addresses out); a text with a number is an address,
    so places lead. Entries with one name (two sides of a road) appear once."""
    kinds: dict[str, dict[str, dict]] = {"stop": {}, "place": {}}
    for item in items:
        candidate = _candidate(item, lang)
        kinds[item["kind"]].setdefault(candidate["name"], candidate)
    stops, places = list(kinds["stop"].values()), list(kinds["place"].values())
    first, second = (places, stops) if re.search(r"\d", text) else (stops, places)
    lead = max(shown - len(second), (shown + 1) // 2)
    return (first[:lead] + second)[:shown]


async def _candidates(turn: Turn, text: str) -> list[dict]:
    lang, near = turn["conversation"].lang, turn["location"]
    # With a location transit prefers stops near it; it refuses one outside Israel.
    for attempt in [near, None] if near else [None]:
        try:
            found = await turn["transit"].find_place(text, lang=lang, near=attempt)
        except TransitRefused:
            continue
        return _choose(found["items"], text, lang, turn["settings"].candidates_shown)
    return []


async def confirm(turn: Turn) -> Turn:
    conversation = turn["conversation"]
    trip = conversation.trip
    ends: dict[str, list[dict]] = {}
    for end in ("origin", "destination"):
        confirmed, text = getattr(trip, end), getattr(trip, f"{end}_text")
        if confirmed:
            ends[end] = [asdict(confirmed)]
        elif text:
            ends[end] = await _candidates(turn, text)
            if not ends[end]:
                setattr(trip, f"{end}_text", None)
                conversation.asked = end
                _tell(conversation, "not_found", place=text)
                return {}
        else:  # the origin is where the rider is
            lat, lon = turn["location"]
            ends[end] = [{"name": say("my_location", conversation.lang), "lat": lat, "lon": lon}]
    conversation.confirmation = uuid.uuid4().hex
    _tell(conversation, "confirm")
    _emit("confirm_places", {"confirmation": conversation.confirmation, **ends})
    return {}


# --- plan -----------------------------------------------------------------------------


def _clock(iso: str) -> str:
    return f"{datetime.fromisoformat(iso):%H:%M}"


def _summarise(conversation: Conversation, result: dict) -> None:
    """One sentence about transit's answer, with its values only."""
    options, next_departure = result["options"], result["next_departure"]
    if options:
        first = options[0]
        _tell(
            conversation,
            "options_one" if len(options) == 1 else "options_many",
            count=len(options),
            line=first["line"]["short_name"],
            time=_clock(first["leave_at"]),
        )
    elif result["empty_reason"] == "walk_faster":
        _tell(conversation, "walk_faster", minutes=result["walk_direct"]["walk_min"])
    elif result["empty_reason"] == "no_service" and next_departure:
        leave = next_departure["leave_at"]
        _tell(
            conversation,
            "no_service",
            line=next_departure["line"]["short_name"],
            date=f"{datetime.fromisoformat(leave):%d/%m}",
            time=_clock(leave),
        )
    else:
        _tell(conversation, "no_route")


def _ask_again(turn: Turn, refused: TransitRefused) -> None:
    """transit can't plan this: forget the part it refused and ask for that one."""
    conversation = turn["conversation"]
    trip = conversation.trip
    # transit's detail names a place outside Israel; anything else is the time.
    end = next(
        (e for e in ("origin", "destination") if refused.detail.startswith(f"{e} must be")), None
    )
    if end:
        if end == "origin" and not trip.origin_text:
            conversation.refused_gps = turn["location"]
        setattr(trip, end, None)
        setattr(trip, f"{end}_text", None)
        conversation.confirmation = None
        conversation.asked = end
    else:
        trip.time, conversation.asked = None, "time"
    _tell(conversation, "cant_plan")
    _tell(conversation, f"ask_{conversation.asked}")


async def plan(turn: Turn) -> Turn:
    conversation = turn["conversation"]
    trip = conversation.trip
    now = trip.time == "now"
    time_type = "depart_at" if now else trip.time_type
    try:
        result = await turn["transit"].plan_trip(
            {
                "origin": {"lat": trip.origin.lat, "lon": trip.origin.lon},
                "destination": {"lat": trip.destination.lat, "lon": trip.destination.lon},
                "time": None if now else trip.time,
                "time_type": time_type,
                "sort": trip.sort,
                "walk_radius_m": trip.walk_radius_m,
            }
        )
    except TransitRefused as refused:
        _ask_again(turn, refused)
        return {}
    trip.latest_leave = max((o["leave_at"] for o in result["options"]), default=None)
    conversation.shown = [
        ShownOption(
            line=o["line"]["short_name"],
            line_ref=o["line"]["line_ref"],
            stop_code=o["board"]["code"],
            stop_he=o["board"]["name_he"],
            stop_en=o["board"]["name_en"],
            trip_id=o["trip"]["id"],
            service_date=o["trip"]["service_date"],
            board_time=o["board"]["time"],
        )
        for o in result["options"]
    ]
    _emit("options", {**result, "sort": trip.sort, "time": trip.time, "time_type": time_type})
    _summarise(conversation, result)
    return {}


# --- questions about a shown bus ------------------------------------------------------


def _pick(shown: list[ShownOption], line: str | None, selected: str | None) -> ShownOption | None:
    """The line named, else the open card, else the first. None if a named line wasn't
    shown: never explain a different bus than the one asked about."""
    if line:
        shown = [o for o in shown if o.line.casefold() == line.strip().casefold()]
    return next((o for o in shown if o.trip_id == selected), shown[0] if shown else None)


async def _written(turn: Turn, facts: dict) -> str | None:
    """The model's explanation if it passes the check, with one retry; else None."""
    lang, wrong = turn["conversation"].lang, None
    for attempt in ("passed", "retried"):
        try:
            reply = await turn["model"].explain(
                turn["message"], facts, lang=lang, problem=wrong, trace=turn["trace"]
            )
        except ModelUnavailable:
            break
        wrong = check.problem(reply, facts, lang=lang, max_chars=turn["settings"].explain_max_chars)
        if wrong is None:
            turn["trace"].note(explanation=attempt)
            return reply
    turn["trace"].note(explanation="fallback")
    return None


def _no_bus(facts: dict, lang: str) -> str:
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
    return " ".join(parts)


def _stated(facts: dict, lang: str) -> str:
    """The facts in fixed sentences, for when the model's words can't be used."""
    bus, line = facts["bus"], facts["line"]
    rule = facts["colour_rule"]
    parts = [say("explain_colour", lang, line=line, colour=say(f"colour_{bus['colour']}", lang))]
    if bus["gps_age_min"] is None:
        parts.append(say("explain_no_gps", lang))
    else:
        parts.append(say("explain_gps", lang, age=bus["gps_age_min"], fresh=rule["gps_fresh_min"]))
    if bus["on_time_pct"] is None:
        parts.append(say("explain_no_figures", lang))
    else:
        parts.append(
            say(
                "explain_on_time",
                lang,
                pct=bus["on_time_pct"],
                green=rule["on_time_pct_green"],
            )
        )
    return " ".join(parts)


async def explain(turn: Turn) -> Turn:
    conversation = turn["conversation"]
    if not conversation.shown:
        _tell(conversation, "plan_first")
        return {}
    option = _pick(conversation.shown, turn["line"], turn["selected"])
    if option is None:
        _tell(conversation, "line_not_shown", line=turn["line"][:10])
        return {}
    transit = turn["transit"]
    try:
        arrivals = await transit.next_buses(option.stop_code, option.line_ref)
        reliability = await transit.stop_reliability(
            option.line_ref, option.stop_code, option.board_time
        )
    except TransitRefused:  # e.g. the timetable was reloaded since
        _tell(conversation, "plan_first")
        return {}
    facts = facts_for(option, arrivals, reliability, conversation.lang)
    if facts["bus"]:
        text = await _written(turn, facts) or _stated(facts, conversation.lang)
    else:  # no colour to explain, and a model asked anyway made one up
        turn["trace"].note(explanation="fixed")
        text = _no_bus(facts, conversation.lang)
    _emit("text", {"text": text})
    return {}


# --- the graph ------------------------------------------------------------------------


def _build():
    graph = StateGraph(Turn)
    for node in (understand, apply_action, ask, confirm, plan, explain):
        graph.add_node(node.__name__, node)
    graph.add_conditional_edges(
        START,
        lambda turn: "apply_action" if turn.get("action") else "understand",
        ["understand", "apply_action"],
    )
    for first in ("understand", "apply_action"):
        graph.add_conditional_edges(first, next_step, ["ask", "confirm", "plan", "explain", END])
    for last in ("ask", "confirm", "plan", "explain"):
        graph.add_edge(last, END)
    return graph.compile()


_GRAPH = _build()


async def run_turn(
    conversation: Conversation,
    *,
    message: str | None,
    action: Action | None,
    location: tuple[float, float] | None,
    selected: str | None = None,
    model: Model,
    transit: Transit,
    settings: Settings,
    now: datetime,
    trace: Trace | None = None,
) -> AsyncIterator[tuple[str, dict]]:
    """One rider turn; yields (event, data) as they happen."""
    trace = trace or Trace()
    start: Turn = {
        "conversation": conversation,
        "message": message,
        "action": action,
        "location": location,
        "selected": selected,
        "model": model,
        "transit": TracedTransit(transit, trace),
        "trace": trace,
        "settings": settings,
        "now": now,
    }
    async for event in _GRAPH.astream(start, stream_mode="custom"):
        yield event
