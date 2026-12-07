# Step 2: nightly timetable load (design)

Workflow step 2 in [docs/workflow.md](../../workflow.md). Spec: [§1](../../spec.md#1-business), [§6](../../spec.md#6-data-model). Builds on step 1 ([design](2026-12-06-transit-skeleton-design.md)).

## Intent

Fill transit's timetable tables so the planner (step 4), stop search (step 3) and ETAs (step 5) have the bus schedule. The schedule comes from the **Ministry of Transport GTFS file**, not from Stride (user decision, 2026-12-07): Stride has only today's timetable and needs ~300 requests / 25–40 min a night to fetch it; the Ministry file is one 157 MB download (7 s), updated daily, covering the next 30 days, and is the source Stride itself copies. Stride stays the source for live GPS and ride history (steps 5–7).

## Facts measured on 2026-12-07 (`israel-public-transportation.zip`)

| File | Rows | Notes |
|---|---|---|
| `routes.txt` | 7,767 | `route_type` 3 = bus (6,672); 2 = train (1,060); 0, 5, 8, 715 = light rail, cable car, ferry, on-demand (35). `route_id` = Stride's `line_ref` |
| `stops.txt` | 35,392 | 238 rows are stations (`location_type` 1); they account for all 237 duplicated `stop_code`s. `stop_id`, `stop_code` numeric |
| `trips.txt` | 348,846 | `trip_id` text, e.g. `1_071226`; `service_id` → calendar |
| `calendar.txt` | 37,290 | `start_date`..`end_date` 2026-12-07..2027-01-06; weekday flags |
| `stop_times.txt` | 13,165,919 | times `HH:MM:SS` local, up to `29:05:59` (123,182 rows past 24:00) |
| `shapes.txt`, `fare_*`, `translations.txt`, `agency.txt` | | not needed now |

URL: `https://gtfs.mot.gov.il/gtfsfiles/israel-public-transportation.zip`, served with `Last-Modified`; no login. Terms of use are in the Ministry's "GTFS – Developer Information" document (user to read before launch; credit line in the UI if required).

## Goals

- `python -m transit.load_timetable` downloads the file only if it changed, loads buses only, and replaces the timetable **atomically**: readers see the old timetable until the new one is complete, and a failed load leaves the old one in place.
- Tables shaped like GTFS (weekly pattern + calendar), so any date in the feed's range can be planned.
- A small hand-made GTFS fixture that this step's tests use and step 4's planner tests reuse (spec §9 "tiny hand-made schedule").

## Non-goals

Trains, light rail, ferries, on-demand (`route_type` ≠ 3); shapes; fares; translations; `calendar_dates.txt` (not in the Ministry feed); scheduling the nightly run (systemd timer, step 14); any Stride code (moves to step 5, its first user).

## Anti-goals

- A half-loaded timetable visible to the planner, or an empty one after a failed download.
- Planning that silently fails after midnight because times past 24:00 were dropped or wrapped.
- The 157 MB file or the loaded data in git.

## Constraints

- **Production machine: EC2 t3.medium** (2 vCPU, 4 GB RAM; user decision), shared by web, assistant, transit and Postgres. **Disk: 30 GB gp3** *(my call; record in step 14)*.
- Estimated size (from row counts, not measured): ~2 GB for the bus timetable with indexes, up to ~4–5 GB during the nightly swap (old + new copies), plus the 157 MB download. Fits with room to spare; all 30 days and all listed columns are kept.
- The load must not starve the running services: it streams the zip (no full extract to disk) and runs at 05:30, the quietest hour.

## Approaches (picked: B)

| | A. Stride only | B. Ministry GTFS file for the timetable |
|---|---|---|
| Nightly load | ~300 capped requests, 25–40 min | 1 download, 7 s; load a few minutes |
| Plan ahead | Today only | 30 days |
| Spec | Matches §1 as written | §1 changes: timetable from the Ministry, live data from Stride |

Picked **B** (user), for speed, reliability and planning ahead.

Within B, how to replace the data:
- **Swap schemas (picked):** load into a fresh schema, then rename it into place in one short transaction. Readers never wait and never see partial data.
- *Truncate and copy in one transaction:* rejected: `TRUNCATE` locks the tables for the whole multi-minute load, so planner requests hang.
- *Upsert row by row:* rejected: slow at 13 M rows, and deletions need extra work.

## Design

**Module `transit/gtfs_feed.py`**: the only code that knows the Ministry URL and GTFS file names and columns (like `stride.py` for Stride). Download with `If-Modified-Since` from the last load; HTTP 304 → nothing to do. Download to a temp file (or take a local file with `--file`), check the five needed files exist, read with `csv` (UTF-8 with BOM), filter, and bulk-load with `COPY`.

**Tables (migration `002_gtfs_timetable.sql`)**, in a new schema `gtfs`. Migration 002 drops step 1's `stops`, `routes`, `trips`, `stop_times` from `public` (always empty so far) and leaves `stop_stats` in `public`.

| Table | Columns | Key / index |
|---|---|---|
| `gtfs.routes` | `line_ref` int (= `route_id`), `agency_id` int, `short_name` text, `long_name` text | PK `line_ref` |
| `gtfs.stops` | `id` int (= `stop_id`), `code` int, `name` text, `lat` float, `lon` float | PK `id`; unique `code` |
| `gtfs.calendar` | `service_id` int, `sun`…`sat` bool, `start_date` date, `end_date` date | PK `service_id` |
| `gtfs.trips` | `id` text (= `trip_id`), `line_ref` int, `service_id` int, `headsign` text, `direction_id` smallint | PK `id`; index `line_ref` |
| `gtfs.stop_times` | `trip_id` text, `seq` int, `stop_id` int, `arrival_s` int, `departure_s` int, `pickup_type` smallint, `drop_off_type` smallint | PK (`trip_id`, `seq`); index (`stop_id`, `departure_s`) |
| `gtfs.feed` | `last_modified` timestamptz, `loaded_at` timestamptz, `start_date` date, `end_date` date, row counts | one row |

- `arrival_s`/`departure_s` = seconds since the service day's midnight, **local time** (`29:05:59` → 104,759). The planner turns a (date, seconds) pair into an instant with `Asia/Jerusalem`; the service day of a 25:10 departure is the previous date.
- Buses only: routes with `route_type = 3`; trips, stop times and stops follow from those routes. Stops: `location_type = 0` and used by at least one kept stop time.
- No foreign keys inside `gtfs` (loaded as one consistent set; FKs slow the copy). The loader checks counts and orphans instead.
- `stops.id` is GTFS `stop_id`, used **only for joins inside `gtfs`**: the Ministry does not promise it stays the same between files. **Everything outside the `gtfs` schema identifies a stop by its sign `code`**: REST paths (`/v1/stops/{code}/…`, `?stop=`), MCP tools, `public.stop_stats.stop_id` (holds the code), and anything web or the assistant keeps across a reload. Codes are stable, on the sign, and what Stride uses. *(My call.)*
- Every kept stop has a non-null, unique `code`; the loader fails otherwise (today the only duplicates are the dropped station rows).

**Atomic replace.** Create schema `gtfs_new` with `CREATE TABLE gtfs_new.x (LIKE gtfs.x INCLUDING ALL)` for each table (the migration stays the one source of the DDL), `COPY` into it, verify, then in one transaction: rename `gtfs` → `gtfs_old`, `gtfs_new` → `gtfs`, drop `gtfs_old`. Any error before the swap drops `gtfs_new` and exits non-zero; `gtfs` is untouched.

**Prune, then verify before swap:** trips with fewer than 2 stop times are dropped (one odd trip should not block the night's load) *(my call)*; then: no stop time points at a missing trip or stop; the bus route count is > 0 and not below half the previous load's (guards against a truncated or wrong file). Failure → no swap.

**Settings:** `gtfs_url` (the Ministry URL), `gtfs_timeout_s` = 120.

**CLI:** `python -m transit.load_timetable [--file PATH] [--force] [--allow-shrink]`. `--force` only skips the not-modified check; `--allow-shrink` only skips the fewer-than-half-the-routes guard (for a real cut in service). Prints counts and the feed's date range; exit 0 on success or "not modified", non-zero on failure. *(My call.)*

**When it runs: daily at 05:30 Asia/Jerusalem** (systemd timer, step 14). The file published in the evening already starts at the *next* date (measured: published 2026-12-06 19:58 local, calendar from 2026-12-07), and the previous service day's buses run until 05:06 (`29:05:59`). Loading at 05:30 means no running trip disappears. The loader also **refuses a feed whose calendar does not cover today (local date)**. *(My call.)*

**Spec and docs updates in this step:** §1 *Data* (timetable from the Ministry GTFS, live data and history from Stride); §6 schedule row (tables above, "downloaded from the Ministry of Transport nightly"); CLAUDE.md boundary line for `gtfs_feed.py`; workflow step 2 renamed; the base Stride client moves to step 5, and step 6 now depends on step 5. *(My call.)*

## Tests (done when these pass)

Fixture `services/transit/tests/fixtures/gtfs/tiny/`: a hand-made feed, 2 bus routes + 1 train route, ~6 stops (one station row, one stop used only by the train), a weekday and a weekend calendar, a trip that runs past midnight (`24:30:00`), zipped by a test helper.

- Load from `--file`: bus routes, trips, stop times and stops loaded; the train route, its trips, the station row and the train-only stop are not.
- `24:30:00` stored as 88,200 seconds.
- Reload with a changed fixture replaces the data; `gtfs.feed` updated.
- A broken feed (missing `stop_times.txt`; a stop time pointing at an unknown stop) fails, exits non-zero, and the previous timetable is still there unchanged, with no `gtfs_new` schema left behind.
- A feed with fewer than half the previous bus routes is refused; with `--allow-shrink` it loads.
- A feed whose calendar starts after today is refused.
- Two kept stops with the same `code` → load fails, old timetable kept.
- Download (HTTP mocked with `respx`): 200 → loads; 304 for `If-Modified-Since` → "not modified", nothing changes; timeout / 5xx → non-zero exit, old timetable kept.
- A reader holding a query during the swap is not blocked for the length of the load (test: run the load while a separate connection reads `gtfs.routes` repeatedly; every read succeeds and sees either old or new data).

## Left to the builder

Batch sizes for `COPY`; exact file layout of the loader; whether to build indexes before or after the copy; how the swap test times its reads.

## Measured and changed during the build (2026-12-07)

- **Real load:** 6,672 routes, 30,507 stops, 342,395 trips, 13,084,571 stop times, service 2026-12-07..2027-01-06. **~3 min** end to end (download 7 s), **127 MB** peak memory, **1.84 GB** in Postgres. Re-run with no new file → "not modified" (HTTP 304 from the Ministry).
- **Stops: every row a kept bus uses, stations included.** Buses stop at 58 station rows (`location_type` 1: terminals, drop-off points; 27,259 stop times). The `location_type = 0` filter above was wrong; unused stops of any type are pruned.
- **Stop codes are not unique.** A central station's platforms are separate stops with one sign code (code 4170, Jerusalem Central Station floor 3: 16 bus platforms; 122 shared codes among bus stops). Migration `003_stop_code_not_unique.sql` replaces the unique constraint with an index. The code is still the public stop id and names a boarding place, which may have several platforms ("arrivals at a code" covers all its platforms). The "two kept stops with the same code fails the load" rule and test are dropped.
- **Index names survive the swap.** `LIKE … INCLUDING ALL` gives copied indexes generated names; the loader renames them to the migration's names (`pk_stops`, `ix_stops_code`, …) so later migrations keep working after a load.
- **Dropping the old copy is bounded and happens after the swap**, in its own transaction with a 5 s lock timeout. If readers still hold the old tables, the old copy is left as `gtfs_old` and dropped by the next load; the load still succeeds, because the new timetable is live. (Without this, a reader idle in a transaction made the loader wait forever while holding the load lock.)
- **Migrations wait for a running load.** `transit.migrate` takes the same advisory lock as the loader, so a deploy's migration never changes the old `gtfs` schema just before it is swapped away.
- **Index copies are paired by their full definition** (`pg_get_indexdef` without name and schema), so two indexes on one column keep their own names.
- **Stop rows with no code** (entrances, nodes) are skipped; buses never stop there.
