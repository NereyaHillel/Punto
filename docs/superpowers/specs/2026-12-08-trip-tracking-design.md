# Step 7: trip tracking (design)

Workflow step 7 in [docs/workflow.md](../../workflow.md). Spec: FR "Follow" ([§3](../../spec.md#3-user-flow): *Start* → a map with the stops and the bus, refreshed every 30 s), §4 (`/v1/trips/{id}/tracking`, `bus_position`). Builds on step 5's live positions, ride matching and delay ([live-buses design](2026-12-07-live-buses-design.md)).

## Intent

After *Start*, the rider follows their bus: the trip's road route and stops on a map, and the bus on that route where it should be now, marked **live** (based on recent GPS) or **estimated** (timetable only). Step 8's `bus_position` tool and the web tracking screen use it.

## Approaches

- **A. Draw the bus at its last GPS point.** Only shows what was seen, but Stride is ~12 min behind: the bus can appear before the rider's stop when it has passed, contradicting the arrival time.
- **B. Draw it where it should be now (picked by the user).** Its delay at the last GPS point, carried forward along the timetable. Agrees with the arrivals ETA. The last GPS point and its age are returned too.
- **C. B along the real road route (also picked by the user):** the dot is on the drawn line and follows its curves. Ways to do it:
  - *Snap B's straight-line point to the nearest road point:* little code, but on curves the dot can sit at the wrong place along the road. Rejected.
  - **Find where each stop sits on the road and move the bus along the road between them (picked).**
  - *Also compute the delay along the road:* means reworking the step 5 code that arrivals use. Not now.

## Facts (measured 2026-12-08)

- GTFS trip ids don't last: of 342,395 loaded bus trips, only **53.7%** were still in the file published a day later.
- `shapes.txt` has `shape_id`, lat, lon, sequence and **no distances**; `stop_times.shape_dist_traveled` is 0 in the sample we keep. So stops must be matched to the road by position.
- Bus routes are about 5,000-8,000 shapes of ~1,000 points each (longest 4,805). Stored one row per shape: about **50-70 MB** on a 1.9 GB timetable; inserting took 10 s.

## Goals

- `GET /v1/trips/{id}/tracking?service_date=YYYY-MM-DD`: the trip's line, its stops in order with scheduled and expected times, and the bus.
- `GET /v1/trips/{id}/shape`: the line to draw, fetched once.
- The bus is always **on** that line.
- Same live rules as arrivals: same ride matching, GPS no older than `gps_stale_minutes`, on this route, delay within `live_max_delay_minutes`.
- Stride slow or down never makes an error: the bus is estimated and `live` is `"unavailable"`.

## Non-goals

Computing the delay along the road (arrivals stay as they are); a colour or reliability figure (the card gets those from arrivals and reliability); the web screen (later step); the MCP tool (step 8); keeping a trip findable across a timetable reload.

## Anti-goals

- A timetable guess shown as live.
- Tracking and the arrivals card disagreeing about the same bus.
- A missing or odd road route breaking tracking or the nightly load.

## Design

### Request

`service_date` is **required**: a trip id runs on many dates, and every caller already has `{id, service_date}` from trip-plans and arrivals. A missing or malformed date is `VALIDATION`. An unknown trip id, or a trip that doesn't run on that date, is `NOT_FOUND`. A trip that disappears in a nightly reload is therefore `NOT_FOUND`; the web asks for a new trip.

### Response

```jsonc
{
  "trip": {"id": "L6a", "service_date": "2026-12-11"},
  "line": {"line_ref": 106, "short_name": "6", "headsign": "Loop"},
  "live": "ok",                    // or "unavailable"
  "as_of": "2026-12-11T09:25:00+02:00",
  "bus": {
    "source": "live",              // or "estimated"
    "state": "on_route",           // "not_started" | "on_route" | "finished"
    "lat": 32.0239, "lon": 34.8,   // where it should be now, on the line
    "delay_min": 5,                // null when estimated
    "gps_age_min": 10,             // null when estimated
    "last_seen": {"lat": 32.0216, "lon": 34.8, "at": "2026-12-11T09:15:00+02:00"}  // null when estimated
  },
  "stops": [
    {"code": 30002, "name_he": "…", "name_en": null, "lat": 31.9991, "lon": 34.8,
     "scheduled_at": "…", "expected_at": "…", "passed": true}
  ]
}
```

### Rules

- **Live** when a matched ride passes arrivals' checks; otherwise **estimated**, with delay 0.
- **Position now:** take the timetable time `now − delay`, find the two stops around it and how far through that leg it is, and go the same share of the **road distance** between them. At the stop while the timetable has it waiting there. This assumes an even speed within a leg.
- **State:** before the first departure → `not_started`, at the first stop. From the last stop's arrival → `finished`, at the last stop. Else `on_route`.
- **Stops:** `scheduled_at` is the departure time (arrival time for the last stop); `expected_at` = `scheduled_at` + delay, the same sum as arrivals' ETA; `passed` when `expected_at` is before `as_of`. All stops are returned, with drop-off-only ones.
- **When Stride is asked:** only from `live_lookback_minutes` before the first departure to `live_max_delay_minutes` after the last arrival. Outside that the answer is estimated at once, `live: "ok"`.
- The 30 s refresh is cheap: Stride answers are already cached per line (step 5). The first request for a line can take 3–12 s.

### The line (`/shape`)

```jsonc
{"trip": {"id": "L6a"}, "source": "road",   // "road" | "mixed" | "stops"
 "points": [[31.9991, 34.8], [31.9995, 34.8001]]}
```

- **Built leg by leg,** one leg per pair of consecutive stops: the piece of road between their matched points, or a straight line if either stop can't be matched. The bus is placed on this same line, so it can't leave it.
- **Matching:** each stop goes to a point on the road within `route_match_max_m` (new setting, 100 m), and the points must run **forward** along the road in stop order. That order rule is what keeps loops and two-way streets on the right pass; it is solved over the whole trip, not stop by stop.
- No shape for the trip, or no `shapes.txt` → straight lines, `source: "stops"`. Never an error.
- Unknown trip → `NOT_FOUND`. No `service_date`: the line is the same on every date.

### Data

- Migration `006`: `gtfs.shapes` (`shape_id`, latitudes, longitudes as arrays) and `gtfs.trips.shape_id`.
- `gtfs_feed.py` reads `shapes.txt`; only shapes used by bus trips are kept. The file is optional: its absence doesn't fail a load.
- Until the next load after the migration there are no shapes (straight lines). Run `load_timetable --force` once.

### Code

- The rules live in a new `transit/tracking.py`; the position-at-a-time function is pure and tested on its own.
- Arrivals' "is this matched ride believable" check moves into one function in `live.py` that both use, so they can't drift apart.
- Matching a stop list to a road is a pure function in its own module, tested on its own. Its result is cached in memory per trip, so the 30 s refresh doesn't redo it.
- One new setting, one new table, no new dependencies.

### Spec changes

§4: the path becomes `/v1/trips/{id}/tracking?service_date=`, `/v1/trips/{id}/shape` is added (and its `web` route), and `bus_position(trip)` takes the same pair. The data table gains the shapes.

## Tests (step is done when these pass)

A live bus (drawn ahead of its last GPS point, delay and stop times shifted); a schedule-only bus marked estimated; Stride down; a stale or off-route GPS point ignored; not started and finished; a trip after midnight; unknown trip and wrong date → `NOT_FOUND`; missing date → `VALIDATION`; no Stride call for a trip hours away.

Road line: the bus follows a bend; a loop and a street driven both ways match the right pass; a stop far from the road makes that leg straight; no shape → straight lines; a load without `shapes.txt` succeeds. Coverage stays at 100%.

A check on real data records the share of stops that match, and how long matching the longest route takes.

## Measured and changed (2026-12-08, real data)

- **Load:** 6,830 shapes, 7.2 M points, **66 MB**; every trip has a shape. The whole load took 4 min 56 s including the download (peak memory 245 MB); no before/after timing on the same machine and file was taken.
- **Matching** (500 random shapes + the longest): 499 lines `road`, 2 `mixed`, 0 `stops`; **2 of 17,254 stops unmatched**; median 13 ms, p95 47 ms, worst 132 ms.
- **Long legs:** 13 lines have a leg over 1 km and over 5× the straight distance. In 12 the timetable gives time for it (14-29 km/h, where a shorter alternative match would mean 1-4 km/h): real detours. One (54 s for 1.6 km) has a single possible match, so the shape or the timetable is odd there.
- **Live** (lines 2444, 2450, 2528, 3575): real GPS points 1-7 m from the shape; the drawn bus on the line, 1.7-4.7 km ahead of its ~12-minute-old GPS point.
- **Added to the plan:** the side-of-the-road rule in matching (a stop left of the direction of travel costs 30 m extra).
