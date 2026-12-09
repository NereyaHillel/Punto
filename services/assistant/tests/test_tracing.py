"""Tracing: off without keys, harmless when broken, never holds the rider's location."""

import gzip
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fakes import FakeModel, FakeTransit, place, said
from test_chat_api import HERE, events, post

from assistant.main import create_app
from assistant.settings import Settings
from assistant.tracing import (
    LangfuseTracer,
    NullTracer,
    Step,
    Trace,
    Tracer,
    tracer_from_settings,
    without_coordinates,
)


def keys(url="http://127.0.0.1:1", name="a") -> Settings:
    return Settings(
        _env_file=None,
        langfuse_public_key=f"pk-lf-{name}",
        langfuse_secret_key=f"sk-lf-{name}",
        langfuse_base_url=url,
    )


class Recorder(Tracer):
    """Keeps what a tracer is told."""

    def __init__(self) -> None:
        self.turns: list[dict] = []

    def start(self, session_id, input):
        turn = {"session": session_id, "input": input, "steps": []}
        self.turns.append(turn)

        class _Step(Step):
            def __init__(self, kind, name, given):
                self.record = {"kind": kind, "name": name, "input": given}
                turn["steps"].append(self.record)

            def end(self, *, output=None, usage=None, error=None):
                self.record.update(output=output, error=error)

        class _Trace(Trace):
            def generation(self, name, *, model, input):
                return _Step("generation", name, input)

            def tool(self, name, *, input):
                return _Step("tool", name, input)

            def end(self, *, output):
                turn.update(output=output, metadata=dict(self.metadata))

        return _Trace()


def test_off_without_keys(settings):
    assert type(tracer_from_settings(settings)) is NullTracer
    only_one = Settings(_env_file=None, langfuse_public_key="pk-lf-x")
    assert type(tracer_from_settings(only_one)) is NullTracer
    assert type(tracer_from_settings(keys())) is LangfuseTracer


def test_without_coordinates():
    value = {"origin": {"lat": 1, "lon": 2}, "items": [{"near": "1,2", "name": "x"}]}
    assert without_coordinates(value) == {"origin": {}, "items": [{"name": "x"}]}


def traced_chat(settings, tracer, *answers, **model):
    transit = FakeTransit({"Azrieli": [place("Azrieli")]})
    app = create_app(settings, model=FakeModel(*answers, **model), transit=transit, tracer=tracer)
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        got = events(post(c, message="to Azrieli now"))
    return got


def test_a_turn_is_recorded(settings):
    recorder = Recorder()
    got = traced_chat(settings, recorder, said(destination="Azrieli", time="now"))
    [turn] = recorder.turns
    assert turn["session"] == got[0][1]["conversation_id"]
    assert turn["input"] == "to Azrieli now"
    [tool] = turn["steps"]
    assert (tool["kind"], tool["name"], tool["error"]) == ("tool", "find_place", None)
    assert tool["input"] == {"text": "Azrieli", "lang": "en"}  # no `near`
    assert turn["output"] == [got[1][1]["text"]]
    recorded = json.dumps(recorder.turns)
    assert str(HERE["lat"]) not in recorded and '"lat"' not in recorded


class Broken:
    def __getattr__(self, name):
        raise RuntimeError("langfuse is broken")


class HalfBroken:
    """Observations start, then every call on them fails."""

    def start_observation(self, **_):
        return Broken()

    def shutdown(self):
        raise RuntimeError("no")


@pytest.mark.parametrize("broken", [Broken(), HalfBroken()], ids=["start", "later"])
def test_a_broken_tracer_changes_nothing(settings, broken, caplog):
    answer = said(destination="Azrieli", time="now")
    plain = traced_chat(settings, NullTracer(), answer)
    traced = traced_chat(settings, LangfuseTracer(broken), answer)
    assert [name for name, _ in traced] == [name for name, _ in plain]
    assert traced[1] == plain[1]
    assert "Tracing failed" in caplog.text


def test_nothing_listening_is_quick():
    tracer = tracer_from_settings(keys(name="quick"))
    start = time.perf_counter()
    trace = tracer.start("s1", "hi")
    trace.tool("find_place", input={}).end(output={})
    trace.generation("understand", model="m", input={}).end(error="Boom")
    trace.end(output=["x"])
    assert time.perf_counter() - start < 0.5
    tracer.close()


def test_reaches_the_server_without_coordinates():
    got: list[tuple[str, str, bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["content-length"]))
            if self.headers.get("content-encoding") == "gzip":
                body = gzip.decompress(body)
            got.append((self.path, self.headers.get("authorization", ""), body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        tracer = tracer_from_settings(keys(f"http://127.0.0.1:{server.server_port}", "stub"))
        trace = tracer.start("s1", "take me there")
        trace.tool("plan_trip", input={"origin": {"lat": 32.0741, "lon": 34.7922}}).end(
            output={"ok": True}
        )
        trace.generation("understand", model="m", input={"message": "x"}).end(
            output="y", usage={"input": 3, "output": 4}
        )
        trace.end(output=["done"])
        tracer.close()
    finally:
        server.shutdown()
    assert got, "nothing was sent"
    assert any("otel" in path and auth for path, auth, _ in got)
    sent = b"".join(body for _, _, body in got)
    assert b"take me there" in sent and b"plan_trip" in sent
    assert b"32.0741" not in sent and b"34.7922" not in sent


def test_the_explanation_result_is_noted(settings):
    from fastapi.testclient import TestClient
    from samples import BUS, arrivals, journey_check, reliability
    from test_graph_explain import PLAN

    transit = FakeTransit({"Azrieli": [place("Azrieli")]}, PLAN)
    transit.arrivals, transit.reliability = arrivals(BUS), reliability()
    transit.check = journey_check()
    model = FakeModel(
        said(destination="Azrieli", time="now"),
        said(intent="explain"),
        explanations=["On time 85%.", "On time 90%."],
    )
    recorder = Recorder()
    app = create_app(settings, model=model, transit=transit, tracer=recorder)
    with TestClient(app) as c:
        first = events(post(c, message="to Azrieli now"))
        conversation = first[0][1]["conversation_id"]
        shown = dict(first)["confirm_places"]
        button = {
            "type": "confirm_places",
            "confirmation": shown["confirmation"],
            "origin": shown["origin"][0],
            "destination": shown["destination"][0],
        }
        events(post(c, conversation_id=conversation, action=button))
        events(post(c, conversation_id=conversation, message="why?"))
    assert recorder.turns[1]["input"] == {"action": "confirm_places"}
    assert recorder.turns[2]["metadata"] == {"explanation": "fallback"}


def test_tests_never_pick_up_real_keys():
    """A developer's .env with Langfuse keys must not turn tracing on under pytest."""
    assert type(tracer_from_settings(Settings())) is NullTracer
