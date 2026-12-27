# Punto

**Bus times you can trust, in a chat.**

Other apps say when a bus is scheduled. Punto says whether it is likely to come, and how far to trust the time shown. It is a Hebrew web app for bus riders in Israel, on phone and desktop.

**Live site:** [punto.oz-ai.click](https://punto.oz-ai.click)

## How it works

1. **Ask.** Tell the chat where you are going and when: "I need to be at Azrieli by 9".
2. **Confirm.** Check the start and the destination on the map.
3. **Choose.** Compare up to five routes. Each shows its arrival time, how reliable its lines are, and a trust colour.
4. **Follow.** Start the trip and watch the bus on the map.

| Colour | Meaning |
|---|---|
| 🟢 Green | The time shown is usually right: the bus was seen recently and its line is predictable at this stop and hour |
| 🟠 Orange | Something is uncertain: the bus is far away, its line varies, a change is tight, or data is missing |
| 🔴 Red | Likely to fail: a change will probably be missed, or the bus should be on its way but is not seen |

## Architecture

![Punto architecture: the browser reaches web through CloudFront. Web calls the assistant for the chat and transit for bus data. The assistant uses transit's MCP tools and Claude on Amazon Bedrock. Transit uses PostgreSQL, OSRM, the Stride API and Nominatim.](docs/images/architecture.svg)

| Service | Responsibility | Built with |
|---|---|---|
| [`web`](services/web) | The interface, and the only API the browser calls | Next.js, React, MapLibre |
| [`assistant`](services/assistant) | The conversation. Gets all bus data from transit's MCP tools | Python, LangGraph, Claude on Amazon Bedrock |
| [`transit`](services/transit) | All bus data and rules: route planning, live positions, reliability, trust colours | Python, FastAPI, numba, PostgreSQL |

- **Trips do not depend on the model.** Cards, the map and trip tracking call `transit` directly.
- **The rider decides.** Only a tap confirms the places or starts a trip.
- **The model never writes a number.** Code writes every sentence that contains one.

### Data sources

| Source | Provides | If it is unavailable |
|---|---|---|
| Ministry of Transport GTFS | Timetable, loaded nightly | The previous timetable stays |
| [Open Bus Stride](https://open-bus-stride-api.hasadna.org.il) | Live positions and ride history | Timetable only, orange at most |
| Ride history in S3 | The last 30 days, saved nightly by GitHub Actions | The days already imported stay |
| Nominatim | Places and addresses | Search covers towns and stops only |
| OSRM (self-hosted) | Walking routes | Walks are estimated from the straight line |

## Getting started

You need [uv](https://docs.astral.sh/uv/), Python 3.14, Node.js 24 and PostgreSQL. The chat also needs AWS credentials with access to Amazon Bedrock.

Create two databases, `punto` and `punto_test`. Copy `services/transit/.env.example` to `services/transit/.env` and fill in their URLs. Then run each service in its own terminal, from the repository root.

**1. transit** (port 8001)

```bash
cd services/transit
uv sync
uv run python -m transit.migrate          # create the tables
uv run python -m transit.load_timetable   # download and load the timetable, about 3 minutes
uv run transit
```

**2. assistant** (port 8002)

```bash
cd services/assistant
uv sync
uv run assistant
```

**3. web** (port 3000)

```bash
cd services/web
npm ci
npm run map:fetch                         # once: the map of the Tel Aviv area
npm run dev
```

Open [localhost:3000](http://localhost:3000). Without OSRM running locally, walks are estimates.

## Tests

```bash
# In services/transit or services/assistant
uv run pytest

# In services/web
npm run lint && npm run typecheck && npm test && npm run build
npx playwright test

# From the repository root
uv run --project services/transit ruff check .
uv run --project services/transit ruff format --check .
```

Tests never call an outside service or a real model. CI runs them on every pull request and requires 100% coverage of both Python services. A separate set of [real-model conversations](services/assistant/evals) is run by hand.

## Deployment

A merge to `main` deploys to one AWS EC2 machine behind CloudFront. See the [deployment guide](deploy/README.md).

## Repository

```
services/            web, assistant and transit
contracts/openapi/   the generated API contract of each Python service, checked in CI
deploy/              CloudFormation, setup scripts and systemd units
docs/                specification, workflow and designs
.github/workflows/   pull request checks, deployment and nightly ride history
```

## Documentation

- [Specification](docs/spec.md): what Punto does, and the source of truth
- [Workflow](docs/workflow.md): how the work is divided into steps
- [Chat graph](docs/chat-graph.md): how the assistant is built
- [Tracing](docs/langfuse.md): following a conversation in Langfuse
