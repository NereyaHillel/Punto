# Real Walking Routes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every walk in a trip (between buses, to the first stop, from the last stop, walking the whole way) is measured and drawn along real streets from a self-hosted OSRM foot engine, with today's straight-line estimate as the fallback.

**Architecture:** `transit/walking.py` is the only OSRM client. A job (`transit.load_footpaths`) writes the real change distances into Postgres, stamped with the feed they were computed for; the journey store uses them only for that feed and keeps each footpath's distance beside its seconds so `choose.py`/`check.py` read the same number. The planner asks OSRM per plan for the first/last walks and the walk-only route. A new `/v1/walk-paths` endpoint gives the trip map each walk's real path. On the server, OSRM runs in Docker under systemd, rebuilt monthly by `deploy/walking-refresh.sh`.

**Tech Stack:** Python 3.14, FastAPI, httpx + respx, async SQLAlchemy, numpy; Next.js 16 / React 19 / Vitest; bash + systemd + Docker (`ghcr.io/project-osrm/osrm-backend`).

**Spec:** [docs/superpowers/specs/2026-12-12-walking-routes-design.md](../specs/2026-12-12-walking-routes-design.md) (and `docs/spec.md`, which Task 7 updates).

## Global Constraints

- Only `services/transit/src/transit/walking.py` knows OSRM (URL paths, query params, response fields). It returns our own types and owns timeouts.
- Tests never call OSRM: respx with saved answers in `services/transit/tests/fixtures/osrm/` (hand-written in OSRM v5 response shape; `deploy/test-walking-refresh.sh` can re-record them).
- When OSRM is down, slow or has no answer, walking falls back to today's estimate (`walk(distance × walk_detour_factor)` at `walk_speed_kmh`). Planning never fails because of walking.
- New settings (in `settings.py`, not constants): `osrm_url = "http://127.0.0.1:5000"`, `osrm_timeout_s = 2`, `osrm_max_snap_m = 75`, `osrm_max_table_points = 1000`, `transfer_walk_max_real_m = 600`, `walk_real_drop_factor = 1.5`, `walk_paths_max_m = 3000`, `walk_paths_cache_entries = 2000`, `walk_paths_cache_hours = 24`, `walking_dir = "/var/lib/punto/walking"`.
- Real minutes: `walk_from_distance(d, speed_kmh) = Walk(round(d), ceil(d / (speed_kmh*1000/60)))`: no detour factor. Seconds in the network = `walk_min * 60`, as `walk_seconds` does today.
- Every REST path under `/v1/`; errors problem+json with `VALIDATION` / `NOT_FOUND` / `UNAVAILABLE`; the OpenAPI entry is written before the handler and regenerated after (`uv run python -m transit.openapi ../../contracts/openapi/transit.json`).
- transit coverage stays 100% (`uv run pytest`); web: `npm run lint && npm run typecheck && npm test && npm run build`.
- The browser only calls web's `/api/v1/*`. Web computes nothing beyond picking which pairs to ask for.
- Never run `git`: commit steps list the files; the user commits.

## Review Focus

1. **A new feed with old footpath rows** (stop_ids renumbered): the store must use the estimate, never rows from another feed. Test in Task 3: `test_store_ignores_footpaths_of_another_feed`.
2. **OSRM slow (timeout) during a plan**: the plan still answers, with estimated walks, within the 2 s budget. Test in Task 4: `test_plan_falls_back_when_osrm_times_out`.
3. **A stop OSRM snaps far away** (fenced platform): not a "no route" drop of the change, but the estimate. Tests in Tasks 1 and 2: `test_table_far_snap_is_none`, `test_job_keeps_estimate_for_unanswered_pair`.
4. **Chosen stop (`stop_code`) farther than 1.5 × radius by real walk**: never dropped (the rider chose it). Test in Task 4: `test_chosen_stop_never_dropped`.
5. **`/v1/walk-paths` while OSRM is down, then up**: the straight answer isn't cached, the real route shows once OSRM is back. Test in Task 5: `test_straight_not_cached`.

---

### Task 1: The OSRM client (`walking.py`) and settings

**Files:**
- Create: `services/transit/src/transit/walking.py`
- Modify: `services/transit/src/transit/settings.py` (the new settings above, beside `walk_speed_kmh` / `transfer_walk_max_m`)
- Create: `services/transit/tests/fixtures/osrm/table__three_stops.json`, `table__far_snap.json`, `route__ok.json`, `route__no_route.json`
- Test: `services/transit/tests/test_walking.py`

**Interfaces:**
- Produces:
  - `class WalkingUnavailable(Exception)`
  - `@dataclass(frozen=True) class WalkRoute: distance_m: float; points: list[tuple[float, float]]` (`(lat, lon)`)
  - `class WalkingClient(*, base_url: str, timeout_s: float, max_snap_m: float, max_points: int)` with `from_settings(settings)`, `async aclose()`, `async table(sources: list[Point], destinations: list[Point]) -> list[list[float | None]]`, `async route(a: Point, b: Point) -> WalkRoute | None`
  - `walk_from_distance(distance_m: float, speed_kmh: float) -> Walk`

- [ ] **Step 1: Write the fixtures** in OSRM v5 shape: `table` → `{"code":"Ok","distances":[[...]],"sources":[{"location":[lon,lat],"distance":<snap m>}],"destinations":[...]}`; `route` → `{"code":"Ok","routes":[{"distance":812.4,"geometry":{"type":"LineString","coordinates":[[lon,lat],…]}}],"waypoints":[{"distance":3.1},{"distance":2.0}]}`; no route → HTTP 400 `{"code":"NoRoute"}`. `table__three_stops`: 1 source × 3 destinations, distances `[0, 412.0, null]`, snaps ≤ 5 m. `table__far_snap`: destination 2 snaps 120 m away.

- [ ] **Step 2: Write the failing tests** (respx on `Settings().osrm_url`):

```python
async def test_table_distances_include_snaps(): # [[0+snaps, 412+snaps, None]]
async def test_table_far_snap_is_none(): # destination snapped 120 m > 75 m -> None
async def test_table_splits_over_max_points(): # max_points=3, 2 sources x 4 dests -> several calls, merged in order
async def test_table_url_is_lon_lat_with_sources_and_destinations(): # /table/v1/foot/lon,lat;...?sources=0&destinations=1;2;3&annotations=distance
async def test_route_points_are_lat_lon(): # WalkRoute(distance_m=812.4+3.1+2.0, points[0] == (lat, lon))
async def test_route_no_route_is_none(): # 400 NoRoute -> None
@pytest.mark.parametrize("fail", [httpx.ReadTimeout("slow"), httpx.ConnectError("down"), 503, 400_invalid_query])
async def test_failures_raise_unavailable(fail): # -> WalkingUnavailable
def test_walk_from_distance(): assert walk_from_distance(412.0, 5) == Walk(412, 5)
```

- [ ] **Step 3: Run** `cd services/transit && uv run pytest tests/test_walking.py -v` — Expected: FAIL, `ModuleNotFoundError: transit.walking`.

- [ ] **Step 4: Implement `walking.py`.** Profile path `foot` (`/table/v1/foot/…`, `/route/v1/foot/…?overview=full&geometries=geojson`). A distance includes the snap distance at both ends. A snap over `max_snap_m` makes every distance of that point `None`; `route` returns `None` when either waypoint snaps too far. `table` chunks sources and destinations so each call has at most `max_points` coordinates. Any 400 other than `NoRoute`, any 5xx, timeout or connect error → `WalkingUnavailable`. Module docstring: "The only code that knows OSRM", like `nominatim.py`.

- [ ] **Step 5: Run** the same command — Expected: PASS. Then `uv run pytest tests/test_settings.py -v` — PASS.

- [ ] **Step 6: Commit** (the user): `walking.py`, `settings.py`, `tests/test_walking.py`, `tests/fixtures/osrm/*` — `feat: add the OSRM walking client`.

---

### Task 2: Real change distances in Postgres (`load_footpaths`)

**Files:**
- Create: `services/transit/src/transit/migrations/008_walking.sql`
- Create: `services/transit/src/transit/load_footpaths.py`
- Modify: `services/transit/src/transit/journeys/timetable.py` (extract the grid from `_footpaths`)
- Test: `services/transit/tests/test_load_footpaths.py`, `tests/test_migrations.py` (the new schema)

**Interfaces:**
- Consumes: `WalkingClient.table`, `WalkingUnavailable` (Task 1).
- Produces:
  - Tables `walking.footpaths(from_stop integer, to_stop integer, distance_m integer NOT NULL, real boolean NOT NULL, PRIMARY KEY (from_stop, to_stop))` and `walking.footpaths_run(feed_loaded_at timestamptz NOT NULL, computed_at timestamptz NOT NULL, osrm_build text)` (one row).
  - In `timetable.py`: `near_cells(lats, lons, radius_m) -> Iterator[tuple[np.ndarray, np.ndarray]]` — per grid cell `(members, members_of_the_cell_and_its_8_neighbours)`; `_footpaths` is rewritten on top of it with unchanged results.
  - `async compute_footpaths(engine, walking, settings, *, force: bool = False, build: str | None) -> Literal["written", "skipped"]`, raising `WalkingUnavailable`.
  - `main(argv=None) -> int`: `python -m transit.load_footpaths [--force]`; exit 0 written or skipped, 1 on `WalkingUnavailable` or failure (old rows stay).
  - `current_build(walking_dir: Path) -> str | None`: the name the `current` symlink points at, `None` when there is no build.

- [ ] **Step 1: Write the failing tests** on the journeys fixture DB (`journeys_engine`), OSRM mocked with respx returning distances built per request from the stops' coordinates:

```python
async def test_job_keeps_pairs_within_600_real(): # every row has distance_m <= 600, real=True
async def test_job_drops_pair_300_straight_900_real(): # that pair absent from walking.footpaths
async def test_job_keeps_estimate_for_unanswered_pair(): # OSRM null -> row with real=False, distance_m == round(straight*1.3)
async def test_job_stamps_the_feed(): # footpaths_run.feed_loaded_at == gtfs.feed.loaded_at, osrm_build == "build-2026-12-02"
async def test_job_skips_when_feed_and_build_unchanged(): # second run -> "skipped", no OSRM call
async def test_job_runs_again_for_a_new_build(): # build changes -> "written"
async def test_osrm_down_writes_nothing(): # 503 -> WalkingUnavailable, old rows and run row unchanged
def test_main_exit_codes(): # skipped -> 0, no build ("current" missing) -> 0 with a message, OSRM down -> 1
def test_near_cells_same_footpaths_as_before(): # _footpaths output unchanged on the fixture network
```

- [ ] **Step 2: Run** `uv run pytest tests/test_load_footpaths.py -v` — Expected: FAIL (module missing).

- [ ] **Step 3: Write `008_walking.sql`** (schema `walking`, the two tables) and update `test_migrations.py`'s expected schema.

- [ ] **Step 4: Implement `near_cells`, then `load_footpaths.py`.** Read `gtfs.stops` (`id, lat, lon` ordered by id) and `gtfs.feed.loaded_at`. Skip when the run row has the same feed and build and not `--force`. For each cell: candidates within `transfer_walk_max_m` straight; one `table(members, neighbours)`; keep real ≤ `transfer_walk_max_real_m`, drop real above it, estimate (`real=False`) for `None`. Write both tables in one transaction (`DELETE` + `COPY`/executemany + run row). Log the pair count and seconds taken. `build` comes from `current_build(Path(settings.walking_dir))`; `main` exits 0 with "no walking engine built yet" when it is `None`.

- [ ] **Step 5: Run** `uv run pytest tests/test_load_footpaths.py tests/test_migrations.py tests/test_journey_timetable.py -v` — Expected: PASS.

- [ ] **Step 6: Commit** (the user): migration, `load_footpaths.py`, `timetable.py`, the tests — `feat: compute real change walks into Postgres`.

---

### Task 3: The journey store uses the real change distances

**Files:**
- Modify: `services/transit/src/transit/journeys/timetable.py` (`Network`, `build_network`)
- Modify: `services/transit/src/transit/journeys/store.py` (stamp + rebuild)
- Modify: `services/transit/src/transit/journeys/choose.py:156-180`, `services/transit/src/transit/journeys/check.py:181-190`
- Test: `services/transit/tests/test_journey_timetable.py`, `tests/test_journey_rules.py` (or the file covering `to_journey`), `tests/test_journey_checks_api.py`

**Interfaces:**
- Consumes: the tables of Task 2.
- Produces:
  - `Network.fp_dist: np.ndarray` (int32, parallel to `fp_to`/`fp_walk`); `Network.footpaths` becomes `list[list[tuple[int, int, int]]]` (`other, seconds, distance_m`).
  - `Network.footpath(a: int, b: int) -> tuple[int, int] | None` — `(distance_m, seconds)`.
  - `change_walk(network: Network, a: int, b: int, settings: Settings) -> Walk` in `timetable.py`: `Walk(0, 0)` when `a == b` or same coordinates; the footpath's `Walk(distance_m, seconds // 60)` when there is one; else today's estimate.
  - `Network.index_at(code: int, lat: float, lon: float) -> int | None` (for `check.py`, which has stops by code and position).
  - `Snapshot.footpaths_at: datetime | None` (the run's `computed_at` it was built with).

- [ ] **Step 1: Write the failing tests:**

```python
async def test_store_uses_footpaths_of_this_feed(): # insert run row (feed's loaded_at) + one real pair 700->(estimate differs); network.footpath(a,b) == (distance_m, walk_from_distance(...).walk_min*60)
async def test_store_ignores_footpaths_of_another_feed(): # run row with another loaded_at -> estimate for every pair
async def test_dropped_pair_stays_dropped(): # run matches, a straight-close pair absent from the table -> network.footpath(a,b) is None
async def test_store_rebuilds_when_footpaths_change(): # refresh() after computed_at changes -> new snapshot; unchanged -> same object
def test_change_walk_reads_the_footpath(): # to_journey's connection.walk.walk_m == footpath distance_m
async def test_check_change_walk_reads_the_footpath(): # journey check's connection walk == footpath distance
```

- [ ] **Step 2: Run** `uv run pytest tests/test_journey_timetable.py -k "footpath or feed or rebuild" -v` — Expected: FAIL.

- [ ] **Step 3: Implement.** `build_network` reads `footpaths_run`; if its `feed_loaded_at` equals `gtfs.feed.loaded_at`, it builds footpaths from `walking.footpaths` (stop_id → internal index; seconds from `walk_from_distance`), else from `_footpaths` (estimate; `distance_m = round(straight × detour)`). Return the run's `computed_at` beside the network for the store. `JourneyStore.refresh` rebuilds when `loaded_at` or `footpaths_at` differs. `to_journey` and `check.py` use `change_walk` instead of recomputing `walk(distance_m(...))`; `slack_min` keeps coming from `found.walks` (the same seconds).

- [ ] **Step 4: Run** `uv run pytest -q` — Expected: all pass, coverage 100%.

- [ ] **Step 5: Commit** (the user): `timetable.py`, `store.py`, `choose.py`, `check.py`, tests — `feat: the planner uses real change walks`.

---

### Task 4: Real first/last walks and walk-only in the plan

**Files:**
- Modify: `services/transit/src/transit/journeys/plan.py` (`plan_journeys`, `ends`)
- Modify: `services/transit/src/transit/journeys/choose.py` (`to_journey` signature)
- Modify: `services/transit/src/transit/journey_answers.py:180-205`, `api.py`, `mcp_server.py` (pass `walking`), `main.py` (create/close `app.state.walking`)
- Test: `services/transit/tests/test_journey_plan.py`, `tests/test_trip_plans_v2_api.py`

**Interfaces:**
- Consumes: `WalkingClient`, `walk_from_distance` (Task 1); `change_walk` (Task 3).
- Produces:
  - `plan_journeys(store, engine, req, *, settings, now, stride, walking: WalkingClient | None)`; `trip_plan_v2(..., walking: WalkingClient | None)`.
  - `to_journey(found, network, trips, *, request_date, access: dict[int, Walk], egress: dict[int, Walk], settings, walk_direct, runs)` — `access`/`egress` keyed by internal stop index, replacing `origin`/`destination`.
  - `app.state.walking: WalkingClient` (from settings; closed on shutdown).

- [ ] **Step 1: Write the failing tests** (journeys fixture, respx for OSRM; `walking=None` keeps old tests unchanged):

```python
async def test_access_walk_is_real(): # OSRM table origin->stops: option.journey.access.walk_m == real distance; leave_at uses its minutes
async def test_egress_walk_is_real():
async def test_far_real_walk_drops_the_stop(): # real > 1.5 * walk_radius_m -> that stop not used
async def test_chosen_stop_never_dropped(): # stop_code origin, real walk 3x radius -> still planned, real walk shown
async def test_unanswered_stop_keeps_estimate(): # OSRM null for one stop -> its access is walk(straight*1.3)
async def test_walk_direct_is_real(): # route 1,400 m -> walk_direct == walk_from_distance(1400, 5); walk_suggested by its minutes
async def test_walk_direct_over_3km_not_asked(): # no route call, estimate
async def test_plan_falls_back_when_osrm_times_out(): # ReadTimeout on every call -> plan answers with estimates
def test_v2_api_passes_walking(): # /v1/trip-plans uses app.state.walking (respx sees the table call)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_journey_plan.py -k "real or osrm or dropped or chosen or unanswered or 3km" -v` — Expected: FAIL.

- [ ] **Step 3: Implement.** In `plan_journeys`, before the search, gather concurrently: `table([origin], access stops)`, `table(egress stops, [destination])`, and `route(origin, destination)` when the straight line ≤ `walk_paths_max_m`. Per candidate: a real distance → `walk_from_distance`; drop it when it exceeds `walk_real_drop_factor × walk_radius_m`, unless the point is a chosen `stop_code`; `None` → estimate. `WalkingUnavailable` → estimates for that call, `log.warning` once per plan. `Access(i, walk.walk_min * 60)`; the same `Walk`s go to `to_journey`.

- [ ] **Step 4: Run** `uv run pytest -q` — Expected: all pass, coverage 100%.

- [ ] **Step 5: Commit** (the user): `plan.py`, `choose.py`, `journey_answers.py`, `api.py`, `mcp_server.py`, `main.py`, tests — `feat: real first, last and walk-only walks`.

---

### Task 5: `GET /v1/walk-paths`

**Files:**
- Modify: `contracts/openapi/transit.json` (first, by hand; regenerated at the end)
- Create: `services/transit/src/transit/walk_paths.py`
- Modify: `services/transit/src/transit/api.py`, `models.py` (`WalkPathOut`), `main.py` (`app.state.walk_paths`)
- Test: `services/transit/tests/test_walk_paths_api.py`; `test_api_conventions.py` covers it automatically

**Interfaces:**
- Consumes: `WalkingClient.route` (Task 1), `in_israel` (`stop_search.py`).
- Produces:
  - `WalkPathOut(source: Literal["route", "straight"], distance_m: int, points: list[tuple[float, float]])`.
  - `class WalkPaths(walking, settings, clock=time.monotonic)` with `async get(a: Point, b: Point) -> WalkPathOut` — LRU of `walk_paths_cache_entries` keyed by both points rounded to 5 decimals, entries live `walk_paths_cache_hours`; only `route` answers are cached.
  - `GET /v1/walk-paths?from=lat,lon&to=lat,lon` → 200 `WalkPathOut`; `VALIDATION` (422) for a malformed point, a point outside Israel or a straight line over `walk_paths_max_m`. Straight answer: `points = [a, b]`, `distance_m = walk(straight, rule).walk_m`.

- [ ] **Step 1: Write the contract entry** for the path, parameters and the `WalkPathOut` schema, and the failing tests:

```python
def test_route(search_client, osrm): # 200 {"source":"route","distance_m":817,"points":[[lat,lon],...]}
def test_straight_when_osrm_down(...): # 503 -> source "straight", points == [from, to]
def test_straight_when_no_route(...):
def test_outside_israel_is_422(...): # code VALIDATION
def test_over_3km_is_422(...):
def test_malformed_point_is_422(...):
def test_cached(...): # two calls, one OSRM request
def test_straight_not_cached(...): # 503 then 200 -> second answer is "route"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_walk_paths_api.py -v` — Expected: FAIL (404).

- [ ] **Step 3: Implement** `walk_paths.py`, the route in `api.py`, the model, wiring in `main.py`.

- [ ] **Step 4: Run** `uv run pytest -q && uv run python -m transit.openapi ../../contracts/openapi/transit.json && uv run pytest tests/test_openapi.py -q` — Expected: all pass; the regenerated contract matches the hand-written entry (diff only in ordering/wording, reconciled).

- [ ] **Step 5: Commit** (the user): contract, `walk_paths.py`, `api.py`, `models.py`, `main.py`, test — `feat: walk paths endpoint`.

---

### Task 6: web draws the real walks

**Files:**
- Create: `services/web/src/app/api/v1/walk-paths/route.ts` (+ `route.test.ts` beside the other route tests' pattern)
- Modify: `services/web/src/lib/api.ts` (`getWalkPath`)
- Create: `services/web/src/lib/use-walk-paths.ts` (+ `use-walk-paths.test.tsx`)
- Modify: `services/web/src/components/trip-screen.tsx`, `trip-map.tsx` (`walks: Point[][]`), `chat.tsx`, `src/lib/chat-state.ts` (`lastDestination`)
- Test: `trip-map.test.tsx`, `trip-screen.test.tsx`, `chat-state.test.ts`

**Interfaces:**
- Consumes: `GET /api/v1/walk-paths` → transit's `WalkPathOut` (Task 5).
- Produces:
  - Route: validates `from`/`to` with `/^-?\d{1,3}(\.\d{1,7})?,-?\d{1,3}(\.\d{1,7})?$/` (else 422 `VALIDATION`) and forwards to `/v1/walk-paths?from=…&to=…`.
  - `getWalkPath(from: Point, to: Point, signal?) => Promise<{ source: "route" | "straight"; distance_m: number; points: Point[] } | null>`.
  - `useWalkPaths(pairs: [Point, Point][]): Point[][]` — the straight pair until (or unless) the answer arrives; one request per pair, refetched only when the pairs change (keyed by their JSON).
  - `lastDestination(state: ChatState): Point | null` — the newest confirmed item's `chosen.destination` as `[lat, lon]`.
  - `TripScreen` prop `destination?: Point`; `TripMap` prop `walks: Point[][]` (each a polyline drawn with the existing grey round-dot style).

- [ ] **Step 1: Write the failing tests:**

```ts
// route.test.ts
it("forwards from and to", ...) // fetch to transit /v1/walk-paths?from=32.1,34.8&to=32.2,34.9
it("rejects a malformed point with 422 VALIDATION", ...)
// use-walk-paths.test.tsx
it("shows the straight pair, then the route's points", ...)
it("keeps the straight pair when the request fails", ...)
// trip-map.test.tsx
it("draws each walk along its points", ...) // trip-walks source data coordinates == points (lon,lat)
// trip-screen.test.tsx
it("draws the walk from the last stop to the destination", ...) // destination prop -> an extra walk pair [last alight, destination]
// chat-state.test.ts
it("lastDestination is the newest confirmed destination", ...)
```

- [ ] **Step 2: Run** `cd services/web && npx vitest run src/app/api/v1/walk-paths src/lib/use-walk-paths.test.tsx src/components/trip-map.test.tsx src/components/trip-screen.test.tsx src/lib/chat-state.test.ts` — Expected: FAIL.

- [ ] **Step 3: Implement.** `trip-screen.tsx` builds the pairs (between buses as today, plus `[last alight, destination]` when `destination` is given and differs) and passes `useWalkPaths(pairs)` to `TripMap`. `chat.tsx` passes `lastDestination(state)`.

- [ ] **Step 4: Run** `npm run lint && npm run typecheck && npm test && npm run build` — Expected: all pass.

- [ ] **Step 5: Commit** (the user): the files above — `feat: the trip map draws real walking paths`.

---

### Task 7: The engine on the server, and the docs

**Files:**
- Create: `deploy/walking-refresh.sh`, `deploy/test-walking-refresh.sh`
- Create: `deploy/systemd/punto-osrm.service`, `punto-walking.service`, `punto-walking.timer`, `punto-footpaths.service`
- Modify: `deploy/systemd/punto-timetable.service` (`OnSuccess=punto-footpaths.service` in `[Unit]`)
- Modify: `deploy/setup.sh` (a walking stage after stage 11 map tools; enable/start lines in stages 7 and 12; first build in stage 13), `deploy/check.sh` (shellcheck the new script), `deploy/test-setup.sh`, `deploy/README.md`
- Modify: `docs/spec.md` §2, §4, §7, §9

**Interfaces:**
- `walking-refresh.sh` env: `WALKING_DIR` (default `/var/lib/punto/walking`), `OSRM_IMAGE` (pinned `ghcr.io/project-osrm/osrm-backend:v<latest release>`), `PBF_URL` (default `https://download.geofabrik.de/asia/israel-and-palestine-latest.osm.pbf`), `OSRM_URL` (default `http://127.0.0.1:5000`).
- Data layout: `$WALKING_DIR/build-<YYYY-MM-DD>/region.osrm*`, `$WALKING_DIR/current -> build-…`, `$WALKING_DIR/last-modified`.
- `punto-osrm.service`: `ConditionPathExists=/var/lib/punto/walking/current`, `After=docker.service`, `Requires=docker.service`, `ExecStartPre=-/usr/bin/docker rm -f punto-osrm`, `ExecStart=/usr/bin/docker run --rm --name punto-osrm -p 127.0.0.1:5000:5000 -v /var/lib/punto/walking/current:/data:ro $IMAGE osrm-routed --algorithm mld --max-table-size 1000 /data/region.osrm`, `Restart=always`, `WantedBy=multi-user.target`. The image tag is the same pin as the script.
- `punto-walking.service`: root, `Type=oneshot`, `ExecStart=/bin/bash /opt/punto/deploy/walking-refresh.sh`, `TimeoutStartSec=60min`, `OnSuccess=punto-footpaths.service`. Timer: `OnCalendar=*-*-02 03:00:00 Asia/Jerusalem`, `OnBootSec=15min`, `Persistent=true`.
- `punto-footpaths.service`: `Type=oneshot`, `User=ubuntu`, `Nice=10`, `WorkingDirectory=/opt/punto/services/transit`, `ExecStart=/home/ubuntu/.local/bin/uv run --no-sync python -m transit.load_footpaths`, `TimeoutStartSec=30min`.

- [ ] **Step 1: Write the failing checks** in `test-setup.sh`:

```bash
grep -q "== 12 walking engine" /tmp/run1.log || fail "run 1 had no walking stage"
assert_contains /etc/systemd/system/punto-walking.timer "*-*-02 03:00:00 Asia/Jerusalem"
assert_contains /etc/systemd/system/punto-walking.timer "OnBootSec=15min"
assert_contains /etc/systemd/system/punto-walking.service "OnSuccess=punto-footpaths.service"
assert_contains /etc/systemd/system/punto-timetable.service "OnSuccess=punto-footpaths.service"
assert_contains /etc/systemd/system/punto-osrm.service "127.0.0.1:5000:5000"
assert_contains /etc/systemd/system/punto-footpaths.service "Nice=10"
[ -d /var/lib/punto/walking ] || fail "no /var/lib/punto/walking"
```

(Renumber the later stages' greps when the walking stage becomes 12.)

- [ ] **Step 2: Run** `bash deploy/test-setup.sh` (as in the map-tiles branch: its Docker dry-run container) — Expected: FAIL on the walking stage line.

- [ ] **Step 3: Implement** the units, `walking-refresh.sh` (`set -euo pipefail`; HEAD for `Last-Modified`, skip with exit 0 when equal to the saved one and `current` exists; download; `docker run --rm -v build:/data $IMAGE nice osrm-extract -p /opt/foot.lua`, then `osrm-partition`, `osrm-customize`; swap `current` with `ln -sfn` + `systemctl restart punto-osrm`; poll `"$OSRM_URL/nearest/v1/foot/34.7818,32.0853"` for up to 60 s and expect `"code":"Ok"`, else swap back and restart, exit 1; keep the two newest `build-*`), and the setup stage (create `/var/lib/punto/walking` owned by root, `systemctl enable punto-osrm punto-walking.timer`; in the start stage start the timer; in the first-loads stage `systemctl start --no-block punto-walking.service || echo "walking build not started" >&2`; all skipped under `PUNTO_DRY` except folder and units). `test-walking-refresh.sh` (by hand): cut central Israel with `osmium extract -b 34.7,31.9,35.0,32.2`, run the same build in Docker on a temp dir, start `osrm-routed` on a free port, ask one route and one table, and optionally save them over `services/transit/tests/fixtures/osrm/`.

- [ ] **Step 4: Run** `bash deploy/check.sh && bash deploy/test-setup.sh` — Expected: both pass (`systemd-analyze verify` clean for `punto-*`).

- [ ] **Step 5: Docs.** `docs/spec.md`: §2 walking is real (OSRM, foot profile, OpenStreetMap) with the estimate as fallback; §4 the planner text, `walking.py` boundary, `load_footpaths`, `/v1/walk-paths`; §7 `punto-osrm`, the walking timer and footpaths unit, `/var/lib/punto/walking`; §9 the tests of Tasks 1–6. `deploy/README.md`: the engine, `journalctl -u punto-walking -u punto-osrm -u punto-footpaths`, the first build (~minutes, in the background), and re-running `setup.sh` after merge. CLAUDE.md's boundary list gains "Only `services/transit/.../walking.py` knows OSRM".

- [ ] **Step 6: Final run** — `cd services/transit && uv run pytest -q`, `cd services/web && npm run lint && npm run typecheck && npm test && npm run build`, `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`, `bash deploy/check.sh` — Expected: all pass.

- [ ] **Step 7: Commit** (the user): `deploy/*`, `docs/spec.md`, `CLAUDE.md` — `feat: the walking engine on the server`.
