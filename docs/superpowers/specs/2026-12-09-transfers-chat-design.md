# Transfers in the chat and the cards (design)

Workflow step 12b, PR 2 (`feat/transfers-chat`). PR 1 (merged) gave transit trips with changes and the route's trust: [transfers design](2026-12-09-transfers-design.md) (§7 API, §8 MCP and assistant, §9 web). This PR moves the assistant and the web to them and removes the one-bus planner. Mockup approved by the user (2026-12-09): [Punto: option cards with changes](https://claude.ai/artifact/JsANG19vmu9Pn1UaUXhJ9a); its source is in [mockups/transfers-chat/](mockups/transfers-chat/) (`options.dc.html`, `short-walk.dc.html`: static HTML, readable as is).

## Intent

A rider who needs a bus always gets buses: with changes when there is no direct line, and with walking beside them, never instead of them unless the walk is short. Each card says how much to trust the whole route and why, in one line, and what happens if a change is missed. The chat never repeats the same sentence to a different request (the Barkat → Shoham screenshot).

## Decisions taken with the user

- Everything in the transfers design's "Decisions" and its route-colour table (spec §2).
- The mockup's look (both screens):
  - Closed card: the line plates in order, an arrow between them, the walk between stops as a small walker icon and its minutes; leave, arrive and total minutes; the route's colour as a badge with words and a shape: green filled circle **"אפשר לסמוך"**, orange half circle **"כדאי לשים לב"**, red triangle **"לא כדאי לסמוך"** (a triangle, so it is never confused with one bus's dashed "timetable only" mark).
  - The reason line under the times, in the badge's colour, built from `trust_reason` (e.g. "חיבור צפוף בבן גוריון/האלה: קו 173 מאחר לפעמים 6 דק', יש לכם 4.").
  - The fallback only when a change is `tight` or `likely_miss`: "אם תפספסו: ה-444 הבא בעוד 55 דק'."
  - Open card: the trip as a vertical line: for each bus, its line, boarding stop and time, how its minutes are known (the step 12 marks), and its on-time % at that stop; between buses a dotted segment: where to get off, the walk (metres and minutes) and the minutes to spare.
  - A dashed walking line above the cards: "או ללכת ברגל: N דק'".
  - Short walk: the assistant says "הכי מהיר ללכת: בערך N דקות." with a button **"באוטובוס בכל זאת"**; the button or any "I want the bus" message ("לא רוצה ללכת", "באוטובוס") shows the bus cards, the walking line kept above them.
  - No buttons in the reason line: "why orange?" is asked in the chat.
  - A closed card shows no live minutes (leave and arrive times only); the open card shows each bus's "בעוד N דק'" from the check.

## Goals

- The assistant plans with `plan_journey`, answers questions with `check_journey` (and `stop_reliability` for the bus asked about), and keeps every number from tool results (CLAUDE.md).
- The web shows journeys as in the mockup, refreshes each card with `POST /api/v1/journey-checks` every 30 s while the page is visible, and computes nothing (it renders transit's fields and fills Hebrew templates with them).
- `/v1/trip-plans`, MCP `plan_trip` and the code only they use are gone.

## Non-goals

- The trip screen (step 13) for journeys: it follows this contract later.
- The deferred minors of PR 1 (search-run budget, midnight roll, event-loop work in `to_journey`, hard-coded 3 legs), except where this PR touches the same code.
- English UI (the interface stays Hebrew; the assistant answers in the rider's language).

## Anti-goals

- The chat repeating "walking is faster" after the rider asked for a bus.
- A card whose colour or numbers the web worked out itself.
- An explanation with a number not in the tool results, or about a different bus than the one asked about.
- A card that shows the plan's colour forever after live data changed it.

## Approaches

There is one sensible way, because PR 1 fixed the contract: the assistant calls the new MCP tools and emits their answers; the web renders them and polls the check. Alternatives considered and dropped: the web asking transit for the plan directly (breaks "the assistant plans" and the chat's state); keeping v1 beside v2 (two planners to maintain, and the stuck "walk_faster" answer stays reachable).

## Design

### 1. Assistant

- **Tools** (`transit_tools.py`, `tracing.py`): `plan_journey(args)` replaces `plan_trip`; new `check_journey(legs, open)`; `next_buses` and `stop_reliability` stay.
- **Trip state** (`state.py`): `prefers_bus: bool` (default false). Set by a new action **`by_bus`** (`{"type": "by_bus"}`, from the button) or by the understand step's new `change: "by_bus"` (the rider declines walking or asks for the bus). It stays for the rest of the trip; a new destination (`plan_trip` intent) resets it.
- **Plan node**:
  - Calls `plan_journey` with the trip as today.
  - `walk_suggested` and not `prefers_bus`: says **`walk_only`** ("הכי מהיר ללכת: בערך {minutes} דקות.") and emits **`walk_suggestion`** `{walk_min}`; no `options` event. The rider's next "bus" message or the button sets `prefers_bus` and plans again.
  - Otherwise emits **`options`**: transit's answer as is, plus `sort`, `time`, `time_type`, and `walk_line`: `walk_direct.walk_min` when it is at most `walk_line_max_minutes` (assistant setting, 60), else null. Then one summary sentence (below).
  - Remembers the shown options as `ShownJourney` (option `id`, and per leg: line number, `line_ref`, trip id, service date, board and alight codes and `stop_index`es, boarding stop names and time).
- **Sentences** (`words.py`, he/en):
  - `options_one` / `options_many`: the first option's lines joined ("קו 173 ואז קו 444" / "line 173, then line 444") and its leave time.
  - `walk_only` as above; `by_bus_ok` ("בסדר, באוטובוס.") before the summary when the plan follows a bus request.
  - `no_route`: "I found no bus for this trip, even with changes. Try another time, or say \"more walking\"." (no "direct").
  - `no_service`: the next journey's lines and time.
  - `walk_faster` is removed.
- **Understand** (`understand.py`): `change` gains `by_bus`; the prompt says when ("the rider wants a bus rather than walking: 'לא רוצה ללכת', 'באוטובוס', 'when is the bus?' after walking was suggested").
- **Explain** (questions about a shown option):
  - Pick: a line the rider names → the shown option (the selected one first) with a leg of that line, and that leg; else the selected option (`selected` = option id) and its first leg; a line not shown → `line_not_shown` as today.
  - Facts: `check_journey` for the option's legs (trust, `trust_reason`, connections, each leg's state), and `stop_reliability` for the leg asked about. Code builds the facts dict; the model writes 2-3 sentences; `check.problem` covers the new numbers (slack, delays, fallback, on-time %, minutes).
  - Fixed sentences when the model's words can't be used: one per `trust_reason.kind`, filled from its fields, plus the leg's minutes and source.
  - The prompt's colour paragraph is replaced by the route rule (green: can count on it; orange: should work, something uncertain; red: more likely to fail than not).
  - A leg that has passed (`passed: yes|maybe`) keeps today's fixed sentences.
- **Chat API** (`api.py`): `selected` is `{option_id}` (was `{trip_id}`); `by_bus` joins the actions. OpenAPI regenerated.
- **Evals** (`evals/`): cases for a trip with a change, the short-walk suggestion then "לא רוצה ללכת", and "why orange?" on a tight change. Run by hand (costs money), not in CI.

### 2. Web

- **Types** (`lib/types.ts`): `Journey`, `Leg`, `Connection`, `Reason`, `Trust`, `Source`, `OptionsData` (v2 + `walk_line`), `JourneyCheck`.
- **Route handler** `POST /api/v1/journey-checks` → transit `POST /v1/journey-checks`, with the same upstream rules as the other routes (bounded body, expected content type, timeout, problem+json). `/api/v1/arrivals` stays (step 13 and others).
- **Live data** (`lib/use-journey.ts`, replacing `use-live.ts`): for every card, POST the check on mount and every 30 s while the page is visible (and when it becomes visible again), `open: true` for the open card; the open card also asks `reliability` for each leg's boarding stop (as step 12 does for one). Replaced lists stop polling (step 12's rule). Until the first answer the card shows the plan's `trust` and `trust_reason`; then the check's.
- **Cards** (`option-card.tsx`, `confidence.tsx`):
  - As the mockup.
  - The reason line is a template per `trust_reason.kind` in `strings.ts`, filled with its fields; no field → no line.
  - The fallback line shows for a connection whose `risk` is `tight` or `likely_miss` and whose `fallback_min` is set.
  - `catchable: false` shows "האוטובוס כבר עבר" or "ההחלפה כבר לא תצליח" with the fallback.
  - A leg's mark uses `source` (filled / half / dashed, as step 12).
- **Walk suggestion item** (`chat-state.ts`, `chat.tsx`): `walk_suggestion` renders the "באוטובוס בכל זאת" button under the assistant's sentence; it sends the `by_bus` action (disabled while busy, like the sort switch). `walk_line` renders the dashed walking line above that options list.
- **Selected**: the open card's option `id`.

### 3. Transit clean-up

- Remove `POST /v1/trip-plans` (route, models, `trip_plan`), MCP `plan_trip`, and the code only they use (the v1 rules and queries in `planner.py` and `trip_candidates.py`). Keep what the journeys, live data and tracking import (walking rule, distances, `PlanRequest`, `Candidate`, `StopPoint`, `Point`, `TZ`, `instant`, `service_windows` and the like). Delete their tests and the planner fixture only if nothing else uses them.
- Contract regenerated; `test_api_conventions` still requires a `/v1/` and a `/v2/` path.
- Coverage stays at 100% (CI gate).

### 4. Docs

- Spec §3 sequence diagram and §4 tool table: `plan_journey` / `check_journey` instead of `plan_trip`; the expanded card calls journey checks; §9 tests.
- Workflow: step 12b done when this PR merges.
- Transfers design: "v1 removed" noted.

## Tests

- **Assistant** (fake LLM, fake transit):
  - The plan emits `options` with legs and `walk_line`, and the summary joins the lines.
  - `walk_suggested` gives `walk_only` and `walk_suggestion`, no options.
  - Then "לא רוצה ללכת" (understood `by_bus`) or the `by_bus` action gives the options with `by_bus_ok`.
  - The Barkat → Shoham conversation (three different messages) never repeats a sentence.
  - `no_route` / `no_service` sentences.
  - Explain: a named line picks that leg; `selected` picks the option; facts come from `check_journey` + `stop_reliability`; a number outside the facts is rejected and the fixed sentence for each `trust_reason.kind` is used.
  - The chat API accepts `selected.option_id` and the `by_bus` action; `selected.trip_id` gets 422.
- **Web** (vitest):
  - Cards with 1, 2 and 3 legs: plates, walks, badge words and shapes, reason line per kind, fallback only for risky changes.
  - The open card's leg timeline with source marks and per-leg reliability.
  - The check: polled on mount and every 30 s, again when the tab returns, `open` only for the open card, its trust replacing the plan's, `catchable: false` text, aborted on unmount.
  - The walk suggestion button sends `by_bus` once and is disabled while busy; the walking line.
  - The next question carries the open option's `id`.
  - The route handler forwards to transit and maps errors.
  - Browser requests only go to `/api/v1/*`.
- **Transit**: v1 gone (404 on `/v1/trip-plans`, no `plan_trip` tool); everything else unchanged and at 100%.
- **By hand** (real services): Barkat → Shoham, a short walk then "לא רוצה ללכת", "למה זה כתום?" on a card with a change; screenshots at 390 px against the mockup.

## Answers to the builder check (my calls, from the decisions above)

- **The screenshot conversation** (Barkat → Shoham, 2026-12-09): after the walk answer the rider wrote "מתי האוטובוס הבא?", "האוטובוס לשוהם" and "לא רוצה ללכת". The test sends those three; each must get a different reply and the last must show bus cards (or the no-bus sentence of the next point).
- **The rider asks for the bus and there is none** (`no_route` / `no_service`): `by_bus_ok`, the no-bus sentence, then "ללכת ברגל: בערך N דקות." No button again. `no_service`'s next journey is shown as a card (next point).
- **`no_service`'s next departure is a card**: one card, the same as any option (polled, can be opened, `selected`, asked about). Its first bus is usually hours away, so its legs show the timetable mark; that is correct.
- **The reason line's stop name**: transit's `ReasonOut` gains `stop_name_he` and `stop_name_en` (additive; the plan and the check fill them from the stop they already hold). The web never looks a name up.
- **Which delay a `change_risk` reason carries**: `tight` carries the line's bad-day (p90) delay, worded "מאחר לפעמים N דק'"; `likely_miss` carries the usual (median) delay, worded "מאחר בדרך כלל N דק'" (as transit's `trust.py` already does, and as the mockup's red card says).
- **The walking line**: shown when walking all the way takes at most `walk_line_max_minutes` (60), whether or not the buses are faster, as in the approved mockup (Barkat → Shoham: buses 25 min, walking 32). This replaces the transfers design's "only when a bus is slower than walking".
- **`/v1/chat` changes in place** (`selected.option_id`, the `options` payload, the `by_bus` action) instead of a `/v2/chat`: the same reasoning the user approved for removing `/v1/trip-plans` (only our own web calls it, and both deploy together). The assistant's contract is regenerated.
- **Explain, a passed bus**: still calls `next_buses` for that leg, for today's "passed" sentences and the next bus's time.
- **Explain, the check unavailable** (`UNAVAILABLE` or timeout): the facts fall back to the plan's `trust` and `trust_reason`, kept on `ShownJourney` for every shown option, and the reply says they are from when the trip was planned ("לפי התכנון: …").

## Left to the builder

File splits inside the web components, the exact Hebrew of templates not quoted above (in the mockup's voice), the `ShownJourney` field names, how the fake transit in assistant tests is extended.

## By hand (2026-12-09, real services, 390 px)

- Barkat → Shoham: cards 385 (direct), 173 → 85 → 23, 173 → 489 (tight change, "אם תפספסו: ה-489 הבא בעוד 120 דק'"); the open card's line of legs as in the mockup; "למה זה כתום?" answered in Hebrew from the live check (19 s for the whole turn with the real model). On this data walking takes 32 min, so walking is not suggested; the three screenshot messages each re-show the buses.
- Azrieli → Sarona: "הכי מהיר ללכת: בערך 8 דקות." with the button; the button gave "בסדר, באוטובוס.", the walking line and the card (line 65, `no_service` in the window, next at 15:14).
- No console errors. Reliability figures were still being calculated on these cold stops (grey bars), as expected.
