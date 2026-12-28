# Punto: Build Workflow

How we build Punto from [spec.md](spec.md), one step at a time. Each step is **one branch → one PR**, small enough to review in one sitting, and ends with CI green. Never push to `main`.

## How the steps are cut

- **Data before AI before UI.** `transit` owns the data and the rules, `assistant` only calls transit's tools, `web` only renders. Building in that order means every step tests against something real that already exists.
- **Each step is a vertical slice that runs on its own:** code, tests (from spec §9), the OpenAPI contract in `contracts/openapi/`, and `/health` still passes.
- **Stride is mocked from day 1.** Every test uses saved Stride/Nominatim responses (`tests/fixtures/`). Live Stride is only touched by the running service and by hand; the nightly timetable comes from the Ministry of Transport file.
- **Versioned, contract-first APIs.** Every REST endpoint starts with `/v1/` (web: `/api/v1/`); `/health` and `/mcp` are not versioned. An endpoint's OpenAPI entry is written and committed before the handler, so `web` and `assistant` can be built against it in parallel.

## Overview

| # | Step | Service | Spec | Depends on |
|---|---|---|---|---|
| 0 | Foundations: layout, CLAUDE.md, skills + evals, CI | repo | §8 | none |
| 1 | transit skeleton: app, settings, errors, Postgres, health | transit | §4, §6 | 0 |
| 2 | Nightly timetable load (Ministry of Transport GTFS) | transit | §1, §6 | 1 |
| 3 | Stops and places search | transit | FR1, FR2 | 2 |
| 4 | Trip planner | transit | FR3 | 2 |
| 5 | Live buses: matching, ETA, colour | transit | FR4 | 4 |
| 6 | Reliability | transit | FR4 | 5 |
| 7 | Trip tracking | transit | FR6 | 5 |
| 8 | MCP server (5 tools) | transit | FR7 | 3–7 |
| 9 | assistant: graph, chat stream, UI events | assistant | FR1–FR3 | 8 |
| 10 | assistant: explain, number check, tracing, agent evals | assistant | FR5 | 9 |
| 11 | web shell: layout, map, `/api/v1/*` route handlers | web | §4 | 1 (contracts) |
| 12 | web chat flow: confirm on map, option cards, expanded card | web | FR1–FR5 | 9, 11 |
| 12b | Trips with changes and the route's colour (two PRs: transit, then assistant + web) | transit, assistant, web | §2, §4 | 12 |
| 13 | web tracking screen + Playwright end-to-end | web | FR6 | 7, 12b |
| 14 | Deploy to EC2 | infra | §7, §8 | 13 |
| 15 | Non-functional: speed, degrade-don't-fail | all | §10 | 14 |

Steps 3, 4 and 6 can be built in any order after 2. Step 11 can start as soon as step 1's contracts exist, alongside 3–10.

---

## Step 0: Foundations

**Goal:** the repo has a layout, rules and automation in place before any feature code.

- **Layout:** `services/transit/` and `services/assistant/` are separate uv projects, each with its own `pyproject.toml`, `uv.lock` and `.venv` (no root project; shared lint rules in `ruff.toml`). `services/web/` is a Next.js app (npm). Plus `contracts/openapi/`, `deploy/` (systemd units, step 14), and `.env.example`.
- **`CLAUDE.md` (root):** what Punto is (one paragraph plus a link to the spec), the layout, the commands per service (run, test, lint), the rules that are easy to break (only `transit/stride.py` talks to Stride; `web` is the only API the browser calls; every REST endpoint starts with `/v1/` (web `/api/v1/`), except `/health` and `/mcp`; `assistant` owns no data; errors are RFC 9457 with `VALIDATION`/`NOT_FOUND`/`UNAVAILABLE`; no invented numbers in chat; thresholds are settings, not constants; secrets never in git), and how work flows (branch per step, this file is the order).
- **Claude Code skills** in `.claude/skills/`, each with an `evals/` folder of test prompts and the expected behaviour:
  - `add-transit-endpoint`: `/v1/` route prefix (new `/v2/` only for a breaking change; evals fail on an unversioned route), contract first in `contracts/openapi/`, handler, problem+json errors, `TestClient` happy path + error tests, Stride mocked.
  - `add-mcp-tool`: tool signature, wraps an existing transit function (no new logic in the tool), a test per tool.
  - `stride-api` (done): how to query Stride without timeouts (verified limits, ids, UTC times, the per-use-case query recipes, retry rules, data quality) and how to record trimmed fixtures under `tests/fixtures/stride/`.
  - `agent-node`: add or change a LangGraph node, tested with the fake LLM.
- **GitHub Actions:**
  - `.github/workflows/pr.yml` on every PR: Python `ruff` → `pytest` with a coverage gate; web `lint` → type check → `build`; dependency audit (`pip-audit` / `npm audit`); OpenAPI files in `contracts/openapi/` regenerated and diffed (fails if stale); Playwright. Each job runs only once its service folder exists, so the pipeline is green from step 0.
  - `.github/workflows/deploy.yml` on merge to `main`: SSH to EC2 → `git pull` → `uv sync --locked` → `npm ci && npm run build` → restart the systemd units → curl `/health` on every service (any failure fails the job). Inactive until step 14 (manual trigger only).
  - Secrets named up front: `EC2_HOST`, `EC2_USER`, `EC2_SSH_KEY`, `EC2_KNOWN_HOSTS` (pins the server's SSH key).
  - **What the pipelines expect from later steps** (each job switches on when its file appears):
    - Each Python service has a dev group holding `ruff`, `pytest`, `pytest-cov`, and commits its own `uv.lock`.
    - Each Python service has `services/<name>/pyproject.toml`, package `<name>`, and `python -m <name>.openapi <path>` that writes its contract (step 1).
    - `python -m transit.migrate` applies DB migrations (step 1).
    - `services/web/package.json` has `lint`, `typecheck`, `build` scripts; `package-lock.json` committed (step 11); `playwright.config.ts` (step 13).
    - Every service serves `GET /health`; ports transit 8001, assistant 8002, web 3000; systemd units `punto-transit`, `punto-assistant`, `punto-web` (step 14).
  - **GitHub settings (by hand):** protect `main`: require a PR and the `PR` checks to pass; create a `production` environment for the deploy job.

**Done when:** a PR runs `pr.yml` green; each skill's evals pass when run by hand.

## Step 1: transit skeleton

**Goal:** an empty transit service that runs, connects to Postgres and fails correctly.

- FastAPI app, settings from env (all thresholds from spec §3 as settings), `/health` (checks the DB).
- RFC 9457 `application/problem+json` error handler with stable `code`s.
- Postgres installed locally (no Docker); plain SQL migrations (`transit/migrations/NNN_*.sql`, applied by `python -m transit.migrate`) for the §6 tables: `stops`, `routes`, `trips`, `stop_times` (index `(stop_id, scheduled_time)`), `stop_stats`.
- OpenAPI export script writing `contracts/openapi/transit.json` (used by CI).

**Done when:** `/health` is 200 with the DB up and `UNAVAILABLE` with it down; tests for the error format.

## Step 2: Nightly timetable load (Ministry of Transport GTFS)

**Goal:** the bus timetable for the next 30 days is in Postgres, replaced atomically every night. Design: [2026-12-07-timetable-load-design.md](superpowers/specs/2026-12-07-timetable-load-design.md).

- `gtfs_feed.py` downloads the Ministry file only when it changed and reads it streaming; `timetable.py` loads buses only into schema `gtfs_new` and swaps it in; `python -m transit.load_timetable` runs it (nightly at 05:30 from step 14).
- Changed from the original plan (2026-12-07): the timetable comes from the Ministry file, not Stride (Stride has only today and needs ~300 requests a night). Stride code moves to step 5.

**Done when:** loader tests pass on the hand-made fixture; the real file loads (measured: 3 min, 1.8 GB, 13.1 M stop times).

## Step 3: Stops and places search

**Goal:** turn rider text and map views into stops and places. Design: [2026-12-07-stop-search-design.md](superpowers/specs/2026-12-07-stop-search-design.md).

- `GET /v1/stops?q=` (Hebrew or English, typo-tolerant with `pg_trgm`, or a sign code; optional `near`), `GET /v1/stops?bbox=` (map view), `GET /v1/places?q=` (stops + Nominatim named places and addresses; Nominatim down → stops only). One result per stop code, with both names and cities.
- Ambiguous text returns several matches with their cities (the *"Azrieli Tel Aviv or Jerusalem?"* case).

**Done when:** `TestClient` tests per endpoint, happy path + `VALIDATION`; a search with no match returns an empty list (not `NOT_FOUND`).

## Step 4: Trip planner

**Goal:** `POST /v1/trip-plans` returns up to 5 direct options.

- Stops within 500 m of origin and destination → departures in a time window (*arrive by* searches backwards) → trips reaching a destination stop → sort `fastest` (default) / `least_walking` → top 5.
- Walking = straight line × 1.3 at 5 km/h.

**Done when:** the tiny hand-made schedule tests from §9 pass: direct, arrive by, no route, no service (night, Shabbat), each `sort`, bad `sort` → `VALIDATION`.

## Step 5: Live buses: matching, ETA, colour

- First Stride code: the base client in `stride.py` (HTTP, timeouts, retries, failures → `UNAVAILABLE`), following the `stride-api` skill.

**Goal:** `GET /v1/stops/{id}/arrivals?line=` gives minutes to the next bus, coloured.

- Match live rides to scheduled trips by `line_ref` + scheduled start time.
- ETA = scheduled arrival + current delay (time of the last GPS point − scheduled time at that point). Bus already passed → next bus.
- Colour rules from §3 (green / orange / red); needs on-time % from step 6 when it exists, otherwise "no data".

**Done when:** table-driven colour test (GPS age 10 / 20 / 30 min / none × on time 80% / 50% / no data); live matching test on a saved ride.

## Step 6: Reliability

**Goal:** `GET /v1/reliability?line=&stop=` for one line at one stop.

- Last 30 days from Stride (`gtfs_ride_stops` vs `siri_ride_stops`), per hour + day type (Sun–Thu / Fri / Sat): % within 5 min, median and p90 delay. Points > 200 m from the stop ignored; < 20 buses → *"not enough data"*.
- Results stored in `stop_stats` for 1 day, then recomputed. (Replaced in step 14d: the history is in our own database.)

**Done when:** saved sample gives the known answer (6 of 10 → 60%); < 20 → not enough data; > 200 m ignored; cached result reused; > 1 day recomputed.

## Step 7: Trip tracking

**Goal:** `GET /v1/trips/{id}/tracking` returns the stops along the way and the bus (live or estimated from the schedule).

**Done when:** tests for a live bus, a schedule-only bus (marked estimated), and an unknown trip → `NOT_FOUND`.

## Step 8: MCP server

**Goal:** the five tools at `/mcp`, for the assistant and outside AI clients.

- `find_place`, `plan_trip`, `stop_reliability`, `next_buses`, `bus_position`, each a thin wrapper over steps 3–7 (built with the `add-mcp-tool` skill).

**Done when:** a test per tool, happy path + errors.

## Step 9: assistant: graph, chat stream, UI events

**Goal:** the chat finds the places, asks for confirmation on the map, and returns options.

- LangGraph: `understand` → `ask` (if destination/time missing or unclear) → `find_place` → `confirm on map` (waits for the button action) → `plan_trip` → `show options` → refine loop (*"less walking"*, *"later"* → `plan_trip` with a new sort/time).
- `POST /v1/chat` as server-sent events: text plus UI events `confirm_places` and `options`. Buttons send fixed actions, not free text.
- Conversation state in memory, 1 h. Off-topic → *"I can help with bus trips"*.

**Done when:** fake-LLM tests: missing time → asks; `confirm_places` comes before `plan_trip`; *"less walking"* → re-plans with `least_walking`; off-topic reply.

## Step 10: assistant: explain, number check, tracing, agent evals

**Goal:** *"why orange?"* is answered from tool results only, and every run is traceable.

- `explain` path: `next_buses` + `stop_reliability` → `explain` → `check numbers` (any number not in a tool result → retry once → template sentence).
- Langfuse tracing on every run and LLM call (prompt, answer, tools, latency, cost).
- **Agent evals** (`services/assistant/evals/`): a set of scripted conversations run against the real LLM: asks when time is missing, never invents numbers, stays on topic, correct tool order. Run by hand and before releases, not on every PR (costs money).

**Done when:** fake-LLM test that an invented number is replaced; evals pass.

## Step 11: web shell

**Goal:** the page layout and the only API the browser calls.

- Next.js + shadcn/ui, Hebrew and right to left; the opening chat screen ([web design](superpowers/specs/2026-12-08-web-design.md)).
- `/api/v1/chat`, `/api/v1/stops`, `/api/v1/reliability`, `/api/v1/arrivals`, `/api/v1/tracking/{id}`, `/api/v1/shapes/{id}` route handlers forwarding to the services.

**Done when:** route handler tests with the services mocked; lint, type check and build green.

## Step 12: web chat flow

**Goal:** the full Ask → Confirm → Choose flow from spec §2.

- Chat with streaming; `confirm_places` → a map card inside the chat (react-leaflet, OpenStreetMap) with **Confirm** / **Change**, draggable pins; several matches → rider taps one.
- `options` → up to 5 cards, top one open, sort switch; every card loads its arrivals directly and the open one its reliability (skeleton while loading), minutes with a green / orange / red mark that is a shape as well as a colour. The next typed question carries the open card as `selected`. *התחלה* comes with the trip screen in step 13.
- GPS origin when allowed; otherwise the assistant asks.

**Done when:** component/route tests; manual run through the flow.

## Step 12b: trips with changes

**Goal:** options with up to 3 buses and walks between stops, and a colour that says how much to trust the whole route. Design: [2026-12-09-transfers-design.md](superpowers/specs/2026-12-09-transfers-design.md).

- PR 1 `feat/transfers` (transit): the timetable in memory, the search (RAPTOR), the rules, `POST /v2/trip-plans`, `POST /v1/journey-checks`, MCP `plan_journey` and `check_journey`. v1 untouched.
- PR 2 `feat/transfers-chat` (assistant + web): walking beside the buses, never a stuck "walk" answer; cards with legs, the route colour and its reason, journey checks every 30 s; v1 planner removed.

**Done when:** the design's tests pass; the real-feed check (Barkat → Shoham, Holon → Azrieli, Azrieli → Tel Aviv University, Be'er Sheva → Haifa, Saturday) is recorded in the design. PR 2's design: [2026-12-09-transfers-chat-design.md](superpowers/specs/2026-12-09-transfers-chat-design.md); done when it merges.

## Step 13: web tracking + Playwright

**Goal:** *Start* opens the trip screen: a map and a stop list with the bus on the line (dashed when estimated), refreshed every 30 s.

**Done when:** Playwright: chat → map confirm → option cards, top one expanded → *Start* → map (services mocked). Added to `pr.yml`. Design: [2026-12-09-trip-screen-design.md](superpowers/specs/2026-12-09-trip-screen-design.md); done when it merges.

## Step 14: Deploy to EC2

**Goal:** merge to `main` deploys.

Two PRs: **PR 1, the deploy** (`feat/deploy`: [design](superpowers/specs/2026-12-12-deploy-design.md), `deploy/`), and **PR 2, the self-hosted tiles with MapLibre** (the "Our own map tiles" item below).

- EC2 + Elastic IP; systemd units for `web`, `assistant`, `transit`; PostgreSQL installed with apt; only `web`'s port open.
- The `punto` database must use a UTF-8 locale (`C.UTF-8` or `*.UTF-8`, needed for Hebrew search) and be owned by the app role (it creates the `pg_trgm` extension). Set `NOMINATIM_USER_AGENT` with a contact address.
- `.env` on the EC2 from `.env.example`; secrets in GitHub Secrets.
- Turn on `deploy.yml` for pushes to `main`.
- Langfuse on the same `t3.xlarge`: Docker, its repository cloned, ports moved to 3001 / 5433 ([langfuse.md](langfuse.md)); keys in the assistant's `.env`; the model price added in Langfuse.
- **Our own map tiles** instead of `tile.openstreetmap.org` (its usage policy allows only light use), PR 2 (`feat/map-tiles`, [design](superpowers/specs/2026-12-12-map-tiles-design.md)):
  - Israel cut from the Protomaps daily build with `pmtiles extract` (a bounding box) into one `.pmtiles` file (188 MB), served from the EC2 by web (since step 14c tile by tile, through CloudFront).
  - Refreshed monthly by a systemd timer on the server (`punto-map.timer`, `deploy/map-refresh.sh`), not GitHub Actions: the server is often off.
  - Drawn with **MapLibre GL JS** (decided 2026-12-11; `protomaps-leaflet` is in maintenance mode). Both maps move off react-leaflet: the confirm map (pins to drag, bus stops to tap, framed once) and the trip map (bus lines, walks as grey dots, stops, the bus, the destination), with their tests. Protomaps' basemap style with Hebrew labels; MapLibre's right-to-left text plugin so Hebrew reads correctly; check it in a browser before switching.
  - Credit: "© OpenStreetMap" linked to openstreetmap.org/copyright, small, in a corner. It may fade after 5 s or on the first pan or zoom, leaving an (i) button that shows it again (OSMF attribution guidelines). No "Leaflet" prefix.
  - Spec §4: replace "OpenStreetMap tiles" with the self-hosted tiles.

**Done when:** a merge deploys and every `/health` passes; a broken service fails the job; the maps load no tiles from `tile.openstreetmap.org`.

## Step 14b: Redesign

**Goal:** a new look on the phone, and a real PC layout: a sidebar with the chat beside a map. Design: [2026-12-13-redesign-design.md](superpowers/specs/2026-12-13-redesign-design.md). `web` only.

- PR 1 (`feat/redesign`): the look, and the sidebar with a plain map beside the chat.
- PR 2 (`feat/ui-polish`): a more professional look, and that map shows the open route, then the trip. Still to do: confirming the places on it.

**Done when:** the design's tests pass, on a phone-sized and a PC-sized Playwright run.

## Step 14c: HTTPS and a faster map (CloudFront)

**Goal:** the live site can use the rider's location, and the map opens fast and moves smoothly. One PR (`feat/cloudfront`).

- CloudFront in `deploy/aws.yml`, for the site and for Langfuse; ports 80 and 3001 open to CloudFront only. Pages, the chat and live data are never cached.
- Map tiles one by one from `/api/v1/map-tiles/{z}/{x}/{y}`, instead of byte ranges of one big file: no index to read first, and the monthly refresh can't mix two maps in a cache.
- The bus glides along its line from refresh to refresh instead of jumping. It jumps after a gap of more than 3 km, and for riders who asked for less motion.
- The machine's Ubuntu image is pinned: a newer one would make a stack update replace the machine and its database.

**Done when:** on `SiteUrl` the browser asks for a location, a second load takes the map from CloudFront (`x-cache: Hit from cloudfront`), and the chat still streams.

## Step 14d: Ride history

**Goal:** a card shows the line's percentage in milliseconds, for every line. Design: [2026-12-22-ride-history-design.md](superpowers/specs/2026-12-22-ride-history-design.md).

- PR 1 (`feat/ride-history`): every night GitHub Actions downloads the day's raw bus positions from Stride, works out when each bus was at each stop, and saves it to S3.
- Then the last 30 days are filled (deploy/README.md).
- PR 2 (`feat/ride-history-cards`): the server imports the days at every startup and every 30 minutes, the cards read them, and the grey placeholder goes.
- Later: a migration that drops `stop_stats` and `stop_stats_runs`, which nothing reads since PR 2.

**Done when:** PR 1: one night's file lands in S3 by itself. PR 2: the design's tests pass, and cards on the live site show their percentage at once.

## Step 14e: Closer stops

**Goal:** a route starts, changes and ends at the stops with the least walking, on the same buses. Design: [2026-12-26-closer-stops-design.md](superpowers/specs/2026-12-26-closer-stops-design.md). One PR (`feat/closer-stops`, transit only).

**Done when:** the design's tests pass, and no option in its 36 measured trips has a closer stop that the rules allow.

## Step 14f: Typical delay

**Goal:** arrival times expect the time a line usually loses on the way, at each hour. Design: [2026-12-27-typical-delay-design.md](superpowers/specs/2026-12-27-typical-delay-design.md). One PR (`feat/typical-delay`, transit only).

- `python -m transit.replay_eta` measures it on past rides. Run it again with 30 days of history.
- The colour rules that build on it are Step 14g.

**Done when:** the design's tests pass, and the replay meets its targets.

## Step 14g: Colour rules

**Goal:** green means the time we show is usually right. Design: [2026-12-27-green-means-our-time-is-right-design.md](superpowers/specs/2026-12-27-green-means-our-time-is-right-design.md). One PR (`feat/colour-rules`: transit, and the new reasons in web and assistant).

- `python -m transit.replay_eta` also shows how many buses are green and how often their time was right. Run it again with 30 days of history.

**Done when:** the design's tests pass, and the replay meets its targets.

## Step 14h: Roomier changes

**Goal:** a route whose change will probably be missed is offered with a later bus of the same line instead. Design: [2026-12-28-roomier-changes-design.md](superpowers/specs/2026-12-28-roomier-changes-design.md). One PR (transit only).

- After the merge, check on the live site, with real history, how many routes with changes are still red.

**Done when:** the design's tests pass, and planning stays as fast as before (p95).

## Step 15: Non-functional (spec §10)

- Chat reply starts < 3 s; reliability < 100 ms.
- Degrade, don't fail: Stride down → minutes from the timetable (dashed mark), route at most orange; reliability down → *"not available"*; LLM down → a plain search form replaces the chat.
