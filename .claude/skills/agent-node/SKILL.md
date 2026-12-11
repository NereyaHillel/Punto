---
name: agent-node
description: Use when adding or changing a node, route, event or sentence in the assistant's LangGraph chat (services/assistant), including what the model reads from a rider's message, tested with the fake model and fake transit.
---

# Adding or changing a chat node

The graph in `services/assistant/src/assistant/graph.py` is **one LangGraph run per conversation** ([docs/chat-graph.md](../../../docs/chat-graph.md)), driven by code.
- **Waits:** it pauses at four waits (`wait_rider`, `wait_places`, `wait_choice`, `wait_riding`) with `interrupt()`, and each chat request resumes it there.
- **Gates:** two waits are approval gates, the places and the trip.
- **The model** reads a typed message (`understand.py`), picks a place, and writes explanations. It has no tools and never picks the next step.

## Where things go

| Change | File |
|---|---|
| Something new the rider can say | a field in `Understanding` + a line in `SYSTEM` (`understand.py`), merged in `_merge` |
| Something new the chat does | a step function (takes a `Turn`, returns flags) plus a node wrapper that returns `Command(goto=…)`, added in `build_graph`. Also add a row in `docs/chat-graph.md`'s table (`test_graph_doc.py` checks it) |
| A button | a model like `SetSort` in `graph.py`, in `ChatIn.action` (`api.py`), taken by the one wait that accepts it (`_take_places` / `_take_choice` / `_take_riding`); every other wait ignores it |
| Something new a conversation knows | a field on `ChatData` (`state.py`); a new class it holds goes in `graph.SAVED_TYPES` |
| A sentence | `words.py`, **both** `he` and `en`, same placeholders |
| Bus data | `transit_tools.py` only; rules belong in transit, not here (and wrap new tools in `tracing.TracedTransit`) |
| What the model may say about a bus | `facts.py`; every number in a reply must be in it (`check.py`) |

## Test first

`tests/fakes.py` has:
- `Chat`: one conversation on the real graph and checkpointer, with a `FakeModel` and `FakeTransit`;
  - `await chat.waiting_at()` and `chat.conversation`; changing the latter restarts the run from it next turn;
- `said(...)`, `texts`, `names`.

No test calls AWS or transit.

```python
async def test_less_walking(settings):
    chat = await confirmed(settings, said(intent="change_trip", change="less_walking"))
    await chat.say("less walking")
    assert last_plan(chat)["sort"] == "least_walking"
```

## Rules that are easy to break

- `plan` is reachable only when both places are **confirmed**. A changed place text clears the confirmation.
- Every number, line and time in a sentence comes from a tool result.
- Reply in `conversation.lang`; never hard-code a sentence in a node.
- A wait calls `interrupt()` first and does nothing before it: a resumed node runs again from its top.
- Emit with `_emit` / `_tell`. A step function returns only flags; its node wrapper chooses where to go, and a wait (`_pause`) ends the turn.
- A `TransitRefused` is an answer to give the rider; `ModelUnavailable` and `TransitUnavailable` are left to `api.py`, which turns them into an `error` event.
- Changing `SYSTEM` or `Understanding` changes behaviour the fake model can't see: try it against the real model before calling it done.
- The model writes rider-visible words only in `explain`, always through `check.problem`, with `_stated` as the fallback.
- After changing a prompt or `Understanding`, run `uv run python -m evals.run` and add a case for the new behaviour (`evals/cases.py`).
- Update the events table in `docs/spec.md` §4 with the code, and regenerate `contracts/openapi/assistant.json`.
