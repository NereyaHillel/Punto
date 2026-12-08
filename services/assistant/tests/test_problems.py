import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from assistant.main import create_app
from assistant.problems import Problem


@pytest.fixture
def client():
    app = create_app()

    @app.get("/_t/int")
    def needs_int(n: int) -> dict:
        return {"n": n}

    @app.get("/_t/boom")
    def boom() -> dict:
        raise RuntimeError("secret-internals")

    @app.get("/_t/gone")
    def gone() -> dict:
        raise Problem("NOT_FOUND", 404, "no such stop")

    return TestClient(app, raise_server_exceptions=False)


def assert_problem(r, status, code):
    assert r.status_code == status
    assert r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["status"] == status
    assert body["code"] == code
    assert {"type", "title", "detail", "instance"} <= body.keys()
    return body


def test_validation(client):
    b = assert_problem(client.get("/_t/int?n=abc"), 422, "VALIDATION")
    assert b["errors"][0]["loc"][-1] == "n"


def test_unknown_route(client):
    b = assert_problem(client.get("/nope"), 404, "NOT_FOUND")
    assert b["instance"] == "/nope"


def test_raised_problem(client):
    assert assert_problem(client.get("/_t/gone"), 404, "NOT_FOUND")["detail"] == "no such stop"


def test_unexpected_exception_hides_internals(client):
    r = client.get("/_t/boom")
    assert_problem(r, 500, "INTERNAL")
    assert "secret-internals" not in r.text
    assert "Traceback" not in r.text


def test_wrong_method(client):
    assert_problem(client.post("/_t/int?n=1"), 405, "VALIDATION")


def test_framework_503_is_unavailable(client):
    @client.app.get("/_t/busy")
    def busy() -> dict:
        raise HTTPException(503)

    assert_problem(client.get("/_t/busy"), 503, "UNAVAILABLE")
