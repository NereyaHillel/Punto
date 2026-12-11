"""The chat (spec §4, chat-graph design, docs/chat-graph.md) as one LangGraph run per
conversation, from the first message until the rider arrives or starts afresh.

It pauses (`interrupt()`) at four waits and resumes there with the rider's next message or
button. Two of the waits are approval gates: the places (`wait_places`) and the trip
(`wait_choice`). Code picks every path; the model only reads messages, picks a place and
writes explanations.

Events are emitted as (name, data); every fixed sentence comes from words.py."""

import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from assistant import check
from assistant.facts import facts_for, facts_for_journey
from assistant.places import Result, ToChoose, checked, merged, model_input, results_of
from assistant.settings import Settings
from assistant.state import (
    ChatData,
    Conversation,
    Place,
    PlaceQuestion,
    ShownJourney,
    ShownOption,
)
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


class StartTrip(BaseModel):
    """ "התחלה" on an option card: gate 2, approved only after a live check."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["start_trip"]
    option_id: str = Field(max_length=300, description="The option's `id`")


class End(BaseModel):
    """The conversation ends: the rider arrived, or asked for a fresh start."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["end"]
    reason: Literal["arrived", "fresh_start"]


type Action = ConfirmPlaces | SetSort | ByBus | Replan | StartTrip | End
_ACTION = TypeAdapter(
    Annotated[
        ConfirmPlaces | SetSort | ByBus | Replan | StartTrip | End, Field(discriminator="type")
    ]
)


class Turn(TypedDict, total=False):
    conversation: ChatData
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
    choosing: dict[str, ToChoose]  # find_places -> choose_places: the ends to choose
    asked_again: bool  # transit refused the plan: we asked for the part it refused
    option: str  # the option the rider tapped "התחלה" on
    gone: bool  # gate 2's check found it no longer catchable


# Turn keys that pass from one node to the next within a turn (reset at every wait).
_FLAGS = (
    "explaining",
    "line",
    "done",
    "by_bus",
    "replan",
    "answering",
    "choosing",
    "asked_again",
    "option",
    "gone",
)


# Our own types the checkpointer may save and read back (everything else is refused).
SAVED_TYPES = [
    ("assistant.state", name)
    for name in (
        "ChatData",
        "Trip",
        "Place",
        "PlaceQuestion",
        "ShownJourney",
        "ShownLeg",
        "ShownOption",
    )
] + [("assistant.places", "Result"), ("assistant.places", "ToChoose")]


def checkpointer() -> InMemorySaver:
    """Where every conversation's graph state lives (memory only, spec §6)."""
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=SAVED_TYPES))


def _emit(name: str, data: dict[str, Any]) -> None:
    get_stream_writer()((name, data))


def _tell(conversation: ChatData, key: str, **values) -> None:
    _emit("text", {"text": say(key, conversation.lang, **values)})


# --- understand / buttons -------------------------------------------------------------


def _merge(conversation: ChatData, said: Understanding, settings: Settings) -> None:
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


def _answers(conversation: ChatData, said: Understanding, message: str) -> dict[str, str]:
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


# --- what next ------------------------------------------------------------------------


def _gps(turn: Turn) -> tuple[float, float] | None:
    """Where the rider is, unless transit already said it can't plan from there."""
    location = turn["location"]
    return None if location == turn["conversation"].refused_gps else location


def next_step(turn: Turn) -> str:
    """What the trip needs next after a message: "ask", "confirm" or "plan"."""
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


async def find_places(turn: Turn) -> Turn:
    """Search each end the rider named and hasn't confirmed; one result is taken as it
    is, two or more go to the model (`choose_places`). Nothing found: ask again."""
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
            return {"done": True}
        if len(results) == 1:
            conversation.chosen[end] = _place(results[0])
        else:
            choosing[end] = ToChoose(text, results)
    return {"choosing": choosing}


async def choose_places(turn: Turn) -> Turn:
    """The model picks each end (or asks once); then the map card, gate 1."""
    conversation = turn["conversation"]
    if choosing := turn.get("choosing"):
        await _choose(turn, choosing, turn.get("answering", {}))
    if conversation.place_question:
        asked = [end for end in ("origin", "destination") if end in conversation.place_question]
        conversation.asked = asked[0]
        questions = [conversation.place_question[end].question for end in asked]
        _emit("text", {"text": " ".join(questions)})
        return {"done": True}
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


def _summarise(conversation: ChatData, result: dict) -> None:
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
        return {"asked_again": True}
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
# One run per conversation. Each wait calls interrupt() before anything else; the rider's
# next message or button resumes it there. Every other node does one step and says where
# to go next (Command(goto=...)): code picks every path.

Wait = Literal["rider", "places", "choice", "riding"]
_WAIT_NODE: dict[str, str] = {
    "rider": "wait_rider",
    "places": "wait_places",
    "choice": "wait_choice",
    "riding": "wait_riding",
}


@dataclass(frozen=True)
class Services:
    """What the nodes call, for one turn (LangGraph's runtime context, never state)."""

    model: Model
    transit: Transit  # already traced
    settings: Settings
    trace: Trace


def services(model: Model, transit: Transit, settings: Settings, trace: Trace) -> Services:
    """A turn's services, with every transit call traced."""
    return Services(model, TracedTransit(transit, trace), settings, trace)


@dataclass(frozen=True)
class TurnInput:
    message: str | None
    action: Action | None
    location: tuple[float, float] | None
    selected: str | None  # id of the option card the rider has open
    now: datetime

    def resume_value(self) -> dict:
        """As the graph receives it: plain data, so it can be saved with the thread."""
        return {
            "message": self.message,
            "action": self.action.model_dump() if self.action else None,
            "location": list(self.location) if self.location else None,
            "selected": self.selected,
            "now": self.now,
        }


class ChatState(TypedDict, total=False):
    chat: ChatData
    input: dict  # this turn's TurnInput.resume_value()
    waiting_at: Wait  # the wait the conversation is at (or comes back to)
    riding: str | None  # the started option's id
    flags: dict  # Turn keys passed between this turn's nodes (_FLAGS)


def _turn(state: ChatState, runtime: Runtime[Services]) -> Turn:
    """The node bodies' view of a turn: today's state, this turn's input and services."""
    given = state.get("input") or {}
    services = runtime.context
    where = given.get("location")
    action = given.get("action")
    return {
        **state.get("flags", {}),
        "conversation": state["chat"],
        "message": given.get("message"),
        "action": _ACTION.validate_python(action) if action else None,
        "location": tuple(where) if where else None,
        "selected": given.get("selected"),
        "now": given.get("now"),
        "model": services.model,
        "transit": services.transit,
        "settings": services.settings,
        "trace": services.trace,
    }


def _go(state: ChatState, turn: Turn, goto: str, **update) -> Command:
    flags = {key: turn[key] for key in _FLAGS if key in turn}
    return Command(goto=goto, update={"chat": state["chat"], "flags": flags, **update})


def _pause(state: ChatState, turn: Turn, wait: Wait, **update) -> Command:
    """Go to a wait, remembering it as where the conversation stands."""
    return _go(state, turn, _WAIT_NODE[wait], waiting_at=wait, **update)


def _back(state: ChatState, turn: Turn) -> Command:
    """Back to the wait the turn came from (after an answer or an off-topic message)."""
    return _pause(state, turn, state.get("waiting_at", "rider"))


# --- the waits: interrupt() first, nothing before it ----------------------------------


def _wait(name: Wait, take: Callable[[ChatState, Turn, Action], Command | None]):
    async def wait(state: ChatState, runtime: Runtime[Services]) -> Command:
        given = interrupt(name)
        state = {**state, "input": given, "flags": {}}
        turn = _turn(state, runtime)
        action = turn["action"]
        if action is None:
            return _go(state, turn, "understand", input=given)
        conversation = turn["conversation"]
        if isinstance(action, End) and (action.reason == "fresh_start" or name == "riding"):
            return Command(goto=END, update={"input": given})
        if (taken := take(state, turn, action)) is not None:
            conversation.asked = None
            return taken.__class__(goto=taken.goto, update={"input": given, **taken.update})
        return _pause(state, turn, name, input=given)  # not for this wait: nothing changes

    wait.__name__ = _WAIT_NODE[name]
    return wait


def _takes_nothing(state: ChatState, turn: Turn, action: Action) -> Command | None:
    return None


def _take_places(state: ChatState, turn: Turn, action: Action) -> Command | None:
    """Gate 1: only this map card's Confirm, with the places as the rider left them."""
    conversation = turn["conversation"]
    if not isinstance(action, ConfirmPlaces) or action.confirmation != conversation.confirmation:
        return None
    trip = conversation.trip
    trip.origin = Place(**action.origin.model_dump())
    trip.destination = Place(**action.destination.model_dump())
    trip.destination_text = trip.destination_text or action.destination.name
    conversation.chosen.clear()
    return _go(state, turn, "plan")


def _start(state: ChatState, turn: Turn, action: StartTrip) -> Command | None:
    """ "התחלה" on a shown option: gate 2's live check, then riding."""
    if not any(j.id == action.option_id for j in turn["conversation"].shown):
        _tell(turn["conversation"], "start_old")
        return None
    return _go(state, {**turn, "option": action.option_id}, "check_start")


def _take_choice(state: ChatState, turn: Turn, action: Action) -> Command | None:
    """Gate 2's waiting point: a sort, the bus anyway, or "התחלה" on a shown option."""
    trip = turn["conversation"].trip
    if isinstance(action, StartTrip):
        return _start(state, turn, action)
    if isinstance(action, SetSort):
        trip.sort = action.sort
        return _go(state, turn, "plan")
    if isinstance(action, ByBus):
        trip.prefers_bus = True
        return _go(state, {**turn, "by_bus": True}, "plan")
    return None


def _take_riding(state: ChatState, turn: Turn, action: Action) -> Command | None:
    """While riding: plan again from where the rider is now, or "התחלה" again (after
    going back to the chat, which tells us nothing): checked live once more."""
    if isinstance(action, StartTrip):
        return _start(state, turn, action)
    if not isinstance(action, Replan):
        return None
    conversation = turn["conversation"]
    trip = conversation.trip
    replan = "same_origin"
    if gps := _gps(turn):  # else the confirmed origin stays
        name = say("my_location", conversation.lang)
        trip.origin, trip.origin_text, replan = Place(name, *gps), None, "here"
    trip.time, trip.time_type, trip.latest_leave = "now", "depart_at", None
    trip.walk_offered = True  # they are on the way: no walking suggestion
    return _go(state, {**turn, "replan": replan}, "plan")


wait_rider = _wait("rider", _takes_nothing)
wait_places = _wait("places", _take_places)
wait_choice = _wait("choice", _take_choice)
wait_riding = _wait("riding", _take_riding)


# --- the work -------------------------------------------------------------------------


def _then(turn: Turn) -> str:
    """After a message is understood: the one next thing the trip needs."""
    return {"ask": "ask", "confirm": "find_places", "plan": "plan"}[next_step(turn)]


async def understand_node(state: ChatState, runtime: Runtime[Services]) -> Command:
    turn = _turn(state, runtime)
    turn.update(await understand(turn))
    if turn.get("done"):  # off-topic: back where it was
        return _back(state, turn)
    if turn.get("explaining"):
        return _go(state, turn, "explain")
    return _go(state, turn, _then(turn))


async def ask_node(state: ChatState, runtime: Runtime[Services]) -> Command:
    turn = _turn(state, runtime)
    await ask(turn)
    return _pause(state, turn, "rider")


async def find_places_node(state: ChatState, runtime: Runtime[Services]) -> Command:
    turn = _turn(state, runtime)
    turn.update(await find_places(turn))
    if turn.get("done"):  # nothing found: asked again
        return _pause(state, turn, "rider", riding=None)
    return _go(state, turn, "choose_places", riding=None)


async def choose_places_node(state: ChatState, runtime: Runtime[Services]) -> Command:
    turn = _turn(state, runtime)
    turn.update(await choose_places(turn))
    if turn.get("done"):  # a question about a place
        return _pause(state, turn, "rider")
    return _pause(state, turn, "places")


async def plan_node(state: ChatState, runtime: Runtime[Services]) -> Command:
    turn = _turn(state, runtime)
    turn.update(await plan(turn))
    if turn.get("asked_again"):
        return _pause(state, turn, "rider", riding=None)
    return _pause(state, turn, "choice", riding=None)


async def explain_node(state: ChatState, runtime: Runtime[Services]) -> Command:
    turn = _turn(state, runtime)
    await explain(turn)
    return _back(state, turn)


async def check_start(turn: Turn) -> Turn:
    """Gate 2's check: is the chosen trip still catchable, live? Transit down: start on
    the plan, and say so. Gone (or no longer in the timetable): say so."""
    conversation = turn["conversation"]
    journey = next(j for j in conversation.shown if j.id == turn["option"])
    try:
        check = await turn["transit"].check_journey(journey.leg_refs())
    except TransitUnavailable:
        _tell(conversation, "start_as_planned")
        return {}
    except TransitRefused:
        check = {"catchable": False}
    if not check.get("catchable"):
        _tell(conversation, "start_gone")
        return {"gone": True}
    return {}


async def check_start_node(state: ChatState, runtime: Runtime[Services]) -> Command:
    turn = _turn(state, runtime)
    turn.update(await check_start(turn))
    return _go(state, turn, "plan" if turn.get("gone") else "start")


async def start_node(state: ChatState, runtime: Runtime[Services]) -> Command:
    turn = _turn(state, runtime)
    _emit("trip_started", {"option_id": turn["option"]})
    return _pause(state, turn, "riding", riding=turn["option"])


def _resume_at(state: ChatState) -> str:
    """A run always starts at a wait: a new conversation at wait_rider, a restarted one
    (after a failed turn) at the wait it had reached."""
    return _WAIT_NODE[state.get("waiting_at", "rider")]


def build_graph(saver) -> Any:
    graph = StateGraph(ChatState, context_schema=Services)
    nodes = {
        "wait_rider": wait_rider,
        "wait_places": wait_places,
        "wait_choice": wait_choice,
        "wait_riding": wait_riding,
        "understand": understand_node,
        "ask": ask_node,
        "find_places": find_places_node,
        "choose_places": choose_places_node,
        "plan": plan_node,
        "explain": explain_node,
        "check_start": check_start_node,
        "start": start_node,
    }
    for name, node in nodes.items():
        graph.add_node(name, node)
    graph.add_conditional_edges(START, _resume_at, list(_WAIT_NODE.values()))
    return graph.compile(checkpointer=saver)


def _config(conversation: Conversation) -> dict:
    return {"configurable": {"thread_id": conversation.id}}


async def run_turn(
    graph,
    conversation: Conversation,
    given: TurnInput,
    services: Services,
    *,
    on_end: Callable[[str], None],
) -> AsyncIterator[tuple[str, dict]]:
    """One rider turn: resume the conversation's run at its wait; yields (event, data).

    A new conversation, or one whose last turn failed, first runs from START to its wait
    (emitting nothing), from the state it had there."""
    config = _config(conversation)
    if conversation.last_wait is None or conversation.broken:
        graph.checkpointer.delete_thread(conversation.id)
        start = conversation.last_wait or {"chat": ChatData(), "waiting_at": "rider"}
        async for _ in graph.astream(start, config, stream_mode="custom", context=services):
            pass  # pragma: no cover - a wait emits nothing before its interrupt
        conversation.broken = False
    conversation.broken = True  # until the turn reaches a wait
    async for event in graph.astream(
        Command(resume=given.resume_value()), config, stream_mode="custom", context=services
    ):
        yield event
    snapshot = await graph.aget_state(config)
    if snapshot.next:  # paused at a wait
        conversation.last_wait, conversation.broken = dict(snapshot.values), False
    else:  # the run reached END: the conversation is over
        on_end(conversation.id)


async def language(graph, conversation: Conversation) -> str:
    """The conversation's language as far as its run got, even mid-turn (a failed turn
    may have learned it before failing)."""
    values = (await graph.aget_state(_config(conversation))).values
    chat = values.get("chat") or (conversation.last_wait or {}).get("chat")
    return chat.lang if chat else "he"
