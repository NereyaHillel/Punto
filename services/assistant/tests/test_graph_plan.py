"""The second half of the path: plan, refine, and what to say when there is nothing."""

import pytest
from fakes import LATEST, Chat, FakeTransit, names, place, said, texts

from assistant.graph import ConfirmPlaces, SetSort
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
    at = f"2026-12-08T{leave}:00+02:00"
    return {
        "line": {"short_name": line, "line_ref": 1},
        "trip": {"id": f"T{line}", "service_date": "2026-12-08"},
        "board": {"code": 1, "name_he": "תחנה", "name_en": None, "time": at},
        "leave_at": at,
    }


def planned(*options, empty_reason=None, next_departure=None, walk_min=40) -> dict:
    return {
        "options": list(options),
        "walk_direct": {"walk_m": 3000, "walk_min": walk_min},
        "empty_reason": empty_reason,
        "next_departure": next_departure,
    }


TWO = planned(option("40", "14:10"), option("5", "14:25"))


async def confirmed(settings, *answers, plan=TWO, time="now") -> Chat:
    """A chat that has got as far as showing options."""
    transit = FakeTransit({"Azrieli": [place("Azrieli")], "Beach": [place("Beach")]}, plan)
    chat = Chat(settings, transit, said(destination="Azrieli", time=time), *answers)
    await chat.say()
    await chat.say(action=CONFIRM)
    return chat


def last_plan(chat: Chat) -> dict:
    return chat.transit.named("plan_trip")[-1][1]


async def test_confirm_then_plan(settings):
    chat = Chat(
        settings,
        FakeTransit({"Azrieli": [place("Azrieli")]}, TWO),
        said(destination="Azrieli", time="now"),
    )
    assert "confirm_places" in names(await chat.say())
    assert chat.transit.named("plan_trip") == []  # not before the rider confirms
    events = await chat.say(action=CONFIRM)
    assert names(events) == ["options", "text"]
    assert events[0][1] == {**TWO, "sort": "fastest", "time": "now", "time_type": "depart_at"}
    assert texts(events) == [say("options_many", "en", count=2, line="40", time="14:10")]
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
    assert texts(events) == [say("options_one", "en", line="40", time="14:10")]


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
    plans = len(chat.transit.named("plan_trip"))
    assert texts(await chat.say("take me to the beach")) == [say("ask_time", "en")]
    events = await chat.say("now")
    assert "confirm_places" in names(events)
    assert events[-1][1]["origin"][0]["name"] == "My location"  # the GPS, asked afresh
    assert len(chat.transit.named("plan_trip")) == plans


async def test_set_sort(settings):
    chat = await confirmed(settings)
    await chat.say(action=SetSort(type="set_sort", sort="least_walking"))
    assert last_plan(chat)["sort"] == "least_walking"
    assert len(chat.model.calls) == 1


async def test_set_sort_before_anything_asks(settings):
    chat = Chat(settings, FakeTransit(plan=TWO))
    events = await chat.say(action=SetSort(type="set_sort", sort="least_walking"))
    assert texts(events) == [say("ask_destination", "he")]  # no message yet: Hebrew
    assert chat.transit.calls == []


NEXT = {"line": {"short_name": "5"}, "leave_at": "2026-12-12T20:40:00+02:00"}


@pytest.mark.parametrize(
    ("result", "key", "values"),
    [
        (planned(empty_reason="walk_faster", walk_min=7), "walk_faster", {"minutes": 7}),
        (
            planned(empty_reason="no_service", next_departure=NEXT),
            "no_service",
            {"line": "5", "date": "12/12", "time": "20:40"},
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


TOO_FAR = TransitRefused("VALIDATION", "time must be between 2026-12-08T13:00 and ...")


async def test_refused_time_asks_again(settings):
    chat = await confirmed(settings, plan=TOO_FAR)
    chat.conversation.trip.time = "2027-01-30T08:00"
    events = await chat.say(action=SetSort(type="set_sort", sort="fastest"))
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
    plans = len(chat.transit.named("plan_trip"))
    events = await chat.say("so?")
    assert texts(events) == [say("ask_origin", "en")]
    assert len(chat.transit.named("plan_trip")) == plans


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
    events = await chat.say(action=CONFIRM.model_copy(update={"confirmation": old}))
    assert chat.transit.named("plan_trip") == []
    assert events[-1][0] == "confirm_places"  # the current map again
    assert [c["name"] for c in events[-1][1]["destination"]] == ["Beach"]
    await chat.say(action=CONFIRM)
    assert len(chat.transit.named("plan_trip")) == 1


async def test_double_tap_on_confirm_plans_the_same_places(settings):
    chat = await confirmed(settings)
    events = await chat.say(action=CONFIRM)
    assert names(events) == ["options", "text"]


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
    assert events[-1][1]["origin"] == [CONFIRM.origin.model_dump()]
