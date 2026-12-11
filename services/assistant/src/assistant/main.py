"""assistant app factory. Building the app never calls the model or transit."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import FastAPI

from assistant import api
from assistant.graph import build_graph, checkpointer
from assistant.problems import install_problem_handlers, install_problem_schema
from assistant.settings import Settings, get_settings
from assistant.state import ConversationStore
from assistant.tracing import Tracer, tracer_from_settings
from assistant.transit_tools import McpTransit, Transit
from assistant.understand import BedrockModel, Model

TZ = ZoneInfo("Asia/Jerusalem")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        app.state.tracer.close()


def create_app(
    settings: Settings | None = None,
    *,
    model: Model | None = None,
    transit: Transit | None = None,
    tracer: Tracer | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Punto assistant", version="0.1.0", lifespan=_lifespan)
    app.state.settings = settings
    app.state.model = model or BedrockModel.from_settings(settings)
    app.state.transit = transit or McpTransit(
        settings.transit_mcp_url, timeout_s=settings.transit_timeout_s
    )
    saver = checkpointer()  # every conversation's graph state, in memory
    app.state.graph = build_graph(saver)
    app.state.store = ConversationStore(
        ttl_s=settings.conversation_ttl_minutes * 60,
        cap=settings.conversation_max,
        on_drop=saver.delete_thread,  # a conversation that ends or expires is gone
    )
    app.state.now = lambda: datetime.now(TZ)
    app.state.tracer = tracer or tracer_from_settings(settings)
    install_problem_handlers(app)
    install_problem_schema(app)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(api.router)
    return app


app = create_app()


def run() -> None:
    uvicorn.run("assistant.main:app", host="127.0.0.1", port=get_settings().port)
