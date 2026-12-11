import json
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
import respx
from test_problems import assert_problem

from transit.settings import Settings

NOMINATIM = Settings(_env_file=None).nominatim_url + "/search"
FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "nominatim" / "search__azrieli.json").read_text("utf-8")
)


@pytest.fixture
def nominatim():
    with respx.mock(assert_all_called=False) as mock:
        yield mock.get(NOMINATIM)


def places(client, text: str, extra: str = "") -> dict:
    r = client.get(f"/v1/places?q={quote(text)}{extra}")
    assert r.status_code == 200, r.text
    return r.json()


def test_stops_then_places(search_client, nominatim):
    nominatim.respond(200, json=FIXTURE)
    body = places(search_client, "Azrieli")
    kinds = [i["kind"] for i in body["items"]]
    assert kinds == ["stop", "place", "place"]
    assert body["items"][0]["code"] == 21002
    assert body["items"][1] == {
        "kind": "place",
        "name": FIXTURE[0]["display_name"],
        "category": "shop/mall",
        "lat": 32.789659,
        "lon": 34.9650131,
    }
    assert body["places_unavailable"] is False


def test_nominatim_down_gives_stops_only(search_client, nominatim):
    nominatim.respond(500)
    body = places(search_client, "Azrieli")
    assert body["places_unavailable"] is True
    assert [i["kind"] for i in body["items"]] == ["stop"]


def test_nominatim_timeout_gives_stops_only(search_client, nominatim):
    nominatim.mock(side_effect=httpx.ReadTimeout("slow"))
    assert places(search_client, "Azrieli")["places_unavailable"] is True


def test_nominatim_failure_logged(search_client, nominatim, caplog):
    nominatim.respond(503)
    with caplog.at_level("WARNING", logger="transit.api"):
        places(search_client, "Azrieli")
    assert "Nominatim unavailable" in caplog.text and "503" in caplog.text


def test_stop_code_skips_nominatim(search_client, nominatim):
    nominatim.respond(200, json=FIXTURE)
    body = places(search_client, "21002")
    assert [i["code"] for i in body["items"]] == [21002]
    assert body["places_unavailable"] is False
    assert not nominatim.called


def test_near_passed_to_stops(search_client, nominatim):
    nominatim.respond(200, json=[])
    items = places(search_client, "North Gate", "&near=32.79,34.98")["items"]
    assert [i["code"] for i in items] == [21005, 21003]


@pytest.mark.parametrize("query", ["q=a", "", "q=ab&near=1,2", "q=ab%00"])
def test_validation(search_client, query):
    assert_problem(search_client.get(f"/v1/places?{query}"), 422, "VALIDATION")


def test_lang_reaches_the_address_search(search_client, nominatim):
    nominatim.respond(200, json=FIXTURE)
    places(search_client, "Azrieli", "&lang=en")
    assert nominatim.calls.last.request.url.params["accept-language"] == "en,he"


def test_unknown_lang(search_client, nominatim):
    assert_problem(search_client.get("/v1/places?q=Azrieli&lang=fr"), 422, "VALIDATION")


def expected_town(db_url: str, name: str) -> tuple:
    """A town's point is the average of its stops' rows; `stops` counts its sign codes."""
    import psycopg

    from transit.migrate import plain_url

    with psycopg.connect(plain_url(db_url)) as conn:
        return conn.execute(
            "SELECT avg(lat), avg(lon), count(DISTINCT code) FROM gtfs.stops WHERE city_he = %s",
            (name,),
        ).fetchone()


def test_a_town_comes_first(search_client, timetable_db, nominatim):
    nominatim.respond(200, json=FIXTURE)
    items = places(search_client, "חיפה")["items"]
    assert items[0]["kind"] == "town"
    assert items[0]["name_he"] == "חיפה"
    lat, lon, stops = expected_town(timetable_db, "חיפה")
    assert items[0]["lat"] == pytest.approx(lat)
    assert items[0]["lon"] == pytest.approx(lon)
    assert items[0]["stops"] == stops
    assert [i["kind"] for i in items[1:]] == [i["kind"] for i in items[1:] if i["kind"] != "town"]


def test_towns_are_at_most_place_towns(search_client, nominatim):
    nominatim.respond(200, json=[])
    state = search_client.app.state
    state.settings = state.settings.model_copy(update={"place_towns": 0})
    assert all(i["kind"] != "town" for i in places(search_client, "חיפה")["items"])


def test_a_stop_code_gives_no_town(search_client, nominatim):
    assert all(i["kind"] != "town" for i in places(search_client, "21004")["items"])


def test_no_matching_town_changes_nothing(search_client, nominatim):
    nominatim.respond(200, json=FIXTURE)
    assert [i["kind"] for i in places(search_client, "Azrieli")["items"]] == [
        "stop",
        "place",
        "place",
    ]
