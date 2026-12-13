"""transit's search results as the model sees them."""

import pytest

from assistant.places import Result, km, results_of, shown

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


def test_shown_to_the_model_without_coordinates():
    _, stop, place = results_of([TOWN, STOP, PLACE], "he")
    assert shown("p1", stop, (32.0168, 34.9457)) == {
        "place": "p1",
        "kind": "stop",
        "name": "הגפן/סמטת הרימון, ברקת",
        "town": "ברקת",
        "km_from_rider": 0.0,
    }
    assert shown("p2", place, None) == {
        "place": "p2",
        "kind": "place",
        "name": "ברקת, מועצה אזורית חבל מודיעין",
        "category": "place/village",
    }
