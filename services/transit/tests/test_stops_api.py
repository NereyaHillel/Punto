from urllib.parse import quote

import pytest
from test_problems import assert_problem


def get(client, query: str) -> dict:
    r = client.get(f"/v1/stops?{query}")
    assert r.status_code == 200, r.text
    return r.json()


def codes(client, query: str) -> list[int]:
    return [item["code"] for item in get(client, query)["items"]]


def q(text: str) -> str:
    return "q=" + quote(text)


def test_hebrew_partial(search_client):
    assert codes(search_client, q("עזריאלי")) == [21002]


def test_english_exact(search_client):
    assert codes(search_client, q("Azrieli")) == [21002]


def test_english_typo(search_client):
    assert codes(search_client, q("Azrielli")) == [21002]


def test_mixed_query(search_client):
    assert 21002 in codes(search_client, q("Azrieli עזריאלי"))


def test_case_and_spaces(search_client):
    assert codes(search_client, q("  AZRIELI ")) == codes(search_client, q("azrieli")) == [21002]


def test_code_exact(search_client):
    assert codes(search_client, q("21002")) == [21002]
    assert codes(search_client, q("99999")) == []


def test_result_fields(search_client):
    [item] = get(search_client, q("Azrieli"))["items"]
    assert item == {
        "code": 21002,
        "name_he": "קניון עזריאלי, תל אביב",
        "name_en": "Azrieli Mall, Tel Aviv",
        "city_he": "תל אביב יפו",
        "city_en": "Tel Aviv Yafo",
        "lat": 32.0745,
        "lon": 34.792,
        "platforms": 1,
    }


def test_same_name_two_cities_and_near(search_client):
    near_haifa = get(search_client, q("North Gate") + "&near=32.79,34.98")["items"]
    assert [(i["code"], i["city_en"]) for i in near_haifa] == [
        (21005, "Haifa"),
        (21003, "Tel Aviv Yafo"),
    ]
    near_ta = get(search_client, q("שער צפון") + "&near=32.08,34.79")["items"]
    assert [i["code"] for i in near_ta] == [21003, 21005]


def test_platforms_grouped(platforms_client):
    [item] = get(platforms_client, q("21003"))["items"]
    assert item["platforms"] == 2
    assert item["name_he"] == "שער צפון"  # from the lowest stop id (12)


def test_no_english_is_null(search_client):
    assert get(search_client, q("מסוף"))["items"][0]["name_en"] is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [("%%", []), ("__", []), ("'x'", []), ("a\\b", []), ("Azr%", [21002]), ("²³", [])],
)
def test_special_chars_are_text(search_client, text, expected):
    # No LIKE wildcards, no quoting, and Unicode digits are text, not a stop code.
    assert codes(search_client, q(text)) == expected


def test_limit(search_client):
    assert len(get(search_client, q("שער צפון") + "&limit=1")["items"]) == 1


@pytest.mark.parametrize(
    "query",
    [
        q("a"),
        q("x" * 101),
        q("ab") + "&bbox=34,31,35,32",
        "",
        "limit=5",
        q("ab") + "&limit=0",
        q("ab") + "&limit=51",
        q("ab") + "&near=1,2",
        q("ab") + "&near=x",
        q("ab") + "&limit=abc",
        q("ab\x00"),
        "bbox=34,31,35,32&near=32,34.8",
    ],
)
def test_validation(search_client, query):
    assert_problem(search_client.get(f"/v1/stops?{query}"), 422, "VALIDATION")


def test_bbox(search_client):
    assert set(codes(search_client, "bbox=34.78,32.06,34.80,32.081")) == {21001, 21002, 21003}


def test_bbox_edge_inclusive(search_client):
    assert 21001 in codes(search_client, "bbox=34.79,32.07,34.80,32.08")  # stop 10 on the corner


def test_bbox_truncated(search_client):
    body = get(search_client, "bbox=34.0,29.0,36.0,34.0&limit=2")
    assert len(body["items"]) == 2
    assert body["truncated"] is True
    assert get(search_client, "bbox=34.0,29.0,36.0,34.0")["truncated"] is False


@pytest.mark.parametrize(
    "bbox",
    ["35,31,34,32", "34,32,35,31", "10,31,11,32", "36.1,31,37,32", "34,31,35", "a,b,c,d"],
)
def test_bbox_validation(search_client, bbox):
    assert_problem(search_client.get(f"/v1/stops?bbox={bbox}"), 422, "VALIDATION")


@pytest.mark.parametrize(
    "bbox",
    [
        "33.5,31.5,34.9,32.5",  # zoomed out over the coast: west edge in the sea
        "34.78,32.06,34.80,34.5",  # north edge past Israel's rough bounds
        "30,20,40,40",  # whole region
    ],
)
def test_bbox_reaching_past_israel_is_clamped(search_client, bbox):
    # Ordinary map viewports cross the rough bounds; clamp them, don't reject them.
    assert 21002 in codes(search_client, f"bbox={bbox}")


def test_bbox_limit_validation(search_client):
    assert_problem(search_client.get("/v1/stops?bbox=34,31,35,32&limit=501"), 422, "VALIDATION")


def test_search_session_prefers_indexes(timetable_db):
    # Common words ("Central Station") match hundreds of stops; left alone, the planner
    # scans all 30k stops computing similarity (~250 ms) instead of using the trigram
    # indexes (~20 ms; measured on the real feed). Tiny test tables can't show the plan
    # difference, so this pins the session settings that cause it.
    import psycopg

    from transit.migrate import plain_url
    from transit.stop_search import SEARCH_SESSION

    with psycopg.connect(plain_url(timetable_db)) as conn:
        conn.execute(SEARCH_SESSION.replace(":t", "%(t)s"), {"t": "0.4"})
        assert conn.execute("show enable_seqscan").fetchone()[0] == "off"
        assert conn.execute("show pg_trgm.word_similarity_threshold").fetchone()[0] == "0.4"
        conn.rollback()
        assert conn.execute("show enable_seqscan").fetchone()[0] == "on"  # transaction-local
