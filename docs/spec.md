]# Punto: Spec

> Other apps tell you when the bus is scheduled. **Punto tells you if it will actually come, and how much to trust the minutes.**

## 1. Business

- **Product:** public transit apps (trip planning, live bus position, arrival times), used by tens of millions of riders.
- **Users:** daily bus riders in Israel.
- **Pain:** buses run late or never show up. Apps show minutes with the same confidence whether they come from live GPS or only from the timetable, and never say how reliable a line usually is.
- **Data:** schedule (GTFS), live bus GPS and ride history, all from the free **Open Bus Stride API**.

## 2. The solution

| | |
|---|---|
| **Plan** | Origin (defaults to GPS) and destination from a dropdown; *leave now*, *depart at* or *arrive by*. Up to 5 bus options sorted by fastest, most reliable or least walking, each with a **reliability badge** (*"on time 62%"*) |
| **Follow** | The stops along the way, the **bus on a map** (live or estimated) and the **minutes to the next bus** in **green / orange / red** by how much they can be trusted |
| **Understand** | A per-hour reliability panel, and two AI buttons: *Why this colour?* and *Help me choose* |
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
  T-->>W: 5 sorted options with reliability badges
  U->>W: picks an option
  loop every 30 s
    W->>L: GET /trips/{id}/tracking
    L->>T: trip stops + line reliability
    L-->>W: stops, bus position, ETA + colour
  end
  U->>W: "Why orange?"
  W->>X: POST /explain/eta
  X-->>W: 2-3 sentences from the given facts only
```

| Colour | Rule (thresholds are settings) |
|---|---|
| 🟢 Green | Bus GPS seen **≤ 2 min** ago and the line is on time **≥ 70%** at this hour |
| 🟠 Orange | GPS **2-5 min** old, or the line is on time **< 70%** |
| 🔴 Red | No GPS or older than 5 min: schedule only (bus drawn dashed on the map) |

**ETA** = scheduled arrival at the rider's stop + the bus's current delay (now − scheduled time at its last GPS position).

**Reliability (the edge):** per **line + hour + day type** (Sun-Thu / Fri / Sat) over the last 30 days: % of rides within **5 min** of schedule, median and 90th-percentile delay. Built from Stride's ride history (planned vs. actual), so it works from day one. Under 20 rides → *"not enough data"*. Shown as badges, a *"Most reliable"* label, the colour rule and the panel.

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
| **web** (Next.js) | The UI, and the **only API the browser calls**: its route handlers (`/api/*`) forward to the services below. Built with shadcn/ui (Combobox for the stop dropdown, Toggle Group for the time mode, Cards + Badges for options, Sheet for AI answers) and react-leaflet with OpenStreetMap tiles for the map | `/api/plan`, `/api/stops`, `/api/tracking/{id}`, `/api/explain/*` | nothing |
| **transit** | The planned network, the planner and the reliability statistics. Downloads the schedule and the ride history from Stride every night (background scheduler) | `/stops?q=`, `/stops/in?bbox=`, `/stops/{id}/departures`, `/trips/{id}/stops`, `POST /plan`, `/places?q=`, `/reliability?lines=`, `/lines/{id}/hours` | Postgres |
| **live** | Bus position, ETA and colour; next buses at a stop | `/trips/{id}/tracking`, `/stops/{id}/arrivals` | 30 s cache per line |
| **explainer** | Two AI actions (LangGraph) + MCP server | `POST /explain/eta`, `/explain/options`, `/mcp` | nothing |

**Why this split:** `transit` is everything that changes once a day and lives in the database. `live` is everything that changes every minute and lives in memory. `explainer` is the AI. Only `web` is reachable from outside, so there is no CORS and one port is open.

**Stride in one place:** a small `provider` module is the only code that knows Stride's URLs and fields. It returns our own types and holds the timeout and retries; its settings come from one env file. Changing provider later = a new module behind the same functions. Tests use a fake one.

**Planner (in transit):** stops within 500 m of origin and destination → departures in a time window (*arrive by* searches backwards) → trips that reach a destination stop → add each line's reliability → sort (`fastest` default, `reliable`, `least_walking`) → top 5. Walking = straight line × 1.3 at 5 km/h. Sorting is on the server so the UI, MCP and explainer get the same order.

| AI (only words the facts; planning, ETA, colours, stats are plain code) | |
|---|---|
| LangGraph | *Why this colour?*: `ETA facts (live) → explain → check numbers`. *Help me choose*: `options (transit) → compare → check numbers`. An answer with a number it wasn't given is retried once, then replaced by a template sentence |
| MCP | Tools `plan_trip`, `next_arrivals`; the agent and outside AI clients share the tool code |
| Langfuse | Traces every run: prompt, answer, latency, cost |

## 5. Requirements

| ID | Requirement | Service |
|---|---|---|
| FR1 | Origin and destination with a stop-name dropdown; origin defaults to GPS; either can be picked on the map | web, transit |
| FR2 | Time mode; up to 5 options with times, walking, badge; sort by fastest, most reliable (weakest line), least walking | transit |
| FR3 | Chosen option: stops, bus on the map, coloured minutes, per-hour reliability panel | live, transit |
| FR4 | Stops for the visible map area (max 200); click a stop → next buses, use as origin/destination | transit, live |
| FR5 | The two AI buttons; MCP tools for outside clients | explainer |
| NFR1 | Plan < 3 s, tracking refresh 30 s, AI answer < 10 s | all |
| NFR2 | Errors are RFC 9457 problem+json with a `code`: `VALIDATION`, `NOT_FOUND`, `UNAVAILABLE` | all |
| NFR3 | Degrade instead of failing: Stride down → schedule-only ETAs (red); no statistics for a line → no badge; LLM down → AI buttons hidden | all |
| NFR4 | All Stride access goes through one `provider` module | all |
| NFR5 | No secrets in git (GitHub Secrets + `.env` on EC2) | all |
| NFR6 | Every LLM call traced in Langfuse | explainer |

| Edge case | Behaviour |
|---|---|
| GPS denied / page not HTTPS | Pick the origin on the map or type it |
| Address not in the dropdown | Enter → address search; geocoder down → stop names only |
| No route / no service (night, Shabbat) | Suggestions (later, more walking) or *"No service"* + next departure |
| Line requested for the first time | transit fetches its history in the background; the badge shows *"calculating"* |
| Bus already passed the stop | Show the next bus |

## 6. Data model

All tables belong to `transit`; `live` and `explainer` store nothing.

| Data | Tables (key fields) |
|---|---|
| Schedule | `stops` (id, name, lat, lon), `routes` (id, line_ref, short_name), `trips` (id, route_id, service days), `stop_times` (trip_id, stop_id, seq, scheduled_time; index `(stop_id, scheduled_time)`) |
| Reliability | `rides` (line_ref, planned_start, actual_start, day_type; last 30 days), `line_stats` (line_ref, hour, day_type, on_time_pct, median_delay, p90_delay, n_rides) |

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
| Reliability | Known sample (6 of 10 within 5 min → 60%); < 20 rides → "not enough data" |
| Schedule load | Sample file loads; a broken file keeps the old data |
| APIs + provider | `TestClient` per endpoint, happy path + errors. Saved Stride responses → our types, timeout / 500 → `UNAVAILABLE`; other services and Nominatim mocked |
| AI | Fake LLM: right tools called; no numbers that weren't given |
| UI | `web` route handlers tested with the services mocked. Playwright: destination → options → pick one → map + coloured ETA |

## 10. Day-1 checks

| Check | If it fails |
|---|---|
| Ride history: times per ride start or per stop? | Compute delays from bus positions |
| Line/trip IDs match between schedule and live data? | Match by line + nearest scheduled start |