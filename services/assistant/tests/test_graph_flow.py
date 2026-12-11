"""The chat as one LangGraph run per conversation (chat-graph design): the waits, the two
gates, riding, and the endings."""

import pytest
from fakes import LATEST, Chat, FakeTransit, names, place, said, texts
from samples import journey as a_journey
from samples import leg, plan_v2

from assistant.graph import ByBus, ConfirmPlaces, End, Replan, SetSort, StartTrip
from assistant.transit_tools import TransitRefused, TransitUnavailable
from assistant.words import say

pytestmark = pytest.mark.anyio

CONFIRM = ConfirmPlaces(
    type="confirm_places",
    confirmation=LATEST,
    origin={"name": "Home", "lat": 32.0741, "lon": 34.7922},
    destination={"name": "Azrieli", "lat": 32.0745, "lon": 34.792},
)


def option(line: str, leave: str) -> dict:
    at = f"2026-12-08T{leave}:00+02:00"
    return a_journey(
        leg(line, f"T{line}", (1, "תחנה", 0), (2, "יעד", 3), time=at, line_ref=1), leave=at
    )


TWO = plan_v2(option("40", "14:10"), option("5", "14:25"), walk_min=40)
FIRST = TWO["options"][0]["id"]


def transit() -> FakeTransit:
    return FakeTransit(
        {"Azrieli": [place("Azrieli")], "Beach": [place("Beach")], "Haifa": [place("Haifa")]}, TWO
    )


async def at_choice(settings, *answers) -> Chat:
    chat = Chat(settings, transit(), said(destination="Azrieli", time="now"), *answers)
    await chat.say()
    await chat.say(action=CONFIRM)
    assert await chat.waiting_at() == "choice"
    return chat


CATCHABLE = {"catchable": True}


async def riding(settings, *answers) -> Chat:
    chat = await at_choice(settings, *answers)
    chat.transit.check = CATCHABLE
    events = await chat.say(action=StartTrip(type="start_trip", option_id=FIRST))
    assert ("trip_started", {"option_id": FIRST}) in events
    assert await chat.waiting_at() == "riding"
    return chat


async def test_the_first_turn_reaches_wait_rider_then_answers(settings):
    chat = Chat(settings, transit(), said(destination="Azrieli"))
    assert texts(await chat.say()) == [say("ask_time", "en")]
    assert await chat.waiting_at() == "rider"


async def test_gate_1_only_this_cards_confirm_plans(settings):
    chat = Chat(settings, transit(), said(destination="Azrieli", time="now"))
    await chat.say()
    old = CONFIRM.model_copy(update={"confirmation": "an-old-card"})
    assert await chat.say(action=old) == []
    assert await chat.waiting_at() == "places"
    assert chat.transit.named("plan_journey") == []
    assert "options" in names(await chat.say(action=CONFIRM))


async def test_a_typed_correction_at_gate_1_goes_back_to_places(settings):
    chat = Chat(
        settings,
        transit(),
        said(destination="Azrieli", time="now"),
        said(intent="change_trip", destination="Beach"),
    )
    first = (await chat.say())[-1][1]["confirmation"]
    events = await chat.say("actually the beach")
    card = next(data for name, data in events if name == "confirm_places")
    assert card["confirmation"] != first
    assert card["destination"][0]["name"] == "Beach"
    assert await chat.waiting_at() == "places"


async def test_unknown_action_at_a_wait_changes_nothing(settings):
    chat = Chat(settings, transit(), said(destination="Azrieli", time="now"))
    await chat.say()
    assert await chat.say(action=Replan(type="replan")) == []
    assert await chat.say(action=ByBus(type="by_bus")) == []
    assert await chat.waiting_at() == "places"


async def test_resuming_a_wait_twice_replays_nothing(settings):
    chat = await at_choice(settings)
    calls = len(chat.transit.calls)
    assert await chat.say(action=Replan(type="replan")) == []
    assert await chat.say(action=Replan(type="replan")) == []
    assert len(chat.transit.calls) == calls


async def test_start_trip_rides_and_replan_plans_from_gps(settings):
    chat = await riding(settings)
    events = await chat.say(action=Replan(type="replan"))
    assert "options" in names(events)
    origin = chat.transit.named("plan_journey")[-1][1]["origin"]
    assert (origin["lat"], origin["lon"]) == (32.0741, 34.7922)  # HERE
    assert await chat.waiting_at() == "choice"


async def test_start_trip_for_an_option_not_shown_says_start_old(settings):
    chat = await at_choice(settings)
    events = await chat.say(action=StartTrip(type="start_trip", option_id="nope"))
    assert texts(events) == [say("start_old", "en")]
    assert await chat.waiting_at() == "choice"


async def test_a_new_destination_while_riding_starts_a_new_trip(settings):
    chat = await riding(settings, said(destination="Beach", time="now"))
    events = await chat.say("take me to the beach")
    assert "confirm_places" in names(events)
    assert await chat.waiting_at() == "places"
    assert (await chat.state())["riding"] is None


async def test_off_topic_returns_to_the_same_wait(settings):
    chat = await at_choice(settings, said(intent="off_topic"))
    assert texts(await chat.say("a joke?")) == [say("off_topic", "en")]
    assert await chat.waiting_at() == "choice"


async def test_arrived_while_riding_ends_and_deletes_the_conversation(settings):
    chat = await riding(settings)
    assert await chat.say(action=End(type="end", reason="arrived")) == []
    assert chat.ended
    assert await chat.thread_exists() is False


@pytest.mark.parametrize("where", ["rider", "places", "choice", "riding"])
async def test_fresh_start_ends_from_every_wait(settings, where):
    if where == "rider":
        chat = Chat(settings, transit(), said(destination="Azrieli"))
        await chat.say()
    elif where == "places":
        chat = Chat(settings, transit(), said(destination="Azrieli", time="now"))
        await chat.say()
    elif where == "choice":
        chat = await at_choice(settings)
    else:
        chat = await riding(settings)
    assert await chat.waiting_at() == where
    await chat.say(action=End(type="end", reason="fresh_start"))
    assert chat.ended and await chat.thread_exists() is False


async def test_arrived_before_riding_changes_nothing(settings):
    chat = await at_choice(settings)
    assert await chat.say(action=End(type="end", reason="arrived")) == []
    assert not chat.ended
    assert await chat.waiting_at() == "choice"


async def test_a_button_riding_doesnt_take_changes_nothing(settings):
    chat = await riding(settings)
    assert await chat.say(action=SetSort(type="set_sort", sort="fastest")) == []
    assert await chat.waiting_at() == "riding"


# --- gate 2: the live check before riding ----------------------------------------------

START = StartTrip(type="start_trip", option_id=FIRST)


async def test_gate_2_catchable_starts(settings):
    chat = await at_choice(settings)
    chat.transit.check = CATCHABLE
    events = await chat.say(action=START)
    assert events == [("trip_started", {"option_id": FIRST})]
    [(_, legs, _open)] = chat.transit.named("check_journey")
    assert legs[0]["trip_id"] == "T40"


async def test_gate_2_bus_gone_gives_fresh_options(settings):
    chat = await at_choice(settings)
    chat.transit.check = {"catchable": False}
    events = await chat.say(action=START)
    assert texts(events)[0] == say("start_gone", "en")
    assert "options" in names(events) and "trip_started" not in names(events)
    assert await chat.waiting_at() == "choice"


async def test_gate_2_refused_counts_as_gone(settings):
    chat = await at_choice(settings)
    chat.transit.check = TransitRefused("NOT_FOUND")
    events = await chat.say(action=START)
    assert texts(events)[0] == say("start_gone", "en")
    assert await chat.waiting_at() == "choice"


async def test_gate_2_transit_down_starts_as_planned(settings):
    chat = await at_choice(settings)
    chat.transit.check = TransitUnavailable("down")
    events = await chat.say(action=START)
    assert events == [
        ("text", {"text": say("start_as_planned", "en")}),
        ("trip_started", {"option_id": FIRST}),
    ]
    assert await chat.waiting_at() == "riding"


async def test_start_again_after_back_checks_again_and_restarts(settings):
    # The rider went back to the chat (nothing is sent) and taps "התחלה" again: the trip
    # screen must reopen, after a fresh live check. (Two taps at once are serialised by
    # the conversation's lock and blocked by the web's busy guard.)
    chat = await at_choice(settings)
    chat.transit.check = CATCHABLE
    await chat.say(action=START)
    again = await chat.say(action=START)
    assert again == [("trip_started", {"option_id": FIRST})]
    assert len(chat.transit.named("check_journey")) == 2
    assert await chat.waiting_at() == "riding"


async def test_start_while_riding_for_an_option_not_shown_says_start_old(settings):
    chat = await riding(settings)
    events = await chat.say(action=StartTrip(type="start_trip", option_id="nope"))
    assert texts(events) == [say("start_old", "en")]
    assert await chat.waiting_at() == "riding"


async def test_a_failed_turn_resumes_from_the_last_wait(settings):
    chat = await at_choice(settings)
    chat.transit.check = RuntimeError("our bug")
    with pytest.raises(RuntimeError):
        await chat.say(action=START)
    chat.transit.check = CATCHABLE
    assert await chat.say(action=START) == [("trip_started", {"option_id": FIRST})]
    assert await chat.waiting_at() == "riding"
