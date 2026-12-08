"""POST /v1/chat (spec §4): one rider turn, answered as server-sent events."""

import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from assistant.graph import ConfirmPlaces, SetSort, run_turn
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


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str | None = Field(None, max_length=64, description="null starts one")
    message: str | None = Field(None, description="What the rider typed")
    action: Annotated[ConfirmPlaces | SetSort, Field(discriminator="type")] | None = Field(
        None, description="A button instead of a message"
    )
    location: LocationIn | None = Field(None, description="The browser's GPS, if allowed")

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
        location = (body.location.lat, body.location.lon) if body.location else None
        try:
            async for event, data in run_turn(
                conversation,
                message=body.message,
                action=body.action,
                location=location,
                model=state.model,
                transit=state.transit,
                settings=state.settings,
                now=state.now(),
            ):
                yield _frame(event, data)
        except Exception as exc:
            # The stream has begun, so every failure is an event, never a broken reply.
            if isinstance(exc, TransitUnavailable):
                # The message was understood by now: its language is known.
                text = say("transit_down", conversation.lang)
            else:
                if not isinstance(exc, ModelUnavailable):
                    log.exception("Chat turn failed")  # our bug
                text = say("model_down", _guess_language(body.message, conversation.lang))
            yield _frame("error", {"code": "UNAVAILABLE", "text": text})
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
    of `text`, `confirm_places`, `options`, `error`, and `done` last."""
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
