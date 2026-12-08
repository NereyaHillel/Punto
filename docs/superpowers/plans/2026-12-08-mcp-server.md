# MCP Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** five MCP tools at `/mcp` on transit that give the same answers as the REST API.

**Architecture:** The response models and the logic now inside the REST handlers move to `transit/answers.py`. REST handlers and the new `transit/mcp_server.py` both call it. The MCP route is added to the FastAPI app; its session manager runs in the app's lifespan.

**Tech Stack:** Python 3.14, FastAPI, `mcp` 2.3 (official SDK, `MCPServer`), pytest + respx.

**Spec:** [docs/superpowers/specs/2026-12-08-mcp-server-design.md](../specs/2026-12-08-mcp-server-design.md)

## Global Constraints

- Commands run in `services/transit/`: `uv run pytest`. Lint from the repo root: `uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .`
- **No git commands** (user's rule): no commit steps.
- Coverage stays at **100%**: `uv run pytest --cov=transit --cov-report=term-missing --cov-fail-under=100`.
- Exactly five tools: `find_place`, `plan_trip`, `stop_reliability`, `next_buses`, `bus_position`. No rules or calculations in a tool.
- Streamable HTTP, `stateless_http=True`, `json_response=True`, path `/mcp`, localhost host check left on.
- REST behaviour and `contracts/openapi/transit.json` don't change.
- Tool errors read `CODE: detail` with `VALIDATION`, `NOT_FOUND` or `UNAVAILABLE`; no database or exception text reaches the caller.
- Tests never call Stride, Nominatim or a real LLM.

## Review Focus

- A misspelled optional argument (`arrive_by`, `sorting`): expect `VALIDATION`, never an answer that silently ignored it (Task 2).
- A time without an offset, and a time like `"tomorrow 8"`: local time, and `VALIDATION` (Task 2).
- The bus number (`6`) passed as `line_ref`: expect `NOT_FOUND` naming the line and stop (Task 3).
- A request to `/mcp` with a foreign `Host` header: refused (Task 2).
- The database down during a tool call: `UNAVAILABLE`, no connection details (Task 2).

---

### Task 1: Move the answers out of the REST handlers

A refactor: no behaviour changes, so the existing tests are the test.

**Files:**
- Create: `src/transit/answers.py`
- Modify: `src/transit/api.py`

**Interfaces:**
- Produces, in `transit/answers.py`, every response model and `TripPlanIn`/`PointIn` (same class names), `get_now`, `MAX_INT`, `WALK_RADIUS_M`, and:

```python
async def places(engine, nominatim, settings, *, q: str, near: str | None) -> PlacesOut
async def trip_plan(engine, settings, *, body: TripPlanIn, now: datetime) -> TripPlanOut
async def arrivals_answer(engine, stride, settings, *, code: int, line_ref: int,
                          now: datetime) -> ArrivalsOut
async def reliability_answer(engine, reliability, settings, *, line_ref: int, code: int,
                             at: datetime | None, now: datetime) -> ReliabilityOut
async def tracking_answer(engine, stride, lines, settings, *, trip_id: str,
                          service_date: date, now: datetime) -> TrackingOut
```

`/v1/stops` and `/v1/trips/{id}/shape` have no tool and stay as they are.

- [ ] **Step 1:** Run `uv run pytest -q` and note the count. Expected: all pass.
- [ ] **Step 2:** Move the models, helpers and handler bodies into `answers.py`. Each handler keeps its path, parameters, descriptions and docstring and calls its function. `api.py` imports `get_now` from `answers`, so test overrides keep working.
- [ ] **Step 3:** Run `uv run python -m transit.openapi /tmp/<scratchpad>/c.json` and compare it with `contracts/openapi/transit.json`; run `uv run pytest -q`.
Expected: identical contract; the same count passing.

---

### Task 2: The MCP server, `find_place` and `plan_trip`

**Files:**
- Create: `src/transit/mcp_server.py`, `tests/mcp_helpers.py`, `tests/test_mcp.py`
- Modify: `pyproject.toml` and `uv.lock` (`uv add "mcp>=2.3"`), `src/transit/main.py`

**Interfaces:**
- Consumes: Task 1's functions.
- Produces: `build_mcp(app: FastAPI) -> MCPServer`; `app.state.mcp`; `app.state.now: Callable[[], datetime]` (default `get_now`; tests replace it); in `tests/mcp_helpers.py`:

```python
def call_tool(client, name: str, args: dict):  # -> CallToolResult
    async def go():
        async with Client(client.app.state.mcp) as mcp:
            return await mcp.call_tool(name, args)

    return client.portal.call(go)  # the app's own event loop, where its engine lives

def answer(client, name, args) -> dict      # asserts not is_error, returns structured_content
def error(client, name, args) -> str        # asserts is_error, returns the text
```

- [ ] **Step 1: Write the failing tests** (`planner_client` is fixed at Monday 2026-12-07 07:30 for REST; the tests set `client.app.state.now` to the same)

| Test | Assert |
|---|---|
| `test_find_place_matches_rest` | `answer(find_place, text="תחנה א1")` == `GET /v1/places?q=` JSON (Nominatim mocked) |
| `test_find_place_without_nominatim` | Nominatim 500 → stops returned, `places_unavailable` true |
| `test_find_place_errors` (parametrised) | `text="a"` and `near="0,0"` → error contains `VALIDATION: ` |
| `test_plan_trip_matches_rest` | same origin/destination → equal to `POST /v1/trip-plans` JSON; options non-empty |
| `test_plan_trip_time_without_offset_is_local` | `time="2026-12-07T08:00:00"` → equals the call with `+02:00` |
| `test_plan_trip_errors` (parametrised) | outside Israel; `time="tomorrow 8"`; `walk_radius_m=50`; `sort="best"`; unknown argument `arrive_by=True`; extra key inside `origin` → `VALIDATION: ` |
| `test_database_down` | `make_client` on port 1 → `UNAVAILABLE: Database unavailable`, and the text has no `psycopg` or `127.0.0.1` |
| `test_http_endpoint` | `POST /mcp` `tools/list` with `Host: 127.0.0.1:8001`, `Accept: application/json, text/event-stream` → 200; `Host: evil.example` → 421 |
| `test_rest_unknown_path_still_problem` | `GET /mcp/nope` and `/nope` → problem+json `NOT_FOUND` |

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_mcp.py -q`
Expected: FAIL, no `transit.mcp_server` / no `app.state.mcp`.

- [ ] **Step 3: Implement**
  - A subclass of `MCPServer` overriding `call_tool(name, arguments, context=None)`: an argument not in the tool's input schema, or a `ToolError` whose `__cause__` is a pydantic `ValidationError`, becomes `ToolError("VALIDATION: <field names>: <messages>")`.
  - A decorator for tools (`functools.wraps`, so the schema is unchanged): `Problem` → `ToolError(f"{code}: {detail}")`; `sqlalchemy.exc.OperationalError` → log the type, `ToolError("UNAVAILABLE: Database unavailable")`.
  - Tool parameters carry the same bounds as REST (`PointIn`, `AwareDatetime | NaiveDatetime`, `TimeType`, `Sort`, `Field(ge=, le=)`), so the SDK validates them. Resources are read from `app.state` at call time.
  - Docstrings (the AI's instructions): what the tool returns, that times are Israel local, and for `plan_trip` that coordinates come from `find_place`.
  - `main.py`: `app.state.mcp = build_mcp(app)`; `app.router.routes.extend(app.state.mcp.streamable_http_app(stateless_http=True, json_response=True).routes)`; the lifespan runs inside `async with app.state.mcp.session_manager.run():`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`
Expected: PASS

---

### Task 3: `stop_reliability`, `next_buses`, `bus_position`

**Files:**
- Modify: `src/transit/mcp_server.py`, `src/transit/answers.py` (`BusPositionOut`), `src/transit/settings.py` (`mcp_next_stops: int = 3`)
- Test: `tests/test_mcp.py`

**Interfaces:**
- Produces: tools `stop_reliability(line_ref, stop_code, at=None)`, `next_buses(stop_code, line_ref)`, `bus_position(trip_id, service_date)`; `BusPositionOut` = `TrackingOut` with `stops` replaced by `next_stops: list[TrackStopOut]` (the first `mcp_next_stops` not passed) and `stops_remaining: int` (all not passed).

- [ ] **Step 1: Write the failing tests**

| Test | Assert |
|---|---|
| `test_tool_list` | names are exactly the five; every tool has a description and an output schema; `next_buses`' description mentions `line_ref` and `plan_trip` |
| `test_next_buses_matches_rest` | `arrivals_client`, Friday 09:25, `ride("09:15")`: equal to the REST arrivals JSON |
| `test_next_buses_stride_down` | `live` `unavailable`, not an error |
| `test_next_buses_bus_number_is_not_a_line_ref` | `stop_code=30001, line_ref=6` → `NOT_FOUND: ` and contains `6` and `30001` |
| `test_bus_position` | `L6a`, 2026-12-11, now 09:30, `ride("09:15")`: `bus` and `line` equal the REST tracking ones; `next_stops` codes `[30001, 30005]`; `stops_remaining` 2; no `stops` key |
| `test_bus_position_next_stops_is_a_setting` | `mcp_next_stops=1` at 08:45 → 1 next stop, `stops_remaining` 4 |
| `test_bus_position_errors` | unknown trip → `NOT_FOUND: `; `service_date="today"` → `VALIDATION: ` |
| `test_stop_reliability` | `reliability_client`: first call `status` `calculating`; after `client.finish()` equal to the REST JSON |
| `test_stop_reliability_errors` | unknown stop → `NOT_FOUND: `; `line_ref=-1` → `VALIDATION: ` |

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_mcp.py -q`
Expected: FAIL, unknown tool.

- [ ] **Step 3: Implement** the three tools. `stop_reliability`'s description says `calculating` means ask again in about 30 s; all three say `line_ref` is not the number on the bus and comes from `plan_trip`, and `trip_id` from `plan_trip` or `next_buses`.

- [ ] **Step 4: Run everything**

Run: `uv run pytest -q --cov=transit --cov-report=term-missing --cov-fail-under=100`, then ruff from the repo root.
Expected: PASS at 100%, ruff clean.

---

### Task 4: Skill, docs and a real check

**Files:**
- Create: `.claude/skills/add-mcp-tool/SKILL.md`, `.claude/skills/add-mcp-tool/evals/evals.json`
- Modify: `docs/spec.md`, `CLAUDE.md`, the design (add "Measured and changed")

- [ ] **Step 1:** Write the skill (under one page): the function goes in `answers.py` and REST and the tool both call it; the tool only translates; the error decorator; bounds on parameters; a description written for the AI; the tests (`mcp_helpers`: same as REST, each error, update `test_tool_list`). `evals.json` in the shape of `stride-api`'s: two prompts ("add a tool that lists a line's stops", "let `next_buses` accept the bus number") with expectations. The evals are not run in this step.
- [ ] **Step 2:** `docs/spec.md` §4 tool table with the design's parameters, and "reachable from the same machine only until the deploy step". `CLAUDE.md` Commands: add `# MCP: http://127.0.0.1:8001/mcp (while transit runs)`.
- [ ] **Step 3:** Start transit on a spare port and, with the SDK's `Client("http://127.0.0.1:<port>/mcp")` from the scratchpad: list tools; `find_place` "אלנבי"; `plan_trip` Azrieli → Allenby; `next_buses`, `bus_position` and `stop_reliability` from its first option. Record answer sizes (characters) and times in the design; report anything that contradicts it.
