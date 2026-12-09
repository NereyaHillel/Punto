# Transfers in the chat and the cards (PR 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the assistant plans with `plan_journey`, never gets stuck on walking, and explains routes with changes; the web shows journey cards as in the approved mockup with a live check every 30 s; the one-bus planner is removed.

**Architecture:** transit gains stop names on the trust reason and loses `/v1/trip-plans` + MCP `plan_trip`. The assistant keeps its LangGraph shape: new tools, a `prefers_bus` flag set by a `by_bus` action or understood message, a plan node that suggests short walks or emits journeys, and an explain node fed by `check_journey`. The web renders transit's fields with Hebrew templates and polls `POST /api/v1/journey-checks`.

**Tech Stack:** Python 3.14 (FastAPI, LangGraph, MCP), Next.js 16 / React 19, vitest, pytest.

**Spec:** [docs/superpowers/specs/2026-12-09-transfers-chat-design.md](../specs/2026-12-09-transfers-chat-design.md) (and its "Answers to the builder check"), with [the transfers design](../specs/2026-12-09-transfers-design.md) §5 and §7, and the mockup source in [docs/superpowers/specs/mockups/transfers-chat/](../specs/mockups/transfers-chat/). Read all three.

## Global Constraints

- The browser calls only web's `/api/v1/*`; web computes nothing: it renders fields and fills `strings.ts` templates (CLAUDE.md).
- Any number in a chat reply comes from a tool result; otherwise retry once, then a fixed sentence (CLAUDE.md, `check.problem`).
- Thresholds are settings: new assistant setting `walk_line_max_minutes` = 60.
- Errors are RFC 9457 problem+json with `VALIDATION` / `NOT_FOUND` / `UNAVAILABLE`.
- Contracts regenerated after every API change: `uv run python -m transit.openapi ../../contracts/openapi/transit.json`, `uv run python -m assistant.openapi ../../contracts/openapi/assistant.json`.
- Tests never call Stride, Nominatim, AWS or a real LLM (fake LLM, fake transit). Evals run by hand only.
- CI gates, run from the repo root exactly as CI does: `uv run --project services/transit --locked ruff check .` and `ruff format --check .` (these also format Python code blocks in Markdown, this plan included); each Python service at **100% coverage** (`uv run pytest --cov=<service> --cov-fail-under=100`); web `npm run lint && npm run typecheck && npm test && npm run build`.
- Interface copy is Hebrew, in the mockup's words: badge **"אפשר לסמוך" / "כדאי לשים לב" / "לא כדאי לסמוך"**, button **"באוטובוס בכל זאת"**, walking line **"או ללכת ברגל: N דק'"**, fallback **"אם תפספסו: ה-{line} הבא בעוד N דק'."**
- Commit steps mean: stop and list the files for the user; never run git.

## Review Focus

1. **The rider asks for the bus and transit has none** (`no_route` / `no_service` right after `walk_only`): `by_bus_ok`, the no-bus sentence, then the walking time, and no button again (Task 3 `test_by_bus_without_buses`).
2. **A check answer arriving after the rider sorted or re-planned** (an old list's request finishing late): it must not change the new cards (Task 5 `test_late_check_for_a_replaced_list_is_ignored`).
3. **Explaining when the selected option id is from an older list** (the rider scrolled up and opened an old card, or sent a stale id): the newest shown list wins; an unknown id falls back to the first shown option, never a crash (Task 4 `test_stale_selected_id`).
4. **A `trust_reason` with missing fields** (e.g. `change_risk` with `delay_min: null` under the default rule): the reason line uses the template for "no figures yet" and never shows "null" or "undefined" (Task 6 `test_reason_without_delay`).
5. **A journey whose first bus has passed** (`catchable: false`, `passed: "yes"`): the card says so and shows the fallback; explain uses the "passed" sentences via `next_buses` (Task 6 `test_not_catchable_card`, Task 4 `test_explain_passed_leg`).

---

### Task 1: Transit: stop names on the reason, one-bus planner removed

**Files:**
- Modify: `services/transit/src/transit/journeys/trust.py` (`Reason`), `journeys/plan.py`, `journeys/check.py`, `journey_answers.py` (`ReasonOut`), `api.py`, `mcp_server.py`, `answers.py`, `planner.py`, `trip_candidates.py`
- Delete: tests that only cover v1 (`tests/test_trip_plans_api.py`, `tests/test_planner_rules.py`, v1 cases in `tests/test_trip_candidates.py` / `tests/test_planner_live.py` / `tests/test_mcp.py`); keep any fixture still loaded elsewhere
- Test: `tests/test_trip_plans_v2_api.py`, `tests/test_journey_checks_api.py`, `tests/test_mcp.py`, `tests/test_api_conventions.py`

**Interfaces:**
- Produces: `Reason` and `ReasonOut` gain `stop_name_he: str | None`, `stop_name_en: str | None` (filled wherever `stop_code` is: the change stop for `change_risk`, the boarding stop for `line_reliability` / `no_history`).

- [ ] **Step 1: Failing tests**

```python
def test_reason_names_its_stop(journeys_client):  # test_trip_plans_v2_api.py
    change = next(o for o in plan(journeys_client).json()["options"] if lines(o) == ["21", "22"])
    reason = change["trust_reason"]
    assert reason["stop_code"] == 40010 and reason["stop_name_he"] == "תחנה X1"


def test_v1_trip_plans_is_gone(journeys_client):
    assert_problem(journeys_client.post("/v1/trip-plans", json=BODY), 404, "NOT_FOUND")
```
and in `test_mcp.py`: `"plan_trip"` removed from `test_tool_list`'s set; a check reason (`test_journey_checks_api.py::test_check_two_legs_live_first`) asserts `stop_name_he`.

- [ ] **Step 2:** `uv run pytest tests/test_trip_plans_v2_api.py tests/test_mcp.py tests/test_journey_checks_api.py -q`. Expected: FAIL.
- [ ] **Step 3:** Add the names; remove the `/v1/trip-plans` route, `TripPlanOut`/`OptionOut`/`CallOut`/`trip_plan` if nothing else uses them, MCP `plan_trip`, and the v1-only functions (`choose`, `plan_trip`, `to_option`, `Option`, `Choice`, `find_candidates`, `find_next_departure`, …) after `grep` shows no other importer. Keep `walk`, `distance_m`, `Walk`, `PlanRequest`, `Sort`, `Candidate`, `StopPoint`, `Point`, `WalkRule`, `TZ`, `instant`, `midnight`, `service_windows`, and anything `live`, `tracking`, `reliability`, `planner_live` or `journeys` import. MCP `INSTRUCTIONS` names `plan_journey` only.
- [ ] **Step 4:** Regenerate the contract; full suite at 100% (`uv run pytest --cov=transit --cov-fail-under=100 -q`); root ruff check and format. Expected: PASS.
- [ ] **Step 5: Commit** (list files).

---

### Task 2: Assistant: tools, state, the `by_bus` action, words

**Files:**
- Modify: `services/assistant/src/assistant/transit_tools.py`, `tracing.py`, `state.py`, `understand.py`, `api.py`, `graph.py` (actions only), `words.py`, `settings.py`
- Test: `tests/test_transit_tools.py`, `tests/test_state.py`, `tests/test_understand.py`, `tests/test_chat_api.py`, `tests/test_words.py`, `tests/fakes.py`, `tests/samples.py`

**Interfaces:**
- Produces:

```python
class Transit(Protocol):  # plan_trip removed
    async def plan_journey(self, args: dict) -> dict: ...
    async def check_journey(self, legs: list[dict], *, open: bool = False) -> dict: ...

    # find_place, next_buses, stop_reliability unchanged


@dataclass
class ShownLeg:
    line: str
    line_ref: int
    trip_id: str
    service_date: str
    board_code: int
    alight_code: int
    board_index: int
    alight_index: int
    stop_he: str
    stop_en: str | None
    board_time: str


@dataclass
class ShownJourney:
    id: str
    legs: list[ShownLeg]
    trust: str
    reason: dict | None  # the plan's, for when the check is unavailable

    def leg_refs(self) -> list[dict]: ...  # check_journey's `legs` argument


# Trip gains: prefers_bus: bool = False. Conversation.shown: list[ShownJourney].
# Understanding.change gains "by_bus".
class ByBus(BaseModel):
    type: Literal["by_bus"]  # the third Action


class SelectedIn(BaseModel):
    option_id: str = Field(max_length=300)  # trip_id removed


# Turn["selected"] is the option id.
# Settings: walk_line_max_minutes: int = 60
```

Sentences (`words.py`, he/en): `options_one`, `options_many` take `{lines}` (joined: he `"קו 173 ואז קו 444"`, en `"line 173, then line 444"`) and `{time}`; new `walk_only` (he `"הכי מהיר ללכת: בערך {minutes} דקות."`), `by_bus_ok` (he `"בסדר, באוטובוס."`), `walk_too` (he `"אפשר גם ללכת ברגל: בערך {minutes} דקות."`); `no_route` without "direct" (he `"לא מצאתי אוטובוס לנסיעה הזו, גם עם החלפות. נסו שעה אחרת, או כתבו \"אפשר ללכת יותר\"."`); `no_service` takes `{lines}`; `walk_faster` removed. A helper `lines_text(lines: list[str], lang: str) -> str`.

- [ ] **Step 1: Failing tests**: `McpTransit.plan_journey` / `check_journey` call the tools with those names and arguments (in-memory server as the existing tool tests do); `Trip()` has `prefers_bus False`; `Understanding(change="by_bus")` validates; the understand prompt contains `by_bus`; `ChatIn` accepts `{"action": {"type": "by_bus"}}` and `{"selected": {"option_id": "T1@2026-12-09+T2@2026-12-09"}}`, and `{"selected": {"trip_id": "x"}}` → 422; `lines_text(["173", "444"], "he") == "קו 173 ואז קו 444"`; every sentence key exists in both languages (extend `test_words.py`).
- [ ] **Step 2:** `uv run pytest -q tests/test_transit_tools.py tests/test_state.py tests/test_understand.py tests/test_chat_api.py tests/test_words.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. `apply_action` handles `by_bus`: `trip.prefers_bus = True`, then plans (as `set_sort` re-plans). Understanding `change == "by_bus"` does the same. A new destination (`plan_trip` intent with a new destination) resets `prefers_bus`. `FakeTransit` gains `plan_journey` (returns `self.plan`) and `check_journey` (returns `self.check`, records calls); `samples.py` gains `journey(...)`, `plan_v2(...)` and `journey_check(...)` builders in transit's v2 shapes.
- [ ] **Step 4:** Run. Expected: PASS (graph tests may still fail until Task 3: run only the files above).
- [ ] **Step 5: Commit** (list files).

---

### Task 3: Assistant: the plan node

**Files:**
- Modify: `services/assistant/src/assistant/graph.py` (`plan`, `_summarise`, `next_step` routing for `by_bus`)
- Test: `tests/test_graph_plan.py`

**Interfaces:**
- Consumes: Task 2's tools, state, words.
- Produces: SSE events: `options` = transit's v2 answer + `sort`, `time`, `time_type`, `walk_line: int | None`; new `walk_suggestion` = `{"walk_min": int}`.

Plan node logic (design §1): `walk_suggested and not prefers_bus` → `walk_only` + `walk_suggestion`, no `options`, `conversation.shown = []`. Else: `by_bus_ok` first when `prefers_bus` was just set this turn; then if options or `next_departure`: emit `options` (with `walk_line` = `walk_direct.walk_min` if ≤ `walk_line_max_minutes` else null; `options` list = transit's options, or `[next_departure]` for `no_service`), remember `ShownJourney`s, summary sentence; if no options and `prefers_bus`: the no-bus sentence then `walk_too`.

- [ ] **Step 1: Failing tests**

```python
async def test_plan_emits_journeys_with_walk_line(...)      # options event: legs kept, walk_line == 32; summary "קו 173 ואז קו 444"
async def test_long_walk_has_no_walk_line(...)              # walk_direct 75 min → walk_line None
async def test_short_walk_is_suggested_without_cards(...)   # walk_suggested → texts == [walk_only(8)], names contain "walk_suggestion", not "options"
async def test_by_bus_action_shows_the_cards(...)           # after the suggestion, action by_bus → by_bus_ok then options
async def test_by_bus_message_shows_the_cards(...)          # FakeModel said(intent="change_trip", change="by_bus") → same
async def test_by_bus_without_buses(...)                    # prefers_bus and empty_reason no_route → [by_bus_ok, no_route, walk_too(32)], no walk_suggestion
async def test_screenshot_conversation_never_repeats(...)   # walk answer, then "מתי האוטובוס הבא?", "האוטובוס לשוהם", "לא רוצה ללכת" (understood as explain / plan_trip same destination / change by_bus): the four replies differ and the last emits options
async def test_no_service_shows_the_next_journey_as_a_card(...)  # options == [next_departure], sentence names its lines and time
async def test_new_destination_forgets_prefers_bus(...)
```

- [ ] **Step 2:** `uv run pytest tests/test_graph_plan.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS; `uv run pytest -q` for the whole assistant (explain tests may need Task 4: mark nothing skipped; finish Task 4 before claiming the suite).
- [ ] **Step 5: Commit** (list files).

---

### Task 4: Assistant: explain, prompt, evals

**Files:**
- Modify: `services/assistant/src/assistant/graph.py` (`_pick`, `explain`, `_stated`, `_no_bus`), `facts.py`, `understand.py` (`SYSTEM_EXPLAIN`), `words.py`, `evals/cases.py`, `evals/transit.json`
- Test: `tests/test_graph_explain.py`, `tests/test_facts.py`, `tests/test_check.py`

**Interfaces:**
- Consumes: `ShownJourney`, `check_journey`, `stop_reliability`, `next_buses`.
- Produces: `facts_for_journey(journey: ShownJourney, leg: int, check: dict | None, reliability: dict, lang: str) -> dict` with keys `lines`, `leg_line`, `trust`, `reason` (the check's `trust_reason`, else the plan's, with `planned: True` when from the plan), `changes` (each: stop, `slack_min`, `risk`, `fallback_min`), `bus` (the leg's `minutes`, `delay_min`, `gps_age_min`, `source`, `passed`), `reliability` (as today's `_reliability`).

Pick (design §1): a named line → among `conversation.shown`, the option with id `selected` first, else the first shown option with a leg of that line, and that leg; no line → the `selected` option (unknown id → the first shown), leg 0. A leg with `passed` yes/maybe → today's passed sentences using `next_buses` for that leg. `check_journey` raising `TransitUnavailable` → facts from the plan's trust and reason, and the reply starts with `"לפי התכנון:"` / `"As planned:"`.

Fixed sentences, one per `reason.kind` (`words.py`, he/en, all values from the reason): `change_risk` tight / likely_miss (stop name, line, delay, slack), `line_reliability` (line, stop, pct), `first_bus_gps` (age), `first_bus_missing`, `live_unavailable`, `no_history`, and `trust_green` when reason is null.

- [ ] **Step 1: Failing tests**

```python
async def test_named_line_picks_that_leg(...)           # "למה ה-444 כתום?" → stop_reliability asked for the 444 leg's line_ref and board code
async def test_selected_option_is_explained(...)        # selected id of the 2nd option → check_journey called with its leg_refs
async def test_stale_selected_id(...)                   # unknown id → the first shown option, no error
async def test_explain_uses_check_facts(...)            # FakeModel explanation with slack 4, delay 6 → accepted; with "7" → rejected, retried, then fixed sentence for change_risk
async def test_fixed_sentence_per_reason_kind(...)      # parametrised over the 7 kinds + green: each produces a sentence containing only the reason's numbers
async def test_check_unavailable_uses_the_plan(...)     # check_journey raises TransitUnavailable → text starts "לפי התכנון:"
async def test_explain_passed_leg(...)                  # check leg passed "yes" → next_buses called; explain_passed sentence
def test_facts_for_journey_keys(...)                    # test_facts.py
def test_check_allows_change_numbers(...)               # test_check.py: slack, fallback and delay digits from facts are allowed
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement; replace the colour paragraph of `SYSTEM_EXPLAIN` with the route rule (green: can count on it; orange: should work, something uncertain; red: more likely to fail than not; the facts' `reason` says which fact decided it). Evals: add the three cases of design §1 ("Evals") with `evals/transit.json` answers in v2 shapes.
- [ ] **Step 4:** PASS; whole assistant suite at 100% (`uv run pytest --cov=assistant --cov-fail-under=100 -q`); regenerate the assistant contract; root ruff.
- [ ] **Step 5: Commit** (list files).

---

### Task 5: Web: types, route, the live check

**Files:**
- Modify: `services/web/src/lib/types.ts`, `lib/api.ts`, `lib/sse.ts` (the `walk_suggestion` event)
- Create: `services/web/src/app/api/v1/journey-checks/route.ts`, `services/web/src/lib/use-journey.ts`
- Delete: `services/web/src/lib/use-live.ts` (after Task 6 stops using it)
- Test: `src/app/api/v1/routes.test.ts`, `src/lib/use-journey.test.tsx`, `src/lib/sse.test.ts`

**Interfaces:**
- Produces:

```ts
export type Trust = "green" | "orange" | "red";
export type Source = "live" | "old_gps" | "timetable";
export type Risk = "safe" | "tight" | "likely_miss" | "unknown";
export type Reason = { kind: "change_risk" | "line_reliability" | "first_bus_gps" | "first_bus_missing"
  | "live_unavailable" | "no_history"; stop_code: number | null; stop_name_he: string | null;
  stop_name_en: string | null; line: string | null; slack_min: number | null; delay_min: number | null;
  on_time_pct: number | null; gps_age_min: number | null };
export type StopCall = { code: number; name_he: string; name_en: string | null; lat: number; lon: number;
  time: string; scheduled_time: string; stop_index: number };
export type Leg = { line: { short_name: string; line_ref: number; agency_id: number; headsign: string };
  trip: { id: string; service_date: string }; board: StopCall; alight: StopCall;
  delay_min: number | null; gps_age_min: number | null; source: Source };
export type Connection = { walk_m: number; walk_min: number; slack_min: number; risk: Risk;
  basis: "history" | "default"; fallback_min: number | null };
export type Journey = { id: string; legs: Leg[]; connections: Connection[]; access_walk: Walk;
  egress_walk: Walk; leave_at: string; arrive_at: string; total_min: number; walk_m: number;
  buses: number; slower_than_walking: boolean; trust: Trust; trust_reason: Reason | null };
export type OptionsData = { options: Journey[]; walk_direct: Walk; walk_suggested: boolean;
  walk_line: number | null; empty_reason: string | null; next_departure: Journey | null;
  sort: Sort; time: string | null; time_type: "depart_at" | "arrive_by" };
export type LegCheck = { minutes: number | null; eta: string; delay_min: number | null;
  gps_age_min: number | null; source: Source; passed: "no" | "maybe" | "yes" };
export type JourneyCheck = { legs: LegCheck[]; connections: Connection[]; trust: Trust;
  trust_reason: Reason | null; catchable: boolean };
export type Action = ... | { type: "by_bus" };

// api.ts
export function checkJourney(journey: Journey, open: boolean, signal?: AbortSignal): Promise<JourneyCheck | null>;
// use-journey.ts
export function useJourney(journey: Journey, open: boolean, active?: boolean):
  { check: JourneyCheck | null | undefined; reliability: (Reliability | null | undefined)[] };
```

`checkJourney` posts `{legs: [{trip_id, service_date, line_ref, board_code, alight_code, board_index, alight_index}], open}`. The route handler reads at most 4096 bytes (the chat route's `readLimited` pattern), requires JSON, and forwards to transit `POST /v1/journey-checks` with `forward` (same timeouts and problem mapping). `useJourney` keeps step 12's `useLive` rules (on mount, every 30 s while visible, on return to the tab, replaced lists load once and stop, abort on unmount) and asks reliability for each leg's board stop only while open.

- [ ] **Step 1: Failing tests**: route forwards body and method to transit's path, 413/422 for an oversized or non-JSON body, maps a 404 problem; `useJourney` posts once on mount with `open` matching, again after 30 s and on `visibilitychange`, stops for `active=false`, aborts on unmount; reliability requested per leg only when open; **`test_late_check_for_a_replaced_list_is_ignored`**: a check that resolves after the hook re-ran for new legs does not set state; `parseEvents` yields `walk_suggestion`.
- [ ] **Step 2:** `npm test`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `npm test`, `npm run lint`, `npm run typecheck`. Expected: PASS.
- [ ] **Step 5: Commit** (list files).

---

### Task 6: Web: the cards and the chat

**Files:**
- Modify: `services/web/src/components/option-card.tsx`, `options-view.tsx`, `confidence.tsx`, `chat.tsx`, `src/lib/chat-state.ts`, `src/lib/strings.ts`
- Create: `services/web/src/components/journey-legs.tsx` (the open card's vertical line), `services/web/src/components/trust-badge.tsx`
- Test: `src/components/options-view.test.tsx` (rewritten for journeys), `src/components/chat.test.tsx`, `src/lib/chat-state.test.ts`

**Interfaces:**
- Consumes: Task 5's types and `useJourney`.
- Produces: `chat-state` items: `{kind: "options", data: OptionsData, open: string}` (open = journey id); new `{kind: "walk", walk_min: number, used: boolean}` from `walk_suggestion`. `strings.trust.{green,orange,red}`, `strings.reason.<kind>(fields)`, `strings.options.fallback(line, min)`, `strings.options.walkLine(min)`, `strings.options.byBus`, `strings.options.passed`, `strings.options.changeBroken`.

Card (mockup `options.dc.html`): plates with an arrow icon between them and a walker icon + `walk_min` when a connection's `walk_m > 0`; leave / arrive / total; badge = `TrustBadge` (green filled circle, orange half circle, red triangle, with words); reason line from the check's reason when present, else the plan's; fallback line for the first connection whose `risk` is `tight` or `likely_miss` and `fallback_min` is set, naming the next leg's line; `catchable: false` → `passed` ("האוטובוס כבר עבר") if the first leg passed, else `changeBroken` ("ההחלפה כבר לא תצליח"), plus the fallback. Open card: `JourneyLegs` per mockup (each leg: line, stop name, time, source mark + "בעוד N דק'" from the check, on-time % from reliability or "אין עדיין נתוני דיוק"; between legs: where to get off, walk metres/minutes, slack minutes). The walking line above the list when `walk_line` is set. The `walk` item renders the assistant's sentence's button "באוטובוס בכל זאת", sends `{action: {type: "by_bus"}}`, disabled while busy and once used. `selected` = open journey id.

- [ ] **Step 1: Failing tests**

```tsx
it("closed cards show plates, walks and the badge in words and shape")      // 1, 2, 3 legs
it("the reason line per kind, with stop names")                              // change_risk tight: "חיבור צפוף ב{stop}: קו 173 מאחר לפעמים 6 דק', יש לכם 4."
it("test_reason_without_delay")                                              // change_risk, delay_min null → the no-figures wording, never "null"
it("the fallback only for risky changes")
it("the check's trust replaces the plan's")
it("test_not_catchable_card")                                                // catchable false, first leg passed yes → passed text + fallback
it("the open card lists each leg with its mark, minutes and on-time %")
it("the walking line shows when walk_line is set")
it("the walk button sends by_bus once and is disabled while busy")
it("the next question carries the open journey's id")
it("no request goes anywhere but /api/v1/*")
```

- [ ] **Step 2:** `npm test`. Expected: FAIL.
- [ ] **Step 3:** Implement; delete `use-live.ts` and its tests' references; `options-view.test.tsx` rewritten (step 12's arrivals-based cases are replaced by the check-based ones above).
- [ ] **Step 4:** `npm run lint && npm run typecheck && npm test && npm run build`. Expected: PASS.
- [ ] **Step 5: Commit** (list files).

---

### Task 7: A real run and the docs

**Files:**
- Modify: `docs/spec.md` (§3 sequence: `plan_journey`, journey checks for cards; §4 tool table without `plan_trip`; §9 tests), `docs/workflow.md` (step 12b done note), `docs/superpowers/specs/2026-12-09-transfers-design.md` ("v1 removed in PR 2")

- [ ] **Step 1:** With transit, assistant (real Bedrock model) and `npm run start`, a scratchpad Playwright script at 390 px drives: Barkat → Shoham (cards with a change, open the second, "למה זה כתום?"), a short walk (e.g. Azrieli → Sarona) then the "באוטובוס בכל זאת" button, and the screenshot conversation's three messages. Screenshot each stage; compare with the mockup; record times and any console error. Fix real differences.
- [ ] **Step 2:** Docs as listed. Root ruff check/format (Markdown code blocks included).
- [ ] **Step 3: Commit** (list files). Then the final whole-branch review.
