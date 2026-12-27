"""The tools the model can call. Each takes the turn and its checked arguments and returns
a `Result`: facts for the model, or a card for the rider (which ends the turn at a gate).

No tool approves anything: `plan_trip` shows the map card until the rider has confirmed
those exact places, and nothing here starts a trip."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from assistant import places, routes
from assistant.state import Place, Trip
from assistant.transit_tools import TransitRefused
from assistant.turn import Turn, emit


class Wrong(Exception):
    """The call can't be done as asked; the text tells the model what to do instead."""


@dataclass(frozen=True)
class Result:
    content: dict[str, Any]
    card: bool = False  # a card is waiting for the rider: the turn ends at its gate


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FindPlaces(_Args):
    text: str = Field(description="One place as the rider wrote it, without 'to' or 'from'")


class PlanTrip(_Args):
    origin: str | None = Field(
        description="A `place` id from find_places whenever the rider named a start; else "
        "'my_location' (the rider's position) or 'last_destination' (where their last trip "
        "ended). null: not said, or unchanged"
    )
    destination: str | None = Field(
        description="A `place` id from find_places, or 'next_destination' (the remembered one). "
        "null: unchanged"
    )
    time: str | None = Field(
        description="'now' or YYYY-MM-DDTHH:MM, Israel time. null: not said, or unchanged"
    )
    time_type: Literal["depart_at", "arrive_by"] | None = Field(
        description="arrive_by when the rider must be there by `time`. null: unchanged"
    )
    changes: list[Literal["less_walking", "fastest", "later", "more_walking", "by_bus"]] = Field(
        description="What the rider wants different. by_bus: a bus although walking is short"
    )


class CheckRoute(_Args):
    option: int | None = Field(description="The route card's number. null: the open one")
    line: str | None = Field(description="The bus line the rider named, e.g. '40'. null: none")


class OpenRoute(_Args):
    option: int = Field(description="The route card's number")


class RememberNext(_Args):
    place: str | None = Field(description="A `place` id from find_places. null: forget it")


# --- the tools --------------------------------------------------------------------------


async def find_places(turn: Turn, args: FindPlaces) -> Result:
    """Search towns, bus stops, places and addresses by name. Call it for every place the
    rider names before planning, and pick the result they most likely mean."""
    chat = turn.chat
    found: list[dict] = []
    # With a location transit prefers stops near it; it refuses one outside Israel.
    for near in [turn.location, None] if turn.location else [None]:
        try:
            found = (await turn.transit.find_place(args.text, lang=chat.lang, near=near))["items"]
            break
        except TransitRefused:
            continue
    shown = []
    for r in places.results_of(found, chat.lang):
        place_id = f"p{len(chat.found) + 1}"
        chat.found[place_id] = Place(r.name, r.lat, r.lon, r.stop_code)
        shown.append(places.shown(place_id, r, turn.location))
    return Result({"results": shown})


def _place(turn: Turn, place_id: str) -> Place:
    if (place := turn.chat.found.get(place_id)) is None:
        raise Wrong(f"no place {place_id!r}: search with find_places and use an id it returned")
    return place


def _origin(turn: Turn, asked: str | None, base: Trip, new_destination: bool) -> Place:
    chat = turn.chat
    if asked == "last_destination":
        if chat.trip.destination is None:
            raise Wrong("there is no last trip; ask the rider where they start from")
        return chat.trip.destination
    if asked not in (None, "my_location"):
        return _place(turn, asked)
    if asked is None and base.origin and not base.origin.gps and chat.riding is None:
        return base.origin
    if here := turn.here():  # also when they may have moved since
        return here
    if asked is None and base.origin and chat.riding is None and not new_destination:
        return base.origin
    raise Wrong("the rider's position is unknown: ask where they start from")


def _time(turn: Turn, args: PlanTrip, trip: Trip) -> None:
    if args.time:
        if args.time != "now":
            try:
                datetime.strptime(args.time, "%Y-%m-%dT%H:%M")
            except ValueError:
                raise Wrong("time must be 'now' or YYYY-MM-DDTHH:MM") from None
        trip.time, trip.time_type, trip.latest_leave = args.time, "depart_at", None
    if args.time_type:
        trip.time_type = args.time_type


def _change(turn: Turn, changes: list[str], trip: Trip) -> None:
    for change in changes:
        match change:
            case "less_walking":
                trip.sort = "least_walking"
            case "fastest":
                trip.sort = "fastest"
            case "more_walking":
                trip.walk_radius_m = turn.settings.more_walking_radius_m
            case "by_bus":
                trip.prefers_bus = True
            case "later" if trip.latest_leave:
                after = datetime.fromisoformat(trip.latest_leave) + timedelta(minutes=1)
                trip.time, trip.time_type = f"{after:%Y-%m-%dT%H:%M}", "depart_at"
                trip.latest_leave = None


async def plan_trip(turn: Turn, args: PlanTrip) -> Result:
    """Plan bus routes, for a new trip or to change the current one (pass only what
    changed, null for the rest). New places are first shown to the rider on a map to
    confirm; the routes appear as cards. Either way your turn ends: say nothing more."""
    chat = turn.chat
    base = chat.card.trip if chat.card else chat.trip
    if args.destination == "next_destination":
        if chat.next is None:
            raise Wrong("no next destination is remembered; ask the rider where to")
        destination = chat.next
    elif args.destination:
        destination = _place(turn, args.destination)
    elif base.destination:
        destination = base.destination
    else:
        raise Wrong("there is no destination yet: ask the rider where they want to go")
    new = not destination.same(base.destination)
    origin = _origin(turn, args.origin, base, new)
    # A new trip starts from the defaults: the old time and preferences don't carry over.
    trip = Trip(origin, destination) if new else replace(base, origin=origin)
    if chat.riding is not None and not new:  # "I missed the bus": from now, no walking talk
        trip.time, trip.time_type, trip.walk_offered = "now", "depart_at", True
    _time(turn, args, trip)
    _change(turn, args.changes, trip)
    if not routes.approved(turn, trip):
        routes.show_map(turn, trip)
        return Result({"shown": "the map card; the rider must confirm the places"}, card=True)
    try:
        return Result(await routes.show_routes(turn, trip), card=True)
    except TransitRefused as refused:
        raise Wrong(f"can't plan this: {refused.detail}") from refused


async def check_route(turn: Turn, args: CheckRoute) -> Result:
    """How a shown route stands right now: why it has its colour, when its bus is expected,
    how reliable the line is and whether the changes work. Call it for every question about
    a shown bus, even if you checked before: it changes by the minute."""
    chat = turn.chat
    if not chat.shown:
        raise Wrong("no routes are shown; plan a trip first")
    found = routes.find_shown(turn, args.option, args.line)
    if found is None:
        if args.line:
            return _sentences(turn, [turn.say("line_not_shown", line=args.line[:10])])
        raise Wrong(f"there are {len(chat.shown)} route cards")
    try:
        return _sentences(turn, await routes.about(turn, *found))
    except TransitRefused as refused:
        raise Wrong("that route is no longer in the timetable; plan again") from refused


def _sentences(turn: Turn, parts: list[str]) -> Result:
    known = turn.chat.sentences
    first = sum(k.startswith("s") for k in known) + 1
    ready = {f"s{n}": text for n, text in enumerate(parts, first)}
    known.update(ready)
    return Result({"ready_sentences": {f"[{marker}]": text for marker, text in ready.items()}})


async def open_route(turn: Turn, args: OpenRoute) -> Result:
    """Open one of the route cards on the rider's screen, when they say which route they
    want. It doesn't start the trip: they must tap the Start button ("התחלה") on it."""
    shown = turn.chat.shown
    if not 1 <= args.option <= len(shown):
        raise Wrong(f"there are {len(shown)} route cards")
    emit("open_route", {"option_id": shown[args.option - 1].id})
    return Result({"opened": args.option, "next": "ask the rider to tap Start on the card"})


async def remember_next(turn: Turn, args: RememberNext) -> Result:
    """Remember where the rider goes after this trip, when they want to stop somewhere on
    the way ("to Azrieli, but a coffee at Landwer first": plan the trip to Landwer and
    remember Azrieli). Call it before plan_trip."""
    place = _place(turn, args.place) if args.place else None
    routes.set_next(turn, place)
    return Result({"next_destination": place and place.name})


type Tool = Callable[[Turn, Any], Awaitable[Result]]
TOOLS: dict[str, tuple[Tool, type[_Args]]] = {
    "find_places": (find_places, FindPlaces),
    "plan_trip": (plan_trip, PlanTrip),
    "check_route": (check_route, CheckRoute),
    "open_route": (open_route, OpenRoute),
    "remember_next": (remember_next, RememberNext),
}


def definitions() -> list[dict]:
    """The tools as the model is told about them."""
    return [
        {
            "name": name,
            "description": " ".join(tool.__doc__.split()),
            "strict": True,
            "input_schema": args.model_json_schema(),
        }
        for name, (tool, args) in TOOLS.items()
    ]


async def call(turn: Turn, name: str, given: dict) -> tuple[Result, bool]:
    """Runs one call. (result, is_error): a mistake goes back to the model, which can fix
    it; transit being down ends the turn."""
    if name not in TOOLS:
        return Result({"error": f"no such tool: {name}"}), True
    tool, schema = TOOLS[name]
    try:
        return await tool(turn, schema.model_validate(given)), False
    except ValidationError as exc:
        wrong = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return Result({"error": wrong}), True
    except Wrong as exc:
        return Result({"error": str(exc)}), True
