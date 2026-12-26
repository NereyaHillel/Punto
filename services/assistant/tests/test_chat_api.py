"""POST /v1/chat: the stream, its errors and the request checks. Fakes throughout."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fakes import FakeModel, FakeTransit, find, place, plan, says
from fastapi.testclient import TestClient
from samples import journey, plan_v2
from test_problems import assert_problem

from assistant.main import create_app
from assistant.model import ModelUnavailable
from assistant.transit_tools import TransitLoading, TransitUnavailable
from assistant.words import say

HERE = {"lat": 32.0741, "lon": 34.7922}


def client(settings, model, transit=None) -> TestClient:
    app = create_app(settings, model=model, transit=transit or FakeTransit())
    return TestClient(app, raise_server_exceptions=False)


def events(response) -> list[tuple[str, dict]]:
    assert response.status_code == 200, response.text
    frames = response.text.strip().split("\n\n")
    out = []
    for frame in frames:
        event, data = frame.split("\n")
        out.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


def post(c: TestClient, **body):
    return c.post("/v1/chat", json={"location": HERE, **body})


def test_stream(settings):
    transit = FakeTransit({"עזריאלי": [place("עזריאלי")]})
    model = FakeModel(find("עזריאלי"), plan(destination="p1"))
    with client(settings, model, transit) as c:
        r = post(c, message="  לעזריאלי עכשיו  ")
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache"
    got = events(r)
    assert [name for name, _ in got] == ["conversation", "text", "confirm_places", "done"]
    assert "עזריאלי" in r.text and "\\u05" not in r.text
    heard = json.loads(model.calls[0]["messages"][-1]["content"])
    assert heard["message"] == "לעזריאלי עכשיו"


def test_continues_the_conversation(settings):
    model = FakeModel(says("When?"), says("Sure."))
    with client(settings, model) as c:
        conversation = events(post(c, message="to Azrieli"))[0][1]["conversation_id"]
        events(post(c, conversation_id=conversation, message="now"))
    assert "to Azrieli" in str(model.calls[1]["messages"])


SORT = {"type": "set_sort", "sort": "fastest"}


def test_button(settings):
    with client(settings, FakeModel(says("לאן נוסעים?"))) as c:
        conversation = events(post(c, message="היי"))[0][1]["conversation_id"]
        got = events(post(c, conversation_id=conversation, action=SORT))
    # No card is open: the button changes nothing.
    assert [name for name, _ in got] == ["conversation", "done"]


def test_a_button_cannot_start_a_conversation(settings):
    with client(settings, FakeModel()) as c:
        assert_problem(post(c, action=SORT), 422, "VALIDATION")
        assert len(c.app.state.store._items) == 0


def test_unknown_conversation(settings):
    with client(settings, FakeModel()) as c:
        assert_problem(post(c, conversation_id="nope", message="hi"), 404, "NOT_FOUND")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": "hi", "action": {"type": "set_sort", "sort": "fastest"}},
        {"message": "   "},
        {"message": "x" * 501},
        {"message": "hi", "extra": 1},
        {"action": {"type": "delete_everything"}},
        {"message": "hi", "location": {"lat": 100, "lon": 34}},
    ],
    ids=["neither", "both", "blank", "too-long", "unknown-field", "bad-action", "bad-lat"],
)
def test_validation(settings, body):
    with client(settings, FakeModel()) as c:
        assert_problem(c.post("/v1/chat", json=body), 422, "VALIDATION")


@pytest.mark.parametrize(
    ("message", "lang"), [("take me to Azrieli", "en"), ("לעזריאלי", "he"), ("8:30", "he")]
)
def test_model_down_answers_in_the_messages_language(settings, message, lang):
    with client(settings, FakeModel(ModelUnavailable("down"))) as c:
        got = events(post(c, message=message))
    assert got[1] == ("error", {"code": "UNAVAILABLE", "text": say("model_down", lang)})
    assert got[-1] == ("done", {})


def test_transit_down(settings):
    transit = FakeTransit({"Azrieli": TransitUnavailable("down")})
    with client(settings, FakeModel(find("Azrieli")), transit) as c:
        got = events(post(c, message="to Azrieli now"))
    assert got[1] == ("error", {"code": "UNAVAILABLE", "text": say("transit_down", "en")})


def test_confirming_while_transit_loads_says_so_and_can_be_repeated(settings):
    transit = FakeTransit({"עזריאלי": [place("עזריאלי")]}, TransitLoading("plan_journey"))
    model = FakeModel(find("עזריאלי"), plan(destination="p1"))
    with client(settings, model, transit) as c:
        got = events(post(c, message="לעזריאלי עכשיו"))
        conversation = got[0][1]["conversation_id"]
        card = next(data for name, data in got if name == "confirm_places")
        tap = {
            "type": "confirm_places",
            "confirmation": card["confirmation"],
            "origin": card["origin"][0],
            "destination": card["destination"][0],
        }
        loading = events(post(c, conversation_id=conversation, action=tap))
        transit.plan = plan_v2(journey())
        again = events(post(c, conversation_id=conversation, action=tap))
    assert loading[1] == ("error", {"code": "UNAVAILABLE", "text": say("transit_loading", "he")})
    assert "options" in [name for name, _ in again]


def test_transit_down_after_a_mixed_message_keeps_its_language(settings):
    transit = FakeTransit({"דיזנגוף": TransitUnavailable("down")})
    with client(settings, FakeModel(find("דיזנגוף")), transit) as c:
        got = events(post(c, message="take me to דיזנגוף now"))
    assert got[1][1]["text"] == say("transit_down", "en")


def test_a_client_that_goes_away_mid_stream_frees_the_conversation(settings):
    """The client stops reading, then disconnects: uvicorn's ASGI 2.3."""
    from assistant.api import _Stream

    lock = asyncio.Lock()

    async def turn():
        async with lock:
            for i in range(10):
                yield f"data: {i}\n\n"

    async def go():
        stalled = asyncio.Event()

        async def send(message):
            if message["type"] == "http.response.body":
                stalled.set()
                await asyncio.Event().wait()  # the client's buffer is full

        async def receive():
            await stalled.wait()
            return {"type": "http.disconnect"}

        scope = {"type": "http", "asgi": {"spec_version": "2.3"}}
        response = _Stream(turn(), media_type="text/event-stream")
        await response(scope, receive, send)
        return lock.locked()

    assert asyncio.run(go()) is False


def test_unexpected_error_hides_internals(settings, caplog):
    with client(settings, FakeModel(RuntimeError("secret-internals"))) as c:
        r = post(c, message="hello there")
    assert events(r)[1] == ("error", {"code": "UNAVAILABLE", "text": say("model_down", "en")})
    assert "secret-internals" not in r.text
    assert "Chat turn failed" in caplog.text
    assert "Traceback" in caplog.text  # our bug: the operator needs to see where


def test_one_turn_at_a_time_per_conversation(settings):
    log: list[str] = []

    class SlowModel:
        async def reply(self, messages, **_):
            log.append("start")
            await asyncio.sleep(0.2)
            log.append("end")
            return says("Yes?")

    with client(settings, SlowModel()) as c:
        conversation = events(post(c, message="a"))[0][1]["conversation_id"]
        log.clear()
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda m: post(c, conversation_id=conversation, message=m), "bc"))
    assert log == ["start", "end", "start", "end"]


def test_v1_routes_declare_problem_errors(settings):
    spec = client(settings, FakeModel()).app.openapi()
    for path, ops in spec["paths"].items():
        if path.startswith("/v1/"):
            for op in ops.values():
                for status in ("422", "503"):
                    content = op["responses"][status]["content"]
                    assert list(content) == ["application/problem+json"], path


def test_default_clients_are_built_from_settings(settings):
    app = create_app(settings)
    assert type(app.state.model).__name__ == "BedrockModel"
    assert type(app.state.transit).__name__ == "McpTransit"


def test_selected_reaches_the_chat(settings, monkeypatch):
    seen = []

    async def spy(graph, conversation, given, services, **_):
        seen.append(given.selected)
        return
        yield

    monkeypatch.setattr("assistant.api.run_turn", spy)
    with client(settings, FakeModel()) as c:
        events(post(c, message="why?", selected={"option_id": "T7@2026-12-09+T8@2026-12-09"}))
        events(post(c, message="why?"))
        long = {"option_id": "x" * 301}
        assert_problem(post(c, message="why?", selected=long), 422, "VALIDATION")
        old = {"trip_id": "T7"}  # the one-bus cards' field is gone
        assert_problem(post(c, message="why?", selected=old), 422, "VALIDATION")
    assert seen == ["T7@2026-12-09+T8@2026-12-09", None]


def test_the_by_bus_button_is_an_action():
    from assistant.api import ChatIn

    body = ChatIn.model_validate({"conversation_id": "c1", "action": {"type": "by_bus"}})
    assert body.action.type == "by_bus"


@pytest.mark.parametrize("kind", ["replan", "continue_trip"])
def test_the_trip_screens_buttons_are_actions(kind):
    from assistant.api import ChatIn

    body = ChatIn.model_validate({"conversation_id": "c1", "action": {"type": kind}})
    assert body.action.type == kind


# --- the chat graph's actions and endings (chat-graph design) ---------------------------


def test_end_ends_the_conversation_and_later_requests_404(settings):
    with client(settings, FakeModel(says("לאן נוסעים?"))) as c:
        conversation = events(post(c, message="היי"))[0][1]["conversation_id"]
        got = events(
            post(c, conversation_id=conversation, action={"type": "end", "reason": "fresh_start"})
        )
        assert [name for name, _ in got] == ["conversation", "done"]
        assert_problem(post(c, conversation_id=conversation, message="היי"), 404, "NOT_FOUND")
        assert not c.app.state.graph.checkpointer.get_tuple(
            {"configurable": {"thread_id": conversation}}
        )


def test_start_trip_and_end_are_actions():
    from assistant.api import ChatIn

    start = ChatIn.model_validate(
        {"conversation_id": "c1", "action": {"type": "start_trip", "option_id": "T1@2026-12-09"}}
    )
    assert start.action.option_id == "T1@2026-12-09"
    for bad in ({"type": "start_trip", "option_id": "x" * 301}, {"type": "end", "reason": "bored"}):
        with pytest.raises(ValueError):
            ChatIn.model_validate({"conversation_id": "c1", "action": bad})


def test_an_expired_conversation_is_404_and_its_thread_is_deleted(settings):
    with client(settings, FakeModel(says("לאן נוסעים?"))) as c:
        store = c.app.state.store
        clock = [0.0]
        store._clock = lambda: clock[0]
        conversation = events(post(c, message="היי"))[0][1]["conversation_id"]
        config = {"configurable": {"thread_id": conversation}}
        assert c.app.state.graph.checkpointer.get_tuple(config)
        clock[0] += settings.conversation_ttl_minutes * 60
        assert_problem(post(c, conversation_id=conversation, message="היי"), 404, "NOT_FOUND")
        assert not c.app.state.graph.checkpointer.get_tuple(config)


def test_the_chat_description_lists_the_events(settings):
    with client(settings, FakeModel()) as c:
        description = c.app.openapi()["paths"]["/v1/chat"]["post"]["description"]
    for event in ("trip_started", "open_route", "next_destination"):
        assert event in description
