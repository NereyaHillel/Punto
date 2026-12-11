"""Stand-ins for the model and (from task 4) transit: no test calls either."""

from datetime import datetime
from zoneinfo import ZoneInfo

from assistant.graph import ConfirmPlaces, TurnInput, build_graph, checkpointer, run_turn, services
from assistant.state import ChatData, ConversationStore
from assistant.tracing import Trace
from assistant.transit_tools import TransitRefused
from assistant.understand import Understanding

NOW = datetime(2026, 12, 8, 14, 0, tzinfo=ZoneInfo("Asia/Jerusalem"))
HERE = (32.0741, 34.7922)
LATEST = "latest"


def said(**fields) -> Understanding:
    """An Understanding with only what the test cares about."""
    nothing = dict.fromkeys(Understanding.model_fields)
    return Understanding(**{**nothing, "intent": "plan_trip", "language": "en", **fields})


class FakeModel:
    def __init__(self, *answers, explanations=(), choices=()) -> None:
        self.answers = list(answers)
        self.choices = list(choices)
        self.choose_calls: list[dict] = []
        self.calls: list[dict] = []
        self.explanations = list(explanations)
        self.explain_calls: list[dict] = []

    async def explain(self, question, facts, *, lang, problem=None, trace=None):
        self.explain_calls.append(
            {"question": question, "facts": facts, "lang": lang, "problem": problem}
        )
        answer = self.explanations.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def choose_places(self, context, *, may_ask, trace=None):
        self.choose_calls.append({"context": context, "may_ask": may_ask})
        answer = self.choices.pop(0) if self.choices else {}  # {}: each end's first result
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def understand(self, message, *, now, asked, trip, trace=None):
        self.calls.append({"message": message, "now": now, "asked": asked, "trip": trip})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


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

    def __init__(self, settings, transit, *answers, location=HERE) -> None:
        self.settings, self.transit = settings, transit
        self.model = FakeModel(*answers)
        self.location = location
        self.saver = checkpointer()
        self.graph = build_graph(self.saver)
        self.store = ConversationStore(ttl_s=3600, cap=5, on_drop=self.saver.delete_thread)
        self.entry = self.store.create()
        self.entry.last_wait = {"chat": ChatData(), "waiting_at": "rider"}
        self.entry.broken = True  # the first turn starts the run from these values
        self.ended = False

    @property
    def conversation(self) -> ChatData:
        """What the conversation knows at its last pause. A test may change it: the next
        turn then restarts the run from it."""
        self.entry.broken = True
        return self.entry.last_wait["chat"]

    def _config(self) -> dict:
        return {"configurable": {"thread_id": self.entry.id}}

    async def state(self) -> dict:
        return (await self.graph.aget_state(self._config())).values

    async def waiting_at(self) -> str | None:
        return (await self.state()).get("waiting_at")

    async def thread_exists(self) -> bool:
        return bool(await self.state())

    def _end(self, conversation_id: str) -> None:
        self.store.drop(conversation_id)
        self.ended = True

    async def say(self, message="…", action=None, selected=None):
        if isinstance(action, ConfirmPlaces) and action.confirmation == LATEST:
            shown = self.entry.last_wait["chat"].confirmation or "none"
            action = action.model_copy(update={"confirmation": shown})
        given = TurnInput(
            message=None if action else message,
            action=action,
            location=self.location,
            selected=selected,
            now=NOW,
        )
        turn_services = services(self.model, self.transit, self.settings, Trace())
        events = []
        async for event in run_turn(self.graph, self.entry, given, turn_services, on_end=self._end):
            events.append(event)
        return events


def texts(events) -> list[str]:
    return [data["text"] for name, data in events if name == "text"]


def names(events) -> list[str]:
    return [name for name, _ in events]
