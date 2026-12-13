"""What the assistant remembers about each conversation, in memory only (spec §6)."""

from __future__ import annotations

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
    stop_code: int | None = None  # the rider chose this stop: board or get off only here
    gps: bool = False  # the rider's own position

    def same(self, other: Place | None) -> bool:
        """The same point (and stop): what the rider approved, not just the same name."""
        return other is not None and (self.lat, self.lon, self.stop_code) == (
            other.lat,
            other.lon,
            other.stop_code,
        )

    def shown(self) -> dict:
        """As the confirm card gets it: `stop_code` only when there is one."""
        out = {"name": self.name, "lat": self.lat, "lon": self.lon}
        if self.stop_code is not None:
            out["stop_code"] = self.stop_code
        return out


@dataclass
class Trip:
    origin: Place | None = None
    destination: Place | None = None
    time: str = "now"  # or local ISO "2026-12-09T08:30"
    time_type: str = "depart_at"
    sort: str = "fastest"
    walk_radius_m: int | None = None
    latest_leave: str | None = None  # latest leave_at shown, for "later"
    prefers_bus: bool = False  # the rider declined walking: show buses even for a short walk
    walk_offered: bool = False  # walking was suggested once for this trip: never again


@dataclass
class Card:
    """The map card waiting for the rider (gate 1): the trip it would approve."""

    id: str
    trip: Trip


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
class ShownLeg:
    """One bus of a shown journey: enough to check it live and to talk about it."""

    line: str  # the number on the bus
    line_ref: int
    trip_id: str
    service_date: str
    board_code: int
    alight_code: int
    board_index: int  # the stops' positions in the trip (a loop line passes a stop twice)
    alight_index: int
    stop_he: str  # where to board
    stop_en: str | None
    board_time: str  # local ISO


@dataclass
class ShownJourney:
    """An option card the rider was shown (transit's journey), so it can be asked about."""

    id: str
    legs: list[ShownLeg]
    trust: str  # the plan's: used when the live check is unavailable
    reason: dict | None

    @classmethod
    def from_option(cls, option: dict) -> ShownJourney:
        return cls(
            id=option["id"],
            legs=[
                ShownLeg(
                    line=g["line"]["short_name"],
                    line_ref=g["line"]["line_ref"],
                    trip_id=g["trip"]["id"],
                    service_date=g["trip"]["service_date"],
                    board_code=g["board"]["code"],
                    alight_code=g["alight"]["code"],
                    board_index=g["board"]["stop_index"],
                    alight_index=g["alight"]["stop_index"],
                    stop_he=g["board"]["name_he"],
                    stop_en=g["board"]["name_en"],
                    board_time=g["board"]["time"],
                )
                for g in option["legs"]
            ],
            trust=option["trust"],
            reason=option["trust_reason"],
        )

    def leg_refs(self) -> list[dict]:
        """check_journey's `legs`."""
        return [
            {
                "trip_id": g.trip_id,
                "service_date": g.service_date,
                "line_ref": g.line_ref,
                "board_code": g.board_code,
                "alight_code": g.alight_code,
                "board_index": g.board_index,
                "alight_index": g.alight_index,
            }
            for g in self.legs
        ]


@dataclass
class ChatData:
    """What a conversation knows: kept in the chat graph's state (graph.py), saved by
    LangGraph's checkpointer after every step."""

    lang: str = "he"
    gate: str | None = None  # "places" | "route": the card waiting for the rider
    card: Card | None = None  # the open map card
    trip: Trip = field(default_factory=Trip)  # its places are the ones the rider approved
    shown: list[ShownJourney] = field(default_factory=list)  # the route cards on screen
    riding: str | None = None  # the started route's id
    next: Place | None = None  # where the rider goes after this trip
    found: dict[str, Place] = field(default_factory=dict)  # search results, by the model's id
    sentences: dict[str, str] = field(default_factory=dict)  # ready sentences, by marker
    messages: list[dict] = field(default_factory=list)  # the conversation as the model sees it


@dataclass
class Conversation:
    """The store's handle on one conversation: its graph thread is `id`."""

    id: str
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # one turn at a time
    last_wait: dict | None = None  # the graph state after its last good turn (None: not started)
    broken: bool = False  # the last turn failed: restart from `last_wait`


class ConversationStore:
    """Live conversations, least recently used first. `on_drop(id)` is told of every one
    that expires, goes over the cap or is dropped, so its graph thread can be deleted."""

    def __init__(
        self,
        *,
        ttl_s: float,
        cap: int,
        clock: Callable[[], float] = time.monotonic,
        on_drop: Callable[[str], None] | None = None,
    ):
        self._ttl, self._cap, self._clock = ttl_s, cap, clock
        self._on_drop = on_drop or (lambda _id: None)
        self._items: OrderedDict[str, tuple[float, Conversation]] = OrderedDict()

    def create(self) -> Conversation:
        conversation = Conversation(uuid.uuid4().hex)
        self._items[conversation.id] = (self._clock(), conversation)
        while len(self._items) > self._cap:
            self._on_drop(self._items.popitem(last=False)[0])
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

    def drop(self, conversation_id: str) -> None:
        """The conversation ended (its graph reached END)."""
        if self._items.pop(conversation_id, None) is not None:
            self._on_drop(conversation_id)

    def _drop_expired(self) -> None:
        now = self._clock()
        while self._items and now - next(iter(self._items.values()))[0] >= self._ttl:
            self._on_drop(self._items.popitem(last=False)[0])
