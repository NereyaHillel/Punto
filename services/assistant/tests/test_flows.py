"""The main conversations from start to end, on the real graph: both gates, changing one's
mind at each, a missed bus, and a stop on the way."""

import pytest
from fakes import HERE, Chat, FakeTransit, calls, check, find, names, place, plan, says, texts, told
from samples import BUS, PASSED, arrivals, journey, journey_check, leg, plan_v2, reliability

from assistant.graph import (
    ByBus,
    ConfirmPlaces,
    ContinueTrip,
    End,
    Replan,
    SetSort,
    StartTrip,
)
from assistant.state import Place
from assistant.transit_tools import TransitRefused, TransitUnavailable
from assistant.words import say

pytestmark = pytest.mark.anyio


def option(line: str, leave: str, arrive: str) -> dict:
    at = f"2026-12-08T{leave}:00+02:00"
    return journey(
        leg(line, f"T{line}", (1, "תחנה", 0), (2, "יעד", 3), time=at, service_date="2026-12-08"),
        leave=at,
        arrive=f"2026-12-08T{arrive}:00+02:00",
        reason=None,
        trust="green",
    )


TWO = plan_v2(option("40", "14:10", "14:30"), option("5", "14:25", "14:50"), walk_min=40)
FIRST, SECOND = (o["id"] for o in TWO["options"])
PLACES = {
    "Azrieli": [place("Azrieli", 32.0745, 34.792)],
    "Landwer": [place("Landwer", 32.08, 34.78)],
    "Beach": [place("Beach", 32.09, 34.77)],
    "Dizengoff": [place("Dizengoff", 32.078, 34.774)],
}


def transit(result=TWO, **answers) -> FakeTransit:
    fake = FakeTransit(PLACES, result)
    fake.check = journey_check()
    for name, value in answers.items():
        setattr(fake, name, value)
    return fake


def plans(chat: Chat) -> list[dict]:
    return [c[1] for c in chat.transit.named("plan_journey")]


async def at_map(settings, **kwargs) -> Chat:
    chat = Chat(settings, transit(), **kwargs)
    await chat.say("to Azrieli", find("Azrieli"), plan(destination="p1"))
    return chat


async def at_routes(settings, result=TWO, **kwargs) -> Chat:
    chat = Chat(settings, transit(result), **kwargs)
    origin = "my_location" if chat.location else "p1"
    await chat.say("to Azrieli", find("Azrieli"), plan(origin, "p1"))
    await chat.confirm()
    return chat


async def riding(settings, **kwargs) -> Chat:
    chat = await at_routes(settings, **kwargs)
    await chat.tap(StartTrip(type="start_trip", option_id=FIRST))
    assert chat.data.riding == FIRST
    return chat


# --- 1. the happy path ----------------------------------------------------------------------


async def test_happy_path(settings):
    chat = Chat(settings, transit())
    shown = await chat.say("take me to Azrieli", find("Azrieli"), plan(destination="p1"))
    assert names(shown) == ["text", "confirm_places"]
    card = shown[1][1]
    assert card["origin"] == [{"name": "My location", "lat": HERE[0], "lon": HERE[1]}]
    assert card["destination"][0]["name"] == "Azrieli"
    assert await chat.waiting() == ["places"] and plans(chat) == []  # gate 1

    cards = await chat.confirm()
    assert names(cards) == ["options", "text"]
    assert texts(cards) == [say("options_many", "en", count=2, lines="line 40", time="14:10")]
    assert cards[0][1] == {
        **TWO,
        "sort": "fastest",
        "time": "now",
        "time_type": "depart_at",
        "walk_line": 40,
    }
    assert plans(chat) == [
        {
            "origin": {"lat": HERE[0], "lon": HERE[1]},
            "destination": {"lat": 32.0745, "lon": 34.792},
            "time": None,
            "time_type": "depart_at",
            "sort": "fastest",
            "walk_radius_m": None,
        }
    ]
    assert await chat.waiting() == ["route"] and chat.data.riding is None  # gate 2

    started = await chat.tap(StartTrip(type="start_trip", option_id=FIRST))
    assert started == [("trip_started", {"option_id": FIRST})]
    assert chat.transit.named("check_journey")  # live, before it started
    assert len(chat.model.calls) == 2  # no tap needed the model

    assert await chat.tap(End(type="end", reason="arrived")) == []
    assert chat.ended


# --- 2. changing one's mind at gate 1 ---------------------------------------------------------


async def test_reject_the_places_by_typing(settings):
    chat = await at_map(settings)
    old = chat.data.card.id
    events = await chat.say("no, to the beach", find("Beach"), plan(destination="p2"))
    assert names(events) == ["text", "confirm_places"]
    assert events[1][1]["destination"][0]["name"] == "Beach"
    assert plans(chat) == [] and chat.data.card.id != old

    stale = ConfirmPlaces(
        type="confirm_places",
        confirmation=old,
        origin={"name": "a", "lat": 32, "lon": 34.8},
        destination={"name": "b", "lat": 32.1, "lon": 34.8},
    )
    assert await chat.tap(stale) == [] and plans(chat) == []  # the replaced card's button
    assert await chat.waiting() == ["places"]
    await chat.confirm()
    assert plans(chat)[0]["destination"] == {"lat": 32.09, "lon": 34.77}


async def test_a_change_of_one_end_keeps_the_other_and_the_time(settings):
    chat = Chat(settings, transit())
    await chat.say(
        "from Dizengoff to Azrieli by 18",
        find("Dizengoff"),
        find("Azrieli"),
        plan("p1", "p2", "2026-12-08T18:00", "arrive_by"),
    )
    await chat.say("actually from the beach", find("Beach"), plan(origin="p3"))
    await chat.confirm()
    [sent] = plans(chat)
    assert sent["origin"] == {"lat": 32.09, "lon": 34.77}
    assert (sent["time"], sent["time_type"]) == ("2026-12-08T18:00", "arrive_by")


async def test_a_side_question_keeps_the_map_card_open(settings):
    chat = await at_map(settings)
    card = chat.data.card.id
    events = await chat.say("do you know trains?", says("I only know buses."))
    assert texts(events) == ["I only know buses."]
    assert await chat.waiting() == ["places"] and chat.data.card.id == card
    assert "options" in names(await chat.confirm())


async def test_a_moved_pin_and_a_tapped_stop_are_what_is_planned(settings):
    chat = await at_map(settings)
    moved = {"name": "on the map", "lat": 32.05, "lon": 34.75}
    stop = {"name": "Stop", "lat": 32.06, "lon": 34.76, "stop_code": 21426}
    await chat.confirm(origin=moved, destination=stop)
    assert plans(chat)[0]["origin"] == {"lat": 32.05, "lon": 34.75}
    assert plans(chat)[0]["destination"] == {"lat": 32.06, "lon": 34.76, "stop_code": 21426}
    assert chat.data.trip.origin.gps is False


# --- 3. another route at gate 2 ---------------------------------------------------------------


async def test_pick_another_route(settings):
    chat = await at_routes(settings)
    events = await chat.say(
        "I'd rather take the second one",
        calls("open_route", option=2),
        says("Opened it. Tap Start when you're ready."),
    )
    assert names(events) == ["open_route", "text"]
    assert events[0][1] == {"option_id": SECOND}
    assert chat.data.riding is None  # words never start a trip
    await chat.tap(StartTrip(type="start_trip", option_id=SECOND))
    assert chat.data.riding == SECOND
    # Back in the chat they choose the other one: start again is checked live once more.
    await chat.tap(StartTrip(type="start_trip", option_id=FIRST))
    assert chat.data.riding == FIRST and len(chat.transit.named("check_journey")) == 2


async def test_refining_needs_no_new_approval(settings):
    chat = await at_routes(settings)
    events = await chat.say("less walking, and later", plan(changes=["less_walking", "later"]))
    assert names(events) == ["options", "text"]
    assert (
        plans(chat)[-1]["sort"] == "least_walking" and plans(chat)[-1]["time"] == "2026-12-08T14:26"
    )
    await chat.say("I can walk more, fastest", plan(changes=["more_walking", "fastest"]))
    assert plans(chat)[-1]["walk_radius_m"] == 1000 and plans(chat)[-1]["sort"] == "fastest"
    await chat.say("now", plan(time="now", time_type="arrive_by"))
    assert (plans(chat)[-1]["time"], plans(chat)[-1]["time_type"]) == (None, "depart_at")
    await chat.tap(SetSort(type="set_sort", sort="least_walking"))
    assert plans(chat)[-1]["sort"] == "least_walking"


async def test_the_model_cannot_skip_gate_1(settings):
    """A new destination is never planned without the rider, whatever the model asks."""
    chat = await at_routes(settings)
    before = len(plans(chat))
    events = await chat.say("to the beach", find("Beach"), plan("my_location", "p2", "now"))
    assert "confirm_places" in names(events) and len(plans(chat)) == before
    assert await chat.waiting() == ["places"]


async def test_the_bus_is_gone_at_start(settings):
    chat = await at_routes(settings)
    chat.transit.check = journey_check(catchable=False)
    events = await chat.tap(StartTrip(type="start_trip", option_id=FIRST))
    assert names(events) == ["text", "options", "text"]
    assert texts(events)[0] == say("start_gone", "en")
    assert chat.data.riding is None and await chat.waiting() == ["route"]


async def test_start_when_transit_cannot_check(settings):
    chat = await at_routes(settings)
    chat.transit.check = TransitUnavailable("down")
    events = await chat.tap(StartTrip(type="start_trip", option_id=FIRST))
    assert texts(events) == [say("start_as_planned", "en")] and "trip_started" in names(events)
    chat.transit.check = TransitRefused("NOT_FOUND")  # no longer in the timetable
    assert texts(await chat.tap(StartTrip(type="start_trip", option_id=SECOND)))[0] == say(
        "start_gone", "en"
    )


async def test_an_option_no_longer_shown_does_not_start(settings):
    chat = await at_routes(settings)
    events = await chat.tap(StartTrip(type="start_trip", option_id="old"))
    assert texts(events) == [say("start_old", "en")] and chat.data.riding is None


# --- 4. missing the bus -----------------------------------------------------------------------


async def test_missed_the_bus_by_button(settings):
    chat = await riding(settings)
    chat.location = (32.06, 34.77)
    events = await chat.tap(Replan(type="replan"))
    assert names(events) == ["text", "options", "text"]
    assert texts(events)[0] == say("replan_ok", "en")
    assert plans(chat)[-1]["origin"] == {"lat": 32.06, "lon": 34.77}
    assert plans(chat)[-1]["time"] is None and chat.data.riding is None


async def test_missed_the_bus_by_typing(settings):
    chat = await riding(settings)
    chat.location = (32.06, 34.77)
    events = await chat.say("I missed the bus!", plan(origin="my_location"))
    assert names(events) == ["options", "text"]  # no map: the destination was approved
    assert plans(chat)[-1]["origin"] == {"lat": 32.06, "lon": 34.77}


async def test_missed_the_bus_without_a_position(settings):
    chat = await riding(settings)
    chat.location = None
    button = await chat.tap(Replan(type="replan"))
    assert texts(button)[0] == say("replan_same_origin", "en")

    chat = await riding(settings)
    chat.location = None
    events = await chat.say("missed it", plan(), says("Where are you now?"))
    assert texts(events) == ["Where are you now?"] and "position is unknown" in told(chat)["error"]
    events = await chat.say("Dizengoff", find("Dizengoff"), plan(origin="p2"))
    assert "confirm_places" in names(events)  # a place they name goes through gate 1


async def test_replan_means_nothing_before_a_trip_started(settings):
    chat = await at_routes(settings)
    assert await chat.tap(Replan(type="replan")) == [] and await chat.waiting() == ["route"]


# --- 5. a stop on the way ---------------------------------------------------------------------


async def stop_on_the_way(settings) -> Chat:
    chat = Chat(settings, transit())
    events = await chat.say(
        "to Azrieli, but a coffee at Landwer first",
        find("Azrieli"),
        find("Landwer"),
        calls("remember_next", place="p1"),
        plan("my_location", "p2"),
    )
    assert names(events) == ["next_destination", "text", "confirm_places"]
    assert events[0][1] == {"name": "Azrieli"}
    assert events[2][1]["destination"][0]["name"] == "Landwer"
    await chat.confirm()
    await chat.tap(StartTrip(type="start_trip", option_id=FIRST))
    assert await chat.tap(End(type="end", reason="arrived")) == []
    assert not chat.ended and chat.data.next.name == "Azrieli"  # it is remembered
    return chat


async def test_continue_by_button(settings):
    chat = await stop_on_the_way(settings)
    chat.location = None  # no position: from where the trip ended
    events = await chat.tap(ContinueTrip(type="continue_trip"))
    assert names(events) == ["text", "confirm_places"]  # Azrieli was never approved: gate 1
    card = events[1][1]
    assert (card["origin"][0]["name"], card["destination"][0]["name"]) == ("Landwer", "Azrieli")
    cards = await chat.confirm()
    assert ("next_destination", {"name": None}) in cards and chat.data.next is None
    await chat.tap(StartTrip(type="start_trip", option_id=FIRST))
    await chat.tap(End(type="end", reason="arrived"))
    assert chat.ended  # nothing waits any more


async def test_continue_by_typing(settings):
    chat = await stop_on_the_way(settings)
    chat.location = None
    events = await chat.say("I'm done", plan("last_destination", "next_destination"))
    assert events[1][1]["origin"][0]["name"] == "Landwer"
    moved = {"name": "on the map", "lat": 32.0746, "lon": 34.7921}
    await chat.confirm(destination=moved)
    assert chat.data.next is None  # the pin moved a little, but it is that trip


async def test_forgetting_the_next_destination(settings):
    chat = await stop_on_the_way(settings)
    events = await chat.say("forget Azrieli", calls("remember_next", place=None), says("Done."))
    assert events[0] == ("next_destination", {"name": None})
    assert await chat.tap(ContinueTrip(type="continue_trip")) == []
    await chat.tap(End(type="end", reason="arrived"))
    assert chat.ended


# --- questions about a shown route ------------------------------------------------------------


async def test_why_orange(settings):
    chat = await at_routes(settings, plan_v2(journey()))
    chat.transit.reliability = reliability()
    events = await chat.say("why is it orange?", check(), says("Good question! [s1] [s2]"))
    assert texts(events) == [
        "Good question! With line 173, then line 444: it should work, but take care. "
        "The change at בן גוריון/האלה is tight: line 173 is sometimes 6 minutes late, "
        "and you have 4."
    ]
    ready = told(chat)["ready_sentences"]
    assert list(ready) == [f"[s{n}]" for n in range(1, 8)]
    assert "Line 173 is expected at הגפן/סמטת הרימון at 12:35." in ready.values()
    assert await chat.waiting() == ["route"]  # the cards are still there


async def test_a_bus_that_passed(settings):
    chat = await at_routes(settings, plan_v2(journey()))
    gone = {**journey_check()["legs"][0], "passed": "yes"}
    chat.transit.check = journey_check(gone, journey_check()["legs"][1])
    passed = {**PASSED, "trip": {"id": "T173", "service_date": "2026-12-09"}}
    chat.transit.arrivals = arrivals(BUS, passed=[passed])
    chat.transit.reliability = reliability()
    await chat.say("where is it?", check(line="173"), says("[s1] [s2]"))
    assert list(told(chat)["ready_sentences"].values()) == [
        say("explain_passed", "en", line="173", time="13:59"),
        say("explain_next", "en", time="14:10"),
        say("explain_history", "en", pct=62),
    ]


# --- walking, and nothing to offer ------------------------------------------------------------


SHORT = plan_v2(option("40", "14:10", "14:30"), walk_min=8, walk_suggested=True)


async def test_a_short_walk_is_suggested_once(settings):
    chat = Chat(settings, transit(SHORT))
    await chat.say("to Azrieli", find("Azrieli"), plan(destination="p1"))
    events = await chat.confirm()
    assert events == [
        ("text", {"text": say("walk_only", "en", minutes=8)}),
        ("walk_suggestion", {"walk_min": 8}),
    ]
    events = await chat.tap(ByBus(type="by_bus"))
    assert names(events) == ["text", "options", "text"]
    assert texts(events)[0] == say("by_bus_ok", "en")
    assert "options" in names(await chat.say("by bus", plan(changes=["by_bus"])))


LATER = option("5", "20:40", "21:00")


@pytest.mark.parametrize(
    ("result", "key", "values"),
    [
        (
            plan_v2(empty_reason="no_service", next_departure=LATER),
            "no_service",
            {"lines": "line 5", "date": "08/12", "time": "20:40"},
        ),
        (plan_v2(empty_reason="no_route", walk_min=75), "no_route", {}),
    ],
)
async def test_nothing_to_offer(settings, result, key, values):
    chat = await at_routes(settings, result)
    events = await chat.tap(ByBus(type="by_bus"))
    walk = result["walk_direct"]["walk_min"]
    assert texts(events) == [
        say("by_bus_ok", "en"),
        say(key, "en", **values),
        say("walk_too", "en", minutes=walk),
    ]
    assert len(chat.data.shown) == bool(result["next_departure"])


# --- transit refuses a plan -------------------------------------------------------------------


async def test_refused_after_confirming(settings):
    chat = await at_map(settings)
    chat.transit.plan = TransitRefused("VALIDATION", "origin must be inside Israel")
    assert texts(await chat.confirm()) == [say("cant_plan", "en")]
    assert await chat.waiting() == [] and chat.data.gate is None
    assert chat.data.trip.destination is None  # nothing was approved that can't be planned
    await chat.say("from Dizengoff", says("Sure."))
    assert "origin must be inside Israel" in str(chat.model.calls[-1]["messages"])


@pytest.mark.parametrize(
    "action",
    [SetSort(type="set_sort", sort="fastest"), StartTrip(type="start_trip", option_id=FIRST)],
)
async def test_refused_at_gate_2(settings, action):
    chat = await at_routes(settings)
    chat.transit.check = journey_check(catchable=False)
    chat.transit.plan = TransitRefused("VALIDATION", "time is in the past")
    assert say("cant_plan", "en") in texts(await chat.tap(action))
    assert await chat.waiting() == []


async def test_refused_to_the_model_goes_back_to_the_model(settings):
    chat = await at_routes(settings)
    chat.transit.plan = TransitRefused("VALIDATION", "time is more than 7 days ahead")
    events = await chat.say(
        "in a year", plan(time="2027-12-08T08:00"), says("I can only look a week ahead.")
    )
    assert texts(events) == ["I can only look a week ahead."]
    assert "7 days" in told(chat)["error"] and len(chat.data.shown) == 2  # the cards stay
    assert chat.data.trip.time == "now"


# --- endings and failures ---------------------------------------------------------------------


async def test_fresh_start_ends_it_anywhere(settings):
    chat = await at_routes(settings)
    await chat.tap(End(type="end", reason="fresh_start"))
    assert chat.ended


async def test_arrived_when_not_riding_is_a_stale_button(settings):
    chat = await at_routes(settings)
    await chat.tap(End(type="end", reason="arrived"))
    assert not chat.ended


async def test_a_button_without_a_card_does_nothing(settings):
    chat = Chat(settings, transit())
    await chat.say("hi", says("Hi! Where to?"))
    assert await chat.tap(SetSort(type="set_sort", sort="fastest")) == []


@pytest.mark.parametrize("start", [at_map, at_routes])
async def test_a_failed_turn_leaves_the_card_as_it_was(settings, start):
    chat = await start(settings)
    before = chat.data
    with pytest.raises(RuntimeError):
        await chat.say("to the beach", find("Beach"), RuntimeError("boom"))
    assert chat.data == before and "p2" not in chat.data.found
    if start is at_map:
        assert "options" in names(await chat.confirm())
    else:
        assert "trip_started" in names(
            await chat.tap(StartTrip(type="start_trip", option_id=FIRST))
        )


async def test_a_failed_turn_without_a_card(settings):
    chat = Chat(settings, transit())
    await chat.say("hi", says("Hi! Where to?"))
    with pytest.raises(RuntimeError):
        await chat.say("Azrieli", find("Azrieli"), RuntimeError("boom"))
    assert chat.data.found == {}
    assert "confirm_places" in names(
        await chat.say("Azrieli", find("Azrieli"), plan(destination="p1"))
    )


async def test_saved_state_reads_back_equal(settings):
    chat = await stop_on_the_way(settings)
    serde = chat.saver.serde
    chat.data.card = None
    assert serde.loads_typed(serde.dumps_typed(chat.data)) == chat.data
    assert chat.data.next == Place("Azrieli", 32.0745, 34.792)
