# The trip screen and Playwright (design)

> The look described here is replaced by the [redesign](2026-12-13-redesign-design.md) (2026-12-13). The behaviour still holds where that design does not change it.

Workflow step 13 (`feat/web-tracking`). Spec: §2 *Follow*, FR6, §9. Builds on the web design ([2026-12-08-web-design.md](2026-12-08-web-design.md), screens 4 and 5), the transfers designs ([transit](2026-12-09-transfers-design.md), [chat and cards](2026-12-09-transfers-chat-design.md)) and step 7's tracking. Mockup approved by the user (2026-12-09): [Punto: trip screen](https://claude.ai/artifact/B5kMiC2AowSHEB9iuQcvgn); its source is in [mockups/trip-screen/](mockups/trip-screen/) (`stops.dc.html`, `map.dc.html`).

## Intent

The rider chose an option and is on the way. One screen answers "where is my bus, when do I get off, and will I make the change?", for the whole trip, without the chat and without the model (it works when the LLM is down: CLAUDE.md).

## Decisions taken with the user

- Web design §4–5 stand: a header with a תחנות / מפה switch; the stops on one line, grey behind the bus and blue ahead; the bus as a dot between the last passed stop and the next (dashed and labelled "משוער לפי לוח הזמנים" when estimated); a map with the trip's line, the stops, the bus and a card with the next stop; refreshed every 30 s; desktop shows list and map side by side; Back returns to the chat as it was.
- **One continuous line for a trip with changes** (user's choice, option A): the rider's stops on the first bus, the walk between stops, the stops on the next bus, on one list and one map. The bus you're on carries the dot; a later bus is drawn "waiting" (dashed, "לוח זמנים · עוד לא יצא") until it is the current one.
- The mockup's look: the route's colour badge and the tight-change line at the top; the arrival time and minutes left; "עליתם כאן" / "יורדים כאן" / "עולים כאן" marks; expected time with the timetable time struck through when they differ; under the walk, the minutes to spare and "אם תפספסו: הבא בעוד N דק'"; on the map, the ridden part grey, the current bus solid blue, the walk dotted, a later bus dashed; the next-stop card ("עוד N תחנות עד ההחלפה"); "מתעדכן כל 30 שניות".
- Only the rider's part of each bus's route is shown (boarding to getting off), not the whole trip's stops.

## Goals

- **התחלה** on the open card opens the trip screen for that option.
- Every 30 s while visible: where each bus is, the expected times, the route's colour and its reason, the changes' spare minutes.
- Playwright end to end (chat → map confirm → option cards, the top one open → התחלה → trip screen, list and map), services mocked, in `pr.yml` (the `e2e` job, already there, turns on when `playwright.config.ts` exists).

## Non-goals

- Notifications, background tracking, a saved trip after reload (the trip screen lives in the page's memory, like the chat: spec "Not included").
- Real street walking lines on the map (straight dotted line, as the spec's walking rule).
- A new reliability view on this screen (the card has it).

## Anti-goals

- A screen that computes where the bus is in the browser (web computes nothing).
- The dot shown on a bus the rider isn't on yet.
- A stale screen after the tab comes back, or after transit stops answering: say how old it is.

## Approaches (picked: A)

| | **A. One continuous line (picked)** | B. One bus at a time |
|---|---|---|
| For | The whole trip at a glance; the change is where the risk is, and it stays visible | Simpler: the step 11 screen as it was |
| Against | Transit must say which bus is current and trim each trip to the rider's stops | Loses the change and the second bus from view |

How the data comes (my call): **transit answers the whole journey in one call**, so web draws without deciding anything. Alternative considered: web calls step 7's tracking per bus and stitches them (two requests per refresh, and web would have to decide which bus is current and cut the stop lists: that is computing).

## Design

### 1. Transit: `POST /v1/journey-trackings`

A noun, like `journey-checks`. Body: the option's legs as journey checks take them (`trip_id`, `service_date`, `line_ref`, `board_code`, `alight_code`, `board_index`, `alight_index`), 1–3 legs. Answer:

- `current_leg`: the index of the bus the rider is on or waiting for: the first leg whose bus has not passed its alighting stop (`passed` on that stop from step 7's tracking); after the last, `null` (arrived).
- `legs[]`, each from step 7's tracking for that trip, **cut to the rider's stops** (`board_index` … `alight_index`): `line`, `trip`, `state`: `done` | `riding` | `waiting` (`riding` = the current leg and its bus `on_route` past or at the boarding stop; `waiting` = current or later and its bus not yet at the boarding stop; `done` = before the current one), `stops[]` (code, names, lat, lon, `scheduled_at`, `expected_at`, `passed`, and `role`: `board` | `alight` | `between`), and `bus` (step 7's: `source` live / estimated, `lat`, `lon`, `delay_min`, `gps_age_min`, `last_seen`), with `bus_after`: the index in this leg's `stops` the bus has just passed (`-1`: not yet at the boarding stop; the dot is drawn between `bus_after` and `bus_after + 1`).
- The journey check's answer for the same legs (`trust`, `trust_reason`, `connections`, `catchable`), so the header and the change line need no second call.
- `as_of` (when transit made the answer).

Errors and limits as journey checks (unknown trip 404, stop not on the trip 422, 1–3 legs). It reuses step 7's `tracking` per leg and PR 1's `check_journey`; no new matching or rules.

**Shapes** (my call): `GET /v1/trips/{id}/shape` gains optional `from` and `to` (stop indexes): the line cut to the rider's part, by projecting the two stops onto it (the same projection step 7 uses for `road` shapes; for straight-line shapes, the stops themselves). Fetched once per leg.

### 2. Web

- **Route handlers**: `POST /api/v1/journey-trackings` (as journey checks: JSON only, ≤ 4 KiB, forwarded); `/api/v1/shapes/{id}` passes `from` and `to`.
- **Opening**: the open card's **התחלה** button (under the legs) opens the trip screen in the same page; the browser's Back (a history entry) and "לצ'אט" return to the chat exactly as it was (scroll and open card kept). Not a separate URL: the screen needs the option, which lives in the chat's memory. *(My call.)*
- **Screen** (`components/trip-screen.tsx`, `trip-stops.tsx`, `trip-map.tsx`, `lib/use-trip.ts`): as the mockup. `useTrip(journey)` polls `journey-trackings` every 30 s while visible and on return to the tab, keeps the last good answer on a failed poll (as PR 2's check), and shows "עודכן HH:MM" from `as_of`; older than 2 minutes shows "אין עדכון מאז HH:MM" in the partial colour.
  - List: per leg a header (line, "אתם עליו" / "אחר כך" / "ירדתם", and its `source` mark); `done` legs grey; `waiting` legs dashed; the bus dot drawn in the current leg after `stops[bus_after]`; the walk between legs from `connections` (metres, minutes, spare minutes, fallback when risky); the final walk to the destination from the plan's `egress_walk`; the arrival time from the last stop's `expected_at` plus that walk (transit sends it as `arrive_at` with the trackings: my call, so web adds nothing).
  - Map: react-leaflet as step 12, OpenStreetMap tiles; each leg's cut shape (done grey, riding solid road blue, waiting dashed light blue), the walks as dotted straight lines, stops, the bus marker, the destination, and the next-stop card ("התחנה הבאה", its expected time, "עוד N תחנות עד ההחלפה" / "עד שיורדים", counted by transit as `stops_to_go` on the current leg).
  - Desktop (≥ 1024 px): list and map side by side, no switch.
- **Strings**: every new label in `strings.ts`, in the mockup's words.

### 3. Playwright

- `services/web/playwright.config.ts`, tests in `services/web/e2e/`. Two web servers in the config: `next start` (after `next build`) with `TRANSIT_URL` / `ASSISTANT_URL` pointing at **one small mock server** (`e2e/mock-services.ts`, plain Node `http`) that answers the routes the test needs from JSON fixtures in `e2e/fixtures/` (the assistant's SSE turns, transit's journey checks, trackings, shapes, reliability). No real service, no network: OpenStreetMap tile requests are routed to a blank tile by `page.route`.
- The test: open the chat, send "לשוהם עכשיו" (geolocation granted in the context), confirm on the map, see the option cards with the top one open, press **התחלה**, see the stop list (bus dot, "יורדים כאן", the change line), switch to the map (shape drawn, next-stop card), go back to the chat (the cards still there). One more: the trip screen when trackings fail (last answer kept, "אין עדכון מאז").
- `pr.yml`: no change needed beyond the file existing; the `e2e` job already runs `npx playwright test`.

## Tests

- **Transit** (journeys fixture, Stride faked as in PR 1): `current_leg` before, during, between and after the buses; each leg cut to `board_index` … `alight_index` (a loop line keeps the right visit); `state` per leg; `bus_after` before boarding (-1), mid-way and at the alighting stop; `stops_to_go`; the check fields present; 404 / 422; shape `from`/`to` cut for a road shape and a straight one; coverage stays 100%.
- **Web** (vitest): the route handlers; `useTrip` polling, tab return, last answer kept, "אין עדכון מאז"; the list (done / riding / waiting, dot position, marks, struck timetable time, walk line, fallback only when risky, final walk); the map component with the loader mocked (layers and the next-stop card); התחלה opens it and Back returns with the open card kept; nothing but `/api/v1/*` requested.
- **Playwright** as above, in CI.
- **By hand**: a real trip with a change, 390 px and 1280 px screenshots against the mockup.

## Missed bus, broken change (user decision, 2026-12-09)

Transit sees the buses, not the rider, so the screen can't know the rider missed a bus; the rider tells it.

- **A broken change** (the check says `catchable: false` because a change's slack went below zero, or the first bus has passed): a banner at the top, in the red colour: "ההחלפה כבר לא תצליח" (or "האוטובוס כבר עבר"), the fallback ("הבא אחריו בעוד 55 דק'") when the check has one, and a button **"לתכנן מחדש מכאן"**.
- **"פספסתי את האוטובוס"**: a small link under the current bus's header in the list (and on the map's next-stop card), always there while a bus is current.
- Both go back to the chat and send a new action **`replan`** (`{"type": "replan"}`, with the browser's location as every chat request has): the assistant sets the trip's origin to the rider's GPS (or keeps the confirmed origin when there is no GPS), the time to now, `depart_at`, keeps the destination, sort and `prefers_bus`, and plans: the new cards appear in the chat (no map to confirm: the destination is already confirmed and the origin is where the rider is). Sentence before them: "מתכננים מחדש מהמקום שלכם." This is a small assistant change in this PR (the action, its test, the sentence; the chat API contract regenerated).

## Answers to the builder check (my calls)

- **Which data moves the dot and the current bus**: step 7's tracking per leg (live position when there is one, else the timetable shifted by the last known delay: its `source` says which). It alone decides `passed`, `bus_after` and `current_leg`. The journey check decides only the colour, the reason and `catchable`; its `passed: maybe` doesn't move the screen. A bus moved on by the timetable alone is drawn with the dashed "משוער" dot, so the rider can see it's an estimate.
- **The trip is over** (`current_leg: null`): the header says "הגעתם", every leg is grey, polling stops; the screen stays until the rider goes back to the chat.
- **The arrival time**: the request body gains `egress_walk_min` (integer 0–60, the plan's `egress_walk.walk_min`); transit adds it to the last stop's `expected_at` as `arrive_at`. Web adds nothing.
- **One PR** on `feat/web-tracking` (workflow: one step, one branch): transit's endpoint and shape cut first, then the web screen, then Playwright, whose fixtures are recorded from the branch's own transit.
- **No MCP tool** for trackings: the assistant has no use for it (it explains with `check_journey`), and FR7's outside clients have `bus_position`.

## Left to the builder

Component splits, the mock server's routing table, fixture contents (recorded from the real services once, then trimmed), the exact Hebrew of labels not in the mockup.

## By hand (2026-12-09 ~22:50, real services)

- Barkat → Shoham at night: a three-bus option (173 → 277 → 506), התחלה → the trip screen in 6 s. The list shows each bus's stops (only the rider's), "עולים כאן" / "יורדים כאן", the walks between buses with the spare minutes and "אם תפספסו", the timetable mark ("משוער לפי לוח הזמנים") since no bus had started, "פספסתי את האוטובוס" under the current bus.
- 1280 px: list and map side by side; each bus's line cut to the rider's part, on the roads; walks dotted.
- Found and fixed: a Leaflet error (`_leaflet_pos`) when the chat's confirm map was removed during its zoom animation (step 12); both maps now frame without animation.
- Playwright (mocked): 3 tests, 14 s, passed twice in a row.
