# Nightly timetable load Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `python -m transit.load_timetable` downloads the Ministry of Transport GTFS file when it changed, keeps buses only, and atomically replaces the timetable in a `gtfs` schema.

**Architecture:** `gtfs_feed.py` knows the URL, file names and columns: it downloads and streams filtered rows as tuples. `timetable.py` copies those tuples into a fresh `gtfs_new` schema (tables cloned from `gtfs` with `LIKE … INCLUDING ALL`), prunes and verifies in SQL, then swaps schemas in one transaction. `load_timetable.py` is the CLI that ties them together.

**Tech Stack:** Python 3.14, psycopg 3 (`COPY`), httpx (download), respx (tests), Postgres (local, no Docker), pytest.

**Spec:** [docs/superpowers/specs/2026-12-07-timetable-load-design.md](../specs/2026-12-07-timetable-load-design.md); product spec [docs/spec.md](../../spec.md); step 1 code in `services/transit/`.

## Global Constraints

- Source URL `https://gtfs.mot.gov.il/gtfsfiles/israel-public-transportation.zip` (setting `gtfs_url`); `gtfs_timeout_s = 120`.
- Buses only: `route_type = 3`. Stops: all rows, pruned to those used by a kept stop time (changed during build: buses stop at station rows).
- Times: seconds since service-day midnight, local; `HH:MM:SS` may exceed 24 (`29:05:59` → 104,759; `24:30:00` → 88,200).
- Outside the `gtfs` schema a stop is identified by its sign `code`; `gtfs.stops.code` is indexed, not unique (changed during build: platforms share a code; migration 003).
- Loads are atomic: readers see old or new, never partial; any failure leaves `gtfs` unchanged and no `gtfs_new`/`gtfs_old` schema behind.
- Refuse a feed whose calendar does not cover `today` (local date), or with fewer than half the previous bus routes unless `--allow-shrink`. `--force` only skips the not-modified check.
- Tests never touch the network: HTTP is mocked with `respx`; the feed is the hand-made fixture.
- Migrations are plain SQL (`NNN_*.sql`), never edited once applied. **Claude never runs `git`**; each task ends with a checkpoint for the user to commit.

## Review Focus

1. Real CSV quirks: UTF-8 BOM on the header, a stop name containing a quoted comma, CRLF line ends → parsed correctly. *(Task 2)*
2. Empty optional fields (`route_long_name`, `trip_headsign`, `direction_id`, `pickup_type`) → stored as empty/NULL/0, no crash. *(Task 2)*
3. Times written `H:MM:SS` (one-digit hour, allowed by GTFS) → parsed like `HH:MM:SS`. *(Task 2)*
4. Two loads at once (timer + a manual run) → the second fails fast with a clear error; the first finishes; data intact. *(Task 3)*
5. A download that arrives truncated (not a valid zip) → load fails, old timetable kept, temp file removed. *(Task 4)*

---

### Task 1: Migration 002 — the `gtfs` schema

**Files:**
- Create: `services/transit/src/transit/migrations/002_gtfs_timetable.sql`
- Modify: `services/transit/src/transit/models.py` (drop `Stop`, `Route`, `Trip`, `StopTime`; add GTFS models with `schema="gtfs"`; keep `StopStat`)
- Modify: `services/transit/tests/test_migrations.py`

**Interfaces:**
- Produces: tables in schema `gtfs` exactly as below (Tasks 3–4 rely on names and column order).

| Table | Columns, in this order | Keys / index |
|---|---|---|
| `gtfs.routes` | `line_ref int`, `agency_id int`, `short_name text`, `long_name text` | PK `line_ref` |
| `gtfs.stops` | `id int`, `code int`, `name text`, `lat float8`, `lon float8` | PK `id`; UNIQUE `code` |
| `gtfs.calendar` | `service_id int`, `sun bool`, `mon bool`, `tue bool`, `wed bool`, `thu bool`, `fri bool`, `sat bool`, `start_date date`, `end_date date` | PK `service_id` |
| `gtfs.trips` | `id text`, `line_ref int`, `service_id int`, `headsign text`, `direction_id smallint` (nullable) | PK `id`; index `line_ref` |
| `gtfs.stop_times` | `trip_id text`, `seq int`, `stop_id int`, `arrival_s int`, `departure_s int`, `pickup_type smallint`, `drop_off_type smallint` | PK (`trip_id`, `seq`); index (`stop_id`, `departure_s`) |
| `gtfs.feed` | `last_modified timestamptz` (nullable), `loaded_at timestamptz`, `start_date date`, `end_date date`, `n_routes int`, `n_stops int`, `n_trips int`, `n_stop_times int` | no key (0 or 1 row) |

All columns `NOT NULL` except those marked nullable. No foreign keys. Migration also `DROP TABLE public.stop_times, public.trips, public.routes, public.stops`.

- [ ] **Step 1: Update the tests** in `test_migrations.py`: `TABLES` becomes `{"stop_stats"}` in `public`; add

```python
GTFS = {"routes", "stops", "calendar", "trips", "stop_times", "feed"}


def test_upgrade_creates_gtfs_schema(test_db_url):
    upgrade(test_db_url)
    insp = inspect(create_engine(test_db_url))  # dispose as the other tests do
    assert set(insp.get_table_names(schema="gtfs")) == GTFS
    assert not {"stops", "routes", "trips", "stop_times"} & set(insp.get_table_names())
    ix = {i["name"]: i["column_names"] for i in insp.get_indexes("stop_times", schema="gtfs")}
    assert ["stop_id", "departure_s"] in ix.values()
    assert any(
        u["column_names"] == ["code"] for u in insp.get_unique_constraints("stops", schema="gtfs")
    )
```

`test_upgrade_twice_is_noop` expects `["001_initial", "002_gtfs_timetable"]` then `[]`. `test_models_match_schema` compares each model table with `insp.get_columns(table.name, schema=table.schema)`. The test-made migrations in `mig_dir` tests become `003_*`/`004_*`.

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_migrations.py -q` → FAIL (no `gtfs` schema).
- [ ] **Step 3: Write `002_gtfs_timetable.sql`** (`CREATE SCHEMA gtfs;` + the tables above, constraint names `pk_<table>`, `uq_stops_code`, indexes `ix_trips_line_ref`, `ix_stop_times_stop_id_departure_s`) and update `models.py` to match.
- [ ] **Step 4: Run** the whole suite → all pass. `uv run --package transit python -m transit.migrate` on the dev DB → `Applied: 002_gtfs_timetable`.
- [ ] **Step 5: Checkpoint.** The user reviews and commits.

---

### Task 2: GTFS reader and the tiny fixture

**Files:**
- Create: `services/transit/src/transit/gtfs_feed.py`
- Create: `services/transit/tests/fixtures/gtfs/tiny/{routes,stops,calendar,trips,stop_times,agency}.txt`
- Create: `services/transit/tests/gtfs_helpers.py` (`make_feed`)
- Create: `services/transit/tests/test_gtfs_feed.py`

**Interfaces:**
- Produces (`transit.gtfs_feed`):
  - `REQUIRED_FILES = ("routes.txt", "stops.txt", "calendar.txt", "trips.txt", "stop_times.txt")`
  - `class FeedError(Exception)`
  - `parse_gtfs_time(value: str) -> int` (seconds; accepts `H:MM:SS` and hours ≥ 24; raises `FeedError` on anything else)
  - `class Feed`: `Feed(path: Path)` opens the zip (raises `FeedError` if not a zip or a required file is missing); methods yield tuples in the Task 1 column order:
    - `routes() -> Iterator[tuple]` — `route_type == "3"` only
    - `stops() -> Iterator[tuple]` — `location_type` `0` or empty only
    - `calendar() -> Iterator[tuple]` — dates as `datetime.date`
    - `trips(line_refs: set[int]) -> Iterator[tuple]` — empty `direction_id` → `None`, empty headsign → `""`
    - `stop_times(trip_ids: set[str]) -> Iterator[tuple]` — empty `pickup_type`/`drop_off_type` → `0`
  - Files are read streaming (`zipfile` + `io.TextIOWrapper(..., encoding="utf-8-sig", newline="")` + `csv.DictReader`), never extracted to disk.
- Test helper `tests/gtfs_helpers.py`: `make_feed(tmp_path: Path, replace: dict[str, str] | None = None, drop: tuple[str, ...] = ()) -> Path` zips the `tiny/` files (with `replace` substituting whole file contents, `drop` omitting files) and returns the zip path.

**Fixture content** (`tiny/`, written with a UTF-8 BOM on `stops.txt` and CRLF line ends in `trips.txt`, per Review Focus 1):
- routes: `101` bus short `1`; `102` bus short `2`, empty `route_long_name`; `900` train (`route_type` 2).
- stops: `10`/code `21001`, `11`/`21002` named `"Azrieli, Tel Aviv"` (quoted comma), `12`/`21003`, `13`/`21004`, `14`/`21005`, `15`/`21006` (used by no trip), `16`/`29999` (train only), `90`/code `21001`, `location_type` 1 (station).
- calendar: service `1` Sun–Thu, service `2` Fri–Sat, both `20261201`–`20270131`.
- trips: `t1` (101, svc 1), `t2` (101, svc 2, empty headsign, empty `direction_id`), `t3` (102, svc 1), `t9` (900, svc 1).
- stop_times: `t1`: 10 `8:00:00` (one-digit hour), 11 `08:10:00`, 12 `08:20:00`; `t2`: 10 `09:00:00`, 12 `09:20:00` (empty `pickup_type`); `t3`: 13 `23:50:00`, 14 `24:30:00`; `t9`: 16 `07:00:00`, 10 `07:30:00`.

- [ ] **Step 1: Write the failing tests** in `test_gtfs_feed.py`:

```python
@pytest.mark.parametrize(
    "text,secs", [("00:00:00", 0), ("8:00:00", 28800), ("24:30:00", 88200), ("29:05:59", 104759)]
)
def test_parse_gtfs_time(text, secs):
    assert parse_gtfs_time(text) == secs


@pytest.mark.parametrize("bad", ["", "8:00", "aa:00:00", "08:60:00"])
def test_parse_gtfs_time_rejects(bad):
    with pytest.raises(FeedError):
        parse_gtfs_time(bad)


def test_buses_only(tmp_path):
    feed = Feed(make_feed(tmp_path))
    assert [r[0] for r in feed.routes()] == [101, 102]
    assert [t[0] for t in feed.trips({101, 102})] == ["t1", "t2", "t3"]


def test_stations_excluded_and_quoted_comma_kept(tmp_path):
    stops = {s[0]: s for s in Feed(make_feed(tmp_path)).stops()}
    assert 90 not in stops and stops[11][2] == "Azrieli, Tel Aviv"


def test_empty_optional_fields(tmp_path):
    feed = Feed(make_feed(tmp_path))
    t2 = next(t for t in feed.trips({101}) if t[0] == "t2")
    assert t2[3] == "" and t2[4] is None
    st = [r for r in feed.stop_times({"t2"})]
    assert st[1][5] == 0


def test_stop_times_filtered_and_seconds(tmp_path):
    rows = list(Feed(make_feed(tmp_path)).stop_times({"t3"}))
    assert [(r[2], r[4]) for r in rows] == [(13, 85800), (14, 88200)]


def test_calendar_dates(tmp_path):
    cal = list(Feed(make_feed(tmp_path)).calendar())
    assert cal[0][8:] == (date(2026, 12, 1), date(2027, 1, 31))


def test_missing_file(tmp_path):
    with pytest.raises(FeedError, match="stop_times.txt"):
        Feed(make_feed(tmp_path, drop=("stop_times.txt",)))


def test_not_a_zip(tmp_path):
    p = tmp_path / "x.zip"
    p.write_bytes(b"PK\x03\x04truncated")
    with pytest.raises(FeedError):
        Feed(p)
```

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_gtfs_feed.py -q` → FAIL (import error).
- [ ] **Step 3: Write the fixture files, `make_feed`, and `gtfs_feed.py`** per Interfaces.
- [ ] **Step 4: Run** → all pass; ruff clean.
- [ ] **Step 5: Checkpoint.**

---

### Task 3: Atomic load into Postgres

**Files:**
- Create: `services/transit/src/transit/timetable.py`
- Create: `services/transit/tests/test_timetable.py`
- Modify: `services/transit/tests/conftest.py` (fixture `timetable_db`)

**Interfaces:**
- Consumes: `Feed`, `FeedError` (Task 2); `transit.migrate.plain_url`, `upgrade` (step 1); Task 1 tables.
- Produces (`transit.timetable`):
  - `class LoadError(Exception)`
  - `@dataclass(frozen=True) class FeedInfo: last_modified: datetime | None; start_date: date; end_date: date; n_routes: int; n_stops: int; n_trips: int; n_stop_times: int`
  - `current_feed(db_url: str) -> FeedInfo | None` (the `gtfs.feed` row, or None)
  - `load(db_url: str, feed_path: Path, *, today: date, last_modified: datetime | None = None, allow_shrink: bool = False) -> FeedInfo`
- Fixture `timetable_db(test_db_url)`: runs `upgrade`, truncates all `gtfs` tables, drops `gtfs_new`/`gtfs_old` if present; yields `test_db_url`.

Load sequence (one psycopg connection, autocommit off, except the final swap):
1. `pg_try_advisory_lock(7203001)`; if false → `LoadError("another timetable load is running")`. Release at the end.
2. `DROP SCHEMA IF EXISTS gtfs_new CASCADE; CREATE SCHEMA gtfs_new;` then for each table `CREATE TABLE gtfs_new.<t> (LIKE gtfs.<t> INCLUDING ALL)`.
3. `COPY gtfs_new.<t> FROM STDIN` from `routes()`, `stops()`, `calendar()`, `trips(line_refs)`, `stop_times(trip_ids)` (collect `line_refs` and `trip_ids` from what was copied). A `psycopg` error (e.g. duplicate `code`) → `LoadError`.
4. Prune in SQL: delete trips with fewer than 2 stop times (and their stop times); delete stops used by no stop time.
5. Verify in SQL, each failure → `LoadError` naming the check: a stop time whose `stop_id` is not in stops; a trip whose `service_id` is not in calendar; `min(start_date) <= today <= max(end_date)` false → "does not cover today"; `n_routes == 0`; previous `n_routes` exists and new `< previous / 2` and not `allow_shrink` → "shrink".
6. Insert the `gtfs_new.feed` row; commit.
7. Swap in one transaction with `SET LOCAL lock_timeout = '5s'`: `ALTER SCHEMA gtfs RENAME TO gtfs_old; ALTER SCHEMA gtfs_new RENAME TO gtfs; DROP SCHEMA gtfs_old CASCADE`.
8. On any exception before the swap: `DROP SCHEMA IF EXISTS gtfs_new CASCADE`, re-raise as `LoadError` (keep `FeedError` as is).

- [ ] **Step 1: Write the failing tests** (`TODAY = date(2026, 12, 7)`):

```python
def test_load_fixture(timetable_db, tmp_path):
    info = load(timetable_db, make_feed(tmp_path), today=TODAY)
    assert (info.n_routes, info.n_trips, info.n_stop_times, info.n_stops) == (2, 3, 7, 5)
    assert q(timetable_db, "select departure_s from gtfs.stop_times where trip_id='t3' and stop_id=14") == 88200
    assert q(timetable_db, "select count(*) from gtfs.stops where id in (15, 16, 90)") == 0

def test_reload_replaces(timetable_db, tmp_path): ...  # 2nd load with t3 removed → n_trips 2, feed.loaded_at newer
def test_unknown_stop_keeps_old(timetable_db, tmp_path): ...  # stop_times row with stop_id 999 → LoadError("stop"); old counts intact; no gtfs_new
def test_duplicate_code_keeps_old(timetable_db, tmp_path): ...  # second stop with code 21002 → LoadError; old intact
def test_missing_file_keeps_old(timetable_db, tmp_path): ...  # drop stop_times.txt → FeedError; old intact
def test_not_covering_today(timetable_db, tmp_path): ...  # today=date(2027, 3, 1) → LoadError("today")
def test_shrink_guard(timetable_db, tmp_path): ...  # previous 2 routes; feed with only 101 is fine (1 >= 2/2); stub previous n_routes=10 in gtfs.feed → LoadError("shrink"); allow_shrink=True loads
def test_concurrent_load_fails_fast(timetable_db, tmp_path):  # Review Focus 4
    # hold pg_advisory_lock(7203001) on a separate connection
    with pytest.raises(LoadError, match="another"): load(timetable_db, make_feed(tmp_path), today=TODAY)
def test_readers_never_blocked_or_partial(timetable_db, tmp_path):
    # load once; then reload in a thread while the main thread runs
    # `select count(*) from gtfs.stop_times` 50x on its own connection with statement_timeout 1s;
    # every read succeeds and returns 7 (old) or the new count, never 0
```

`q(url, sql)` is a small helper in the test file returning the first column of the first row.

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_timetable.py -q` → FAIL (import error).
- [ ] **Step 3: Implement `timetable.py`** per the sequence.
- [ ] **Step 4: Run** → all pass; whole suite passes.
- [ ] **Step 5: Checkpoint.**

---

### Task 4: Download and CLI

**Files:**
- Modify: `services/transit/src/transit/gtfs_feed.py` (add `download`)
- Modify: `services/transit/src/transit/settings.py` (`gtfs_url`, `gtfs_timeout_s`)
- Create: `services/transit/src/transit/load_timetable.py`
- Create: `services/transit/tests/test_load_timetable.py`
- Modify: `services/transit/pyproject.toml` (dependency `httpx`), root dev group (`respx`)

**Interfaces:**
- Consumes: `load`, `current_feed`, `LoadError` (Task 3); `Feed`, `FeedError` (Task 2).
- Produces:
  - `gtfs_feed.DownloadError(Exception)`
  - `gtfs_feed.download(url: str, dest: Path, *, if_modified_since: datetime | None, timeout_s: float) -> datetime | None | Literal["not-modified"]` — streams to `dest`; sends `If-Modified-Since` (HTTP date) when given; 304 → `"not-modified"`; returns the response's `Last-Modified` parsed (or None); timeout / transport error / non-2xx → `DownloadError` and `dest` removed.
  - `load_timetable.main(argv: list[str] | None = None, *, today: date | None = None) -> int`; `python -m transit.load_timetable [--file PATH] [--force] [--allow-shrink]`. `today` defaults to `datetime.now(ZoneInfo("Asia/Jerusalem")).date()`. Downloads into a `tempfile.TemporaryDirectory` (removed afterwards). Exit 0: loaded (prints counts and date range) or `"Timetable not modified"`; exit 1: `DownloadError`, `FeedError`, `LoadError` (prints the message to stderr).

- [ ] **Step 1: Write the failing tests** (HTTP via `respx.mock`, `URL = Settings().gtfs_url`):

```python
def test_cli_loads_local_file(timetable_db_env, tmp_path):
    assert main(["--file", str(make_feed(tmp_path))], today=TODAY) == 0
def test_download_200_loads_and_stores_last_modified(...):  # Last-Modified header → gtfs.feed.last_modified equals it
def test_download_304_not_modified(...):  # second run sends If-Modified-Since, gets 304 → 0, loaded_at unchanged
def test_force_skips_if_modified_since(...):  # --force: request has no If-Modified-Since header
def test_download_500_keeps_old(...):  # → 1, counts unchanged
def test_download_timeout_keeps_old(...):  # respx side_effect httpx.ReadTimeout → 1
def test_truncated_download_keeps_old(...):  # Review Focus 5: 200 with b"PK\x03\x04junk" → 1, old kept, no temp file left
```

`timetable_db_env` sets `DATABASE_URL` to the test DB (and clears the `get_settings` cache) on top of `timetable_db`.

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_load_timetable.py -q` → FAIL.
- [ ] **Step 3: Implement** `download`, settings fields (`gtfs_url` default = the Ministry URL, `gtfs_timeout_s: float = 120`), and `load_timetable.py`. Add `httpx` to transit's dependencies and `respx` to the root dev group.
- [ ] **Step 4: Run** → all pass; whole suite passes; regenerate the OpenAPI contract (unchanged expected).
- [ ] **Step 5: Checkpoint.**

---

### Task 5: Real-file run and docs

**Files:**
- Modify: `docs/spec.md` (§1 *Data*, §6 schedule row), `CLAUDE.md` (boundary line + command), `docs/workflow.md` (step 2 title/body; base Stride client into step 5; step 6 depends on 5), `docs/superpowers/specs/2026-12-07-timetable-load-design.md` (measured sizes)

- [ ] **Step 1: Load the real file into the dev DB:** `time uv run --package transit python -m transit.load_timetable --file israel-public-transportation.zip` → exit 0; record duration and printed counts.
- [ ] **Step 2: Measure size:** `select pg_size_pretty(sum(pg_total_relation_size(c.oid))) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='gtfs'` → record; run the load again and confirm it still succeeds (second swap).
- [ ] **Step 3: Spot-check:** a known stop by code (`21472`, Azrieli/Begin) exists; a trip past midnight has `departure_s > 86400`.
- [ ] **Step 4: Update docs:**
  - spec §1 *Data* → "schedule (GTFS) from the Ministry of Transport, downloaded nightly; live bus GPS and ride history from the Open Bus Stride API".
  - §6 schedule row → the `gtfs.*` tables, "loaded nightly from the Ministry of Transport GTFS file".
  - CLAUDE.md: "Only `transit/.../gtfs_feed.py` knows the Ministry GTFS URL and file format", and the command `uv run --package transit python -m transit.load_timetable`.
  - workflow: step 2 → "Nightly timetable load (Ministry GTFS)"; step 5 gains "base Stride client (`stride.py`: HTTP, timeouts, retries, `UNAVAILABLE`)"; step 6 depends on 5.
  - design facts table: the measured load time and size.
- [ ] **Step 5: Final CI-equivalent run:** `uv sync --locked --all-packages`; ruff; `cd services/transit && uv run --package transit pytest --cov=transit --cov-fail-under=80`; contract regenerated byte-identical.
- [ ] **Step 6: Checkpoint.** Hand over the list of files.
