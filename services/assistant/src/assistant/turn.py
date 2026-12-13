"""One rider turn, as the tools and the gates see it."""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from langgraph.config import get_stream_writer

from assistant.model import Model
from assistant.settings import Settings
from assistant.state import ChatData, Place
from assistant.tracing import Trace
from assistant.transit_tools import Transit
from assistant.words import say


@dataclass(frozen=True)
class Services:
    """What the nodes call, for one turn (LangGraph's runtime context, never state)."""

    model: Model
    transit: Transit  # already traced
    settings: Settings
    trace: Trace


@dataclass(frozen=True)
class Turn:
    chat: ChatData
    services: Services
    location: tuple[float, float] | None
    selected: str | None  # id of the route card the rider has open
    now: datetime

    @property
    def transit(self) -> Transit:
        return self.services.transit

    @property
    def settings(self) -> Settings:
        return self.services.settings

    def here(self) -> Place | None:
        """Where the rider is, if the browser told us."""
        if self.location is None:
            return None
        return Place(say("my_location", self.chat.lang), *self.location, gps=True)

    def say(self, key: str, **values) -> str:
        return say(key, self.chat.lang, **values)

    def tell(self, key: str, **values) -> None:
        emit("text", {"text": self.say(key, **values)})

    def note(self, event: str, **facts: Any) -> None:
        """Tells the model what happened without it (a button), for its next turn."""
        self.chat.messages.append(user_message({"event": event, **facts}))


def user_message(content: dict) -> dict:
    """The rider's words always sit inside JSON, so they can't pass for an `event`."""
    return {"role": "user", "content": json.dumps(content, ensure_ascii=False)}


def emit(name: str, data: dict[str, Any]) -> None:
    get_stream_writer()((name, data))
