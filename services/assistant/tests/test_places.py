"""What the model sees of the search results when it chooses a place, and the check of
what it answers (place-choice design)."""

import pytest

from assistant.places import (
    Pick,
    Result,
    ToChoose,
    checked,
    km,
    merged,
    model_input,
    results_of,
    schema,
)

TOWN = {"kind": "town", "name_he": "ברקת", "name_en": "Bareket", "lat": 32.015, "lon": 34.944,
        "stops": 12}  # fmt: skip
STOP = {"kind": "stop", "code": 39781, "name_he": "הגפן/סמטת הרימון", "name_en": None,
        "city_he": "ברקת", "city_en": "Bareket", "lat": 32.0168, "lon": 34.9457}  # fmt: skip
STREET = {"kind": "stop", "code": 35794, "name_he": "בגין/ברקת", "name_en": None,
          "city_he": "חולון", "city_en": "Holon", "lat": 32.0044, "lon": 34.7718}  # fmt: skip
PLACE = {"kind": "place", "name": "ברקת, מועצה אזורית חבל מודיעין, נפת פתח תקווה, ישראל",
         "category": "place/village", "lat": 32.0189, "lon": 34.9438}  # fmt: skip


def test_names():
    town, stop, place = results_of([TOWN, STOP, PLACE], "he")
    assert town == Result("town", "ברקת", None, None, 32.015, 34.944, None)
    assert stop.name == "הגפן/סמטת הרימון, ברקת" and stop.town == "ברקת"
    assert stop.stop_code == 39781
    assert place.name == "ברקת, מועצה אזורית חבל מודיעין"
    assert place.category == "place/village" and place.stop_code is None
    assert results_of([TOWN], "en")[0].name == "Bareket"


def test_a_town_already_in_the_stop_name_is_not_repeated():
    [stop] = results_of([{**STREET, "name_he": "חולון מרכז"}], "he")
    assert stop.name == "חולון מרכז"


def test_duplicates_once():
    assert len(results_of([STOP, dict(STOP), STREET], "he")) == 2


def test_km():
    assert km((32.0, 34.8), (32.0, 34.8)) == 0
    assert km((32.0, 34.8), (32.1, 34.8)) == pytest.approx(11.1, abs=0.1)


def test_model_input_numbers_results_and_distances():
    results = results_of([TOWN, STREET, PLACE], "he")
    sent = model_input(
        message="מברקת לשוהם",
        ends={"origin": ToChoose("ברקת", results), "destination": "המיקום שלי"},
        rider=(32.0, 34.8),
    )
    assert sent["message"] == "מברקת לשוהם"
    assert sent["destination"] == {"name": "המיקום שלי"}
    origin = sent["origin"]
    assert origin["text"] == "ברקת"
    assert [r["n"] for r in origin["results"]] == [0, 1, 2]
    assert origin["results"][0] == {
        "n": 0, "kind": "town", "name": "ברקת", "km_from_rider": 13.7,
    }  # fmt: skip
    assert origin["results"][1]["town"] == "חולון"
    assert origin["results"][2]["category"] == "place/village"
    assert "question" not in sent and "answer" not in sent


def test_model_input_without_rider_and_with_an_answer():
    sent = model_input(
        message="המושב",
        ends={"origin": ToChoose("ברקת", results_of([TOWN], "he"))},
        rider=None,
        question="איזה ברקת?",
        answer="המושב",
    )
    assert sent["origin"]["results"][0]["km_from_rider"] is None
    assert (sent["question"], sent["answer"]) == ("איזה ברקת?", "המושב")


ENDS = {"origin": results_of([TOWN, STREET], "he"), "destination": results_of([PLACE], "he")}


def check(raw, may_ask=True):
    return checked(raw, ENDS, may_ask=may_ask, max_chars=120)


def test_valid_choice_and_question():
    picks = check({"origin": {"choice": 1}, "destination": {"choice": None, "question": "איזה?"}})
    assert picks == {"origin": Pick(1, None), "destination": Pick(None, "איזה?")}


@pytest.mark.parametrize("choice", [2, -1, "1", None, True])
def test_out_of_range_choice_falls_back_to_first(choice):
    assert check({"origin": {"choice": choice}, "destination": {"choice": 0}})["origin"] == Pick(
        0, None
    )


@pytest.mark.parametrize("question", ["קו 5 או 6?", "א" * 121, "   ", 7])
def test_question_with_a_digit_or_too_long_falls_back(question):
    picks = check({"origin": {"choice": None, "question": question}})
    assert picks["origin"] == Pick(0, None)


def test_a_question_and_a_choice_together_take_the_choice():
    assert check({"origin": {"choice": 1, "question": "איזה?"}})["origin"] == Pick(1, None)


def test_question_not_allowed_on_second_call():
    picks = check({"origin": {"choice": None, "question": "איזה?"}}, may_ask=False)
    assert picks["origin"] == Pick(0, None)


def test_missing_or_extra_end():
    picks = check({"origin": "x", "elsewhere": {"choice": 0}})
    assert picks == {"origin": Pick(0, None), "destination": Pick(0, None)}


def test_schema():
    asking = schema(["origin", "destination"], may_ask=True)
    assert asking["required"] == ["origin", "destination"]
    assert asking["additionalProperties"] is False
    end = asking["properties"]["origin"]
    assert set(end["properties"]) == {"choice", "question"}
    assert end["additionalProperties"] is False
    picking = schema(["origin"], may_ask=False)
    assert set(picking["properties"]) == {"origin"}
    assert picking["properties"]["origin"]["properties"] == {"choice": {"type": "integer"}}
    assert picking["properties"]["origin"]["required"] == ["choice"]


def test_merged_keeps_order_and_drops_repeats():
    first = results_of([TOWN, STREET], "he")
    second = results_of([STREET, PLACE], "he")
    assert [r.kind for r in merged(first, second)] == ["town", "stop", "place"]
