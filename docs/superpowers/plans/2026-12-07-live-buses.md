# Live buses, ETA and colour Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `GET /v1/stops/{code}/arrivals?line=<line_ref>` returns the next 3 buses of a line at a stop with ETA, minutes and a green / orange / red colour from Stride's live positions, falling back to the timetable when Stride is slow or down.

**Architecture:** `stride.py` is the only Stride code: an `httpx` client with a time budget, one retry and a per-line stale-while-revalidate cache, returning our `LivePosition`s. `live.py` holds the colour rule, the position-on-trip / delay geometry (pure), ride matching and the arrivals query. `api.py` adds the endpoint; `main.py` owns the client's lifetime.

**Tech Stack:** FastAPI, httpx `AsyncClient`, respx, SQLAlchemy async `text()`, asyncio, pytest + anyio.

**Spec:** [docs/superpowers/specs/2026-12-07-live-buses-design.md](../specs/2026-12-07-live-buses-design.md); product spec [docs/spec.md](../../spec.md) §3, §4, §9, §10; skill [.claude/skills/stride-api/SKILL.md](../../../.claude/skills/stride-api/SKILL.md).

## Global Constraints

- Only `stride.py` knows Stride URLs and field names; it returns our own types (CLAUDE.md). Tests never call Stride: respx at the HTTP layer with saved/hand-made JSON.
- Stride datetimes are UTC; filters carry an offset (`+00:00`). Local time `Asia/Jerusalem` (`trip_candidates.TZ`, `instant`, `midnight`; `planner.service_windows`).
- Colour: red if no GPS or `gps_age_min > gps_stale_minutes` (25); else green if `gps_age_min ≤ gps_fresh_minutes` (15) and `on_time_pct ≥ on_time_pct_green` (70); else orange. `on_time_pct` is `None` until step 6.
- Settings (all in `settings.py`): `gps_fresh_minutes` 15, `gps_stale_minutes` 25, `stride_url` `https://open-bus-stride-api.hasadna.org.il`, `stride_user_agent` `Punto/0.1`, `stride_live_timeout_s` 12, `live_cache_seconds` 60, `live_stale_max_seconds` 300, `live_lookback_minutes` 30, `live_max_delay_minutes` 90, `arrivals_count` 3, `arrivals_ahead_minutes` 180.
- Stop identified by `code`; a line by `line_ref`. Boarding needs `pickup_type <> 1`; the stop's scheduled time is the boarding `departure_s`.
- Errors: `NOT_FOUND` 404, `VALIDATION` 422 via `transit.problems.Problem`; Stride problems never become an HTTP error on this endpoint.
- **Claude never runs `git`**; each task ends with a checkpoint for the user to commit.

## Review Focus

1. Stride returns points for a ride with a scheduled start that matches no trip in our timetable (a different day's ride, a line_ref change): ignored, no crash. *(Task 3)*
2. Two cards for the same line at once: one Stride fetch, not two. *(Task 2)*
3. A point recorded in the future (clock skew; seen in the probe) never yields a negative GPS age or green. *(Task 2)*
4. A stop code served by the line on two platforms (a station): calls at both count, no duplicates of one trip. *(Task 4)*
5. Stride down for minutes: the card keeps answering (timetable, red) without waiting 12 s each time. *(Task 2)*

## Fixture facts used by the tests (planner feed, step 4)

Stops: B1 `30002` (31.9991, 34.8), A2 `30003` (32.0441, 34.8), A1 `30001` (32.0036, 34.8), FAR `30005`. Line 2 = `line_ref` 102 (L2a B1 08:05 → A2 08:30; L2b B1 08:35 → A2 09:00; L2n B1 24:40 → A2 25:05; Sun–Thu). Line 6 = `line_ref` 106, **Fridays**: L6a B1 09:00 → A2 09:20 → A1 09:40 → FAR 09:50 (A2, A1 boardable). The midpoint of B1–A2 is lat 32.0216: L6a's scheduled time there is 09:10. Friday = 2026-12-11; 09:00 local = 07:00Z.

---

### Task 1: Colour rule, settings, docs

**Files:**
- Create: `services/transit/src/transit/live.py` (colour only in this task)
- Modify: `services/transit/src/transit/settings.py` (the settings above; comment on Stride's ~12 min delay and the 2 / 5 values for the Ministry feed)
- Modify: `docs/spec.md` §3 colour table (15 / 25 min + one sentence: Stride's live data is ~12 min behind; back to 2 / 5 with the Ministry real-time feed) and §9 ETA colour row (ages 10 / 20 / 30 min / none); `docs/workflow.md` step 5 "Done when" (same ages); `CLAUDE.md` intro sentence: timetable from the Ministry of Transport GTFS file, live and history from Stride
- Test: `services/transit/tests/test_live_colour.py`

**Interfaces:**
- Produces: `type Colour = Literal["green", "orange", "red"]`; `colour(gps_age_min: float | None, on_time_pct: float | None, *, fresh: float, stale: float, on_time_green: float) -> Colour`

- [ ] **Step 1: Write the failing test** (table-driven, spec §9)

```python
@pytest.mark.parametrize(
    ("age", "pct", "expected"),
    [
        (10, 80, "green"),
        (10, 50, "orange"),
        (10, None, "orange"),
        (20, 80, "orange"),
        (20, 50, "orange"),
        (20, None, "orange"),
        (30, 80, "red"),
        (30, 50, "red"),
        (30, None, "red"),
        (None, 80, "red"),
        (None, 50, "red"),
        (None, None, "red"),
        (15, 70, "green"),
        (16, 80, "orange"),
        (25, 80, "orange"),
        (26, 80, "red"),
    ],
)
def test_colour(age, pct, expected):
    assert colour(age, pct, fresh=15, stale=25, on_time_green=70) == expected


def test_settings_defaults():
    s = Settings(_env_file=None)
    assert (s.gps_fresh_minutes, s.gps_stale_minutes, s.stride_live_timeout_s) == (15, 25, 12)
```

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_live_colour.py -q --no-cov` → FAIL (`ModuleNotFoundError: transit.live`)
- [ ] **Step 3: Implement** `colour` and the settings; edit the docs.
- [ ] **Step 4: Run** the same → PASS; then the whole suite (`test_settings` may pin old values: update it to the new defaults).
- [ ] **Step 5: Checkpoint**: ruff; the user commits ("feat(transit): ETA colour rule fitted to Stride's delay").

---

### Task 2: Stride client (`stride.py`)

**Files:**
- Create: `services/transit/src/transit/stride.py`
- Create: `services/transit/tests/fixtures/stride/siri_vehicle_locations__line<line_ref>.json` + `.url` (recorded in Step 1, per the skill: one real request, a busy line, 10-min window, trimmed to the fields below, real ids and UTC strings)
- Modify: `services/transit/src/transit/main.py` (`app.state.stride = StrideClient.from_settings(settings)` in the lifespan; `await app.state.stride.aclose()` on shutdown)
- Test: `services/transit/tests/test_stride.py`

**Interfaces:**
- Produces:
  - `LivePosition(ride_id: int, scheduled_start: datetime, recorded_at: datetime, lat: float, lon: float)` (frozen; aware UTC datetimes)
  - `class StrideUnavailable(Exception)`
  - `class StrideClient`: `__init__(*, base_url: str, user_agent: str, timeout_s: float, cache_seconds: float, stale_max_seconds: float, lookback_minutes: float, clock: Callable[[], float] = time.monotonic, now: Callable[[], datetime] = <utc now>)`; `from_settings(settings) -> StrideClient`; `async aclose()`; `async live_positions(line_ref: int) -> list[LivePosition]` (raises `StrideUnavailable`); `async drain()` (await pending background refreshes; `aclose` uses it too)
- Fields read from Stride: `siri_ride__id`, `siri_ride__scheduled_start_time`, `recorded_at_time`, `lat`, `lon`. Request: `GET /siri_vehicle_locations/list` with `siri_routes__line_ref`, `recorded_at_time_from = now − lookback`, `recorded_at_time_to = now`, `order_by=recorded_at_time desc`, `limit=15000`.

- [ ] **Step 1: Record the fixture** (a scratch script, not committed; the only Stride call in this plan): a busy line (e.g. line 40, `line_ref` 2444) now − 10 min; save trimmed JSON + the exact URL. Note in the test file's docstring how many rows and distinct rides it has.

- [ ] **Step 2: Write the failing tests** (anyio; `FakeClock` with `.t` and a settable `now`; respx on `{base}/siri_vehicle_locations/list`)

| Test | Setup | Expected |
|---|---|---|
| `test_parses_recorded_fixture` | the recorded JSON | one `LivePosition` per distinct ride, each the newest point of its ride, aware UTC |
| `test_drops_future_and_garbage` | hand JSON: a point 5 min after `now`, one without `lat`, a valid one | only the valid one |
| `test_request_params` | inspect the respx call | the five params above, offsets `+00:00` |
| `test_retries_once_on_503` | side effect `[503, 200]` | positions; 2 calls |
| `test_statement_timeout_not_retried` | 500 with `"statement timeout"` in the body | `StrideUnavailable`; 1 call |
| `test_budget` | side effect `httpx.ReadTimeout` every time | `StrideUnavailable`; ≤ 2 calls |
| `test_cache_fresh` | two calls 30 s apart (clock) | 1 HTTP call |
| `test_stale_served_then_refreshed` | second call at +90 s, route now returns different data | returns the **old** positions at once; after `drain()` 2 HTTP calls and a third call returns the new ones |
| `test_failed_refresh_keeps_old` | at +90 s the route returns 503 twice | old positions returned; after `drain()` still old at +120 s |
| `test_too_stale_waits` | at +400 s | waits and returns the new positions |
| `test_concurrent_one_fetch` | `asyncio.gather` of two calls, cold | 1 HTTP call, both get the positions |
| `test_failure_remembered` | cold, 503 ×2 → `StrideUnavailable`; again at +30 s | still `StrideUnavailable`, no new HTTP call; at +61 s a new call |

- [ ] **Step 3: Run** `uv run --package transit pytest services/transit/tests/test_stride.py -q --no-cov` → FAIL (`ModuleNotFoundError: transit.stride`)
- [ ] **Step 4: Implement.** Budget: `asyncio.timeout(timeout_s)` around both attempts; retry only on `httpx.TimeoutException`, `httpx.ConnectError`, 502/503/504. Cache entry per line: `(fetched_at, positions | None, failed_at | None)`; an `asyncio.Lock` per line for waiting fetches; background refresh via `asyncio.create_task` kept in a set (at most one per line). Never log the response body.
- [ ] **Step 5: Run** → PASS; whole suite (the lifespan change must not break other tests).
- [ ] **Step 6: Checkpoint**: ruff; the user commits ("feat(transit): Stride live positions client").

---

### Task 3: Position on a trip, delay, matching

**Files:**
- Modify: `services/transit/src/transit/live.py`
- Create: `services/transit/tests/fixtures/gtfs/live/` (`agency.txt`, `routes.txt`, `stops.txt`, `calendar.txt`, `trips.txt`, `stop_times.txt`): **the real trip** of one ride in Task 2's recorded fixture, copied from the dev DB's loaded `gtfs` schema (its route, calendar, trip, stop times and stops; the same columns as `tiny/`), written by a scratch script
- Modify: `services/transit/tests/conftest.py` (`live_db`: `timetable_db` with the live feed loaded, `today` = the recording date)
- Test: `services/transit/tests/test_live_delay.py`

**Interfaces:**
- Consumes: Task 2's `LivePosition`; `trip_candidates.instant`, `midnight`, `TZ`, `Point`; `planner.distance_m` (not needed if the projection is done in the plane directly).
- Produces in `live.py`:
  - `TripStop(seq: int, code: int, lat: float, lon: float, arrival_s: int, departure_s: int, pickup_type: int)` (frozen)
  - `Located(segment: int, fraction: float, delay_s: float)`: `segment` = index `i` of the stop the bus has left (0-based into the trip's stops), `fraction` along stop `i` → `i+1`
  - `locate(stops: list[TripStop], service_date: date, pos: LivePosition) -> Located`: nearest segment by perpendicular distance in an equirectangular plane (cos of the segment's mean lat), fraction clamped to [0, 1]; scheduled time there `dep(i) + f × (arr(i+1) − dep(i))`; `delay = recorded_at − instant(service_date, that)`; at the first stop with `f = 0` and `recorded_at` before departure → delay 0
  - `next_stop_index(stops: list[TripStop], code: int, after: Located | None) -> int | None`: the first index with that `code` (boardable) at or after `after.segment + 1` (or any, if `after` is None); None = passed
  - `async trip_stops(conn, trip_id: str) -> list[TripStop]` (ordered by `seq`)
  - `async match_rides(conn, line_ref: int, positions: list[LivePosition], dates: list[date]) -> dict[tuple[str, date], LivePosition]`: key `(trip_id, service_date)`; a trip matches when its line is `line_ref`, its calendar runs that date and `instant(date, min departure_s) == scheduled_start`

- [ ] **Step 1: Build the live fixture** from the recording (scratch script reading the dev DB): pick a recorded ride; find its trip by `line_ref` + first departure = `siri_ride__scheduled_start_time`; write its rows. Record the trip id, service date, the ride's newest point and the expected delay (computed by hand with the formula above) in the test's comments.

- [ ] **Step 2: Write the failing tests**

Pure, on the planner fixture's L6a stops built by hand (`B1 09:00`, `A2 09:20`, `A1 09:40`, `FAR 09:50`, Friday):

```python
def test_mid_segment_delay():
    loc = locate(L6A, FRI, pos(lat=32.0216, recorded="2026-12-11T07:15:00Z"))
    assert (loc.segment, round(loc.fraction, 2), loc.delay_s) == (0, 0.5, 300)


def test_early_bus_negative_delay():
    assert locate(L6A, FRI, pos(lat=32.0216, recorded="2026-12-11T07:08:00Z")).delay_s == -120


def test_before_first_stop():
    assert locate(L6A, FRI, pos(lat=31.9980, recorded="2026-12-11T06:50:00Z")).delay_s == 0
    assert locate(L6A, FRI, pos(lat=31.9980, recorded="2026-12-11T07:03:00Z")).delay_s == 180


def test_after_last_stop_clamped():
    loc = locate(L6A, FRI, pos(lat=32.0, lon=34.81, recorded="2026-12-11T07:51:00Z"))
    assert loc.segment == 2 and loc.fraction == 1.0


def test_next_stop_index():
    assert next_stop_index(L6A, 30001, Located(0, 0.5, 300)) == 2  # A1 still ahead
    assert next_stop_index(L6A, 30003, Located(1, 0.2, 0)) is None  # A2 passed
    loop = [*L6A, TripStop(5, 30001, 32.0036, 34.8, 36600, 36600, 0)]  # A1 again
    assert next_stop_index(loop, 30001, Located(2, 0.5, 0)) == 4
```

DB, on `live_db` + the recorded JSON (parsed with Task 2's parser):

```python
async def test_saved_ride_matches_its_trip(conn):  # spec §9 "Live matching"
    matched = await match_rides(conn, LINE_REF, positions, [REC_DATE - timedelta(days=1), REC_DATE])
    assert (TRIP_ID, REC_DATE) in matched
    loc = locate(await trip_stops(conn, TRIP_ID), REC_DATE, matched[(TRIP_ID, REC_DATE)])
    assert loc.delay_s == pytest.approx(EXPECTED_DELAY_S, abs=30)


async def test_unknown_ride_ignored(conn):  # Review Focus 1
    stray = replace(
        positions[0], scheduled_start=positions[0].scheduled_start + timedelta(minutes=7)
    )
    assert await match_rides(conn, LINE_REF, [stray], [REC_DATE]) == {}
```

- [ ] **Step 3: Run** `uv run --package transit pytest services/transit/tests/test_live_delay.py -q --no-cov` → FAIL (`ImportError: locate`)
- [ ] **Step 4: Implement**; **Step 5: Run** → PASS; whole suite.
- [ ] **Step 6: Checkpoint**: ruff; the user commits ("feat(transit): live position on trip, delay, ride matching").

---

### Task 4: `GET /v1/stops/{code}/arrivals`

**Files:**
- Modify: `services/transit/src/transit/live.py` (`arrivals`)
- Modify: `services/transit/src/transit/api.py` (models + route)
- Modify: `contracts/openapi/transit.json` (regenerated)
- Modify: `docs/superpowers/specs/2026-12-07-live-buses-design.md` ("Measured and changed" after Step 6)
- Test: `services/transit/tests/test_arrivals_api.py`

**Interfaces:**
- Consumes: Tasks 1–3; `api.get_now`; `planner.service_windows`; `app.state.stride`.
- Produces in `live.py`:
  - `Bus(trip_id: str, service_date: date, scheduled_at: datetime, eta: datetime, minutes: int, delay_min: int | None, gps_age_min: int | None, on_time_pct: float | None, colour: Colour)`
  - `Arrivals(code: int, name_he: str, name_en: str | None, line_ref: int, short_name: str, headsign: str | None, live: Literal["ok", "unavailable"], buses: list[Bus])`
  - `async arrivals(engine: AsyncEngine, stride: StrideClient, *, code: int, line_ref: int, now: datetime, settings: Settings) -> Arrivals`: `Problem("NOT_FOUND", 404, …)` for an unknown code or a line with no boardable call there; scheduled calls in `[now − live_max_delay_minutes, now + arrivals_ahead_minutes]` over `service_windows`; one row per (trip, service date) (Review Focus 4: the first boardable call at that code); live delay for matched trips whose GPS age ≤ `gps_stale_minutes` and `|delay| ≤ live_max_delay_minutes`; drop passed (`eta < now` or `next_stop_index` None); sort by `eta`, first `arrivals_count`. points recorded after `now` are dropped here too; `gps_age_min = floor((now − recorded_at)/60)`, `delay_min = round(delay_s/60)`, `minutes = ceil((eta − now)/60)`. `headsign` from the first bus (None when no buses).
- Response JSON exactly as the design (`stop`, `line`, `live`, `as_of`, `buses[]`); `line` query param: `int`, required.

- [ ] **Step 1: Write the failing API tests** (planner fixture via a new `arrivals_client` fixture = `planner_db` client with one fixed-time holder set per test, used by **both** the `get_now` override and a replacement `app.state.stride = StrideClient(..., now=holder)`; otherwise the client's real clock drops the fixture's 2026-12-11 points as "future"; respx mock of `{stride_url}/siri_vehicle_locations/list` returning hand-made JSON in the recorded format; helper `ride(scheduled="2026-12-11T07:00:00+00:00", recorded=…, lat=…)`)

| Test | now (local) | Stride | Request | Expected |
|---|---|---|---|---|
| `test_live_bus` | Fri 09:25 | L6a at lat 32.0216, recorded 09:15 | stop 30001, line 106 | `live` ok; 1 bus: `scheduled_at` 09:40, `eta` 09:45, `minutes` 20, `delay_min` 5, `gps_age_min` 10, `on_time_pct` null, `orange`; trip `{"id": "L6a", "service_date": "2026-12-11"}` |
| `test_stale_gps_is_red` | Fri 09:25 | L6a recorded 08:59 (26 min) | same | `red`, `eta` = 09:40, `delay_min` null, `gps_age_min` null |
| `test_stride_down` | Fri 09:25 | 500 (not a timeout) | same | `live` unavailable; `red`, `eta` 09:40 |
| `test_no_positions_is_ok` | Fri 09:25 | `[]` | same | `live` ok; `red` |
| `test_passed_bus_skipped` | Fri 09:42 | L6a between A1 and FAR, recorded 09:41 | same | `buses == []` |
| `test_late_bus_still_shown` | Fri 10:15 | L6a at lat 32.0216, recorded 10:05 | same | `eta` 10:35, `delay_min` 55, `minutes` 20 |
| `test_timetable_only_order_and_count` | Mon 08:00 | `[]` | stop 30002, line 102 | buses L2a (08:05), L2b (08:35); both red; at most 3 |
| `test_crosses_midnight` | Mon 23:30 | `[]` | stop 30002, line 102 | L2n with `scheduled_at` `2026-12-08T00:40:00+02:00`, service date 2026-12-07 |
| `test_night_empty` | Tue 02:00 | `[]` | stop 30002, line 102 | `buses == []`, 200 |
| `test_future_point_not_green` | Fri 09:25 | L6a recorded 09:30 (future) | stop 30001, line 106 | `red` (point dropped) |
| `test_not_found` | | | stop 99999 line 102; stop 30004 line 102 (B2: line 2 never calls); stop 30004 line 101 (B2: line 1 only lets riders off) | `assert_problem(…, 404, "NOT_FOUND")` |
| `test_validation` | | | no `line`; `line=abc` | `assert_problem(…, 422, "VALIDATION")` |

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_arrivals_api.py -q --no-cov` → FAIL (404 for the route)
- [ ] **Step 3: Implement** `arrivals` and the route; regenerate the contract: `uv run --package transit python -m transit.openapi contracts/openapi/transit.json`
- [ ] **Step 4: Run** the whole suite + `uv run ruff check . && uv run ruff format --check .` → all pass (conventions test covers the new path)
- [ ] **Step 5: Real check by hand** (dev server, live Stride): a busy line at a busy stop on a weekday afternoon (e.g. line 40 near Azrieli). Record: cold and warm response times, GPS ages seen, colours, one ETA compared with reality if possible.
- [ ] **Step 6:** Write "Measured and changed" in the design doc.
- [ ] **Step 7: Checkpoint**: the user commits ("feat(transit): GET /v1/stops/{code}/arrivals").
