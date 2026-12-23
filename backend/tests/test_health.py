"""Health/readiness endpoints, security headers, payload limits, app wiring."""
from __future__ import annotations

import asyncio
import json

import httpx

from app.main import app as module_app
from tests.conftest import BASE_URL, make_env


async def test_liveness_and_readiness(env):
    r = await env.client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "cravegenie"}
    lower_headers = {k.lower(): v for k, v in r.headers.items()}
    assert lower_headers["x-content-type-options"] == "nosniff"
    assert lower_headers["x-frame-options"] == "DENY"
    assert lower_headers["referrer-policy"] == "no-referrer"

    for path in ("/health/ready", "/ready"):
        r = await env.client.get(path)
        assert r.status_code == 200, r.text
        assert r.json() == {"status": "ready", "database": "ok"}


async def test_readiness_503_when_runtime_missing_or_db_down(env):
    original_rt = env.app.state.runtime
    try:
        env.app.state.runtime = None
        r = await env.client.get("/health")
        assert r.status_code == 200  # liveness does not need the DB
        for path in ("/health/ready", "/ready"):
            r = await env.client.get(path)
            assert r.status_code == 503
            assert r.json() == {"status": "not_ready", "database": "unavailable"}
    finally:
        env.app.state.runtime = original_rt

    original_sm = env.rt.sessionmaker

    def broken_sessionmaker():
        raise RuntimeError("database down")

    try:
        env.rt.sessionmaker = broken_sessionmaker
        r = await env.client.get("/health/ready")
        assert r.status_code == 503
        assert r.json() == {"status": "not_ready", "database": "unavailable"}
    finally:
        env.rt.sessionmaker = original_sm

    r = await env.client.get("/health/ready")
    assert r.status_code == 200


async def test_request_body_limit_returns_413(env):
    huge = json.dumps({"email": "a@example.com", "password": "x" * 300_000})
    r = await env.client.post(
        "/api/auth/login", content=huge, headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


async def test_small_configured_body_limit(seeded_db):
    async with make_env(seeded_db, max_body_bytes=128) as small:
        # Under the limit: validation error, not 413.
        r = await small.client.post("/api/eval/token", json={"diet": "veg"})
        assert r.status_code == 422

        # Over the limit via content-length.
        big = json.dumps(
            {"diet": "veg", "allergens": ["peanut"] * 40, "city": "Pune", "budget": 500}
        )
        r = await small.client.post(
            "/api/eval/token", content=big, headers={"Content-Type": "application/json"}
        )
        assert r.status_code == 413
        assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

        # Over the limit via a streamed/chunked body (no content-length).
        async def chunks():
            for _ in range(5):
                yield b"x" * 60

        r = await small.client.post(
            "/api/eval/token",
            content=chunks(),
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 413
        assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


async def test_openapi_lists_planned_rest_routes_but_not_mcp(env):
    r = await env.client.get("/openapi.json")
    assert r.status_code == 200
    spec = r.json()
    assert spec["info"]["title"] == "CraveGenie"
    paths = set(spec["paths"])
    expected = {
        "/health",
        "/health/ready",
        "/ready",
        "/api/auth/signup",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/me",
        "/api/eval/token",
        "/api/chat",
        "/api/cart",
        "/api/orders",
        "/api/orders/{order_id}",
        "/api/orders/{order_id}/cancel",
    }
    assert expected <= paths
    assert "/mcp" not in paths
    # Exact /mcp path exists as a raw ASGI route.
    mcp_routes = [rt for rt in env.app.router.routes if getattr(rt, "path", None) == "/mcp"]
    assert len(mcp_routes) == 1
    assert getattr(mcp_routes[0], "include_in_schema", True) is False


async def test_app_instances_do_not_share_mcp_runtime(env):
    # Each create_app builds its own session manager so multiple app instances work.
    async with make_env(env.db_url, run_lifespan=True) as other:
        assert other.app is not env.app
        assert other.app.state.mcp.manager is not env.app.state.mcp.manager
        token = await other.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=10000)
        async with other.mcp(token) as session:
            tools = await session.list_tools()
            assert len(tools.tools) == 8


def test_module_level_app_and_factory():
    from fastapi import FastAPI

    from app.main import create_app

    assert isinstance(module_app, FastAPI)
    fresh = create_app()
    assert isinstance(fresh, FastAPI)
    assert fresh.state.settings is not None
    assert fresh.state.runtime is not None
