"""GET /health: is the database reachable? Unversioned (deploy checks call it)."""

import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.db import get_engine
from transit.problems import Problem

HEALTH_TIMEOUT_S = 3

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health")
async def health(engine: Annotated[AsyncEngine, Depends(get_engine)]) -> dict[str, str]:
    try:
        async with asyncio.timeout(HEALTH_TIMEOUT_S), engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        log.warning("Health check failed: %s", type(exc).__name__)
        raise Problem("UNAVAILABLE", 503, "Database unavailable") from exc
    return {"status": "ok"}
