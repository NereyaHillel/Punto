# Real walking routes: design

Branch `feat/walking-routes`. Changes spec §2 (walking), §4 (planner, transit API, web), §7 (the server) and §9 (tests).

## Why

Every walk in Punto is a guess: the straight-line distance × 1.3 at 5 km/h, drawn as a straight line. Real walks follow streets, bridges and crossings, and are often much longer (the user's example: a change across the railway at Jerusalem's Yitzhak Navon station). The guess makes the spare time at a change, the trip's colour and even which changes are offered wrong. The user wants both **the line and the numbers** to come from real walking routes.

## What the user decided

- **Real walking for the line and the numbers:** the walks between buses, to the first stop, from the last stop, and walking the whole way.
- **Approach A:** our own OSRM routing engine with OpenStreetMap's Israel data and a walking profile, on the server.

## Approaches

- **A. Self-hosted OSRM, foot profile (chosen).** Fast, widely used, fits the server, no outside dependency or limits.
- B. Valhalla or GraphHopper: the same result, heavier.
- C. A hosted routing API (OpenRouteService): daily limits rule out the ~half-million change distances, and riders' locations would go to a third party.
- D. Change distances computed offline and shipped as a file: the first and last walks and the drawn lines would stay straight.

## Constraints

- **Only `transit/.../walking.py` knows OSRM** (its URL, its API, its answers), like `stride.py` for Stride. It returns our own types and owns timeouts.
- **Tests never call OSRM.** They use saved answers in `tests/fixtures/osrm/` with respx.
- **When OSRM is down or slow, walking falls back to today's estimate** (straight line × `walk_detour_factor` at `walk_speed_kmh`). Planning never fails because of walking.
- **Walking speed stays a setting** (`walk_speed_kmh`, 5). OSRM gives the distance along real paths; our speed turns it into minutes, so a change's time is consistent everywhere.
- **The server** (`t3.xlarge`, 16 GiB, 50 GiB disk) also runs Langfuse and the planner. OSRM for Israel with the MLD algorithm is estimated at about 1–2 GB of memory and 1–2 GB of disk (not measured; the first build measures it).

## Design

### The engine (server)

- **OSRM from the official image** `ghcr.io/project-osrm/osrm-backend`, pinned to a version tag (the builder picks the latest release and writes it in the script).
- **`punto-osrm.service`** (a systemd unit, so the deploy checks and `systemctl status punto-*` cover it) runs `docker run --rm --name punto-osrm -p 127.0.0.1:5000:5000 … osrm-routed --algorithm mld --max-table-size 1000 /data/current/…` in the foreground, `Restart=always`. It runs as root (Docker), like the rest of Docker on the box; the `ubuntu` user is not added to the `docker` group.
- **The data:** Geofabrik's `israel-and-palestine-latest.osm.pbf`. It covers Israel, Judea and Samaria and Gaza, matching the map's bounding box.
- **`deploy/walking-refresh.sh` (re-runnable):**
  - **Download:** the extract into `/var/lib/punto/walking/build-<date>/`.
  - **Build:** run `osrm-extract -p /opt/foot.lua` (the image's own walking profile: footways, streets and crossings, no motorways), `osrm-partition` and `osrm-customize` in the same image, under `nice`.
  - **Swap:** point the `current` symlink at the new build, `systemctl restart punto-osrm`, and check `GET /nearest` on a known Tel Aviv point. If the check fails, the symlink goes back to the old build and the unit restarts on it.
  - **Clean up:** keep the last two builds.
  - **Skip:** when Geofabrik's file is unchanged (same `Last-Modified`), it exits 0.
- **`punto-walking.service` + `punto-walking.timer`:** on the 2nd of each month at 03:00 Israel time, a day after the map, and 15 minutes after boot. `Persistent=true`. The service runs as root (it builds with Docker and restarts `punto-osrm`), `TimeoutStartSec=60min`, and has `OnSuccess=punto-footpaths.service`.
- **`setup.sh`:** a new stage (Docker is already there for Langfuse) creates `/var/lib/punto/walking`, enables `punto-osrm` and the timer, and starts the first build in the background (never fatal).
- **`deploy.yml`:** unchanged, beyond the units it already installs.

### transit: `walking.py`

- **`class WalkingClient(url, timeout_s)`** (settings `osrm_url` default `http://127.0.0.1:5000`, `osrm_timeout_s` default `2`):
  - **`async table(sources: list[Point], destinations: list[Point]) -> list[list[float | None]]`:** walking distances in metres (OSRM `table` with `annotations=distance`), each including the walk from the point to where OSRM snapped it, at both ends. `None` means no usable route: OSRM found none, or a point snapped more than `osrm_max_snap_m` (new setting, `75`) away from the foot network (a fenced platform, a stop inside a compound). At most 1,000 points per call; the client splits bigger calls.
  - **`async route(a: Point, b: Point) -> WalkRoute | None`:** `WalkRoute(distance_m, points)`, the path as `[lat, lon]` pairs (OSRM `route` with `overview=full&geometries=geojson`).
  - **Errors:** a timeout, a connection error or a 5xx raises `WalkingUnavailable`. The callers fall back to the estimate.
- **`walk_from_distance(distance_m, settings) -> Walk`:** the minutes from a real distance at `walk_speed_kmh`, with no detour factor. Today's `walk(distance × detour)` stays as the fallback.

### transit: where walking is used

1. **Changes between buses** (the footpaths of the journey store):
   - **Two new tables:** `walking.footpaths(from_stop integer, to_stop integer, distance_m integer, real boolean, primary key (from_stop, to_stop))`, keyed by GTFS `stop_id` (inside the journey store only), and `walking.footpaths_run(feed_loaded_at timestamptz, computed_at timestamptz)`, one row: which feed the footpaths were computed for, and when. Both are filled by a new job, `python -m transit.load_footpaths`.
   - **What the job does:** for every pair of stops within `transfer_walk_max_m` (400 m) straight line, as today, it asks OSRM's `table`, in batches of one grid cell's stops against their neighbours' stops. A pair with a real distance is kept when it is at most `transfer_walk_max_real_m` (new setting, `600`) and dropped otherwise. A pair OSRM can't answer (`None`) keeps today's estimate, written with `real = false`. So the table holds **every** footpath the network will use, and a pair missing from it was dropped on purpose. It writes both tables in one transaction, stamped with the `gtfs.feed.loaded_at` it read the stops from. If OSRM is down or the job fails, nothing is written and the old rows stay.
   - **When it runs:** `punto-footpaths.service` (oneshot, `User=ubuntu`, `Nice=10`, `TimeoutStartSec=30min`). It's started by `OnSuccess=` from `punto-timetable.service` and from `punto-walking.service`, so a failed footpaths run never marks the timetable load as failed. A run takes minutes (estimated, not measured; the first run logs its time and pair count).
   - **The journey store:**
     - It uses `walking.footpaths` only when `footpaths_run.feed_loaded_at` equals the feed it is building from. Otherwise (no run yet, or the run was for the old feed, whose `stop_id`s may differ) it uses today's straight-line estimate for every pair. Real and estimated distances from different feeds are never mixed.
     - It rebuilds when the feed's `loaded_at` **or** `footpaths_run.computed_at` changes, so a new footpaths run (after a timetable load or a walking refresh) is picked up at the next check (`journey_reload_check_minutes`). Between a timetable load and its footpaths run, plans use the estimate for a few minutes.
     - The network keeps each footpath's `distance_m` beside its walk seconds (one more int32 array, about 2 MB), so the number the rider sees is the same one the search used.
2. **To the first stop and from the last stop:**
   - per plan, one `table` call from the origin to its candidate stops, and one from the candidates to the destination;
   - the candidates are today's (within the request's `walk_radius_m` straight line), and a candidate whose real walk exceeds that `walk_radius_m` × 1.5 is dropped; a candidate OSRM can't answer (`None`) keeps the estimate;
   - if OSRM is unavailable, the estimate is used for all of them (logged once per plan).
3. **Walking the whole way** (`walk_direct`): one `route` call, and `walk_only_max_minutes` is judged on that real distance; if OSRM is unavailable, the estimate.
4. **The numbers the rider sees:**
   - each option's `access_walk`, connections' `walk_m`/`walk_min`, `egress_walk`, `walk_direct`, `leave_at`/`arrive_at` and the change's `slack_min` all use the real distances above;
   - a change's walk is read from the network's footpath for that pair (the same distance and seconds the search used), not recomputed in `choose.py`; minutes are still rounded the way `walk()` rounds them today;
   - the colour and the change risk follow, since they use `slack_min`.

### transit: the drawn path

- **`GET /v1/walk-paths?from=lat,lon&to=lat,lon`** returns `{ source: "route" | "straight", distance_m, points: [[lat, lon], …] }`.
  - **`route`** is OSRM's path.
  - **`straight`** is the two points: OSRM is down, or there's no path.
- **Validation:** both points inside Israel, else `VALIDATION`. A walk longer than 3 km straight line also gets `VALIDATION`, so this is never a general router.
- **Caching:** in memory, an LRU of 2,000 by the pair rounded to 5 decimals, for 1 day. Only `route` answers are cached; a `straight` fallback is not, so an outage doesn't pin straight lines.
- **The contract** goes in `contracts/openapi/transit.json`, written first.

### web

- **`/api/v1/walk-paths`** forwards to transit, like the other routes.
- **The trip map:** each walk between buses is drawn along `points` from `/api/v1/walk-paths`, still as round grey dots, fetched once per walk like bus shapes. The walk to the destination is drawn the same way, as a new line. Until the answer arrives, or if it fails, the straight line is shown, as today.
- **The trip screen's walk text** ("הולכים N מ' (M דק')") already shows the plan's numbers, which are now real.

### Spec and docs

- **Spec §2:** walking is real walking routes from OpenStreetMap (OSRM), with the estimate as fallback.
- **Spec §4:** the planner text, the new endpoint and `walking.py`.
- **Spec §7:** `punto-osrm`, the walking timer, `/var/lib/punto/walking`.
- **Spec §9:**
  - `walking.py` against saved OSRM answers, including timeouts falling back;
  - footpaths from the table;
  - a pair beyond 600 m real dropped;
  - a plan using real access distances;
  - `/v1/walk-paths` route, straight fallback and validation;
  - the trip map drawing the path.
- **`deploy/README.md`:** the walking engine, its logs, and a re-run of `setup.sh` after merge.

## Tests

- **transit,** all with respx and saved OSRM answers:
  - `table` and `route` parse;
  - a timeout or 5xx raises `WalkingUnavailable`;
  - `load_footpaths` keeps pairs within 600 m real, drops a pair that's 300 m straight but 900 m real, keeps the estimate (`real = false`) for a pair OSRM can't answer, treats a far snap as no answer, and writes nothing when OSRM is down;
  - the store uses the table when its stamp matches the feed, uses the estimate when it doesn't (or there's no run), never brings back a dropped pair, and rebuilds when `computed_at` changes;
  - a change's `walk_m` equals the footpath's `distance_m`;
  - a plan's `access_walk` uses the real distance, and the estimate when OSRM is down;
  - `walk_direct` is real;
  - `slack_min` reflects a real change walk;
  - `/v1/walk-paths`: route, straight, out of Israel → 422, over 3 km → 422, the cache, and a straight answer not cached;
  - 100% coverage.
- **web:**
  - the route forwards;
  - the trip map asks for each walk's path and draws its points, keeping the straight line on failure.
- **deploy:**
  - `check.sh` covers the new script and units (`punto-osrm`, `punto-walking` + timer, `punto-footpaths`);
  - `test-setup.sh` checks the walking stage, the folder, the units and the timer (no Docker, no build in the dry run).
- **By hand:** `deploy/test-walking-refresh.sh` builds a small extract (Geofabrik's Israel file cut to central Israel with `osmium`, or a small region file) in Docker and asks one route.

## Left to the builder

- The OSRM image tag to pin.
- The batch sizes for `table` calls (at most 1,000 points each).
- How `load_footpaths` reports progress.

## My calls (not discussed)

- **Planning never depends on OSRM being up:** every use falls back to today's estimate.
- **Change distances are computed in a job and kept in Postgres,** not at the planner's start, so transit still starts in about 70 s.
- **`transfer_walk_max_real_m` = 600 m** for a change. Today's 400 m straight line × 1.3 is about 520 m, so 600 m keeps similar changes and drops the long detours.
- **A first or last stop is dropped when its real walk exceeds 1.5 × the walking radius.**
- **The walk to the destination is drawn too,** since the trip map doesn't draw it today.
- **The monthly refresh is on the 2nd,** a day after the map, so the two big downloads don't run together.
- **Footpaths are all-or-nothing per feed:** the store uses the table only when it was computed for the feed it's building from, so a pair missing from the table always means "dropped on purpose", never "not computed".
- **A pair OSRM can't answer keeps today's estimate** rather than losing the change; a stop more than 75 m from any footpath counts as unanswerable.
- **The footpaths job is its own unit, started after a successful timetable load or walking refresh,** niced, and it keeps the old rows when it fails.
- **OSRM runs as a systemd unit around `docker run`,** as root; the app user gets no Docker access.
- **The search and the screen use the same change distance:** the network keeps it beside the seconds.
- **`/v1/walk-paths` caches only real routes,** never the straight fallback.
