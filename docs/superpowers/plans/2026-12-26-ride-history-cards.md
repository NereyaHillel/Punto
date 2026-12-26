# Ride history, PR 2 (cards from our own database) Implementation Plan

> No git commands: the owner commits. Steps use checkboxes for tracking. Per task: write the failing tests, watch them fail, write the code, run the task's test command.

**Goal:** An option card shows "on time 62%" in milliseconds, from 30 days of history in our own database, with no grey placeholder in any state.

**Architecture:** `import_history.py` copies each day's file from S3 into a table partitioned by day, at every boot and every 30 minutes. `ReliabilityService` reads a line and stop's 30 days from it, applies the existing rules and remembers the result until a new day arrives. Plans, arrivals and checks ask the same service, all their pairs at once. Nothing asks Stride for history while a rider waits.

**Tech Stack:** Python 3.14, psycopg 3 (`COPY`), PostgreSQL 16 on the server and 17 in CI, boto3, FastAPI, Next.js, systemd, GitHub Actions.

**Spec:** [docs/superpowers/specs/2026-12-22-ride-history-design.md](../specs/2026-12-22-ride-history-design.md), sections marked PR 2, with the changes below.

## Measured on 2026-12-26

Laptop, 30 synthetic days made from the real timetable (203,865 rows a day; the real 20 December had 189,867):

| What | Result |
|---|---|
| Import one day | 4 s (the design guessed a minute), so 30 days take about 2 minutes plus the downloads |
| 30 days on disk | 2.65 GB with the index (guess: 2 GB). The server has 30 GB free |
| Read one line and stop | median 18 ms, 95% under 39 ms |
| Read 30 random pairs in one query | median 0.2 s, 95% under 0.64 s |
| Figures for the busiest pair (8,430 buses) | 16 ms |
| The line's timetable facts, as today | **70-990 ms**: too slow |
| Only each trip's first two stops | 3-29 ms |

## Changes to the design

1. **`stop_stats` and `stop_stats_runs` stay for now.** The migration runs while the old version is still serving, for as long as the first import takes; dropping them then would break its cards. A later PR drops them.
2. **The age rule looks at the newest day, not at when it was imported.** A new machine that imports old days must not turn buses green.
3. **The timetable is asked only for each trip's first two stops.** Every stored bus already has its planned time, so the usual offsets aren't needed.
4. **The server learns the bucket's name from the deploy**, which writes the GitHub variable `HISTORY_BUCKET` into transit's `.env` if it isn't there. No manual step.
5. **Every card loads its percentages when it appears, not when tapped,** so a tap shows them at once.
6. **transit reads the table once in the background at start**, so the first plan after a boot doesn't wait for the disk.
7. **Two deploy speed-ups:** no wait for the timetable load when there is nothing to migrate, and no `npm ci` when the packages haven't changed.

## Global Constraints

- `GET /v1/reliability` under 100 ms for 95% of requests on the server, for every line; never a Stride request.
- Keep the newest `reliability_window_days` (30) days. An old day goes only when a newer one has replaced it.
- A half-imported day is never visible, and importing never blocks readers for longer than a moment.
- Figure rules don't change: ±5 min, 20 buses, 90 min maximum delay, hour then day type, a line's first stop measured at its second.
- New settings: `history_min_days` 7, `history_min_free_gb` 8, `history_cache_entries` 5000, `history_warm_up` true.
- The API's shape doesn't change: `calculating` and `retry_after_s` stay in the contract and are never sent or set.
- A stop is its sign `code`. Tests never call Stride, AWS or an LLM. Coverage 100%. Lines up to 100 characters.

## Review Focus

- **A new day arrives while riders are reading:** reads continue and the next one has the new figures. (Tasks 1, 2)
- **The nightly downloads stop for two weeks:** cards still show the last figures, but no bus is green because of them. (Task 2)
- **A line whose timetable changed this week:** its history is still found by line and stop, and a line with no trips today answers instead of failing. (Task 2)
- **A card that switches to another journey (sort, "something later"):** never the former journey's percentage. (Task 4)
- **Deploying while S3 is down or the disk is nearly full:** the deploy stops before the restart and the old version keeps serving. (Tasks 1, 5)

## Files

| File | Change |
|---|---|
| `services/transit/src/transit/migrations/009_ride_history.sql` | new: the two tables |
| `services/transit/src/transit/import_history.py` | new: S3 to Postgres, the command |
| `services/transit/src/transit/reliability.py` | rules stay; storage and jobs replaced by reading |
| `.../live.py`, `answers.py`, `journeys/plan.py`, `journeys/check.py`, `journeys/follow.py`, `journey_answers.py`, `api.py`, `mcp_server.py`, `main.py` | take figures from the service |
| `.../stride.py`, `settings.py`, `models.py` | the per-stop history calls and their settings go |
| `.../migrate.py` | no lock when nothing is pending |
| `services/web/src/lib/use-journey.ts`, `components/journey-legs.tsx` | no grey bar, no polling |
| `deploy/systemd/punto-history.service`, `punto-history.timer` | new |
| `.github/workflows/deploy.yml`, `deploy/setup.sh`, `deploy/check-workflows.py`, `deploy/test-setup.sh` | import before restart, units, speed-ups |

---

### Task 1: The table and the import

**Files:** create `009_ride_history.sql`, `import_history.py`, `tests/history_helpers.py`, `tests/test_import_history.py`; modify `settings.py`, `models.py`, `tests/conftest.py`, `tests/test_migrations.py`.

**Interfaces**
- Consumes: `Store`, `DirStore`, `S3Store`, `Manifest`, `DAYS` (`history_store.py`); `plain_url` (`migrate.py`).
- Produces:
  - Table `ride_history(line_ref int, stop_code int, day date, start_min smallint[], observed_s int[], planned_s int[])`, primary key `(line_ref, stop_code, day)`, partitioned by range of `day`. Table `history_days(day date primary key, revision int, n_rows int, imported_at timestamptz)`.
  - `import_days(db_url: str, store: Store, settings: Settings, *, now: Callable[[], datetime], free_gb: Callable[[], float]) -> list[date]`: the days imported, newest first.
  - `ImportFailed(Exception)`; `main(argv: list[str] | None = None) -> int` with `--dir PATH` to read a folder instead of S3.
  - Test helper `write_history(db_url: str, days: dict[date, dict[tuple[int, int], list[tuple[int, int, int]]]], *, imported_at: datetime) -> None`: per day and (line, stop code), the buses as (start_min, observed_s, planned_s).

**How a day goes in** (this order keeps readers unblocked):
1. Take a session advisory lock of its own (key `7203002`), waiting for another run to finish.
2. Wanted: the newest 30 days of those in S3 and those in the database together. Import the ones missing here or with a higher revision in S3, newest first.
3. Check free space, then the file's SHA-256 against the manifest.
4. In one transaction: create a standalone table `ride_history_<yyyymmdd>_r<revision>` with `LIKE ride_history INCLUDING ALL` and a `CHECK (day = ...)`; `COPY`; compare the row count with the manifest; `ANALYZE`. Then `SET LOCAL lock_timeout = '5s'`, drop the day's old partition if there is one, `ATTACH PARTITION`, upsert `history_days`. Never `CREATE TABLE ... PARTITION OF` before the `COPY`: it locks readers out until the commit.
5. After each day, drop the partitions and `history_days` rows that are no longer among the newest 30.

- [ ] **Step 1: Write the failing tests** in `tests/test_import_history.py`, with a `DirStore` in `tmp_path`:
  - `test_missing_days_are_imported_newest_first`
  - `test_imported_rows_equal_the_file`: arrays read back equal those written, including a one-bus row.
  - `test_nothing_new_reads_no_day_file`: a second run returns `[]` and calls `store.get` only for manifests.
  - `test_higher_revision_replaces_the_day`, `test_same_revision_is_left_alone`
  - `test_day_without_a_manifest_is_ignored`
  - `test_bad_checksum_changes_nothing`, `test_wrong_row_count_changes_nothing`: `ImportFailed`; the day's earlier revision is still readable; no leftover table.
  - `test_a_bad_day_does_not_stop_the_others`: the other days are in, then `ImportFailed` names the bad one.
  - `test_old_day_goes_only_when_replaced`: 30 days here and nothing new: 30 stay, however old. One new day: exactly the oldest goes.
  - `test_low_disk_stops_before_downloading`: `free_gb=lambda: 7.9` gives `ImportFailed` matching `free`, and no day file is read.
  - `test_readers_are_not_blocked_during_the_copy`: with the copy paused, a `SELECT` on `ride_history` from another connection with `statement_timeout = 500` succeeds.
  - `test_second_run_waits_for_the_first`: with the lock held elsewhere and a short `lock_timeout`, nothing is imported.
  - `test_main_without_a_bucket_does_nothing`: exit 0, prints `HISTORY_BUCKET isn't set`. `test_main_reports_failure`: exit 1.
- [ ] **Step 2:** `cd services/transit && uv run pytest tests/test_import_history.py -q`. Expected: fails, no module `transit.import_history`.
- [ ] **Step 3:** Write the migration. It creates only; `stop_stats` stays (change 1). Remove `StopStat` and `StopStatRun` from `models.py`, add `RideHistory` and `HistoryDay`. In `test_migrations.py` add `009_ride_history` to `ALL_VERSIONS`, renumber that file's made-up `009_*` and `010_*` to `010_*` and `011_*`, and check the new tables. `conftest.timetable_db` also empties the history: drop every partition, truncate `history_days`.
- [ ] **Step 4:** Write `import_history.py` and the settings. Free space is `shutil.disk_usage("/").free`. One log line per day: rows, seconds, days now held.
- [ ] **Step 5:** `uv run pytest tests/test_import_history.py tests/test_migrations.py tests/test_settings.py -q`. Expected: all pass.

### Task 2: Figures read from the history

**Files:** modify `reliability.py`, `tests/test_reliability_rules.py`; rewrite `tests/test_reliability_service.py`; delete `tests/reliability_fakes.py`.

**Interfaces**
- Consumes: the tables and `write_history` from Task 1; `day_bounds` (`history.py`).
- Produces:
  - `type Pair = tuple[int, int]` (line_ref, stop code).
  - `Run(computed_at: datetime, window_from: date, window_to: date)`, `Report(status, run, cells)`: unchanged.
  - `ReliabilityService(engine: AsyncEngine, settings: Settings)` with `async reports(pairs: Iterable[Pair]) -> dict[Pair, Report]`, `async get(line_ref: int, code: int) -> Report`, `async start() -> None` (the warm-up, in the background), `async aclose() -> None`.
  - `usable_figure(report: Report, at: datetime, *, settings: Settings, now: datetime) -> Figure | None`: moved here from `journeys/plan.py`, no longer async.
  - `measure_at(firsts: list[tuple[int, int, int]], code: int) -> int`: from (first stop, second stop, number of trips), where to measure.

**How it reads**
- Each call first reads one stamp: `gtfs.feed.loaded_at`, plus the count, oldest day, newest day and newest `imported_at` of `history_days`. A new stamp empties the memory. Read it **before** the rows, so new rows are never kept under a newer stamp than theirs.
- The missing pairs are read in one query, joining `ride_history` to `unnest(lines, codes)`.
- A bus's planned moment is local midnight (`day_bounds(day)[0]`) + `start_min` minutes + `planned_s` seconds, in real elapsed time; its delay is `observed_s - planned_s`. Buses more than `live_max_delay_minutes` off are left out. Then the existing `aggregate`.
- A line's first two stops: per trip, a `LATERAL` over `gtfs.stop_times` ordered by `seq`, limit 2, grouped. Kept per line. A line with no trips is measured at the stop asked for.
- Under `history_min_days` days in the database: `unavailable`. Otherwise `ready`, with `computed_at` = newest `imported_at`.
- The warm-up reads each partition and its index once, on its own connection without the 2 s statement timeout. A failure is logged and nothing else.

- [ ] **Step 1: Write the failing tests.** Reuse the known answer of spec §9: ten weekday buses on line 106 at stop 30003, planned 09:20, 6 within 5 minutes, giving 60%, median 180 s, p90 720 s.
  - `test_known_sample`: `ready` with those cells.
  - `test_same_figures_through_file_import_and_read`: `day_table`'s csv through `import_days` and `get` equals `aggregate` on the same buses.
  - `test_first_stop_is_measured_at_the_second`: stop 30002 gives stop 30003's cells.
  - `test_line_without_trips_today_still_answers`, `test_no_buses_is_ready_with_no_cells`
  - `test_too_few_days_is_unavailable`: 6 days `unavailable`, 7 days `ready`.
  - `test_more_than_90_minutes_off_is_left_out`
  - `test_bus_after_midnight_counts_on_its_own_day`: start 23:50 on Thursday, planned 00:10, lands in `fri` hour 0.
  - `test_clock_change_day`: 2026-10-25, a bus after the change lands in the right local hour.
  - `test_second_read_is_from_memory`: no `ride_history` query (count statements with an SQLAlchemy event).
  - `test_new_day_refreshes_the_memory`, `test_new_timetable_refreshes_the_first_stops`
  - `test_many_pairs_are_one_query`, `test_memory_is_capped`
  - `test_old_history_gives_no_usable_figure`: newest day 8 days before `now` gives `None` even when imported a minute ago; 7 days gives the figure.
  - `test_warm_up_failure_is_only_logged`
- [ ] **Step 2:** `uv run pytest tests/test_reliability_service.py tests/test_reliability_rules.py -q`. Expected: the new tests fail.
- [ ] **Step 3:** Implement. Delete `TripCall`, `measure_plan`, `observations`, `stored`, `_store`, `_line_trips` and the jobs. `aggregate`, `select` and `day_type_of` don't change.
- [ ] **Step 4:** Run the same command. Expected: all pass.

### Task 3: Everything asks the service; the Stride path goes

**Files:** modify the consumers in the table above, `stride.py`, `settings.py`, `main.py`; tests `conftest.py`, `test_reliability_api.py`, `test_arrivals_api.py`, `test_journey_plan.py`, `test_journey_checks_api.py`, `test_mcp.py`, `test_settings.py`; delete `test_stride_history.py`.

**Interfaces**
- Consumes: `reports`, `get`, `usable_figure` from Task 2.
- Produces:
  - `judge(journey, reports: dict[Pair, Report], *, settings, now, live_available, checked=True, broken=None) -> PlannedOption`: no longer async, no connection.
  - `pairs_of(journey: Journey) -> set[Pair]` in `journeys/plan.py`: each leg's boarding stop, and the incoming line at each change's alighting stop.
  - `plan_journeys`, `arrivals` and `arrivals`' callers take `reliability: ReliabilityService`; `check_journey` keeps its parameter and loses `open_card`.

- [ ] **Step 1: Write the failing tests.** `reliability_client` now fills the tables with `write_history`; `client.fake` and `client.finish` go.
  - `test_reliability_api.py`: the first request is already `ready`, `retry_after_s` null, the same body as today's ready answer; `unavailable` with too little history.
  - `test_plan_reads_all_figures_in_one_query`, and `test_card_is_answered_from_memory_after_a_plan`: after `POST /v2/trip-plans`, `GET /v1/reliability` for its first leg reads no `ride_history`.
  - `test_plan_can_be_green_without_opening_a_card`
  - `test_arrivals_api.py`: the colour tests write history instead of `stop_stats`.
  - `test_journey_checks_api.py`: `open: true` is still accepted and changes nothing.
  - `test_no_history_request_to_stride`: a plan, a check, arrivals and reliability with Stride mocked: no call to `/siri_rides/list` or `/siri_ride_stops/list`.
- [ ] **Step 2:** Run those files. Expected: the new tests fail.
- [ ] **Step 3:** Implement. In `plan_journeys` collect `pairs_of` for all chosen options and call `reports` once before judging. `main.py` starts the warm-up when `history_warm_up` is true; `conftest` turns it off.
- [ ] **Step 4:** Remove from `stride.py`: `stop_history`, `_ride_ids`, `_stop_id`, `_passage`, `Passage` and their fields. Keep `_list` and `positions_between`: the nightly download uses them. Remove the settings `stats_max_age_hours`, `reliability_batch_size`, `reliability_parallel`, `reliability_max_jobs`, `reliability_max_pending`, `reliability_keep_share`, `reliability_job_timeout_s`, `reliability_retry_minutes`, `reliability_poll_seconds`. Rename `reliability_stride_timeout_s` to `history_stride_timeout_s`.
- [ ] **Step 5:** Regenerate the contract with `uv run python -m transit.openapi ../../contracts/openapi/transit.json`. Expected: no change of shape.
- [ ] **Step 6:** The whole transit suite, split in two parallel runs on two test databases as in PR 1, with coverage. Expected: all pass, 100%.

### Task 4: The card

**Files:** modify `use-journey.ts`, `journey-legs.tsx` and their tests.

- [ ] **Step 1: Write the failing tests.**
  - `every card asks for its percentages when it appears`: a closed card requests reliability for each leg (replaces the assertion that it doesn't).
  - `opening a card asks for nothing new`
  - `figures are asked for once`: after 95 s, still one request per leg.
  - `a failed or unavailable figure is asked again after 30 s`
  - `a new journey never shows the former one's percentage`: after switching journeys, `reliability` is empty until the new answer.
  - `no loading animation in any state`: `JourneyLegs` with `undefined`, `null`, `unavailable`, `calculating` and `ready`: no `.animate-pulse`, no `role="status"`; with `undefined` the line keeps its height (a non-breaking space).
- [ ] **Step 2:** `cd services/web && npm test`. Expected: those fail.
- [ ] **Step 3:** Implement. The hook's reliability effect depends on the journey and `active`, no longer on `open`. `calculating` shows as `noFigures`.
- [ ] **Step 4:** `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`. Expected: all pass.

### Task 5: Deploy and startup

**Files:** create the two units; modify `deploy.yml`, `setup.sh`, `check-workflows.py`, `test-setup.sh`, `migrate.py`, `tests/test_migrations.py`.

- [ ] **Step 1: Write the failing tests** in `test_migrations.py`, with the schema lock held by another connection:
  - `test_nothing_pending_does_not_wait_for_a_load`: `upgrade` returns `[]` within 2 s.
  - `test_pending_migration_waits_for_a_load`: `upgrade` hasn't applied it while the lock is held, and applies it once released.
  - An edited migration is still refused without the lock.
- [ ] **Step 2:** In `migrate.py`, compare the files with `schema_migrations` before taking the lock and return `[]` when nothing is pending. After taking the lock, read the table again as today.
- [ ] **Step 3:** `punto-history.service`: `Type=oneshot`, `User=ubuntu`, `Nice=10`, after `postgresql.service` and `network-online.target`, runs `uv run --no-sync python -m transit.import_history`, `TimeoutStartSec=60min`. `punto-history.timer`: `OnBootSec=30s`, `OnUnitInactiveSec=30min`.
- [ ] **Step 4:** `deploy.yml`, in this order: pull; `uv sync`; `HISTORY_BUCKET` into transit's `.env` if the variable is set and the line is missing; migrate; **import**; web; units and timers (`punto-history.timer` too); restart; health. A failed import ends the deploy there. `timeout-minutes: 60`, and `ServerAliveInterval=30` on the SSH call.
- [ ] **Step 5:** Web packages: skip `npm ci` when `node_modules/.punto-lock` holds the SHA-256 of `package-lock.json` plus the Node version; write it only after a successful `npm ci`.
- [ ] **Step 6:** `setup.sh` enables and starts `punto-history.timer`. `check-workflows.py` checks that the import comes after the migration and before the restart, that the timer is enabled, and that the limit is 60 minutes. `test-setup.sh` checks the two units.
- [ ] **Step 7:** `uv run pytest tests/test_migrations.py -q` and `bash deploy/check.sh`. Expected: all pass. The full `test-setup.sh` needs Docker: run it if it is available, else say it wasn't run.

### Task 6: Documents

- [ ] The design: the measurements and the seven changes above.
- [ ] `docs/spec.md`: §3 (30 days for every line; not computed on expanding), §5 (the skeleton edge case goes), §6 (`ride_history`, `history_days`), §7 (the timer), §9 (tests), §10 ("< 10 s the first time" goes).
- [ ] `docs/workflow.md` step 14d, `CLAUDE.md` (the command), `deploy/README.md` (the timer; what to do when an import fails), and the `stride-api` skill (the three-call reliability recipe is history).
- [ ] From the repo root: `uv run --project services/transit ruff check .` and `ruff format --check .`.
- [ ] One fresh reviewer (`model: "sonnet"`) on the whole branch, then fixes.

### Task 7: By hand

- [ ] **Before merging:** S3 has a manifest for every day more than 3 days old, and at least 27 of the 30.
- [ ] Real days from S3 into the development database: time, size, and the percentages for line 40 at stop 21426.
- [ ] The owner merges, with the server on and its timetable load finished. The deploy imports first.
- [ ] On the server: import time per day, `df -h /` before and after, and `/v1/reliability` for 50 random pairs: 95% under 100 ms.
- [ ] After a stop and start: the first plan and the first card. Record the results in the design.
- [ ] **Later PR:** drop `stop_stats` and `stop_stats_runs`.
