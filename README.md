# Punto

> Other apps tell you when the bus is scheduled. **Punto tells you if it will actually come, and how much to trust the minutes.**

Punto is a web app for bus riders in Israel. A chat plans the trip, a map confirms it, and every option shows the line's **reliability at your stop** plus a **green / orange / red** ETA, so you know how far to trust the minutes.

## How it works

1. **Ask**: tell the chat where you're going and when (*"Azrieli, I need to be there by 9"*).
2. **Confirm**: the map shows origin and destination pins; confirm or change them.
3. **Choose**: up to 5 options appear as cards. Expanding one shows how reliable the line is at your stop (*"on time 62%, usually 3 min late"*) and the minutes to the next bus.
4. **Follow**: press *Start* for a full-screen map with the stops and the bus, refreshed every 30 s.

| Colour | Meaning |
|---|---|
| 🟢 Green | You can count on the time shown: the bus was seen recently enough for the distance it has left, and its line is predictable at this stop and hour |
| 🟠 Orange | Something is uncertain: the bus is still far away or was seen too long ago, its line varies, a change is tight, or there is not enough history |
| 🔴 Red | Don't count on it: a change will probably fail, or the bus should be on its way but isn't seen |

Thresholds are settings, not constants. Full details are in [docs/spec.md](docs/spec.md).

## Data sources

- **Timetable**: the Ministry of Transport's public GTFS file, loaded nightly.
- **Live positions and ride history**: the free [Open Bus Stride API](https://open-bus-stride-api.hasadna.org.il).
- **Place search**: Nominatim (optional; the app degrades to stop search only when it is unavailable).

## Architecture

```
services/
  transit/      Python (uv). All bus data and rules, REST + MCP server, owns Postgres
  assistant/    Python (uv). LangGraph chat agent, owns no data
  web/          Next.js + shadcn/ui + react-leaflet. The only API the browser calls
contracts/openapi/   OpenAPI files per service (generated, checked in CI)
deploy/              systemd units
.claude/skills/      Project skills for Claude Code
.github/workflows/   pr.yml (every PR), deploy.yml (merge to main)
```

```mermaid
flowchart LR
  B[Browser] --> W[web]
  W -- chat --> A[assistant]
  W -- map, cards, tracking --> T[transit]
  A -- MCP tools --> T
  A --> LLM[(LLM API)]
  T --> SA[(Stride API)]
  T --> GEO[(Nominatim)]
  T --> PG[(Postgres)]
```

- `transit` is the data and the rules.
- `assistant` only calls transit's MCP tools and keeps no data.
- `web` renders and forwards; it computes nothing.
- Cards, the map and tracking call `transit` directly, so they keep working when the LLM is down.

## Getting started

Requirements: [uv](https://docs.astral.sh/uv/), Python 3.14, a local Postgres (no Docker), and Node.js for `web`.

### transit

```bash
cd services/transit
uv sync                                   # install deps
# Dev DB `punto` and test DB `punto_test`; URLs go in services/transit/.env
uv run python -m transit.migrate          # apply DB migrations
uv run python -m transit.load_timetable   # download + load the timetable (~3 min)
uv run transit                            # serve on :8001 (MCP at http://127.0.0.1:8001/mcp)
```

Regenerate the OpenAPI contract after changing an endpoint:

```bash
uv run python -m transit.openapi ../../contracts/openapi/transit.json
```

### web

```bash
cd services/web
npm ci
npm run lint && npm run typecheck && npm run build
npx playwright test
```

## Tests and linting

```bash
cd services/transit && uv run pytest      # same for services/assistant

# Lint and format, from the repo root
uv run --project services/transit ruff check . && uv run --project services/transit ruff format --check .
```

Tests never call Stride, Nominatim or a real LLM; they use saved responses in `tests/fixtures/` and a fake LLM. Real-LLM agent evals (`services/assistant/evals/`) are run by hand.

## API conventions

- Every REST endpoint starts with `/v1/` (web: `/api/v1/`). `/health` and `/mcp` are not versioned.
- Paths are kebab-case nouns, with plural collections (`/v1/trip-plans`).
- Errors are RFC 9457 `application/problem+json` with a stable `code`: `VALIDATION`, `NOT_FOUND`, `UNAVAILABLE`.
- The OpenAPI entry is written before the handler and regenerated after; CI fails if it is stale.

## Secrets

The LLM key, Langfuse keys, DB password and SSH key live in GitHub Secrets and the EC2 `.env`, never in git. `.env.example` lists the names only.

## Contributing

Work follows [docs/workflow.md](docs/workflow.md): one step, one branch, one PR, in order. [docs/spec.md](docs/spec.md) is the source of truth; if code and spec disagree, raise it. See [CLAUDE.md](CLAUDE.md) for the rules that are easy to break.
