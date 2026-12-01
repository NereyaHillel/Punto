# Punto: Spec

> Other apps tell you when the bus is scheduled. **Punto tells you if it will actually come, and how much to trust the minutes.**

## 1. Business

| | |
|---|---|
| **Product type** | Public transit apps (trip planning, live bus position, arrival times), used by tens of millions of riders |
| **Users** | Daily bus riders in Israel |
| **Pain** | Buses run late and some never show up. Apps show a minute count with the same confidence whether it comes from live GPS or only from the timetable, and they don't say how reliable a line usually is |
| **Data** | Ministry of Transport **GTFS** (planned schedule) + live bus GPS and ride history from the free **Open Bus Stride API** |

## 2. The solution

A trip-planning web app. The rider enters a destination (the origin defaults to their GPS location) and a time: *leave now*, *depart at* or *arrive by*. Punto shows up to 3 bus options, each with a **reliability badge** (*"on time 62% of rides"*). After choosing one, the rider sees the **stops along the way**, the **bus on a map** (live GPS, or estimated from the schedule) and the **minutes until the next bus**, coloured **green / orange / red** by how much they can be trusted. A **reliability panel** shows how the line behaves hour by hour. An AI assistant plans from plain language (*"Get me to the mall by 6"*), answers questions, and explains in words why a bus is orange or red.

**Not included:** trains and light rail, exact walking routes (walking is estimated from straight-line distance), accounts and login, notifications, payments, native app. Trips with a transfer are a stretch goal (see the planner).

## 3. User flow

```mermaid
sequenceDiagram
  actor U as Rider
  participant UI as Web UI
  participant P as planner
  participant G as schedule
  participant ST as stats
  participant L as live
  U->>UI: destination + "arrive by 18:00" (origin = GPS)
  UI->>P: POST /plan
  P->>G: stops near origin / destination, departures, trip stops
  P->>ST: reliability of the candidate lines
  P-->>UI: up to 3 options (times, walking, reliability badge)
  U->>UI: picks an option
  UI->>L: GET /trips/{id}/tracking?board_stop=...
  L->>ST: reliability of this line now
  L-->>UI: stops along the way, bus position (live | estimated), ETA minutes + color
  Note over UI,L: UI refreshes every 30 s
  U->>UI: taps "Why orange?" → assistant explains in words
```

### ETA colors (how much to trust the minutes)

| Color | Rule |
|---|---|
| 🟢 **Green** | Live GPS of this bus seen **≤ 2 min ago**, and the line is usually reliable at this hour (on time ≥ 70%) |
| 🟠 **Orange** | Live GPS seen **2–5 min ago**, or the line is often late at this hour (on time < 70%) |
| 🔴 **Red** | **No live GPS** (or older than 5 min): the minutes are only the schedule |

The thresholds are settings that can be tuned. With no history for a line, the colour uses the GPS age only.

ETA = scheduled time + the bus's current delay (from its last GPS point). With no GPS, the bus position on the map is estimated by interpolating between stops using the schedule, and is drawn dashed.

### Reliability (the edge)

| | |
|---|---|
| **Measure** | Over the last 30 days, per **line, hour and day type** (Sun–Thu / Fri / Sat): the share of rides within **5 min** of schedule, plus the median and 90th-percentile delay |
| **Source** | Stride's ride history (planned vs. actual rides). Fetched the first time a line is requested and refreshed nightly for known lines, so the numbers exist from day one and don't depend on our own traffic |
| **Minimum** | At least 20 rides, otherwise *"not enough data"* |
| **Shown** | A badge on each option (*"On time 62%, usually 3 min late"*), a **"Most reliable"** label on the best option, the colour rule above, and a panel with an on-time % bar per hour for the chosen line |

## 4. Service architecture

```mermaid
flowchart LR
  UI[Web UI] --> P[planner]
  UI --> L[live]
  UI --> A[assistant]
  UI --> ST[stats]
  P -- HTTP --> G[schedule]
  P -- HTTP --> ST
  L -- HTTP --> G
  L -- HTTP --> ST
  A -- HTTP tools --> P
  A -- HTTP tools --> L
  A -- HTTP tools --> ST
  P -- places search --> GEO[(Geocoder)]
  L -- "on demand + cache" --> S[(Stride API)]
  ST -- ride history --> S
  A -.-> LF[Langfuse]
```

| Service | Responsibility | Owns |
|---|---|---|
| **schedule** | Loads the GTFS file (bus routes only) from S3 in a background job; serves stops near a point or inside a map area (bounding box), departures from a stop, the stops of a trip | `stops`, `routes`, `trips`, `stop_times` |
| **planner** | Finds up to 3 options for *depart-at* / *arrive-by* and adds each line's reliability; searches places by name | Geocoder client (OpenStreetMap Nominatim); short cache |
| **live** | Asks Stride for the trips the rider needs (cached 30 s: many riders = one call); matches buses to scheduled trips; computes delay, ETA, colour and bus position | Stride client; short cache |
| **stats** | Computes and serves line reliability from Stride's history; refreshed nightly | `line_stats` |
| **assistant** | LangGraph agent: plans from plain language, explains colours, answers questions (RAG); MCP server | `kb_chunks` (pgvector); LLM key |

Every service has an OpenAPI contract (`contracts/openapi/<service>.json`) and its own schema in one Postgres database. Services read each other's data only through APIs.

**Map (web UI):** Leaflet with OpenStreetMap tiles. It draws the origin and destination, the route as a line through the trip's stops, a marker per stop, and the bus marker (solid = live, dashed = estimated). When the rider moves or zooms the map, the UI asks `schedule` for the stops inside the visible area.

**How the planner works (simple on purpose):** take stops within walking distance (default 500 m) of the origin and destination → get departures from the origin stops in a time window → follow each trip's stops → a trip that reaches a stop near the destination is a direct option. For *arrive-by*, search backwards from the arrival time. Rank by arrival time, then least walking. *Stretch goal:* one transfer between trips whose stops are within 300 m. Walking time = straight-line distance × 1.3 at 5 km/h.

### The AI part

| Piece | What it does |
|---|---|
| **LangGraph agent** | `understand request → resolve places → plan (tool) → explain options`. If a place or time is unclear, it asks the rider. If no route is found, it relaxes the request (later time, more walking) and says what it changed |
| **"Why this colour?"** | The code gives the agent facts it computed (colour, GPS age, on-time %, typical delay). The agent turns them into plain advice and may not use any number it wasn't given. It runs only when the rider taps the button |
| **RAG** | A small knowledge base (fare rules, accessibility info) in pgvector |
| **MCP** | Tools `plan_trip` and `next_arrivals` so any AI client can use Punto |
| **Langfuse** | Traces every LLM call: prompt, answer, latency, cost |

The planner, ETA, colours and statistics are plain code, not AI. The AI sits on top and uses them as tools.

## 5. Requirements

| # | Functional |
|---|---|
| FR1 | Enter a destination; the origin defaults to the device GPS (or can be picked on a map) |
| FR2 | Choose *leave now*, *depart at* or *arrive by*; see up to 3 options with times, duration, walking and a reliability badge |
| FR3 | After choosing an option: the stops along the way, the bus on a map, the minutes to the next bus coloured green / orange / red |
| FR3b | Explore the map: bus stops appear for the area the rider is looking at; clicking a stop shows its next buses and lets the rider use it as origin or destination |
| FR4 | A reliability panel for the chosen line: on-time % per hour |
| FR5 | Ask the assistant to plan a trip, answer a question, or explain why a bus is orange or red |
| FR6 | MCP tools `plan_trip`, `next_arrivals` |

| # | Non-functional |
|---|---|
| NFR1 | A plan request returns in under 3 s; the tracking view refreshes every 30 s; the assistant answers in under 10 s |
| NFR2 | Every service returns errors as RFC 9457 `application/problem+json` with a stable `code` (`VALIDATION`, `NOT_FOUND`, `UNAVAILABLE`) |
| NFR3 | Stride down → ETAs fall back to the schedule and turn red |
| NFR4 | `stats` or the LLM down → the core still works; the UI hides the badge or the assistant |
| NFR5 | Every LLM call is traced in Langfuse |
| NFR6 | GPS location needs a secure page (HTTPS or localhost); otherwise the rider picks the origin on the map |

| Edge case | Behavior |
|---|---|
| GPS denied or unavailable | The rider picks the origin on the map or types it |
| Destination not found, or several matches | The UI lists up to 3 matches; the assistant asks which one |
| Geocoder down | Search by stop name (from the schedule) or pick on the map |
| No route found | Suggest a later time or longer walking; say so |
| *Arrive-by* impossible | Show the earliest possible arrival instead |
| No service (night, Shabbat) | *"No service"* + the next departure |
| Stride slow or down | 5 s timeout, 2 retries, then the schedule only; ETA red (NFR3) |
| Too little history for a line | *"Not enough data"*, no percentage; the colour uses GPS age only |
| The bus already passed the stop | Drop it and show the next one |
| Many riders open the same trip | One Stride call per trip every 30 s (cache) |
| New GTFS file fails to load | Keep the previous version |
| Map zoomed far out (too many stops) | Show stops only above a minimum zoom level; the API returns at most 200 stops per request |

## 6. Data model

| Table | Service | Key fields |
|---|---|---|
| stops, routes, trips, stop_times | schedule | GTFS ids, name, lat/lon, scheduled_time |
| line_stats | stats | line_ref, hour, day_type, on_time_percent, median_delay_min, p90_delay_min, n_rides, computed_at |
| kb_chunks | assistant | text, embedding |

`planner` and `live` store nothing. `stop_times` is the largest table: index it by `(stop_id, scheduled_time)` and put stop coordinates in an indexed lat/lon pair for "stops near a point" and "stops in a map area".

## 7. Cloud architecture (AWS)

```mermaid
flowchart TB
  GH[GitHub Actions] -- deploy --> EC2
  CF[CloudFront HTTPS - optional] --> EC2
  subgraph EC2 [EC2 - docker compose]
    web & schedule & planner & live & assistant & stats
    PG[(Postgres container + volume)]
  end
  schedule & assistant & stats --> PG
  EB[EventBridge nightly] --> L1[Lambda: fetch GTFS] --> S3[(S3)] --> schedule
  EB -- nightly --> stats
```

| AWS | Used for |
|---|---|
| EC2 | Runs all services and the Postgres container (docker compose; a named volume keeps the data across restarts); enough disk for the GTFS data. The database password is a GitHub Actions secret |
| S3 + Lambda + EventBridge | Nightly GTFS download; nightly trigger of the statistics refresh |
| CloudFront (optional) | HTTPS in front of the app, so the browser allows GPS location. Without it, GPS works on localhost and the deployed app asks the rider to pick the origin on the map |

## 8. CI/CD

| Trigger | Steps |
|---|---|
| Every PR | lint → tests for all services |
| Merge to `main` | build images → deploy to EC2 → check `/health` on every service |

All work is done in branches and PRs from day 1.

## 9. Test plan

| What | How |
|---|---|
| Planner | A tiny hand-made GTFS with known best answers: direct trip, *arrive-by*, no route, no service |
| Reliability | Sample past rides with a known answer (e.g. 6 of 10 within 5 min → 60%); fewer than 20 rides → "not enough data" |
| ETA and colour | Table-driven tests: GPS age 1 / 3 / 6 min / none × line on time 80% / 50% / no data → expected colour |
| "Why this colour?" | Fake LLM; the prompt contains only the computed facts, and the answer is checked for numbers that weren't given |
| GTFS loading, delay calculation | Unit tests on a small sample GTFS |
| Stops in a map area | Unit test on sample stops: a box returns only the stops inside it, never more than 200 |
| Each service's API (happy path + errors) | FastAPI `TestClient` |
| Service-to-service calls | Mock the other service's responses |
| Stride API, geocoder | **Mocked** with saved responses, incl. timeout and 500 |
| S3, Lambda | Mocked with `moto` |
| Assistant | Fake LLM; checks the right tools are called |
| UI | One Playwright test: destination → options with a badge → pick one → the map shows the stop markers and a coloured ETA |