"""GET /v1/reliability on the planner fixture with a week and a half of history. The clock is
Monday 2026-12-07 07:30; the sample is ten weekday buses at 09:20, 6 within 5 min."""

import pytest
from fastapi.testclient import TestClient
from test_problems import assert_problem

from transit.main import create_app
from transit.settings import Settings

URL = "/v1/reliability?line=106&stop=30003"
FIGURE = {"on_time_pct": 60, "median_delay_min": 3, "p90_delay_min": 12, "n_buses": 10}


def get(client, extra: str = "") -> dict:
    r = client.get(URL + extra)
    assert r.status_code == 200, r.text
    return r.json()


def test_ready_at_once(reliability_client):
    assert get(reliability_client, "&at=2026-12-07T09:30:00") == {
        "line": {"line_ref": 106, "short_name": "6"},
        "stop": {"code": 30003, "name_he": "תחנה א2", "name_en": None},
        "status": "ready",
        "retry_after_s": None,
        "computed_at": "2026-12-07T07:30:00+02:00",
        "window": {"from": "2026-11-08", "to": "2026-11-19"},
        "window_days": 30,
        "selected": {"day_type": "sun_thu", "hour": 9, "scope": "hour", **FIGURE},
        "hours": [{"day_type": "sun_thu", "hour": 9, **FIGURE}],
    }


def test_other_hour_falls_back_to_day_type(reliability_client):
    body = get(reliability_client, "&at=2026-12-07T14:00:00%2B02:00")
    assert body["selected"] == {"day_type": "sun_thu", "hour": 14, "scope": "day_type", **FIGURE}


def test_default_time_is_now(reliability_client):
    selected = get(reliability_client)["selected"]  # 07:30 on a Monday
    assert (selected["hour"], selected["scope"]) == (7, "day_type")


def test_not_enough_data(reliability_client):
    body = get(reliability_client, "&at=2026-12-12T09:00:00")  # a Saturday
    assert body["selected"] == {
        "day_type": "sat",
        "hour": 9,
        "scope": None,
        "on_time_pct": None,
        "median_delay_min": None,
        "p90_delay_min": None,
        "n_buses": 0,
    }


def test_unavailable_without_history(planner_client):
    body = get(planner_client)
    assert (body["status"], body["retry_after_s"], body["hours"]) == ("unavailable", None, [])
    assert (body["selected"], body["window"], body["computed_at"]) == (None, None, None)


@pytest.mark.parametrize("query", ["line=102&stop=99999", "line=102&stop=30004"])
def test_not_found(reliability_client, query):
    assert_problem(reliability_client.get(f"/v1/reliability?{query}"), 404, "NOT_FOUND")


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


@pytest.mark.parametrize("on", [True, False])
def test_the_history_is_read_once_at_start(planner_db, on):
    settings = Settings(_env_file=None, database_url=planner_db, history_warm_up=on)
    with TestClient(create_app(settings)) as client:
        assert (client.app.state.reliability._warming is not None) == on
