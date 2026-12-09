"""Langfuse tracing: a trace per chat turn, a generation per model call with its tokens,
a span per tool call. Off unless both keys are set. It never breaks or delays a turn
(sending is in the background, every failure is logged and ignored), and the rider's
coordinates are never recorded."""

import logging
from collections.abc import Awaitable

from assistant.settings import Settings

log = logging.getLogger(__name__)

_LOCATION_KEYS = frozenset({"lat", "lon", "near", "location"})


def without_coordinates(value):
    if isinstance(value, dict):
        return {k: without_coordinates(v) for k, v in value.items() if k not in _LOCATION_KEYS}
    if isinstance(value, list):
        return [without_coordinates(v) for v in value]
    return value


class Step:
    """One model or tool call. The base class records nothing."""

    def end(self, *, output=None, usage: dict | None = None, error: str | None = None) -> None:
        pass


class Trace:
    """One chat turn."""

    def __init__(self) -> None:
        self.metadata: dict = {}

    def note(self, **facts) -> None:
        self.metadata.update(facts)

    def generation(self, name: str, *, model: str, input) -> Step:
        return Step()

    def tool(self, name: str, *, input: dict) -> Step:
        return Step()

    def end(self, *, output) -> None:
        pass


NO_TRACE = Trace()


class Tracer:
    def start(self, session_id: str, input) -> Trace:
        return Trace()

    def close(self) -> None:
        pass


class NullTracer(Tracer):
    pass


def _safely(call):
    try:
        return call()
    except Exception as exc:
        log.warning("Tracing failed: %s", type(exc).__name__)
        return None


class _LangfuseStep(Step):
    def __init__(self, observation) -> None:
        self._observation = observation

    def end(self, *, output=None, usage: dict | None = None, error: str | None = None) -> None:
        def finish() -> None:
            self._observation.update(
                output=without_coordinates(output),
                **({"usage_details": usage} if usage else {}),
                **({"level": "ERROR", "status_message": error} if error else {}),
            )
            self._observation.end()

        _safely(finish)


class _LangfuseTrace(Trace):
    def __init__(self, session_id: str, root) -> None:
        super().__init__()
        self._session = session_id
        self._root = root

    def _child(self, **kwargs) -> Step:
        def start():
            with propagate_attributes(session_id=self._session):
                return self._root.start_observation(**kwargs)

        observation = _safely(start)
        return _LangfuseStep(observation) if observation else Step()

    def generation(self, name: str, *, model: str, input) -> Step:
        return self._child(
            name=name, as_type="generation", model=model, input=without_coordinates(input)
        )

    def tool(self, name: str, *, input: dict) -> Step:
        return self._child(name=name, as_type="tool", input=without_coordinates(input))

    def end(self, *, output) -> None:
        def finish() -> None:
            self._root.update(output=without_coordinates(output), metadata=self.metadata)
            self._root.end()

        _safely(finish)


class LangfuseTracer(Tracer):
    def __init__(self, client) -> None:
        self._client = client

    def start(self, session_id: str, input) -> Trace:
        def start():
            with propagate_attributes(session_id=session_id, trace_name="chat-turn"):
                return self._client.start_observation(
                    name="chat-turn", as_type="span", input=without_coordinates(input)
                )

        root = _safely(start)
        return _LangfuseTrace(session_id, root) if root else Trace()

    def close(self) -> None:
        _safely(lambda: self._client.shutdown())  # sends what is still queued


class TracedTransit:
    """transit's tools, each call recorded in the turn's trace."""

    def __init__(self, transit, trace: Trace) -> None:
        self._transit = transit
        self._trace = trace

    async def _record(self, name: str, input: dict, call: Awaitable[dict]) -> dict:
        # Stripped here as well, so no tracer is ever handed the rider's position.
        step = self._trace.tool(name, input=without_coordinates(input))
        try:
            result = await call
        except Exception as exc:
            step.end(error=type(exc).__name__)
            raise
        step.end(output=without_coordinates(result))
        return result

    async def find_place(self, text, *, lang, near):
        call = self._transit.find_place(text, lang=lang, near=near)
        return await self._record("find_place", {"text": text, "lang": lang}, call)

    async def plan_journey(self, args):
        return await self._record("plan_journey", args, self._transit.plan_journey(args))

    async def check_journey(self, legs, *, open=False):
        call = self._transit.check_journey(legs, open=open)
        return await self._record("check_journey", {"legs": legs, "open": open}, call)

    async def next_buses(self, stop_code, line_ref):
        call = self._transit.next_buses(stop_code, line_ref)
        return await self._record(
            "next_buses", {"stop_code": stop_code, "line_ref": line_ref}, call
        )

    async def stop_reliability(self, line_ref, stop_code, at):
        call = self._transit.stop_reliability(line_ref, stop_code, at)
        given = {"line_ref": line_ref, "stop_code": stop_code, "at": at}
        return await self._record("stop_reliability", given, call)


def tracer_from_settings(settings: Settings) -> Tracer:
    public, secret = settings.langfuse_public_key, settings.langfuse_secret_key
    if not (public and secret):
        return NullTracer()
    from langfuse import Langfuse  # only when tracing is on

    client = Langfuse(
        public_key=public.get_secret_value(),
        secret_key=secret.get_secret_value(),
        base_url=settings.langfuse_base_url,
        timeout=5,
    )
    return LangfuseTracer(client)


def propagate_attributes(**attributes):
    from langfuse import propagate_attributes as propagate

    return propagate(**attributes)
