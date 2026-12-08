# Step 6: reliability (design)

Workflow step 6 in [docs/workflow.md](../../workflow.md). Spec: FR4, [§3](../../spec.md#3-user-flow) ("Reliability (the edge)"), §4 (`/v1/reliability?line=&stop=`, `stop_reliability`), §6 (`stop_stats`), §9 ("Reliability"), §10 ("reliability < 1 s when stored", "unavailable → not available"). Builds on step 5's `stride.py` and arrivals.

## Intent

Tell the rider how far to trust a line **at their stop**: *"on time 62%, usually 3 min late"*, for the hour they will ride, and per hour. This is the product's edge, and it is what lets an arrival turn **green**.

## Facts (2026-12-08, live Stride; line 40 `line_ref` 2444 at stop code 21426, last 30 days)

| Query (skill recipe) | Time | Rows |
|---|---|---|
| `siri_stops/list?codes=21426` | 25.3 s | 1 (`id` 879) |
| `siri_rides/list` (line, 30 days) | 20.6 s | 1,770 |
| `siri_ride_stops/list` (stop + ≤ 300 ride ids; 6 batches, 4 parallel) | 11.9 s total, 4–8 s each | 1,588 |

- **~60 s in total**: the spec's "< 10 s the first time" can't be met by waiting.
- **Stride's planned time is often missing:** 748 of 1,588 rows (47%), whole days at a time, and some are off by exactly **+24 h**.
- **Our timetable can supply it.** The stop is a fixed 1,288 s after the trip's start on every trip of this line, and where Stride has a time, the median difference is 0. With it, 1,147 rows are usable instead of 683.
- GPS is also missing on some whole days; those rows can't be used. No usable point was farther than 101 m from the stop.
- Result for this line and stop: **19% within 5 min, median 10.9 min late**.
- **Enough data per hour:** with ≥ 20 buses per (day type, hour), Sun–Thu has 18 of 21 hours; **Fri 0 of 12 and Sat 0 of 6** (30 days hold only 4–5 of each). A line with one bus an hour will reach 20 in few hours even on weekdays.
- **A line's first stop gives false times** (line 40, stop 26682, 10 days, 311 usable): 49% look more than a minute early, with p5 = p25 = **−5.0 min**. A waiting bus's earliest report is picked as "nearest", so the value is not when it left.
- `stop_stats` exists (migration 001): `(line_ref, stop_id = stop code, hour, day_type, on_time_pct, median_delay_s, p90_delay_s, n_buses, computed_at)`.

## Decisions

- **B (user):** a request never waits for Stride. No stored result → answer `calculating` at once and compute in the background; stored results are served for a day, and an older one is served while it is recomputed.
- **Planned time from our timetable when Stride's is missing or impossible** *(my call, from the measurements; changes spec §3's data description)*.
- **Whole-day-type fallback (user):** when the rider's hour has fewer than 20 buses, show the figure for all hours of that day type ("on Fridays: …"), if that has ≥ 20. Without it, Fridays and Saturdays always say "not enough data".

## Goals

- `GET /v1/reliability?line=<line_ref>&stop=<code>[&at=<time>]`: the figure for the rider's hour, and every hour with data.
- Definitions (spec): over the last 30 full days, per hour + day type (Sun–Thu / Fri / Sat): **% of buses within 5 min** of schedule at the stop (early counts too), **median** and **90th-percentile** delay. Points > 200 m from the stop ignored. < 20 buses → "not enough data".
- Stored answer in < 1 s; first answer ready in about a minute.
- Arrivals (step 5) use the stored figure, so a fresh bus on a reliable line is **green**.

## Non-goals

Prewarming on trip plans; nightly precompute; reliability of other days than the last 30; weather or holiday adjustments; the MCP tool (step 8); the UI.

## Anti-goals

- A card that hangs for a minute, or an error because Stride is slow.
- A percentage from a handful of buses presented as fact.
- Hammering Stride: one computation per line + stop at a time, at most 2 at once, and not again for a day.
- Numbers poisoned by Stride's wrong planned times (a bus "24 h early").

## Design

### API

`line` = `line_ref`, `stop` = stop code (as arrivals); `at` = optional ISO time (no offset = local), default now: the moment the rider boards. Unknown stop or a line not boarding there → `NOT_FOUND`; bad values → `VALIDATION`.

```json
{
  "line": {"line_ref": 2444, "short_name": "40"},
  "stop": {"code": 21426, "name_he": "…", "name_en": "…"},
  "status": "ready",
  "retry_after_s": null,
  "computed_at": "2026-12-08T09:12:00+02:00",
  "window": {"from": "2026-11-08", "to": "2026-12-07"},
  "selected": {"day_type": "sun_thu", "hour": 17, "scope": "hour",
               "on_time_pct": 19, "median_delay_min": 11, "p90_delay_min": 24, "n_buses": 52},
  "hours": [ {"day_type": "sun_thu", "hour": 6, "on_time_pct": 71, "median_delay_min": 2,
              "p90_delay_min": 8, "n_buses": 41} ]
}
```

- `status`: `ready` | `calculating` (nothing stored yet; `retry_after_s` = 10) | `unavailable` (Stride failed and nothing stored).
- `selected`: the figure for `at`'s (day type, hour). `scope`: `hour` | `day_type` (the fallback) | `null` with `on_time_pct`, `median_delay_min`, `p90_delay_min` null = "not enough data" (`n_buses` still says how many).
- `hours`: only (day type, hour) cells with ≥ 20 buses, ordered.
- Percentages are whole numbers; delays whole minutes, negative = early.
- When not `ready`: `computed_at`, `window`, `selected` are null and `hours` is empty.

### Computing (`reliability.py`)

- **First stop of the line** *(my call, from the measurement)*: the figure is measured at the line's **second** stop instead (a moving bus there shows when it really left), and reported for the requested stop. "First stop" = the first call of the line's trips.
- **A trip calling twice at the same code** (loop lines): only the first boardable call counts. Per ride, the Stride row with the lowest `order`; our offset is that first call's *(my call)*.

- **Rows** from Stride (via `stride.py`), for the window **[today − 30 days, today)** local: per ride at the stop, the ride's scheduled start, Stride's planned arrival (may be null), the time and distance of the nearest GPS point.
- **Planned time** *(my call)*: Stride's `gtfs_ride_stop__arrival_time` if it is between 0 and 8 h (`live_ride_max_hours`) after the ride's scheduled start; otherwise ride start + the offset to this stop of our trips of this line with that same start time (median if several). Neither → the row is dropped.
- Drop rows with no GPS point or one > `gps_max_distance_m` (200) from the stop, and `|delay| > live_max_delay_minutes` (90).
- `delay = observed − planned`. **Day type and hour** from the planned arrival, local time.
- Per (day type, hour) and per day type: `n`, % with `|delay| ≤ on_time_window_minutes` (5), median, p90 (nearest-rank: the value at position ⌈0.9 n⌉).

### Storage: migration `005_reliability.sql`

- `stop_stats`: allow `hour = -1`, meaning the whole day type.
- New `stop_stats_runs (line_ref, stop_id, computed_at, window_from, window_to)`, primary key `(line_ref, stop_id)`: records that a pair was computed even when nothing was usable, so it isn't recomputed on every request.
- A computation replaces that pair's rows and its run row in one transaction. All cells with `n ≥ 1` are stored; the 20-bus rule is applied when reading (it stays a setting).

### Stride history (`stride.py`)

- `async stop_history(line_ref, stop_code, since, until) -> list[Passage]`, `Passage(scheduled_start, planned_arrival | None, observed_at | None, distance_m | None)`.
- The skill's three calls: stop id (kept in memory for the life of the process), ride ids for the line and window, then `siri_ride_stops` in batches of `reliability_batch_size` (**300**), `reliability_parallel` (**4**) at a time. Pages are followed if one comes back full (15,000).
- Each request: `reliability_stride_timeout_s` (**75**), one retry for transient errors, none for a statement timeout. Any failure fails the whole computation (no half-computed percentages).

### Background jobs (`reliability.py`, owned by the app like the Stride client)

- One job per (line, stop) at a time; at most `reliability_max_jobs` (**2**) running, others wait their turn.
- A job is bounded by `reliability_job_timeout_s` (**300**).
- A failed job is remembered `reliability_retry_minutes` (**5**): requests in that time get `unavailable` (or the old stored figure) without a new attempt.
- Fresh = run younger than `stats_max_age_hours` (**24**). Older → served as `ready` and a recompute starts. Jobs are lost on restart and start again on the next request. One server process (spec §7).

### Arrivals get `on_time_pct` (`live.py`)

For each bus: the stored figure for (line, code, day type and hour of its scheduled time), with the same hour → day-type fallback and 20-bus rule. Reading only: arrivals never starts a computation, and never waits. A figure computed more than `reliability_colour_max_age_days` (**7**) ago is not used: the bus stays orange rather than turning green on old data *(my call)*.

### Settings (new)

`reliability_batch_size` 300, `reliability_parallel` 4, `reliability_stride_timeout_s` 75, `reliability_max_jobs` 2, `reliability_job_timeout_s` 300, `reliability_retry_minutes` 5, `reliability_poll_seconds` 10, `reliability_colour_max_age_days` 7. Existing: `reliability_window_days` 30, `reliability_min_buses` 20, `on_time_window_minutes` 5, `gps_max_distance_m` 200, `stats_max_age_hours` 24.

### Files

`reliability.py` (new), `stride.py`, `live.py`, `api.py`, `main.py`, `models.py`, `settings.py`, migration `005`, contract; `docs/spec.md` §3 (planned time source, background computation, fallback), §6 (`stop_stats_runs`), §10 line.

## Tests (spec §9)

- **Saved Stride sample with a known answer:** 6 of 10 within 5 min → 60% (pure function; the 20 rule set to 10 for that test). < 20 → "not enough data". A point > 200 m ignored.
- Planned time: Stride's used when sane; +24 h replaced by ours; missing filled from ours; a start we don't know → dropped.
- Percentile and day-type/hour edges (Friday, Saturday, past midnight, early buses).
- **Stored result reused; older than 1 day recomputed** (served stale meanwhile).
- API: first call `calculating`, then `ready` once the job finishes; Stride failing → `unavailable`; nothing usable stored → `ready` with no data and no recompute; `NOT_FOUND`, `VALIDATION`.
- Jobs: one per pair, at most 2 at once, failure remembered.
- Stride client (respx): the three calls, batching, paging, no retry on statement timeout.
- Arrivals: a stored 80% figure makes a fresh bus green; no figure, or one older than 7 days → orange.
- First stop measured at the second stop; a loop's repeated stop counts once.
- Fixtures recorded once from Stride, trimmed, with `.url` files.

**Real check (by hand, recorded here afterwards):** two or three lines of different frequency; time to `ready`; sanity of the numbers.

## Left to the builder

Query layout, dataclass names, how jobs are tracked internally, log wording.

## Measured and changed (2026-12-08, live Stride, local Postgres)

| Line, stop | Ready after | Result (Sun–Thu 17:00) |
|---|---|---|
| 40 (2444), 21426 Menahem Begin/Allenby | 25 s | 0% on time, median 24 min late, p90 34 (63 buses). Over the day: 78% at 06:00, ~0–16% from 08:00 to 20:00, 41–48% late evening. 18 hours with data |
| 40, 26682 (its first stop, measured at the second) | 35 s | 96%, median 0, p90 3 (56 buses) |
| 6 (3575), 42867 Haifa (≈19 trips a day) | 20 s | 96% (whole weekdays, 175 buses: the fallback; only 2 hours reached 20) |

- Stored answers: 20–31 ms.
- Line 40 leaves its first stop on time and loses it on the road, so the near-zero downstream figures are consistent with the data, not a measuring fault; they were not compared with a real bus.
- Arrivals then showed the stored figure per bus (orange: 0% on time).

### Changed after the final review

- **Planned time on days Stride lacks it** comes from the other days of the window (median offset per start time), and from our timetable only when no day has it: ours starts today, and a timetable changed within the 30 days would have shifted old rides.
- **At most `reliability_max_pending` (10)** computations running or waiting; further pairs get `unavailable` instead of joining a queue an hour long.
- A job first re-reads the stored figures, so a request that looked just before one finished doesn't repeat it.
- A recompute with under `reliability_keep_share` (¼) of the previous buses (Stride lagging, an empty answer) keeps the old figures.
