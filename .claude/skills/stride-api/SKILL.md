---
name: stride-api
description: Use when writing or changing code that calls the Open Bus Stride API (open-bus-stride-api.hasadna.org.il), i.e. services/transit/.../stride.py, the nightly schedule download, reliability, live bus positions or live-to-schedule matching; when recording Stride test fixtures; or when debugging Stride timeouts, HTTP 500s, empty results, wrong hours or missing GPS.
---

# Open Bus Stride API

Stride is a FastAPI app over a big Postgres. **Every `/…/list` call is one SQL query with a ~60 s statement timeout.** Wide queries don't get slow, they fail. Correct Stride code is about choosing narrow filters, not about parsing.

All Stride access lives in `services/transit/.../stride.py` (see CLAUDE.md). It returns our own types; nothing else knows Stride URLs or field names.

Facts below were checked against the live API on 2026-12-06. The OpenAPI docs are wrong in places (marked ⚠).

## Hard limits

| Fact | Consequence |
|---|---|
| ⚠ Max `limit` is **15000**. `limit=-1` and anything above 15000 returns **HTTP 500** ("due to abuse") | Always pass an explicit `limit ≤ 15000`; page with `offset` when a page comes back full |
| Default `limit` is 100 | A missing `limit` silently truncates |
| Slow query → **HTTP 500** with `QueryCanceled … statement timeout` after ~60 s | Retrying the same query is pointless: make it narrower |
| **Unknown query params are ignored**, no error (`siri_stops/list?code=` returns unrelated stops; the param is `codes`) | Take param names from [reference.md](reference.md), never from memory; assert results match what you filtered on |
| `get_count=true` is as slow as the full query | Don't use it to "check first" |
| No auth, no API key | |

## Ids and time

- **All timestamps are UTC** in responses (`…+00:00`). Datetime filters must carry an offset (`2026-12-03T00:00:00+02:00`, URL-encode `+` as `%2B`). Convert to `Asia/Jerusalem` before hour of day or day type (Sun–Thu / Fri / Sat); Israel is +02:00 or +03:00 (DST).
- **Date filters** (`date_from`, `gtfs_date_from`, `gtfs_route__date_from`) are `YYYY-MM-DD` GTFS service dates.
- **GTFS ids are per date.** `gtfs_stops.id`, `gtfs_routes.id`, `gtfs_rides.id` change every day the schedule is loaded. Stable keys: stop **`code`** (the number on the sign), route **`line_ref`** (one per line + direction + alternative, not the public number; that is `route_short_name`), ride = `line_ref` + start time.
- **SIRI stop ids are stable** (`siri_stops.id`, one per `code`): look one up with `siri_stops/list?codes=21472`.
- `line_ref` and `operator_ref` are the same in GTFS and SIRI.

## Recipes for Punto

**Live buses (ETA, tracking): usually under 1 s with both bounds.**
`siri_vehicle_locations/list` with `siri_routes__line_ref=<line_ref>`, `recorded_at_time_from=now-30min`, `recorded_at_time_to=now`, `order_by=recorded_at_time desc`, **and** `siri_rides__scheduled_start_time_from/to` (e.g. now-8h … now+30min). Without that scheduled-start bound a line with no data scanned for 26 s (measured 2026-12-07). Data is ~12 min behind real time. Keep the latest point per `siri_ride__id`. Points are seconds old. Each row carries `siri_ride__scheduled_start_time` and `siri_ride__journey_ref`.

**Every bus at once (the background job, `StrideClient.poll`).** The same endpoint without `line_ref`: the newest few minutes, `limit=15000`, `order_by=recorded_at_time desc`. Measured 2026-12-13: about 2 s (the first request after a pause 13-23 s), ~3,700 buses at 21:45, and in rush hour ~7,500 positions a minute, so 2 minutes fill a page: go on with `offset`. Each row has `siri_route__line_ref`. After a start the job looks back over the half hour in one-minute samples: about 1 minute in total. Never go on from the **newest** point: a few buses report up to 10 minutes ahead of the rest (seen 2026-12-27), and everyone else is then skipped. Go on from the middle (median) bus.

**Live → schedule matching.** Today's `siri_rides.gtfs_ride_id` is **null**; Stride links rides to GTFS only the next day. Match live rides to our `trips` by `line_ref` + scheduled start time (both UTC instants). Don't wait for `gtfs_ride_id`.

**Past buses of one line at one stop (30 days): ~20–40 s, do it in three calls, never one.** By hand only, to compare: Punto's percentages come from its own database (`ride_history`), and no request of a rider asks Stride for history.
1. `siri_stops/list?codes=<stop code>` → `siri_stop_id`.
2. `siri_rides/list` with `siri_route__line_refs=<line_ref>`, `scheduled_start_time_from/to` = the 30 days, `limit=15000` → ride ids (~2,500 for a busy line, ~20 s).
3. `siri_ride_stops/list` with `siri_stop_ids=<siri_stop_id>` + `siri_ride_ids=<≤300 ids>` per call (~2 s each; batches can run in parallel).

Each row of step 3 already has everything: planned `gtfs_ride_stop__arrival_time`, `nearest_siri_vehicle_location__recorded_at_time` and `nearest_siri_vehicle_location__distance_from_siri_ride_stop_meters`. Delay = nearest GPS time − planned time. Don't fetch vehicle locations or recompute distances.

What fails: `siri_ride_stops` filtered by stop only (stop id or a lat/lon box) is 27–80 s **per day** at a busy stop and times out for 7+ days; `siri_ride_stops` has no `line_ref` filter.

**The whole country's past day (the nightly history, `StrideClient.positions_between`).** `siri_vehicle_locations/list` without `line_ref`, both `recorded_at_time` bounds a minute apart (up to 10 minutes at night) **and** `siri_rides__scheduled_start_time_from/to`. Measured 2026-12-22: 7,300-11,000 rows a minute in rush hour, four at once 8-11 s. A full answer (15,000 rows) is cut short: ask for less time, don't page. Don't use `siri_ride_stops` for this: its nearest-point fields are missing for whole days (below), while the raw positions are there. We work out the time at each stop ourselves (`history.py`): within a minute of Stride's for 98.5% of buses after the first stop. A whole day: 36 minutes, about 6 million positions.

**Nightly schedule download.** `gtfs_stops/list?date_from=D&date_to=D` (~30,000 stops, page by 15000). Same for `gtfs_routes`. `gtfs_ride_stops` **requires** `gtfs_ride_ids` or an `arrival_time_from/to` window: page through the day in short time windows. Key rows by `code` / `line_ref`, not Stride ids.

## Data quality

| You will see | Do |
|---|---|
| `nearest_siri_vehicle_location__*` null (no GPS near the stop; ~3% on a busy line, more elsewhere) | Exclude from on-time %, count separately |
| `nearest_siri_vehicle_location__*` null for a **whole day** of a line (2026-12: 10 of 31 days on line 40) | Stride's calculation is missing, not the GPS: `siri_vehicle_locations` has that day |
| `gtfs_ride_stop__arrival_time` null (ride not linked to GTFS) | Exclude |
| Nearest point far from the stop | Ignore > 200 m (a setting) |
| Absurd `recorded_at_time` (seen: year 2038) | Always bound time filters on both sides; drop points in the future |
| No rows on Saturday / at night | Normal: no service, not an error |
| Yesterday's SIRI not linked yet | It can take days, or never happen; raw positions are there at once |

## Errors and retries

| Response | Meaning | Do |
|---|---|---|
| Timeout / connect error / 502 / 503 / 504 | Transient | Retry ≤ 2 with backoff, then `UNAVAILABLE` |
| 500 with `statement timeout` | Query too wide | No retry. Narrow it (fewer ids, shorter window). In production → `UNAVAILABLE` |
| 500 with `maximum limit` | Our bug | No retry; fix `limit` |
| 200 `[]` | No data (or an ignored, misspelled filter) | Return empty; check the param name if unexpected |

Use a client timeout above the server's: 75 s read for `siri_*`, 15 s for small lookups.

## Test fixtures

Tests never call Stride. Record once:
1. Run the real query with a small `limit` and a narrow window.
2. Save the JSON under `services/transit/tests/fixtures/stride/<endpoint>__<what>.json`. Keep only the fields `stride.py` reads, trim to the rows the test needs, keep real ids and real UTC strings.
3. Note the exact request URL in a sibling `.url` file, so it can be re-recorded.
Mock at the HTTP layer (e.g. `respx`), not by patching `stride.py`'s functions, so the parsing is tested too.

## Common mistakes

- One `siri_ride_stops` query for a whole 30-day window (times out).
- Retrying a `statement timeout` 500 (each try costs another 60 s).
- `limit=-1` or `limit=50000` from the docs (500 error).
- Storing `gtfs_stops.id` as our stop id (changes daily).
- Hour/day type from the UTC timestamp (2–3 h off; Friday evening becomes Saturday).
- Taking an odd HTTP 500 without `timeout` in its text for a wide query: it passes within seconds, so try again after a pause.
- Waiting for `gtfs_ride_id` to match a live bus (null until tomorrow).
- Guessing a param name (`code` vs `codes`, `line_ref` vs `line_refs`): Stride ignores it and returns unfiltered rows.
