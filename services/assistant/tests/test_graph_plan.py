"""The second half of the path: plan, refine, and what to say when there is nothing."""

import pytest
from fakes import LATEST, Chat, FakeTransit, names, place, said, texts
from samples import journey as a_journey
from samples import leg, plan_v2

from assistant.graph import ByBus, ConfirmPlaces, Replan, SetSort, StartTrip
from assistant.transit_tools import TransitRefused
from assistant.words import say

pytestmark = pytest.mark.anyio

CONFIRM = ConfirmPlaces(
    type="confirm_places",
    confirmation=LATEST,
    origin={"name": "Home", "lat": 32.0741, "lon": 34.7922},
    destination={"name": "Azrieli", "lat": 32.0745, "lon": 34.792},
)


def option(line: str, leave: str) -> dict:
    """A one-bus journey on line `line`, leaving at `leave`."""
    at = f"2026-12-08T{leave}:00+02:00"
    return a_journey(
        leg(line, f"T{line}", (1, "תחנה", 0), (2, "יעד", 3), time=at, line_ref=1),
        leave=at,
    )


def planned(*options, empty_reason=None, next_departure=None, walk_min=40, suggested=False):
    return plan_v2(
        *options,
        walk_min=walk_min,
        walk_suggested=suggested,
        empty_reason=empty_reason,
        next_departure=next_departure,
    )


TWO = planned(option("40", "14:10"), option("5", "14:25"))


async def confirmed(settings, *answers, plan=TWO, time="now") -> Chat:
    """A chat that has got as far as showing options."""
    transit = FakeTransit({"Azrieli": [place("Azrieli")], "Beach": [place("Beach")]}, plan)
    chat = Chat(settings, transit, said(destination="Azrieli", time=time), *answers)
    await chat.say()
    await chat.say(action=CONFIRM)
    return chat


def last_plan(chat: Chat) -> dict:
    return chat.transit.named("plan_journey")[-1][1]


async def test_confirm_then_plan(settings):
    chat = Chat(
        settings,
        FakeTransit({"Azrieli": [place("Azrieli")]}, TWO),
        said(destination="Azrieli", time="now"),
    )
    assert "confirm_places" in names(await chat.say())
    assert chat.transit.named("plan_journey") == []  # not before the rider confirms
    events = await chat.say(action=CONFIRM)
    assert names(events) == ["options", "text"]
    assert events[0][1] == {
        **TWO,
        "sort": "fastest",
        "time": "now",
        "time_type": "depart_at",
        "walk_line": 40,
    }
    assert texts(events) == [say("options_many", "en", count=2, lines="line 40", time="14:10")]
    assert last_plan(chat) == {
        "origin": {"lat": 32.0741, "lon": 34.7922},
        "destination": {"lat": 32.0745, "lon": 34.792},
        "time": None,
        "time_type": "depart_at",
        "sort": "fastest",
        "walk_radius_m": None,
    }
    assert len(chat.model.calls) == 1  # the button needed no model


async def test_one_option(settings):
    chat = await confirmed(settings, plan=planned(option("40", "14:10")))
    events = await chat.say(action=SetSort(type="set_sort", sort="fastest"))
    assert texts(events) == [say("options_one", "en", lines="line 40", time="14:10")]


async def test_less_walking_then_fastest(settings):
    chat = await confirmed(
        settings,
        said(intent="change_trip", change="less_walking"),
        said(intent="change_trip", change="fastest"),
    )
    searches = len(chat.transit.named("find_place"))
    await chat.say("less walking")
    assert last_plan(chat)["sort"] == "least_walking"
    assert len(chat.transit.named("find_place")) == searches
    await chat.say("fastest please")
    assert last_plan(chat)["sort"] == "fastest"


async def test_later(settings):
    chat = await confirmed(settings, said(intent="change_trip", change="later"))
    await chat.say("later")
    assert (last_plan(chat)["time"], last_plan(chat)["time_type"]) == (
        "2026-12-08T14:26",
        "depart_at",
    )


async def test_more_walking(settings):
    chat = await confirmed(settings, said(intent="change_trip", change="more_walking"))
    await chat.say("I can walk more")
    assert last_plan(chat)["walk_radius_m"] == 1000


async def test_new_time_replans_without_confirming(settings):
    chat = await confirmed(
        settings,
        said(intent="change_trip", time="2026-12-09T08:30", time_type="arrive_by"),
    )
    events = await chat.say("be there by 8:30 tomorrow")
    assert names(events) == ["options", "text"]
    assert (last_plan(chat)["time"], last_plan(chat)["time_type"]) == (
        "2026-12-09T08:30",
        "arrive_by",
    )


async def test_now_is_never_arrive_by(settings):
    chat = await confirmed(settings, said(intent="change_trip", time="now", time_type="arrive_by"))
    await chat.say("now")
    assert (last_plan(chat)["time"], last_plan(chat)["time_type"]) == (None, "depart_at")


async def test_new_destination_confirms_again(settings):
    chat = await confirmed(
        settings,
        said(destination="Beach"),
        said(intent="change_trip", time="now"),
    )
    plans = len(chat.transit.named("plan_journey"))
    assert texts(await chat.say("take me to the beach")) == [say("ask_time", "en")]
    events = await chat.say("now")
    assert "confirm_places" in names(events)
    assert events[-1][1]["origin"][0]["name"] == "My location"  # the GPS, asked afresh
    assert len(chat.transit.named("plan_journey")) == plans


async def test_set_sort(settings):
    chat = await confirmed(settings)
    await chat.say(action=SetSort(type="set_sort", sort="least_walking"))
    assert last_plan(chat)["sort"] == "least_walking"
    assert len(chat.model.calls) == 1


async def test_set_sort_before_anything_does_nothing(settings):
    chat = Chat(settings, FakeTransit(plan=TWO))
    # A button the first wait doesn't take (the chat-graph design): nothing happens.
    assert await chat.say(action=SetSort(type="set_sort", sort="least_walking")) == []
    assert chat.transit.calls == []


NEXT = option("5", "20:40") | {"leave_at": "2026-12-12T20:40:00+02:00"}


@pytest.mark.parametrize(
    ("result", "key", "values"),
    [
        (
            planned(empty_reason="no_service", next_departure=NEXT),
            "no_service",
            {"lines": "line 5", "date": "12/12", "time": "20:40"},
        ),
        (planned(empty_reason="no_service"), "no_route", {}),
        (planned(empty_reason="no_route"), "no_route", {}),
        (planned(empty_reason="no_stops_near_origin"), "no_route", {}),
        (planned(empty_reason="no_stops_near_destination"), "no_route", {}),
    ],
)
async def test_nothing_to_offer(settings, result, key, values):
    chat = await confirmed(settings, plan=result)
    events = await chat.say(action=SetSort(type="set_sort", sort="fastest"))
    assert names(events) == ["options", "text"]
    assert texts(events) == [say(key, "en", **values)]


async def test_no_service_shows_the_next_journey_as_a_card(settings):
    chat = await confirmed(settings, plan=planned(empty_reason="no_service", next_departure=NEXT))
    events = await chat.say(action=SetSort(type="set_sort", sort="fastest"))
    assert events[0][1]["options"] == [NEXT]
    assert [j.id for j in chat.conversation.shown] == [NEXT["id"]]


async def test_plan_emits_journeys_with_walk_line(settings):
    chat = await confirmed(settings, plan=planned(a_journey(), walk_min=32))
    events = await chat.say(action=SetSort(type="set_sort", sort="fastest"))
    assert events[0][1]["walk_line"] == 32 and events[0][1]["options"][0]["legs"]
    assert texts(events) == [
        say("options_one", "en", lines="line 173, then line 444", time="12:31")
    ]
    assert [g.line for g in chat.conversation.shown[0].legs] == ["173", "444"]


async def test_long_walk_has_no_walk_line(settings):
    chat = await confirmed(settings, plan=planned(a_journey(), walk_min=75))
    events = await chat.say(action=SetSort(type="set_sort", sort="fastest"))
    assert events[0][1]["walk_line"] is None


SHORT = planned(option("40", "14:10"), walk_min=8, suggested=True)


async def test_short_walk_is_suggested_without_cards(settings):
    transit = FakeTransit({"Azrieli": [place("Azrieli")]}, SHORT)
    chat = Chat(settings, transit, said(destination="Azrieli", time="now"))
    await chat.say()
    events = await chat.say(action=CONFIRM)
    assert names(events) == ["text", "walk_suggestion"]
    assert texts(events) == [say("walk_only", "en", minutes=8)]
    assert events[1][1] == {"walk_min": 8}
    assert chat.conversation.shown == []
    again = await chat.say(action=SetSort(type="set_sort", sort="fastest"))
    assert "options" in names(again)  # suggested once per trip, never again


async def test_by_bus_action_shows_the_cards(settings):
    chat = await confirmed(settings, plan=SHORT)
    events = await chat.say(action=ByBus(type="by_bus"))
    assert names(events) == ["text", "options", "text"]
    assert texts(events)[0] == say("by_bus_ok", "en")
    assert len(chat.model.calls) == 1  # a button: no model


async def test_by_bus_message_shows_the_cards(settings):
    chat = await confirmed(settings, said(intent="change_trip", change="by_bus"), plan=SHORT)
    events = await chat.say("I'd rather take the bus")
    assert "options" in names(events) and texts(events)[0] == say("by_bus_ok", "en")
    assert chat.conversation.trip.prefers_bus


async def test_the_bus_stays_preferred_for_this_trip(settings):
    chat = await confirmed(settings, said(intent="change_trip", change="less_walking"), plan=SHORT)
    chat.conversation.trip.prefers_bus = True
    events = await chat.say("less walking")
    assert "options" in names(events) and say("by_bus_ok", "en") not in texts(events)


async def test_by_bus_without_buses(settings):
    nothing = planned(empty_reason="no_route", walk_min=8, suggested=True)
    chat = await confirmed(settings, plan=nothing)
    events = await chat.say(action=ByBus(type="by_bus"))
    assert texts(events) == [
        say("by_bus_ok", "en"),
        say("no_route", "en"),
        say("walk_too", "en", minutes=8),
    ]
    assert "walk_suggestion" not in names(events)


async def test_screenshot_conversation_never_repeats(settings):
    # Barkat -> Shoham, 2026-12-09: walking was the only answer to every message.
    chat = await confirmed(
        settings,
        said(intent="explain"),  # "מתי האוטובוס הבא?"
        said(intent="plan_trip", destination="Azrieli"),  # "האוטובוס לשוהם": the same place
        said(intent="change_trip", change="by_bus"),  # "לא רוצה ללכת"
        plan=SHORT,
    )
    walk = say("walk_only", "en", minutes=8)
    for message in ("מתי האוטובוס הבא?", "האוטובוס לשוהם", "לא רוצה ללכת"):
        events = await chat.say(message)
        assert walk not in texts(events), message  # walking is never the answer again
        assert "options" in names(events), message


async def test_new_destination_forgets_prefers_bus(settings):
    chat = await confirmed(settings, said(destination="Beach"), plan=SHORT)
    chat.conversation.trip.prefers_bus = True
    await chat.say("take me to the beach")
    assert chat.conversation.trip.prefers_bus is False


TOO_FAR = TransitRefused("VALIDATION", "time must be between 2026-12-08T13:00 and ...")


async def test_refused_time_asks_again(settings):
    transit = FakeTransit({"Azrieli": [place("Azrieli")]}, TOO_FAR)
    chat = Chat(settings, transit, said(destination="Azrieli", time="2027-01-30T08:00"))
    await chat.say()
    events = await chat.say(action=CONFIRM)
    assert texts(events) == [say("cant_plan", "en"), say("ask_time", "en")]
    assert chat.conversation.trip.time is None
    assert chat.conversation.asked == "time"
    assert chat.conversation.trip.destination is not None  # the places are fine


@pytest.mark.parametrize("end", ["origin", "destination"])
async def test_refused_place_asks_for_that_place(settings, end):
    refusal = TransitRefused("VALIDATION", f"{end} must be inside Israel")
    chat = await confirmed(settings, plan=refusal)
    trip = chat.conversation.trip
    assert getattr(trip, end) is None and getattr(trip, f"{end}_text") is None
    assert chat.conversation.asked == end
    assert trip.time == "now"  # not lost


async def test_gps_outside_israel_is_not_offered_again(settings):
    refusal = TransitRefused("VALIDATION", "origin must be inside Israel")
    chat = await confirmed(settings, said(intent="change_trip"), plan=refusal)
    plans = len(chat.transit.named("plan_journey"))
    events = await chat.say("so?")
    assert texts(events) == [say("ask_origin", "en")]
    assert len(chat.transit.named("plan_journey")) == plans


async def test_an_old_confirm_button_does_not_plan_the_old_places(settings):
    chat = Chat(
        settings,
        FakeTransit({"Azrieli": [place("Azrieli")], "Beach": [place("Beach", 32.9, 35.0)]}, TWO),
        said(destination="Azrieli", time="now"),
        said(intent="change_trip", destination="Beach"),
    )
    old = (await chat.say())[1][1]["confirmation"]
    new = (await chat.say("actually the beach"))[1][1]["confirmation"]
    assert old != new
    # An old card's button is not approval (gate 1): nothing changes.
    assert await chat.say(action=CONFIRM.model_copy(update={"confirmation": old})) == []
    assert chat.transit.named("plan_journey") == []
    await chat.say(action=CONFIRM)
    assert len(chat.transit.named("plan_journey")) == 1


async def test_double_tap_on_confirm_plans_once(settings):
    chat = await confirmed(settings)
    assert await chat.say(action=CONFIRM) == []  # the gate has been passed already
    assert len(chat.transit.named("plan_journey")) == 1


async def test_a_new_trip_uses_where_the_rider_is_now(settings):
    chat = await confirmed(settings, said(destination="Beach", time="now"))
    chat.location = (32.8, 35.0)  # the rider has moved
    events = await chat.say("take me to the beach now")
    assert events[-1][1]["origin"] == [{"name": "My location", "lat": 32.8, "lon": 35.0}]


async def test_a_named_origin_is_kept_for_the_next_trip(settings):
    transit = FakeTransit(
        {"Home": [place("Home")], "Azrieli": [place("Azrieli")], "Beach": [place("Beach")]}, TWO
    )
    chat = Chat(
        settings,
        transit,
        said(origin="Home", destination="Azrieli", time="now"),
        said(destination="Beach", time="now"),
    )
    await chat.say()
    await chat.say(action=CONFIRM)
    events = await chat.say("now the beach")
    assert events[-1][1]["origin"] == [CONFIRM.origin.model_dump(exclude_none=True)]


async def test_by_bus_with_only_a_later_bus_still_says_the_walk(settings):
    nothing_now = planned(
        empty_reason="no_service", next_departure=NEXT, walk_min=8, suggested=True
    )
    chat = await confirmed(settings, plan=nothing_now)
    events = await chat.say(action=ByBus(type="by_bus"))
    assert texts(events)[-1] == say("walk_too", "en", minutes=8)
    assert events[1][1]["options"] == [NEXT]  # the later bus is still a card


REPLAN = Replan(type="replan")


async def start(chat: Chat) -> None:
    """Tap "התחלה" on the first card shown: the chat is then riding."""
    first = chat.conversation.shown[0].id
    chat.transit.check = {"catchable": True}
    assert "trip_started" in names(
        await chat.say(action=StartTrip(type="start_trip", option_id=first))
    )


async def test_replan_from_gps(settings):
    chat = await confirmed(settings, time="2026-12-08T16:00")
    await start(chat)
    chat.location = (32.08, 34.78)  # the rider missed the bus somewhere else
    events = await chat.say(action=REPLAN)
    assert names(events) == ["text", "options", "text"]
    assert texts(events)[0] == say("replan_ok", "en")
    sent = last_plan(chat)
    assert sent["origin"] == {"lat": 32.08, "lon": 34.78}
    assert sent["destination"] == {"lat": 32.0745, "lon": 34.792}
    assert (sent["time"], sent["time_type"]) == (None, "depart_at")
    assert chat.conversation.trip.origin.name == "My location"
    assert len(chat.model.calls) == 1  # a button: no model


async def test_replan_without_gps_keeps_origin(settings):
    chat = await confirmed(settings)
    chat.location = None
    await chat.say(action=SetSort(type="set_sort", sort="least_walking"))
    await start(chat)
    events = await chat.say(action=REPLAN)
    assert "confirm_places" not in names(events)
    sent = last_plan(chat)
    assert sent["origin"] == {"lat": 32.0741, "lon": 34.7922}
    assert sent["sort"] == "least_walking"
    # Not "from where you are": we don't know where that is.
    assert texts(events)[0] == say("replan_same_origin", "en")


async def test_replan_never_suggests_walking(settings):
    chat = await confirmed(settings, plan=SHORT, time="now")
    await chat.say(action=ByBus(type="by_bus"))  # past the walking suggestion
    await start(chat)
    chat.conversation.trip.walk_offered = False
    events = await chat.say(action=REPLAN)
    assert "options" in names(events) and "walk_suggestion" not in names(events)
