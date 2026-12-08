# Reliability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `GET /v1/reliability?line=&stop=&at=` says how often a line is on time at a stop (per hour and day type, last 30 days), computed in the background from Stride, and arrivals use it so a fresh bus on a reliable line turns green.

**Architecture:** `stride.py` gains `stop_history` (the skill's three-call recipe). `reliability.py` holds the pure rules (planned time, filtering, statistics, hour → day-type fallback), the storage, and `ReliabilityService`, which runs one background job per (line, stop). `api.py` adds the endpoint; `live.py` reads stored figures.

**Tech Stack:** FastAPI, httpx, respx, SQLAlchemy async `text()`, asyncio, plain SQL migration, pytest + anyio.

**Spec:** [docs/superpowers/specs/2026-12-08-reliability-design.md](../specs/2026-12-08-reliability-design.md); product spec [docs/spec.md](../../spec.md) §3, §6, §9; skill [.claude/skills/stride-api/SKILL.md](../../../.claude/skills/stride-api/SKILL.md).

## Global Constraints

- Only `stride.py` knows Stride URLs and fields. Tests never call Stride (respx or a fake client).
- Local time `Asia/Jerusalem` (`trip_candidates.TZ`, `midnight`). Day types: `sun_thu`, `fri`, `sat` (`models.DAY_TYPES`); hour and day type come from the **planned arrival**.
- Window: the last `reliability_window_days` (30) full local days: `[midnight(today − 30), midnight(today))`.
- On time: `|delay| ≤ on_time_window_minutes` (5). `delay = observed − planned`, seconds, + late.
- Dropped rows: no GPS time, distance null or > `gps_max_distance_m` (200), `|delay| > live_max_delay_minutes` (90), no planned time.
- Fewer than `reliability_min_buses` (20) → not enough data (applied when reading; cells of any size are stored).
- New settings: `reliability_batch_size` 300, `reliability_parallel` 4, `reliability_stride_timeout_s` 75, `reliability_max_jobs` 2, `reliability_job_timeout_s` 300, `reliability_retry_minutes` 5, `reliability_poll_seconds` 10, `reliability_colour_max_age_days` 7.
- `line` = `line_ref`, `stop` = stop code; errors `NOT_FOUND` 404 / `VALIDATION` 422; Stride never causes an HTTP error.
- **Claude never runs `git`**; each task ends with a checkpoint for the user to commit.

## Review Focus

1. A ride whose start time isn't in our timetable and has no Stride planned time: dropped, no crash. *(Task 1)*
2. Two requests for the same line and stop at once: one job. *(Task 3)*
3. A pair with no usable rows: `ready` with "not enough data", not recomputed on every request. *(Task 3)*
4. The server stops while a job is running: shutdown is prompt, no error. *(Task 3)*
5. A recompute that fails keeps the old stored figures. *(Task 3)*

---

### Task 1: Rules, settings, migration

**Files:**
- Create: `services/transit/src/transit/reliability.py` (pure part), `services/transit/src/transit/migrations/005_reliability.sql`
- Modify: `settings.py`; `models.py` (`StopStat` hour check `BETWEEN -1 AND 23`; new `StopStatRun`); `stride.py` (add the `Passage` dataclass only)
- Modify: `tests/test_migrations.py` (temporary migrations renumbered 005/006 → 006/007), `tests/test_settings.py` if it needs it
- Test: `tests/test_reliability_rules.py`

**Interfaces:**
- In `stride.py`: `Passage(ride_id: int, order: int, scheduled_start: datetime, planned_arrival: datetime | None, observed_at: datetime | None, distance_m: float | None)` (frozen, aware datetimes)
- In `reliability.py`:
  - `TripCall(code: int, departure_s: int, pickup_type: int)` (frozen)
  - `measure_plan(trips: list[list[TripCall]], code: int) -> tuple[int, dict[int, int]]`: (code to measure at, offsets). If `code` is the most common first call of the trips, measure at the most common second call of those trips. Offsets: `first departure_s → median(departure_s of the trip's first boardable call at the measure code (else its first call) − first departure_s)`
  - `observations(passages: list[Passage], offsets: dict[int, int], *, max_ride_hours: float, max_distance_m: float, max_delay_minutes: float) -> list[tuple[datetime, int]]` (planned local, delay seconds): per `ride_id` only the lowest `order`; planned = Stride's if `0 ≤ planned − scheduled_start ≤ max_ride_hours`, else `scheduled_start + offsets[start]` where `start` is the local wall-clock seconds of `scheduled_start` (also tried + 86400)
  - `day_type_of(d: date) -> str`
  - `Cell(day_type: str, hour: int, on_time_pct: float, median_delay_s: int, p90_delay_s: int, n_buses: int)`; `hour = -1` is the whole day type
  - `aggregate(obs, *, on_time_window_minutes: float) -> list[Cell]` (p90 nearest-rank: `sorted[ceil(0.9 n) − 1]`; ordered by day type as in `DAY_TYPES`, then hour)
  - `Figure(day_type: str, hour: int, scope: Literal["hour", "day_type"] | None, on_time_pct: int | None, median_delay_min: int | None, p90_delay_min: int | None, n_buses: int)`
  - `select(cells, day_type, hour, *, min_buses: int) -> Figure`: the hour cell if `n ≥ min_buses`, else the `-1` cell if `n ≥ min_buses`, else scope None with `n_buses` of the hour cell (0 if none)

Migration:

```sql
ALTER TABLE stop_stats DROP CONSTRAINT ck_stop_stats_hour;
ALTER TABLE stop_stats ADD CONSTRAINT ck_stop_stats_hour CHECK (hour BETWEEN -1 AND 23);
CREATE TABLE stop_stats_runs (
    line_ref INTEGER NOT NULL,
    stop_id INTEGER NOT NULL,            -- the stop's sign code, as in stop_stats
    computed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    window_from DATE NOT NULL,
    window_to DATE NOT NULL,
    CONSTRAINT pk_stop_stats_runs PRIMARY KEY (line_ref, stop_id)
);
```

- [ ] **Step 1: Write the failing tests.** Helpers: `passage(day, start="09:00", delay_min=0, planned="stride"|None|"+24h", distance=30, gps=True, ride=n, order=2)` where planned = start + 1200 s and observed = planned + delay; `OFFSETS = {32400: 1200}`.

```python
# spec §9 "known answer": ten weekdays 2026-11-08..19 (Sun-Thu)
DELAYS = [0, 1, 2, -3, 4, 5, 8, 12, 20, -7]

def test_known_answer():
    rows = [passage(d, delay_min=m) for d, m in zip(WEEKDAYS, DELAYS)]
    rows += [passage(WEEKDAYS[0], distance=250), passage(WEEKDAYS[1], gps=False)]
    cells = aggregate(observations(rows, OFFSETS, ...), on_time_window_minutes=5)
    hour = Cell("sun_thu", 9, 60.0, 180, 720, 10)
    assert cells == [replace(hour, hour=-1), hour]

def test_planned_time_sources():       # sane Stride time used; None filled; +24 h replaced;
    ...                                 # unknown start and no Stride time → dropped
def test_only_first_visit_per_ride():  # same ride_id with order 2 and 9 → one observation (order 2)
def test_absurd_delay_dropped():       # delay 95 min
def test_distance_none_dropped():
def test_day_types_and_hours():        # 2026-11-13 → fri, 11-14 → sat, planned 00:10 → hour 0 of that date
def test_start_after_midnight_uses_next_day_seconds():  # offsets {88200: 600}, start 00:30
def test_select():
    cells = [Cell("fri", -1, 45.0, 400, 900, 24), Cell("fri", 9, 50.0, 300, 600, 6),
             Cell("sun_thu", 9, 61.6, 170, 700, 20)]
    assert select(cells, "sun_thu", 9, min_buses=20) == Figure("sun_thu", 9, "hour", 62, 3, 12, 20)
    assert select(cells, "fri", 9, min_buses=20) == Figure("fri", 9, "day_type", 45, 7, 15, 24)
    assert select(cells, "sat", 9, min_buses=20) == Figure("sat", 9, None, None, None, None, 0)
def test_measure_plan():
    trips = [[TripCall(1, 100, 0), TripCall(2, 400, 0), TripCall(3, 900, 1)]] * 3
    assert measure_plan(trips, 2) == (2, {100: 300})
    assert measure_plan(trips, 1) == (2, {100: 300})      # first stop → measured at the second
    loop = [[TripCall(9, 0, 0), TripCall(5, 100, 0), TripCall(6, 200, 0), TripCall(5, 300, 0)]]
    assert measure_plan(loop, 5) == (5, {0: 100})
```

Also `test_reliability_schema` in `test_migrations.py`: after `upgrade`, inserting `hour = -1` works and `stop_stats_runs` exists.

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_reliability_rules.py -q --no-cov` → FAIL (`ModuleNotFoundError: transit.reliability`)
- [ ] **Step 3: Implement** the dataclasses, functions, settings, migration and models.
- [ ] **Step 4: Run** the whole suite → PASS.
- [ ] **Step 5: Checkpoint**: ruff; the user commits ("feat(transit): reliability rules and schema").

---

### Task 2: Stride history (`stop_history`)

**Files:**
- Modify: `stride.py`
- Create: `tests/fixtures/stride/siri_ride_stops__line2444_stop21426.json` + `.url` (a few real rows, only the six fields below)
- Test: `tests/test_stride_history.py`

**Interfaces:**
- Consumes: `Passage`, `StrideClient`.
- Produces: `async StrideClient.stop_history(line_ref: int, stop_code: int, since: datetime, until: datetime) -> list[Passage]` (raises `StrideUnavailable`); new keyword arguments `history_timeout_s=75`, `batch_size=300`, `parallel=4`, set by `from_settings`.
- Requests: `GET /siri_stops/list?codes=<code>` (result cached per code for the process; empty → return `[]`); `GET /siri_rides/list?siri_route__line_refs=&scheduled_start_time_from=&scheduled_start_time_to=&order_by=id asc&limit=15000&offset=` (next page while a page is full); `GET /siri_ride_stops/list?siri_stop_ids=<id>&siri_ride_ids=<≤300 comma-separated>&limit=15000`, at most `parallel` at once.
- Fields read from `siri_ride_stops`: `siri_ride_id`, `order`, `siri_ride__scheduled_start_time`, `gtfs_ride_stop__arrival_time`, `nearest_siri_vehicle_location__recorded_at_time`, `nearest_siri_vehicle_location__distance_from_siri_ride_stop_meters`.
- Retry rule as live: once for timeout / connect error / 502 / 503 / 504; never for another status. Any failed request fails the call. A row without ride id, order or scheduled start is skipped; other missing fields become `None`.

- [ ] **Step 1: Record the fixture** (the only Stride call in this plan; scratch script): the three calls for line 2444 at stop 21426 over 2 days; keep about 6 rows including one with a null planned time.
- [ ] **Step 2: Write the failing tests** (respx on the three URLs):

| Test | Expected |
|---|---|
| `test_parses_recorded_rows` | one `Passage` per row; nulls become `None` |
| `test_the_three_requests` | the params above; offsets `+00:00` |
| `test_batches_of_batch_size` | `batch_size=2`, 5 ride ids → 3 `siri_ride_stops` calls covering all ids |
| `test_ride_pages_followed` | page limit patched to 2: a full page → a second request with `offset=2` |
| `test_parallel_bounded` | `parallel=2`, 6 batches, slow responses → never more than 2 in flight |
| `test_stop_id_asked_once` | two calls → one `siri_stops` request |
| `test_unknown_stop_is_empty` | `siri_stops` returns `[]` → `[]`, no other request |
| `test_statement_timeout_not_retried`, `test_retries_once_on_503` | as the names say; the first raises `StrideUnavailable` |

- [ ] **Step 3: Run** → FAIL (`AttributeError: stop_history`). **Step 4: Implement.** **Step 5: Run** whole suite → PASS.
- [ ] **Step 6: Checkpoint**: ruff; the user commits ("feat(transit): Stride ride history").

---

### Task 3: Storage and background jobs

**Files:**
- Modify: `reliability.py`, `main.py` (`app.state.reliability = ReliabilityService(engine, stride, settings)`; on shutdown `await app.state.reliability.aclose()` **before** closing Stride and the engine)
- Test: `tests/test_reliability_service.py` (anyio; `planner_db`; a fake Stride with `async stop_history` that records calls and can block on an `asyncio.Event` or raise)

**Interfaces:**
- Consumes: Task 1's functions; `stride.stop_history`.
- Produces:
  - `async stored(conn, line_ref: int, code: int) -> tuple[Run | None, list[Cell]]`; `Run(computed_at: datetime, window_from: date, window_to: date)`
  - `Report(status: Literal["ready", "calculating", "unavailable"], run: Run | None, cells: list[Cell])`
  - `ReliabilityService(engine, stride, settings, now: Callable[[], datetime] = <now in TZ>)` with `async get(line_ref, code) -> Report`, `async drain()`, `async aclose()` (cancels running jobs)
  - Rules: a run younger than `stats_max_age_hours` → `ready`; older → `ready` and start a job; none → `calculating` (job started) or `unavailable` if that pair failed within `reliability_retry_minutes`. One job per pair; `asyncio.Semaphore(reliability_max_jobs)`; `asyncio.timeout(reliability_job_timeout_s)` around a job. A job: load the line's trips (`list[list[TripCall]]`, ordered by seq), `measure_plan`, `stop_history` over the window, `observations`, `aggregate`, then delete + insert the pair's `stop_stats` and upsert its run row in one transaction. Any exception → remembered as failed, logged, nothing written.

- [ ] **Step 1: Write the failing tests** (line 106, stop 30003 = second stop of L6a, offset 1200 from 09:00; `now` = 2026-12-07 07:30; passages = Task 1's ten-weekday sample, `reliability_min_buses=10`)

| Test | Expected |
|---|---|
| `test_first_call_calculates_then_ready` | `calculating`; after `drain()`, `ready`, cells = known answer, run window 2026-11-07 → 2026-12-06 |
| `test_stored_result_reused` | second `get` → `ready`, still one Stride call |
| `test_older_than_a_day_recomputed` | `now` + 25 h → `ready` with old cells, a second Stride call; after `drain()` new `computed_at` |
| `test_failed_recompute_keeps_old` | recompute raises `StrideUnavailable` → still the old cells |
| `test_failure_is_unavailable_and_remembered` | raises → `unavailable`; again within 5 min no new call; at + 6 min a new call |
| `test_one_job_per_pair` | two `get`s while blocked → one call |
| `test_at_most_two_jobs` | three pairs, blocked → two calls started |
| `test_nothing_usable_is_ready_and_not_recomputed` | `[]` passages → `ready`, no cells, one call after two `get`s |
| `test_first_stop_measured_at_second` | stop 30002 → the fake receives code 30003 and rows are stored under 30002 |
| `test_aclose_cancels` | blocked job → `aclose()` returns within 1 s |

- [ ] **Step 2: Run** → FAIL (`ImportError: ReliabilityService`). **Step 3: Implement.** **Step 4: Run** whole suite → PASS.
- [ ] **Step 5: Checkpoint**: ruff; the user commits ("feat(transit): reliability jobs and storage").

---

### Task 4: Endpoint, green arrivals, docs, real check

**Files:**
- Modify: `api.py`, `live.py` (extract `async line_at_stop(conn, code, line_ref)` raising `NOT_FOUND`; fill `on_time_pct`), `tests/conftest.py` (`reliability_client`), `contracts/openapi/transit.json`, `docs/spec.md` (§3 planned time source + background computation + day-type fallback; §6 add `stop_stats_runs`), design doc ("Measured and changed")
- Test: `tests/test_reliability_api.py`, `tests/test_arrivals_api.py`

**Interfaces:**
- Consumes: `ReliabilityService`, `stored`, `select`, `day_type_of`.
- `GET /v1/reliability?line=&stop=&at=` → the design's JSON (`line`, `stop`, `status`, `retry_after_s`, `computed_at`, `window {from, to}`, `selected {day_type, hour, scope, on_time_pct, median_delay_min, p90_delay_min, n_buses}`, `hours[]`); `at` as the planner's `time` (naive = local), default `get_now()`; `line`/`stop` bounded like arrivals; 404 declared in the contract.
- Arrivals: `on_time_pct = select(cells, day_type_of(date), hour, min_buses).on_time_pct` from the bus's `scheduled_at` (local), only if `run.computed_at ≥ now − reliability_colour_max_age_days`; passed to `colour()`.

- [ ] **Step 1: Write the failing tests.** `reliability_client`: `planner_db` client, `reliability_min_buses=10`, a service with the fake Stride and fixed clock; wait for jobs with `client.portal.call(client.app.state.reliability.drain)`.

| Test | Expected |
|---|---|
| `test_calculating_then_ready` | first: `status` calculating, `retry_after_s` 10, `selected` null, `hours` `[]`; after drain with `at=2026-12-07T09:30`: `ready`, `selected` = `{"day_type": "sun_thu", "hour": 9, "scope": "hour", "on_time_pct": 60, "median_delay_min": 3, "p90_delay_min": 12, "n_buses": 10}`, one `hours` entry, `window` `{"from": "2026-11-07", "to": "2026-12-06"}` |
| `test_other_hour_falls_back_to_day_type` | `at` 14:00 Monday → `scope` day_type, 60 |
| `test_not_enough_data` | `at` Saturday → `scope` null, nulls, `n_buses` 0 |
| `test_unavailable` | fake raises → after drain `status` unavailable |
| `test_not_found` | stop 99999; line 102 at stop 30004 → 404 `NOT_FOUND` |
| `test_validation` | no `line`; no `stop`; `at=tomorrow`; `line=99999999999` → 422 |
| arrivals `test_reliable_line_turns_green` | stored run (`computed_at` = now) with Friday cells 80% → the live L6a bus at stop 30001 is `green`, `on_time_pct` 80 |
| arrivals `test_old_figure_is_not_green` | same with `computed_at` 8 days old → `orange`, `on_time_pct` null |
| arrivals `test_arrivals_never_computes` | no stored figure → `orange`; the fake Stride history was not called |

- [ ] **Step 2: Run** → FAIL (404 on `/v1/reliability`). **Step 3: Implement**; regenerate the contract.
- [ ] **Step 4: Run** the whole suite, ruff, format check → PASS.
- [ ] **Step 5: Real check by hand** (dev server, `uv run --package transit python -m transit.migrate` first): line 40 at stop 21426 and a less frequent line; time until `ready`; numbers against the design's measurement (19% / 11 min); its first stop; then arrivals show `on_time_pct`.
- [ ] **Step 6:** Record in the design doc's "Measured and changed"; update `docs/spec.md`.
- [ ] **Step 7: Checkpoint**: the user commits ("feat(transit): GET /v1/reliability and green arrivals").
