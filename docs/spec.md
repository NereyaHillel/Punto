# Punto: Spec

> Other apps tell you when the bus is scheduled. **Punto tells you if it will actually come, and how much to trust the minutes.**

## 1. Business

- **Product:** public transit apps (trip planning, live bus position, arrival times), used by tens of millions of riders.
- **Users:** daily bus riders in Israel.
- **Pain:** buses run late or never show up. Apps show minutes with the same confidence whether they come from live GPS or only from the timetable, and never say how reliable a line usually is.
- **Data:** schedule (GTFS), live bus GPS and ride history, all from the free **Open Bus Stride API**.

## 2. The solution

| | |
|---|---|
| **Plan** | Origin (defaults to GPS) and destination from a dropdown; *leave now*, *depart at* or *arrive by*. Up to 5 bus options, sorted by fastest or least walking |
| **Check** | The top option opens expanded; tapping any other option expands it. An expanded option shows **how reliable the line is at the rider's stop** (*"on time 62%, usually 3 min late"*, per hour), the **minutes to the next bus** in **green / orange / red**, and an AI button *Why this colour?* |
| **Follow** | *Start* → the stops along the way and the **bus on a map** (live or estimated), refreshed every 30 s |
| **Not included** | Trains, exact walking routes, accounts, notifications, payments, native app, chat. One-transfer trips are a stretch goal |

## 3. User flow

```mermaid
sequenceDiagram
  actor U as Rider
  participant W as web (Next.js)
  participant T as transit
  participant L as live
  participant X as explainer
  U->>W: destination + "arrive by 18:00" (origin = GPS)
  W->>T: POST /plan
  T-->>W: up to 5 options (fast: no statistics)
  Note over W: top option opens expanded, a tap expands another
  par for the expanded option
    W->>T: GET /reliability?line=&stop=
    T-->>W: on-time % per hour (from Stride on first request, then stored 1 day)
  and
    W->>L: GET /stops/{id}/arrivals?line=
    L-->>W: next bus minutes + colour
  end
  U->>W: "Why orange?"
  W->>X: POST /explain/eta
  X-->>W: 2-3 sentences from the given facts only
  U->>W: Start
  loop every 30 s
    W->>L: GET /trips/{id}/tracking
    L-->>W: stops, bus position, ETA + colour
  end
```

| Colour | Rule (thresholds are settings) |
|---|---|
| 🟢 Green | Bus GPS seen **≤ 2 min** ago and the line is on time **≥ 70%** at this hour |
| 🟠 Orange | GPS **2-5 min** old, or the line is on time **< 70%** |
| 🔴 Red | No GPS or older than 5 min: schedule only (bus drawn dashed on the map) |

**ETA** = scheduled arrival at the rider's stop + the bus's current delay (now − scheduled time at its last GPS position).

**Reliability (the edge):** computed **only for an option the rider expands**, for its **line at the rider's boarding stop**. Over the last 30 days, per **hour + day type** (Sun-Thu / Fri / Sat): % of buses within **5 min** of schedule at that stop, median and 90th-percentile delay. Data from Stride: planned time at the stop (`gtfs_ride_stops`) vs. the time of the bus's GPS point nearest to the stop (`siri_ride_stops`), about 1,800 rows per line and stop. Stride fills these in by the next day. A point more than 200 m from the stop is ignored, and where there's no usable point the delay is computed from the bus's GPS points. Only the results are stored, for 1 day, so the next rider gets them instantly. Under 20 buses → *"not enough data"*.

## 4. Service architecture

```mermaid
flowchart LR
  B[Browser] --> W[web: Next.js + shadcn/ui]
  B -- map images --> OSM[(OpenStreetMap tiles)]
  W --> T[transit] & L[live] & X[explainer]
  L --> T
  X -- tools --> T & L
  T --> GEO[(Nominatim)]
  T & L --> PR[[provider module]] --> SA[(Stride API)]
  T --> PG[(Postgres)]
  X -.-> LF[Langfuse]
```

| Service | Responsibility | Main endpoints | Owns |
|---|---|---|---|
| **web** (Next.js) | The UI, and the **only API the browser calls**: its route handlers (`/api/*`) forward to the services below. Built with shadcn/ui (Combobox for the stop dropdown, Toggle Group for the time mode, Accordion of Cards for the options, Skeleton while reliability loads, Sheet for the AI answer) and react-leaflet with OpenStreetMap tiles for the map | `/api/plan`, `/api/stops`, `/api/reliability`, `/api/arrivals`, `/api/tracking/{id}`, `/api/explain` | nothing |
| **transit** | The planned network, the planner, and reliability on demand. Downloads the schedule from Stride every night (background scheduler) | `/stops?q=`, `/stops/in?bbox=`, `/stops/{id}/departures`, `/trips/{id}/stops`, `POST /plan`, `/places?q=`, `/reliability?line=&stop=` | Postgres |
| **live** | Bus position, ETA and colour; next buses at a stop. Matches each live bus to its scheduled trip by **line_ref + scheduled start time** (live and schedule trip IDs don't match), plus direction if two trips start in the same minute | `/trips/{id}/tracking`, `/stops/{id}/arrivals` | 30 s cache per line |
| **explainer** | *Why this colour?* (LangGraph) + MCP server | `POST /explain/eta`, `/mcp` | nothing |

**Why this split:** `transit` is everything that comes from the database (schedule, stored reliability). `live` is everything that changes every minute and lives in memory. `explainer` is the AI. Only `web` is reachable from outside, so there is no CORS and one port is open.

**Stride in one place:** a small `provider` module is the only code that knows Stride's URLs and fields. It returns our own types and holds the timeout and retries; its settings come from one env file. Changing provider later = a new module behind the same functions. Tests use a fake one.

**Planner (in transit):** stops within 500 m of origin and destination → departures in a time window (*arrive by* searches backwards) → trips that reach a destination stop → sort (`fastest` default, `least_walking`) → top 5. Walking = straight line × 1.3 at 5 km/h. Sorting is on the server so the UI, MCP and explainer get the same order.

| AI (only words the facts; planning, ETA, colours, stats are plain code) | |
|---|---|
| LangGraph | *Why this colour?*: `ETA facts (live) → reliability at this stop (transit) → explain → check numbers` (*"Orange: the bus was last seen 4 min ago, and at 8:00 this line is on time only 55% at your stop"*). An answer with a number it wasn't given is retried once, then replaced by a template sentence |
| MCP | Tools `plan_trip`, `next_arrivals`, `stop_reliability`; the agent and outside AI clients share the tool code |
| Langfuse | Traces every run: prompt, answer, latency, cost |

## 5. Requirements

| ID | Requirement | Service |
|---|---|---|
| FR1 | Origin and destination with a stop-name dropdown; origin defaults to GPS; either can be picked on the map | web, transit |
| FR2 | Time mode; up to 5 options with times and walking; sort by fastest or least walking | transit |
| FR3 | The top option is expanded by default; tapping any option expands it: reliability at the boarding stop (now and per hour), coloured minutes to the next bus, *Why this colour?* | transit, live, explainer |
| FR3b | *Start*: stops along the way and the bus on the map, refreshed every 30 s | live |
| FR4 | Stops for the visible map area (max 200); click a stop → next buses, use as origin/destination | transit, live |
| FR5 | MCP tools for outside AI clients | explainer |
| NFR1 | Plan < 3 s; reliability < 1 s when stored, < 10 s the first time; AI answer < 10 s | all |
| NFR2 | Errors are RFC 9457 problem+json with a `code`: `VALIDATION`, `NOT_FOUND`, `UNAVAILABLE` | all |
| NFR3 | Degrade instead of failing: Stride down → schedule-only ETAs (red); reliability unavailable → *"not available"* and the colour uses GPS age only; LLM down → AI buttons hidden | all |
| NFR4 | All Stride access goes through one `provider` module | all |
| NFR5 | No secrets in git (GitHub Secrets + `.env` on EC2) | all |
| NFR6 | Every LLM call traced in Langfuse | explainer |

| Edge case | Behaviour |
|---|---|
| GPS denied / page not HTTPS | Pick the origin on the map or type it |
| Address not in the dropdown | Enter → address search; geocoder down → stop names only |
| No route / no service (night, Shabbat) | Suggestions (later, more walking) or *"No service"* + next departure |
| Reliability not stored yet | The expanded option shows a loading skeleton while transit fetches from Stride |
| Bus already passed the stop | Show the next bus |

## 6. Data model

All tables belong to `transit`; `live` and `explainer` store nothing.

| Data | Tables (key fields) |
|---|---|
| Schedule | `stops` (id, name, lat, lon), `routes` (id, line_ref, short_name), `trips` (id, route_id, service days), `stop_times` (trip_id, stop_id, seq, scheduled_time; index `(stop_id, scheduled_time)`) |
| Reliability | `stop_stats` (line_ref, stop_id, hour, day_type, on_time_pct, median_delay, p90_delay, n_buses, computed_at). Results only; a row older than 1 day is recomputed |

## 7. Cloud architecture (AWS)

```mermaid
flowchart LR
  B[Browser] --> CF[CloudFront HTTPS] --> W
  GH[GitHub Actions] -- SSH deploy --> EC2
  subgraph EC2 [EC2 + Elastic IP]
    W[web: Next.js] --> S[transit, live, explainer] --> PG[(Postgres in Docker)]
  end
```

| AWS | Used for |
|---|---|
| EC2 + Elastic IP | `web` (Node), the 3 Python services (uv), one systemd unit each; Postgres in Docker with a named volume. Only `web`'s port is open |
| CloudFront | HTTPS, so the browser allows GPS location |

## 8. CI/CD

| Trigger | Steps |
|---|---|
| Every PR (branches from day 1, never push to `main`) | Python: ruff → pytest with coverage gate. web: lint → type check → build. Dependency audit, OpenAPI files in `contracts/openapi/` up to date, Playwright |
| Merge to `main` | SSH to EC2: pull, `uv sync --locked`, `npm ci && npm run build`, restart units, `/health` on every service (fails the job) |

## 9. Test plan

| What | How |
|---|---|
| Planner | Tiny hand-made schedule with known answers: direct, *arrive by*, no route, no service; each `sort`; bad `sort` → `VALIDATION` |
| ETA colour | Table-driven: GPS age 1 / 3 / 6 min / none × on time 80% / 50% / no data |
| Reliability | Saved Stride sample with a known answer (6 of 10 within 5 min → 60%); < 20 buses → "not enough data"; stored result reused, older than 1 day recomputed |
| Schedule load | Sample file loads; a broken file keeps the old data |
| APIs + provider | `TestClient` per endpoint, happy path + errors. Saved Stride responses → our types, timeout / 500 → `UNAVAILABLE`; other services and Nominatim mocked |
| AI | Fake LLM: right tools called; no numbers that weren't given |
| UI | `web` route handlers tested with the services mocked. Playwright: destination → options, the top one expanded with reliability → expand another → *Start* → map |