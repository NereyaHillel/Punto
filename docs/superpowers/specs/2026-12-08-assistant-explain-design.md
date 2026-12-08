# Step 10: explanations, number check, tracing and agent evals (design)

Workflow step 10 in [docs/workflow.md](../../workflow.md). Spec: FR5, [§3](../../spec.md#3-user-flow) ("why orange?"), §4 (agent), §9 ("Agent"). Builds on step 9's chat.

## Intent

A rider asks *"why is it orange?"* and gets a short answer in their language that uses only transit's figures. The developer can see every chat turn in Langfuse, and can check the real model's behaviour on demand.

## Approaches

- **A. The model writes 2-3 sentences from transit's figures; code checks them (picked by the user, and the spec's way).** Natural, handles related questions. The check catches invented numbers, **not** a real number used wrongly or a false claim in words.
- **B. Fixed sentences only.** Can't be wrong, but stiff and only about the colour; drops the number check.
- **C. The model picks reasons, code words them.** Safer than A, still not open.

## Decisions (user, 2026-12-08)

- **Deploy on one `t3.xlarge`:** Punto and a self-hosted Langfuse (its repository cloned there, run with Docker Compose). Punto itself may move to containers later. Setting it up is the deploy step.

## Facts

- Colour is a property of a bus at a stop (`next_buses`); the thresholds behind it are **not** in transit's answer.
- Reliability may still be `calculating` when the rider asks.
- `langfuse` (Python) is at 5.3.0 and needs a Langfuse server ≥ 4.59.0. Self-hosted Langfuse prices only models it has a definition for.
- Langfuse's compose file publishes ports **3000** and **5432**, which Punto's web app and Postgres use.

## Goals

- *"Why orange?"*, *"is it reliable?"*, *"will I make it?"* about a shown option, answered in 2-3 sentences.
- No number in a reply that transit didn't give: one retry, then fixed sentences.
- A trace per chat turn with each model call and tool call.
- Scripted conversations against the real model, run by hand.

## Non-goals

Questions about buses that weren't shown; general knowledge; remembering earlier explanations; installing Langfuse on the EC2; running evals in CI.

## Anti-goals

- A reply with a made-up figure, or in the wrong language.
- Tracing that slows, breaks or blocks the chat when Langfuse is down or not configured.
- The explanation inventing reasons transit's rules don't have.

## Design

### Which bus

The request gains an optional `selected`: `{"trip_id"}`, the card the rider has open. The assistant keeps the options it last showed and picks: a line number named in the question → else `selected` → else the first option. The answer names the line. No options shown yet → a fixed sentence saying to plan a trip first.

### Facts for the model

`next_buses` and `stop_reliability` (for the boarding hour) are called by code. The assistant passes the model a small object: line number, stop name, the trip's bus (minutes, expected time, colour, GPS age, delay, on-time %), reliability figures with their window, and the colour rule. If the trip isn't among the next buses, or figures are `calculating` or unavailable, the object says so.

**transit change:** `next_buses` / arrivals gain `colour_rule` (`gps_fresh_min`, `gps_stale_min`, `on_time_pct_green`); reliability gains `window_days`.

### Writing and checking

- The model (same Bedrock model) gets the question, the facts, the reply language and how colour works; it has no tools.
- **Check:** every number in the reply (including times and percentages) must appear in the facts; a Hebrew reply must contain Hebrew and an English one must not be mainly Hebrew; at most a set length.
- Fails → **one retry** naming what was wrong → still fails → **fixed sentences** that list the facts (colour, GPS age, on-time % and the thresholds) without judging them, so no rule is copied into the assistant.
- Model refuses or is unavailable → the same fixed sentences. Transit unavailable → the usual error event.
- Numbers written as words ("two") aren't caught; the model is told to use digits.

### Tracing

- Langfuse SDK: one trace per turn (conversation id as the session), a generation per model call with token usage, a span per tool call, and whether the number check passed or fell back.
- **Off unless the keys are set.** Sent in the background; any Langfuse failure is logged and ignored. Tests and CI run without it.
- Recorded: messages, replies and tool answers. **Not recorded: the rider's coordinates.** (My call.)
- Cost needs a model definition for the Bedrock model name in your Langfuse project; documented, not coded.

### Evals

`services/assistant/evals/`: about 15 scripted conversations in Hebrew and English, run by hand against the **real model with saved transit answers** (repeatable, cheap): asks when the time is missing, no `plan_trip` before confirmation, refinements, off-topic, language, explanations with no invented number, prompt-injection attempts. A report with pass/fail, tokens and cost estimate; the model is overridable to compare Haiku.

### Spec changes

§4: `selected`; `colour_rule` and `window_days`. §7: one `t3.xlarge` with self-hosted Langfuse in Docker, its ports moved. `docs/workflow.md` deploy step: installing Langfuse.

## Tests (step is done when these pass)

Fake model: an invented number is retried then replaced; a correct answer passes; wrong language falls back; each template (no GPS, no reliability data, calculating); which bus is picked; question before any options; model down → fixed sentences; tracing off by default, and a broken tracer doesn't break a turn. The evals pass against the real model. Coverage 100%.

## Measured and changed (2026-12-08, real model and transit)

- **Evals:** 16 conversations, all pass on Sonnet 5.5 (about 9¢ a run).
- **Found: the planned bus had already left.** Line 65 was 13 minutes early and past the rider's stop while the planner (timetable only) still offered it. Arrivals dropped it silently, and the model, given no bus, made up "why it's orange". **Changed:** arrivals report `passed` buses; with no bus to colour the chat uses fixed sentences (passed, with the next one; or not listed yet) and doesn't call the model.
- **Changed:** facts say "minutes early/late" instead of a signed delay, and the model is told not to mention data names.
- **Real replies** (live line 64): correct colour (the model corrected "why orange?" to red), 2.4-8 s. They run to 4-5 sentences, above the 2-3 asked for.
- **Left for later:** the trip planner can still offer a bus that has passed; cards and the chat show it only when asked about it.
