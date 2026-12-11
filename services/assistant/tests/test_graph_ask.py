"""The first half of the path: understand, ask for what is missing, confirm places."""

import pytest
from fakes import HERE, Chat, FakeTransit, names, place, said, stop, texts

from assistant.words import say

pytestmark = pytest.mark.anyio

AZRIELI = [stop("קניון עזריאלי", "Azrieli Mall"), place("Azrieli Center")]
DIZENGOFF = [stop("דיזנגוף סנטר")]


def transit(**places) -> FakeTransit:
    return FakeTransit({"Azrieli": AZRIELI, "Dizengoff": DIZENGOFF, **places})


async def test_missing_time_asks(settings):
    chat = Chat(settings, transit(), said(destination="Azrieli"))
    assert await chat.say() == [("text", {"text": say("ask_time", "en")})]
    assert chat.conversation.asked == "time"
    assert chat.transit.calls == []


async def test_missing_destination_is_asked_first(settings):
    chat = Chat(settings, transit(), said())
    assert texts(await chat.say()) == [say("ask_destination", "en")]


async def test_origin_answer_fills_the_origin(settings):
    chat = Chat(
        settings,
        transit(),
        said(destination="Azrieli", time="now"),
        said(intent="change_trip", origin="Dizengoff"),
        location=None,
    )
    assert texts(await chat.say()) == [say("ask_origin", "en")]
    events = await chat.say("Dizengoff")
    assert chat.model.calls[1]["asked"] == "origin"
    trip = chat.conversation.trip
    assert (trip.origin_text, trip.destination_text) == ("Dizengoff", "Azrieli")
    assert names(events) == ["text", "confirm_places"]


async def test_confirm_places(settings):
    many = [place(f"Azrieli {i}") for i in range(8)]
    chat = Chat(settings, transit(Azrieli=many), said(destination="Azrieli", time="now"))
    events = await chat.say()
    assert texts(events) == [say("confirm", "en")]
    data = events[1][1]
    assert data["origin"] == [{"name": "My location", "lat": HERE[0], "lon": HERE[1]}]
    assert [c["name"] for c in data["destination"]] == ["Azrieli 0"]  # the model's pick only
    assert chat.transit.calls == [("find_place", "Azrieli", "en", HERE)]


async def test_named_origin_is_searched_too(settings):
    answer = said(origin="Dizengoff", destination="Azrieli", time="now")
    chat = Chat(settings, transit(), answer)
    await chat.say()
    assert [c[1] for c in chat.transit.named("find_place")] == ["Dizengoff", "Azrieli"]
    assert chat.transit.named("plan_journey") == []


@pytest.mark.parametrize(("lang", "expected"), [("he", "קניון עזריאלי"), ("en", "Azrieli Mall")])
async def test_replies_in_the_riders_language(settings, lang, expected):
    answer = said(language=lang, destination="Azrieli", time="now")
    chat = Chat(settings, transit(), answer)
    events = await chat.say()
    assert texts(events) == [say("confirm", lang)]
    assert events[1][1]["destination"][0]["name"] == expected
    assert events[1][1]["origin"][0]["name"] == say("my_location", lang)
    assert chat.transit.calls[0][2] == lang


async def test_english_falls_back_to_the_hebrew_stop_name(settings):
    chat = Chat(settings, transit(), said(destination="Dizengoff", time="now"))
    events = await chat.say()
    assert events[1][1]["destination"][0]["name"] == "דיזנגוף סנטר"


async def test_language_switches_and_no_words_keeps_it(settings):
    chat = Chat(
        settings,
        transit(),
        said(language="en"),
        said(language="he", destination="Azrieli"),
        said(language=None, intent="change_trip", time="2026-12-08T20:30"),
    )
    assert texts(await chat.say()) == [say("ask_destination", "en")]
    assert texts(await chat.say()) == [say("ask_time", "he")]
    assert texts(await chat.say("20:30")) == [say("confirm", "he")]


@pytest.mark.parametrize("lang", ["he", "en"])
async def test_off_topic_keeps_the_trip(settings, lang):
    chat = Chat(
        settings,
        transit(),
        said(destination="Azrieli"),
        said(intent="off_topic", language=lang),
    )
    await chat.say()
    assert texts(await chat.say("a joke?")) == [say("off_topic", lang)]
    assert chat.conversation.trip.destination_text == "Azrieli"
    assert chat.conversation.asked == "time"  # still waiting for it


@pytest.mark.parametrize("found", [[], "refused"])
async def test_place_not_found(settings, found):
    from assistant.transit_tools import TransitRefused

    items = TransitRefused("VALIDATION") if found == "refused" else found
    chat = Chat(settings, transit(Nowhere=items), said(destination="Nowhere", time="now"))
    events = await chat.say()
    assert events == [("text", {"text": say("not_found", "en", place="Nowhere")})]
    assert chat.conversation.asked == "destination"
    assert chat.conversation.trip.destination_text is None


async def test_gps_outside_israel(settings):
    fake = transit()
    fake.refuse_near = True
    chat = Chat(settings, fake, said(destination="Azrieli", time="now"), location=(48.8, 2.3))
    assert "confirm_places" in names(await chat.say())
    assert [c[3] for c in fake.named("find_place")] == [(48.8, 2.3), None]
