"""The chat's path (spec §4), as a LangGraph graph that code drives: understand a typed
message (or apply a button), then do the one next thing the trip still needs. Planning is
only reachable once the rider has confirmed both places.

Events are emitted as (name, data); every sentence comes from words.py."""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any, Literal, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field

from assistant import check
from assistant.facts import facts_for, facts_for_journey
from assistant.places import Result, ToChoose, checked, merged, model_input, results_of
from assistant.settings import Settings
from assistant.state import Conversation, Place, PlaceQuestion, ShownJourney, ShownOption
from assistant.tracing import Trace, TracedTransit
from assistant.transit_tools import Transit, TransitRefused, TransitUnavailable
from assistant.understand import Model, ModelUnavailable, Understanding
from assistant.words import lines_text, say


class PlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=300)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    stop_code: int | None = Field(None, ge=0, description="A stop the rider tapped: only it")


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


class ByBus(BaseModel):
    """The "by bus anyway" button under a suggestion to walk."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["by_bus"]


class Replan(BaseModel):
    """The trip screen's "plan again from here" (a missed bus or a broken change)."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["replan"]


type Action = ConfirmPlaces | SetSort | ByBus | Replan


class Turn(TypedDict, total=False):
    conversation: Conversation
    message: str | None
    action: Action | None
    location: tuple[float, float] | None
    selected: str | None  # id of the option card the rider has open
    explaining: bool  # the message is a question about a shown bus
    line: str | None  # the line number it names
    model: Model
    transit: Transit
    settings: Settings
    now: datetime
    trace: Trace
    done: bool  # the reply is complete: nothing else to do
    by_bus: bool  # this turn the rider asked for the bus
    replan: str  # this turn the rider asked to plan again: "here" (GPS) or "same_origin"
    answering: dict[str, str]  # an answer to our question about a place: end -> its text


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
        trip.prefers_bus = trip.walk_offered = False
    if new_destination and not trip.origin_text:
        trip.origin = None  # it was the GPS: the rider may have moved
    if said.origin and said.origin != trip.origin_text:
        trip.origin_text, trip.origin = said.origin, None  # to be confirmed again
        conversation.confirmation = None
        conversation.chosen.pop("origin", None)
    if new_destination:
        trip.destination_text, trip.destination = said.destination, None
        conversation.confirmation = None
        conversation.chosen.pop("destination", None)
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
        case "by_bus":
            trip.prefers_bus = True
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
        if not conversation.shown and conversation.trip.walk_offered:
            # "When is the bus?" right after walking was suggested: they want the bus.
            conversation.trip.prefers_bus = True
            return {"by_bus": True}
        return {"explaining": True, "line": said.line}
    conversation.asked = None
    wanted_bus = conversation.trip.prefers_bus
    answering = _answers(conversation, said, turn["message"])
    if answering:  # the asked ends keep what the rider first wrote
        said = said.model_copy(update=dict.fromkeys(answering))
    _merge(conversation, said, turn["settings"])
    found: Turn = {"answering": answering} if answering else {}
    if conversation.trip.prefers_bus and not wanted_bus:
        found["by_bus"] = True
    return found


def _answers(conversation: Conversation, said: Understanding, message: str) -> dict[str, str]:
    """When we asked which place the rider meant: the answer's text for each asked end it
    names. A reply that names no place answers the first asked end, unless it says
    something else (a time, a change): then the question stays open. A new destination
    starts a new trip, which drops the question."""
    asked = conversation.place_question
    if not asked:
        return {}
    trip = conversation.trip
    if (
        said.destination
        and said.destination != trip.destination_text
        and "destination" not in asked
    ):
        asked.clear()
        return {}
    named = {end: text for end in asked if (text := getattr(said, end))}
    if named:
        return named
    if said.time or said.time_type or said.change:
        return {}
    first = next(end for end in ("origin", "destination") if end in asked)
    return {first: message}


async def apply_action(turn: Turn) -> Turn:
    conversation, action = turn["conversation"], turn["action"]
    trip = conversation.trip
    conversation.asked = None
    if isinstance(action, SetSort):
        trip.sort = action.sort
        return {}
    if isinstance(action, ByBus):
        trip.prefers_bus = True
        return {"by_bus": True}
    if isinstance(action, Replan):
        if gps := _gps(turn):  # else the confirmed origin stays
            name = say("my_location", conversation.lang)
            trip.origin, trip.origin_text = Place(name, *gps), None
        trip.time, trip.time_type, trip.latest_leave = "now", "depart_at", None
        trip.walk_offered = True  # they are on the way: no walking suggestion
        return {"replan": "here" if gps else "same_origin"}
    if action.confirmation != conversation.confirmation:
        return {}  # an old map's button: show where the trip stands now instead
    trip.origin = Place(**action.origin.model_dump())
    trip.destination = Place(**action.destination.model_dump())
    conversation.chosen.clear()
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


async def _search(turn: Turn, text: str) -> list[Result]:
    """transit's results for `text`, named for the card ([] if it found nothing)."""
    lang, near = turn["conversation"].lang, turn["location"]
    # With a location transit prefers stops near it; it refuses one outside Israel.
    for attempt in [near, None] if near else [None]:
        try:
            found = await turn["transit"].find_place(text, lang=lang, near=attempt)
        except TransitRefused:
            continue
        return results_of(found["items"], lang)
    return []


def _known(turn: Turn, end: str) -> Place | None:
    """An end the rider confirmed, or that we already picked for the card."""
    conversation = turn["conversation"]
    return getattr(conversation.trip, end) or conversation.chosen.get(end)


async def _choose(turn: Turn, choosing: dict[str, ToChoose], answering: dict[str, str]) -> None:
    """One model call for every end still to choose; picks go to `chosen`, questions to
    `place_question`. A failed call or answer takes each end's first result."""
    conversation, settings = turn["conversation"], turn["settings"]
    ends: dict[str, ToChoose | str] = {}
    for end in ("origin", "destination"):
        if end in choosing:
            ends[end] = choosing[end]
        elif known := _known(turn, end):
            ends[end] = known.name
        elif end == "origin":  # no text: where the rider is
            ends[end] = say("my_location", conversation.lang)
    asked = [conversation.place_question[end] for end in answering]
    question = " ".join(q.question for q in asked) if asked else None
    message = turn.get("message") or ""
    context = model_input(
        message=message,
        ends=ends,
        rider=_gps(turn),
        question=question,
        answer=message if asked else None,
    )
    may_ask = not answering
    try:
        raw = await turn["model"].choose_places(context, may_ask=may_ask, trace=turn["trace"])
    except ModelUnavailable:
        raw = {}
    picks = checked(
        raw,
        {end: c.results for end, c in choosing.items()},
        may_ask=may_ask,
        max_chars=settings.place_question_max_chars,
    )
    for end, pick in picks.items():
        if pick.question:
            text = choosing[end]
            conversation.place_question[end] = PlaceQuestion(text.text, pick.question, text.results)
        else:
            conversation.place_question.pop(end, None)
            conversation.chosen[end] = _place(choosing[end].results[pick.choice])


def _place(result: Result) -> Place:
    return Place(result.name, result.lat, result.lon, result.stop_code)


async def confirm(turn: Turn) -> Turn:
    conversation = turn["conversation"]
    trip = conversation.trip
    answering = turn.get("answering", {})
    choosing: dict[str, ToChoose] = {}
    for end in ("origin", "destination"):
        text = getattr(trip, f"{end}_text")
        if _known(turn, end) or not text:
            continue
        if end in answering:  # the results we asked about, then what the answer finds
            saved = conversation.place_question[end].results
            results = merged(saved, await _search(turn, answering[end]))
        elif end in conversation.place_question:  # asked, not answered: the same results
            results = conversation.place_question[end].results
        else:
            results = await _search(turn, text)
        if not results:
            setattr(trip, f"{end}_text", None)
            conversation.asked = end
            _tell(conversation, "not_found", place=text)
            return {}
        if len(results) == 1:
            conversation.chosen[end] = _place(results[0])
        else:
            choosing[end] = ToChoose(text, results)
    if choosing:
        await _choose(turn, choosing, answering)
    if conversation.place_question:
        asked = [end for end in ("origin", "destination") if end in conversation.place_question]
        conversation.asked = asked[0]
        questions = [conversation.place_question[end].question for end in asked]
        _emit("text", {"text": " ".join(questions)})
        return {}
    ends: dict[str, list[dict]] = {}
    for end in ("origin", "destination"):
        if known := _known(turn, end):
            ends[end] = [known.shown()]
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


def _lines(journey: dict, lang: str) -> str:
    return lines_text([g["line"]["short_name"] for g in journey["legs"]], lang)


def _summarise(conversation: Conversation, result: dict) -> None:
    """One sentence about transit's answer, with its values only."""
    options, next_departure, lang = result["options"], result["next_departure"], conversation.lang
    if options:
        first = options[0]
        _tell(
            conversation,
            "options_one" if len(options) == 1 else "options_many",
            count=len(options),
            lines=_lines(first, lang),
            time=_clock(first["leave_at"]),
        )
    elif result["empty_reason"] == "no_service" and next_departure:
        leave = next_departure["leave_at"]
        _tell(
            conversation,
            "no_service",
            lines=_lines(next_departure, lang),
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


def _point(place: Place) -> dict:
    point: dict[str, Any] = {"lat": place.lat, "lon": place.lon}
    if place.stop_code is not None:
        point["stop_code"] = place.stop_code
    return point


async def plan(turn: Turn) -> Turn:
    conversation = turn["conversation"]
    trip = conversation.trip
    now = trip.time == "now"
    time_type = "depart_at" if now else trip.time_type
    try:
        result = await turn["transit"].plan_journey(
            {
                "origin": _point(trip.origin),
                "destination": _point(trip.destination),
                "time": None if now else trip.time,
                "time_type": time_type,
                "sort": trip.sort,
                "walk_radius_m": trip.walk_radius_m,
            }
        )
    except TransitRefused as refused:
        _ask_again(turn, refused)
        return {}
    walk_min = result["walk_direct"]["walk_min"]
    if result["walk_suggested"] and not trip.prefers_bus and not trip.walk_offered:
        trip.walk_offered = True
        conversation.shown = []
        _tell(conversation, "walk_only", minutes=walk_min)
        _emit("walk_suggestion", {"walk_min": walk_min})
        return {}
    if replan := turn.get("replan"):
        _tell(conversation, "replan_ok" if replan == "here" else "replan_same_origin")
    if turn.get("by_bus"):
        _tell(conversation, "by_bus_ok")
    cards = result["options"] or ([nxt] if (nxt := result["next_departure"]) else [])
    trip.latest_leave = max((o["leave_at"] for o in result["options"]), default=None)
    conversation.shown = [ShownJourney.from_option(o) for o in cards]
    line = walk_min if walk_min <= turn["settings"].walk_line_max_minutes else None
    _emit(
        "options",
        {
            **result,
            "options": cards,
            "sort": trip.sort,
            "time": trip.time,
            "time_type": time_type,
            "walk_line": line,
        },
    )
    _summarise(conversation, result)
    if not result["options"] and trip.prefers_bus:  # no bus now (a later one may be shown)
        _tell(conversation, "walk_too", minutes=walk_min)
    return {}


# --- questions about a shown bus ------------------------------------------------------


def _pick(
    shown: list[ShownJourney], line: str | None, selected: str | None
) -> tuple[ShownJourney, int] | None:
    """The option and the bus asked about: a named line on the open card, else on the
    first card that has it; no line: the open card's first bus (an unknown id: the first
    card's). None if a named line wasn't shown: never explain a different bus."""
    ordered = sorted(shown, key=lambda j: j.id != selected)  # the open card first
    if line:
        wanted = line.strip().casefold()
        for journey in ordered:
            for i, leg in enumerate(journey.legs):
                if leg.line.casefold() == wanted:
                    return journey, i
        return None
    return (ordered[0], 0) if ordered else None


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


def _reason_sentence(trust: str, reason: dict, lang: str) -> str:
    kind = reason["kind"]
    stop, line, slack, delay = (
        reason.get("stop"),
        reason.get("line"),
        reason.get("slack_min"),
        reason.get("delay_min"),
    )
    if kind == "change_risk":
        if slack is not None and slack < 0:  # a late bus already broke it: no "-3 min"
            return say("reason_change_broken", lang, stop=stop, line=line)
        if delay is None:
            return say("reason_change_tight_default", lang, stop=stop, slack=slack)
        key = "reason_change_miss" if trust == "red" else "reason_change_tight"
        return say(key, lang, stop=stop, line=line, delay=delay, slack=slack)
    if kind == "line_reliability":
        return say("reason_line", lang, line=line, stop=stop, pct=reason.get("on_time_pct"))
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


def _stated(facts: dict, lang: str) -> str:
    """The verdict and the fact that decided it, in fixed sentences."""
    trust = facts["trust"]
    parts = [say("explain_route", lang, lines=facts["lines"], verdict=say(f"trust_{trust}", lang))]
    if facts["reason"]:
        parts.append(_reason_sentence(trust, facts["reason"], lang))
    return " ".join(parts)


async def explain(turn: Turn) -> Turn:
    conversation = turn["conversation"]
    lang = conversation.lang
    if not conversation.shown:
        _tell(conversation, "plan_first")
        return {}
    picked = _pick(conversation.shown, turn["line"], turn["selected"])
    if picked is None:
        _tell(conversation, "line_not_shown", line=turn["line"][:10])
        return {}
    journey, index = picked
    leg = journey.legs[index]
    transit = turn["transit"]
    try:
        try:
            check = await transit.check_journey(journey.leg_refs())
        except TransitUnavailable:
            check = None  # say what the plan said, and that it is the plan's
        if check and check["legs"][index]["passed"] != "no":
            # Gone (or by its delay, maybe): the fixed sentences, with the next bus.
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
            reliability = await transit.stop_reliability(
                leg.line_ref, leg.board_code, leg.board_time
            )
            turn["trace"].note(explanation="fixed")
            _emit("text", {"text": _no_bus(facts_for(option, arrivals, reliability, lang), lang)})
            return {}
        reliability = await transit.stop_reliability(leg.line_ref, leg.board_code, leg.board_time)
    except TransitRefused:  # e.g. the timetable was reloaded since
        _tell(conversation, "plan_first")
        return {}
    facts = facts_for_journey(journey, index, check, reliability, lang)
    text = await _written(turn, facts) or _stated(facts, lang)
    if check is None:
        text = f"{say('as_planned', lang)} {text}"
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
