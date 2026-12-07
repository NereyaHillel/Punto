# Step 4: trip planner (design)

Workflow step 4 in [docs/workflow.md](../../workflow.md). Spec: FR3, [§4](../../spec.md#4-service-architecture) ("Planner (in transit)", `POST /v1/trip-plans`), §5 edge cases ("No route / no service"), §9 ("Planner"). Builds on step 2's `gtfs` schema ([design](2026-12-07-timetable-load-design.md)) and step 3's `/v1` conventions ([design](2026-12-07-stop-search-design.md)).

## Intent

Given where the rider is, where they're going and when, return up to 5 **direct** bus options. The assistant's `plan_trip` tool (step 8) and the option cards (step 12) are built on this endpoint; *"less walking"* and *"something later"* re-call it with another `sort` or time. Every option must name a real scheduled bus, so live ETA (step 5), reliability (step 6) and tracking (step 7) can attach to it.

## Facts (2026-12-07, real feed)

- Stop times keep GTFS's weekly pattern: each trip once, with a `service_id` → weekday flags + date range. **89% of trips** (305,503 of 342,395) run in the next 7 days, so trimming the stored timetable would save ~11% and nothing in speed. Not done (user decision).
- Times are seconds since the **service day's** local midnight and may exceed 24 h (`25:10` belongs to the previous date). No `calendar_dates.txt` in the Ministry feed: holidays are expressed through the calendars' weekday/date ranges.
- Azrieli Tel Aviv (32.0745, 34.792): **27 stops** within ~500 m; 6,492 departures 08:00–09:00 across all calendars, found in 16 ms.
- Prototype candidate query (Azrieli → Tel Aviv University, Monday 08:00–09:00, 500 m both ends): **329 rows, 46 trips, 13 lines, 41 ms**. Saturday morning: 0 rows, 28 ms.

## Goals

- `POST /v1/trip-plans`: origin, destination (lat/lon), a time that is either *leave at* or *arrive by*, `sort` = `fastest` (default) | `least_walking`.
- **One option per line** (user decision, "A"), the best trip of that line for the chosen sort; top 5 lines.
- Walking = straight line × `walk_detour_factor` (1.3) at `walk_speed_kmh` (5), to the boarding stop and from the alighting stop.
- When nothing is found, say why it's empty: no stops nearby, walking is faster, no service now plus the **next departure**, or no direct route at all.
- *"More walking"* can be acted on: the request may widen the walking radius (user decision).
- Never offer a bus that is slower than walking there (user decision).
- Requests only within the next **7 days** (`plan_horizon_days`, user decision).

## Non-goals

Transfers (step 16 stretch); live delays in ranking (step 5); reliability in ranking (step 6); real walking routes; trains; the MCP tool (step 8); web cards (step 12).

## Anti-goals

- Five cards that are the same line ten minutes apart.
- A bus option that gets the rider there later than walking would.
- An option the rider can't catch: a bus that leaves before they can walk to the stop, or arrives after the *arrive by* time.
- Missing the late-night buses of the previous service day (a `25:10` trip), or showing Friday's calendar on Saturday.
- Silent empties: an empty list with no hint whether to walk more, go later, or give up.

## Approaches (picked: B)

| | A. All in one SQL query | **B. SQL finds candidates, Python picks** | C. Timetable in memory |
|---|---|---|---|
| Speed | Fastest | Same order (one indexed query, ~300 rows) | Fast after a slow start |
| Rules (walking, per line, sorts) | Inside a long query | Plain Python, unit-tested without a DB, values from settings | Python |
| Cost | Hard to change and test | Two small modules | Most of the t3.medium's 4 GB for 13 M stop times; built for transfers |

Picked **B** (user).

## Design

### API: `POST /v1/trip-plans`

Request (JSON):

```json
{
  "origin":      {"lat": 32.0745, "lon": 34.792},
  "destination": {"lat": 32.1133, "lon": 34.8044},
  "time": "2026-12-08T08:30:00+02:00",
  "time_type": "depart_at",
  "sort": "fastest",
  "walk_radius_m": 500
}
```

- `origin`, `destination`: inside Israel's rough bounds (step 3's `ISRAEL_LAT`/`ISRAEL_LON`), else `VALIDATION`.
- `time`: ISO 8601. Optional: default = now. A time without an offset is read as `Asia/Jerusalem` local time *(my call: the assistant and riders think in local time)*. Must be within **[now − `plan_past_minutes`, now + `plan_horizon_days`]**, else `VALIDATION` with a message that says the allowed range. *(`plan_past_minutes` = 60, my call: "the 8:00 bus" asked at 8:05 still works.)*
- `time_type`: `depart_at` (default) | `arrive_by`.
- `sort`: `fastest` (default) | `least_walking`; anything else → `VALIDATION` (spec §9). Enums via `Literal`, so FastAPI's validation produces the problem+json `VALIDATION` already.
- `walk_radius_m`: optional, integer **100–1500**, default `stop_radius_m` (500): the straight-line radius for stops at **each end** (user decision). *"Less walking"* is a `sort`; *"more walking"* re-plans with a larger radius.
- Unknown fields: rejected (`extra="forbid"`) *(my call: a typo like `"sort_by"` shouldn't silently use the default)*.

Response `200`:

```json
{
  "options": [
    {
      "line": {"short_name": "142", "line_ref": 12345, "agency_id": 5, "headsign": "אוניברסיטת תל אביב"},
      "trip": {"id": "583921_071226", "service_date": "2026-12-08"},
      "board":  {"code": 21002, "name_he": "…", "name_en": "…", "lat": 32.07, "lon": 34.79,
                 "time": "2026-12-08T08:34:00+02:00", "walk_m": 312, "walk_min": 4},
      "alight": {"code": 25113, "name_he": "…", "name_en": "…", "lat": 32.11, "lon": 34.80,
                 "time": "2026-12-08T08:52:00+02:00", "walk_m": 140, "walk_min": 2},
      "leave_at":  "2026-12-08T08:30:00+02:00",
      "arrive_at": "2026-12-08T08:54:00+02:00",
      "total_min": 24,
      "walk_m": 452
    }
  ],
  "walk_direct": {"walk_m": 5370, "walk_min": 65},
  "empty_reason": null,
  "next_departure": null
}
```

- `walk_m` is the walking distance after the detour factor; `walk_min = ceil(walk_m / speed)`. `leave_at = board.time − board.walk_min`; `arrive_at = alight.time + alight.walk_min`; `total_min = arrive_at − leave_at`.
- Times are ISO with the `Asia/Jerusalem` offset. Stops are identified by **code** (CLAUDE.md), names from step 3's columns.
- `trip` carries the GTFS trip id and the service date: together they name one ride; step 5 matches live buses by `line_ref` + scheduled start, step 7 decides its own path format.
- `walk_direct`: always present: walking straight from origin to destination (distance × 1.3, at 5 km/h, minutes rounded up) (user decision).
- `empty_reason` (only when `options` is empty), checked in this order: `no_stops_near_origin` | `no_stops_near_destination` | `walk_faster` (catchable buses exist in the window but every one is slower than walking; user decision) | `no_service` (a direct line exists in the next 7 days but not in this window; `next_departure` is set) | `no_route` (no direct line within the horizon). *(My call: lets the assistant follow spec §5: "more walking" / "No service + next departure" / no route.)*
- `next_departure` (only with `no_service`): the first option found after the window, same shape as an option.
- Errors: `VALIDATION` (422) as above; `UNAVAILABLE` (503) when the database is down (existing handler) or **no timetable is loaded** (`gtfs.feed` empty) *(my call)*.

### Stops near a point

Stops whose straight-line distance is ≤ the request's `walk_radius_m` (default `stop_radius_m`, 500): a lat/lon box prefilter on `ix_stops_lat_lon`, then an exact distance (equirectangular, as step 3's `near` ranking; error < 0.1% at these distances). Done in SQL, inside the candidate query.

### Time → service days

For a request instant `T` (local), a trip on service date `D` departs at `D 00:00 local + departure_s`. The window touches service dates **`D = date(T)` and `D − 1`** (the previous day's trips run past midnight, up to ~29 h), and `D + 1` if the window crosses midnight. For each such date: a calendar is active when `start_date ≤ D ≤ end_date` and its weekday flag for `D` is set; the window is turned into that date's `[s0, s1]` seconds. One query covers all dates (a `VALUES` list or `UNION ALL` of (date, weekday, s0, s1)).

*Seconds are counted from local midnight, ignoring the DST hour: Israel changes clocks at 02:00 on Friday/Sunday nights, where a 1 h shift on a few night trips is acceptable (my call).*

### Candidate query (`trip_candidates.py`)

One SQL query, bind parameters only, run in one connection:

- **`depart_at`:** boarding stop times at origin stops with `departure_s` in `[s(T), s(T + plan_window_minutes)]`, `pickup_type <> 1`; joined to the same trip's later stop time (`seq` greater) at a destination stop with `drop_off_type <> 1`.
- **`arrive_by`:** alighting stop times at destination stops with `arrival_s` in `[s(T − plan_window_minutes), s(T)]`, `drop_off_type <> 1`; joined to the same trip's earlier stop time at an origin stop with `pickup_type <> 1`.
- Only trips whose `service_id` is active on that row's service date.
- Returns one row per (trip, service date, boarding stop, alighting stop): line (`line_ref`, `short_name`, `agency_id`), headsign, trip id, service date, both stops (code, names, lat, lon), board `departure_s`, alight `arrival_s`.
- `plan_window_minutes` = 60 *(my call; a setting)*. Measured shape: ~300 rows at a busy place.
- A second query, **`next_departure`**, used when no candidate is left after the *catchable* rule (none found, or all found leave before the rider can walk there / arrive too late; my call from the builder check) for a pair that has stops near both ends: the earliest **catchable** boarding (board `departure_s` ≥ request time + that stop's walking time, computed in SQL with the same formula) after the window, searching service dates forward one at a time up to the horizon, `LIMIT 1` per date, stop at the first hit. (Shabbat/holiday: usually the next service day.) For `arrive_by`, the search starts at the request time *(my call)*. If none within the horizon → `no_route`.

### Rules (`planner.py`, pure Python)

Order: walking → catchable → not slower than walking → per line → sort → top N. *(Changed after the final review: picking per line first could drop a whole line under `least_walking` when its least-walking trip was slower than walking but another trip of it was not.)*

1. **Walking** per candidate: distance(origin, board stop) and distance(alight stop, destination), × 1.3, at 5 km/h, rounded up to whole minutes.
2. **Catchable:** `depart_at`: drop rows where `board.time < T + board.walk_min`. `arrive_by`: drop rows where `alight.time + alight.walk_min > T`.
3. **Per line:** a line is what the rider sees: `(agency_id, short_name)` *(my call: alternatives of one public line have different `line_ref`s but are one card)*. Keep that line's best candidate by the sort key below.
4. **Sort keys** (ties broken by the next key, then `line short_name`, for stable output):
   - `fastest` + `depart_at`: earliest `arrive_at`, then least `walk_m`.
   - `fastest` + `arrive_by`: latest `leave_at`, then least `walk_m`.
   - `least_walking`: least `walk_m`, then the `fastest` key for the time type.
5. **Not slower than walking** (user decision): `depart_at`: drop options whose `arrive_at` is later than `T + walk_direct.walk_min`; `arrive_by`: drop options whose `leave_at` is earlier than `T − walk_direct.walk_min`. If this drops every remaining option: `empty_reason = walk_faster`.
6. Top `max_options` (5).

The rules get `now` and the settings as arguments: no clock or DB inside, so they are tested on plain lists.

### Settings (new)

`plan_window_minutes = 60`, `plan_horizon_days = 7`, `plan_past_minutes = 60`, plus step 1's existing `stop_radius_m`, `walk_detour_factor`, `walk_speed_kmh`, `max_options`. `now` comes from a FastAPI dependency (`get_now`) so tests can fix the clock.

### Files

- `services/transit/src/transit/trip_candidates.py`: the two queries; returns our own dataclasses.
- `services/transit/src/transit/planner.py`: walking, catchable, per line, sort, top N; `plan_trip(...)` orchestrates query → rules → empty reason.
- `services/transit/src/transit/api.py`: `POST /v1/trip-plans` (request/response models, `PROBLEM_RESPONSES` already on the router).
- `contracts/openapi/transit.json`: regenerated.
- No migration: `ix_stop_times_stop_id_departure_s`, `pk_stop_times (trip_id, seq)` and `ix_stops_lat_lon` cover the queries (`arrive_by` filters on `arrival_s` through the same index's `stop_id` prefix; measure on the real feed, add an `(stop_id, arrival_s)` index only if it's slow).

## Tests (spec §9: "tiny hand-made schedule with known answers")

A **new fixture** `tests/fixtures/gtfs/planner/` *(my call: step 2/3 tests pin the `tiny` feed's exact contents; a planner feed is shaped by these cases instead)*, loaded through the real loader, with a fixed `now`:

- Origin O and destination D ~2 km apart, stops near each; a far stop X with no route to D; a stop 700 m from O (found only with `walk_radius_m` ≥ 700); a destination D2 ~600 m from O served by a bus (slower than walking).
- Line 1: frequent weekday trips, boarding stop 400 m from O (more walking, faster ride).
- Line 2: weekday trips, boarding stop 100 m from O (less walking, slower).
- Line 1 alternative (same `short_name`, other `route_id`) to prove one card per line.
- A trip running past midnight (`24:40`) on the previous service date.
- Weekday-only calendar (Sun–Thu), a Friday-short calendar, nothing on Saturday.

Cases: **direct** (both lines, one card each), **arrive by** (latest catchable, alight + walk ≤ T), **no route** (`no_route`), **no service at night** and **on Shabbat** (`no_service` + the next departure on the next service day), **each `sort`** (`fastest` picks line 1, `least_walking` picks line 2), **bad `sort` → `VALIDATION`**, plus: unreachable bus dropped (leaves before you can walk there), past-midnight trip found from the previous service date, no stops near origin (`no_stops_near_origin`), `walk_radius_m` = 800 finds the 700 m stop and 300 does not, `walk_radius_m` 99 / 1501 → `VALIDATION`, O → D2 gives `walk_faster` and `walk_direct`, all buses in the window leave before the rider can reach the stop → `no_service` with a catchable next departure, time outside the horizon → `VALIDATION`, naive time read as local, no timetable → `UNAVAILABLE`. Pure-rule unit tests for walking minutes, per-line pick and sort keys.

**Real-feed check (by hand, recorded here afterwards):** Azrieli → Tel Aviv University on a weekday at 08:00, both time types and sorts; Saturday 10:00 → `no_service` + Saturday evening's first bus. Target: < 300 ms per plan.

## Left to the builder

Query layout (CTEs vs joins, one `VALUES` list for service dates), dataclass names, how the fixture's trips are numbered, the exact error messages.

## Measured and changed (2026-12-07, real feed, local Postgres 16)

| Request (Azrieli 32.0745, 34.792) | Answer | Time |
|---|---|---|
| → Tel Aviv University, Tue 08:00, `fastest` | lines 40, 271, 222, 274, 7 (arrive 08:19–08:26) | 46–54 ms |
| same, `least_walking` | 222 (491 m), 40, 274, 171, 116 | 46–50 ms |
| same, *arrive by* 09:00, both sorts | 116 leaves latest (08:40 → 08:57) | 72–106 ms |
| same, `walk_radius_m` 1000 | same five lines | 180–260 ms |
| → HaShalom (~700 m), Tue 08:00 | line 63, arrive 08:11 (walk 12 min) | 44–100 ms |
| → Tel Aviv University, Sat 10:00 | `no_service`, next: line 8 at 18:01 | 0.5–0.9 s |
| → Eilat, Tue 08:00 | `no_route` | 0.25 s |

- **Candidate query plan.** Postgres estimated ~1 stop near the far end (there are 10–30) and redid the whole boarding search per far stop: 430 ms for a weekday morning. The query now finds the time-filtered end first and its trips' other stops in `MATERIALIZED` CTEs, then matches the far end by hash: 46–110 ms. (A first version of that join lost the stop order on loop lines; the fixture gained a Friday loop trip `L6a` and a test.)
- **Next departure.** One query per service date cost 4.7 s for a "no route" answer (9 dates × the whole week's departures). It is now one query: boardings near the origin and alightings near the destination of the same trip are paired once, then each candidate date's calendar is checked. "No route" 0.25 s. The Saturday fallback on a busy corridor stays ~0.5 s (66k stop times at 21 stops), accepted: it only runs when there is no service, inside the spec's 3 s chat budget.
- **No migration needed:** `arrive_by` uses the `(stop_id, departure_s)` index through its `stop_id` prefix and stays under ~110 ms.
- Same point as origin and destination: `walk_faster`, never a ride back to the same place.

### Changed after the final review

- **Next departure must beat walking** (door to door: walk + bus + walk ≤ `walk_direct`); if only slower rides exist the answer is `walk_faster`. One query returns the earliest ride that beats walking, else the earliest slower one with a flag.
- **Next departure searches within `stop_radius_m` (500 m)** even when the request widened `walk_radius_m`: a week of departures at every stop within 1,500 m timed out (2 s) on Shabbat. The time window itself still uses the requested radius. *(Cost: at night a line reachable only from a stop 500–1,500 m away is not offered as the next departure.)*
- **`arrive_by` never offers a bus the rider had to leave for already** (`leave_at < now`); the fallback searches from `max(window start, now)`.
- Real feed after the changes: Shabbat at radius 1,500 0.5–0.6 s, Azrieli → Azrieli on Shabbat (`walk_faster`) 0.8 s, Eilat `no_route` at 1,500 m 0.4 s, weekday 08:00 at 1,500 m 0.37 s.
