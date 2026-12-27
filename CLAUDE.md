# Punto

A web app for bus riders in Israel. Other apps say when the bus is scheduled; Punto says **whether it will actually come and how much to trust the minutes**: a chat plans the trip, a map confirms it, and each option shows the line's reliability at the rider's stop and a green / orange / red ETA. The bus timetable comes from the Ministry of Transport's public GTFS file; live positions and ride history from the free Open Bus Stride API.

- **What to build:** [docs/spec.md](docs/spec.md). The spec is the source of truth; if code and spec disagree, raise it, don't silently pick one.
- **In what order:** [docs/workflow.md](docs/workflow.md). One step = one branch = one PR. Don't start work from a later step.

## Layout

```
services/
  transit/      Python (uv). All bus data and rules, REST + MCP server, owns Postgres
  assistant/    Python (uv). LangGraph chat agent: a tool loop with two approval gates (docs/chat-graph.md), owns no data
  web/          Next.js + shadcn/ui + react-leaflet. The only API the browser calls
contracts/openapi/   OpenAPI files per service, generated, checked in CI
deploy/              systemd units (step 14)
.claude/skills/      Project skills, each with evals/
.github/workflows/   pr.yml (every PR), deploy.yml (merge to main), history.yml (nightly: ride history to S3)
```

Each Python service is its own uv project (`pyproject.toml`, `uv.lock`, `.venv` in its folder), Python 3.14. There is no root project; the shared lint rules are in `ruff.toml`.

## Commands

```bash
# Python: run inside the service's folder (same for services/assistant)
cd services/transit
uv sync                                   # install this service's deps into its .venv
uv run pytest
# Postgres runs locally (no Docker): dev DB punto, test DB punto_test, URLs in services/transit/.env

uv run python -m transit.migrate          # apply DB migrations
uv run transit                            # serve transit on :8001 (MCP: http://127.0.0.1:8001/mcp)
uv run python -m transit.openapi ../../contracts/openapi/transit.json   # regenerate contract
uv run python -m transit.load_timetable   # download + load the bus timetable (~3 min)
uv run python -m transit.download_history --day 2026-12-20 --dir /tmp/history   # one day of ride history from Stride (~40 min; nightly on GitHub Actions)
uv run python -m transit.import_history   # the ride history's new days from S3 (HISTORY_BUCKET in .env, AWS access) into Postgres
uv run python -m transit.replay_eta --learn DAY... --test DAY...   # how good are the arrival times? past rides from S3 (~1.5 min)

cd services/assistant                     # the chat; needs transit running and AWS credentials
uv run assistant                          # serve on :8002
uv run python -m assistant.openapi ../../contracts/openapi/assistant.json
uv run python -m evals.run                # real model, by hand (costs money); tracing: docs/langfuse.md

# Lint and format: from the repo root
uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .

cd services/web
npm ci
npm run lint && npm run typecheck && npm test && npm run build
npm run dev                               # :3000; needs transit (and assistant for the chat)
npx playwright test                       # from step 13
```

## Rules that are easy to break

**Boundaries**
- Only `services/transit/.../stride.py` knows Stride's URLs and fields. It returns our own types and owns timeouts and retries. Nothing else imports `httpx` for Stride.
- Only `services/transit/.../walking.py` knows OSRM (our walking-routes engine): its paths, parameters and answers. When it doesn't answer, walks are the straight-line estimate.
- Only `services/transit/.../gtfs_feed.py` knows the Ministry of Transport GTFS URL and file format. Outside the `gtfs` schema a stop is identified by its sign `code` (not unique: a station's platforms share it), never by GTFS `stop_id`.
- `transit` is the data and the rules. `assistant` only calls transit's MCP tools and owns no data (conversation state in memory, 4 h). `web` renders and forwards, it computes nothing.
- The browser only calls `web`'s `/api/v1/*` route handlers, never `transit` or `assistant` directly.
- Expanded cards, the map and tracking call `transit` directly, never through the LLM, so they work when the LLM is down.

**APIs**
- Every REST endpoint starts with `/v1/` (web: `/api/v1/`). A breaking change gets a new `/v2/` path. Not versioned: `/health`, `/mcp`.
- Paths are nouns, not verbs, in kebab-case: collections are plural (`/v1/trip-plans`, not `/plan`).
- Write the endpoint's OpenAPI entry in `contracts/openapi/` before the handler, and regenerate it after; CI fails if it is stale.
- Errors are RFC 9457 `application/problem+json` with a stable `code`: `VALIDATION`, `NOT_FOUND`, `UNAVAILABLE`. Stride/Nominatim timeouts and 5xx become `UNAVAILABLE`.
- Nominatim (only `transit/.../nominatim.py` knows it) is optional for `/v1/places`: when it is down, slow or rate-limited the endpoint returns the stops with `places_unavailable: true`, not an error. Never call it per keystroke (its usage policy forbids autocomplete).
- `tests/test_api_conventions.py` enforces `/v1/` paths, lowercase kebab-case segments and problem+json errors for every endpoint.

**Behaviour**
- The model never writes a number: code writes every sentence that has one and the model places it by its marker. Otherwise retry once, then use the ready sentences alone.
- Only the rider's tap confirms places or starts a trip; never give the model a tool for either.
- Colour thresholds, walking radius, reliability window, cache age and similar values are settings, not constants in code.
- Off-topic messages get *"I can help with bus trips"*.

**Tests**
- Tests never call Stride, Nominatim or a real LLM. Use saved responses in `tests/fixtures/` and the fake LLM.
- Each feature's tests are listed in spec §9; a step is done when those pass.
- Real-LLM agent evals (`services/assistant/evals/`) run by hand, not in CI.

**Secrets**
- The model runs on Amazon Bedrock through AWS credentials (no model key). Langfuse keys, DB password and SSH key live in GitHub Secrets and the EC2 `.env`. Never in git; `.env.example` lists the names only.

## Skills

Use the project skills in `.claude/skills/` when the task matches:

| Skill | Use when |
|---|---|
| `add-mcp-tool` | Adding or changing an MCP tool |
| `stride-api` | Writing or debugging code that calls the Stride API, or recording a Stride test fixture |
| `agent-node` | Adding or changing a tool, gate, button, event or prompt in `assistant`'s LangGraph chat |
