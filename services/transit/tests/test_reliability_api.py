"""GET /v1/reliability on the planner fixture with a fake Stride history. The clock is
Monday 2026-12-07 07:30; the sample is ten weekday buses at 09:20, 6 within 5 min."""

import pytest
from test_problems import assert_problem

URL = "/v1/reliability?line=106&stop=30003"
FIGURE = {"on_time_pct": 60, "median_delay_min": 3, "p90_delay_min": 12, "n_buses": 10}


def get(client, extra: str = "") -> dict:
    r = client.get(URL + extra)
    assert r.status_code == 200, r.text
    return r.json()


def ready(client, extra: str = "") -> dict:
    get(client, extra)
    client.finish()
    return get(client, extra)


def test_calculating_then_ready(reliability_client):
    first = get(reliability_client)
    assert first == {
        "line": {"line_ref": 106, "short_name": "6"},
        "stop": {"code": 30003, "name_he": "תחנה א2", "name_en": None},
        "status": "calculating",
        "retry_after_s": 10,
        "computed_at": None,
        "window": None,
        "window_days": 30,
        "selected": None,
        "hours": [],
    }
    reliability_client.finish()
    body = get(reliability_client, "&at=2026-12-07T09:30:00")
    assert (body["status"], body["retry_after_s"]) == ("ready", None)
    assert body["computed_at"] == "2026-12-07T07:30:00+02:00"
    assert body["window"] == {"from": "2026-11-07", "to": "2026-12-06"}
    assert body["selected"] == {"day_type": "sun_thu", "hour": 9, "scope": "hour", **FIGURE}
    assert body["hours"] == [{"day_type": "sun_thu", "hour": 9, **FIGURE}]


def test_other_hour_falls_back_to_day_type(reliability_client):
    body = ready(reliability_client, "&at=2026-12-07T14:00:00%2B02:00")
    assert body["selected"] == {"day_type": "sun_thu", "hour": 14, "scope": "day_type", **FIGURE}


def test_default_time_is_now(reliability_client):
    selected = ready(reliability_client)["selected"]  # 07:30 on a Monday
    assert (selected["hour"], selected["scope"]) == (7, "day_type")


def test_not_enough_data(reliability_client):
    body = ready(reliability_client, "&at=2026-12-12T09:00:00")  # a Saturday
    assert body["selected"] == {
        "day_type": "sat",
        "hour": 9,
        "scope": None,
        "on_time_pct": None,
        "median_delay_min": None,
        "p90_delay_min": None,
        "n_buses": 0,
    }


def test_unavailable(reliability_client):
    reliability_client.fake.fail = True
    body = ready(reliability_client)
    assert (body["status"], body["retry_after_s"], body["hours"]) == ("unavailable", None, [])


@pytest.mark.parametrize("query", ["line=102&stop=99999", "line=102&stop=30004"])
def test_not_found(reliability_client, query):
    assert_problem(reliability_client.get(f"/v1/reliability?{query}"), 404, "NOT_FOUND")
    assert reliability_client.fake.calls == []


@pytest.mark.parametrize(
    "query",
    [
        "stop=30003",
        "line=106",
        "line=106&stop=30003&at=tomorrow",
        "line=99999999999&stop=30003",
        "line=106&stop=abc",
    ],
)
def test_validation(reliability_client, query):
    assert_problem(reliability_client.get(f"/v1/reliability?{query}"), 422, "VALIDATION")
