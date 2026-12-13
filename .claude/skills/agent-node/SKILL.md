---
name: agent-node
description: Use when adding or changing a tool, gate, button, event, prompt or ready sentence in the assistant's LangGraph chat (services/assistant), tested with the fake model and fake transit.
---

# Changing the chat agent

The chat is an **agent loop with two gates** ([docs/chat-graph.md](../../../docs/chat-graph.md)): `agent` (the model) and `tools` (code) loop; `approve_places` and `approve_route` pause for the rider's tap. Prefer a new tool over a new node.

## Where things go

| Change | File |
|---|---|
| Something new the agent can do | `tools.py`: an `_Args` model (every field required, nullable when optional: `strict` needs it), an async function whose docstring is the model's description, a row in `TOOLS`. Add it to `docs/chat-graph.md` |
| How the agent talks or decides | `SYSTEM` in `model.py` |
| A button | an action in `graph.py` (and in `Action`), taken by the gate that expects it; every other gate ignores it |
| Planning, the cards, what may be said about a route | `routes.py` |
| Something a conversation remembers | a field on `ChatData` (`state.py`); a new class it holds goes in `graph.SAVED_TYPES` |
| A sentence with a number, a time or a line | `words.py`, **both** `he` and `en`, same placeholders |
| Bus data | `transit_tools.py` only, wrapped in `tracing.TracedTransit`; rules belong in transit |

## Test first

`tests/fakes.py` plays a script through the real graph:

```python
async def test_less_walking(settings):
    chat = await at_routes(settings)  # test_flows.py
    await chat.say("less walking", plan(changes=["less_walking"]))
    assert plans(chat)[-1]["sort"] == "least_walking"
```

`chat.say(message, *model_steps)`, `chat.tap(action)`, `chat.confirm()`, `await chat.waiting()` (the open gate), `told(chat)` (what the model was last given). No test calls AWS or transit.

## Rules that are easy to break

- **No tool confirms places or starts a trip.** `plan_trip` plans only places `routes.approved` accepts.
- **The model never writes a number.** A tool returns ready sentences (`_sentences`); `check.fill` puts them in.
- The model never sees coordinates: give it place ids.
- A gate calls `interrupt()` first and does nothing before it: a resumed node runs again from its top.
- A button is handled by code; tell the model afterwards with `turn.note`.
- Raise `Wrong` for a mistake the model can fix, with what to do instead. Leave `TransitUnavailable` and `ModelUnavailable` to `api.py`.
- Within a turn only append to `chat.messages`: the model's thinking is valid only with the exact history it was written in. `_without_old_turns` is the one place that cuts.
- The prompt and tool descriptions change behaviour the fake model can't see: run `uv run python -m evals.run` (costs money: ask first) and add a case.
- Update the events in `docs/spec.md` §4 and regenerate `contracts/openapi/assistant.json`.
