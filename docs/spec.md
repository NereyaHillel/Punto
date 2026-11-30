# Punto: Spec

> Other apps tell you when the bus is scheduled. **Punto tells you if it will actually come.**

## 1. Business

| | |
|---|---|
| **Product type** | Public transit apps (trip planning, live bus position, arrival times), used by tens of millions of riders |
| **Users** | Daily bus riders in Israel |
| **Pain** | Buses run late and some never show up. Apps show a minute count with the same confidence whether it comes from live GPS or only from the timetable, so the rider can't tell which minutes to trust |
| **Data** | Ministry of Transport **GTFS** (planned schedule) + live bus GPS from the free **Open Bus Stride API** |

## 2. The solution

A trip-planning web app. The rider enters a destination (the origin defaults to their GPS location) and a time: *leave now*, *depart at* or *arrive by*. Punto shows up to 3 bus options. After choosing one, the rider sees the **stops along the way**, the **bus on a map** (live GPS, or estimated from the schedule) and the **minutes until the next bus**, coloured **green / orange / red** by how much the ETA can be trusted. An AI assistant plans from plain language (*"Get me to the mall by 6"*) and answers questions.

**Not included:** trains and light rail, trips with more than 1 transfer, exact walking routes (walking is estimated from straight-line distance), payments, native app.

## 3. User flow

```mermaid
sequenceDiagram
  actor U as Rider
  participant UI as Web UI
  participant P as planner
  participant G as schedule
  participant L as live
  U->>UI: destination + "arrive by 18:00" (origin = GPS)
  UI->>P: POST /plan
  P->>G: stops near origin / destination, departures, trip stops
  P->>L: current delay of the candidate trips
  P-->>UI: up to 3 options (times, walking, transfers)
  U->>UI: picks an option
  UI->>L: GET /trips/{id}/tracking?board_stop=...
  L-->>UI: stops along the way, bus position (live | estimated), ETA minutes + color
  Note over UI,L: UI refreshes every 30 s
```

### ETA colors (how much to trust the minutes)

| Color | Rule |
|---|---|
| 🟢 **Green** | Live GPS of this bus seen **≤ 2 min ago** |
| 🟠 **Orange** | Live GPS seen **2–5 min ago**, or (extra A) the line's history shows big delays at this hour |
| 🔴 **Red** | **No live GPS** (or older than 5 min): the ETA is only the schedule. Also red for a suspected ghost bus (extra B) |

ETA = scheduled time + the bus's current delay (from its last GPS point). With no GPS, the bus position on the map is estimated by interpolating between stops using the schedule, and is drawn dashed.

## 4. Service architecture

```mermaid
flowchart LR
  UI[Web UI] --> P[planner]
  UI --> L[live]
  UI --> A[assistant]
  UI --> U[users]
  P -- HTTP --> G[schedule]
  P -- HTTP --> L
  L -- HTTP --> G
  A -- HTTP tools --> P
  A -- HTTP tools --> L
  A -- HTTP tools --> ST[stats]
  ST -- HTTP --> L
  P -- places search --> GEO[(Geocoder)]
  L -- "on demand + cache" --> S[(Stride API)]
  A -.-> LF[Langfuse]
```

4 core services + 1 service for each group of extras (**stats** for A and B, **users** for C). **Choosing 1–2 extras gives 5–6 services.**

| Service | Core / Extra | Responsibility | Owns |
|---|---|---|---|
| **schedule** | core | Loads the GTFS file (bus routes only) from S3 in a background job; serves stops near a point or inside a map area (bounding box), departures from a stop, the stops of a trip | `stops`, `routes`, `trips`, `stop_times` |
| **planner** | core | Finds up to 3 options (direct or 1 transfer, walking to and from stops) for *depart-at* / *arrive-by*; searches places by name | Geocoder client (OpenStreetMap Nominatim); short cache |
| **live** | core | Asks Stride for the trips the rider needs (cached 30 s: many riders = one call); matches buses to scheduled trips; computes delay, ETA, color and bus position | `observations`; Stride client |
| **assistant** | core | LangGraph agent: turns a plain-language request into a plan, using the other services as tools; RAG; MCP server | `kb_chunks` (pgvector); LLM key |
| **stats** | A, B | Nightly: on-time % per line and hour (A); ghost buses (B) | `line_stats`, `ghost_trips` |
| **users** | C | Login; saves plain-language preferences as filters | `users`, `preferences` |

Every service has an OpenAPI contract (`contracts/openapi/<service>.json`) and its own schema in one Postgres database. Services read each other's data only through APIs.

**Map (web UI):** Leaflet with OpenStreetMap tiles. It draws the origin and destination, the route as a line through the trip's stops, a marker per stop, and the bus marker (solid = live, dashed = estimated). When the rider moves or zooms the map, the UI asks `schedule` for the stops inside the visible area.

**How the planner works (simple on purpose):** take stops within walking distance (default 500 m) of the origin and destination → get departures from the origin stops in a time window → follow each trip's stops → a trip that reaches a stop near the destination is a direct option → otherwise try one transfer between trips whose stops are within 300 m. Walking time = straight-line distance × 1.3 at 5 km/h. For *arrive-by*, search backwards from the arrival time. Rank by arrival time, then fewest transfers, then least walking.

### The AI part

| Piece | What it does |
|---|---|
| **LangGraph agent** | `understand request → resolve places → plan (tool) → explain options`. If a place is unclear or the time is missing, it asks the rider. If no route is found, it relaxes the request (later time, more walking) and says what it changed |
| **RAG** | A small knowledge base (fare rules, accessibility info, how to file a complaint) in pgvector |
| **MCP** | Tools `plan_trip` and `next_arrivals` so any AI client can use Punto |
| **Langfuse** | Traces every LLM call: prompt, answer, latency, cost |

### Extras (choose before Part 2)

| | Extra | Rule |
|---|---|---|
| **A** | Line reliability | Nightly: share of rides within 5 min of schedule, per line and hour, from saved observations → shown as *"on time 62% of the time"*; a line with a high delay spread turns **green into orange** |
| **B** | Ghost buses | A scheduled trip with no GPS seen 15 min after departure = ghost → red + warning; the planner ranks it lower; the assistant drafts a complaint for the user to send |
| **C** | Preferences | *"I use a wheelchair, max 1 transfer, walk up to 300 m"* → the LLM turns it into filters the planner applies |

## 5. Requirements

| # | Functional |
|---|---|
| FR1 | Enter a destination; the origin defaults to the device GPS (or can be picked on a map) |
| FR2 | Choose *leave now*, *depart at* or *arrive by*; see up to 3 options with times, duration, walking and transfers |
| FR3 | After choosing an option: the stops along the way, the bus on a map, the minutes to the next bus coloured green / orange / red |
| FR3b | Explore the map: bus stops appear for the area the rider is looking at; clicking a stop shows its next buses and lets the rider use it as origin or destination |
| FR4 | Ask the assistant in plain language to plan a trip or answer a question |
| FR5 | MCP tools `plan_trip`, `next_arrivals` |
| FR-A to C | As in the extras table |

| # | Non-functional |
|---|---|
| NFR1 | A plan request returns in under 3 s; the tracking view refreshes every 30 s; the assistant answers in under 10 s |
| NFR2 | Every service returns errors as RFC 9457 `application/problem+json` with a stable `code` (`VALIDATION`, `NOT_FOUND`, `UNAVAILABLE`) |
| NFR3 | Stride down → ETAs fall back to the schedule and turn red |
| NFR4 | An optional service or the LLM down → the core still works; the UI hides that part |
| NFR5 | Every LLM call is traced in Langfuse |
| NFR6 | The app is served over HTTPS (browsers only give GPS location on secure pages) |

| Edge case | Behavior |
|---|---|
| GPS denied or unavailable | The rider picks the origin on the map or types it |
| Map zoomed far out (too many stops) | Show stops only above a minimum zoom level; the API returns at most 200 stops per request |
| Destination not found, or several matches | The UI lists up to 3 matches; the assistant asks which one |
| Geocoder down | Search by stop name (from the schedule) or pick on the map |
| No route found | Suggest a later time or longer walking; say so |
| *Arrive-by* impossible | Show the earliest possible arrival instead |
| No service (night, Shabbat) | *"No service"* + the next departure |
| Stride slow or down | 5 s timeout, 2 retries, then the schedule only; ETA red (NFR3) |
| The bus already passed the stop | Drop it and show the next one |
| Many riders open the same trip | One Stride call per trip every 30 s (cache) |
| New GTFS file fails to load | Keep the previous version |
| (A) Too little data for a line | *"Not enough data"*, no percentage |

## 6. Data model

| Table | Service | Key fields |
|---|---|---|
| stops, routes, trips, stop_times | schedule | GTFS ids, name, lat/lon, scheduled_time |
| observations | live | trip_id, vehicle_id, seen_at, lat, lon, delay_minutes |
| kb_chunks | assistant | text, embedding |
| line_stats, ghost_trips | stats | route_id, hour, on_time_percent, delay_spread / trip_id, date |
| users, preferences | users | email, password_hash / text, filters (json) |

`planner` stores nothing. `stop_times` is the largest table: index it by `(stop_id, scheduled_time)` and put stop coordinates in an indexed lat/lon pair for "stops near a point" and "stops in a map area".

## 7. Cloud architecture (AWS)

```mermaid
flowchart TB
  GH[GitHub Actions] -- deploy --> EC2
  CF[CloudFront HTTPS] --> EC2
  subgraph EC2 [EC2 - docker compose]
    web & schedule & planner & live & assistant & stats & users
    PG[(Postgres container + volume)]
  end
  schedule & live & assistant & stats & users --> PG
  EB[EventBridge nightly] --> L1[Lambda: fetch GTFS] --> S3[(S3)] --> schedule
  EB -- nightly --> stats
```

| AWS | Used for |
|---|---|
| EC2 | Runs all services and the Postgres container (docker compose; a named volume keeps the data across restarts); enough disk for the GTFS data. The database password is a GitHub Actions secret |
| CloudFront | HTTPS in front of the app (needed for the browser's GPS) |
| S3 + Lambda + EventBridge | Nightly GTFS download |

## 8. CI/CD

| Trigger | Steps |
|---|---|
| Every PR | lint → tests for all services |
| Merge to `main` | build images → deploy to EC2 → check `/health` on every service |

All work is done in branches and PRs from day 1.

## 9. Test plan

| What | How |
|---|---|
| Planner | A tiny hand-made GTFS with known best answers: direct trip, one transfer, *arrive-by*, no route, no service |
| ETA and color | Table-driven tests: GPS age 1 / 3 / 6 min / none → green / orange / red / red |
| Delay calculation, GTFS loading | Unit tests on a small sample GTFS |
| Each service's API (happy path + errors) | FastAPI `TestClient` |
| Service-to-service calls | Mock the other service's responses |
| Stride API, geocoder | **Mocked** with saved responses, incl. timeout and 500 |
| S3, Lambda | Mocked with `moto` |
| Assistant | Fake LLM; checks the right tools are called |
| Extras | One test per rule (e.g. no GPS → ghost) |
| Stops in a map area | Unit test on sample stops: a box returns only the stops inside it, never more than 200 |
| UI | One Playwright test: destination → options → pick one → the map shows the stop markers and a coloured ETA |