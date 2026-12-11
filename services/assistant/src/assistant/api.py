"""POST /v1/chat (spec §4): one rider turn, answered as server-sent events."""

import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from assistant.graph import (
    ByBus,
    ConfirmPlaces,
    End,
    Replan,
    SetSort,
    StartTrip,
    TurnInput,
    language,
    run_turn,
    services,
)
from assistant.problems import NOT_FOUND_RESPONSE, PROBLEM_RESPONSES, Problem
from assistant.state import Conversation
from assistant.transit_tools import TransitUnavailable
from assistant.understand import ModelUnavailable
from assistant.words import say

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", responses=PROBLEM_RESPONSES)


class LocationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class SelectedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    option_id: str = Field(max_length=300, description="The open card's option `id`")


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str | None = Field(None, max_length=64, description="null starts one")
    message: str | None = Field(None, description="What the rider typed")
    action: (
        Annotated[
            ConfirmPlaces | SetSort | ByBus | Replan | StartTrip | End, Field(discriminator="type")
        ]
        | None
    ) = Field(None, description="A button instead of a message")
    location: LocationIn | None = Field(None, description="The browser's GPS, if allowed")
    selected: SelectedIn | None = Field(
        None, description="The option card the rider has open, for questions about it"
    )

    @model_validator(mode="after")
    def _one_input(self) -> ChatIn:
        if self.message is not None:
            self.message = self.message.strip()
        if bool(self.message) == (self.action is not None):
            raise ValueError("give exactly one of message and action")
        return self


def _frame(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _guess_language(message: str | None, otherwise: str) -> str:
    """For an error before the model could say which language this is."""
    if message and re.search("[א-ת]", message):
        return "he"
    if message and re.search("[A-Za-z]", message):
        return "en"
    return otherwise


async def _turn(state, body: ChatIn, conversation: Conversation) -> AsyncIterator[str]:
    async with conversation.lock:  # a double tap waits its turn
        yield _frame("conversation", {"conversation_id": conversation.id})
        given = body.message if body.message else {"action": body.action.type}
        trace = state.tracer.start(conversation.id, given)
        said: list[str] = []
        location = (body.location.lat, body.location.lon) if body.location else None
        given = TurnInput(
            message=body.message,
            action=body.action,
            location=location,
            selected=body.selected.option_id if body.selected else None,
            now=state.now(),
        )
        turn = services(state.model, state.transit, state.settings, trace)
        try:
            async for event, data in run_turn(
                state.graph, conversation, given, turn, on_end=state.store.drop
            ):
                if event == "text":
                    said.append(data["text"])
                yield _frame(event, data)
        except Exception as exc:
            # The stream has begun, so every failure is an event, never a broken reply.
            if isinstance(exc, TransitUnavailable):
                # The message was understood by now: its language is known.
                text = say("transit_down", await language(state.graph, conversation))
            else:
                if not isinstance(exc, ModelUnavailable):
                    log.exception("Chat turn failed")  # our bug
                text = say(
                    "model_down",
                    _guess_language(body.message, await language(state.graph, conversation)),
                )
            said.append(text)
            trace.note(error=type(exc).__name__)
            yield _frame("error", {"code": "UNAVAILABLE", "text": text})
        finally:  # also when the rider disconnects
            trace.end(output=said)
        yield _frame("done", {})


class _Stream(StreamingResponse):
    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # A client that stops reading and leaves would otherwise keep the turn
            # suspended, holding the conversation's lock.
            await self.body_iterator.aclose()


@router.post(
    "/chat",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}},
        **NOT_FOUND_RESPONSE,
    },
)
async def chat(body: ChatIn, request: Request) -> StreamingResponse:
    """One turn of a conversation, as server-sent events: `conversation` first, then any
    of `text`, `confirm_places`, `options`, `walk_suggestion`, `trip_started`, `error`, and
    `done` last. After the action `end` (or arriving) the conversation is gone (404)."""
    state = request.app.state
    limit = state.settings.message_max_chars
    if body.message and len(body.message) > limit:
        raise Problem("VALIDATION", 422, f"message must be at most {limit} characters")
    if body.conversation_id is None:
        if body.action:  # otherwise buttons alone could fill the store
            raise Problem("VALIDATION", 422, "a button needs a conversation_id")
        conversation = state.store.create()
    elif (conversation := state.store.get(body.conversation_id)) is None:
        raise Problem("NOT_FOUND", 404, "no such conversation; start a new one")
    return _Stream(
        _turn(state, body, conversation),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
