# transit skeleton Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An empty `transit` service that starts, connects to Postgres, migrates its schema, reports errors as RFC 9457 problem+json, and passes the step-0 PR pipeline.

**Architecture:** A FastAPI app built by `create_app(settings)` in `services/transit/src/transit/`, a uv workspace member. SQLAlchemy 2 async engine (psycopg 3) for requests; Alembic (sync, same URL) for migrations. All errors go through one set of handlers that render `application/problem+json`.

**Tech Stack:** Python 3.14, FastAPI, uvicorn, pydantic-settings, SQLAlchemy 2 (asyncio), psycopg 3, Alembic, pytest + pytest-cov, Postgres 17 (Docker).

**Spec:** [docs/superpowers/specs/2026-12-06-transit-skeleton-design.md](../specs/2026-12-06-transit-skeleton-design.md), from [docs/spec.md](../../spec.md) §4, §6 and [docs/workflow.md](../../workflow.md) step 1.

> **Changed after build:** Docker and Alembic were replaced by local Postgres and plain SQL migrations; see the design doc's "Changed after build" section. Task 4 below describes the original Alembic version.

## Global Constraints

- Python `>=3.14`; package name `transit`; `uv_build` backend, src layout (as the root `pyproject.toml` template).
- Port **8001**. `GET /health` is unversioned. No `/v1/` endpoints in this step.
- Error media type exactly `application/problem+json`; body fields `type`, `title`, `status`, `detail`, `instance`, `code`; `code` ∈ `VALIDATION` (422), `NOT_FOUND` (404), `UNAVAILABLE` (503), `INTERNAL` (500).
- Settings: no env prefix, read from `services/transit/.env` (user decision after Task 6); thresholds only in `Settings`.
- DB URL scheme `postgresql+psycopg://`. Dev DB `punto`, test DB `punto_test`, user/password `punto`/`punto` locally and in CI only.
- Tests hit a real Postgres; they never call Stride or the network beyond localhost.
- **Claude never runs `git`.** Each task ends with a checkpoint where the user reviews and commits.

## Review Focus

1. Wrong method on a real route (`POST /health`) → 405 as problem+json, not FastAPI's default `{"detail": ...}`. *(Task 2)*
2. A database that never answers (black-holed host) → `/health` returns 503 within ~3 s instead of hanging. *(Task 3)*
3. Error bodies leaking internals: a DB failure must not echo the connection URL/password or SQL. *(Task 3)*
4. Deploy runs `transit.migrate` on every release → running it twice is a no-op. *(Task 4)*
5. A malformed env var (`TRANSIT_GPS_FRESH_MINUTES=abc`) → startup fails with a validation error naming the field, not a silent default. *(Task 1)*

---

### Task 1: Package and settings

**Files:**
- Create: `services/transit/pyproject.toml`
- Create: `services/transit/src/transit/__init__.py` (empty)
- Create: `services/transit/src/transit/settings.py`
- Create: `services/transit/tests/test_settings.py`
- Modify: `pyproject.toml` (root dev group: add `httpx`)
- Modify: `uv.lock` (via `uv lock`)

**Interfaces:**
- Produces: `transit.settings.Settings` (pydantic-settings `BaseSettings`, `env_prefix="TRANSIT_"`, `env_file=".env"`, `extra="ignore"`); `transit.settings.get_settings() -> Settings` (cached with `functools.lru_cache`).

`Settings` fields and defaults (spec values):

| Field | Type | Default |
|---|---|---|
| `database_url` | `str` | `"postgresql+psycopg://punto:punto@127.0.0.1:5432/punto"` |
| `port` | `int` | `8001` |
| `gps_fresh_minutes` | `float` | `2` |
| `gps_stale_minutes` | `float` | `5` |
| `on_time_pct_green` | `float` | `70` |
| `on_time_window_minutes` | `float` | `5` |
| `reliability_window_days` | `int` | `30` |
| `reliability_min_buses` | `int` | `20` |
| `gps_max_distance_m` | `float` | `200` |
| `stats_max_age_hours` | `float` | `24` |
| `stop_radius_m` | `float` | `500` |
| `walk_detour_factor` | `float` | `1.3` |
| `walk_speed_kmh` | `float` | `5` |
| `max_options` | `int` | `5` |

- [ ] **Step 1: Create `services/transit/pyproject.toml`**

`[project] name = "transit"`, `requires-python = ">=3.14"`, dependencies: `fastapi`, `uvicorn[standard]`, `pydantic-settings`, `sqlalchemy[asyncio]>=2`, `psycopg[binary]>=3.2`, `alembic`. `[project.scripts] transit = "transit.main:run"`. Build system `uv_build` as in the root template. `[tool.pytest.ini_options] testpaths = ["tests"]`. Add `httpx` to the root `dev` group (`uv add --dev httpx` at the root). Run `uv lock`.

- [ ] **Step 2: Write the failing tests** in `tests/test_settings.py`

```python
def test_defaults_match_spec(monkeypatch):
    for k in list(os.environ):
        if k.startswith("TRANSIT_"):
            monkeypatch.delenv(k)
    s = Settings(_env_file=None)
    assert (s.port, s.gps_fresh_minutes, s.gps_stale_minutes) == (8001, 2, 5)
    assert (s.on_time_pct_green, s.on_time_window_minutes) == (70, 5)
    assert (s.reliability_window_days, s.reliability_min_buses) == (30, 20)
    assert (s.gps_max_distance_m, s.stats_max_age_hours) == (200, 24)
    assert (s.stop_radius_m, s.walk_detour_factor, s.walk_speed_kmh, s.max_options) == (
        500,
        1.3,
        5,
        5,
    )


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("TRANSIT_ON_TIME_PCT_GREEN", "65")
    assert Settings(_env_file=None).on_time_pct_green == 65


def test_malformed_env_fails_naming_field(monkeypatch):  # Review Focus 5
    monkeypatch.setenv("TRANSIT_GPS_FRESH_MINUTES", "abc")
    with pytest.raises(ValidationError, match="gps_fresh_minutes"):
        Settings(_env_file=None)
```

- [ ] **Step 3: Run** `uv run --package transit pytest services/transit/tests/test_settings.py -v` → FAIL (`ModuleNotFoundError: transit.settings`).
- [ ] **Step 4: Implement `Settings` and `get_settings()`** in `settings.py` per the table.
- [ ] **Step 5: Run** the same command → 3 passed. `uv run ruff check . && uv run ruff format --check .` → clean.
- [ ] **Step 6: Checkpoint.** Stop; the user reviews and commits.

---

### Task 2: App factory and problem+json errors

**Files:**
- Create: `services/transit/src/transit/problems.py`
- Create: `services/transit/src/transit/main.py`
- Create: `services/transit/tests/test_problems.py`

**Interfaces:**
- Consumes: `Settings`, `get_settings()` (Task 1).
- Produces:
  - `transit.problems.PROBLEM_MEDIA_TYPE = "application/problem+json"`
  - `transit.problems.ProblemCode = Literal["VALIDATION", "NOT_FOUND", "UNAVAILABLE", "INTERNAL"]`
  - `class Problem(Exception)`: `__init__(self, code: ProblemCode, status: int, detail: str | None = None)`
  - `install_problem_handlers(app: FastAPI) -> None`
  - `transit.main.create_app(settings: Settings | None = None) -> FastAPI` (stores settings on `app.state.settings`; must not connect to the DB when called)
  - `transit.main.app = create_app()`; `transit.main.run() -> None` (uvicorn on `settings.port`, host `127.0.0.1`)

Body shape: `{"type": "about:blank", "title": <HTTP reason phrase>, "status": <int>, "detail": <str|null>, "instance": <request path>, "code": <ProblemCode>}`; validation adds `"errors": [{"loc": [...], "msg": "..."}]`.

Mapping (handlers for `Problem`, `RequestValidationError`, Starlette `HTTPException`, `Exception`):
- `Problem` → its own code and status.
- `RequestValidationError` → 422 `VALIDATION`.
- `HTTPException` 404 → `NOT_FOUND`; other 4xx → `VALIDATION` with that status; 5xx → `INTERNAL`.
- Any other `Exception` → 500 `INTERNAL`, `detail` = `"Internal error"` (log the traceback; never put it in the body).

- [ ] **Step 1: Write the failing tests** in `tests/test_problems.py`. A fixture builds `create_app()` and adds test-only routes: `GET /_t/int?n=` (`n: int`), `GET /_t/boom` (raises `RuntimeError("secret-internals")`), `GET /_t/gone` (raises `Problem("NOT_FOUND", 404, "no such stop")`). Use `TestClient(app, raise_server_exceptions=False)`.

```python
def assert_problem(r, status, code):
    assert r.status_code == status
    assert r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["status"] == status and body["code"] == code
    assert {"type", "title", "detail", "instance"} <= body.keys()
    return body


def test_validation(client):
    b = assert_problem(client.get("/_t/int?n=abc"), 422, "VALIDATION")
    assert b["errors"][0]["loc"][-1] == "n"


def test_unknown_route(client):
    b = assert_problem(client.get("/nope"), 404, "NOT_FOUND")
    assert b["instance"] == "/nope"


def test_raised_problem(client):
    assert assert_problem(client.get("/_t/gone"), 404, "NOT_FOUND")["detail"] == "no such stop"


def test_unexpected_exception_hides_internals(client):
    r = client.get("/_t/boom")
    assert_problem(r, 500, "INTERNAL")
    assert "secret-internals" not in r.text and "Traceback" not in r.text


def test_wrong_method(client):  # Review Focus 1
    assert_problem(client.post("/_t/int?n=1"), 405, "VALIDATION")
```

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_problems.py -v` → FAIL (import error).
- [ ] **Step 3: Implement** `problems.py` and `main.py` per Interfaces. Title from `http.HTTPStatus(status).phrase`.
- [ ] **Step 4: Run** → 5 passed; ruff clean.
- [ ] **Step 5: Checkpoint.** Stop; the user reviews and commits.

---

### Task 3: Database connection, `/health`, local and CI Postgres

**Files:**
- Create: `services/transit/src/transit/db.py`
- Create: `services/transit/src/transit/health.py`
- Modify: `services/transit/src/transit/main.py` (lifespan + router + DB error handler)
- Create: `services/transit/tests/conftest.py`
- Create: `services/transit/tests/test_health.py`
- Create: `deploy/docker-compose.yml`
- Create: `deploy/postgres-init/01-test-db.sql`
- Create: `.env.example`
- Modify: `.github/workflows/pr.yml` (python-test job: Postgres service + env)

**Interfaces:**
- Consumes: `create_app`, `Problem`, `Settings` (Tasks 1–2).
- Produces:
  - `transit.db.make_engine(url: str) -> AsyncEngine` (`pool_pre_ping=True`, `connect_args={"connect_timeout": 2}`)
  - `create_app` lifespan sets `app.state.engine = make_engine(settings.database_url)` and disposes it on shutdown.
  - `transit.db.get_engine(request: Request) -> AsyncEngine` (FastAPI dependency).
  - `transit.health.router` with `GET /health` → 200 `{"status": "ok"}`; on any `SQLAlchemyError`, `OSError` or timeout (`asyncio.timeout(3)` around `SELECT 1`) → `Problem("UNAVAILABLE", 503, "Database unavailable")`.
  - Global handler: `sqlalchemy.exc.OperationalError` → 503 `UNAVAILABLE`, detail `"Database unavailable"`.
  - Test fixtures in `conftest.py`: `test_db_url` (env `TRANSIT_TEST_DATABASE_URL`, default `postgresql+psycopg://punto:punto@127.0.0.1:5432/punto_test`); `make_client(database_url) -> TestClient` entered as a context manager so lifespan runs.

- [ ] **Step 1: Local Postgres.** `deploy/docker-compose.yml`: service `postgres`, image `postgres:17`, env `POSTGRES_USER=punto`, `POSTGRES_DB=punto`, `POSTGRES_PASSWORD=${POSTGRES_PASSWORD:-punto}`, port `127.0.0.1:5432:5432`, named volume `pgdata`, healthcheck `pg_isready -U punto`, mount `./postgres-init` at `/docker-entrypoint-initdb.d:ro`. `01-test-db.sql`: `CREATE DATABASE punto_test;`. `.env.example` lists `POSTGRES_PASSWORD=` and `TRANSIT_DATABASE_URL=` (names, no real values). Run `docker compose -f deploy/docker-compose.yml up -d --wait` → healthy.

- [ ] **Step 2: CI Postgres.** In `pr.yml` job `python-test`, add `services.postgres` (image `postgres:17`, env user/password `punto`, `POSTGRES_DB: punto_test`, ports `5432:5432`, options `--health-cmd "pg_isready -U punto" --health-interval 5s --health-timeout 5s --health-retries 10`) and job env `TRANSIT_TEST_DATABASE_URL: postgresql+psycopg://punto:punto@127.0.0.1:5432/punto_test`.

- [ ] **Step 3: Write the failing tests** in `tests/test_health.py`

```python
def test_health_ok(make_client, test_db_url):
    with make_client(test_db_url) as c:
        r = c.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_health_db_refused(make_client):
    with make_client("postgresql+psycopg://punto:s3cret-pw@127.0.0.1:1/punto") as c:
        r = c.get("/health")
    assert r.status_code == 503
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["code"] == "UNAVAILABLE"
    assert "s3cret-pw" not in r.text and "127.0.0.1:1" not in r.text  # Review Focus 3


def test_health_db_blackholed_is_bounded(make_client):  # Review Focus 2
    t0 = time.monotonic()
    with make_client("postgresql+psycopg://punto:x@10.255.255.1:5432/punto") as c:
        r = c.get("/health")
    assert r.status_code == 503 and time.monotonic() - t0 < 6
```

- [ ] **Step 4: Run** `uv run --package transit pytest services/transit/tests/test_health.py -v` → FAIL (404 on `/health`).
- [ ] **Step 5: Implement** `db.py`, `health.py`, lifespan and the `OperationalError` handler.
- [ ] **Step 6: Run** the whole suite `uv run --package transit pytest services/transit -v` → all pass (Tasks 1–3).
- [ ] **Step 7: Checkpoint.** Stop; the user reviews and commits.

---

### Task 4: Tables, Alembic migration 0001, `transit.migrate`

**Files:**
- Create: `services/transit/src/transit/models.py`
- Create: `services/transit/alembic.ini`
- Create: `services/transit/src/transit/migrations/env.py`, `script.py.mako`, `versions/0001_initial.py`
- Create: `services/transit/src/transit/migrate.py`
- Create: `services/transit/tests/test_migrations.py`

**Interfaces:**
- Consumes: `Settings.database_url`, `test_db_url` fixture (Task 3).
- Produces:
  - `transit.models.Base` (`DeclarativeBase`) and `Base.metadata`; classes `Stop`, `Route`, `Trip`, `StopTime`, `StopStat`.
  - `transit.migrate.alembic_config(url: str) -> alembic.config.Config` (`script_location="transit:migrations"`, `sqlalchemy.url=url`)
  - `transit.migrate.upgrade(url: str | None = None) -> None` (default `get_settings().database_url`), `downgrade_to_base(url: str) -> None`, `main() -> None`; `python -m transit.migrate` calls `main()`.
  - `env.py` runs migrations with a **sync** engine from `sqlalchemy.url`, `target_metadata = Base.metadata`.

Tables (all times `TIMESTAMP WITH TIME ZONE`):

| Table | Columns | Keys / index |
|---|---|---|
| `stops` | `id` int (stop code), `name` text, `lat` float, `lon` float | PK `id` |
| `routes` | `id` int identity, `line_ref` int, `short_name` text | PK `id`; unique `line_ref` |
| `trips` | `id` int identity, `route_id` int → `routes.id`, `service_date` date, `start_time` timestamptz | PK `id`; unique (`route_id`, `start_time`) |
| `stop_times` | `trip_id` → `trips.id` (on delete cascade), `stop_id` → `stops.id`, `seq` int, `scheduled_time` timestamptz | PK (`trip_id`, `seq`); index `ix_stop_times_stop_id_scheduled_time` (`stop_id`, `scheduled_time`) |
| `stop_stats` | `line_ref` int, `stop_id` int, `hour` smallint, `day_type` text (check ∈ `sun_thu`,`fri`,`sat`), `on_time_pct` float null, `median_delay_s` int null, `p90_delay_s` int null, `n_buses` int, `computed_at` timestamptz | PK (`line_ref`, `stop_id`, `hour`, `day_type`) |

Delays stored in seconds (my call: one unit across the service; minutes are a display concern).

- [ ] **Step 1: Write the failing tests** in `tests/test_migrations.py` (each test starts from `downgrade_to_base(test_db_url)`; a module fixture re-runs `upgrade` at the end so later tests find tables)

```python
def test_upgrade_creates_schema(test_db_url):
    upgrade(test_db_url)
    insp = inspect(create_engine(test_db_url))
    assert {"stops", "routes", "trips", "stop_times", "stop_stats"} <= set(insp.get_table_names())
    ix = {i["name"]: i["column_names"] for i in insp.get_indexes("stop_times")}
    assert ix["ix_stop_times_stop_id_scheduled_time"] == ["stop_id", "scheduled_time"]


def test_upgrade_twice_is_noop(test_db_url):  # Review Focus 4
    upgrade(test_db_url)
    upgrade(test_db_url)


def test_downgrade_removes_schema(test_db_url):
    upgrade(test_db_url)
    downgrade_to_base(test_db_url)
    assert not {"stops", "stop_times"} & set(inspect(create_engine(test_db_url)).get_table_names())


def test_models_match_migrations(test_db_url):
    upgrade(test_db_url)
    command.check(alembic_config(test_db_url))  # raises if models and migrations differ
```

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_migrations.py -v` → FAIL (import error).
- [ ] **Step 3: Implement** `models.py` per the table, `migrate.py`, Alembic `env.py`/`script.py.mako`; `alembic.ini` with `script_location = %(here)s/src/transit/migrations` for CLI use. Generate `0001_initial.py` with `uv run --package transit alembic -c services/transit/alembic.ini revision --autogenerate -m initial --rev-id 0001` against an empty `punto` DB, then read it and fix anything autogenerate missed (check constraint, index name).
- [ ] **Step 4: Run** the migration tests → 4 passed; then `uv run --package transit python -m transit.migrate` against the dev DB → exits 0.
- [ ] **Step 5: Run** the whole suite → all pass.
- [ ] **Step 6: Checkpoint.** Stop; the user reviews and commits.

---

### Task 5: OpenAPI contract and docs

**Files:**
- Create: `services/transit/src/transit/openapi.py`
- Create: `contracts/openapi/transit.json` (generated)
- Create: `services/transit/tests/test_openapi.py`
- Modify: `CLAUDE.md` (Commands: run transit, migrate, regenerate contract)

**Interfaces:**
- Consumes: `create_app` (Task 2).
- Produces: `transit.openapi.render(app: FastAPI) -> str` (`json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"`); `main(argv: list[str] | None = None) -> int` writing `render(create_app())` to `argv[0]`; `python -m transit.openapi <path>`.

- [ ] **Step 1: Write the failing tests**

```python
CONTRACT = Path(__file__).parents[3] / "contracts/openapi/transit.json"


def test_render_is_deterministic():
    assert render(create_app()) == render(create_app())


def test_committed_contract_is_current():
    assert CONTRACT.read_text(encoding="utf-8") == render(create_app())


def test_health_in_contract():
    assert "/health" in json.loads(render(create_app()))["paths"]
```

- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_openapi.py -v` → FAIL.
- [ ] **Step 3: Implement** `openapi.py`; run `uv run --package transit python -m transit.openapi contracts/openapi/transit.json`.
- [ ] **Step 4: Run** → 3 passed.
- [ ] **Step 5: Update `CLAUDE.md` Commands** with:
  `uv run --package transit python -m transit.migrate`, `uv run --package transit transit` (serves on 8001), `uv run --package transit python -m transit.openapi contracts/openapi/transit.json`.
- [ ] **Step 6: Checkpoint.** Stop; the user reviews and commits.

---

### Task 6: Verify as CI does

- [ ] **Step 1:** `uv sync --locked --all-packages` → no changes.
- [ ] **Step 2:** `uv run ruff check . && uv run ruff format --check .` → clean.
- [ ] **Step 3:** from `services/transit`: `uv run --package transit pytest --cov=transit --cov-report=term-missing --cov-fail-under=80` → all pass, coverage ≥ 80 %.
- [ ] **Step 4:** regenerate the contract and confirm the file is unchanged (byte-compare with a copy in the scratchpad; Claude does not use `git diff`).
- [ ] **Step 5:** `uv run --package transit transit` in the background, `curl -fsS http://127.0.0.1:8001/health` → `{"status":"ok"}`; `curl -s -i http://127.0.0.1:8001/v1/nope` → `404` with `application/problem+json`; stop the server.
- [ ] **Step 6:** Hand over: list the files changed, ask the user to open the PR so `pr.yml` runs (python-lint, python-test with Postgres, audit, openapi, `PR passed`).
