# The whole chat as one LangGraph flow: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** one LangGraph run per conversation, from the first message until the rider is riding. It pauses at `interrupt()` waits and has two approval gates (the places; the trip, checked live before it starts).

**Architecture:**
- **Pausing and resuming.** The graph is compiled once with an `InMemorySaver`, one thread per conversation. Each chat request resumes the thread's last wait with `Command(resume=TurnInput)`, and services come in through the runtime `context`.
- **The node bodies are today's,** reading and writing a `ChatData` dataclass held in the graph state.
- **`ConversationStore`** keeps only the id, the lock, the last-wait checkpoint and the expiry. Expiry deletes the thread.

**Tech Stack:** LangGraph 1.2.25 (`interrupt`, `Command`, `InMemorySaver`, `get_stream_writer`, `context_schema`), FastAPI SSE, Next.js 16 / vitest / Playwright.

**Spec:**
- the design: [docs/superpowers/specs/2026-12-11-chat-graph-design.md](../specs/2026-12-11-chat-graph-design.md);
- the diagram: [docs/chat-graph.md](../../chat-graph.md) (a simple overview; its table lists the real nodes).

## Global Constraints

- **Git:** branch `fix/polish`. The user runs all git commands; "Commit" steps mean: list the files.
- **Behaviour that must not change** (design § "Behaviour that must not change"):
  - every sentence, event and rule of today's chat;
  - every existing assistant test keeps its meaning, even if its setup changes.
- **Coverage** stays 100% for the assistant: `uv run pytest -q --cov=assistant --cov-fail-under=100` in `services/assistant`.
- **Lint** from the repo root: `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`
- **Web:** `npm run lint && npm run typecheck && npm test && npm run build && npx playwright test` in `services/web`.
- **Contract:** written before the handler, then regenerated with `uv run python -m assistant.openapi ../../contracts/openapi/assistant.json`.
- **Wait nodes** call `interrupt()` first and do nothing else before it. `waiting_at` is set by the node before the wait.
- **Waits and the actions they take:**
  - `wait_places`: `confirm_places` for `card`;
  - `wait_choice`: `start_trip` for a shown option, `set_sort`, `by_bus`;
  - `wait_riding`: `replan`, `end` arrived;
  - every wait: a message, `end` fresh_start.

  Anything else: nothing is emitted, and the graph returns to the same wait. Exception: `start_trip` for an option not shown gets `start_old`.
- **New sentences** in `words.py`, he/en:
  - `start_gone`: he "האוטובוס הזה כבר יצא או שההחלפה כבר לא תעבוד. הנה אפשרויות מעודכנות.", en "That bus has left or the change won't work any more. Here are fresh options."
  - `start_old`: he "האפשרות הזאת כבר לא מוצגת. בחרו מהרשימה האחרונה.", en "That option isn't shown any more. Pick one from the latest list."
- **The new event** `trip_started` `{option_id}`.
- **The new actions:**
  - `start_trip` `{type: "start_trip", option_id: str (max 300)}`;
  - `end` `{type: "end", reason: "arrived" | "fresh_start"}`.
- **Ending:** `end` goes to END.
  - `arrived` is accepted only at `wait_riding`.
  - `fresh_start` is accepted at every wait.
  - After END, the thread is deleted and the store drops the conversation (later requests get 404).

## Review Focus

1. **A double tap on "התחלה"**, or "התחלה" then a typed message while the check runs: the second request waits for the lock, then finds the graph at `wait_riding`, so it doesn't start twice. Test in Task 3.
2. **The browser disconnects during `check_start`:** the next request resumes from `wait_choice`, so the rider can tap "התחלה" again. Test in Task 3.
3. **A new destination typed while riding:** a new trip starts (the old one's `riding` is cleared, and `walk_offered` resets as today), and the places gate applies again. Test in Task 2.
4. **The conversation expires while the rider is on the trip screen:** "replan" gets 404, and web shows the connection error without breaking the trip screen. Test in Task 5.
5. **A resumed wait replays nothing:** resuming the same wait twice repeats no event and no tool call. Test in Task 2.

---

### Task 1: state that LangGraph can save, and the thin store

**Files:**
- Modify: `services/assistant/src/assistant/state.py`
- Test: `services/assistant/tests/test_state.py`

**Interfaces:**
- Produces:
  - `@dataclass ChatData`: everything today's `Conversation` holds except `id` and `lock`: `lang, asked, trip, confirmation, refused_gps, shown, chosen, place_question`.
  - `@dataclass Conversation(id: str, lock: asyncio.Lock, resume_from: dict | None = None)`. `resume_from` is the `RunnableConfig` of the last wait's checkpoint.
  - `ConversationStore(*, ttl_s, cap, clock=time.monotonic, on_drop: Callable[[str], Awaitable[None]] | None = None)`. Its `create()` / `get()` are as today; `drop_expired()` is async and calls `on_drop(id)` for each dropped conversation (expired or over the cap).

- [ ] **Step 1: Write the failing tests:**

```python
async def test_chat_data_round_trips_through_the_checkpointer():
    # a ChatData with a Trip, chosen Place(stop_code=…), a PlaceQuestion with Results, shown journeys
    serde = InMemorySaver().serde
    assert serde.loads_typed(serde.dumps_typed(data)) == data

async def test_expiry_and_cap_call_on_drop():  # the dropped ids are passed to on_drop
```

- [ ] **Step 2: Run** `uv run pytest tests/test_state.py -q --no-cov`. Expected: FAIL (no `ChatData`).

- [ ] **Step 3: Implement.**
  - If the round trip fails for dataclasses, register them with the serializer's allowlist (`JsonPlusSerializer(allowed_msgpack_modules=[...])`, if the installed version has it). Failing that, store `ChatData` as `dataclasses.asdict` and rebuild it in one `ChatData.from_dict`.
  - Ledger which one was used.

- [ ] **Step 4: Run** `uv run pytest tests/test_state.py -q --no-cov`. Expected: PASS. Other tests may fail until Task 2.

- [ ] **Step 5: Commit:** state.py, test_state.py.

### Task 2: the graph: waits, routing, resume (today's behaviour + riding)

**Files:**
- Modify: `services/assistant/src/assistant/graph.py`. Rebuild the wiring; node bodies move as they are, reading `state["chat"]`. If the file passes ~700 lines, split the node bodies into `nodes.py` and keep the wiring and `run_turn` in `graph.py`.
- Modify: `services/assistant/tests/fakes.py` (`Chat` keeps one thread; `.conversation` returns the thread's current `ChatData`)
- Test: `tests/test_graph_ask.py`, `tests/test_graph_plan.py`, `tests/test_graph_explain.py`, `tests/test_graph_places.py` (re-pointed), and a new `tests/test_graph_flow.py`

**Interfaces:**
- Consumes: Task 1's `ChatData`, `Conversation`.
- Produces:

```python
@dataclass(frozen=True)
class TurnInput:
    message: str | None
    action: Action | None          # ConfirmPlaces | SetSort | ByBus | Replan | StartTrip
    location: tuple[float, float] | None
    selected: str | None
    now: datetime

@dataclass(frozen=True)
class Services:                    # LangGraph runtime context
    model: Model
    transit: Transit               # already TracedTransit-wrapped
    settings: Settings
    trace: Trace

class ChatState(TypedDict, total=False):
    chat: ChatData
    input: TurnInput
    waiting_at: Literal["rider", "places", "choice", "riding"]
    card: str | None               # map card id at gate 1
    riding: str | None             # the started option id
    # per-turn routing flags, as today's Turn: explaining, line, by_bus, replan, answering

def build_graph(checkpointer: BaseCheckpointSaver) -> CompiledStateGraph
async def run_turn(graph, conversation: Conversation, inp: TurnInput, services: Services
                   ) -> AsyncIterator[tuple[str, dict]]
    # first turn: run from START to wait_rider (emits nothing), then resume with inp;
    # later turns: resume from conversation.resume_from;
    # after the stream ends at a wait: conversation.resume_from = (await graph.aget_state(...)).config
class StartTrip(BaseModel): type: Literal["start_trip"]; option_id: str = Field(max_length=300)
class End(BaseModel): type: Literal["end"]; reason: Literal["arrived", "fresh_start"]
# run_turn: when the run reaches END, delete the thread and call store.drop(conversation.id)
```

The nodes are the ones in [docs/chat-graph.md](../../chat-graph.md)'s table, and the edges are the design's "The graph" section:
- the waits use `interrupt()`;
- the routing nodes return `Command(goto=…, update=…)`;
- events still go through `get_stream_writer()`.

`check_start` and `start` are Task 3. Until then, `wait_choice` on `start_trip` routes to `start`, which emits `trip_started` and goes to `wait_riding`.

- [ ] **Step 1: Re-point the fakes and write the new flow tests.**
  - `fakes.Chat.say()` builds a `TurnInput` and runs `run_turn` on one `Conversation`, with one compiled graph and an `InMemorySaver`.
  - `Chat.conversation` returns `(await graph.aget_state(config)).values["chat"]`. It becomes an async helper, `await chat.state()`; update the tests that read `chat.conversation` to use it.
  - New tests in `test_graph_flow.py`:

```python
async def test_the_first_turn_reaches_wait_rider_then_answers()   # one ask_time text, waiting_at == "rider"
async def test_gate_1_only_this_cards_confirm_plans()              # old card id: no events but done, still at "places"
async def test_a_typed_correction_at_gate_1_goes_back_to_places()  # new destination → find_places → new card
async def test_unknown_action_at_a_wait_changes_nothing()           # replan at "places": no events, still "places"
async def test_resuming_a_wait_twice_replays_nothing()              # Review Focus 5: tool calls and events counted
async def test_start_trip_rides_and_replan_plans_from_gps()         # trip_started{option_id}; replan → options; origin = GPS
async def test_start_trip_for_an_option_not_shown_says_start_old()
async def test_a_new_destination_while_riding_starts_a_new_trip()   # Review Focus 3: riding cleared, gate 1 again
async def test_off_topic_returns_to_the_same_wait()
async def test_arrived_while_riding_ends_and_deletes_the_conversation()  # no thread in the checkpointer; store.get → None
async def test_fresh_start_ends_from_every_wait()                        # parametrized: rider, places, choice, riding
async def test_arrived_before_riding_changes_nothing()
```

- [ ] **Step 2: Run** `uv run pytest -q --no-cov`. Expected: the new tests FAIL. The re-pointed old tests fail too, on `run_turn`'s new signature.

- [ ] **Step 3: Implement** `build_graph`, the wait nodes, `run_turn` and `StartTrip`. Move today's `next_step` logic into `understand`'s routing; the waits route their own actions, so there is no `apply_action` node any more. `explain` and off-topic go back to `waiting_at`.

- [ ] **Step 4: Run** `uv run pytest -q --cov=assistant --cov-fail-under=100`. Expected: all pass, 100%.

- [ ] **Step 5: Commit:** graph.py (and nodes.py), fakes.py, the graph tests.

### Task 3: gate 2: the live check before riding, and failure recovery

**Files:**
- Modify: `services/assistant/src/assistant/graph.py` (or `nodes.py`): `check_start`
- Modify: `services/assistant/src/assistant/words.py`: `start_gone`, `start_old` (exact text in Global Constraints)
- Test: `tests/test_graph_flow.py`, `tests/test_words.py`

**Interfaces:**
- Consumes: Task 2's graph, `run_turn`, `StartTrip`.

**`check_start`:** `check_journey(shown.leg_refs())` for the chosen option.
- **Catchable** means `check["catchable"]` is true. Then → `start`.
- **Not catchable:** `start_gone`, then → `plan` (fresh options, `wait_choice`).
- **`TransitUnavailable`, or the tool's timeout:** → `start`, with the text `as_planned` emitted before `trip_started`.
- **`TransitRefused`** (the trip is gone from the timetable): treated as not catchable.

- [ ] **Step 1: Write the failing tests:**

```python
async def test_gate_2_catchable_starts()                 # one check_journey call, then trip_started
async def test_gate_2_bus_gone_gives_fresh_options()     # texts[0] == say("start_gone"), an options event, waiting_at "choice"
async def test_gate_2_transit_down_starts_as_planned()   # texts == [say("as_planned")], then trip_started
async def test_a_double_start_starts_once()              # Review Focus 1: two start_trip turns → one trip_started
async def test_a_failed_turn_resumes_from_the_last_wait()  # Review Focus 2: model raises RuntimeError once inside check_start;
    # the turn yields error; the next start_trip resumes at "choice" and starts
```

- [ ] **Step 2: Run** `uv run pytest tests/test_graph_flow.py -q --no-cov`. Expected: FAIL.

- [ ] **Step 3: Implement** `check_start`, and the failure path in `run_turn`:
  - An exception propagates, as today; api.py turns it into an `error` event.
  - `resume_from` is left at the last wait's checkpoint, so the next request resumes there.

- [ ] **Step 4: Run** `uv run pytest -q --cov=assistant --cov-fail-under=100`. Expected: all pass.

- [ ] **Step 5: Commit:** graph.py (nodes.py), words.py, the tests.

### Task 4: the chat API: one input path, store expiry, contract

**Files:**
- Modify: `services/assistant/src/assistant/api.py` (`ChatIn.action` union gains `StartTrip` and `End`; `_turn` builds `TurnInput` and `Services`, and calls `run_turn(state.graph, conversation, …)`)
- Modify: `services/assistant/src/assistant/main.py`:
  - `app.state.checkpointer = InMemorySaver()`;
  - `app.state.graph = build_graph(checkpointer)`;
  - the store's `on_drop` → `checkpointer.adelete_thread`.
- Modify: `contracts/openapi/assistant.json` (the new action; the event list in the docstring gains `trip_started`)
- Test: `tests/test_chat_api.py`

**Interfaces:**
- Consumes: Task 2's `build_graph`, `run_turn`, `TurnInput`, `Services`, `StartTrip`; Task 1's store `on_drop`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_start_trip_action_is_accepted_and_streams_trip_started()
def test_end_action_ends_the_conversation_and_later_requests_404()
def test_a_button_without_a_conversation_is_still_422()
def test_an_expired_conversation_is_404_and_its_thread_is_deleted()   # clock past ttl; checkpointer has no thread
def test_the_docstring_lists_trip_started()                            # via the OpenAPI description
```

- [ ] **Step 2: Run** `uv run pytest tests/test_chat_api.py -q --no-cov`. Expected: FAIL.

- [ ] **Step 3: Implement.** Write the contract first: add `StartTrip` and regenerate.

- [ ] **Step 4: Run** `uv run pytest -q --cov=assistant --cov-fail-under=100`. Also run the contract check, `uv run python -m assistant.openapi ../../contracts/openapi/assistant.json`, then `uv run pytest tests/test_openapi.py -q --no-cov`. Expected: all pass.

- [ ] **Step 5: Commit:** api.py, main.py, assistant.json, test_chat_api.py.

### Task 5: web: "התחלה" asks the assistant first

**Files:**
- Modify: `services/web/src/lib/types.ts` (`Action` gains `{ type: "start_trip"; option_id: string }` and `{ type: "end"; reason: "arrived" | "fresh_start" }`)
- Modify: `services/web/src/lib/use-chat.ts`:
  - `endConversation(reason)` sends `end` if there is a conversation and drops the id;
  - for `fresh_start` it also resets the items (`dispatch({type: "reset"})`, a new reducer case back to `initial`).
- Modify: `services/web/src/components/chat-shell.tsx`: a "שיחה חדשה" button in the header (`strings.chat.freshStart`), shown once the chat has items, calling `endConversation("fresh_start")`.
- Modify: `services/web/src/components/trip-screen.tsx`: an `onArrived` prop, called once when `current_leg === null` is first seen; `chat.tsx` passes `() => endConversation("arrived")`.
- Modify: `services/web/src/lib/sse.ts` (`ServerEvent` gains `{ event: "trip_started"; data: { option_id: string } }`)
- Modify: `services/web/src/lib/chat-state.ts` (state gains `started: { option_id: string; at: string } | null`, set by `trip_started` with `at` = the arrival time)
- Modify: `services/web/src/components/chat.tsx`:
  - `onStart(journey)` sends `{action: {type: "start_trip", option_id: journey.id}}`;
  - an effect opens the trip screen when `state.started` changes, with the journey from the newest options whose `id` matches, `startedAt = started.at`.
- Modify: `services/web/e2e/mock-services.mjs` and `e2e/fixtures/assistant-turns.json` (answer `start_trip` with `trip_started`)
- Test: `src/components/chat.test.tsx` (or `review-fixes.test.tsx`, where the trip-screen opening is tested today), `src/lib/chat-state.test.ts`

- [ ] **Step 1: Write the failing tests:**

```tsx
it("התחלה sends start_trip and opens the trip screen only on trip_started")
it("fresh options instead of trip_started: no trip screen, the new cards show")
it("a failed start request: no trip screen, the connection error shows")
it("replan after the conversation expired (404): the error shows, the trip screen stays usable")  // Review Focus 4
it("arriving sends end arrived once and the next message starts a new conversation")
it("שיחה חדשה sends end fresh_start, clears the chat to the opening screen, and the next message has conversation_id null")
```

- [ ] **Step 2: Run** `npx vitest run src/components/chat.test.tsx src/lib/chat-state.test.ts`. Expected: FAIL.

- [ ] **Step 3: Implement** the above.

- [ ] **Step 4: Run** `npm run lint && npm run typecheck && npm test && npm run build && npx playwright test`. Expected: all pass; the e2e "chat to trip screen" still opens the trip screen.

- [ ] **Step 5: Commit:** the web files and the e2e mock and fixture.

### Task 6: docs

**Files:**
- Modify: `docs/spec.md`:
  - §3: the sequence gains "התחלה → start_trip → check_journey → trip_started";
  - §4: the assistant row and "Agent (LangGraph)" describe one run per conversation, the waits, the two gates and riding; link `docs/chat-graph.md`;
  - §6: conversation state is the graph's checkpointed state, 1 h, deleted at END (arrived or a fresh start);
  - §9: the agent row gains the gates and riding.
- Modify: `CLAUDE.md` (the assistant layout line: "LangGraph chat agent, one run per conversation, owns no data") and `.claude/skills/agent-node/SKILL.md`. A node is a work node or a wait; waits do nothing before `interrupt()`; routes are `Command(goto=…)`; tests resume one thread.
- Check: the table in `docs/chat-graph.md` lists exactly the code's graph nodes.

- [ ] **Step 1: Write the check** as a test, `tests/test_graph_doc.py`. Parse the node names (the backticked names in the second column) from the "Each box in the code" table in `docs/chat-graph.md`. They must equal `build_graph(InMemorySaver()).get_graph().nodes` minus `__start__` / `__end__`. The Mermaid diagram itself stays the simple overview; the table is what's checked.
- [ ] **Step 2: Run** `uv run pytest tests/test_graph_doc.py -q --no-cov`. Expected: PASS, or fix whichever side is wrong.
- [ ] **Step 3: Edit** the spec, CLAUDE.md and the skill. Run `uv run --project services/transit ruff format --check .` from the repo root. Expected: clean.
- [ ] **Step 4: Commit:** the docs, the test, this plan, the design.
