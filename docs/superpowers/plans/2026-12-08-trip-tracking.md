# Trip Tracking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `GET /v1/trips/{id}/tracking` and `GET /v1/trips/{id}/shape`: the trip's road route and stops, and the bus on that route where it should be now.

**Architecture:** The nightly load also stores each bus trip's road shape. A pure module matches the stops to the shape and builds the line leg by leg; `tracking.py` turns "timetable time now − delay" into a leg and a fraction, and reads the point off that same line. Live rules are shared with arrivals.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy 2 async `text()`, psycopg 3, plain SQL migrations, pytest + respx. No new dependencies.

**Spec:** [docs/superpowers/specs/2026-12-08-trip-tracking-design.md](../specs/2026-12-08-trip-tracking-design.md)

## Global Constraints

- All commands run in `services/transit/`: `uv run pytest`. Lint from the repo root: `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`
- **No git commands** (user's rule): no commit steps; the user commits.
- Coverage stays at **100%**: `uv run pytest --cov=transit --cov-report=term-missing --cov-fail-under=100`.
- Only `gtfs_feed.py` knows the GTFS file format; only `stride.py` talks to Stride. Tests call neither.
- Errors are problem+json with `VALIDATION` / `NOT_FOUND` / `UNAVAILABLE`. Stride failing is never an error here.
- A missing or odd road route never breaks tracking or the nightly load.
- New setting `route_match_max_m = 100`. No other new settings.
- The bus is always on the line `/shape` returns.

## Review Focus

- A shape that runs the opposite way to the trip: expect straight lines, not a bus driving backwards (Task 2).
- Repeated shape points and two stops matched to the same point: expect no division by zero (Task 2).
- Two stops with no travel time between them: expect a position, no crash (Task 3).
- The timetable is reloaded while a line is cached: expect the new line (Task 4).
- A broken row in `shapes.txt`: expect it skipped and the load to succeed (Task 1).

---

### Task 1: Load the road shapes

**Files:**
- Create: `services/transit/src/transit/migrations/006_trip_shapes.sql`
- Modify: `src/transit/gtfs_feed.py` (`Feed.trips`, new `Feed.shapes`), `src/transit/timetable.py` (`TABLES`, `COLUMNS`, `_PRUNE`, `_build`), `src/transit/models.py`
- Test: `tests/gtfs_helpers.py`, `tests/conftest.py`, `tests/test_gtfs_feed.py`, `tests/test_timetable.py`, `tests/test_migrations.py`

**Interfaces:**
- Produces: table `gtfs.shapes(id TEXT, lats REAL[], lons REAL[])`; column `gtfs.trips.shape_id TEXT NULL`; `Feed.trips()` yields a 6th value `shape_id: str | None`; `Feed.shapes(ids: set[str]) -> Iterator[tuple[str, list[float], list[float]]]`.

- [ ] **Step 1: Let test feeds add files.** `make_feed` also writes `replace` entries whose file isn't in the source folder. Add `gtfs.shapes` to the `TRUNCATE` in `timetable_db`.

- [ ] **Step 2: Write the failing tests**

```python
# test_gtfs_feed.py
SHAPES = (
    "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
    "s1,32.08,34.795,3\n"
    "s1,32.07,34.79,1\n"  # out of order
    "s1,32.0745,34.792,2\n"
    "s1,oops,34.79,4\n"  # broken row
    "s2,32.0,34.8,1\n"  # one point is not a line
    "zz,32.0,34.8,1\nzz,32.1,34.9,2\n"  # not asked for
)


def test_shapes_sorted_and_forgiving(tmp_path):
    feed = Feed(make_feed(tmp_path, {"shapes.txt": SHAPES}))
    [(shape_id, lats, lons)] = list(feed.shapes({"s1", "s2"}))
    assert shape_id == "s1"
    assert lats == pytest.approx([32.07, 32.0745, 32.08], abs=1e-5)
    assert lons == pytest.approx([34.79, 34.792, 34.795], abs=1e-5)


def test_no_shapes_file(tmp_path):
    assert list(Feed(make_feed(tmp_path)).shapes({"s1"})) == []


# test_timetable.py: t1 uses s1, train trip t9 uses zz
def test_load_keeps_the_shapes_of_bus_trips(timetable_db, tmp_path):
    trips = tiny_text("trips.txt").replace("t1,North,0,,", "t1,North,0,s1,")
    trips = trips.replace("t9,Haifa,0,,", "t9,Haifa,0,zz,")
    feed = make_feed(tmp_path, {"trips.txt": trips, "shapes.txt": SHAPES})
    load(timetable_db, feed, today=TODAY)
    with psycopg.connect(plain_url(timetable_db)) as conn:
        assert conn.execute("select id, cardinality(lats) from gtfs.shapes").fetchall() == [
            ("s1", 3)
        ]
        rows = conn.execute("select id, shape_id from gtfs.trips order by id").fetchall()
    assert rows == [("t1", "s1"), ("t2", None), ("t3", None)]
```

In `test_migrations.py` add `"shapes"` to `GTFS`, `"006_trip_shapes"` to `ALL_VERSIONS`, and renumber the made-up migrations in the three tests from `006`/`007` to `007`/`008`. The existing `test_load_fixture` already covers a load without `shapes.txt`.

- [ ] **Step 3: Run to verify they fail**

Run: `uv run pytest tests/test_gtfs_feed.py tests/test_timetable.py tests/test_migrations.py -q`
Expected: FAIL (`Feed` has no `shapes`; no table `gtfs.shapes`).

- [ ] **Step 4: Implement**
  - Migration: create `gtfs.shapes` (`id TEXT NOT NULL`, `lats REAL[] NOT NULL`, `lons REAL[] NOT NULL`, `CONSTRAINT pk_shapes PRIMARY KEY (id)`); `ALTER TABLE gtfs.trips ADD COLUMN shape_id TEXT`.
  - Models: `GtfsShape` (`ARRAY(REAL)`), `GtfsTrip.shape_id: str | None`.
  - `Feed.shapes`: file optional. The real file has ~7 million rows, so collect per shape into `array.array` (sequence, lat, lon), not Python tuples; skip rows that don't parse; sort by sequence; drop shapes with fewer than 2 points. `trips()` returns `r.get("shape_id") or None` last.
  - Loader: add `shapes` to `TABLES` and `COLUMNS` (`id, lats, lons`); collect the kept trips' shape ids as `line_refs`/`trip_ids` are collected; copy shapes; add a `_PRUNE` statement deleting shapes no trip uses.

- [ ] **Step 5: Run to verify they pass**

Run: `uv run pytest tests/test_gtfs_feed.py tests/test_timetable.py tests/test_migrations.py tests/test_load_timetable.py -q`
Expected: PASS

---

### Task 2: Match stops to the road

**Files:**
- Create: `src/transit/route_line.py`
- Test: `tests/test_route_line.py`

**Interfaces:**
- Produces:

```python
type Point2 = tuple[float, float]  # (lat, lon)

@dataclass(frozen=True)
class RouteLine:
    points: list[Point2]
    stop_m: list[float]      # metres along `points` of each stop, never decreasing
    source: Literal["road", "mixed", "stops"]
    def along(self, leg: int, fraction: float) -> Point2: ...
        # the point `fraction` of the way from stop `leg` to stop `leg + 1`, on the line

def build_line(stops: list[Point2], shape: list[Point2] | None, *, max_m: float) -> RouteLine
```

- [ ] **Step 1: Write the failing tests** (`M` = about 111 m per 0.001° of latitude)

```python
from transit.route_line import build_line

A, B = (32.000, 34.800), (32.010, 34.800)
BEND = (32.005, 34.806)


def near(p, q):
    assert p == pytest.approx(q, abs=2e-4)


def line(stops, shape):
    return build_line(stops, shape, max_m=100)


def test_follows_the_bend():
    got = line([A, B], [A, BEND, B])
    assert got.source == "road"
    assert BEND in got.points
    near(got.along(0, 0.5), BEND)
    near(got.along(0, 0.0), A)
    near(got.along(0, 1.0), B)


def test_no_shape_is_straight():
    got = line([A, B], None)
    assert (got.source, got.points) == ("stops", [A, B])
    near(got.along(0, 0.5), (32.005, 34.800))


def test_stop_far_from_the_road_makes_its_legs_straight():
    far = (32.010, 34.830)  # ~2.8 km off
    c = (32.020, 34.800)
    got = line([A, far, c], [A, BEND, B, c])
    assert got.source == "stops"
    near(got.along(0, 1.0), far)
    d = (32.030, 34.800)
    assert line([A, c, far, d], [A, c, d]).source == "mixed"


def test_two_way_street_uses_the_side_the_stop_is_on():
    # Up the street and back down the same coordinates. Right-hand traffic: going
    # north a stop is on the east side, coming back south it is on the west side.
    top = (32.020, 34.800)
    start, back = (32.000, 34.800), (32.000, 34.8001)
    east, west = (32.010, 34.8002), (32.010, 34.7998)
    shape = [start, top, start]
    assert line([start, east, back], shape).stop_m[1] == pytest.approx(1112, abs=30)
    assert line([start, west, back], shape).stop_m[1] == pytest.approx(3336, abs=30)


def test_loop_ends_at_the_end():
    shape = [A, (32.000, 34.810), (32.010, 34.810), B, A]
    got = line([A, (32.010, 34.810), A], shape)
    assert got.stop_m[0] == 0
    assert got.stop_m[2] == pytest.approx(got.stop_m[1] + 2100, abs=100)


def test_shape_in_the_wrong_direction_is_not_followed():
    mid = (32.005, 34.800)
    got = line([A, mid, B], [B, mid, A])
    assert got.source != "road"
    assert got.stop_m == sorted(got.stop_m)


def test_repeated_points_and_stops_on_one_spot():
    got = line([A, A, B], [A, A, B, B])
    assert got.stop_m[:2] == [0, 0]
    near(got.along(0, 0.5), A)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_route_line.py -q`
Expected: FAIL, no module `transit.route_line`.

- [ ] **Step 3: Implement `build_line`**

Distances in metres on an equirectangular plane (as `live._project`).
- **Candidates per stop:** project onto shape segments within `max_m` (test the segment's bounding box first: up to ~150 stops × 4,800 segments). Group them into passes: a new pass starts after a segment that isn't near, or when the direction has turned more than 90° from the pass's first segment (so the way out and the way back are two passes even at a turnaround). One candidate per pass, the closest.
- **Cost of a candidate:** its distance, plus `LEFT_SIDE_M = 30` if the stop lies left of the direction of travel (Israel drives on the right; zero cross product = no penalty).
- **Choice:** dynamic programme over the whole trip. A stop may be left unmatched. Positions must not go back by more than `BACKTRACK_M = 20` (then clamp forward). Maximise stops matched, then minimise total cost, then take the earliest positions.
- **Build:** each stop's anchor is its matched point, else its own position. A leg is the shape slice between two matched anchors, else a straight segment between anchors. Drop consecutive duplicate points.
- `source`: all legs from the road `"road"`, none `"stops"`, otherwise `"mixed"`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest tests/test_route_line.py -q`
Expected: PASS

---

### Task 3: The tracking rules and endpoint

**Files:**
- Create: `src/transit/tracking.py`
- Modify: `src/transit/live.py` (extract `believed`), `src/transit/api.py`, `src/transit/settings.py` (`route_match_max_m: float = 100`), `src/transit/main.py`, `contracts/openapi/transit.json`
- Test: `tests/test_tracking_rules.py`, `tests/test_tracking_api.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: `build_line`, `RouteLine.along` (Task 2); `gtfs.shapes`, `gtfs.trips.shape_id` (Task 1); `match_rides`, `trip_stops`, `TripStop`, `Located`, `locate` (`live.py`); `instant`, `runs_on` (`trip_candidates.py`).
- Produces:

```python
# live.py: arrivals' checks in one place (age, not in the future, on route, delay limit)
def believed(stops: list[TripStop], service_date: date, position: LivePosition,
             now: datetime, settings: Settings) -> Located | None

# tracking.py
type State = Literal["not_started", "on_route", "finished"]
def place_at(stops: list[TripStop], seconds: float) -> tuple[int, float, State]  # (leg, fraction, state)
async def tracking(engine, stride, *, trip_id: str, service_date: date,
                   now: datetime, settings: Settings) -> Tracking
async def trip_line(engine, *, trip_id: str, settings: Settings) -> RouteLine  # NOT_FOUND if unknown
```

`Tracking` holds the response fields of the design (`bus.source`: `"live"` | `"estimated"`; `last_seen` with `lat`, `lon`, `at`).

- [ ] **Step 1: Write the failing rule tests**

```python
def stop(seq, arr, dep):
    return TripStop(seq, 1000 + seq, 32.0, 34.8, arr, dep, 0)


STOPS = [stop(1, 100, 100), stop(2, 200, 230), stop(3, 330, 330)]


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (50, (0, 0.0, "not_started")),
        (150, (0, 0.5, "on_route")),
        (215, (0, 1.0, "on_route")),  # waiting at stop 2
        (280, (1, 0.5, "on_route")),
        (330, (1, 1.0, "finished")),
        (999, (1, 1.0, "finished")),
    ],
)
def test_place_at(seconds, expected):
    assert place_at(STOPS, seconds) == expected


def test_no_travel_time_between_stops():
    stops = [stop(1, 100, 100), stop(2, 100, 100), stop(3, 200, 200)]
    assert place_at(stops, 100) == (1, 0.0, "on_route")
```

- [ ] **Step 2: Write the failing API tests** (`tests/test_tracking_api.py`; reuse `at`, `ride`, the `stride` fixture from `test_arrivals_api`)

Add fixture `road_client` in `conftest.py`: `arrivals_client` after reloading the planner feed with L6a given `shape_id` `s6` and a `shapes.txt`:
`(31.9991,34.8) (32.02,34.81) (32.0441,34.8) (32.02,34.8) (32.0036,34.8) (32.0,34.8074)`.

L6a, Friday 2026-12-11: B1 30002 09:00, A2 30003 09:20, A1 30001 09:40, FAR 30005 09:50. `URL = "/v1/trips/L6a/tracking?service_date=2026-12-11"`.

| Test | Given | Assert |
|---|---|---|
| `test_live_bus` | `ride("09:15")`, now 09:30 | `bus` = source `live`, state `on_route`, `delay_min` 5, `gps_age_min` 15, `last_seen` (32.0216, 34.8, 09:15), lat ≈ 32.033975; stops `expected_at` 09:05, 09:25, 09:45, 09:55; `passed` true, true, false, false; `line` = 106, `"6"`, `"Loop"`; `live` `ok` |
| `test_schedule_only_bus_is_estimated` | no rides, now 09:10 | source `estimated`, `delay_min`, `gps_age_min`, `last_seen` all null, position ≈ (32.0216, 34.8) |
| `test_bus_follows_the_road` | `road_client`, no rides, now 09:10 | position ≈ (32.0214, 34.8094), abs 5e-4 |
| `test_stride_down` | Stride 500, now 09:10 | 200, `live` `unavailable`, source `estimated` |
| `test_unbelievable_gps_ignored` (parametrised, one request each) | `ride("08:59")` (31 min old); `ride("09:15", lon=34.9)` (off route); now 09:30 | source `estimated` |
| `test_not_started_and_finished` | now 08:45, then 10:00 | `not_started` at (31.9991, 34.8), no stop passed; `finished` at (32.0, 34.8074), all passed |
| `test_after_midnight` | trip `L2n`, service_date 2026-12-07, now 2026-12-08 00:50 | state `on_route`, first stop passed, `scheduled_at` of the first is `2026-12-08T00:40` |
| `test_not_found` | `nope`; `L6a` on 2026-12-07; `L6a%00` | 404 `NOT_FOUND` each |
| `test_validation` | no `service_date`; `service_date=tomorrow` | 422 `VALIDATION` |
| `test_stride_only_asked_while_the_trip_could_run` | now 06:00; then 08:35 | call count 0 (`live` `ok`), then 1 |

- [ ] **Step 3: Run to verify they fail**

Run: `uv run pytest tests/test_tracking_rules.py tests/test_tracking_api.py -q`
Expected: FAIL, no module `transit.tracking`.

- [ ] **Step 4: Implement**
  - `live.believed`, and make `arrivals` use it. Existing arrivals tests must stay green.
  - `place_at` per the table.
  - `tracking`: trip query joins `routes` and `calendar` with `runs_on(CAST(:day AS date))`; an id containing NUL is `NOT_FOUND`. Ask Stride only from `first departure − live_lookback_minutes` to `last arrival + live_max_delay_minutes`; release the DB connection while it is asked. `seconds = (now − instant(day, 0)) − delay_s`. Per stop: `scheduled_at` = `instant(day, departure_s)` (arrival for the last), `expected_at` = that + `delay_s`, `passed` = `expected_at < now`. The bus's point is `trip_line(...).along(leg, fraction)`.
  - `trip_line`: shape from `gtfs.shapes` (or `None`), stop positions in order, `build_line(..., max_m=settings.route_match_max_m)`.
  - `api.py`: `GET /trips/{trip_id}/tracking` with `service_date: date` required, `responses=NOT_FOUND_RESPONSE`.

- [ ] **Step 5: Regenerate the contract and run**

Run: `uv run python -m transit.openapi ../../contracts/openapi/transit.json && uv run pytest -q`
Expected: PASS

---

### Task 4: The shape endpoint and the cache

**Files:**
- Modify: `src/transit/route_line.py` (`LineCache`), `src/transit/tracking.py`, `src/transit/api.py`, `src/transit/main.py`, `contracts/openapi/transit.json`, `docs/spec.md`
- Test: `tests/test_tracking_api.py`, `tests/test_route_line.py`

**Interfaces:**
- Produces: `LineCache(max_entries: int = 200)` with `async get(key: Hashable, build: Callable[[], RouteLine]) -> RouteLine` (builds in a thread; drops the least recently used); `app.state.route_lines`; `tracking(...)` and `trip_line(...)` take it as `lines: LineCache`. Key: `(feed loaded_at, trip_id)`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_cache_builds_once_and_forgets_the_oldest():
    built = []

    def make(name):
        def build():
            built.append(name)
            return build_line([A, B], None, max_m=100)

        return build

    cache = LineCache(max_entries=1)
    for name in ("x", "x", "y", "x"):
        await cache.get(name, make(name))
    assert built == ["x", "y", "x"]


def test_shape_endpoint(road_client):
    body = road_client.get("/v1/trips/L6a/shape").json()
    assert (body["trip"], body["source"]) == ({"id": "L6a"}, "road")
    assert [32.02, 34.81] in [[round(a, 4), round(b, 4)] for a, b in body["points"]]


def test_shape_without_a_road(arrivals_client):
    assert arrivals_client.get("/v1/trips/L6a/shape").json()["source"] == "stops"


def test_shape_unknown_trip(arrivals_client):
    assert_problem(arrivals_client.get("/v1/trips/nope/shape"), 404, "NOT_FOUND")
```

Also `test_reloaded_timetable_gives_the_new_line`: call `/shape` on the planner feed (`stops`), load the feed with the road shape into the same database, call again → `road`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_route_line.py tests/test_tracking_api.py -q`
Expected: FAIL, no `LineCache`, 404 on `/shape`.

- [ ] **Step 3: Implement** the cache, `GET /trips/{trip_id}/shape` (`{trip: {id}, source, points}`, coordinates rounded to 6 decimals), and use the cache from both endpoints.

- [ ] **Step 4: Update `docs/spec.md`**: §4 REST list (`/v1/trips/{id}/tracking?service_date=`, `/v1/trips/{id}/shape`), the `web` row (add the shape route), `bus_position(trip, service_date)`, §6 schedule row (`shapes` (id, lats, lons), `trips.shape_id`).

- [ ] **Step 5: Regenerate the contract, run everything**

Run: `uv run python -m transit.openapi ../../contracts/openapi/transit.json && uv run pytest -q --cov=transit --cov-report=term-missing --cov-fail-under=100`, then ruff from the repo root.
Expected: PASS at 100%, ruff clean.

---

### Task 5: Check on real data

**Files:**
- Modify: the design (add "Measured and changed")

- [ ] **Step 1:** `uv run python -m transit.migrate && uv run python -m transit.load_timetable --force` on the dev database, under `/usr/bin/time -v`. Record duration, peak memory, shape count, size of `gtfs.shapes`.
- [ ] **Step 2:** With a script in the scratchpad, run `build_line` for one trip of each of 500 random shapes plus the longest. Record: share of stops matched, share of lines that are `road` / `mixed` / `stops`, median and worst matching time, and any leg whose road length is over 5× its straight length and over 1 km (a likely wrong pass).
- [ ] **Step 3:** Start the server; call `/shape` and `/tracking` for a running line 40 trip. Check `bus` lies on the returned points and compare its position with arrivals for the same trip.
- [ ] **Step 4:** Write the results into the design. If a result contradicts the design (e.g. many stops unmatched at 100 m), report it to the user before changing a setting.
