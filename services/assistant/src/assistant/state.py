"""What the assistant remembers about each conversation, in memory only (spec §6)."""

import asyncio
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Place:
    name: str
    lat: float
    lon: float


@dataclass
class Trip:
    origin_text: str | None = None
    destination_text: str | None = None
    origin: Place | None = None  # confirmed by the rider
    destination: Place | None = None  # confirmed by the rider
    time: str | None = None  # "now" or local ISO "2026-12-09T08:30"
    time_type: str = "depart_at"
    sort: str = "fastest"
    walk_radius_m: int | None = None
    latest_leave: str | None = None  # latest leave_at shown, for "later"


@dataclass
class ShownOption:
    """A bus option the rider was shown, so it can be asked about."""

    line: str  # the number on the bus
    line_ref: int
    stop_code: int
    stop_he: str
    stop_en: str | None
    trip_id: str
    service_date: str  # a trip id runs again every day
    board_time: str  # local ISO, from the option


@dataclass
class Conversation:
    id: str
    lang: str = "he"
    asked: str | None = None  # "origin" | "destination" | "time"
    trip: Trip = field(default_factory=Trip)
    confirmation: str | None = None  # id of the map the rider may confirm now
    refused_gps: tuple[float, float] | None = None  # transit can't plan from here
    shown: list[ShownOption] = field(default_factory=list)  # the options on screen
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # one turn at a time


class ConversationStore:
    def __init__(self, *, ttl_s: float, cap: int, clock: Callable[[], float] = time.monotonic):
        self._ttl, self._cap, self._clock = ttl_s, cap, clock
        # Least recently used first: (last used, conversation).
        self._items: OrderedDict[str, tuple[float, Conversation]] = OrderedDict()

    def create(self) -> Conversation:
        conversation = Conversation(uuid.uuid4().hex)
        self._items[conversation.id] = (self._clock(), conversation)
        while len(self._items) > self._cap:
            self._items.popitem(last=False)
        return conversation

    def get(self, conversation_id: str) -> Conversation | None:
        """None if unknown or idle too long. Using a conversation renews it."""
        self._drop_expired()
        found = self._items.get(conversation_id)
        if found is None:
            return None
        self._items[conversation_id] = (self._clock(), found[1])
        self._items.move_to_end(conversation_id)
        return found[1]

    def _drop_expired(self) -> None:
        now = self._clock()
        while self._items and now - next(iter(self._items.values()))[0] >= self._ttl:
            self._items.popitem(last=False)
