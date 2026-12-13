# The whole chat as one LangGraph flow: design

> **Replaced on 2026-12-13** by an agent loop with two gates: [chat graph](../../chat-graph.md). The user chose a more natural chat over fixed steps; the two gates stay.

Branch `fix/polish` (with the place-choice work). Changes spec §3 (user flow), §4 (assistant, chat API, agent), §6 (conversation state) and §9 (agent tests).

## Why

The chat's behaviour should be fixed by the graph, not by the model or by flags scattered through the code (the user's reason: determinism).

Today LangGraph runs only one message at a time:
- **Each request starts a fresh mini-graph:** `understand` or `apply_action`, then one of `ask` / `confirm` / `plan` / `explain`, then the end.
- **The conversation lives outside LangGraph,** in `ConversationStore`. Where it stands is rebuilt each turn from hand-kept fields: `asked`, `confirmation`, `place_question`, `chosen`, `shown`, `walk_offered`.
- **The assistant never hears about "התחלה":** web opens the trip screen by itself.

## What the user decided

- **One graph run per conversation,** from the first message until the rider is riding (**approach A**):
  - It pauses with LangGraph's `interrupt()` wherever it waits for the rider.
  - Each chat request resumes it with `Command(resume=…)`.
  - Its state is kept by LangGraph's in-memory checkpointer.
- **After "התחלה" the graph waits in a `riding` step.** "Missed the bus" or "plan again from here" (`replan`) resumes it into planning from the rider's GPS.
- **The graph ends (END) in two ways:** when the rider **arrives** (the trip screen sees the last bus done), or whenever the rider asks for a **fresh start**. The conversation is then deleted, and the next message starts a new one.
- **Two approval gates** (human-in-the-loop on a risky step). The graph cannot pass either without the rider's explicit yes for exactly what is shown:
  1. **The places:** the map card's אישור, with those exact two places (a tapped stop included).
  2. **The trip:** "התחלה" on one option card, for that exact route.

## Approaches

- **A. One run per conversation that pauses and resumes (chosen).** The graph is the flow diagram, waits included. Every way back is an edge, and the hand-kept fields become graph state.
  - Cost: a resumed step re-runs from its top. So each wait is its own node, with nothing before `interrupt()` that has side effects.
  - LangGraph's `InMemorySaver` never forgets on its own, so expiry is ours.
- B. A graph run per message from START, routed by a saved `phase` field. Simpler, but the flow lives in a variable, not in the graph's shape: today's design with storage moved.
- C. Today's code plus a start action and a riding phase. Doesn't make the chat a LangGraph flow.

## Behaviour that must not change

The words, events and rules of today's chat stay; existing tests are re-pointed, not rewritten in meaning:
- the sentences (`words.py`), the model's `understand` / `choose_places` / `explain`, and the checks on them;
- the events: `conversation`, `text`, `confirm_places`, `options`, `walk_suggestion`, `error`, `done`;
- off-topic → "I can help with bus trips";
- one place question at most;
- walking suggested once per trip;
- `set_sort`, `by_bus`, "later", "less walking", "more walking";
- explaining a shown bus, with its number check and fallback;
- any number in a reply comes from a tool;
- the 1-hour conversation lifetime;
- one turn at a time per conversation.

## The graph

The state is one `TypedDict` (`ChatState`) holding what `Conversation` and `Trip` hold today:
- the trip fields;
- `lang`;
- `chosen` and `place_question`;
- the shown journeys;
- `walk_offered` and `prefers_bus`;
- `refused_gps`.

Plus:
- `card`: the id of the card the rider may act on now, map or options;
- `riding`: the started journey, or null.

Per-request inputs (`message` / `action`, `location`, `selected`, `now`) arrive as the resume value. The services (model, transit, settings, trace) come through LangGraph's runtime context (`context_schema`), not state.

**Waits (each one an `interrupt()` and nothing else):**

| Node | Waits for | Then |
|---|---|---|
| `wait_rider` | a message (after a question, or at the very start) | `understand` |
| `wait_places` | **gate 1**: the map card's אישור for card `card`, or a message | אישור → `plan`; a message → `understand` |
| `wait_choice` | **gate 2**: "התחלה" on a shown option, `set_sort`, `by_bus`, or a message | התחלה → `check_start`; set_sort → `plan`; by_bus → `plan`; a message → `understand` |
| `wait_riding` | `replan`, `end`, or a message | replan → `plan` (origin = GPS, time = now); end → END; a message → `understand` |

**Work nodes** (today's node bodies, split where a wait used to be implicit):
- `understand`: reads the message (the model) and merges what it says into the trip, as `_merge` does now. Its route:
  - off-topic → say so, back to the wait it came from;
  - a question about a bus → `explain`;
  - an answer to a place question → `find_places`;
  - something missing → `ask`;
  - places not confirmed → `find_places`;
  - otherwise → `plan`.
- `ask` → `wait_rider`.
- `find_places`: searches (`find_place`).
  - nothing found → `not_found`, then `wait_rider`;
  - else → `choose_places`.
- `choose_places`: the model picks or asks (place-choice design).
  - a question → `wait_rider`;
  - picked → emits `confirm_places` with a new `card` id → `wait_places`.
- `plan`: calls `plan_journey`.
  - a walk suggestion → `wait_choice` (the walk card's buttons are its actions);
  - options → `wait_choice`;
  - a refusal → `ask` (as `_ask_again` does now).
- `explain` → back to the wait it came from (`wait_choice`, or `wait_riding` for the riding route).
- `check_start`: **gate 2's check.** `check_journey` on the chosen option.
  - catchable → `start`;
  - the first bus gone or a change broken → a fixed sentence (new key `start_gone`), then `plan` again, which shows fresh options;
  - transit unavailable → `start`, with the sentence `as_planned`.
- `start`: emits a new event **`trip_started`** `{option_id}` and sets `riding` → `wait_riding`.

**Ending:** every wait also takes the action `end` `{type: "end", reason: "arrived" | "fresh_start"}`.
- It goes to END and emits nothing more than `done`.
- `arrived` is accepted only at `wait_riding`; elsewhere it is a stale button (nothing changes).
- `fresh_start` is accepted at every wait.
- After END, `run_turn` deletes the thread (`checkpointer.adelete_thread`) and the store drops the conversation. The next request with that id gets 404, and web has already dropped the id.

"Where it came from" is a state field (`waiting_at`), set by each wait node before its interrupt. It is the only bookkeeping field left.

**Old buttons:**
- A button whose card id isn't `card` is not approval. The graph shows where the trip stands, as today's "old map" rule does, and waits where it was.
- An action that the current wait doesn't take (for example `confirm_places` while riding) is treated the same way.

## The chat API (`api.py`)

- **Starting:** a new conversation creates a thread (`thread_id` = conversation id) and runs the graph from START with the first input.
- **Resuming:** later requests stream `graph.astream(Command(resume=input), config, stream_mode="custom", context=…)`.
- **Locking:** the per-conversation lock stays.
- **What `ConversationStore` keeps:** only the id, the lock and last-used time. Expiry also calls `InMemorySaver.adelete_thread(id)`, so a conversation is gone after 1 hour, as now.
- **The request body** keeps its shape. It gains two actions:
  - `start_trip` `{type, option_id}`, where `option_id` is the shown option's `id`;
  - `end` `{type, reason: "arrived" | "fresh_start"}`.
- **Contract:** `contracts/openapi/assistant.json` gets the new action and the `trip_started` event description; the contract is written first, as usual.

## Web

- **"התחלה" sends `start_trip`** and shows a short waiting state on the button.
- **The trip screen opens on `trip_started`** for that option id, with `startedAt` = the time it arrived.
- **If text and fresh `options` come instead** (the bus is gone), the chat shows them as usual and the trip screen does not open.
- **If the request fails,** the trip screen does not open, and the connection error shows as for any failed send.
- **"Back to the chat" from the trip screen** sends nothing; the graph stays in `riding`. The trip screen's "plan again from here" sends `replan`, as now.
- **Arrived:** when the trip screen first sees the rider arrived (`current_leg === null`), web sends `end` `arrived` once, then drops the conversation id. The trip screen stays as it is.
- **Fresh start:** a "שיחה חדשה" button in the chat header. It sends `end` `fresh_start` (if there is a conversation), drops the conversation id, and clears the chat back to the opening screen.

## Tests

- **Graph tests** (fake model, fake transit), as now, with a helper that resumes the same thread:
  - every existing scenario still passes;
  - gate 1: only that card's אישור plans; an old card's button doesn't; a typed correction goes back to finding places;
  - gate 2: `start_trip` with a catchable route → `trip_started` and riding; with the first bus gone → `start_gone` plus fresh options, not riding; transit down → `trip_started` plus `as_planned`; an unknown option id → not approval;
  - riding: `replan` → new options from GPS; a new destination while riding → a new trip.
  - ending: `end` `arrived` while riding → END, the thread deleted, the conversation 404s; `fresh_start` from each wait → END; `arrived` before riding → nothing changes.
- **Structure:** each wait node does nothing before `interrupt()`. A test resumes the same wait twice and checks that no event or tool call repeats.
- **Expiry:** a conversation past 1 h is gone from the store and from the checkpointer.
- **web:**
  - "התחלה" sends `start_trip` and opens the trip screen only on `trip_started`;
  - fresh options instead → no trip screen;
  - a failed request → no trip screen.
  - Playwright's mock assistant answers `start_trip`.
- **Spec §9** gains the two gates and riding.

## Details settled after review

- **Restarts and lost conversations.** The saver is in memory, as conversations are today, so a restart loses them, as it does now.
  - An unknown `conversation_id` still gets 404.
  - Web then drops the id; the next message starts a new conversation (`use-chat.ts`, unchanged).
  - A rider who is riding keeps the trip screen: it calls transit directly, never the assistant.
  - Their `replan` gets 404. Web then shows the connection error, and the rider writes where they are going again.
- **One input path.** The graph's first node is `wait_rider`.
  - A new conversation first runs the graph from START up to that interrupt, which emits nothing.
  - Then it resumes with the first input, exactly like every later request.
  - A button with no conversation is still refused (400), as now.
- **Every wait takes a message.** A message goes to `understand` from any wait. So "why is the 40 orange?" can be asked at any wait; with nothing shown, it gets `plan_first`, as now. `selected` arrives with the message, as now.
- **Which actions each wait takes:**

  | Wait | Takes |
  |---|---|
  | `wait_places` | `confirm_places` for card `card` |
  | `wait_choice` | `start_trip` for a shown option, `set_sort`, `by_bus` |
  | `wait_riding` | `replan` |
  | `wait_rider` | messages only |

  - **Any other action, or a stale card id:** nothing is said and nothing changes. The graph stays at the same wait, and the request ends with `done`. This holds even if old buttons are pressed; web only enables the newest card's buttons anyway.
  - **One exception:** `start_trip` for an option not on the newest cards gets the fixed sentence `start_old` ("this option is no longer shown; pick from the latest list"), so the rider's tap isn't silent.
- **State is data.** `ChatState` holds today's fields, including `asked`, the shown journeys (`ShownJourney` / `ShownLeg`) and the place-choice `Place` / `PlaceQuestion` / `Result`.
  - They may stay dataclasses if LangGraph's serializer round-trips them. A test saves a state through the checkpointer and reads it back equal.
  - Otherwise they become plain dicts.
- **Failures and disconnects never leave a conversation half-way.**
  - Expected failures stay inside the nodes, as today: the model down, transit down or refusing. The node says so (`transit_down`, the model fallbacks) and goes back to the wait it came from.
  - An unexpected exception, or the browser disconnecting mid-turn, works like this: the store keeps, for each conversation, the checkpoint id of its last wait (saved after every turn that ended at a wait). The next request resumes from that checkpoint, so the rider is where they were before the failed turn.
  - A test makes a node raise once, then resumes and sees the earlier wait.
- **`trip_started`** carries the `option_id`. Web looks the journey up in the options it holds (the card the rider tapped) and opens the trip screen with it.
- **Gate 2's check** uses the transit tool's existing timeout (`transit_timeout_s`) and the turn's trace. Running out of time counts as "transit unavailable".

## Left to the builder

- Exact node names and file split (for example `graph.py` for the wiring, `nodes.py` for the bodies), within the flow above.
- How today's tests are re-pointed (a `Chat` helper that keeps one thread).
- The words of `start_gone` (he/en), in the style of `words.py`.

## My calls (not discussed)

- The gate-2 live check, and its three outcomes above.
- "Back to the chat" from the trip screen sends nothing.
- `start_trip` takes the option's `id`; web waits for `trip_started` before opening the trip screen.
- Services go through LangGraph's runtime context, not state, so state holds only data.
- `ConversationStore` stays as a thin index for the lock, the expiry and the last wait's checkpoint.
