# Trip planner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `POST /v1/trip-plans` returns up to 5 direct bus options (one per line) between two points for a *leave at* or *arrive by* time, or says why there are none.

**Architecture:** `trip_candidates.py` holds the SQL: stops near a point, every (trip, boarding stop, alighting stop) that works in a time window, the next catchable departure, and "is a timetable loaded". `planner.py` holds the rules in plain Python (distance, walking, service days, catchable, one per line, sorts, not slower than walking) and `plan_trip()`, which runs query → rules → empty reason. `api.py` adds the endpoint.

**Tech Stack:** FastAPI, pydantic v2, SQLAlchemy async `text()` queries, Postgres, `zoneinfo`, pytest + anyio.

**Spec:** [docs/superpowers/specs/2026-12-07-trip-planner-design.md](../specs/2026-12-07-trip-planner-design.md); product spec [docs/spec.md](../../spec.md) §4, §5, §9.

## Global Constraints

- Route `POST /v1/trip-plans` on the existing `/v1` router (it already declares `PROBLEM_RESPONSES`); errors via `transit.problems.Problem`: `VALIDATION` 422, `UNAVAILABLE` 503.
- Local time zone `Asia/Jerusalem` everywhere; response times are ISO 8601 with that offset. A request `time` without an offset is local time.
- Distance (SQL and Python, same formula): equirectangular, `6_371_000 * sqrt(Δlat_rad² + (Δlon_rad · cos(lat1_rad))²)`.
- Walking: `walk_m = round(distance × walk_detour_factor)`; `walk_min = ceil(distance × walk_detour_factor / (walk_speed_kmh × 1000 / 60))` (from the unrounded distance). Settings: `walk_detour_factor` 1.3, `walk_speed_kmh` 5, `stop_radius_m` 500, `max_options` 5.
- New settings: `plan_window_minutes = 60`, `plan_horizon_days = 7`, `plan_past_minutes = 60`.
- `walk_radius_m`: integer 100–1500, default `stop_radius_m`. `time` within `[now − plan_past_minutes, now + plan_horizon_days]`.
- Stops are identified by `code` outside the `gtfs` schema (CLAUDE.md). All SQL takes bind parameters only.
- Boarding needs `pickup_type <> 1`, alighting needs `drop_off_type <> 1`, and the alighting `seq` > the boarding `seq`.
- Tests never call the network. **Claude never runs `git`**; each task ends with a checkpoint for the user to commit.

## Review Focus

1. Origin equal to destination: no crash; `options: []`, `walk_direct` 0/0, `empty_reason: "no_route"`. *(Task 3)*
2. A `time` in another offset (`…Z`) means the same instant as the local one. *(Task 3)*
3. A bus leaving exactly when the rider reaches the stop is catchable (`≤`, not `<`). *(Task 1)*
4. A trip going the other way (destination stop before origin stop) is never offered. *(Task 2)*
5. A stop where the bus doesn't let riders off (`drop_off_type = 1`) is never the alighting stop. *(Task 2)*

## The planner fixture (used by Tasks 2 and 3)

`services/transit/tests/fixtures/gtfs/planner/`: a hand-made feed with known answers. O = (32.0000, 34.8000), D = (32.0450, 34.8000), D2 = (32.0054, 34.8000). Walking from O, at 1.3 × 5 km/h:

| stop_id | code | at | from O | from D |
|---|---|---|---|---|
| 1 A1 | 30001 | 32.0036, 34.8000 | 400 m → 520 m, 7 min | |
| 2 B1 | 30002 | 31.9991, 34.8000 | 100 m → 130 m, 2 min | |
| 3 A2 | 30003 | 32.0441, 34.8000 | | 100 m → 130 m, 2 min |
| 4 B2 | 30004 | 32.0486, 34.8000 | | 400 m → 520 m, 7 min |
| 5 FAR | 30005 | 32.0000, 34.8074 | 698 m → 907 m, 11 min | |
| 6 X | 30006 | 32.1000, 34.9000 | | |
| 7 C | 30007 | 32.0054, 34.8000 (= D2) | 600 m | |
| 8 Y | 30008 | 32.1100, 34.9000 | | |

Walking straight: O→D 6,505 m / 79 min; O→D2 781 m / 10 min.

Files (header rows as in `tiny/`; `agency.txt` copied from `tiny/`; no `translations.txt`; every `stop_desc` = `רחוב: א עיר: תל אביב יפו רציף:  קומה: `; stop names: Hebrew placeholders of the builder's choice):

- `routes.txt` (agency 3, `route_type` 3): `101`→`1`, `111`→`1` (alternative of line 1), `102`→`2`, `103`→`3`, `104`→`4`, `105`→`5`.
- `calendar.txt`: service `1` Sun–Thu, service `2` Friday only; both `20261201`–`20270131`. Nothing on Saturday.
- `trips.txt` / `stop_times.txt` (first stop `pickup 0, drop_off 1`, last stop `pickup 1, drop_off 0`, unless noted). Headsign `North` unless noted:

| trip | route | service | stops and times |
|---|---|---|---|
| L1a | 101 | 1 | A1 08:10 → B2 08:20 |
| L1b | 101 | 1 | A1 08:40 → B2 08:50 |
| L1c | 101 | 1 | A1 08:15 → B2 08:25, **B2 `drop_off_type` 1** |
| L1x | 111 | 1 | A1 08:25 → B2 08:35 |
| L2a | 102 | 1 | B1 08:05 → A2 08:30 |
| L2b | 102 | 1 | B1 08:35 → A2 09:00 |
| L2n | 102 | 1 | B1 24:40:00 → A2 25:05:00 |
| L2r | 102 | 1 | A2 08:10 → B1 08:35 (headsign `South`, direction 1) |
| L2f | 102 | 2 | B1 10:00 → A2 10:25 |
| L3a | 103 | 1 | B1 08:05 → C 08:15 |
| L4a | 104 | 1 | FAR 08:15 → A2 08:30 |
| L5a | 105 | 1 | X 08:00 → Y 08:10 |

Dates: 2026-12-07 is a **Monday**; 2026-12-11 Friday, 2026-12-12 Saturday, 2026-12-13 Sunday. Loaded with `today=date(2026, 12, 7)`; the API tests fix `now = 2026-12-07T07:30+02:00`.

---

### Task 1: Planner rules (pure Python)

**Files:**
- Create: `services/transit/src/transit/planner.py` (rules only in this task)
- Create: `services/transit/src/transit/trip_candidates.py` (dataclasses only in this task)
- Modify: `services/transit/src/transit/settings.py` (the three new settings, under `# Planner`)
- Test: `services/transit/tests/test_planner_rules.py`

**Interfaces:**
- Produces in `trip_candidates.py`:
  - `StopPoint(code: int, name_he: str, name_en: str | None, lat: float, lon: float)` (frozen dataclass)
  - `Candidate(trip_id: str, service_date: date, line_ref: int, agency_id: int, short_name: str, headsign: str, board: StopPoint, board_s: int, alight: StopPoint, alight_s: int)` (frozen; `board_s` = boarding `departure_s`, `alight_s` = alighting `arrival_s`)
  - `ServiceWindow(service_date: date, s0: int, s1: int)` (frozen; inclusive seconds)
- Produces in `planner.py`:
  - `TZ = ZoneInfo("Asia/Jerusalem")`, `EARTH_RADIUS_M = 6_371_000`
  - `Point(lat: float, lon: float)`, `Walk(walk_m: int, walk_min: int)`, `WalkRule(detour_factor: float, speed_kmh: float)` (frozen)
  - `type TimeType = Literal["depart_at", "arrive_by"]`, `type Sort = Literal["fastest", "least_walking"]`
  - `Call(stop: StopPoint, time: datetime, walk: Walk)`; `Option(candidate: Candidate, board: Call, alight: Call, leave_at: datetime, arrive_at: datetime, total_min: int, walk_m: int)` (frozen)
  - `Choice(options: list[Option], any_catchable: bool)` (frozen)
  - `distance_m(a: Point, b: Point) -> float`
  - `walk(distance: float, rule: WalkRule) -> Walk`
  - `instant(service_date: date, seconds: int) -> datetime` (local midnight of the date + seconds, in `TZ`)
  - `service_windows(start: datetime, end: datetime) -> list[ServiceWindow]`: one per date from `date(start) − 1` to `date(end)` (local dates), `s0 = max(0, seconds of start after that date's midnight)`, `s1 = seconds of end after it`, kept when `s1 ≥ s0`; in date order
  - `to_option(c: Candidate, *, origin: Point, destination: Point, rule: WalkRule) -> Option`
  - `choose(candidates: list[Candidate], *, origin: Point, destination: Point, time: datetime, time_type: TimeType, sort: Sort, rule: WalkRule, walk_direct: Walk, max_options: int) -> Choice`

- [ ] **Step 1: Write the failing tests**

```python
O, D, D2 = Point(32.0, 34.8), Point(32.045, 34.8), Point(32.0054, 34.8)
RULE = WalkRule(1.3, 5)
MON = date(2026, 12, 7)


def at(h, m, d=MON):
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


def test_distance_and_walk():
    assert distance_m(O, Point(32.0036, 34.8)) == pytest.approx(400.3, abs=0.1)
    assert walk(distance_m(O, Point(32.0036, 34.8)), RULE) == Walk(520, 7)
    assert walk(distance_m(O, D), RULE) == Walk(6505, 79)
    assert walk(0, RULE) == Walk(0, 0)


def test_instant_past_midnight():
    assert instant(MON, 88800) == at(0, 40, date(2026, 12, 8))


def test_service_windows_cover_previous_day():
    assert service_windows(at(0, 30, date(2026, 12, 8)), at(1, 30, date(2026, 12, 8))) == [
        ServiceWindow(MON, 88200, 91800),
        ServiceWindow(date(2026, 12, 8), 1800, 5400),
    ]
```

`choose` tests build `Candidate`s with a helper `cand(trip, short_name, board_stop, board_hhmm, alight_stop, alight_hhmm, line_ref=…)` using the fixture's stop positions (A1, B1, A2, B2, FAR as `StopPoint`s):

- `test_one_option_per_line`: L1a (`1`, line_ref 101) and L1x (`1`, line_ref 111) and L2a (`2`) at `depart_at` 08:00, `fastest` → short names `["1", "2"]`, line 1's option is L1a; `leave_at == at(8, 3)`, `arrive_at == at(8, 27)`, `total_min == 24`, `walk_m == 1040`, `board.walk == Walk(520, 7)`.
- `test_catchable_boundary`: L2a (board 08:05, walk 2) at `depart_at` 08:03 is kept; at 08:04 it is dropped and `any_catchable` is False.
- `test_arrive_by_drops_late_arrival`: L2b (alight 09:00 + walk 2) at `arrive_by` 09:00 is dropped; L2a kept.
- `test_sorts`: L1a, L2a at `depart_at` 08:00: `fastest` → `["1", "2"]`, `least_walking` → `["2", "1"]`; L1b, L2a at `arrive_by` 09:00: `fastest` (latest `leave_at`) → `["1", "2"]`.
- `test_tie_breaks_on_walking`: L2a and L4a (FAR 08:15 → A2 08:30, walk 11 + 2) at `depart_at` 08:00 both arrive 08:32 → `["2", "4"]`.
- `test_slower_than_walking_dropped`: L3a-like candidate B1 08:05 → C (= D2) 08:15 to D2 at `depart_at` 08:00 with `walk_direct = Walk(781, 10)` → `options == []`, `any_catchable is True`.
- `test_top_n`: six lines → 5 options with `max_options=5`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --package transit pytest services/transit/tests/test_planner_rules.py -q --no-cov`
Expected: FAIL (`ModuleNotFoundError: transit.planner`)

- [ ] **Step 3: Implement the dataclasses, settings and rules**

`choose` order (design "Rules"): walk each candidate (`to_option`) → catchable (`depart_at`: `board.time ≥ time + board.walk_min`; `arrive_by`: `alight.time + alight.walk_min ≤ time`) → set `any_catchable` → best per line `(agency_id, short_name)` by the sort key → drop slower than walking (`depart_at`: `arrive_at > time + walk_direct.walk_min`; `arrive_by`: `leave_at < time − walk_direct.walk_min`) → sort → first `max_options`.
Sort keys: `fastest`/`depart_at` = `(arrive_at, walk_m, short_name)`; `fastest`/`arrive_by` = `(−leave_at, walk_m, short_name)`; `least_walking` = `(walk_m, <fastest key for the time type>)`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --package transit pytest services/transit/tests/test_planner_rules.py -q --no-cov`
Expected: PASS

- [ ] **Step 5: Checkpoint**: `uv run ruff check . && uv run ruff format --check .`; the user commits ("feat(transit): trip planner rules").

---

### Task 2: Planner fixture and candidate queries

**Files:**
- Create: `services/transit/tests/fixtures/gtfs/planner/` (`agency.txt`, `routes.txt`, `stops.txt`, `calendar.txt`, `trips.txt`, `stop_times.txt`, as in "The planner fixture")
- Modify: `services/transit/tests/gtfs_helpers.py` (`make_feed(..., source: Path = TINY)`, `PLANNER` path; docstring: the planner fixture)
- Modify: `services/transit/tests/conftest.py` (fixture `planner_db`: `timetable_db` with the planner feed loaded, `today=date(2026, 12, 7)`)
- Modify: `services/transit/src/transit/trip_candidates.py` (queries)
- Test: `services/transit/tests/test_trip_candidates.py`

**Interfaces:**
- Consumes: Task 1's `StopPoint`, `Candidate`, `ServiceWindow`; `planner.Point`, `WalkRule`, `service_windows`, `instant`, `TZ`.
- Produces in `trip_candidates.py` (all take an `AsyncConnection`):
  - `timetable_loaded(conn) -> bool` (a `gtfs.feed` row exists)
  - `count_stops_near(conn, point: Point, radius_m: float) -> int` (stop rows within the radius)
  - `find_candidates(conn, *, origin: Point, destination: Point, radius_m: float, windows: list[ServiceWindow], time_type: TimeType) -> list[Candidate]`: `depart_at` filters the boarding `departure_s` into each window, `arrive_by` the alighting `arrival_s`; only trips whose calendar is active on that window's date (date range + weekday flag)
  - `find_next_departure(conn, *, origin: Point, destination: Point, radius_m: float, after: datetime, until: datetime, rule: WalkRule) -> Candidate | None`: the earliest boarding instant ≥ `after` + that boarding stop's `walk_min` and ≤ `until`, across service dates `date(after) − 1 … date(until)`; one `LIMIT 1` query per date, and stop once the next date's midnight is later than the best hit

- [ ] **Step 1: Write the failing tests** (async, `pytestmark = pytest.mark.anyio`, `anyio_backend` = `"asyncio"`; a `conn` fixture from `make_engine(planner_db)`)

```python
async def test_timetable_loaded(conn): assert await timetable_loaded(conn) is True
# and on plain timetable_db: False

@pytest.mark.parametrize(("radius", "n"), [(300, 1), (500, 2), (800, 4)])
async def test_count_stops_near(conn, radius, n):
    assert await count_stops_near(conn, O, radius) == n

async def test_depart_at_window(conn):
    rows = await find_candidates(conn, origin=O, destination=D, radius_m=500,
        windows=service_windows(at(8, 25), at(9, 0)), time_type="depart_at")
    assert {r.trip_id for r in rows} == {"L1x", "L1b", "L2b"}

async def test_arrive_by_window(conn):
    rows = await find_candidates(..., windows=service_windows(at(8, 25), at(9, 0)), time_type="arrive_by")
    assert {r.trip_id for r in rows} == {"L1x", "L1b", "L2a", "L2b"}

async def test_candidate_fields(conn):
    [l1a] = [r for r in await find_candidates(..., windows=service_windows(at(8, 0), at(8, 10)),
             time_type="depart_at") if r.trip_id == "L1a"]
    assert (l1a.short_name, l1a.line_ref, l1a.agency_id, l1a.headsign) == ("1", 101, 3, "North")
    assert (l1a.board.code, l1a.board_s, l1a.alight.code, l1a.alight_s) == (30001, 29400, 30004, 30000)
    assert l1a.service_date == MON

async def test_no_reverse_trip_or_no_drop_off(conn):
    trips = {r.trip_id for r in await find_candidates(..., windows=service_windows(at(8, 0), at(9, 0)), time_type="depart_at")}
    assert "L2r" not in trips and "L1c" not in trips and "L3a" not in trips

async def test_previous_service_date(conn):
    [row] = await find_candidates(..., windows=service_windows(at(0, 30, TUE), at(1, 30, TUE)), time_type="depart_at")
    assert (row.trip_id, row.service_date, row.board_s) == ("L2n", MON, 88800)

async def test_calendar(conn):
    assert await find_candidates(..., windows=service_windows(at(9, 30, SAT), at(10, 30, SAT)), ...) == []
    assert {r.trip_id for r in await find_candidates(..., windows=service_windows(at(9, 30, FRI), at(10, 30, FRI)), ...)} == {"L2f"}

async def test_next_departure(conn):
    nxt = lambda after, o=O, r=500: find_next_departure(conn, origin=o, destination=D, radius_m=r,
        after=after, until=after + timedelta(days=7), rule=RULE)
    night = await nxt(at(23, 0))
    assert (night.trip_id, instant(night.service_date, night.board_s)) == ("L2n", at(0, 40, TUE))
    shabbat = await nxt(at(9, 30, SAT))
    assert (shabbat.trip_id, shabbat.service_date) == ("L2a", date(2026, 12, 13))
    assert (await nxt(at(8, 4), r=300)).trip_id == "L2b"   # L2a at 08:05 needs 08:06
    assert await nxt(at(8, 0), o=Point(32.1, 34.9)) is None  # X: no route to D
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --package transit pytest services/transit/tests/test_trip_candidates.py -q --no-cov`
Expected: FAIL (`ImportError: cannot import name 'find_candidates'`)

- [ ] **Step 3: Write the fixture, the helper change and the queries.** One SQL statement for `find_candidates`, with the windows passed as arrays (`unnest(:dates, :s0, :s1)`) or a `VALUES` list. Radius in SQL: lat/lon box prefilter (uses `ix_stops_lat_lon`) + the equirectangular distance ≤ radius. `CAST(:x AS float8)` on numeric binds (step 3 lesson: psycopg can't infer a NULL/ambiguous type).

- [ ] **Step 4: Run to verify they pass**, plus the whole suite (the `make_feed` change must not break step 2/3 tests).

Run: `uv run --package transit pytest -q`
Expected: all pass

- [ ] **Step 5: Checkpoint**: ruff; the user commits ("feat(transit): trip candidate queries and planner fixture").

---

### Task 3: `plan_trip` and `POST /v1/trip-plans`

**Files:**
- Modify: `services/transit/src/transit/planner.py` (`PlanRequest`, `TripPlan`, `plan_trip`)
- Modify: `services/transit/src/transit/api.py` (models, `get_now`, endpoint)
- Modify: `services/transit/tests/conftest.py` (fixture `planner_client`: TestClient on `planner_db`, `app.dependency_overrides[get_now] = lambda: NOW`)
- Modify: `contracts/openapi/transit.json` (regenerated)
- Test: `services/transit/tests/test_trip_plans_api.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces in `planner.py`:
  - `PlanRequest(origin: Point, destination: Point, time: datetime, time_type: TimeType, sort: Sort, walk_radius_m: int)` (frozen; `time` is aware)
  - `type EmptyReason = Literal["no_stops_near_origin", "no_stops_near_destination", "walk_faster", "no_service", "no_route"]`
  - `TripPlan(options: list[Option], walk_direct: Walk, empty_reason: EmptyReason | None, next_departure: Option | None)`
  - `async plan_trip(engine: AsyncEngine, req: PlanRequest, *, settings: Settings) -> TripPlan`: timetable not loaded → `Problem("UNAVAILABLE", 503, "timetable not loaded")`; then the empty reasons in the design's order; `next_departure` searched from `req.time` to `req.time + plan_horizon_days`
- Produces in `api.py`: `get_now() -> datetime` (aware, `TZ`); request/response models matching the design's JSON exactly (`extra="forbid"` on the request and its points; `walk_radius_m: int = Field(None, ge=100, le=1500)` defaulting to `settings.stop_radius_m`); time checks raise `Problem("VALIDATION", 422, …)` naming the allowed range; points outside Israel → `VALIDATION` (reuse step 3's bounds; make `stop_search._in_israel` public as `in_israel`).

- [ ] **Step 1: Write the failing API tests** (`plan(client, **body) -> dict` posts and asserts 200; `lines(body) = [o["line"]["short_name"] for o in body["options"]]`; `O`, `D`, `D2` as dicts)

| Test | Request | Expected |
|---|---|---|
| `test_direct` | O→D, `2026-12-07T08:00:00+02:00` | `lines == ["1", "2"]`; option 0: `board.code` 30001, `board.time` `…T08:10:00+02:00`, `board.walk_min` 7, `alight.code` 30004, `leave_at` `…T08:03:00+02:00`, `arrive_at` `…T08:27:00+02:00`, `total_min` 24, `walk_m` 1040, `trip == {"id": "L1a", "service_date": "2026-12-07"}`; `walk_direct == {"walk_m": 6505, "walk_min": 79}`; `empty_reason is None`, `next_departure is None` |
| `test_least_walking` | same + `sort: least_walking` | `["2", "1"]` |
| `test_arrive_by` | O→D, 09:00, `arrive_by` | `["1", "2"]`; line 1 trip `L1b`, `leave_at` `…T08:33:00+02:00`; line 2 trip `L2a` (L2b arrives 09:02) |
| `test_arrive_by_least_walking` | same + `least_walking` | `["2", "1"]` |
| `test_unreachable_bus_dropped` | O→D, 08:05 | `["1", "2"]`; line 1 trip `L1x` (`line_ref` 111), line 2 trip `L2b` |
| `test_walk_radius` | O→D, 08:00, `walk_radius_m` 300 / default / 800 | `["2"]` / `["1", "2"]` / `["1", "2", "4"]` |
| `test_past_midnight` | O→D, `2026-12-08T00:30:00+02:00` | `["2"]`, trip `{"id": "L2n", "service_date": "2026-12-07"}`, `board.time` `2026-12-08T00:40:00+02:00` |
| `test_no_service_night` | O→D, `2026-12-07T23:00:00+02:00` | `options == []`, `empty_reason == "no_service"`, `next_departure.board.time == "2026-12-08T00:40:00+02:00"`, `next_departure.line.short_name == "2"` |
| `test_no_service_shabbat` | O→D, `2026-12-12T09:30:00+02:00` | `no_service`; next departure `2026-12-13T08:05:00+02:00` (not Friday's L2f) |
| `test_all_uncatchable` | O→D, 08:34, `walk_radius_m` 300 | `no_service`; next departure trip `L2n` |
| `test_no_route` | origin `(32.1, 34.9)` → D, 08:00 | `no_route`, `next_departure is None` |
| `test_no_stops_near` | origin `(31.5, 35.0)`; then destination `(31.5, 35.0)` | `no_stops_near_origin`; `no_stops_near_destination` |
| `test_walk_faster` | O→D2, 08:00 | `options == []`, `walk_faster`, `walk_direct == {"walk_m": 781, "walk_min": 10}` |
| `test_same_point` | O→O, 08:00 | `options == []`, `no_route`, `walk_direct == {"walk_m": 0, "walk_min": 0}` |
| `test_default_time_is_now` | O→D, no `time` (now 07:30) | same `options` as `test_direct` |
| `test_naive_and_utc_time` | `2026-12-07T08:00:00` and `2026-12-07T06:00:00Z` | both equal `test_direct`'s body |
| `test_no_timetable` | `timetable_db` client, O→D | `assert_problem(r, 503, "UNAVAILABLE")` |
| `test_validation` (parametrized) | `sort: "slowest"`; `time_type: "leave"`; `walk_radius_m` 99 / 1501; extra field `sort_by`; no `destination`; origin `(10, 10)`; time `2026-12-14T07:31:00+02:00`; time `2026-12-07T06:29:00+02:00` | `assert_problem(r, 422, "VALIDATION")` |

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --package transit pytest services/transit/tests/test_trip_plans_api.py -q --no-cov`
Expected: FAIL (404 for `/v1/trip-plans`)

- [ ] **Step 3: Implement `plan_trip`, the models and the endpoint**; regenerate the contract: `uv run --package transit python -m transit.openapi contracts/openapi/transit.json`

- [ ] **Step 4: Run the whole suite, ruff, and check the contract is current**

Run: `uv run --package transit pytest -q && uv run ruff check . && uv run ruff format --check .`
Expected: all pass (the conventions test also covers the new path)

- [ ] **Step 5: Checkpoint**: the user commits ("feat(transit): POST /v1/trip-plans").

---

### Task 4: Real-feed check and docs

**Files:**
- Modify: `docs/superpowers/specs/2026-12-07-trip-planner-design.md` (a "Measured and changed" section)
- Modify: `docs/spec.md` §4 (one line on the `POST /v1/trip-plans` request: `walk_radius_m`, `walk_direct`, `empty_reason`, `next_departure`); `docs/workflow.md` step 3 (`/v1/stops/in?bbox=` → `/v1/stops?bbox=`) if still stale; §6 stops row (step 3's columns) if still stale

- [ ] **Step 1: Run the server on the dev DB** (`uv run --package transit transit`) and post, timing each (`curl -w '%{time_total}'`):
  - Azrieli (32.0745, 34.792) → Tel Aviv University (32.1133, 34.8044), next weekday 08:00: `depart_at` and `arrive_by`, both sorts.
  - Same, the coming Saturday 10:00 → expect `no_service` + a Saturday-evening or Sunday departure.
  - A pair under 1 km apart → expect `walk_faster` or fewer options.
- [ ] **Step 2:** Target < 300 ms per plan. If `arrive_by` is slow, check `EXPLAIN ANALYZE`; add a migration `005_stop_times_arrival.sql` with `(stop_id, arrival_s)` only if the plan shows it's needed, with a test like step 3's index tests.
- [ ] **Step 3:** Record timings, sample answers and any change in the design doc's "Measured and changed"; update the spec/workflow lines above.
- [ ] **Step 4: Checkpoint**: full suite + ruff + contract current; the user commits ("docs: trip planner measurements").
