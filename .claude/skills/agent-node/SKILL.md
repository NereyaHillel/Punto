---
name: agent-node
description: Use when adding or changing a node, route, event or sentence in the assistant's LangGraph chat (services/assistant), including what the model reads from a rider's message, tested with the fake model and fake transit.
---

# Adding or changing a chat node

The graph in `services/assistant/src/assistant/graph.py` is driven by code. The model is called once per typed message (`understand.py`), has no tools, and writes nothing the rider sees.

## Where things go

| Change | File |
|---|---|
| Something new the rider can say | a field in `Understanding` + a line in `SYSTEM` (`understand.py`), merged in `_merge` |
| Something new the chat does | a node in `graph.py`, added in `_build`, chosen in `next_step` |
| A button | a model like `SetSort` in `graph.py`, in `ChatIn.action` (`api.py`) |
| A sentence | `words.py`, **both** `he` and `en`, same placeholders |
| Bus data | `transit_tools.py` only; rules belong in transit, not here (and wrap new tools in `tracing.TracedTransit`) |
| What the model may say about a bus | `facts.py`; every number in a reply must be in it (`check.py`) |

## Test first

`tests/fakes.py` has `Chat` (one conversation with a `FakeModel` and `FakeTransit`), `said(...)`, `texts`, `names`. No test calls AWS or transit.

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
- Emit with `_emit` / `_tell`; a node returns only graph state (`{"done": True}` ends the turn).
- A `TransitRefused` is an answer to give the rider; `ModelUnavailable` and `TransitUnavailable` are left to `api.py`, which turns them into an `error` event.
- Changing `SYSTEM` or `Understanding` changes behaviour the fake model can't see: try it against the real model before calling it done.
- The model writes rider-visible words only in `explain`, always through `check.problem`, with `_stated` as the fallback.
- After changing a prompt or `Understanding`, run `uv run python -m evals.run` and add a case for the new behaviour (`evals/cases.py`).
- Update the events table in `docs/spec.md` §4 with the code, and regenerate `contracts/openapi/assistant.json`.
