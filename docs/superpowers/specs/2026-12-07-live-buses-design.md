# Step 5: live buses, ETA and colour (design)

Workflow step 5 in [docs/workflow.md](../../workflow.md). Spec: FR4, [§3](../../spec.md#3-user-flow) (colour table, ETA), §4 (`/v1/stops/{id}/arrivals`, `next_buses`), §9 ("ETA colour", "Live matching"), §10 ("Stride down → schedule-only ETAs (red)"). Builds on step 2's timetable and step 4's options (`board.code`, `line.line_ref`, `trip`). First Stride code: follows the [`stride-api` skill](../../../.claude/skills/stride-api/SKILL.md).

## Intent

An expanded option card shows **minutes to the next bus at the boarding stop, coloured** by how much to trust them. Green means a recent GPS position and a line that is usually on time, orange means one of those is weak, and red means timetable only. Step 6 adds the on-time %. Step 7 (tracking) and step 8 (`next_buses`) reuse the live positions and matching built here.

## Facts (2026-12-07, live Stride)

- **Stride's live data is ~12 min behind.** Line 40 (`line_ref` 2444/2450) at 16:38 local: newest GPS points 12–13 min old. Stride's `siri_snapshots` showed snapshot `2026/12/07/14/28` (UTC) still `loading` at 14:38 UTC. Snapshots are taken each minute and loaded ~10 min later. One measurement, but the batch delay is structural.
- `siri_vehicle_locations/list` for one line over 10–180 min took **3–10 s**.
- Each point carries `recorded_at_time` (UTC), `lat`, `lon`, `siri_ride__id`, `siri_ride__scheduled_start_time` (UTC), `siri_route__line_ref`. `siri_ride__gtfs_ride_id` is null for today (the skill says Stride links it the next day).
- Our timetable has no `shape_dist_traveled`; positions along a trip come from its stops' lat/lon and times.

## Decisions (user, 2026-12-07)

- **C: Stride now, Ministry later.** Build on Stride with colour thresholds fitted to its delay. In parallel the user registers for the Ministry of Transport's real-time (SIRI) feed; it can later replace Stride's live positions behind `stride.py`'s interface, and the thresholds go back to the spec's 2 / 5 min.
- **Colour thresholds:** green GPS ≤ **15 min**, red > **25 min** or none (spec had 2 / 5). Settings `gps_fresh_minutes` = 15 and `gps_stale_minutes` = 25.
- **Approach:** fetch per line on request, with a 60 s cache. Compute the delay against our own timetable. Fall back to timetable-only (red) when Stride is slow or down.

## Goals

- `GET /v1/stops/{code}/arrivals?line=<line_ref>`: the next **3** buses of that line at that stop, each with ETA, minutes, colour and the facts behind the colour.
- Live rides matched to scheduled trips by **`line_ref` + scheduled start time**.
- ETA = scheduled arrival at the stop + the bus's delay at its newest GPS point. A bus that has already passed the stop is skipped.
- Never an error because of Stride: slow or failing → timetable-only answers, `live: "unavailable"`. Stride answering with no positions for the line is `live: "ok"`: those buses simply have no GPS (red).

## Non-goals

On-time % (step 6, `null` until then); tracking the bus along the route (step 7); the MCP tool (step 8); the Ministry feed itself; predicting delay changes (the delay at the newest point is used as is).

## Anti-goals

- Green for a bus we haven't seen recently, or minutes shown with more confidence than the data has.
- A 503 on the card because Stride is slow.
- Hammering Stride: one fetch per line per minute at most, however many cards ask.
- Showing a bus that has already left the rider's stop.

## Design

### Stride client (`stride.py`, the only file that knows Stride)

- `httpx.AsyncClient` created in the app lifespan (like Nominatim), base URL from settings `stride_url` = `https://open-bus-stride-api.hasadna.org.il`, User-Agent `nominatim_user_agent`'s sibling setting `stride_user_agent` = `Punto/0.1`.
- `async live_positions(line_ref: int, *, since: datetime, until: datetime) -> list[LivePosition]`, where `LivePosition(ride_id: int, scheduled_start: datetime, recorded_at: datetime, lat: float, lon: float)` (our type; UTC-aware datetimes).
  - Query (skill recipe): `siri_vehicle_locations/list?siri_routes__line_ref=…&recorded_at_time_from=…&recorded_at_time_to=…&order_by=recorded_at_time desc&limit=15000`.
  - It keeps the newest point per `siri_ride__id`, and drops points recorded in the future or with missing fields (skill: absurd timestamps).
  - Window: `since = now − live_lookback_minutes` (**30**, to cover the ~12 min delay plus a gap).
- Errors: transient (timeout, connect error, 502/503/504) → retried once, inside an overall `stride_live_timeout_s` budget (**12 s**: the measured 3–10 s fits; my call from the builder check). Anything else, or the budget running out → `StrideUnavailable`. A 500 with `statement timeout` is not retried (skill).
- **Cache, stale-while-revalidate** *(my call from the builder check: Stride takes 3–10 s per line)*:
  - Per `line_ref`, positions are **fresh** for `live_cache_seconds` (**60**).
  - After that and up to `live_stale_max_seconds` (**300**), the last good positions are **served at once**, and one background refresh starts.
  - Older than that, or never fetched → the request waits for the fetch (up to the 12 s budget). Concurrent requests share that one fetch (an `asyncio.Lock` per line).
  - A failed fetch keeps the last good positions, within the stale limit. With none left, the failure is remembered for 60 s, so an outage isn't hit again on every card. GPS ages are always computed from `recorded_at`, so serving stale positions never makes a colour look better than it is.

### Matching (`live.py`)

- A position matches a scheduled trip when `trip.line_ref` = the line and the trip's **first departure** (`instant(service_date, min departure_s)`) equals `scheduled_start`. The candidate service dates are yesterday, today and tomorrow (local), whichever the windows touch, as in step 4. Unmatched rides are ignored and logged at debug level.

### Delay and ETA (`live.py`, pure functions plus one query)

- For a matched trip, the trip's stops in order with lat/lon and scheduled times (one query on `stop_times` ⋈ `stops`).
- **Position on the trip:**
  - Take the segment between consecutive stops (by `seq`) whose straight line is nearest to the GPS point.
  - Find the fraction `f` along it (projection, clamped to 0–1), using an equirectangular plane, as in step 4.
  - The scheduled time there is `t = dep(stop_i) + f × (arr(stop_i+1) − dep(stop_i))`.
- **Delay** = `recorded_at − t` (seconds; negative = early).
- **ETA at the rider's stop** = scheduled arrival + delay. The rider's stop is the trip's stop row(s) whose `code` matches; if the code appears twice on a trip (a loop), the first one after the bus's position is used.
- **Passed:** the bus's segment is at or beyond the rider's stop, or `ETA < now` → skipped.
- **Before the first stop** (waiting at the terminal, `f` clamped at the first stop): delay = `max(0, recorded_at − dep(first stop))`. A bus seen before its departure time counts as on time, not early *(my call)*.
- Sanity *(my call)*: `|delay| > live_max_delay_minutes` (**90**) → the point is ignored, and that bus counts as having no GPS.
- **Stale GPS:** a point older than `gps_stale_minutes` (25) counts as no GPS. ETA = scheduled, `delay_min` and `gps_age_min` null, red *(my call: a delay that old shouldn't move the minutes)*.

### Arrivals (`GET /v1/stops/{code}/arrivals?line=<line_ref>`)

1. The stop code must exist (`NOT_FOUND`), and `line` (int, required) must have trips calling at a platform with that code that riders can board (`pickup_type <> 1`); otherwise `NOT_FOUND` ("line N does not stop at S").
2. **Scheduled calls:** that line's trips calling at the code, active on their service date. Candidate dates are yesterday, today and tomorrow, as the window touches them, as in step 4's `service_windows`. Their scheduled arrival falls in `[now − live_max_delay_minutes, now + arrivals_ahead_minutes]` (90 back, **180** ahead). A bus running 40 min late is still shown *(my call from the builder check)*; calls without a usable delay whose scheduled time has passed are dropped in step 5.
3. **Live:** positions for the line (cached, step above), matched and turned into delays.
4. **Each call:**
   - Matched with a usable delay: `eta = scheduled + delay`, `gps_age_min = (now − recorded_at)` in whole minutes.
   - Otherwise: `eta = scheduled`, no GPS.
5. Drop calls that have passed (`eta < now`, or the bus is past the stop). Sort by `eta` and take `arrivals_count` (**3**).
6. **Colour** (pure function `colour(gps_age_min: float | None, on_time_pct: float | None, settings) -> Colour`):
   - **red** if no GPS, or `gps_age_min > gps_stale_minutes`;
   - otherwise **green** if `gps_age_min ≤ gps_fresh_minutes` and `on_time_pct ≥ on_time_pct_green` (70);
   - otherwise **orange** (GPS 15–25 min old, on time < 70%, or **no reliability data**: until step 6 every live bus is at best orange) *(my call: "no data" can't vouch for the line)*.

Response `200`:

```json
{
  "stop": {"code": 21002, "name_he": "…", "name_en": "…"},
  "line": {"line_ref": 2444, "short_name": "40", "headsign": "…"},
  "live": "ok",
  "as_of": "2026-12-07T16:38:25+02:00",
  "buses": [
    {
      "trip": {"id": "…", "service_date": "2026-12-07"},
      "scheduled_at": "2026-12-07T16:44:00+02:00",
      "eta": "2026-12-07T16:47:00+02:00",
      "minutes": 9,
      "delay_min": 3,
      "gps_age_min": 12,
      "on_time_pct": null,
      "colour": "orange"
    }
  ]
}
```

- `live`: `ok` (Stride answered, even with no positions for the line) | `unavailable` (Stride failed or timed out, and there are no last good positions within the stale limit; every bus red, `gps_age_min` null).
- `minutes = ceil((eta − now) / 60)`. `delay_min` is a whole number of minutes (null without GPS). `on_time_pct` is `null` until step 6. `as_of` is now.
- The fields are exactly what FR5 (*"why orange?"*) needs: GPS age, on-time %, delay.
- `headsign` is from the first upcoming trip.
- `buses: []` when no bus is due in the next 3 h (night, Shabbat): a 200, not an error.

### Settings (new or changed)

`gps_fresh_minutes` 2 → **15**, `gps_stale_minutes` 5 → **25** (comment: Stride's ~12 min delay; back to 2 / 5 with the Ministry feed), `stride_url`, `stride_user_agent`, `stride_live_timeout_s` = 12, `live_cache_seconds` = 60, `live_stale_max_seconds` = 300, `live_lookback_minutes` = 30, `live_max_delay_minutes` = 90, `arrivals_count` = 3, `arrivals_ahead_minutes` = 180. Existing: `on_time_pct_green` = 70.

### Files

- `services/transit/src/transit/stride.py`: client, `LivePosition`, `StrideUnavailable`, cache.
- `services/transit/src/transit/live.py`: colour, position on a trip, delay, matching and arrivals (pure parts plus the queries).
- `services/transit/src/transit/api.py`: the endpoint. `main.py`: Stride client in the lifespan.
- `contracts/openapi/transit.json`: regenerated.
- Docs:
  - `docs/spec.md` §3: the colour table thresholds, with a note on Stride's delay and the Ministry feed.
  - `docs/spec.md` §9 and `docs/workflow.md` step 5 "Done when": the ETA colour test ages become **10 / 20 / 30 min / none**.
  - `CLAUDE.md`: "All data comes from…" becomes the Ministry timetable plus Stride (already true since step 2).
- No migration.

## Tests

- **Colour, table-driven** (spec §9, ages fitted to the new thresholds): GPS age 10 / 20 / 30 min / none × on time 80% / 50% / no data → green / orange / orange / red …. Plus exact boundaries (15, 25).
- **Delay geometry** (pure): a point on a segment; before the first stop (seen before departure → delay 0; seen after → positive); after the last stop; delay sign (late or early); a loop trip whose code appears twice.
- **Live matching on a saved ride** (spec §9):
  - Record once from Stride, per the skill: `tests/fixtures/stride/siri_vehicle_locations__<line>.json` plus a `.url` file, trimmed to the fields `stride.py` reads, keeping real ids and UTC strings.
  - Build a small GTFS fixture `tests/fixtures/gtfs/live/` with that real trip (its stops and times copied from the Ministry file), so the saved ride matches by `line_ref` + start time.
  - Asserts: the matched trip id, the delay, and the ETA at a stop further on.
- **Stride client** (respx, fake clock):
  - newest point per ride; future and garbage points dropped;
  - one retry on 503; a `statement timeout` 500 is not retried; the budget runs out → `StrideUnavailable`;
  - a cache hit inside 60 s;
  - 60–300 s: the stale positions are returned at once and one refresh happens;
  - a failed refresh keeps the old positions;
  - after 300 s the request waits;
  - one fetch for concurrent requests;
  - a failure with nothing cached is remembered for 60 s.
- **API:**
  - Live bus → `live: "ok"` with ETA and colour.
  - Stride down → `live: "unavailable"`, all red, ETAs = scheduled.
  - A passed bus is skipped and the next one shown.
  - Unknown stop or a line not stopping there → `NOT_FOUND`; missing or bad `line` → `VALIDATION`.
  - Night → `buses: []`.
  - After 21:00, a bus on the next service date (e.g. 00:30) is included.
  - A bus 40 min late, still before the stop, is shown.
  - GPS 26 min old → red with ETA = scheduled.
- Tests never call Stride (CLAUDE.md).
- **Real check (by hand, recorded here afterwards):** a busy line at a stop on a weekday afternoon. Compare with a bus seen in the street or Moovit if possible, and record times and Stride latency.

## Left to the builder

Query layout; how the fixture trip is copied out of the Ministry file; dataclass names in `live.py`; log wording.

## Measured and changed (2026-12-07, live Stride, local Postgres)

| Request | Answer | Time |
|---|---|---|
| Stop 21426, line 40, 17:33 | Stride exceeded 12 s → `live: "unavailable"`, three timetable buses, red | 12.0 s cold |
| same, 12 s later | same (failure remembered) | 12 ms |
| same, 17:36 | next bus 17:46, GPS 11 min old, orange; two later buses red | 11.8 s cold, 26 ms cached |
| Stride client alone, five lines | 0–7 rides each | 0.3–4.5 s |
| Saved-ride check (fixture) | ride 156130498 → trip `2603998_071226`, 20 min late, 5 m off route | |

- **All six rides recorded for line 40 matched exactly one timetable trip** by line + scheduled start.
- **Stride query needs a scheduled-start bound.** For a line with no data, filtering only by recording time scanned for **26 s**; adding `siri_rides__scheduled_start_time_from/to` (now − `live_ride_max_hours` (8) … now + 30 min) made it 0.3 s. The skill's recipe was updated. Stride's latency still varies (0.3–12 s), which is why the 12 s budget and the stale cache stay.
- **A street driven both ways:** "nearest segment" is ambiguous there, so segments within 30 m of the nearest are treated as a tie and the one whose timetable time is closest wins. A very late bus on such a stretch can be read as the other direction.
- **A bus waiting at its first stop** is not early (delay ≥ 0), and counts as not having left it.

### Changed after the final review

- **Waiting at the terminal** is "within `live_terminal_radius_m` (50 m) of the first stop" (or projected behind it), not only exactly on it: a few metres of GPS jitter made a waiting bus read as "15 min early, already gone" and dropped it. It competes with the route segments on smallest delay, so a loop line ending at its start still reads as the end.
- **Off-route points are not believed:** farther than `live_off_route_m` (300 m), or `live_off_route_share` (¼) of the gap between two distant stops, from every straight stop-to-stop line → no GPS (red, timetable). The six recorded line-40 rides were all within it.
- **During an outage nobody waits twice:** once a fetch has failed and nothing usable is cached, requests answer from the timetable at once and the retry runs in the background. A request arriving while a refresh runs joins it instead of starting another.

## Changed on 2026-12-13: a background job instead of asking per line

Riders often saw "live data isn't available": the first request for a line took Stride 3-12 s, the planner waits 3 s, and a failure was remembered for 60 s, although the same request then took 0.2 s.

Now `StrideClient.poll` fetches every bus once a minute (`live_poll`, `live_poll_seconds`, `live_poll_max_pages`) and `live_positions` answers from memory. The per-line path above is the fallback.

| Real Stride, 2026-12-13 21:50 | |
|---|---|
| First poll (half an hour back, 8 requests) | 56 s, 5,592 buses |
| Later polls | 1.9 s and 13.4 s, ~6,000 buses |
| Reading a line | under 0.1 ms (was 0.2-12 s) |
| Longest pause of other requests while a poll is read | 68 ms |
| Against asking for the line itself, 4 lines | 21 of 22 buses the same; 1 newer than the last poll |

- **A partial picture is never used:** a bus that isn't in memory counts as "not seen", which can turn a route red, so nothing is served before the look-back is complete.
- **Load on Stride:** about 1,440 requests a day, also without riders. Tell its maintainers; `LIVE_POLL=false` turns the job off.
