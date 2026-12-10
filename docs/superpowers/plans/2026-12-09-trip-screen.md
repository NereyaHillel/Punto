# Trip Screen and Playwright Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** התחלה on an option opens a trip screen that follows the whole trip (every bus and walk) on one stop list and one map, refreshed every 30 s, with a re-plan path for a missed bus; Playwright tests the flow end to end in CI.

**Architecture:** transit answers a journey in one call (`POST /v1/journey-trackings`: the current bus, each bus cut to the rider's stops, the check's colour) built from step 7's `tracking` and PR 1's `check_journey`, and cuts shapes to the rider's part. The assistant gains a `replan` action. The web adds the screen (list, map, banner) inside the chat page, a polling hook, and a Playwright suite against a small mock of transit and the assistant.

**Tech Stack:** FastAPI, Python 3.14, LangGraph; Next.js 16 / React 19, react-leaflet; vitest; Playwright.

**Spec:** [docs/superpowers/specs/2026-12-09-trip-screen-design.md](../specs/2026-12-09-trip-screen-design.md) (incl. "Missed bus, broken change" and "Answers to the builder check"), the mockup source in [docs/superpowers/specs/mockups/trip-screen/](../specs/mockups/trip-screen/), and the web design §4–5. Read them first.

## Global Constraints

- The browser calls only web's `/api/v1/*`; web computes nothing (it renders transit's fields; dot position, current bus, arrival time and stops-to-go all come from transit).
- REST paths versioned, nouns, kebab-case; errors problem+json `VALIDATION` / `NOT_FOUND` / `UNAVAILABLE`; contracts regenerated (`uv run python -m transit.openapi ../../contracts/openapi/transit.json`, same for assistant).
- Tests never call Stride, Nominatim, AWS or a real LLM; Playwright never reaches a real service or the internet (tiles routed to a blank image).
- CI gates exactly as CI runs them: root `uv run --project services/transit --locked ruff check .` and `ruff format --check .` (Markdown code blocks included); each Python service at **100% coverage**; web `npm run lint && npm run typecheck && npm test && npm run build`; `npx playwright test`.
- Copy in Hebrew, the mockup's words: "לצ'אט", "תחנות" / "מפה", "אתם עליו", "אחר כך", "ירדתם", "עליתם כאן", "יורדים כאן", "עולים כאן", "התחנה הבאה", "עוד N תחנות עד ההחלפה" / "עד שיורדים", "מתעדכן כל 30 שניות", "עודכן HH:MM", "אין עדכון מאז HH:MM", "הגעתם", "ההחלפה כבר לא תצליח", "האוטובוס כבר עבר", "לתכנן מחדש מכאן", "פספסתי את האוטובוס", "התחלה", "מתכננים מחדש מהמקום שלכם.", "משוער לפי לוח הזמנים".
- Refresh: every 30 s while visible and on return to the tab; a failed poll keeps the last answer; "אין עדכון מאז" when `as_of` is older than 2 minutes (setting-like constant in `strings`/hook: `STALE_MS = 120_000`).
- Commit steps mean: stop and list the files for the user; never run git.

## Review Focus

1. **A rider who opens the trip screen after the first bus already left the boarding stop** (they tapped התחלה late): the screen must not draw the dot "ahead" of the rider as if they are on it; the check's `catchable: false` shows the banner with re-plan (Task 2 `test_late_start_shows_not_catchable`, Task 5 `it("a late start shows the banner, not a riding bus")`).
2. **A trip crossing midnight** (24:40 trip on the previous service date): stops' times and `current_leg` stay right (Task 2 `test_after_midnight_journey`).
3. **Tracking unavailable for one leg** (Stride down, or `NOT_FOUND` for a trip the timetable reloaded away): the screen keeps the other legs and the last answer, says how old it is, never a blank screen (Task 2 `test_stride_down_estimates`, Task 4 `it("a failed poll keeps the last answer and says how old it is")`).
4. **Back after a re-plan**: pressing the browser's Back on the trip screen returns to the chat once; after "לתכנן מחדש מכאן" the chat shows the new cards and Back doesn't reopen the old trip (Task 5 `it("back returns to the chat as it was")`, `it("replan goes to the chat and sends the action")`).
5. **Desktop width** (≥ 1024 px): list and map side by side, no switch, map mounted once (Task 5 `it("desktop shows both without the switch")`).

---

### Task 1: Transit: shapes cut to the rider's part

**Files:**
- Modify: `services/transit/src/transit/route_line.py` (`RouteLine.between`), `services/transit/src/transit/api.py` (`get_shape` query `from`, `to`)
- Test: `services/transit/tests/test_route_line.py`, `tests/test_tracking_api.py` (shape cases)

**Interfaces:**
- Produces: `RouteLine.between(first: int, last: int) -> list[Point2]` (points from stop `first` to stop `last` along the line, ends exactly at those stops' positions on it); `GET /v1/trips/{id}/shape?from=&to=` (both optional ints ≥ 0; `from < to < number of stops` else 422 `VALIDATION`).

- [ ] **Step 1: Failing tests**: `test_between_road_line` (a road line of 4 stops: `between(1, 3)` starts at `along(1, 0)` and ends at `along(2, 1)`, keeps the road points in between); `test_between_straight_line` (straight shape: exactly the stops 1..3); `test_shape_from_to` (API on the live fixture: `points[0]` / `points[-1]` equal the cut ends; `from=3&to=1` → 422; `to` past the last stop → 422; no `from`/`to` → unchanged full line).
- [ ] **Step 2:** `uv run pytest tests/test_route_line.py tests/test_tracking_api.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS; regenerate contract; transit at 100%.
- [ ] **Step 5: Commit** (list files).

---

### Task 2: Transit: `POST /v1/journey-trackings`

**Files:**
- Create: `services/transit/src/transit/journeys/follow.py`
- Modify: `services/transit/src/transit/journey_answers.py` (models + `journey_tracking`), `api.py`
- Test: `services/transit/tests/test_journey_trackings_api.py`

**Interfaces:**
- Consumes: `tracking.tracking(...)`, `journeys.check.check_journey(...)`, `LegRefIn` / `JourneyCheckOut` from `journey_answers.py`.
- Produces:

```python
class JourneyTrackingIn(BaseModel):  # extra="forbid"
    legs: list[LegRefIn]  # 1..3, as journey checks
    egress_walk_min: int  # 0..60


class TrackedStopOut(BaseModel):
    code: int
    name_he: str
    name_en: str | None
    lat: float
    lon: float
    scheduled_at: datetime
    expected_at: datetime
    passed: bool
    role: Literal["board", "alight", "between"]


class TrackedLegOut(BaseModel):
    line: LineOut
    trip: TripOut
    state: Literal["done", "riding", "waiting"]
    stops: list[TrackedStopOut]  # board_index..alight_index of the trip
    bus: TrackBusOut  # step 7's
    bus_after: int  # index in `stops` just passed; -1 before boarding
    stops_to_go: int | None  # current leg only: stops left until `alight`


class JourneyTrackingOut(BaseModel):
    current_leg: int | None  # None: arrived
    legs: list[TrackedLegOut]
    check: JourneyCheckOut
    arrive_at: datetime  # last stop's expected_at + egress_walk_min
    as_of: datetime
```

Rules (design §1 and its answers): per leg, step 7's `tracking` (all legs in parallel); `current_leg` = first leg whose `alight` stop is not `passed`, else None; `state`: before current → `done`; current with `bus_after >= 0` → `riding`; current with `bus_after == -1`, and later legs → `waiting`; `bus_after` = last index in the cut `stops` with `passed` true, else −1; `stops_to_go` = stops after `bus_after` up to `alight` for the current leg. Unknown trip → 404, stops not on trip → 422, 4 legs → 422 (reuse check's validation).

- [ ] **Step 1: Failing tests** (journeys fixture, clock fixed, Stride faked as in `test_journey_checks_api.py` by monkeypatching `tracking`'s Stride positions or the `arrivals` used by the check):

```python
def test_before_the_first_bus(...)         # 07:55 for 21→22: current 0, leg0 waiting (bus_after -1), leg1 waiting, stops cut to board..alight with roles
def test_riding_the_first_bus(...)         # 08:10: current 0, leg0 riding, bus_after 0, stops_to_go 1
def test_between_buses(...)                # 08:17: leg0 done, current 1, leg1 waiting
def test_riding_the_second_bus(...)        # 08:25: current 1, riding
def test_arrived(...)                      # 08:40: current_leg None, all done, arrive_at == last expected_at + egress
def test_loop_line_keeps_the_right_visit(...)  # T81a board_index 2: stops start at the second O1
def test_after_midnight_journey(...)       # T91a 00:45 Tue: riding, times on 2026-12-08
def test_late_start_shows_not_catchable(...)   # first bus passed by arrivals: check.catchable False, leg0 still drawn as tracking says
def test_stride_down_estimates(...)        # Stride fails: bus.source "estimated", answer still 200
def test_errors(...)                       # unknown trip 404; alight before board 422; 4 legs 422; egress 61 → 422
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement `follow_journey(...)` in `journeys/follow.py` and the answer/route.
- [ ] **Step 4:** PASS; contract regenerated; transit at 100%; root ruff.
- [ ] **Step 5: Commit** (list files).

---

### Task 3: Assistant: the `replan` action

**Files:**
- Modify: `services/assistant/src/assistant/graph.py` (`Replan` action, `apply_action`), `api.py` (the action union), `words.py` (`replan_ok`)
- Test: `services/assistant/tests/test_graph_plan.py`, `tests/test_chat_api.py`

**Interfaces:**
- Produces: action `{"type": "replan"}`; sentence `replan_ok` (he "מתכננים מחדש מהמקום שלכם.", en "Planning again from where you are."). Behaviour: origin ← the turn's GPS as a confirmed `Place` named `my_location` (no GPS: keep the confirmed origin), `time` ← "now", `time_type` ← "depart_at", destination / sort / `prefers_bus` kept, `walk_offered` ← True (no walk suggestion on a re-plan), then plan (no map).

- [ ] **Step 1: Failing tests**: `test_replan_from_gps` (after cards, action replan with a new location → `plan_journey` called with that origin and `time` None; texts start with `replan_ok`; no `confirm_places`); `test_replan_without_gps_keeps_origin`; `test_replan_never_suggests_walking` (plan says `walk_suggested` → cards, not `walk_only`); chat API accepts `{"type": "replan"}`.
- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement. **Step 4:** PASS; assistant at 100%; contract regenerated. **Step 5: Commit**.

---

### Task 4: Web: types, routes, `useTrip`

**Files:**
- Modify: `services/web/src/lib/types.ts`, `lib/api.ts`, `app/api/v1/shapes/[id]/route.ts` (pass `from`, `to`)
- Create: `app/api/v1/journey-trackings/route.ts`, `lib/use-trip.ts`
- Test: `app/api/v1/routes.test.ts`, `lib/use-trip.test.tsx`

**Interfaces:**
- Produces: types `TrackedStop`, `TrackedLeg`, `TrackBus`, `JourneyTracking` (mirror Task 2), `Action` gains `{ type: "replan" }`; `trackJourney(journey: Journey, signal?): Promise<JourneyTracking | null>` (body: legs as `checkJourney` sends + `egress_walk_min: journey.egress_walk.walk_min`); `getShape(tripId: string, from: number, to: number, signal?): Promise<{ points: [number, number][] } | null>`; `useTrip(journey: Journey): { tracking: JourneyTracking | null | undefined; stale: boolean; shapes: ([number, number][] | null | undefined)[] }` (shapes fetched once per leg with its `board.stop_index` / `alight.stop_index`; polling as `useJourney`, failed poll keeps the last answer, `stale` = `as_of` older than `STALE_MS`, stops polling when `current_leg` is null).

- [ ] **Step 1: Failing tests**: the route forwards POST bodies (≤ 4 KiB, JSON only) and the shapes route forwards `from`/`to` only when both are digits; `useTrip` posts on mount with `egress_walk_min`, every 30 s and on tab return, **`it("a failed poll keeps the last answer and says how old it is")`** (fake timers: 503 after a good answer → same tracking, `stale` true after 2 min), stops after `current_leg: null`, fetches each leg's shape once with its indexes.
- [ ] **Step 2:** `npm test`. FAIL. **Step 3:** Implement. **Step 4:** PASS, lint, typecheck. **Step 5: Commit**.

---

### Task 5: Web: the trip screen

**Files:**
- Create: `services/web/src/components/trip-screen.tsx` (header, switch, banner, layout), `trip-stops.tsx` (the list), `trip-map.tsx` + `trip-map-loader.tsx` (react-leaflet, `ssr: false` as `place-map-loader`)
- Modify: `components/option-card.tsx` (the open card's **התחלה** button), `components/chat.tsx` (show the screen, history entry, Back, replan), `lib/strings.ts`
- Test: `components/trip-screen.test.tsx`, `components/chat.test.tsx`

**Interfaces:**
- Consumes: `useTrip`, `TrustBadge`, `Confidence`, `reasonText`, `clock` (Task 4 and PR 2).
- Produces: `<TripScreen journey onBack onReplan />`; `OptionCard` gains `onStart?: () => void` (shown only when open); `chat.tsx` keeps `trip: Journey | null` in state, pushes a history entry when opening and closes on `popstate`.

Behaviour (mockup + design §2): header (לצ'אט, badge from `check.trust`, destination = last leg's alight stop name, "מגיעים HH:MM · עוד N דק'" from `arrive_at`, plates, reason line); switch תחנות / מפה below 1024 px, both side by side at ≥ 1024 px; list per leg (header with "אתם עליו" / "אחר כך" / "ירדתם" and the `bus.source` mark, "משוער לפי לוח הזמנים" for estimated; stops with roles; done grey, riding blue ahead / grey behind with the bus dot after `stops[bus_after]`, waiting dashed; struck `scheduled_at` when it differs from `expected_at`); the walk between legs from `check.connections`; the final walk; "פספסתי את האוטובוס" under the current leg's header; banner when `!check.catchable` (text by `check.legs[0].passed === "yes"` ? "האוטובוס כבר עבר" : "ההחלפה כבר לא תצליח", the fallback when present, button "לתכנן מחדש מכאן"); "הגעתם" when `current_leg` is null; footer "מתעדכן כל 30 שניות · עודכן HH:MM" or "אין עדכון מאז HH:MM". Map: each leg's shape (done `passed` colour, riding `road`, waiting dashed light), dotted straight walks between the alight and next board stops, stops, the bus marker at `bus.lat/lon` (dashed ring when estimated), the destination, the next-stop card from the current leg (`stops[bus_after + 1]`, `stops_to_go`, the change's spare minutes).

- [ ] **Step 1: Failing tests** (map loader mocked to a stub that lists what it was given):

```tsx
it("lists each bus's stops with marks, the dot and the walk")       // riding fixture: "אתם עליו", "יורדים כאן", dot after the 2nd stop, walk line with spare minutes
it("waiting and done legs look different")                          // data-state attributes "waiting" / "done"
it("an estimated bus says so")                                      // "משוער לפי לוח הזמנים"
it("a late start shows the banner, not a riding bus")               // catchable false + passed yes → "האוטובוס כבר עבר", button "לתכנן מחדש מכאן"
it("arrived")                                                       // current_leg null → "הגעתם", no "פספסתי"
it("the switch shows the map with shapes, walks and the next-stop card")
it("desktop shows both without the switch")                         // matchMedia ≥1024 mocked
it("a failed poll keeps the screen and shows the stale line")
it("start opens the trip screen from the open card")                // chat.test: התחלה → TripScreen
it("back returns to the chat as it was")                            // popstate and לצ'אט → chat, open card kept
it("replan goes to the chat and sends the action")                  // button and "פספסתי" → POST /api/v1/chat {action:{type:"replan"}}, screen closed
```

- [ ] **Step 2:** `npm test`. FAIL. **Step 3:** Implement. **Step 4:** `npm run lint && npm run typecheck && npm test && npm run build`. PASS. **Step 5: Commit**.

---

### Task 6: Playwright end to end

**Files:**
- Create: `services/web/playwright.config.ts`, `services/web/e2e/mock-services.ts`, `services/web/e2e/fixtures/*.json` (and `.sse` for the assistant turns), `services/web/e2e/trip.spec.ts`
- Modify: `services/web/package.json` (`@playwright/test` dev dependency, `"e2e": "playwright test"`), `services/web/.gitignore` (`playwright-report/`, `test-results/`), `services/web/tsconfig.json` / eslint config if `e2e/` needs including

**Interfaces:**
- `mock-services.ts`: one Node `http` server on port 4010 answering `POST /v1/chat` (SSE turns in order from fixtures: first turn → `confirm_places`; `confirm_places` action → `options`), `POST /v1/journey-checks`, `POST /v1/journey-trackings` (a sequence: first answer riding, later answers for the failure test 503), `GET /v1/trips/{id}/shape`, `GET /v1/reliability`; everything else 404 problem+json. Transit and assistant URLs both point at it (`TRANSIT_URL` / `ASSISTANT_URL` = `http://127.0.0.1:4010`).
- `playwright.config.ts`: `webServer` = [the mock (`npx tsx e2e/mock-services.ts`), `npm run build && npm run start -- -p 3100` with those env vars]; `use.baseURL` `http://127.0.0.1:3100`, viewport 390×844, `locale: "he-IL"`, geolocation granted (32.0168, 34.9457); `page.route("https://tile.openstreetmap.org/**")` → a 1×1 PNG; Chromium only.

- [ ] **Step 1: Write the spec**: `test("chat to trip screen")`: send "לשוהם עכשיו" → confirm card → אישור → cards with the top one open → התחלה → list shows "אתם עליו", "יורדים כאן", the change line → מפה → map has the route and "התחנה הבאה" → לצ'אט → cards still there. `test("a failed refresh keeps the screen")`: after the first tracking, the mock fails; after 30 s (Playwright `page.clock`) the list stays and "אין עדכון מאז" appears after 2 min.
- [ ] **Step 2:** Record fixtures from the branch's own transit (journey trackings, checks, shapes, reliability for one Barkat → Shoham option) and hand-write the two assistant SSE turns; trim to what the screen reads.
- [ ] **Step 3:** `npx playwright test`. Expected: PASS twice in a row (no flakiness).
- [ ] **Step 4:** The `e2e` job in `pr.yml` already runs `npx playwright test` once `playwright.config.ts` exists: check its steps match (`npm ci`, `npx playwright install --with-deps chromium`); no other CI change.
- [ ] **Step 5: Commit** (list files).

---

### Task 7: A real run and the docs

- [ ] **Step 1:** Real services: plan a trip with a change, open the trip screen; screenshots at 390 px (list, map, banner by simulating a late start if live data allows) and 1280 px; compare with the mockup; record in the design ("By hand"). Fix real differences.
- [ ] **Step 2:** Docs: spec §2 *Follow* and §3 sequence (journey trackings), §4 REST list, §9 tests (Playwright row); workflow step 13 done note; web design §4–5 pointer to this design.
- [ ] **Step 3: Commit** (list files). Then the final whole-branch review.
