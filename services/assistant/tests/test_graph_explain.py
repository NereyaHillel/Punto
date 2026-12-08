"""Questions about a shown bus: facts from transit, the model's words, the check."""

from dataclasses import replace

import pytest
from fakes import LATEST, Chat, FakeModel, FakeTransit, place, said, texts
from samples import BUS, PASSED, arrivals, reliability

from assistant.graph import ConfirmPlaces
from assistant.transit_tools import TransitRefused
from assistant.understand import ModelUnavailable
from assistant.words import say

pytestmark = pytest.mark.anyio

CONFIRM = ConfirmPlaces(
    type="confirm_places",
    confirmation=LATEST,
    origin={"name": "Home", "lat": 32.0741, "lon": 34.7922},
    destination={"name": "Azrieli", "lat": 32.0745, "lon": 34.792},
)


def option(line: str, trip: str, ref: int) -> dict:
    return {
        "line": {"short_name": line, "line_ref": ref},
        "trip": {"id": trip, "service_date": "2026-12-08"},
        "board": {
            "code": 21426,
            "name_he": "אלנבי",
            "name_en": "Allenby",
            "time": "2026-12-08T14:12:00+02:00",
        },
        "leave_at": "2026-12-08T14:05:00+02:00",
    }


PLAN = {
    "options": [option("40", "T1", 2444), option("5", "T2", 500), option("72", "T3", 700)],
    "walk_direct": {"walk_min": 30},
    "empty_reason": None,
    "next_departure": None,
}
GOOD = "Line 40 is orange: on time 62%, and green needs 70%."


async def shown(settings, *answers, lang="en", **kwargs) -> Chat:
    """A chat that has shown three options; `answers` follow."""
    transit = FakeTransit({"Azrieli": [place("Azrieli")]}, PLAN)
    transit.arrivals = arrivals(BUS)
    transit.reliability = reliability()
    first = said(destination="Azrieli", time="now", language=lang)
    chat = Chat(settings, transit)
    chat.model = FakeModel(first, *answers, **kwargs)
    await chat.say()
    await chat.say(action=CONFIRM)
    return chat


def why(lang="en", line=None):
    return said(intent="explain", language=lang, line=line)


async def test_explains(settings):
    chat = await shown(settings, why(), explanations=[GOOD])
    events = await chat.say("why orange?")
    assert events == [("text", {"text": GOOD})]
    assert chat.transit.calls[-2:] == [
        ("next_buses", 21426, 2444),
        ("stop_reliability", 2444, 21426, "2026-12-08T14:12:00+02:00"),
    ]
    [call] = chat.model.explain_calls
    assert (call["question"], call["lang"], call["problem"]) == ("why orange?", "en", None)
    assert call["facts"]["bus"]["colour"] == "orange"


@pytest.mark.parametrize(
    ("line", "selected", "expected"),
    [("5", "T3", 500), (None, "T3", 700), (None, None, 2444), (None, "gone", 2444)],
)
async def test_which_bus(settings, line, selected, expected):
    chat = await shown(settings, why(line=line), explanations=["It is on its way."])
    await chat.say("why?", selected=selected)
    assert chat.transit.named("next_buses")[-1][2] == expected


async def test_line_not_shown(settings):
    chat = await shown(settings, why(line="189"))
    events = await chat.say("is the 189 reliable?")
    assert texts(events) == [say("line_not_shown", "en", line="189")]
    assert chat.transit.named("next_buses") == []


async def test_before_any_options(settings):
    chat = Chat(settings, FakeTransit(), why())
    assert texts(await chat.say("why orange?")) == [say("plan_first", "en")]


async def test_invented_number_is_retried_then_replaced(settings):
    chat = await shown(settings, why(), explanations=["On time 85%.", "On time 90%."])
    [text] = texts(await chat.say("why?"))
    first, second = chat.model.explain_calls
    assert first["problem"] is None and "85" in second["problem"]
    assert text == " ".join(
        [
            say("explain_colour", "en", line="40", colour="orange"),
            say("explain_gps", "en", age=12, fresh=15),
            say("explain_on_time", "en", pct=62, green=70),
        ]
    )
    assert "85" not in text and "90" not in text


async def test_retry_succeeds(settings):
    chat = await shown(settings, why(), explanations=["On time 85%.", GOOD])
    assert texts(await chat.say("why?")) == [GOOD]


@pytest.mark.parametrize("lang", ["he", "en"])
async def test_model_unavailable_states_the_facts(settings, lang):
    chat = await shown(settings, why(lang), lang=lang, explanations=[ModelUnavailable("down")])
    [text] = texts(await chat.say("why?"))
    colour = say("colour_orange", lang)
    assert text.startswith(say("explain_colour", lang, line="40", colour=colour))
    assert "62%" in text
    assert len(chat.model.explain_calls) == 1


async def test_wrong_language_falls_back(settings):
    chat = await shown(settings, why("he"), lang="he", explanations=[GOOD, GOOD])
    [text] = texts(await chat.say("למה כתום?"))
    assert text != GOOD and "כתום" in text


NO_GPS = {**BUS, "gps_age_min": None, "delay_min": None, "on_time_pct": None, "colour": "red"}


async def test_fallback_without_data(settings):
    chat = await shown(settings, why(), explanations=[ModelUnavailable("down")])
    chat.transit.arrivals = arrivals(NO_GPS)
    chat.transit.reliability = reliability("calculating", None)
    [text] = texts(await chat.say("why?"))
    assert text == " ".join(
        [
            say("explain_colour", "en", line="40", colour="red"),
            say("explain_no_gps", "en"),
            say("explain_no_figures", "en"),
        ]
    )


LATER = {**BUS, "trip": {"id": "T9", "service_date": "2026-12-08"}}


@pytest.mark.parametrize("lang", ["he", "en"])
async def test_a_passed_bus_is_said_without_the_model(settings, lang):
    chat = await shown(settings, why(lang), lang=lang)
    chat.transit.arrivals = arrivals(LATER, passed=[PASSED])
    [text] = texts(await chat.say("will I make it?"))
    assert text == " ".join(
        [
            say("explain_passed", lang, line="40", time="13:59"),
            say("explain_next", lang, time="14:10"),
            say("explain_history", lang, pct=62),
        ]
    )
    assert chat.model.explain_calls == []  # no colour to explain: nothing to invent


async def test_a_bus_not_listed_yet_is_said_without_the_model(settings):
    chat = await shown(settings, why())
    chat.transit.arrivals = arrivals()
    chat.transit.reliability = reliability("calculating", None)
    [text] = texts(await chat.say("why orange?"))
    assert text == say("explain_not_yet", "en", line="40")
    assert chat.model.explain_calls == []


async def test_question_keeps_what_was_asked(settings):
    chat = await shown(settings, why(), explanations=[GOOD])
    chat.conversation.asked, chat.conversation.trip.time = "time", None
    await chat.say("why orange?")
    assert chat.conversation.asked == "time"
    assert chat.conversation.trip.destination_text == "Azrieli"
    assert len(chat.transit.named("plan_trip")) == 1


async def test_transit_refuses(settings):
    chat = await shown(settings, why())
    chat.transit.arrivals = TransitRefused("NOT_FOUND", "no stop")
    assert texts(await chat.say("why?")) == [say("plan_first", "en")]


async def test_a_passed_bus_by_estimate_only_is_not_claimed_gone(settings):
    chat = await shown(settings, why())
    chat.transit.arrivals = arrivals(passed=[{**PASSED, "seen_past": False}])
    chat.transit.reliability = reliability("calculating", None)
    [text] = texts(await chat.say("will I make it?"))
    assert text == say("explain_maybe_passed", "en", line="40", time="13:59")


async def test_the_open_card_wins_among_buses_of_the_named_line(settings):
    chat = await shown(settings, why(line="40"), explanations=["It is on its way."])
    chat.conversation.shown.append(replace(chat.conversation.shown[0], trip_id="T9", line_ref=9))
    await chat.say("why is the 40 orange?", selected="T9")
    assert chat.transit.named("next_buses")[-1][2] == 9
