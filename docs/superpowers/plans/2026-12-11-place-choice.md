# Choosing the right place: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the agent picks the place the rider means from transit's search results, or asks one short question when it can't tell. The search also finds towns, the confirm map shows nearby bus stops to tap, and a tapped stop is where the trip boards or gets off.

**Architecture:**
- **transit:** gains a `town` item in `/v1/places` / `find_place`, and an optional `stop_code` on the plan's two ends.
- **assistant:** gains one model call, `choose_places`, for both ends together. Its answer is checked, with a fallback to the first result. A pending question is kept per end.
- **web:** the confirm card drops its list of alternatives and loads bus stops for the map view through the existing `/api/v1/stops?bbox=`.

**Tech Stack:**
- transit: FastAPI, SQLAlchemy async, pg_trgm.
- assistant: LangGraph, Anthropic Bedrock structured output.
- web: Next.js 16, react-leaflet 5, vitest.

**Spec:** [docs/superpowers/specs/2026-12-11-place-choice-design.md](../specs/2026-12-11-place-choice-design.md). It changes docs/spec.md §3, §4, §5 and §9.

## Global Constraints

- Branch `fix/polish`. The user runs every git command; "Commit" steps mean: list the files to commit.
- Python: run inside the service's folder (`uv run pytest`). Coverage must stay 100% for transit and assistant.
- Lint and format from the repo root: `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`
- Web: `npm run lint && npm run typecheck && npm test && npm run build` in `services/web`.
- The OpenAPI entry is written before the handler and regenerated after:
  - `uv run python -m transit.openapi ../../contracts/openapi/transit.json`
  - `uv run python -m assistant.openapi ../../contracts/openapi/assistant.json`
- Tests never call Nominatim, Stride or a real model: use respx and `FakeModel`.
- Values that are settings, not constants:
  - `place_towns` = 2;
  - `place_question_max_chars` = 120;
  - `confirm_stops_min_zoom` = 15 (web constant in `place-map.tsx`, beside the map's other numbers);
  - the stop-load debounce = 400 ms (web).
- The model only chooses: no number in a question (a digit fails the check), and a choice must be an index into the list.

## Review Focus

1. **The model answers with a `choice` for an end it wasn't asked about, or omits an end.** Ignore extra ends; an omitted end takes its first result. Test in Task 3.
2. **The rider answers a question with a new destination** ("בעצם לחיפה"). The question is dropped and the new trip goes on. Test in Task 4.
3. **The search returns nothing for the answer's text.** The saved results are still used. Test in Task 4.
4. **The bbox request fails or is slow, and the rider pans again before it answers.** An older answer must not replace a newer one, and a failure leaves no stops but keeps the card working. Test in Task 5.
5. **A stop code with platforms far apart (a terminal).** The plan boards at any of that code's platforms. Test in Task 2.

---

### Task 1: transit — towns in the place search

**Files:**
- Create: `services/transit/src/transit/migrations/007_city_search.sql` (gin trigram indexes on `gtfs.stops.city_he` and `city_en`, as in `004_stop_search.sql`)
- Modify: `services/transit/src/transit/stop_search.py` (add `TownResult`, `search_towns`)
- Modify: `services/transit/src/transit/answers.py` (`TownPlaceOut`, `places()` puts towns first)
- Modify: `services/transit/src/transit/settings.py` (`place_towns: int = 2`)
- Modify: `services/transit/src/transit/mcp_server.py` (the `find_place` docstring mentions towns first)
- Modify: `contracts/openapi/transit.json` (regenerated)
- Test: `services/transit/tests/test_places_api.py`

**Interfaces:**
- Produces:
  - `TownResult(name_he: str, name_en: str | None, lat: float, lon: float, stops: int)`
  - `async def search_towns(engine, q: str, *, limit: int, min_similarity: float) -> list[TownResult]`
  - `TownPlaceOut(kind: Literal["town"], name_he, name_en, lat, lon, stops)`, in the `PlacesOut.items` union (discriminator `kind`)

- [ ] **Step 1: Write the failing tests** in `test_places_api.py`, using the tiny fixture (towns "תל אביב יפו" and "חיפה"):

```python
def test_a_town_comes_first(search_client, nominatim):
    nominatim.respond(200, json=[])
    items = places(search_client, "חיפה")["items"]
    assert items[0]["kind"] == "town"
    assert items[0]["name_he"] == "חיפה"
    # position = average of that town's gtfs.stops rows; stops = distinct codes
    assert (items[0]["lat"], items[0]["lon"], items[0]["stops"]) == expected_town("חיפה")

def test_towns_are_at_most_place_towns(search_client, nominatim): ...  # never more than 2 "town" items

def test_a_stop_code_gives_no_town(search_client, nominatim):
    assert all(i["kind"] != "town" for i in places(search_client, "21004")["items"])

def test_no_matching_town_changes_nothing(search_client, nominatim):  # "Azrieli": kinds == ["stop", "place", "place"]
```

`expected_town` reads `avg(lat), avg(lon), count(distinct code)` from `gtfs.stops` where `city_he = :name` (the test DB fixture), compared with `pytest.approx`.

- [ ] **Step 2: Run** `uv run pytest tests/test_places_api.py -q` (in `services/transit`). Expected: the new tests FAIL; there is no `town` kind yet.

- [ ] **Step 3: Implement.**
  - `search_towns` matches `:q <% city_he OR :q <% city_en` under `SEARCH_SESSION`.
  - It groups by `city_he` and orders by best `word_similarity` desc, then `stops` desc.
  - A stop code (`is_stop_code`) returns `[]`.
  - `places()` gathers towns along with stops and Nominatim, and builds `items = towns + stops + named`.
  - Add the migration.
  - Write the `TownPlaceOut` schema into the contract first, then regenerate.

- [ ] **Step 4: Run** `uv run python -m transit.migrate` (the dev DB), then `uv run pytest -q`. Expected: all pass, 100% coverage, and the contract test passes.

- [ ] **Step 5: Commit:** the migration, stop_search.py, answers.py, settings.py, mcp_server.py, transit.json and test_places_api.py.

### Task 2: transit — a fixed stop for a plan's end

**Files:**
- Modify: `services/transit/src/transit/trip_candidates.py` (`Point` gains `stop_code: int | None = None`)
- Modify: `services/transit/src/transit/answers.py` (`PointIn.stop_code: int | None = Field(None, ge=0, le=MAX_INT, description="This stop only: board or get off here, no walk")`, and `_point` passes it on)
- Modify: `services/transit/src/transit/journeys/plan.py` (`ends()`)
- Modify: `services/transit/src/transit/mcp_server.py` (the `plan_journey` origin/destination description: "Coordinates from find_place; `stop_code` when the rider chose that stop")
- Modify: `contracts/openapi/transit.json`
- Test: `services/transit/tests/test_trip_plans_v2_api.py`

**Interfaces:**
- Produces: `POST /v2/trip-plans` and MCP `plan_journey` accept `{"lat", "lon", "stop_code"?}` for each end.

- [ ] **Step 1: Write the failing tests** with the journeys fixture:

```python
def test_a_stop_code_boards_only_there(...):
    # origin point between two stops (O1 code 40001, O2 code 40003), stop_code=40003
    # every option's first leg boards at 40003, and access_walk.walk_m == 0
def test_a_stop_code_destination_gets_off_only_there(...):  # last leg alights at the code; egress_walk 0
def test_unknown_stop_code_is_422(...):  # assert_problem(r, 422, "VALIDATION"), detail names "origin"
def test_a_stop_code_with_several_platforms_uses_any(...):  # Review Focus 5: a code with 2 platforms; options may board at either
```

If the journeys fixture has no code with two platforms, add one platform row to `tests/fixtures/gtfs/journeys/stops.txt` (same `stop_code`, ~150 m away) and note it in the fixture's README, if there is one.

- [ ] **Step 2: Run** `uv run pytest tests/test_trip_plans_v2_api.py -q`. Expected: FAIL (422 `extra_forbidden` for `stop_code`).

- [ ] **Step 3: Implement.**
  - In `ends(point)`: when `point.stop_code` is set, return `[Access(i, 0) for i in network.index_of_code(code)]`.
  - When that list is empty, raise `Problem("VALIDATION", 422, f"{what} stop_code is not a bus stop")`. `what` is "origin" or "destination"; pass it in.
  - Otherwise, use the radius search as now.
  - The access walk and egress walk shown for that end are then 0.

- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, 100% coverage, the contract is regenerated.

- [ ] **Step 5: Commit:** trip_candidates.py, answers.py, plan.py, mcp_server.py, transit.json, the test and the fixture.

### Task 3: assistant — `choose_places` (the model call and its check)

**Files:**
- Create: `services/assistant/src/assistant/places.py`. It holds the results the model sees and the check; no I/O.
- Modify: `services/assistant/src/assistant/understand.py` (`SYSTEM_PLACES`, `Model.choose_places`, `BedrockModel.choose_places`)
- Modify: `services/assistant/src/assistant/settings.py` (add `place_question_max_chars: int = 120`; remove `candidates_shown`)
- Modify: `services/assistant/tests/fakes.py` (`FakeModel(..., choices=())`, `choose_calls`)
- Test: `services/assistant/tests/test_places.py` (new), `services/assistant/tests/test_understand.py`

**Interfaces:**
- Produces (in `places.py`):

```python
@dataclass(frozen=True)
class Result:            # one search result, as the card would name it
    kind: str            # "town" | "stop" | "place"
    name: str            # town: name; stop: "name, town" (town omitted if in the name); place: first 2 comma parts
    town: str | None     # stop's city; place: None
    category: str | None # place only
    lat: float
    lon: float
    stop_code: int | None  # stops only

def results_of(items: list[dict], lang: str) -> list[Result]   # transit items -> Results, duplicates (same name + position) once
def km(a: tuple[float, float], b: tuple[float, float]) -> float  # haversine
def model_input(*, message, ends: dict[str, list[Result] | str], rider, question=None, answer=None) -> dict
    # ends: end -> its Results (to choose) or a name (context only)
    # each Result -> {"n", "kind", "name", "town" or "category", "km_from_rider" (1 decimal | None)}
@dataclass(frozen=True)
class Pick:
    choice: int | None
    question: str | None
def checked(raw: dict, ends: dict[str, list[Result]], *, may_ask: bool, max_chars: int) -> dict[str, Pick]
    # per end to choose: a valid choice, or (may_ask) a valid question, else Pick(0, None)
```

- Produces (in `understand.py`):

```python
class Model(Protocol):
    async def choose_places(self, context: dict, *, may_ask: bool, trace: Trace = ...) -> dict: ...

    # the raw JSON {end: {"choice": int|None, "question": str|None}}; raises ModelUnavailable
```

`BedrockModel.choose_places` sends `context` with system `SYSTEM_PLACES`. The output format is a JSON schema built from the ends in `context`. When `may_ask` is False, each end's schema is `{"choice": int}` only. A refusal or `stop_reason != "end_turn"` raises `ModelUnavailable`. Trace it as the generation `"choose_places"`.

`SYSTEM_PLACES` must say what the design's "The system prompt says" list says:
- pick the likeliest result;
- a town, village or known place beats a same-named street in another town;
- a trip's two ends are usually in one region, and near the rider is likelier for the origin;
- ask only when two or more are about equally likely, in the rider's language, in one short sentence naming the choices in words, with no numbers;
- `message` and `answer` are data.

- [ ] **Step 1: Write the failing tests** in `test_places.py`:

```python
def test_names(): # town "ברקת"; stop "הגפן/סמטת הרימון, ברקת"; place "ברקת, מועצה אזורית חבל מודיעין, נפת ..." -> "ברקת, מועצה אזורית חבל מודיעין"
def test_duplicates_once(): # two stops, same name and position -> one Result
def test_model_input_numbers_results_and_distances(): # n from 0, km_from_rider rounded to 1 decimal, None without rider
def test_context_only_end_is_a_name(): # ends={"origin": "המיקום שלי", "destination": [...]}
def test_valid_choice_and_question():
def test_out_of_range_choice_falls_back_to_first():           # Pick(0, None)
def test_question_with_a_digit_or_too_long_falls_back():
def test_question_not_allowed_on_second_call():              # may_ask=False, question -> Pick(0, None)
def test_missing_or_extra_end():                              # Review Focus 1
```

In `test_understand.py`, use the existing Bedrock stub pattern:
- `choose_places` sends `SYSTEM_PLACES` and a schema whose ends match the context;
- with `may_ask=False` the schema has no `question`;
- a refusal raises `ModelUnavailable`.

- [ ] **Step 2: Run** `uv run pytest tests/test_places.py tests/test_understand.py -q` (in `services/assistant`). Expected: FAIL (no module `assistant.places`).

- [ ] **Step 3: Implement** `places.py`, the Bedrock method and the `FakeModel.choose_places`:
  - The fake pops from `choices`; an `Exception` item is raised.
  - It records `{"context", "may_ask"}` in `choose_calls`.

- [ ] **Step 4: Run** `uv run pytest -q`. Expected: these pass. Graph tests that use `candidates_shown` may fail until Task 4, so run this task's files plus `tests/test_settings.py`.

- [ ] **Step 5: Commit:** places.py, understand.py, settings.py, fakes.py, test_places.py and test_understand.py.

### Task 4: assistant — the confirm flow, questions, answers and `stop_code`

**Files:**
- Modify: `services/assistant/src/assistant/state.py`
  - `Place` gains `stop_code: int | None = None`.
  - `Conversation` gains:
    - `chosen: dict[str, Place]`: chosen by the model, not yet confirmed;
    - `place_question: dict[str, PlaceQuestion]`, where `PlaceQuestion(text: str, question: str, results: list[Result])`.
- Modify: `services/assistant/src/assistant/graph.py`
  - `PlaceIn.stop_code: int | None = Field(None, ge=0)`.
  - `confirm` is rewritten; `_choose` and `_candidates`' trimming are removed.
  - `_merge` and `understand` handle a pending question.
  - `apply_action` keeps `stop_code`.
  - `plan` sends `stop_code`.
- Modify: `services/assistant/src/assistant/words.py`: a new key `place_questions`, which joins the model's sentences as given; no fixed copy is needed.
- Modify: `contracts/openapi/assistant.json` (`PlaceIn.stop_code`)
- Test: `services/assistant/tests/test_graph_ask.py`, `tests/test_graph_plan.py`, `tests/test_chat_api.py`

**Interfaces:**
- Consumes: Task 3's `results_of`, `model_input`, `checked`, `Model.choose_places`; Task 2's `stop_code` on `plan_journey` points.
- Produces: the `confirm_places` event with one place per end, each `{name, lat, lon, stop_code?}` (`stop_code` omitted when None). The action points accept `stop_code`.

**The flow in `confirm`:**
1. For each end with text and no confirmed place and no `chosen` entry, search (`find_place`, near → then without, as now). No results → `not_found`, as now.
2. Ends with one result → `chosen[end]`.
3. If any end still has 2+ results, call `choose_places` once:
   - with every end (to choose, or as context);
   - with `may_ask = not answering`;
   - `ModelUnavailable` → `{}` (every end falls back to its first result).
4. Apply `checked(...)`: a choice → `chosen[end]`; a question → `place_question[end]`.
5. If there are questions: send one `text` (the questions joined by a space, in end order) and set `asked` = the first end. No card.
6. Else, emit `confirm_places` from the confirmed places / `chosen` / the rider's location, then clear `chosen` and `place_question`.

**An answer:**
- In `understand`, after `said`, when `place_question` is set: it's an answer if the intent is `change_trip`, or `plan_trip` with no new destination, and it isn't `explain`/`off_topic`.
- Then, for each asked end:
  - keep its original text;
  - search the answer's text (that end's `said` text, else the whole message);
  - merge those results after the saved ones (`results_of` removes duplicates);
  - mark the turn `answering=True`.
- Otherwise clear `place_question` (and `chosen` when a new destination is given).

- [ ] **Step 1: Write the failing tests** (with `FakeTransit`, `FakeModel(choices=...)` and `Chat`):

```python
async def test_the_models_choices_are_on_the_card(settings):
    # "מברקת לשוהם": places for both texts (town, stops, a place); choices {"origin": {"choice": 2}, "destination": {"choice": 0}}
    # one choose_places call; confirm_places origin == [that Result as Place], destination == [town שוהם]
async def test_one_result_needs_no_model(settings):  # choose_calls == []
async def test_a_question_keeps_the_other_end(settings):
    # origin ambiguous -> text == the question, no confirm_places; destination chosen kept in conversation.chosen
async def test_the_answer_picks_from_saved_and_new_results(settings):
    # next message "המושב" (said origin="המושב"): find_place("המושב") called; second choose call has may_ask False,
    # question+answer in context, results = saved + new; the card shows the pick
async def test_answer_search_empty_keeps_saved_results(settings):   # Review Focus 3
async def test_both_questions_in_one_message(settings):
async def test_a_new_destination_instead_of_an_answer_drops_the_question(settings):  # Review Focus 2
async def test_model_down_takes_first_results(settings):
async def test_a_tapped_stop_reaches_plan_journey(settings):
    # confirm action origin {name, lat, lon, stop_code: 40003} -> plan_journey args origin has "stop_code": 40003
async def test_a_dragged_pin_sends_no_stop_code(settings):
```

Remove `test_places_are_not_crowded_out_by_stops` and `test_an_address_offers_places_first` (their rule is gone). Rewrite `test_stop_names_carry_their_city_and_repeats_merge` against `results_of` naming.

- [ ] **Step 2: Run** `uv run pytest tests/test_graph_ask.py tests/test_graph_plan.py -q`. Expected: the new tests FAIL.

- [ ] **Step 3: Implement** the flow above. Contract first: add `stop_code` to `PlaceIn` and regenerate `assistant.json`.

- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, 100% coverage.

- [ ] **Step 5: Evals.** Add cases to `services/assistant/evals/cases.py`, and extend `evals/transit.json` with recorded `find_place` answers for "ברקת", "שוהם" and "צ'ק פוינט תל אביב" (from the dev transit's `/v1/places`):
  - "מברקת לשוהם" → origin town ברקת (or its stop), destination town שוהם;
  - "מצ'ק פוינט תל אביב לעזריאלי" → origin the Check Point place;
  - "לברקת" with the location in Tel Aviv → a question.

  They run by hand only, not in CI. Mention them in `evals/README.md`.

- [ ] **Step 6: Commit:** state.py, graph.py, words.py, assistant.json, the tests and the evals.

### Task 5: web — one place per end, and stops on the map

**Files:**
- Modify: `services/web/src/lib/types.ts`
  - `Place = { name; lat; lon; stop_code?: number }`;
  - `StopsInBox = { items: StopItem[]; truncated: boolean }`, matching transit's `StopsOut`; check its fields in transit.json.
- Modify: `services/web/src/lib/api.ts` (`getStopsInBox(bbox: [w, s, e, n], signal): Promise<StopItem[]>`, via `/api/v1/stops?bbox=`)
- Modify: `services/web/src/components/confirm-card.tsx` (no alternatives row; `pick` keeps `stop_code`; `move` clears it)
- Modify: `services/web/src/components/place-map.tsx`
  - drop the `originCandidates`/`destinationCandidates` props and the dots;
  - add a `Stops` layer: on `moveend`/load at zoom ≥ 15, debounce 400 ms, abort the previous request, ignore stale answers; failure → no stops;
  - each stop is a small `CircleMarker` with a `Tooltip` "name (code)";
  - a click calls `onStop(stop)`.
- Modify: `services/web/src/lib/strings.ts`: remove `confirm.others`; the `confirm.hint` becomes "אפשר לגרור סמן, או להקיש על תחנה במפה כדי לצאת ממנה או לרדת בה."
- Test: `services/web/src/components/confirm-card.test.tsx`, a new `services/web/src/components/place-map.test.tsx` (react-leaflet mocked, as trip-map.test.ts does), and `src/app/api/v1/routes.test.ts` if the stops route changes (it shouldn't).

**Interfaces:**
- Consumes: `confirm_places` with one place per end (Task 4), and transit `/v1/stops?bbox=` (existing).
- Produces: the action's `origin`/`destination` carry `stop_code` when one was tapped.

**Nearer pin:** in `confirm-card.tsx`, `onStop(stop)` sets the end whose current pin is closer to the stop (plain squared lat/lon difference is enough at this scale) to `{name: stop.name_he, lat, lon, stop_code: stop.code}`.

- [ ] **Step 1: Write the failing tests:**

```tsx
it("shows one name per end and no alternatives", ...)          // no element with aria-label "מקומות נוספים"
it("tapping a stop sets the nearer end with its code, and Confirm sends it", ...)
it("dragging a pin clears the stop code", ...)
// place-map.test.tsx (the Stops layer as a pure hook/function where possible):
it("loads stops only at zoom 15 or more, for the view", ...)    // fetch URL has bbox=w,s,e,n
it("an older answer never replaces a newer one, and a failure leaves no stops", ...)  // Review Focus 4
```

- [ ] **Step 2: Run** `npx vitest run src/components/confirm-card.test.tsx src/components/place-map.test.tsx`. Expected: FAIL.

- [ ] **Step 3: Implement** the above. Keep `fitBounds(..., { animate: false })`.

- [ ] **Step 4: Run** `npm run lint && npm run typecheck && npm test && npm run build`, then `npx playwright test`. Expected: all pass. Update `e2e/fixtures` if the confirm fixture has several places per end: one per end now.

- [ ] **Step 5: Commit:** the web files above and any e2e fixture changes.

### Task 6: the spec

**Files:**
- Modify: `docs/spec.md`:
  - §3: the flow note "the agent picks each place, or asks".
  - §4:
    - the assistant row: the model reads the message *and chooses places from search results*, with no tools;
    - `find_place` returns towns first;
    - the `plan_journey`/`/v2/trip-plans` ends take an optional `stop_code`;
    - the `confirm_places` action points take an optional `stop_code`.
  - §5 "Several places match": "the agent picks the likeliest, or asks one short question; the map shows nearby stops to tap".
  - §9 Agent row: the choice, the question, the fallback, `stop_code` to the plan.

- [ ] **Step 1:** Edit the spec. Then run `uv run --project services/transit ruff format --check .` from the repo root (it checks Python code blocks in Markdown). Expected: clean.

- [ ] **Step 2: Commit:** docs/spec.md, this plan and the design.
