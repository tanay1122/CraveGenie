"""Liveness and readiness endpoints."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(tags=["health"])

READY_DB_TIMEOUT_SECONDS = 3.0


@router.get("/health")
async def health() -> dict:
    """Liveness: the process is up and serving HTTP."""
    return {"status": "ok", "service": "cravegenie"}


async def _readiness(request: Request) -> JSONResponse:
    rt = getattr(request.app.state, "runtime", None)
    if rt is None:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "unavailable"},
        )

    async def _ping() -> None:
        async with rt.sessionmaker() as session:
            await session.execute(text("SELECT 1"))

    try:
        await asyncio.wait_for(_ping(), timeout=READY_DB_TIMEOUT_SECONDS)
    except Exception:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "unavailable"},
        )
    return JSONResponse(status_code=200, content={"status": "ready", "database": "ok"})


@router.get("/health/ready")
async def health_ready(request: Request) -> JSONResponse:
    """Readiness: the service can query its database."""
    return await _readiness(request)


@router.get("/ready")
async def ready(request: Request) -> JSONResponse:
    """Alias for /health/ready."""
    return await _readiness(request)
