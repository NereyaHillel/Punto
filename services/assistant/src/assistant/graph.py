"""The chat (spec §4, docs/chat-graph.md) as a LangGraph agent loop with two gates.

`agent` (the model) and `tools` (code) loop until the model replies or a tool shows a card.
`approve_places` and `approve_route` are the two human approvals: each pauses the run with
`interrupt()`, and stays open while the rider types questions, which go to the agent. Taps
are handled by code, without the model.

Events are emitted as (name, data)."""

import json
from collections.abc import AsyncIterator, Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Annotated, Any, Literal, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from assistant import routes, tools
from assistant.check import fill, language_of
from assistant.model import Answer, Model
from assistant.settings import Settings
from assistant.state import ChatData, Conversation, Place, Trip
from assistant.tracing import Trace, TracedTransit
from assistant.transit_tools import Transit, TransitRefused
from assistant.turn import Services, Turn, emit, user_message

# --- the rider's taps -------------------------------------------------------------------


class _Action(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlaceIn(_Action):
    name: str = Field(max_length=300)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    stop_code: int | None = Field(None, ge=0, description="A stop the rider tapped: only it")


class ConfirmPlaces(_Action):
    """The map's Confirm button, with the points as the rider left them."""

    type: Literal["confirm_places"]
    confirmation: str = Field(max_length=64, description="from the confirm_places event")
    origin: PlaceIn
    destination: PlaceIn


class SetSort(_Action):
    type: Literal["set_sort"]
    sort: Literal["fastest", "least_walking"]


class ByBus(_Action):
    """The "by bus anyway" button under a suggestion to walk."""

    type: Literal["by_bus"]


class Replan(_Action):
    """The trip screen's "plan again from here" (a missed bus or a broken change)."""

    type: Literal["replan"]


class ContinueTrip(_Action):
    """The trip screen's "continue to ..." on arrival: on to the remembered destination."""

    type: Literal["continue_trip"]


class StartTrip(_Action):
    """ "התחלה" on a route card: gate 2, approved only after a live check."""

    type: Literal["start_trip"]
    option_id: str = Field(max_length=300, description="The option's `id`")


class End(_Action):
    """The rider arrived, or asked for a fresh start."""

    type: Literal["end"]
    reason: Literal["arrived", "fresh_start"]


type Action = Annotated[
    ConfirmPlaces | SetSort | ByBus | Replan | ContinueTrip | StartTrip | End,
    Field(discriminator="type"),
]
_ACTION = TypeAdapter(Action)


# --- the state ----------------------------------------------------------------------------


class ChatState(TypedDict, total=False):
    chat: ChatData
    input: dict  # this turn's TurnInput.value()
    steps: int  # tool calls made for this message


# Our own types the checkpointer may save and read back (everything else is refused).
SAVED_TYPES = [
    ("assistant.state", name)
    for name in ("ChatData", "Trip", "Card", "Place", "ShownJourney", "ShownLeg")
]


def checkpointer() -> InMemorySaver:
    """Where every conversation's graph state lives (memory only, spec §6)."""
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=SAVED_TYPES))


def services(model: Model, transit: Transit, settings: Settings, trace: Trace) -> Services:
    """A turn's services, with every transit call traced."""
    return Services(model, TracedTransit(transit, trace), settings, trace)


@dataclass(frozen=True)
class TurnInput:
    message: str | None
    action: Any  # one of the actions above, or None
    location: tuple[float, float] | None
    selected: str | None  # id of the option card the rider has open
    now: datetime

    def value(self) -> dict:
        """As the graph receives it: plain data, so it can be saved with the thread."""
        return {
            "message": self.message,
            "action": self.action.model_dump() if self.action else None,
            "location": list(self.location) if self.location else None,
            "selected": self.selected,
            "now": self.now,
        }


def _turn(state: ChatState, runtime: Runtime[Services]) -> Turn:
    given = state["input"]
    where = given["location"]
    return Turn(
        chat=state["chat"],
        services=runtime.context,
        location=tuple(where) if where else None,
        selected=given["selected"],
        now=given["now"],
    )


_GATE = {"places": "approve_places", "route": "approve_route"}


def _rest(chat: ChatData) -> str:
    """Where a turn ends: at the gate whose card is open, else at the end of the run."""
    return _GATE.get(chat.gate, END)


# --- agent: the model ---------------------------------------------------------------------


def _is_turn_start(message: dict) -> bool:
    return message["role"] == "user" and isinstance(message["content"], str)


def _without_old_turns(messages: list[dict], most: int) -> list[dict]:
    """The history for a new turn. The model's thinking is valid only with the exact history
    it was written in, so it is kept within a turn and dropped here, before anything older
    is cut. The cut never separates a tool call from its result."""
    kept = [
        {**m, "content": [b for b in m["content"] if "thinking" not in b["type"]]}
        if m["role"] == "assistant"
        else m
        for m in messages
    ]
    start = max(0, len(kept) - most)
    while start < len(kept) and not _is_turn_start(kept[start]):
        start += 1
    return kept[start:]


def _screen(turn: Turn) -> str | None:
    chat = turn.chat
    if chat.riding:
        return "the trip they are on"
    if chat.gate == "places":
        card = chat.card.trip
        return f"map card, to confirm: from {card.origin.name} to {card.destination.name}"
    if chat.gate is None:
        return None
    opened = next((n for n, j in enumerate(chat.shown, 1) if j.id == turn.selected), None)
    return "route cards" + (f", option {opened} open" if opened else "")


def _hear(turn: Turn, message: str) -> None:
    """Takes in what the rider wrote."""
    chat = turn.chat
    chat.lang = language_of(message, chat.lang)
    # Sentences about a moment ago are not reused; the route cards' stay while they show.
    chat.sentences = {k: v for k, v in chat.sentences.items() if k.startswith("r")}
    chat.sentences["off_topic"] = turn.say("off_topic")
    chat.messages = _without_old_turns(chat.messages, turn.settings.history_max_messages)
    chat.messages.append(
        user_message(
            {
                "now": f"{turn.now:%Y-%m-%dT%H:%M} {turn.now:%A}",
                "reply_language": chat.lang,
                "location_known": turn.location is not None,
                "screen": _screen(turn),
                "next_destination": chat.next and chat.next.name,
                "message": message,
            }
        )
    )


def _names(chat: ChatData) -> list[str]:
    """Place names a reply may contain, whatever its language."""
    trip = chat.card.trip if chat.card else chat.trip
    known = [*chat.found.values(), trip.origin, trip.destination, chat.next]
    full = {p.name for p in known if p}
    return list(full | {part.strip() for name in full for part in name.split(",")} - {""})


async def _speak(turn: Turn, answer: Answer) -> None:
    """Shows the model's reply once it passes the check: one retry, then only the ready
    sentences it had, or a fixed one."""
    chat, trace = turn.chat, turn.services.trace
    asked = len(chat.messages)
    for attempt in ("passed", "retried"):
        text, wrong = fill(
            answer.text,
            chat.sentences,
            lang=chat.lang,
            max_chars=turn.settings.reply_max_chars,
            names=_names(chat),
        )
        if wrong is None:
            trace.note(reply=attempt)
            break
        if attempt == "passed":
            chat.messages += [
                {"role": "assistant", "content": answer.content},
                user_message({"event": f"Your reply was not shown: {wrong}. Write it again."}),
            ]
            answer = await _ask(turn, use_tools=False)
    else:
        trace.note(reply="fallback")
        ready = [text for marker, text in chat.sentences.items() if marker.startswith("s")]
        text = " ".join(ready[:2]) or turn.say("no_answer")  # the verdict and its reason
    emit("text", {"text": text})
    # What the rider saw is what the model remembers, not its rejected drafts.
    chat.messages[asked:] = [{"role": "assistant", "content": [{"type": "text", "text": text}]}]


async def _ask(turn: Turn, *, use_tools: bool) -> Answer:
    return await turn.services.model.reply(
        turn.chat.messages,
        tools=tools.definitions(),
        use_tools=use_tools,
        trace=turn.services.trace,
    )


async def agent(
    state: ChatState, runtime: Runtime[Services]
) -> Command[Literal["tools", "approve_places", "approve_route", "__end__"]]:
    """The model: calls a tool, or replies and the turn ends."""
    turn, given, steps = _turn(state, runtime), state["input"], state.get("steps", 0)
    if given["message"] is not None:  # a new message, not a tool's result
        _hear(turn, given["message"])
        given, steps = {**given, "message": None}, 0
    answer = await _ask(turn, use_tools=steps < turn.settings.agent_max_steps)
    update = {"chat": turn.chat, "input": given, "steps": steps + 1}
    if answer.tool:
        turn.chat.messages.append({"role": "assistant", "content": answer.content})
        return Command(goto="tools", update=update)
    await _speak(turn, answer)
    return Command(goto=_rest(turn.chat), update=update)


async def run_tool(
    state: ChatState, runtime: Runtime[Services]
) -> Command[Literal["agent", "approve_places", "approve_route"]]:
    """Runs the tool the model asked for. A card for the rider ends the turn at its gate."""
    turn = _turn(state, runtime)
    call = next(b for b in turn.chat.messages[-1]["content"] if b["type"] == "tool_use")
    result, failed = await tools.call(turn, call["name"], call["input"])
    block = {
        "type": "tool_result",
        "tool_use_id": call["id"],
        "content": json.dumps(result.content, ensure_ascii=False),
        **({"is_error": True} if failed else {}),
    }
    turn.chat.messages.append({"role": "user", "content": [block]})
    return Command(goto=_rest(turn.chat) if result.card else "agent", update={"chat": turn.chat})


# --- the gates: interrupt() first, nothing before it (a resumed node runs from its top) -----


def _answer(state: ChatState, gate: str) -> tuple[ChatState, Any]:
    """Waits for the rider: (the state with their input, what they tapped or None)."""
    given = interrupt(gate)
    action = given["action"]
    return {**state, "input": given}, _ACTION.validate_python(action) if action else None


def _cannot_plan(turn: Turn, refused: TransitRefused) -> Command:
    """transit refused the places or the time: the card is closed, and the rider writes."""
    turn.chat.gate = turn.chat.card = None
    turn.tell("cant_plan")
    turn.note("The routes could not be planned, and the rider was told", why=refused.detail)
    return Command(goto=END, update={"chat": turn.chat})


async def approve_places(
    state: ChatState, runtime: Runtime[Services]
) -> Command[Literal["agent", "approve_places", "approve_route", "__end__"]]:
    """Gate 1: no routes before the rider confirms this very map card, with the places as
    they left them. Typing goes to the agent, and the card stays open."""
    state, action = _answer(state, "places")
    turn = _turn(state, runtime)
    update = {"input": state["input"], "chat": turn.chat}
    if action is None:
        return Command(goto="agent", update=update)
    card = turn.chat.card
    if not isinstance(action, ConfirmPlaces) or action.confirmation != card.id:
        return Command(goto="approve_places", update=update)  # an old card's button

    def left(shown: Place, sent: PlaceIn) -> Place:
        place = Place(**sent.model_dump())
        return shown if shown.same(place) else place  # not moved: still the rider's own GPS

    trip = replace(
        card.trip,
        origin=left(card.trip.origin, action.origin),
        destination=left(card.trip.destination, action.destination),
    )
    going_on = card.trip.destination.same(turn.chat.next)
    try:
        shown = await routes.show_routes(turn, trip)
    except TransitRefused as refused:
        return _cannot_plan(turn, refused)
    if going_on and turn.chat.next:  # the pin was moved, but this is that trip
        routes.set_next(turn, None)
    turn.note("The rider confirmed the places", **shown)
    return Command(goto="approve_route", update=update)


async def approve_route(
    state: ChatState, runtime: Runtime[Services]
) -> Command[Literal["agent", "approve_places", "approve_route", "__end__"]]:
    """Gate 2: only the rider's tap starts a route, after a live check. The gate stays open
    while they ride, for a missed bus, another route or the next destination."""
    state, action = _answer(state, "route")
    turn = _turn(state, runtime)
    chat, trip = turn.chat, turn.chat.trip
    update = {"input": state["input"], "chat": chat}
    if action is None:
        return Command(goto="agent", update=update)
    again: tuple[Trip, str | None, str] | None = None
    match action:
        case StartTrip():
            try:
                await routes.start(turn, action.option_id)
            except TransitRefused as refused:
                return _cannot_plan(turn, refused)
        case SetSort():
            again = replace(trip, sort=action.sort), None, f"sorted by {action.sort}"
        case ByBus():
            again = replace(trip, prefers_bus=True), "by_bus_ok", "asked for buses, not walking"
        case Replan() if chat.riding:
            here = turn.here()  # unknown: the approved origin stays
            fresh = replace(trip, origin=here or trip.origin, time="now", time_type="depart_at")
            fresh.walk_offered = True  # they are on the way: no walking suggestion
            lead = "replan_ok" if here else "replan_same_origin"
            again = fresh, lead, "missed the bus: planned again from now"
        case ContinueTrip() if chat.next:
            routes.show_map(turn, Trip(turn.here() or trip.destination, chat.next))
            turn.note("The rider goes on to the next destination; the map card is shown")
            return Command(goto="approve_places", update=update)
    if again:
        planned, lead, what = again
        try:
            shown = await routes.show_routes(turn, planned, lead=lead)
        except TransitRefused as refused:
            return _cannot_plan(turn, refused)
        turn.note(f"By a tap, the rider {what}", **shown)
    return Command(goto="approve_route", update=update)


# --- the graph ----------------------------------------------------------------------------


def _entry(state: ChatState) -> str:
    """A run starts with a message; one restarted after a failure, at its open gate."""
    return _GATE.get(state["chat"].gate, "agent")


def build_graph(saver) -> Any:
    graph = StateGraph(ChatState, context_schema=Services)
    graph.add_node("agent", agent)
    graph.add_node("tools", run_tool)
    graph.add_node("approve_places", approve_places)
    graph.add_node("approve_route", approve_route)
    graph.add_conditional_edges(START, _entry, ["agent", *_GATE.values()])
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
    """One rider turn; yields (event, data). At an open gate it resumes the paused run,
    otherwise it starts one. After a failed turn the conversation goes on from how the last
    good one left it."""
    last = conversation.last_wait or {"chat": ChatData(), "input": {}}
    chat: ChatData = last["chat"]
    if isinstance(given.action, End):
        waiting = given.action.reason == "arrived" and (chat.next or not chat.riding)
        if not waiting:  # a stop on the way is not the end: the next destination is kept
            on_end(conversation.id)
        return
    if given.action and chat.gate is None:
        return  # an old button: no card is open
    config = _config(conversation)
    run = {"stream_mode": "custom", "context": services}
    if conversation.broken:
        graph.checkpointer.delete_thread(conversation.id)
        if chat.gate:  # back to the gate; it emits nothing before its interrupt
            async for _ in graph.astream(last, config, **run):
                pass  # pragma: no cover
    conversation.broken = True  # until the turn ends well
    value = given.value()
    # A copy: a turn that fails half-way must not leave its marks on the last good state.
    start = Command(resume=value) if chat.gate else {"chat": deepcopy(chat), "input": value}
    async for event in graph.astream(start, config, **run):
        yield event
    snapshot = await graph.aget_state(config)
    conversation.last_wait, conversation.broken = dict(snapshot.values), False


def language(conversation: Conversation, message: str | None) -> str:
    """The language to answer in, also when the turn failed before it was taken in."""
    last = conversation.last_wait
    return language_of(message or "", last["chat"].lang if last else "he")
