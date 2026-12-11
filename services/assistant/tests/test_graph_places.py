"""Choosing each place (place-choice design): the model picks from the search results, or
asks once; the answer picks from the saved results plus its own search."""

import pytest
from fakes import HERE, LATEST, Chat, FakeTransit, names, said, texts
from samples import plan_v2

from assistant.graph import ConfirmPlaces
from assistant.understand import ModelUnavailable

pytestmark = pytest.mark.anyio

TOWN = {"kind": "town", "name_he": "ברקת", "name_en": "Bareket", "lat": 32.015, "lon": 34.944}
STREET = {"kind": "stop", "code": 35794, "name_he": "בגין/ברקת", "name_en": None,
          "city_he": "חולון", "city_en": "Holon", "lat": 32.0044, "lon": 34.7718}  # fmt: skip
VILLAGE = {"kind": "place", "name": "ברקת, מועצה אזורית חבל מודיעין, נפת פתח תקווה, ישראל",
           "category": "place/village", "lat": 32.0189, "lon": 34.9438}  # fmt: skip
MOSHAV = {"kind": "place", "name": "מושב ברקת, חבל מודיעין", "category": "place/village",
          "lat": 32.02, "lon": 34.945}  # fmt: skip
SHOHAM = {"kind": "town", "name_he": "שוהם", "name_en": "Shoham", "lat": 31.997, "lon": 34.946}
EVEN_SAPIR = {"kind": "stop", "code": 5861, "name_he": "אבן ספיר/שוהם", "name_en": None,
              "city_he": "אבן ספיר", "city_en": None, "lat": 31.7645, "lon": 35.1329}  # fmt: skip
PLACES = {"ברקת": [TOWN, STREET, VILLAGE], "שוהם": [SHOHAM, EVEN_SAPIR], "המושב": [MOSHAV]}
TRIP = said(language="he", origin="ברקת", destination="שוהם", time="now")


def tapped() -> ConfirmPlaces:
    """Confirm with a stop tapped on the map as the origin."""
    return ConfirmPlaces(
        type="confirm_places",
        confirmation=LATEST,
        origin={"name": "הגפן/סמטת הרימון", "lat": 32.0168, "lon": 34.9457, "stop_code": 39781},
        destination={"name": "שוהם", "lat": 31.997, "lon": 34.946},
    )


def chat_with(settings, *answers, choices=(), places=None) -> Chat:
    chat = Chat(settings, FakeTransit(places or PLACES, plan_v2()), *answers)
    chat.model.choices = list(choices)
    return chat


def card(events) -> dict:
    return next(data for name, data in events if name == "confirm_places")


def at(item: dict) -> tuple:
    return (item["lat"], item["lon"])


async def test_the_models_choices_are_on_the_card(settings):
    choice = {"origin": {"choice": 2, "question": None}, "destination": {"choice": 0}}
    chat = chat_with(settings, TRIP, choices=[choice])
    data = card(await chat.say("מברקת לשוהם"))
    [call] = chat.model.choose_calls
    assert call["may_ask"] is True
    assert call["context"]["message"] == "מברקת לשוהם"
    assert [r["kind"] for r in call["context"]["origin"]["results"]] == ["town", "stop", "place"]
    assert call["context"]["destination"]["text"] == "שוהם"
    assert data["origin"] == [{"name": "ברקת, מועצה אזורית חבל מודיעין", "lat": 32.0189,
                               "lon": 34.9438}]  # fmt: skip
    assert [d["name"] for d in data["destination"]] == ["שוהם"]


async def test_a_chosen_stop_carries_its_code(settings):
    chat = chat_with(settings, TRIP, choices=[{"origin": {"choice": 1}, "destination": {}}])
    data = card(await chat.say())
    assert data["origin"] == [{"name": "בגין/ברקת, חולון", "lat": 32.0044, "lon": 34.7718,
                               "stop_code": 35794}]  # fmt: skip


async def test_one_result_needs_no_model(settings):
    chat = chat_with(settings, said(destination="המושב", time="now"))
    data = card(await chat.say())
    assert chat.model.choose_calls == []
    assert data["destination"][0]["name"] == "מושב ברקת, חבל מודיעין"
    assert data["origin"][0] == {"name": "My location", "lat": HERE[0], "lon": HERE[1]}


async def test_the_rider_location_is_context_only(settings):
    chat = chat_with(settings, said(destination="ברקת", time="now"), choices=[{}])
    await chat.say()
    context = chat.model.choose_calls[0]["context"]
    assert context["origin"] == {"name": "My location"}
    assert context["destination"]["results"][0]["km_from_rider"] is not None


QUESTION = {"origin": {"choice": None, "question": "איזה ברקת?"}, "destination": {"choice": 0}}


async def test_a_question_keeps_the_other_end(settings):
    chat = chat_with(settings, TRIP, choices=[QUESTION])
    events = await chat.say()
    assert texts(events) == ["איזה ברקת?"]
    assert "confirm_places" not in names(events)
    conversation = chat.conversation
    assert conversation.asked == "origin"
    assert conversation.chosen["destination"].name == "שוהם"
    assert set(conversation.place_question) == {"origin"}


async def test_the_answer_picks_from_saved_and_new_results(settings):
    answer = said(intent="change_trip", language="he", origin="המושב")
    chat = chat_with(settings, TRIP, answer, choices=[QUESTION, {"origin": {"choice": 3}}])
    await chat.say("מברקת לשוהם")
    data = card(await chat.say("המושב"))
    assert chat.model.calls[1]["asked"] == "origin"
    second = chat.model.choose_calls[1]
    assert second["may_ask"] is False
    context = second["context"]
    assert (context["question"], context["answer"]) == ("איזה ברקת?", "המושב")
    assert context["origin"]["text"] == "ברקת"
    assert [r["name"] for r in context["origin"]["results"]][3] == "מושב ברקת, חבל מודיעין"
    assert context["destination"] == {"name": "שוהם"}  # kept, not chosen again
    assert data["origin"][0]["name"] == "מושב ברקת, חבל מודיעין"
    assert data["destination"][0]["name"] == "שוהם"
    searched = [c[1] for c in chat.transit.named("find_place")]
    assert searched == ["ברקת", "שוהם", "המושב"]
    assert chat.conversation.trip.origin_text == "ברקת"
    assert chat.conversation.place_question == {}


async def test_answer_search_empty_keeps_saved_results(settings):
    answer = said(intent="change_trip", language="he", origin="ההוא בחולון")
    chat = chat_with(settings, TRIP, answer, choices=[QUESTION, {"origin": {"choice": 1}}])
    await chat.say()
    data = card(await chat.say("ההוא בחולון"))
    assert len(chat.model.choose_calls[1]["context"]["origin"]["results"]) == 3
    assert data["origin"][0]["name"] == "בגין/ברקת, חולון"


async def test_a_second_question_is_not_asked(settings):
    answer = said(intent="change_trip", language="he", origin="לא יודע")
    again = {"origin": {"choice": None, "question": "שוב?"}}
    chat = chat_with(settings, TRIP, answer, choices=[QUESTION, again])
    await chat.say()
    data = card(await chat.say("לא יודע"))
    assert data["origin"][0]["name"] == "ברקת"  # the first result


async def test_both_questions_in_one_message(settings):
    both = {
        "origin": {"choice": None, "question": "איזה ברקת?"},
        "destination": {"choice": None, "question": "איזה שוהם?"},
    }
    chat = chat_with(settings, TRIP, choices=[both])
    assert texts(await chat.say()) == ["איזה ברקת? איזה שוהם?"]
    assert chat.conversation.asked == "origin"
    assert set(chat.conversation.place_question) == {"origin", "destination"}


async def test_a_new_destination_instead_of_an_answer_drops_the_question(settings):
    new_trip = said(language="he", destination="המושב", time="now")
    chat = chat_with(settings, TRIP, new_trip, choices=[QUESTION, {"origin": {"choice": 0}}])
    await chat.say()
    data = card(await chat.say("בעצם למושב"))
    assert chat.model.choose_calls[1]["may_ask"] is True  # a new choice, not an answer
    assert "question" not in chat.model.choose_calls[1]["context"]
    assert data["destination"][0]["name"] == "מושב ברקת, חבל מודיעין"
    assert chat.conversation.place_question == {}


async def test_off_topic_keeps_the_question(settings):
    chat = chat_with(settings, TRIP, said(intent="off_topic"), choices=[QUESTION])
    await chat.say()
    await chat.say("a joke?")
    assert set(chat.conversation.place_question) == {"origin"}
    assert chat.conversation.asked == "origin"


async def test_model_down_takes_first_results(settings):
    chat = chat_with(settings, TRIP, choices=[ModelUnavailable("down")])
    data = card(await chat.say())
    assert [data["origin"][0]["name"], data["destination"][0]["name"]] == ["ברקת", "שוהם"]


async def test_a_tapped_stop_reaches_plan_journey(settings):
    chat = chat_with(settings, TRIP, choices=[{}])
    await chat.say()
    await chat.say(action=tapped())
    [(_, args)] = chat.transit.named("plan_journey")
    assert args["origin"] == {"lat": 32.0168, "lon": 34.9457, "stop_code": 39781}
    assert args["destination"] == {"lat": 31.997, "lon": 34.946}
    assert chat.conversation.chosen == {}


async def test_a_dragged_pin_sends_no_stop_code(settings):
    chat = chat_with(settings, TRIP, choices=[{}])
    await chat.say()
    dragged = ConfirmPlaces(
        type="confirm_places",
        confirmation=LATEST,
        origin={"name": "על המפה", "lat": 32.01, "lon": 34.94},
        destination={"name": "שוהם", "lat": 31.997, "lon": 34.946},
    )
    await chat.say(action=dragged)
    [(_, args)] = chat.transit.named("plan_journey")
    assert args["origin"] == {"lat": 32.01, "lon": 34.94}


async def test_a_confirmed_place_is_not_chosen_again(settings):
    later = said(intent="change_trip", language="he", time="2026-12-08T20:00")
    chat = chat_with(settings, TRIP, later, choices=[{}])
    await chat.say()
    await chat.say(action=tapped())
    events = await chat.say("בשמונה בערב")
    assert len(chat.model.choose_calls) == 1
    assert "confirm_places" not in names(events)


BOTH = {
    "origin": {"choice": None, "question": "איזה ברקת?"},
    "destination": {"choice": None, "question": "איזה שוהם?"},
}


async def test_one_reply_answers_only_the_end_it_names(settings):
    answer = said(intent="change_trip", language="he", origin="המושב")
    chat = chat_with(settings, TRIP, answer, choices=[BOTH, {}])
    await chat.say()
    await chat.say("המושב")
    assert [c[1] for c in chat.transit.named("find_place")].count("המושב") == 1
    context = chat.model.choose_calls[1]["context"]
    assert len(context["origin"]["results"]) == 4  # saved + the answer's
    assert len(context["destination"]["results"]) == 2  # saved only


async def test_a_bare_reply_answers_the_first_asked_end(settings):
    chat = chat_with(settings, TRIP, said(intent="change_trip", language="he"), choices=[BOTH, {}])
    await chat.say()
    await chat.say("המושב")
    assert [c[1] for c in chat.transit.named("find_place")].count("המושב") == 1
    context = chat.model.choose_calls[1]["context"]
    assert (len(context["origin"]["results"]), len(context["destination"]["results"])) == (4, 2)


async def test_a_reply_with_no_place_is_not_an_answer(settings):
    later = said(intent="change_trip", language="he", time="2026-12-08T20:00")
    chat = chat_with(settings, TRIP, later, choices=[QUESTION, QUESTION])
    await chat.say()
    events = await chat.say("בשמונה בערב")
    searched = [c[1] for c in chat.transit.named("find_place")]
    assert "בשמונה בערב" not in searched
    second = chat.model.choose_calls[1]
    assert second["may_ask"] is True and "question" not in second["context"]
    assert texts(events) == ["איזה ברקת?"]  # still open: asked again
    assert chat.conversation.trip.time == "2026-12-08T20:00"
