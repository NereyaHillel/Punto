# Transfers: trips with several buses (design)

Branch `feat/transfers`. Replaces workflow step 16 ("Stretch: one-transfer trips") and comes **before step 13** (the trip screen), because the screen has to follow a trip of several buses. Spec: §2 (*Choose*, *Not included*), §4 ("Planner (in transit)"), §5, §9. Builds on the step 4 planner ([design](2026-12-07-trip-planner-design.md)), live delays ([planner-live](2026-12-08-planner-live-design.md)), reliability (step 6) and the step 12 cards ([web design](2026-12-08-web-design.md)).

## Intent

Today Punto only offers a single bus that serves a stop near the rider and a stop near the destination. When there is none it says "no direct bus", and when that one bus is slower than walking it offers nothing but walking. In both cases a rider who needs a bus gets nothing. Real trips change buses and walk between stops, and other apps plan them.

Punto's promise ("will it actually come, and how much to trust the minutes") matters *more* with transfers: a trip is only as good as its connections. So Punto plans trips with several buses **and** says how safe each connection is, which other apps don't.

## Decisions taken with the user (2026-12-09)

- Trips may use **several buses** (not only one transfer), with **walks between stops** in the middle.
- Approach **A**: the planner keeps the timetable in memory and searches in rounds (RAPTOR), inside transit.
- **The colour now answers "how much can I trust this whole route?"**, for every option (a direct trip is a route with no changes). It weighs whether the first bus is really coming, each line's reliability and whether each change will hold. This **changes the spec's green / orange / red** (§2): see section 5.
- Each bus keeps a separate mark for **how its minutes are known** (live GPS / old GPS / timetable). It no longer decides the colour.
- Each **connection** gets a check; a risky one warns "חיבור צפוף: ייתכן שתפספסו" with the reason.
- Every connection shows the **fallback**: "if you miss it, the next one is in N minutes".
- The planner **prefers a bigger buffer** over saving two minutes.
- Limits (settings): at most **3 buses**, at most **400 m** of walking between stops, at least **3 minutes** buffer.
- **Walking never hides the buses.** Bus options slower than walking are still offered, ranked after the faster ones, with a walking line ("או ללכת ברגל: 39 דק'"). Walking alone is the answer only when the walk is short (**about 10 minutes**, a setting), and even then the rider can ask for buses ("באוטובוס", "לא רוצה ללכת"). The chat never repeats the same sentence to a different request.

## Goals

- Up to 5 options for any origin, destination and time, with 1 to 3 buses each.
- Options include direct trips whenever one is reasonable: a direct bus is never lost to a slightly faster trip with a change.
- Each option has its legs, its connections (slack, tight or not, the fallback) and, while the card is on screen, a live check that updates every 30 s.
- The same speed as today for the rider: a plan inside the chat's 3 s live budget.
- The stuck conversation in the screenshot (2026-12-09, Barkat → Shoham) can't happen: the rider always has a way to get the buses.

## Non-goals

- Trains and other modes (spec: buses only).
- Real street walking routes (straight line × 1.3, as today).
- Accessibility (step-free trips, slower walking): a later step; the design must not block it (walking speed and limits stay settings).
- The trip screen for several buses: step 13 designs it with this contract.
- Vague places (a whole town confirmed as the origin): a separate small fix after this.

## Anti-goals

- A route that looks green while a change is likely to be missed.
- Red because data is missing: "we don't know" is orange; red means "likely to fail".
- Five cards that are the same trip with a different, longer change.
- A connection with less than the minimum buffer, or a walk between stops longer than the limit.
- "Walk" as the only answer when buses exist and the walk is long.
- A red route only because its second bus has not started yet (no GPS is normal for a bus that hasn't left).

## Approaches (picked: A)

| | **A. RAPTOR in memory (picked)** | B. Rounds as SQL | C. OpenTripPlanner beside transit |
|---|---|---|---|
| How | Timetable as arrays per service date, built from Postgres; rounds = buses ridden, walks between rounds | Each round is a query over a 2–3 h window | A Java planner with its own copy of the feed |
| For | The standard method; any number of buses; fast once built | No new memory or build | Proven, many features |
| Against | New code that must be fast in Python | The direct-only query already takes 1–2 s; three rounds may not fit | 2–4 GB RAM on the shared machine, rules move out of transit, trust layer still to build |

Picked **A** (user). B was the cheaper first try; the user chose to go straight to the method that scales.

## Facts (2026-12-09, real feed, local Postgres)

- `gtfs.stop_times`: 13.5 M rows (1.8 GB with indexes); 352,782 trips; 30,512 stops; 6,672 routes; 6,830 shapes.
- One weekday (Wed 2026-12-09): **115,710 active trips, 4.3 M stop events**. As two int32 arrays (arrival, departure) that is ~35 MB per service date.
- Stop pairs within 400 m straight line: **303,577** (directed). Small enough to keep in memory.
- The machine (t3.xlarge, 16 GB) also runs Postgres, Langfuse (Docker), assistant and web.

## Design

### 1. Words

- **Journey**: one option: legs from origin to destination.
- **Leg**: one bus ride (a trip, board stop, alight stop). Between legs, a **connection**: a walk (possibly 0 m at the same stop) and a wait.
- **Slack** of a connection: next leg's boarding time − previous leg's alighting time − the walk between them (minutes). Uses expected times when live delays are known.

### 2. The timetable in memory (`transit/journeys/timetable.py`)

- Built from the `gtfs` tables, **per service date**, for **every date a request can touch**: yesterday (past-midnight trips) through today + `plan_horizon_days` (7), so 9 dates. At ~35 MB of times per date plus patterns, the budget is **≤ 600 MB** in total, measured in plan Task 1. Each night the oldest date is dropped and the new last one built. *(My call, from the builder check: building on demand would cost a 30 s wait for "Friday" asked on Monday, and the no-service search needs the whole week.)* A request for a date not built yet (only right after start) answers `UNAVAILABLE`.
- Per service date: **patterns** (trips with the same stop sequence and pickup/drop-off rules, grouped by route) with their trips sorted by departure; for each pattern, arrival and departure seconds as numpy arrays (trips × stops). Per stop: the patterns that serve it and the index in each.
- **Footpaths**: stop pairs within `transfer_walk_max_m` (400) straight line, with walking minutes by the existing rule (× `walk_detour_factor`, at `walk_speed_kmh`). Stops that share a `code` (platforms of one station) count as a walk of their real distance.
- **Rebuild**: at transit start, and when `gtfs.feed`'s last load changes (transit checks it every `journey_reload_check_minutes`, 10). The new structures are built in the background and swapped in at once; a request never sees half a timetable. While nothing is built yet (first start) the planner answers `UNAVAILABLE`, like "no timetable" today.
- A build for one date must take under ~30 s and be done in a worker thread, so transit keeps answering.

### 3. The search (`transit/journeys/raptor.py`, pure: no DB, no clock)

- **Access / egress**: stops within the request's `walk_radius_m` (default `stop_radius_m`, 500) of origin and destination, with walking minutes, as today.
- **Range RAPTOR** over the request window (`plan_window_minutes`, 60): for each departure time from the latest to the earliest, rounds 1..`journey_max_buses` (3). Each round rides the patterns touched in the previous round, then relaxes footpaths. A transfer needs `arrival + walk + transfer_min_slack_minutes (3) ≤ departure`.
- `arrive_by` runs the same search backwards (latest departure that arrives by the time).
- **Result**: **every** journey found for each departure time of the range (not only the overall Pareto set), turned into journeys with their legs. Keeping them is what lets the rules below prefer a journey that leaves earlier for the same arrival with a roomier change. *(My call, from the builder check: no extra search criterion, so the speed target is not at risk. Cost: a roomier change at a **different** stop of the same lines is not looked for.)*
- **Closer stops** (added 2026-12-26): the search boards a bus at the last stop that will do, so a separate step then keeps each journey's buses and picks the stops with the least walking, before the rules below: [closer-stops design](2026-12-26-closer-stops-design.md).
- **No service in the window**: the search runs again from the window's end, one service date at a time up to the horizon, earliest arrival only, and the first journey found is `next_departure`.
- **Speed target**: p95 **< 1.0 s** for one plan at a busy Tel Aviv origin, weekday 08:00, 60 min window, 3 buses, on the real feed. This is measured **first** (plan Task 1), before any other part is built. If plain numpy misses it, the builder stops and reports with numbers; the user then chooses (shorter window, fewer rounds, or a compiled helper).

### 4. Rules that pick the options (`transit/journeys/choose.py`, pure)

In order:

1. **Catchable**: as today (the first bus leaves after the rider can walk to it; `arrive_by` arrives by the time).
2. **Buffer before minutes**: among journeys with the same sequence of lines, a journey whose arrival is within `transfer_prefer_slack_minutes` (5) of a better one but whose smallest slack is larger replaces it (the rider leaves a little earlier for a safer change).
3. **Same rides**: keep one journey per sequence of lines (`(agency_id, short_name)` of each leg), the best left after rule 2 (as "one option per line" today).
4. **Keep a direct trip**: if a direct journey exists and arrives within `direct_keep_minutes` (15) of the fastest, it is in the top 5.
5. **Sort**: `fastest` (earliest arrival; `arrive_by`: latest leave), then fewer buses, then less walking. `least_walking`: least total walking (access + between stops + egress), then `fastest`. Journeys slower than walking (door to door longer than `walk_direct`) go **after** all faster ones, in the same order.
6. Top `max_options` (5).
7. **Roomier changes** (added 2026-12-28): once the figures are read, a chosen route whose change will probably be missed takes a later bus of the same line, if that is worth the wait: [roomier-changes design](2026-12-28-roomier-changes-design.md).

### 5. Connections and the route's colour

**Each connection** in the plan gives:

- `slack_min`, the walk (`walk_m`, `walk_min`) and the **fallback**: the next departure of the same line from the same stop after the one in the plan (`next_min`: minutes after it), or null when there is none in the next `journey_fallback_ahead_minutes` (180).
- `risk`: how the slack compares with the incoming line's delays at its alighting stop (reliability figures already computed, not older than `stats_max_age_hours`):
  - `safe`: slack ≥ the line's **p90** delay (its bad day, ~1 trip in 10).
  - `tight`: median ≤ slack < p90.
  - `likely_miss`: slack < the **median** delay, or the incoming bus's live delay has already eaten the slack.
  - `unknown`: no figures yet. Then `transfer_tight_minutes` (5) is the rule: slack below it is shown as tight; at or above it the change is not warned about, but the route can't be green.
- `basis`: `history` | `default`.
- The plan never starts a reliability computation (each takes 20–40 s); it uses what is cached. **Getting history**: a journey check for the **open** card (`open: true` in its body) queues the computation for each connection's incoming line at its alighting stop, through the existing job queue and its limits (`reliability_max_pending`), so the warning moves from `default` to `history` while the rider looks at it. Closed cards don't queue. *(My call, from the builder check: otherwise alighting stops would almost never have figures.)*

**The route's colour** (`trust`, one per option; thresholds are settings). It replaces the spec's per-bus colour table:

| | Rule |
|---|---|
| 🟢 `green`: you can count on it | The first bus is seen live (GPS ≤ `gps_fresh_minutes`), **every** line is on time ≥ `on_time_pct_green` (70%) at its boarding stop, and every change is `safe` |
| 🟠 `orange`: should work, something is uncertain | Not green and not red: a change is `tight` or `unknown`, a line has no reliability figures or is on time < 70%, or the first bus's GPS is older than `gps_fresh_minutes` |
| 🔴 `red`: don't count on it | More likely to fail than not: a change is `likely_miss`, or the first bus should already be driving (its trip started more than `gps_stale_minutes` ago) and isn't seen |

"We don't know" is never red: when live data is unavailable (Stride down or slow), the first bus is not "missing" but unknown, so the route is at most orange and `trust_reason` says live data is unavailable (`kind`: `live_unavailable`). A later bus that hasn't started its trip has no GPS; that is normal and does not lower the colour on its own (only its line's reliability and its connection do).

Each option also gets **`trust_reason`**: the one fact that decided the colour, as structured data (`kind`: `change_risk` | `line_reliability` | `first_bus_gps` | `first_bus_missing` | `live_unavailable` | `no_history`, with its values: stop, line, slack, p90 or median, on-time %), so the card and the chat can say *why* in one line with tool numbers only.

**How each bus's minutes are known** (`source`, per leg, the shape mark under the line plate; it no longer decides the colour):

| Mark | Rule |
|---|---|
| Filled circle, "בדרך" | `live`: GPS ≤ `gps_fresh_minutes` (15) |
| Half circle, "GPS מלפני N דק'" | `old_gps`: GPS `gps_fresh_minutes`–`gps_stale_minutes` (15–25) |
| Dashed circle, "לוח זמנים" | `timetable`: no GPS, or older than 25 min |

**Live check of a journey on screen**: `POST /v1/journey-checks` (noun, like `trip-plans`): body = the journey's legs (trip id, service date, board and alight stop codes, line_ref) and `open`. Answer, per leg: `minutes`, `eta`, `delay_min`, `gps_age_min`, `source`, or passed / may have passed; per connection: `slack_min` with expected times, `risk`, `basis`, the fallback; and the route's `trust`, `trust_reason` and whether it is still catchable. The web cards call it every 30 s instead of `arrivals` (a direct trip is a journey with one leg). Web computes nothing.

`GET /v1/stops/{code}/arrivals` keeps its `colour` field unchanged until PR 2, when the web stops reading it; then the field is described as the bus's `source` in the contract's next version (tracking and the trip screen use `source`).

Live data from Stride keeps its current rules: each line is asked at most once per `live_cache_seconds`; journey checks share the cache with arrivals and the planner.

### 6. Live delays while planning

The planner-live step keeps working on the **first leg**: a first bus that has already left is replaced, and a late one is still offered. When the first bus's live delay leaves its connection with less than `transfer_min_slack_minutes`, that journey is **dropped** at plan time (no new search: the range search has already found the later alternatives). Later legs use the timetable at plan time; their live state comes from the journey check. A connection that live delays already break (`slack_min` < 0) makes the journey not catchable in the check, and the card says so and points to the fallback.

### 7. API

- **`POST /v2/trip-plans`** (new path: the answer's shape changes). Request as v1. Answer:
  - `options[]`: `id` (stable string: the legs' trip ids and service date), `legs[]` (each: `line`, `trip`, `board`, `alight` as in v1 options today, including `scheduled_time`, `delay_min`, `gps_age_min`), `connections[]` (between legs: `walk_m`, `walk_min`, `slack_min`, `risk`, `basis`, `fallback`), `trust`, `trust_reason`, `leave_at`, `arrive_at`, `total_min`, `walk_m` (all walking), `buses`, `slower_than_walking`. The plan's `trust` uses what it knows at plan time (first leg live from planner-live, cached figures); the journey check keeps it current.
  - `walk_direct` (as today) and **`walk_suggested`**: `walk_direct.walk_min ≤ walk_only_max_minutes` (10).
  - `empty_reason`: `no_stops_near_origin` | `no_stops_near_destination` | `no_service` (+ `next_departure`, now a journey) | `no_route` (nothing with up to 3 buses within the horizon). **`walk_faster` is gone.**
- **`POST /v1/journey-checks`** (new), above.
- **`/v1/trip-plans`** *(removed in PR 2, with MCP `plan_trip`)* is removed in the same PR that moves the assistant and web to v2 (only our own services call it). *(My call: keeping two planners doubles the work; the version rule protects outside clients, and there are none.)*
- Contracts written first in `contracts/openapi/transit.json`, then regenerated (CLAUDE.md).

### 8. MCP and assistant

- MCP `plan_trip` returns the v2 shape; a new tool **`check_journey`** wraps journey-checks for "why orange?" / "will I make the change?".
- Assistant summary: one sentence from tool values ("מצאתי 3 אפשרויות. הראשונה: קו 71 ואז קו 5, יציאה ב-09:57."). With `walk_suggested`: walking first ("הכי מהיר ללכת: 8 דקות"), no cards; the rider asking for a bus ("באוטובוס", "לא רוצה ללכת", "מתי האוטובוס") re-plans and shows the cards, with the walking line. Without `walk_suggested`, the cards always show and the walking line is added when a bus is slower than walking.
- The understand step learns **"prefers bus"** as part of the trip, so later turns keep it.
- `selected` becomes the option `id`; explain facts come from `check_journey` (legs, connections) plus `stop_reliability` for the leg asked about (first leg by default, or the leg whose line the rider names).
- Any number in a reply still comes from a tool result (CLAUDE.md); the number check covers the new fields.

### 9. Web

- A card shows the line plates in order with an arrow and a walk icon between them ("71 ← 🚶 3 דק' ← 5"), leave and arrive times, the route's colour (with its words: "אפשר לסמוך" / "כדאי לשים לב" / "לא כדאי לסמוך") and one line of `trust_reason` ("חיבור צפוף בתחנה X: קו 71 מאחר לפעמים 6 דק', יש לכם 4"). A risky change also shows the fallback ("הבא אחריו בעוד 12 דק'"). Each bus shows its `source` mark under its plate.
- The open card lists the legs, each with its stop, time, mark and reliability at its boarding stop (`reliability` per leg, already in the web routes).
- A slower-than-walking option shows "או ללכת ברגל: 39 דק'" above the cards. *(Changed in PR 2's design: the walking line shows whenever walking takes at most 60 min: [transfers-chat design](2026-12-09-transfers-chat-design.md).)*
- New route handler `POST /api/v1/journey-checks` → transit; `/api/v1/trip-plans` is not used by the browser (the assistant plans).

### 10. Settings (new)

`journey_max_buses` 3, `transfer_walk_max_m` 400, `transfer_min_slack_minutes` 3, `transfer_prefer_slack_minutes` 5, `transfer_tight_minutes` 5, `direct_keep_minutes` 15, `walk_only_max_minutes` 10, `journey_memory_budget_mb` 600, `journey_reload_check_minutes` 10, `journey_fallback_ahead_minutes` 180. Added by the closer-stops design: `closer_stop_max_extra_minutes` 2, `closer_stop_min_saving_m` 50.

## Delivery: two PRs

1. **`feat/transfers`** (transit): the in-memory timetable, the search, the rules, `/v2/trip-plans`, `/v1/journey-checks`, MCP `plan_trip` (v2 shape behind a new tool name `plan_journey` until PR 2 switches) and `check_journey`. v1 stays untouched, so main keeps working.
2. **`feat/transfers-chat`** (assistant + web): the walking rule in the chat, the new summary and explain facts, the cards with legs, journey checks; v1 and the old tool removed.

The workflow gets a step **12b** for these two PRs; step 16 is removed; step 13's design follows journeys.

## Tests (spec §9 style)

- **Hand-made feed** `tests/fixtures/gtfs/journeys/` with known answers: a direct line; a two-bus trip with a change at the same stop; one with a 300 m walk between stops; one needing a 500 m walk (not offered); a three-bus trip; a connection with a 2-minute slack (not offered) and one with 4 (offered, tight by default); a direct trip 10 min slower than a trip with a change (kept); a past-midnight trip; Saturday no service with the next departure; Eilat-like no route.
- Pure tests for the search (rounds, footpaths, `arrive_by`), the rules (same rides, buffer before minutes, keep direct, slower-than-walking ranking) and the tight rule (history vs default, p90 boundary).
- Route colour (pure tests, every row of the table): green; orange for `tight`, `unknown`, no figures, < 70%, old first-bus GPS; red for `likely_miss`, live delay eating the slack, a first bus missing; a not-started later bus alone stays green; `trust_reason` names the deciding fact.
- Journey checks with recorded Stride fixtures: live first leg + a later leg not started; a live delay that makes the slack negative; a passed first bus.
- Assistant (fake LLM): `walk_suggested` → walking only; "לא רוצה ללכת" → cards; the screenshot's three messages never repeat one sentence; explain about a tight connection uses only tool numbers.
- Web: cards with 1, 2 and 3 legs; tight warning and fallback; slower-than-walking line; journey check polled, aborted on unmount.
- **Real-feed check** (by hand, recorded here): Barkat → Shoham (the screenshot), Holon → Azrieli, Azrieli → Tel Aviv University (direct still first), Be'er Sheva → Haifa, Saturday 10:00. Time each plan.

## Later (not in this work)

- A percentage instead of three levels ("סיכוי להגיע בזמן: 85%"): needs the full delay distribution per line and stop; reliability stores on-time %, median and p90 only.

## Left to the builder

Array layout, how patterns are keyed, the exact range-RAPTOR bookkeeping, the option `id` format, Hebrew wording beyond the strings above, how the fixture is numbered.

## Measured (real feed, local Postgres, 2026-12-09)

### Timetable in memory (plan Task 1)

- Built differently from §2's first idea (my call while building): trip times don't depend on the date, so **every trip is read once** (one query, streamed, 42 s, 6,883 patterns, 109 MB of arrays) and each service date is **cut from it** with a numpy mask (0.1–0.5 s per date). Reading each date from Postgres separately took 15–34 s per date (the query rescans all 13.5 M stop times each time).
- 9 dates (yesterday to +7): 278 MB of arrays, plus 109 MB for all trips: **387 MB** (budget 600). Peak process memory while building: ~760 MB.
- Network: 30,512 stops, 303,577 walks ≤ 400 m between stops, 1–2 s.
- The read needs a longer statement timeout than the usual 2 s: `journey_build_timeout_s` 300 (new setting).
- Changed after the search's speed gate (Task 2): the search reads the all-trips table directly, with a per-date mask of the trips that run, so **no per-date copies** are kept: the timetable is **109 MB** of arrays in total plus ~0.35 MB of mask per date.

### Search speed (plan Task 2)

- Plain Python + numpy: **p50 7.4 s, p95 12.5 s**: 12 runs per window, ~14,000 patterns ridden per run, 2.4 M small numpy calls. Gate (< 1 s) failed; the user chose to compile the inner loop with **numba** (0.68.1, Python 3.14).
- Compiled: **p50 0.17 s, p95 0.29 s, max 0.92 s** (weekday 08:00, 60 min window, 3 buses, both time types): Azrieli → Tel Aviv University (lines 40, 222, 274, 171, 271), Holon → Azrieli (176, 71, 89 → 160), Barkat → Shoham (385 → walk 2 min → 85, 08:21 → 08:44), Be'er Sheva → Haifa (470 → 960 → 115, 08:14 → 11:42). Same answers as the Python version.
- After the final review's fix (one walk between rides, a bus to the destination never lost to a walk): **p50 0.06 s, p95 0.10 s**, same answers.
- Compiling: **5 s** the first time after a code change (at transit start, in the background), then loaded from numba's disk cache in **0.36 s**.

### By hand on the real feed (plan Task 8, Wed 2026-12-09 ~12:30, transit on the local DB, live Stride)

- Start: the timetable was ready **~70 s** after transit started (read 42 s + network + compiled search from cache); `/v2/trip-plans` answers `UNAVAILABLE` until then.
- `POST /v2/trip-plans` (now, `depart_at`), whole request incl. live first bus: **0.1–0.8 s**.
  - Barkat → Shoham (the screenshot; walking 32 min): **173 → walk 116 m → 444**, 12:31 → 12:56; also 173 → 244 → 500 and 173 → 85. Before this work: "walking is faster", nothing else.
  - Holon → Azrieli: 176, 71 (direct), 99 → 274 (same-stop change, slack 4, tight by the default rule).
  - Azrieli → Tel Aviv University: 171, 271, 116, 40, 274, all direct, first bus `live`.
  - Be'er Sheva → Haifa: 870 → 248 → 115 (12:39 → 15:54) and two other three-bus trips.
  - Azrieli → Tel Aviv University, Saturday 10:00: `no_service`, next 89 → 24 at 17:31.
- Almost every route is **orange, `no_history`**: few line/stop pairs have reliability figures yet, and the plan never starts a computation. Opening a card (journey check with `open: true`) queues them.
- `POST /v1/journey-checks` (`open: true`) for 173 → 444: 0.74 s; both buses live (GPS 9 min, 2 min late), change slack 8 min, `unknown` (no figures yet), fallback 55 min, orange, catchable.
