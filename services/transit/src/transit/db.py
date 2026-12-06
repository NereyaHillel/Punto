"""Database access: one async SQLAlchemy engine per app (psycopg 3)."""

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

CONNECT_TIMEOUT_S = 2
STATEMENT_TIMEOUT_MS = 2000  # server cancels any query that runs longer


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_S,
            "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
        },
    )


def get_engine(request: Request) -> AsyncEngine:
    return request.app.state.engine
