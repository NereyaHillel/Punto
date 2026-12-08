# Step 8: MCP server (design)

Workflow step 8 in [docs/workflow.md](../../workflow.md). Spec: FR7, [§4](../../spec.md#4-service-architecture) (MCP tools), §9 ("transit APIs + MCP"). Wraps steps 3-7. Step 9's assistant is its first caller.

## Intent

An AI can use Punto's bus data: the chat assistant, and a developer's own AI tool. Every number the assistant says must come from a tool result, so the tools return the same figures as the REST API.

## Approaches

- **A. Official MCP Python SDK, five hand-written tools inside `transit` (picked by the user).** One new dependency, a small function per tool.
- **B. Generate tools from the REST API.** Little code, but one tool per endpoint with REST names and full payloads; not the spec's five.
- **C. The third-party `fastmcp` package.** Much like A, with extras (logins) not needed yet.

**Inside `transit`, not a separate service** (as the spec has it). A separate service would either call transit over HTTP (another process, port, health check and deploy unit, and a second copy of the models) or share its code and database (two owners of the data, two Stride caches and two reliability queues). It becomes worth it if `/mcp` is opened to the internet; the tools only call plain functions, so splitting later is cheap.

## Facts (tried 2026-12-08, `mcp` 2.3.0 in a throwaway environment)

- Runs on Python 3.14; a typed return value gives the tool an output schema.
- A `ToolError` message reaches the caller; any other exception arrives as a bare "Error executing tool", so internals don't leak.
- It can be mounted in a FastAPI app (its session manager runs in the app's lifespan) and has an in-memory client for tests.
- Bound to localhost it refuses a foreign `Host` header (421).

## Goals

- `/mcp` on transit (streamable HTTP, stateless, JSON responses) with exactly five tools.
- A tool and its REST endpoint give the same answer for the same input, because they run the same function.

## Non-goals

Access from the internet, logins and rate limits (decided at deploy, step 14); the assistant itself (step 9); a tool for the road shape or for searching lines; MCP resources or prompts.

## Anti-goals

- Rules or calculations written in a tool: tools translate, they don't decide.
- `/mcp` changing how any REST path behaves, including problem+json for unknown paths.
- Database errors or internals reaching the AI.

## Design

### Tools

| Tool | Parameters | Returns |
|---|---|---|
| `find_place` | `text`, `near?` (`lat,lon`) | as `GET /v1/places` |
| `plan_trip` | `origin`, `destination` (`{lat, lon}`), `time?`, `time_type?`, `sort?`, `walk_radius_m?` | as `POST /v1/trip-plans` |
| `stop_reliability` | `line_ref`, `stop_code`, `at?` | as `GET /v1/reliability` |
| `next_buses` | `stop_code`, `line_ref` | as `GET /v1/stops/{code}/arrivals` |
| `bus_position` | `trip_id`, `service_date` | as tracking, but with only the **next 3 stops** instead of all of them, and the number remaining |

- `time_type` and `walk_radius_m` are beyond the spec's list: *arrive by* and *"more walking"* need them.
- Coordinates stay in the answers: the assistant's map cards need them.
- Each tool's description says what `line_ref` is (not the number on the bus) and where to get it (`plan_trip`), and that `trip_id` comes from `plan_trip` or `next_buses`.
- **`stop_reliability` doesn't wait.** The first request for a pair answers `calculating`, as REST does; the description says to ask again in about 30 s. In the app the card has usually asked already by the time the rider asks the chat.

### Errors

The REST codes, as tool errors reading `CODE: detail` (`VALIDATION`, `NOT_FOUND`, `UNAVAILABLE`). The database being down is `UNAVAILABLE`. Stride or Nominatim failing degrades as in REST (`live: "unavailable"`, `places_unavailable`, `status: "unavailable"`), not an error.

### Code

- New `transit/mcp_server.py`: the five tools only.
- The logic now inside the REST handlers (places, trip-plan input checks, reliability assembly, the response mapping) moves to plain functions that both call. REST behaviour and the OpenAPI file don't change.
- Tests can fix the clock for tools as they do for REST.
- The new dependency is `mcp`.

### Skill

Write the missing `.claude/skills/add-mcp-tool/` (with `evals/`), from what building these five shows: where a tool goes, wrapping an existing function, errors, the description, the test.

### Spec changes

§4 tool table: the parameters above; `/mcp` is reachable from the same machine only until the deploy step decides otherwise (FR7 and §7's "only web's port is open" disagree until then).

## Tests (step is done when these pass)

For each tool, a happy path (same answer as REST) and its errors; unknown stop or trip → `NOT_FOUND`; bad input → `VALIDATION`; database down → `UNAVAILABLE` without internals; Stride down → degraded, not an error; the tool list is exactly the five; one call through real HTTP at `/mcp`; unknown REST paths still answer problem+json. Coverage stays at 100%.

## Measured and changed (2026-12-08, real data, MCP client over HTTP)

| Call | Time | Answer size |
|---|---|---|
| `find_place` "אלנבי" | 0.5 s | 2,299 chars |
| `plan_trip` Azrieli → Allenby | 0.8 s | 4,948 chars |
| `next_buses` | 1.1 s | 1,262 chars |
| `bus_position` (Stride cached) | < 0.1 s | 1,455 chars |
| `stop_reliability`, ready | < 0.1 s | ~2,700 chars (19 hours) |

- The five tool definitions are **16,769 chars** together (about 4,000 tokens), mostly output schemas. An assistant sends them with every model call: something to watch in step 9.
- A first reliability computation took 30 s on one run and **more than 45 s** on another, so the tool now says "ask again in 30 to 60 seconds".
