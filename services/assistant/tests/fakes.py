"""Stand-ins for the model and transit: no test calls either."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from assistant.graph import ConfirmPlaces, TurnInput, build_graph, checkpointer, run_turn, services
from assistant.model import Answer
from assistant.state import ChatData, ConversationStore
from assistant.tracing import Trace
from assistant.transit_tools import TransitRefused

NOW = datetime(2026, 12, 8, 14, 0, tzinfo=ZoneInfo("Asia/Jerusalem"))
HERE = (32.0741, 34.7922)


def calls(name: str, **given) -> Answer:
    """The model calls a tool."""
    use = {"type": "tool_use", "id": f"t-{name}", "name": name, "input": given}
    thinking = {"type": "thinking", "thinking": "", "signature": "x"}
    return Answer([thinking, use], "", {k: use[k] for k in ("id", "name", "input")})


def says(text: str) -> Answer:
    return Answer([{"type": "text", "text": text}], text, None)


def find(text: str) -> Answer:
    return calls("find_places", text=text)


def plan(origin=None, destination=None, time=None, time_type=None, changes=()) -> Answer:
    return calls(
        "plan_trip",
        origin=origin,
        destination=destination,
        time=time,
        time_type=time_type,
        changes=list(changes),
    )


def check(option=None, line=None) -> Answer:
    return calls("check_route", option=option, line=line)


class FakeModel:
    """Plays a script: each step is an Answer or an exception."""

    def __init__(self, *script) -> None:
        self.script = list(script)
        self.calls: list[dict] = []

    async def reply(self, messages, *, tools, use_tools, trace=None):
        self.calls.append({"messages": list(messages), "use_tools": use_tools})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def stop(name_he: str, name_en: str | None = None, lat=32.07, lon=34.79) -> dict:
    return {"kind": "stop", "name_he": name_he, "name_en": name_en, "lat": lat, "lon": lon}


def place(name: str, lat=32.08, lon=34.78) -> dict:
    return {"kind": "place", "name": name, "lat": lat, "lon": lon}


class FakeTransit:
    def __init__(self, places=None, plan=None) -> None:
        self.places = places if places is not None else {}
        self.plan = plan
        self.arrivals = self.reliability = None
        self.check = None
        self.refuse_near = False
        self.calls: list[tuple] = []

    async def find_place(self, text, *, lang, near):
        self.calls.append(("find_place", text, lang, near))
        if near and self.refuse_near:
            raise TransitRefused("VALIDATION")
        items = self.places.get(text, [])
        if isinstance(items, Exception):
            raise items
        return {"items": items, "places_unavailable": False}

    async def plan_journey(self, args):
        self.calls.append(("plan_journey", args))
        if isinstance(self.plan, Exception):
            raise self.plan
        return self.plan

    async def check_journey(self, legs, *, open=False):
        self.calls.append(("check_journey", legs, open))
        if isinstance(self.check, Exception):
            raise self.check
        return self.check

    async def next_buses(self, stop_code, line_ref):
        self.calls.append(("next_buses", stop_code, line_ref))
        if isinstance(self.arrivals, Exception):
            raise self.arrivals
        return self.arrivals

    async def stop_reliability(self, line_ref, stop_code, at):
        self.calls.append(("stop_reliability", line_ref, stop_code, at))
        return self.reliability

    def named(self, name: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == name]


class Chat:
    """One conversation with fakes, on the real graph and checkpointer:
    `await chat.say(...)` returns the turn's events."""

    def __init__(self, settings, transit, *script, location=HERE) -> None:
        self.settings, self.transit = settings, transit
        self.model = FakeModel(*script)
        self.location = location
        self.trace = Trace()
        self.saver = checkpointer()
        self.graph = build_graph(self.saver)
        self.store = ConversationStore(ttl_s=3600, cap=5, on_drop=self.saver.delete_thread)
        self.entry = self.store.create()

    @property
    def data(self) -> ChatData:
        """What the conversation knows after its last good turn."""
        return self.entry.last_wait["chat"]

    @property
    def ended(self) -> bool:
        return self.store.get(self.entry.id) is None

    async def waiting(self) -> list[str]:
        """The open gate, as LangGraph sees it."""
        config = {"configurable": {"thread_id": self.entry.id}}
        return [i.value for i in (await self.graph.aget_state(config)).interrupts]

    def script(self, *steps) -> None:
        self.model.script += steps

    async def say(self, message="hello", *steps, action=None, selected=None):
        self.script(*steps)
        given = TurnInput(
            message=None if action else message,
            action=action,
            location=self.location,
            selected=selected,
            now=NOW,
        )
        self.trace = Trace()
        turn = services(self.model, self.transit, self.settings, self.trace)
        run = run_turn(self.graph, self.entry, given, turn, on_end=self.store.drop)
        return [event async for event in run]

    async def tap(self, action, *steps):
        return await self.say("", *steps, action=action)

    async def confirm(self, **moved):
        """Taps Confirm on the open map card, with the places as shown or `moved`."""
        card = self.data.card
        ends = {"origin": card.trip.origin.shown(), "destination": card.trip.destination.shown()}
        return await self.tap(
            ConfirmPlaces(type="confirm_places", confirmation=card.id, **{**ends, **moved})
        )


def texts(events) -> list[str]:
    return [data["text"] for name, data in events if name == "text"]


def names(events) -> list[str]:
    return [name for name, _ in events]


def told(chat: Chat) -> dict:
    """The last thing the model was given: a tool's result, or the rider's turn."""
    content = chat.model.calls[-1]["messages"][-1]["content"]
    return json.loads(content if isinstance(content, str) else content[0]["content"])
