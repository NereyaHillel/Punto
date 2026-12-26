"""transit app factory. Building the app never touches the database."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from transit import api, health
from transit.answers import get_now
from transit.db import make_engine
from transit.journeys.store import JourneyStore
from transit.mcp_server import build_mcp
from transit.nominatim import NominatimClient
from transit.problems import install_problem_handlers, install_problem_schema, problem_response
from transit.reliability import ReliabilityService
from transit.route_line import LineCache
from transit.settings import Settings, get_settings
from transit.stride import StrideClient
from transit.walk_paths import WalkPaths
from transit.walking import WalkingClient

log = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.engine = make_engine(app.state.settings.database_url)
    app.state.nominatim = NominatimClient.from_settings(app.state.settings)
    app.state.stride = StrideClient.from_settings(app.state.settings)
    if app.state.settings.live_poll:
        app.state.stride.start_polling(app.state.settings.live_poll_seconds)
    app.state.walking = WalkingClient.from_settings(app.state.settings)
    app.state.walk_paths = WalkPaths(app.state.walking, app.state.settings)
    app.state.route_lines = LineCache()
    app.state.reliability = ReliabilityService(app.state.engine, app.state.settings)
    if app.state.settings.history_warm_up:
        await app.state.reliability.start()
    app.state.journeys = JourneyStore(app.state.engine, app.state.settings)
    if app.state.settings.journey_store_autostart:
        await app.state.journeys.start()
    async with app.state.mcp.session_manager.run():
        try:
            yield
        finally:
            await app.state.journeys.aclose()
            await app.state.reliability.aclose()
            await app.state.stride.aclose()
            await app.state.walking.aclose()
            await app.state.nominatim.aclose()
            await app.state.engine.dispose()


async def _on_db_down(request: Request, exc: Exception) -> JSONResponse:
    # Type only: the exception text can contain the connection URL.
    log.warning("DB unavailable on %s: %s", request.url.path, type(exc).__name__)
    return problem_response(request, "UNAVAILABLE", 503, "Database unavailable")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Punto transit", version="0.1.0", lifespan=_lifespan)
    app.state.settings = settings
    install_problem_handlers(app)
    install_problem_schema(app)
    app.add_exception_handler(OperationalError, _on_db_down)
    app.include_router(health.router)
    app.include_router(api.router)
    app.include_router(api.router_v2)
    app.state.now = get_now
    app.state.mcp = build_mcp(app)
    # The MCP app's one route, added as is (not mounted) so other paths keep our 404.
    http = app.state.mcp.streamable_http_app(stateless_http=True, json_response=True)
    app.router.routes.extend(http.routes)
    return app


app = create_app()


def run() -> None:
    uvicorn.run("transit.main:app", host="127.0.0.1", port=get_settings().port)
