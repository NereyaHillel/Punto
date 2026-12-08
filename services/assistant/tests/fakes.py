"""Stand-ins for the model and (from task 4) transit: no test calls either."""

from datetime import datetime
from zoneinfo import ZoneInfo

from assistant.graph import ConfirmPlaces, run_turn
from assistant.state import ConversationStore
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
    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.calls: list[dict] = []

    async def understand(self, message, *, now, asked, trip):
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

    async def plan_trip(self, args):
        self.calls.append(("plan_trip", args))
        if isinstance(self.plan, Exception):
            raise self.plan
        return self.plan

    def named(self, name: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == name]


class Chat:
    """One conversation with fakes: `await chat.say(...)` returns the turn's events."""

    def __init__(self, settings, transit, *answers, location=HERE) -> None:
        self.settings, self.transit = settings, transit
        self.model = FakeModel(*answers)
        self.location = location
        self.conversation = ConversationStore(ttl_s=3600, cap=5).create()

    async def say(self, message="…", action=None):
        if isinstance(action, ConfirmPlaces) and action.confirmation == LATEST:
            shown = self.conversation.confirmation or "none"
            action = action.model_copy(update={"confirmation": shown})
        events = []
        async for event in run_turn(
            self.conversation,
            message=None if action else message,
            action=action,
            location=self.location,
            model=self.model,
            transit=self.transit,
            settings=self.settings,
            now=NOW,
        ):
            events.append(event)
        return events


def texts(events) -> list[str]:
    return [data["text"] for name, data in events if name == "text"]


def names(events) -> list[str]:
    return [name for name, _ in events]
