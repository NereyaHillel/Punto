# Punto: Spec

> Other apps tell you when the bus is scheduled. **Punto tells you if it will actually come, and how much to trust the minutes.**

## 1. Business

- **Product:** public transit apps (trip planning, live bus position, arrival times), used by tens of millions of riders.
- **Users:** daily bus riders in Israel.
- **Pain:** buses run late or never show up. Apps show minutes with the same confidence whether they come from live GPS or only from the timetable, and never say how reliable a line usually is.
- **Data:** the bus schedule (GTFS) from the **Ministry of Transport**'s public timetable file, downloaded nightly; live bus GPS and ride history from the free **Open Bus Stride API**.

## 2. The solution

| | |
|---|---|
| **Ask** | The app opens on the chat alone (Hebrew interface; the assistant answers in the rider's language). The rider writes freely: *"Azrieli, I need to be there by 9"*; no time means now. The origin defaults to GPS where the browser allows it (HTTPS or `localhost`); otherwise the assistant asks for it. If something is unclear it asks one question (*"Azrieli Tel Aviv or Jerusalem?"*) |
| **Confirm** | A map inside the chat shows the origin and destination pins with **Confirm** / **Change** buttons |
| **Choose** | Up to 5 options appear as cards in the chat; an option may change buses (up to 3 buses, walks between stops up to 400 m apart and at most 600 m on foot, [transfers design](superpowers/specs/2026-12-09-transfers-design.md)), and walking is offered beside the buses, never instead of them unless the walk is short. The top card is expanded; tapping another expands it. An expanded card shows **how reliable the line is at the rider's stop** (*"on time 62%, usually 3 min late"*, per hour) and the **minutes to the next bus** in **green / orange / red**. The rider can keep refining (*"less walking"*, *"something later"*) or ask *"why orange?"* |
| **Follow** | *Start* → the trip screen, switching between a **map** and a **stop list** where the bus is a dot on the line through the stops (live, or dashed when estimated), refreshed every 30 s. A trip with changes is one continuous line (each bus's stops, the walks between them along real streets, and the walk to the destination); a missed bus or broken change offers "plan again from here". *"To Azrieli, but a coffee at Landwer first"* is two trips: on arriving at Landwer the screen offers to continue to Azrieli. Screens: [web design](superpowers/specs/2026-12-08-web-design.md), [trip screen](superpowers/specs/2026-12-09-trip-screen-design.md) |
| **Walking** | Every walk (to the first stop, between buses, from the last stop, the whole way) is measured and drawn along real footpaths: our own OSRM engine with OpenStreetMap's Israel data and its walking profile, at 5 km/h ([walking-routes design](superpowers/specs/2026-12-12-walking-routes-design.md)). When the engine is down, slow or has no path, a walk is the straight line × 1.3 |
| **Not included** | Trains, accounts, notifications, payments, native app, chat about anything other than bus trips |

## 3. User flow

```mermaid
sequenceDiagram
  actor U as Rider
  participant W as web (Next.js)
  participant A as assistant
  participant T as transit
  U->>W: "Azrieli, by 9"
  W->>A: POST /v1/chat (message + GPS)
  A->>T: MCP find_place
  Note over A: the model picks each place from the results, or asks
  A-->>W: event confirm_places (pins on the map, bus stops to tap)
  U->>W: taps Confirm
  W->>A: POST /v1/chat (action: confirm)
  A->>T: MCP plan_journey
  A-->>W: event options (5 cards) + a short summary
  par expanded card (no AI needed)
    W->>T: GET /v1/reliability?line=&stop= (each bus of the open card)
  and
    W->>T: POST /v1/journey-checks (every card, every 30 s)
  end
  U->>W: "why orange?"
  W->>A: POST /v1/chat
  A->>T: MCP check_journey, stop_reliability
  A-->>W: a short reply, its numbers in sentences written by code
  U->>W: taps Start (התחלה)
  W->>A: POST /v1/chat (action: start_trip)
  A->>T: MCP check_journey (still catchable?)
  A-->>W: event trip_started → the trip screen opens
  W->>T: GET /v1/trips/{id}/shape?from=&to= (once per bus)
  loop every 30 s
    W->>T: POST /v1/journey-trackings (the whole trip)
  end
```

**Colour = how much the rider can trust the whole route** (every option, with or without changes; thresholds are settings; details in the [transfers design](superpowers/specs/2026-12-09-transfers-design.md)):

| Colour | Rule |
|---|---|
| 🟢 Green: you can count on it | Our time for the first bus is usually right: its GPS age + the minutes until it comes is **≤ 20**, and its line is **steady** at the boarding stop (**≥ 70%** of its buses come within 5 min of its usual delay there, however late that is). Every later line is on time **≥ 70%** at its boarding stop, and every change has more slack than the incoming line's bad-day (p90) delay |
| 🟠 Orange: should work, something is uncertain | Not green and not red: a change's slack is between the line's median and p90 delay, or there is no history yet, or the first bus is still far away, was last seen too long ago, isn't seen yet, or is of a line whose times vary, or a later line is on time **< 70%** |
| 🔴 Red: don't count on it | More likely to fail than not: a change has less slack than the incoming line's median delay (or a live delay already ate it), or the first bus should already be driving and isn't seen |

When a change would be red, the planner first looks for a later bus of the same lines (*arrive by*: an earlier one before the change) that leaves enough time, and offers it instead if the trip gets at most 20 minutes longer ([roomier-changes design](superpowers/specs/2026-12-28-roomier-changes-design.md)).

"We don't know" is orange, never red. Each card says in one line which fact decided its colour. The rule for the first bus comes from replaying past rides: such a bus came within 5 minutes of our time at least 8 times in 10 ([colour rules design](superpowers/specs/2026-12-27-green-means-our-time-is-right-design.md)). On the trip screen the colour is about what is still ahead: once a bus was seen by GPS past the rider's stop, only the changes and buses after it count, and after a change the next bus is judged like a first one. In a stop's list of buses the same rule makes a bus green; red there means no GPS, or GPS older than 25 min.

Separately, each bus shows **how its minutes are known**, as a shape: filled circle = live GPS (≤ 15 min), half circle = old GPS (15–25 min), dashed circle = timetable only (no GPS, or older; the bus is drawn dashed on the map). The circle isn't the colour: a green route can have a half circle.

Stride's live positions arrive about 12 minutes late, so the thresholds are wide; with the Ministry of Transport's real-time (SIRI) feed they go back to 2 / 5 minutes.

**ETA** = scheduled arrival at the rider's stop + the bus's current delay (time of its last GPS point − the scheduled time at that point on the route) + 75% of the time its line usually loses between that point and the stop, at that hour and day type ([typical-delay design](superpowers/specs/2026-12-27-typical-delay-design.md)). Without enough history it is the current delay alone. Less than 100%, because a bus that comes before its ETA may be missed.

**Reliability (the edge):** for **every line at every stop**, ready before a card is opened. Over the last 30 days, per **hour + day type** (Sun-Thu / Fri / Sat): % of buses within **5 min** of schedule at that stop, median and 90th-percentile delay. When each bus was at each stop is worked out from Stride's raw positions and the timetable, once a night, and kept in our own database ([ride-history design](superpowers/specs/2026-12-22-ride-history-design.md)); a bus that never came within 200 m of the stop isn't counted. No card ever waits for Stride. Under 20 buses → *"not enough data"*. History that ended more than 7 days ago is still shown, but no longer turns a bus green.

## 4. Service architecture

```mermaid
flowchart LR
  B[Browser] --> W[web: Next.js + shadcn/ui]
  W -- map files --> MF[(Punto's own map: Protomaps tiles for Israel)]
  W -- chat, streamed --> A[assistant: LangGraph]
  W -- map stops, cards, tracking --> T[transit]
  A -- MCP tools --> T
  A --> LLM[(LLM API)]
  A -.-> LF[Langfuse]
  T --> SA[(Stride API)]
  T --> GEO[(Nominatim)]
  T --> OSRM[(OSRM: walking routes)]
  T --> PG[(Postgres)]
```

| Service | Responsibility | Interface | Owns |
|---|---|---|---|
| **web** (Next.js) | The Hebrew, right-to-left page: chat first, the confirm map and option cards inside it, a trip screen with map and stop list. The **only API the browser calls** (`/api/v1/*` route handlers forward to the services). shadcn/ui: Input + ScrollArea for the chat, Card + Accordion for options, Skeleton while loading, Toggle Group for sorting; maps drawn with MapLibre GL JS from Punto's own map (Protomaps' light style, Hebrew names; [map-tiles design](superpowers/specs/2026-12-12-map-tiles-design.md)), nothing loaded from other hosts | `/api/v1/chat`, `/api/v1/map-tiles/{z}/{x}/{y}` (the map's tiles), `/api/v1/map-files/{path}` (its fonts and icons), `/api/v1/stops`, `/api/v1/reliability`, `/api/v1/arrivals`, `/api/v1/tracking/{id}`, `/api/v1/shapes/{id}`, `/api/v1/walk-paths` | nothing |
| **assistant** | The chat agent: a model that understands the rider and picks a tool, in a loop, until it can reply; two gates only the rider can pass ([chat graph](chat-graph.md)). Streams text plus **UI events** (`confirm_places`, `options`, …) that `web` renders as the map card and the option cards | `POST /v1/chat` (server-sent events) | conversation state in memory (LangGraph's checkpointer, 4 h; deleted when the rider arrives with nowhere else to go, or starts afresh) |
| **transit** | All bus data: schedule, planning, reliability, live positions, ETA and colour. The **only service that talks to Stride**. Runs the **Stride MCP server** for the assistant and outside AI clients | REST (below) + `/mcp` | Postgres |

**transit REST:** `/v1/stops?q=` (name in Hebrew or English, or sign code; optional `near=lat,lon`), `/v1/stops?bbox=` (stops in a map view), `/v1/places?q=` (matching towns first, then stops, then named places and addresses), `POST /v2/trip-plans` (trips with changes; each end may carry a `stop_code`: that stop only, no walk; when no bus lets riders off there, or on at the origin, the stops around it), `POST /v1/journey-checks` (a shown route now), `POST /v1/journey-trackings` (the trip screen: the current bus, each bus cut to the rider's stops, `missed`), `/v1/reliability?line=&stop=`, `/v1/stops/{id}/arrivals`, `/v1/trips/{id}/tracking?service_date=` (stops with expected times, and the bus where it should be now: `live` from recent GPS, else `estimated`), `/v1/trips/{id}/shape` (the road line to draw; straight lines between stops where the road can't be matched), `/v1/walk-paths?from=&to=` (a walk of up to 3 km along real footpaths for the map; `source: straight` with the two points when OSRM can't answer).

**Chat (`POST /v1/chat` on `assistant`):** a typed `message` or a button `action` (`confirm_places` with the event's `confirmation` id and the final points, each with an optional `stop_code` when the rider tapped a bus stop, `set_sort`, `by_bus` ("by bus anyway" under a walking suggestion), `start_trip` (`option_id`: "התחלה", approved only after a live `check_journey`), `replan` (while riding), `continue_trip` (on to the next destination), `end` (`reason`: `arrived` | `fresh_start`, which ends the conversation; `arrived` at a stop on the way doesn't); a button needs an existing conversation, is taken only at the gate that expects it, and otherwise changes nothing), plus the browser's `location`. Answered as server-sent events: `conversation` (its id), `text`, `confirm_places`, `options` (transit's `plan_journey` answer plus `sort`, `time`, `time_type`, `walk_line`), `walk_suggestion` (a short walk is suggested once per trip, without cards), `open_route` (`option_id`: the rider named that card), `trip_started` (`option_id`: the trip screen opens), `next_destination` (`name`, or null: where the rider goes after this trip), `error` (also while transit is still loading its timetable after a start: the rider is told to try again in a minute; a map card confirmed in the failed turn can be confirmed again), `done`. A Hebrew message is answered in Hebrew, an English one in English; every sentence with a number is fixed text filled from tool results. The model (Claude on Amazon Bedrock) picks a place by its id in the search results, and never sees or writes coordinates. `/v1/places` and `find_place` take `lang` (`he` | `en`).

**Questions about a shown bus** (*"why orange?"*): the request's optional `selected` names the open card's option id. The model calls `check_route`; code asks transit (`check_journey`, `stop_reliability`, and `next_buses` when that bus has passed) and returns **ready sentences** with the numbers in them. The model places them in its reply by marker and may not write a number itself; code checks the reply (no number of its own, the rider's language, length): one retry, then the ready sentences alone. When the live check is unavailable the sentences give the plan's verdict, said as such. Each turn is traced in a self-hosted Langfuse when its keys are set ([langfuse.md](langfuse.md)).

**API versioning:** every REST endpoint starts with `/v1/` (web: `/api/v1/`). A breaking change gets a new `/v2/` path; the old one keeps working until its callers move. Not versioned: `/health` (fixed for deploy checks) and `/mcp` (MCP versions itself).

**MCP tools (Stride data, computed by code):**

| Tool | Returns |
|---|---|
| `find_place(text, near?)` | Matching towns, stops and addresses |
| `stop_reliability(line_ref, stop_code, at?)` | On-time % per hour, typical and bad-day delay |
| `next_buses(stop_code, line_ref)` | Minutes + colour + GPS age |
| `bus_position(trip_id, service_date)` | Where the bus is now, live or estimated, and its next 3 stops |
| `plan_journey(origin, destination, time?, time_type?, sort?, walk_radius_m?)` | Up to 5 options with 1-3 buses: legs, changes (slack, risk, fallback), the route's trust and its reason ([transfers design](superpowers/specs/2026-12-09-transfers-design.md)) |
| `check_journey(legs, open?)` | A shown route now: each bus's minutes and source, each change's slack and risk, trust |

Each tool answers what its REST endpoint answers, from the same code. Errors carry the same codes (`VALIDATION`, `NOT_FOUND`, `UNAVAILABLE`). `/mcp` is reachable **from the same machine only** until the deploy step decides how outside AI clients (FR7) get in, since only `web`'s port is open (§7).

**Stride in one place:** `transit/stride.py` is the only code that knows Stride's URLs and fields; it returns our own types and holds the timeout and retries. Live positions don't wait for Stride: a background job fetches every bus's position once a minute (`live_poll_seconds`) into memory. For the first minute after a start, and when the job has failed for 5 minutes, a line is asked for when it is needed. Changing provider later = replacing this one file.

**Why this split:** `transit` is the data and the rules; `assistant` is the AI and owns no data. Expanding a card, the map and tracking call `transit` directly, so they stay fast and work even when the LLM is down.

**Errors:** every service returns errors as RFC 9457 `application/problem+json` with a stable `code`: `VALIDATION`, `NOT_FOUND`, `UNAVAILABLE`.

**Agent (LangGraph, [chat graph](chat-graph.md)):** four nodes. `agent` (the model) and `tools` (code) loop until the model replies or a tool shows a card, at most 5 tool calls per message. Tools: `find_places`, `plan_trip`, `check_route`, `open_route`, `remember_next`. Two approval gates pause the run (`interrupt()`) and need the rider's tap for exactly what is shown: the places on the map (`approve_places`), and "התחלה" on a route (`approve_route`), which is checked live first; a bus already gone gives fresh options instead. No tool confirms places or starts a trip. At a gate the rider may type instead: the agent answers and the card stays open, or a new card replaces it. Buttons are handled by code without the model. After "התחלה" gate 2 stays open for "missed the bus" and for the next destination. A change to an approved trip, or the rider's own position while riding, needs no new approval of the places. The model never writes a number: it places ready sentences. Off-topic messages get *"I can help with bus trips"*. Every agent run and LLM call is traced in **Langfuse** (prompt, answer, tools called, latency, cost).

**Planner (in transit):** trips with up to 3 buses and walks between stops, and how much to trust each route: [transfers design](superpowers/specs/2026-12-09-transfers-design.md), `POST /v2/trip-plans`. *(The one-bus v1 described below was removed in step 12b; its live-delay rules still apply to each option's first bus.)* stops within 500 m of origin and destination → departures in a time window (*arrive by* searches backwards) → trips that reach a destination stop → sort (`fastest` default, `least_walking`) → top 5. Walking = the real walk along footpaths at 5 km/h (`transit/.../walking.py`, the only code that knows OSRM): one OSRM table call per plan for the walks to the first stops and from the last stops (a stop whose real walk is over 1.5 × the walking radius is dropped, unless the rider chose it), one route call for walking the whole way, and the walks between stops computed ahead by `python -m transit.load_footpaths` into `walking.footpaths`, stamped with the feed they belong to (the planner uses them only for that feed). Where OSRM doesn't answer: straight line × 1.3. One option per line; `POST /v1/trip-plans` takes origin, destination, `time` (*leave at* or *arrive by*, within the next 7 days), `sort` and an optional `walk_radius_m` (100–1500, *"more walking"*), and always returns `walk_direct`; no options come with an `empty_reason` (`no_stops_near_origin` / `_destination`, `walk_faster`, `no_service` + `next_departure`, `no_route`). **Live delays:** when a trip is about now, transit asks Stride about the chosen lines and a few whose time looks missed (at most 3 s in total) and chooses again: a bus that has left the boarding stop (by GPS, or by its delay) is replaced, the others show expected times, and a late bus still on its way is offered. Each option has `delay_min` and `gps_age_min` (both null = timetable only) and each stop a `scheduled_time`. Live buses are matched to scheduled trips by **line_ref + scheduled start time** (live and schedule trip IDs don't match).

## 5. Functional requirements

| ID | Requirement | Service |
|---|---|---|
| FR1 | Chat takes destination and time in free text; origin defaults to GPS; asks when unclear | assistant |
| FR2 | Map confirmation of origin and destination (Confirm / Change, drag a pin) | web, assistant |
| FR3 | Up to 5 options as cards; refine by chat (*less walking*, *later*) | assistant, transit |
| FR4 | Expanded card: reliability at the boarding stop (now and per hour), coloured minutes to the next bus | transit |
| FR5 | *Why this colour?* answered in the chat from tool results only | assistant |
| FR6 | *Start*: stops along the way and the bus on the map, refreshed every 30 s (the bus glides along its line to each new place, so it is drawn up to 30 s behind; the minutes are not) | transit |
| FR7 | MCP tools for outside AI clients | transit |

| Edge case | Behaviour |
|---|---|
| GPS denied, or the app is on plain HTTP | The assistant asks *"Where are you starting from?"* |
| Several places match | The agent picks the likeliest; when two are about equally likely it asks one short question. The map shows the bus stops around the pins: a tapped stop is where the trip boards or gets off |
| No route / no service (night, Shabbat) | The assistant suggests a later time or more walking, or says *"No service"* + next departure |
| No ride history yet (a new machine, under 7 days of it) | The card says there are no figures yet; it never shows a loading animation |
| Bus already passed the stop | Show the next bus |
| Off-topic or abusive message | A short reply that it only helps with bus trips |

## 6. Data model

All tables belong to `transit`. `assistant` keeps conversation state in memory only: the chat graph's checkpointed state, one thread per conversation, deleted after 4 h idle, when the rider arrives with no next destination, or on a fresh start.

| Data | Tables (key fields) |
|---|---|
| Schedule (loaded nightly at 05:30 from the Ministry of Transport GTFS file; buses only; replaced atomically) | schema `gtfs`: `routes` (line_ref, agency_id, short_name, long_name), `stops` (id, code, name, name_en, city_he, city_en, lat, lon; `code` is the public stop id, shared by a station's platforms; trigram indexes on both names), `calendar` (service_id, weekdays, start/end date), `trips` (id, line_ref, service_id, headsign, direction_id, shape_id), `shapes` (id, lats, lons: the road each trip follows), `stop_times` (trip_id, seq, stop_id, arrival_s, departure_s, pickup/drop-off type; times are seconds since the service day's midnight and may exceed 24 h; index `(stop_id, departure_s)`), `feed` (last load) |
| Reliability | `ride_history` (line_ref, stop_code, day, start_min[], observed_s[], planned_s[]): one row per line, stop and day, a bus per place in the lists; partitioned by day, the newest 30 days, about 2.7 GB. `gtfs.line_first_stops`: each line's first two stops, filled by every timetable load. `history_days` (day, revision, n_rows, imported_at): the days that are in. The percentages are worked out when asked for and kept in memory until a new day comes in |

## 7. Cloud architecture (AWS)

```mermaid
flowchart LR
  B[Browser] -- "HTTP :80" --> W
  GH[GitHub Actions] -- SSH deploy --> EC2
  subgraph EC2 [EC2 + Elastic IP, from deploy/aws.yml]
    W[web: Next.js] --> S[assistant, transit] --> PG[(Postgres)]
    T[timer 05:30: timetable load] --> PG
    S --> O[OSRM, Docker: walking routes]
    S --> LF[Langfuse, Docker]
  end
  S -- instance role --> BR[Bedrock]
```

| AWS | Used for |
|---|---|
| EC2 (`t3.xlarge`, 50 GiB) + Elastic IP, created by the CloudFormation template `deploy/aws.yml` ([deploy/README.md](../deploy/README.md)) | `web` on port 80 (Node), `assistant` and `transit` (uv), one systemd unit each, plus a timer that loads the timetable at 05:30 Israel time and one that refreshes the map (Israel from Protomaps' daily build, about 190 MB, in `/var/lib/punto/map`) on the 1st of each month, and one that rebuilds the walking routes on the 2nd (OSRM in Docker as `punto-osrm`, on 127.0.0.1:5000, from Geofabrik's Israel extract, in `/var/lib/punto/walking`; then `punto-footpaths` writes the real walks between stops), and one that imports the ride history's new days from S3 at every boot and every 30 minutes (`punto-history`); PostgreSQL installed on the instance (apt); self-hosted Langfuse with Docker Compose from its repository (a pinned release), its web on port 3001, public through its own CloudFront address by the owner's choice (sign-up off after the first account), its other ports on 127.0.0.1 ([langfuse.md](langfuse.md)). `deploy/setup.sh` sets it all up on first boot and can be re-run. Open ports: 22 (SSH, key-only), and 80 (web) and 3001 (Langfuse) to CloudFront only; everything else listens on 127.0.0.1 |
| S3 (`punto-history-<account>`), in the same template | The ride history, one file per day, written nightly by GitHub Actions and kept 40 days. The server only reads it |
| CloudFront, in the same template | HTTPS on a free `https://….cloudfront.net` address, so browsers give the rider's location, with a second address for Langfuse. It caches only what is the same for everyone: built files, map tiles, fonts and icons. Pages, the chat and live data always come from the machine |

**Secrets** (Langfuse keys, DB password, SSH key; the model needs no key: Bedrock uses AWS credentials, an instance role on the EC2) live in GitHub Secrets and in a `.env` file on the EC2, never in git.

## 8. CI/CD

| Trigger | Steps |
|---|---|
| Every PR (branches from day 1, never push to `main`) | Python: ruff → pytest with coverage gate. web: lint → type check → build. Dependency audit, OpenAPI files in `contracts/openapi/` up to date, Playwright |
| Merge to `main` | SSH to EC2: pull, `uv sync --locked` in each Python service, migrate, import the ride history's new days, `npm ci` (when the packages changed) and `npm run build`, restart units, `/health` on every service (fails the job) |
| Every night, 04:30 UTC (`history.yml`) | Downloads the raw bus positions of the missing days from Stride, works out when each bus was at each stop, and saves one file per day to S3, with the server on or off ([ride-history design](superpowers/specs/2026-12-22-ride-history-design.md)). AWS access through GitHub's identity provider, no stored keys |

## 9. Test plan

| What | How |
|---|---|
| Planner | Tiny hand-made schedule with known answers: direct, *arrive by*, no route, no service; each `sort`; bad `sort` → `VALIDATION` |
| Route colour | Table-driven, every row of the colour table: changes safe / tight / likely miss / no history × first bus near / far / not seen / missing × its line steady or not × later lines on time ≥ / < 70%; a later bus not started yet alone never lowers it |
| Reliability | Hand-made buses with a known answer (6 of 10 within 5 min → 60%); < 20 buses → "not enough data"; a bus > 200 m away ignored; the days imported from files: newest first, a higher revision replaces a day, a broken file changes nothing, an old day goes only when replaced; read from memory until a new day or timetable; never a Stride request |
| Live matching | A saved live ride is matched to the right scheduled trip by line + start time |
| Walking | `walking.py` against saved OSRM answers (distances with the snap, a far snap = no answer, split calls, no route, timeouts and errors → unavailable); `load_footpaths` keeps real walks ≤ 600 m, drops a 300 m-straight / 900 m-real pair, keeps the estimate where OSRM can't answer, writes nothing when OSRM is down; the planner uses footpaths only for their own feed and rebuilds on a new run; a plan's first/last walks and walk-only are real, a far stop is dropped unless chosen, everything falls back to the estimate on a timeout; `/v1/walk-paths` route, straight fallback (not cached), outside Israel / over 3 km → `VALIDATION`; the trip map draws each walk along its path |
| transit APIs + MCP | `TestClient` per endpoint and each MCP tool, happy path + errors; Stride and Nominatim mocked with saved responses; timeout / 500 → `UNAVAILABLE` |
| Agent | Scripted fake model on the real graph. Flows: the happy path; changing the places at gate 1; picking another route at gate 2; a missed bus by button and by typing, with and without GPS; a stop on the way, continued by button and by typing. Gates: the model can't plan unapproved places or start a trip; only the current map card's Confirm plans; a side question keeps the card open; a gone bus gives fresh options; transit down starts on the planned times; a button at the wrong step changes nothing. Loop: at most 5 tool calls, mistakes go back to the model, coordinates never reach it, thinking blocks and old turns are dropped between messages. Words: a reply with its own number, an old sentence or the wrong language is retried once, then replaced. A failed turn leaves the conversation as it was |
| UI | `web` route handlers tested with the services mocked. Playwright (services mocked, `services/web/e2e/`): chat → map confirm → option cards, the top one expanded → *Start* → stop list → map → back; a failed refresh keeps the screen; "missed the bus" plans again |

## 10. Future: non-functional requirements (to do)

- [ ] Chat reply starts < 3 s; reliability < 100 ms
- [ ] Degrade, don't fail: Stride down → timetable minutes (dashed mark), route at most orange; reliability unavailable → *"not available"*; LLM down → a plain search form (destination dropdown + time) replaces the chat
- [ ] All Stride access in one file