# Transfers (PR 1, transit) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** transit plans trips of up to 3 buses with walks between stops (`POST /v2/trip-plans`), says how much to trust each whole route, and checks a shown route live (`POST /v1/journey-checks`); MCP gets `plan_journey` and `check_journey`. v1 stays untouched.

**Architecture:** a new package `transit/journeys/`: the timetable kept in memory as numpy arrays per service date (built from the `gtfs` tables, swapped atomically on reload), a pure range-RAPTOR search, pure rules that pick options, a pure trust module (connection risk, route colour and its reason), and thin async parts that join them to Postgres, Stride, reliability, the REST API and MCP. Existing code is reused, not copied: `planner_live.with_live` for the first bus, `live.arrivals` for each leg's live state, `reliability.stored` / `ReliabilityService.get` for figures.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy async + psycopg, numpy (new dependency), pytest.

**Spec:** [docs/superpowers/specs/2026-12-09-transfers-design.md](../specs/2026-12-09-transfers-design.md) (section numbers below refer to it), with [docs/spec.md](../../spec.md) §2 colour table. Read both before starting.

## Global Constraints

- Every REST path starts with a version: `/v2/trip-plans`, `/v1/journey-checks`. Nouns, kebab-case. Errors are RFC 9457 problem+json with `code` `VALIDATION` / `NOT_FOUND` / `UNAVAILABLE` (CLAUDE.md).
- Write each endpoint's OpenAPI entry in `contracts/openapi/transit.json` before its handler, then regenerate with `uv run python -m transit.openapi ../../contracts/openapi/transit.json`; CI fails if stale.
- Only `stride.py` knows Stride; only `gtfs_feed.py` knows the GTFS file. Outside the `gtfs` schema a stop is its sign `code`, never GTFS `stop_id` (internal array indexes are fine inside `journeys/`).
- Every threshold is a setting (design §10): `journey_max_buses` 3, `transfer_walk_max_m` 400, `transfer_min_slack_minutes` 3, `transfer_prefer_slack_minutes` 5, `transfer_tight_minutes` 5, `direct_keep_minutes` 15, `walk_only_max_minutes` 10, `journey_memory_budget_mb` 600, `journey_reload_check_minutes` 10, `journey_fallback_ahead_minutes` 180; plus the existing `gps_fresh_minutes` 15, `gps_stale_minutes` 25, `on_time_pct_green` 70, `stop_radius_m` 500, `walk_detour_factor` 1.3, `walk_speed_kmh` 5, `max_options` 5, `plan_window_minutes` 60, `plan_horizon_days` 7, `reliability_colour_max_age_days` 7.
- Tests never call Stride, Nominatim or a real LLM (the autouse `_never_the_real_stride` fixture stays); use `tests/fixtures/` and the existing fakes (`NoLive`, `reliability_fakes.py`).
- `/v1/trip-plans`, MCP `plan_trip`, `planner.py`, `trip_candidates.py` are **not changed** in this PR.
- Walking = straight line × `walk_detour_factor` at `walk_speed_kmh`, minutes rounded up (reuse `planner.walk`, `planner.distance_m`).
- Times in answers are ISO with the `Asia/Jerusalem` offset (reuse `trip_candidates.TZ`, `instant`).
- Figures from reliability are usable when not older than `reliability_colour_max_age_days` (the same rule as arrivals' colour). *(The design says `stats_max_age_hours`; that setting is when a figure is recomputed, not when it stops being usable. Using the arrivals rule keeps a card and the arrivals screen from disagreeing. Reported to the user.)*
- Commits: the user commits by hand. "Commit" steps below mean: stop, list the files for the user, do not run git.

## Review Focus

1. **A change at a station whose platforms share one `code`**: the walk between platforms is their real distance, the change is found, and the answer never shows a 0 m walk between two different platforms (Task 1 test `test_platforms_of_one_station_are_a_real_walk`, Task 2 test `test_change_between_platforms`).
2. **A request near midnight** (23:30 depart): journeys may use the previous service date's `25:10` trips and the next date's early trips, in one search (Task 2 `test_search_across_midnight`).
3. **Origin and destination at the same point or 100 m apart**: no crash, no journey boarding and alighting at the same stop, `walk_suggested` true (Task 5 `test_same_point`).
4. **A loop line** (a stop twice in one pattern): boarding is always before alighting in the pattern, and the same stop is never both (Task 2 `test_loop_line`).
5. **A timetable reload during a search**: the running search finishes on its snapshot; the next request uses the new one; nothing reads half-built arrays (Task 5 `test_reload_swaps_atomically`).

---

### Task 1: The timetable in memory

**Files:**
- Modify: `services/transit/pyproject.toml` (add `numpy`), `uv.lock` (by `uv add numpy`), `src/transit/settings.py` (design §10 settings)
- Create: `src/transit/journeys/__init__.py`, `src/transit/journeys/timetable.py`
- Create fixture: `tests/fixtures/gtfs/journeys/` (agency, calendar, routes, stops, trips, stop_times), loaded through the real loader like `planner/`
- Modify: `tests/gtfs_helpers.py` (`JOURNEYS = …/fixtures/gtfs/journeys`), `tests/conftest.py`: `journeys_db` (the feed loaded like `planner_db`, today `JOURNEYS_TODAY = (2026, 12, 7)`, a Monday), `journeys_engine` (an async engine on it, disposed after), `settings` (`Settings()` with the test DB URL), and `day_tables` (Task 2: the built `Network` plus `[(day − 1, −86400), (day, 0), (day + 1, 86400)]` for a requested date, with a `plan_found(day_tables, *, depart=None, arrive_by=None, date=Mon 7 Dec, window_min=60, max_buses=3)` helper that builds access/egress from `network.near` around O and D at 500 m and calls `search`). `JOURNEYS_NOW = (2026, 12, 7, 7, 30)`.
- Test: `tests/test_journey_timetable.py`

**The fixture** (one feed for Tasks 1–7; coordinates on a line of longitude 34.80, latitudes chosen so the straight-line distances below hold). Stop names `O*` near the origin point `O = (32.000, 34.800)`, `D*` near the destination `D = (32.100, 34.800)`:

| What | Stops (code) | Lines (route short_name), weekday service 1 unless said |
|---|---|---|
| Direct | O1 (40001, 100 m from O) → D1 (40002, 100 m from D) | `10`: 08:10 → 08:50 |
| Change at the same stop | O1 → X1 (40010) ; X1 → D1 | `21`: 08:00 → 08:15 at X1 ; `22`: 08:20 → 08:30 |
| Change with a 300 m walk | O2 (40003, 200 m from O) → Y1 (40011) ; Y2 (40012, 300 m from Y1) → D1 | `31`: 08:05 → 08:15 ; `32`: 08:22 → 08:34 |
| Walk too long (500 m) | O1 → Z1 (40013) ; Z2 (40014, 500 m from Z1) → D1 | `41` 08:00 → 08:10 ; `42` 08:15 → 08:25 (never offered together) |
| Three buses | O1 → X1 → W1 (40015) → D2 (40004, 150 m from D) | `51` 07:50 → 08:00 X1 ; `52` 08:05 → 08:15 W1 ; `53` 08:20 → 08:35 D2 |
| Slack 2 min (below the 3 min minimum) | X1 → D1 | `61`: 08:17 → 08:29 (after `21` arrives 08:15: never used for that change) |
| Station platforms | P-a (stop_id 30, code 40020) and P-b (stop_id 31, same code 40020), 60 m apart | `71`: O1 08:00 → P-a 08:12 ; `72`: P-b 08:16 → D1 08:30 |
| Loop | O1 → L1 (40030) → O1 → D1 within one trip | `81`: 08:00, 08:05, 08:10, 08:40 |
| Past midnight | O1 → D1 | `91`: service 1, `24:40:00` → `25:05:00` |
| Weekdays only | — | Saturday has no service on any line; Friday (service 2) runs only `10` at 08:10 |
| Far stop | F1 (40099, 5 km from everything) | none |

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_journey_timetable.py  (async tests; journeys_db is the loaded fixture DB URL)
async def test_network_has_every_stop_and_footpaths(journeys_engine, settings):
    net = await build_network(journeys_engine, settings)
    assert {s.code for s in net.stops} >= {40001, 40002, 40010, 40011, 40012, 40020}
    y1, y2 = net.index_of_code(40011)[0], net.index_of_code(40012)[0]
    walk = dict(net.footpaths[y1])[y2]
    assert walk == walk_seconds(300, settings)  # ceil(300 * 1.3 / (5 km/h)) minutes, in seconds
    z1, z2 = net.index_of_code(40013)[0], net.index_of_code(40014)[0]
    assert z2 not in dict(net.footpaths[z1])  # 500 m > transfer_walk_max_m


async def test_platforms_of_one_station_are_a_real_walk(journeys_engine, settings):
    net = await build_network(journeys_engine, settings)
    a, b = net.index_of_code(40020)
    assert dict(net.footpaths[a])[b] == walk_seconds(60, settings)  # never 0


async def test_day_has_only_that_days_trips(journeys_engine, settings):
    net = await build_network(journeys_engine, settings)
    monday = await build_day(journeys_engine, net, date(2026, 12, 7))
    saturday = await build_day(journeys_engine, net, date(2026, 12, 12))
    friday = await build_day(journeys_engine, net, date(2026, 12, 11))
    assert {p.line.short_name for p in monday.patterns} >= {"10", "21", "22", "31", "91"}
    assert saturday.patterns == []
    assert {p.line.short_name for p in friday.patterns} == {"10"}


async def test_patterns_keep_stop_order_and_sorted_trips(journeys_engine, settings):
    net = await build_network(journeys_engine, settings)
    monday = await build_day(journeys_engine, net, date(2026, 12, 7))
    loop = next(p for p in monday.patterns if p.line.short_name == "81")
    assert [net.stops[i].code for i in loop.stops] == [40001, 40030, 40001, 40002]
    assert (np.diff(loop.dep[:, 0]) >= 0).all()  # trips sorted by first departure
    late = next(p for p in monday.patterns if p.line.short_name == "91")
    assert late.dep[0, 0] == 24 * 3600 + 40 * 60  # seconds after the service date's midnight
```

- [ ] **Step 2:** Run `uv run pytest tests/test_journey_timetable.py -v`. Expected: FAIL (`transit.journeys` not found).

- [ ] **Step 3: Implement `transit/journeys/timetable.py`**

```python
@dataclass(frozen=True)
class LineInfo:
    line_ref: int; agency_id: int; short_name: str

@dataclass(frozen=True)
class StopInfo:   # reuse trip_candidates.StopPoint's fields
    code: int; name_he: str; name_en: str | None; lat: float; lon: float

@dataclass(frozen=True)
class Network:    # date-independent
    stops: list[StopInfo]                       # index = internal stop number (one per GTFS stop_id)
    footpaths: list[list[tuple[int, int]]]      # stop -> [(other stop, walk seconds)], ≤ transfer_walk_max_m, excludes itself
    def index_of_code(self, code: int) -> list[int]: ...
    def near(self, lat: float, lon: float, radius_m: float) -> list[tuple[int, float]]: ...  # (stop, metres)

@dataclass(frozen=True)
class Pattern:    # trips of one route with the same stop sequence and pickup/drop-off flags
    line: LineInfo
    stops: np.ndarray            # int32 [n_stops], internal stop numbers, in order (may repeat: loops)
    pickup: np.ndarray           # bool [n_stops]  (pickup_type != 1)
    dropoff: np.ndarray          # bool [n_stops]  (drop_off_type != 1)
    trip_ids: list[str]          # sorted by first departure
    headsigns: list[str]
    arr: np.ndarray              # int32 [n_trips, n_stops], seconds after the service date's midnight
    dep: np.ndarray              # int32 [n_trips, n_stops]

@dataclass(frozen=True)
class DayTimetable:
    service_date: date
    patterns: list[Pattern]
    by_stop: list[list[tuple[int, int]]]  # stop -> [(pattern index, position in pattern)]
    def nbytes(self) -> int: ...          # arrays only, for the memory budget

async def build_network(engine: AsyncEngine, settings: Settings) -> Network
async def build_day(engine: AsyncEngine, network: Network, service_date: date) -> DayTimetable
def walk_seconds(distance_m: float, settings: Settings) -> int   # planner.walk(...).walk_min * 60
```

Approach: read rows with the async engine (one query per table, the day's active services by the `calendar` weekday flag and date range, as `trip_candidates` does); do the grouping and numpy work in `asyncio.to_thread`. Footpaths: a lat/lon grid of cell ≈ `transfer_walk_max_m`, checking the 9 neighbouring cells, distances with `planner.distance_m`.

- [ ] **Step 4:** Run the tests. Expected: PASS. Then `uv run ruff check . && uv run ruff format --check .` from the repo root.

- [ ] **Step 5: Real feed, by hand** (local `punto` DB, no network): a script in the scratchpad times `build_network` and `build_day` for today and reports `sum(nbytes)` for 9 dates. Gate: **≤ 30 s per date** and **≤ `journey_memory_budget_mb`** for 9 dates. Record the numbers in the design's "Measured" section (create it). If a gate fails: stop and report with the numbers.

- [ ] **Step 6: Commit** (list files for the user): `pyproject.toml`, `uv.lock`, `settings.py`, `journeys/`, the fixture, `gtfs_helpers.py`, `conftest.py`, the test.

---

### Task 2: The search (range RAPTOR), and the speed gate

**Files:**
- Create: `src/transit/journeys/raptor.py` (pure: no DB, no clock)
- Test: `tests/test_journey_search.py`

**Interfaces:**
- Consumes: Task 1's `Network`, `DayTimetable`, `Pattern`, `walk_seconds`.
- Produces:

```python
@dataclass(frozen=True)
class Access:       # walk between the origin/destination point and a stop
    stop: int; walk_s: int

@dataclass(frozen=True)
class Ride:
    day: DayTimetable; pattern: int; trip: int; board_pos: int; alight_pos: int
    offset_s: int   # added to the day's seconds to get seconds after the *request* date's midnight (-86400 for yesterday's trips)

@dataclass(frozen=True)
class Found:
    access: Access; rides: tuple[Ride, ...]; walks: tuple[int, ...]   # walks[i] = walk seconds between rides[i] and rides[i+1]
    egress: Access
    leave_s: int; arrive_s: int   # after the request date's midnight (door to door)

def search(
    network: Network,
    days: list[tuple[DayTimetable, int]],   # (timetable, offset_s): yesterday -86400, today 0, tomorrow +86400
    *, access: list[Access], egress: list[Access],
    t0_s: int, t1_s: int, time_type: Literal["depart_at", "arrive_by"],
    max_buses: int, min_slack_s: int,
) -> list[Found]
```

`depart_at`: every journey found when leaving at each departure time in `[t0_s, t1_s]` (range RAPTOR: departure times from the latest to the earliest, labels kept between them); `arrive_by`: the same backwards, arriving by `t1_s` and leaving no earlier than `t0_s`. Return **every** journey of each departure time, not only the overall Pareto set (design §3). A change needs `arrive + walk + min_slack_s ≤ depart` (walk 0 at the same stop). A ride may not board and alight at the same position, and boarding is before alighting. `pickup` / `dropoff` flags are respected.

- [ ] **Step 1: Write the failing tests** (on the fixture, Monday, `O`/`D` access from `network.near` with 500 m; the helper `plan_found(...)` builds access/egress and calls `search`)

```python
def lines(found: Found) -> list[str]: ...  # short names of its rides, in order


async def test_direct_and_changes_are_found(day_tables):
    found = plan_found(day_tables, depart="07:45", window_min=60, max_buses=3)
    got = {tuple(lines(f)) for f in found}
    assert (
        ("10",) in got and ("21", "22") in got and ("31", "32") in got and ("51", "52", "53") in got
    )


async def test_walk_longer_than_limit_is_not_a_change(day_tables):
    assert ("41", "42") not in {tuple(lines(f)) for f in plan_found(day_tables, depart="07:45")}


async def test_minimum_slack(day_tables):
    # 21 arrives X1 08:15; 61 leaves 08:17 (2 min < 3 min): never combined
    assert ("21", "61") not in {tuple(lines(f)) for f in plan_found(day_tables, depart="07:45")}


async def test_max_buses(day_tables):
    assert all(len(f.rides) <= 2 for f in plan_found(day_tables, depart="07:45", max_buses=2))


async def test_change_between_platforms(day_tables):
    f = next(f for f in plan_found(day_tables, depart="07:45") if lines(f) == ["71", "72"])
    assert f.walks == (walk_seconds(60, settings),)


async def test_loop_line(day_tables):
    for f in plan_found(day_tables, depart="07:45"):
        for r in f.rides:
            assert r.board_pos < r.alight_pos
            p = r.day.patterns[r.pattern]
            assert p.stops[r.board_pos] != p.stops[r.alight_pos]


async def test_search_across_midnight(
    day_tables,
):  # Monday 00:30 asks Sunday's 24:40 trip (seconds -86400)
    found = plan_found(day_tables, depart="00:30", date=date(2026, 12, 8), window_min=60)
    assert ["91"] in [lines(f) for f in found]


async def test_arrive_by(day_tables):
    found = plan_found(day_tables, arrive_by="08:35", window_min=60)
    assert all(f.arrive_s <= hms("08:35") for f in found) and ["21", "22"] in [
        lines(f) for f in found
    ]


async def test_saturday_is_empty(day_tables):
    assert plan_found(day_tables, depart="10:00", date=date(2026, 12, 12)) == []
```

- [ ] **Step 2:** Run. Expected: FAIL (`raptor` not found).
- [ ] **Step 3:** Implement `search` in `journeys/raptor.py`. Per round, keep for each stop the earliest arrival and a back-pointer; scan only patterns that serve a stop improved in the previous round (from `by_stop`); find the earliest catchable trip in a pattern with `np.searchsorted` on the column `dep[:, pos]`; then relax `network.footpaths` once per round. The `arrive_by` direction mirrors it (latest departure, `arr` instead of `dep`).
- [ ] **Step 4:** Run. Expected: PASS. Lint.
- [ ] **Step 5: The speed gate, real feed, by hand** (local DB, no network). A scratchpad script builds the network and today's (and yesterday's) day and times 20 searches: Azrieli (32.0745, 34.792) → Tel Aviv University (32.1133, 34.8044), Holon (32.0114, 34.7748) → Azrieli, Barkat (31.987, 34.927) → Shoham (31.998, 34.946), Be'er Sheva center (31.2430, 34.7930) → Haifa center (32.8150, 34.9900); weekday 08:00, 60 min window, 3 buses. Gate: **p95 < 1.0 s**. Record the numbers and the lines found in the design's "Measured" section. **If the gate fails: stop and report with the numbers** (design §3: the user chooses a shorter window, fewer rounds, or a compiled helper).
- [ ] **Step 6: Commit** (list files).

---

### Task 3: Journeys and the rules that pick them

**Files:**
- Create: `src/transit/journeys/choose.py` (pure)
- Test: `tests/test_journey_rules.py`

**Interfaces:**
- Consumes: Task 2's `Found`, `Ride`; `planner.Walk`, `planner.walk`, `planner.distance_m`, `planner.Sort`; `trip_candidates.StopPoint`, `Point`, `TimeType`, `instant`, `Live`.
- Produces:

```python
@dataclass(frozen=True)
class LegCall:
    stop: StopPoint; time: datetime; scheduled_time: datetime

@dataclass(frozen=True)
class Leg:
    line: LineInfo; headsign: str; trip_id: str; service_date: date
    board: LegCall; alight: LegCall
    trip_start: datetime          # the trip's first departure (for "should already be driving")
    live: Live | None = None      # set when times already include its delay

@dataclass(frozen=True)
class Connection:
    walk: Walk; slack_min: int
    fallback_min: int | None      # next departure of the next leg's line at its board stop after the planned one, minutes after it; None if none within journey_fallback_ahead_minutes

@dataclass(frozen=True)
class Journey:
    legs: tuple[Leg, ...]; connections: tuple[Connection, ...]
    access: Walk; egress: Walk
    leave_at: datetime; arrive_at: datetime; total_min: int; walk_m: int
    slower_than_walking: bool
    @property
    def id(self) -> str: ...      # "<trip_id>@<service_date>" of each leg joined by "+"

def to_journey(found: Found, network: Network, *, request_date: date, origin: Point, destination: Point,
               settings: Settings, walk_direct: Walk) -> Journey
def choose(journeys: list[Journey], *, time: datetime, time_type: TimeType, sort: Sort,
           settings: Settings, now: datetime) -> list[Journey]
```

Rules in the design §4 order: catchable (as `planner._catchable`, with `now`) → buffer before minutes (same line sequence, arrival within `transfer_prefer_slack_minutes`, larger smallest slack wins) → one per line sequence (`(agency_id, short_name)` per leg) → keep a direct trip arriving within `direct_keep_minutes` of the fastest → sort (`fastest`: earliest `arrive_at`, `arrive_by`: latest `leave_at`; then fewer buses; then less `walk_m`; then line names for stability. `least_walking`: least `walk_m`, then the fastest key) with every `slower_than_walking` journey after every other → top `max_options`. `fallback_min` comes from the same pattern's next trip (`dep[trip+1, board_pos]` of the next leg's pattern, and later patterns of the same line serving that stop), not from a new search.

- [ ] **Step 1: Failing tests** (plain lists of `Journey` built by a small factory `j(lines, leave, arrive, walk_m=…, slack=…, slower=False)`; plus two tests on the fixture through `to_journey`)

```python
def test_one_per_line_sequence(): ...          # two ("21","22") journeys → one kept, the better by sort
def test_buffer_before_minutes():              # same lines, arrive 08:30 slack 3 vs arrive 08:33 slack 9 → the slack-9 one
def test_buffer_rule_respects_its_limit():     # arrive 08:30 slack 3 vs 08:36 slack 9 (6 min > 5) → the 08:30 one
def test_direct_is_kept():                     # 5 journeys with changes faster, a direct 10 min slower → direct in the top 5
def test_direct_too_slow_is_not_forced():      # direct 20 min slower → not forced in
def test_slower_than_walking_goes_last():      # a slower-than-walking journey ranks after all others, still returned
def test_least_walking_sort(): ...
def test_arrive_by_sort(): ...
def test_not_catchable_dropped():              # leave_at before now → dropped
async def test_to_journey_on_fixture(...):     # ("31","32"): access walk to O2 = walk(200 m), connection walk = walk(300 m), slack = 08:22 − 08:15 − walk
async def test_fallback_minutes(...):          # ("21","22"): next 22 from X1 after 08:20 → fallback_min as in the fixture (add a second 22 trip at 08:32 → 12)
```

- [ ] **Step 2:** Run. FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run. PASS. Lint.
- [ ] **Step 5: Commit** (list files).

---

### Task 4: Trust: connection risk, the route's colour and its reason

**Files:**
- Create: `src/transit/journeys/trust.py` (pure)
- Test: `tests/test_journey_trust.py`

**Interfaces:**
- Consumes: `reliability.Figure` (`on_time_pct`, `median_delay_min`, `p90_delay_min`, `scope`), settings.
- Produces:

```python
type Risk = Literal["safe", "tight", "likely_miss", "unknown"]
type Basis = Literal["history", "default"]
type Source = Literal["live", "old_gps", "timetable"]
type Trust = Literal["green", "orange", "red"]
type ReasonKind = Literal["change_risk", "line_reliability", "first_bus_gps", "first_bus_missing",
                          "live_unavailable", "no_history"]

@dataclass(frozen=True)
class Reason:
    kind: ReasonKind
    stop_code: int | None = None; line: str | None = None
    slack_min: int | None = None; delay_min: int | None = None   # median or p90, whichever decided
    on_time_pct: int | None = None; gps_age_min: int | None = None

@dataclass(frozen=True)
class FirstBus:
    gps_age_min: int | None; started_min_ago: float; live_available: bool

@dataclass(frozen=True)
class ChangeFacts:
    slack_min: int; incoming_line: str; stop_code: int
    figure: Figure | None          # incoming line at its alighting stop; None = no usable figure
    live_broken: bool = False      # the incoming bus's live delay already ate the slack

@dataclass(frozen=True)
class LineFacts:
    line: str; stop_code: int; on_time_pct: int | None   # at its boarding stop; None = no usable figure

def source(gps_age_min: int | None, settings: Settings) -> Source
def connection_risk(c: ChangeFacts, settings: Settings) -> tuple[Risk, Basis]
def route_trust(first: FirstBus, lines: list[LineFacts], changes: list[ChangeFacts],
                settings: Settings) -> tuple[Trust, Reason | None]
```

`connection_risk`: `live_broken` or (figure and slack < median) → `likely_miss`; figure and slack < p90 → `tight`; figure → `safe`; no figure: slack < `transfer_tight_minutes` → `tight`, else `unknown`; basis `history` iff a figure was used. A figure with `scope None` counts as no figure.

`route_trust` (design §5 table), **the reason is the first that applies in this order**:
1. red: a change `likely_miss` → `change_risk`; first bus `started_min_ago > gps_stale_minutes` and `gps_age_min is None` and `live_available` → `first_bus_missing`.
2. orange: a change `tight` → `change_risk`; `not live_available` → `live_unavailable`; a change `unknown` or a line with `on_time_pct None` → `no_history`; a line `on_time_pct < on_time_pct_green` → `line_reliability`; first bus `gps_age_min` None or `> gps_fresh_minutes` → `first_bus_gps`.
3. green, reason None.

A later bus with no GPS never lowers the colour by itself (only `FirstBus` looks at GPS).

- [ ] **Step 1: Failing tests**: one test per table row and per reason, parametrised. Exact cases (fresh = 15, stale = 25, green = 70, tight default = 5):

```python
@pytest.mark.parametrize("slack,median,p90,expected", [
    (9, 2, 6, ("safe", "history")), (6, 2, 6, ("safe", "history")), (5, 2, 6, ("tight", "history")),
    (2, 2, 6, ("tight", "history")), (1, 2, 6, ("likely_miss", "history")),
    (4, None, None, ("tight", "default")), (5, None, None, ("unknown", "default")),
])
def test_connection_risk(...): ...
def test_live_broken_is_likely_miss(): ...
def test_green_needs_live_first_bus_good_lines_safe_changes(): ...
def test_direct_trip_green_and_orange(): ...                 # no changes: GPS 3 min + 80% → green; 72% vs 65% → orange, line_reliability
def test_later_bus_without_gps_stays_green(): ...           # only FirstBus matters for GPS
def test_unknown_is_orange_never_red(): ...
def test_live_unavailable_is_orange_not_red(): ...           # started 40 min ago, no GPS, live unavailable → orange, live_unavailable
def test_first_bus_missing_is_red(): ...                     # started 30 min ago, no GPS, live available → red
def test_reason_order(): ...                                 # tight change + old GPS → reason change_risk
def test_source(): ...                                       # 15 → live, 16 → old_gps, 25 → old_gps, 26 / None → timetable
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement. **Step 4:** PASS, lint. **Step 5: Commit** (list files).

---

### Task 5: The store, the plan, live first bus

**Files:**
- Create: `src/transit/journeys/store.py`, `src/transit/journeys/plan.py`
- Modify: `src/transit/main.py` (lifespan: `app.state.journeys = JourneyStore(engine, settings)`, `await …start()`, `await …aclose()` before the engine)
- Modify: `tests/conftest.py` (`journeys_client`: like `planner_client`, clock `JOURNEYS_NOW`, `NoLive` Stride, and `await app.state.journeys.build_now(today)` before yielding)
- Test: `tests/test_journey_store.py`, `tests/test_journey_plan.py`

**Interfaces:**
- Consumes: Tasks 1–4; `planner.PlanRequest`, `planner.walk`, `planner.distance_m`, `planner_live.with_live`, `planner_live.lookback_start`, `trip_candidates.Candidate`, `reliability.stored`, `reliability.select`, `reliability.day_type_of`, `problems.Problem`.
- Produces:

```python
class JourneyStore:
    def __init__(self, engine: AsyncEngine, settings: Settings) -> None
    async def start(self) -> None          # background: network + dates [today-1, today+plan_horizon_days]; then every journey_reload_check_minutes: rebuild all when gtfs.feed.loaded_at changed, add the new last date / drop the old first after midnight
    async def build_now(self, today: date) -> None   # tests and first start: build synchronously
    def snapshot(self) -> Snapshot | None  # one immutable (network, {date: DayTimetable}, loaded_at); swapped as a whole
    async def aclose(self) -> None

@dataclass(frozen=True)
class PlannedOption:
    journey: Journey
    risks: tuple[tuple[Risk, Basis], ...]   # one per connection
    trust: Trust; reason: Reason | None

@dataclass(frozen=True)
class JourneyPlan:
    options: list[PlannedOption]; walk_direct: Walk; walk_suggested: bool
    empty_reason: Literal["no_stops_near_origin", "no_stops_near_destination", "no_service", "no_route"] | None
    next_departure: PlannedOption | None

async def plan_journeys(store: JourneyStore, engine: AsyncEngine, req: PlanRequest, *,
                        settings: Settings, now: datetime, stride: StrideClient | None) -> JourneyPlan
```

`plan_journeys`: snapshot (None, or a needed date missing → `Problem("UNAVAILABLE", 503, "journey planner is loading the timetable")`); stops near each end from `network.near` (none → the `no_stops_*` reason); window as `planner.plan_trip` (incl. `lookback_start` when Stride is given); `search` → `to_journey` → `choose` on a first pass; **live first bus**: turn each chosen journey's first leg into a `Candidate`, call `with_live` once, drop journeys whose first bus has left, shift first-leg times by its delay, drop those whose first connection's slack is now below `transfer_min_slack_minutes`, `choose` again; **trust at plan time**: for each option read `stored(line_ref, code)` figures (usable by age, `select` for the day type and hour of that call) for each leg's boarding stop and each connection's incoming line at its alighting stop, then `connection_risk` / `route_trust` with `FirstBus(gps_age_min from live, started_min_ago from trip_start, live_available = stride answered)`. Empty after the window: search forward one service date at a time to `plan_horizon_days`, earliest-arrival only, first found = `next_departure` (`no_service`); none → `no_route`. `walk_suggested = walk_direct.walk_min ≤ walk_only_max_minutes`. **No `walk_faster`**.

- [ ] **Step 1: Failing tests**

```python
# test_journey_store.py
async def test_not_ready_is_unavailable(...):          # store never built → plan raises Problem UNAVAILABLE
async def test_builds_yesterday_to_horizon(...):       # after build_now(Mon 7 Dec): dates 6..14 Dec present
async def test_reload_swaps_atomically(...):           # snapshot taken, reload with the feed changed (load the tiny feed), old snapshot unchanged and usable, new snapshot() differs
async def test_new_day_drops_oldest(...):              # build_now(8 Dec) after 7 Dec: 6 Dec gone, 15 Dec present
# test_journey_plan.py  (journeys_client's store and engine, clock Mon 07:30)
async def test_plan_offers_direct_and_changes(...):    # depart 07:45: options include ("10",) and ("21","22"); ≤ 5; each has trust and reason fields
async def test_slower_than_walking_is_offered(...):    # O → a point 900 m away served by line 10 only: option present, slower_than_walking True, empty_reason None
async def test_walk_suggested(...):                    # O → a point 600 m away (walk 600 × 1.3 at 5 km/h = 10 min ≤ 10): walk_suggested True; options are still returned when a bus serves both ends
async def test_same_point(...):                        # origin == destination: no crash, no option boards and alights at one stop, walk_suggested True
async def test_saturday_no_service_next_departure(...):# Sat 10:00 → no_service, next_departure leaves Sunday 07:50 or later (first weekday trip)
async def test_no_route(...):                          # O → F1 (F1 is a stop, so not no_stops_near_destination, but no line serves it): no_route
async def test_no_stops_near_destination(...):       # O → a point 3 km from every stop: no_stops_near_destination
async def test_first_bus_gone_is_replaced(...):        # fake Stride (reuse test_planner_live helpers) says the 08:00 21 has left → ("21","22") uses a later 21 or is dropped
async def test_late_first_bus_breaks_change(...):      # fake Stride: 21 is 6 min late → ("21","22") (slack 5) dropped at plan time
async def test_trust_uses_stored_figures(...):         # insert stop_stats for line 21 at X1 with p90 10 min → ("21","22") change risk likely_miss/tight per table, trust follows
```

- [ ] **Step 2:** Run. FAIL. **Step 3:** Implement. **Step 4:** PASS, whole suite `uv run pytest`, lint. **Step 5: Commit** (list files).

---

### Task 6: `POST /v2/trip-plans`

**Files:**
- Modify: `contracts/openapi/transit.json` (entry first), `src/transit/api.py` (route), `tests/test_api_conventions.py` (accept `/v1/` and `/v2/`: every non-unversioned path matches `^/v\d+/`, and the problem+json check covers every versioned path)
- Create: `src/transit/journey_answers.py` (pydantic models + `trip_plan_v2(...)`), `tests/test_trip_plans_v2_api.py`

**Interfaces:**
- Consumes: Task 5's `plan_journeys`, `JourneyPlan`; `answers.TripPlanIn` (request body unchanged), `answers._plan_time`, `answers._point`, `answers.LineOut`, `answers.TripOut`, `answers.WalkOut`.
- Produces: models `LegOut` (`line`, `headsign`, `trip`, `board`, `alight` — the v1 `CallOut` fields `code, name_he, name_en, lat, lon, time, scheduled_time` without walking — plus `delay_min`, `gps_age_min`, `source`), `ConnectionOut` (`walk_m`, `walk_min`, `slack_min`, `risk`, `basis`, `fallback_min`), `ReasonOut` (Task 4 `Reason` fields), `JourneyOut` (`id`, `legs`, `connections`, `access_walk` / `egress_walk` as `WalkOut`, `leave_at`, `arrive_at`, `total_min`, `walk_m`, `buses`, `slower_than_walking`, `trust`, `trust_reason`), `TripPlanV2Out` (`options`, `walk_direct`, `walk_suggested`, `empty_reason`, `next_departure`); `async def trip_plan_v2(store, engine, settings, *, body: TripPlanIn, now, stride) -> TripPlanV2Out`.

- [ ] **Step 1: Contract entry** for `POST /v2/trip-plans` in `transit.json` (request `TripPlanIn`, 200 `TripPlanV2Out`, 422 / 503 problem responses as v1).
- [ ] **Step 2: Failing tests** (`journeys_client`):

```python
def test_v2_answer_shape(journeys_client):             # Mon 07:45 O → D: 200; options[0] has id, legs[*].board.code, connections (len = buses − 1), trust in {green,orange,red}, trust_reason
def test_v2_times_are_local_iso(journeys_client):      # leave_at ends with "+02:00"
def test_v2_validation(journeys_client):               # sort "x" → 422 VALIDATION; time beyond horizon → 422
def test_v2_unavailable_before_build(make_client, journeys_db):   # store not built → 503 UNAVAILABLE problem+json
def test_v1_unchanged(journeys_client):                # POST /v1/trip-plans still answers its old shape
def test_versioned_paths(...)                          # conventions test passes with /v2/
```

- [ ] **Step 3:** Run. FAIL. **Step 4:** Implement the route in `api.py` (`@router.post("/v2/trip-plans", response_model=TripPlanV2Out)` on a router whose prefix allows it — the existing router is mounted at `/v1`; add a second `APIRouter(prefix="/v2")` with the same `PROBLEM_RESPONSES`). **Step 5:** PASS; regenerate the contract and check `git diff`-free regeneration (run the openapi command twice: no change the second time). Lint.
- [ ] **Step 6: Commit** (list files).

---

### Task 7: `POST /v1/journey-checks`

**Files:**
- Modify: `contracts/openapi/transit.json` (entry first), `src/transit/api.py`
- Create: `src/transit/journeys/check.py`; models in `src/transit/journey_answers.py`
- Test: `tests/test_journey_checks_api.py`, with recorded Stride fixtures under `tests/fixtures/stride/` (follow the `stride-api` skill; reuse existing live fixtures where they fit the `live` feed, else fake `StrideClient` objects as `test_planner_live.py` does)

**Interfaces:**
- Consumes: `live.arrivals` (per leg: board code + line_ref → the bus with the leg's `trip_id` and `service_date`, or a `PassedBus`), `live.trip_stops` (scheduled board/alight times, `trip_start`), `reliability.stored` / `select`, `ReliabilityService.get` (only when `open`), Task 4.
- Produces:

```python
class LegRefIn(BaseModel):   # extra="forbid"
    trip_id: str; service_date: date; line_ref: int; board_code: int; alight_code: int
class JourneyCheckIn(BaseModel):
    legs: list[LegRefIn] = Field(min_length=1, max_length=3); open: bool = False
class LegCheckOut(BaseModel):
    minutes: int | None; eta: datetime | None; delay_min: int | None; gps_age_min: int | None
    source: Source; passed: Literal["no", "maybe", "yes"]
class JourneyCheckOut(BaseModel):
    legs: list[LegCheckOut]; connections: list[ConnectionOut]; trust: Trust; trust_reason: ReasonOut | None
    catchable: bool
async def check_journey(engine, stride, reliability, body: JourneyCheckIn, *, now, settings) -> JourneyCheckOut
```

Per leg: `arrivals` for its board stop and line (all legs in parallel with `asyncio.gather`); expected alight = scheduled alight + the bus's delay (0 when no live). Connection slack from expected times; `live_broken` when slack < 0; `fallback_min` from the next leg's arrivals list (the first bus after the planned trip). `catchable` false when the first bus has passed (`yes`) or any change is `live_broken`. `open`: call `reliability.get(incoming line_ref, alight_code)` for each connection (queues the computation; never awaited beyond the call). A trip id unknown → 404 `NOT_FOUND`; board or alight code not on that trip, or alight not after board → 422 `VALIDATION`.

- [ ] **Step 1: Contract entry** for `POST /v1/journey-checks`.
- [ ] **Step 2: Failing tests**

```python
def test_check_two_legs_live_first(...):        # live first bus GPS 3 min, second not started: source live / timetable; trust not lowered by leg 2's GPS
def test_live_delay_breaks_change(...):         # first bus 9 min late vs slack 5 → risk likely_miss, trust red, catchable False, fallback_min set
def test_passed_first_bus(...):                 # passed yes → catchable False
def test_live_unavailable(...):                 # Stride fails → every leg source timetable, trust at most orange, reason live_unavailable
def test_open_queues_reliability(...):          # open True → fake reliability service got (incoming line, alight code); open False → not called
def test_unknown_trip_404(...); def test_bad_stop_422(...); def test_four_legs_422(...)
```

- [ ] **Step 3:** FAIL. **Step 4:** Implement. **Step 5:** PASS, regenerate contract, lint, full `uv run pytest`. **Step 6: Commit** (list files).

---

### Task 8: MCP tools, real-feed check, docs

**Files:**
- Modify: `src/transit/mcp_server.py` (use the `add-mcp-tool` skill): `plan_journey` (same parameters as `plan_trip`, returns `TripPlanV2Out`) and `check_journey` (`legs`, `open` default False, returns `JourneyCheckOut`); `plan_trip` unchanged
- Modify: `tests/test_mcp.py` (tool list includes both; each answers on the fixture), any MCP tool-count assertion
- Modify: `docs/superpowers/specs/2026-12-09-transfers-design.md` ("Measured" section), `docs/spec.md` §4 tool table (two rows), `CLAUDE.md` only if a command changes (none expected)

- [ ] **Step 1: Failing tests**: `test_plan_journey_tool` (fixture, same assertions as `test_v2_answer_shape` through MCP), `test_check_journey_tool`, `test_tool_descriptions_say_numbers_come_from_fields` (descriptions name `trust`, `trust_reason`, `risk`, `fallback_min`).
- [ ] **Step 2:** FAIL. **Step 3:** Implement with the skill. **Step 4:** PASS, regenerate contract if MCP schemas are in it, lint, full suite.
- [ ] **Step 5: Real-feed check, by hand** (transit running locally on the real DB; Stride allowed here as in step 12's run, never in tests): `POST /v2/trip-plans` for Barkat → Shoham (the screenshot), Holon → Azrieli, Azrieli → Tel Aviv University (direct first), Be'er Sheva → Haifa, Azrieli → Tel Aviv University Saturday 10:00 (`no_service`); then `POST /v1/journey-checks` with `open: true` for one option with a change. Record lines, trust, reasons and times in the design's "Measured" section. Total plan time per request must stay inside the chat's 3 s live budget plus the search (target ≤ 4 s); if not, report.
- [ ] **Step 6: Commit** (list files). Then the final whole-branch review.
