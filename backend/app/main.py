"""FastAPI application entrypoint: REST commerce API + remote MCP at /mcp."""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.routing import Route

from .api import auth as auth_api
from .api import cart as cart_api
from .api import catalog as catalog_api
from .api import chat as chat_api
from .api import eval_token as eval_api
from .api import health as health_api
from .api import me as me_api
from .api import orders as orders_api
from .api.deps import RateLimiter
from .config import Settings, get_settings
from .db import build_engine, build_sessionmaker, init_models
from .errors import AppError
from .mcp_server import build_mcp
from .runtime import Runtime, init_runtime, set_runtime
from .seed import ensure_catalog_seeded

logger = logging.getLogger("cravegenie.main")


class _BodySizeLimitMiddleware:
    """Reject request bodies above settings.max_body_bytes (default 256 KiB)."""

    def __init__(self, app, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def _reject(self, send) -> None:
        body = json.dumps(
            {"error": {"code": "PAYLOAD_TOO_LARGE", "message": "Request body is too large."}},
            separators=(",", ":"),
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("latin-1")),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or self.max_body_bytes <= 0:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        content_length = headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > self.max_body_bytes:
                    await self._reject(send)
                    return
            except ValueError:
                pass

        method = scope.get("method", "GET").upper()
        if method not in {"POST", "PUT", "PATCH", "DELETE"} or content_length == "0":
            await self.app(scope, receive, send)
            return

        # Read the request body ourselves so chunked/streamed bodies are also
        # limited before the app parses them. Raising from receive() would be
        # swallowed by the framework's JSON parser and turned into a 400.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > self.max_body_bytes:
                await self._reject(send)
                return
            if not message.get("more_body", False):
                break

        body_bytes = bytes(body)
        replayed = False

        async def replay_receive():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)


class _SecurityHeadersMiddleware:
    """Small baseline response headers (no behavior changes for API clients)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                if b"x-content-type-options" not in present:
                    headers.append((b"x-content-type-options", b"nosniff"))
                if b"x-frame-options" not in present:
                    headers.append((b"x-frame-options", b"DENY"))
                if b"referrer-policy" not in present:
                    headers.append((b"referrer-policy", b"no-referrer"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app(settings: Settings | None = None, runtime: Runtime | None = None) -> FastAPI:
    """Build an application instance.

    Production uses settings from env (Alembic owns schema). SQLite/dev defaults
    auto-create tables unless `AUTO_CREATE_TABLES=false`. Tests may pass explicit
    settings and/or an isolated Runtime; the global runtime is pointed at this
    app's runtime so the chat agent uses the same DB/clock.
    """
    owns_engine = runtime is None
    if runtime is None:
        settings = settings or get_settings()
        rt = init_runtime(settings)
    else:
        rt = runtime
        if settings is not None:
            rt.settings = settings
        else:
            settings = rt.settings
        set_runtime(rt)

    settings = rt.settings
    app_settings = settings

    mcp_runtime = build_mcp(rt)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            if app_settings.should_auto_create:
                await init_models(rt.engine)
            if app_settings.seed_on_startup:
                try:
                    result = await ensure_catalog_seeded(rt.sessionmaker)
                except Exception:
                    logger.exception(
                        "Catalog startup seeding failed; refusing to serve an incomplete catalog."
                    )
                    raise
                counts = result["counts"]
                if result["seeded"]:
                    logger.info(
                        "Catalog seeded on startup: %s restaurants, %s dishes, %s allergen rows.",
                        counts["restaurants"],
                        counts["dishes"],
                        counts["dish_allergens"],
                    )
                else:
                    logger.info(
                        "Catalog already complete (restaurants=%s, dishes=%s, dish_allergens=%s); "
                        "skipped startup seeding.",
                        counts["restaurants"],
                        counts["dishes"],
                        counts["dish_allergens"],
                    )
            async with mcp_runtime.manager.run():
                yield
        finally:
            if owns_engine:
                await rt.engine.dispose()

    app = FastAPI(
        title="CraveGenie",
        version="0.1.0",
        description="CraveGenie Commerce API + remote MCP server (Streamable HTTP at /mcp).",
        lifespan=lifespan,
    )
    app.state.runtime = rt
    app.state.settings = app_settings
    app.state.rate_limiter = RateLimiter()
    app.state.mcp = mcp_runtime

    # --- Routers ---
    app.include_router(health_api.router)
    app.include_router(auth_api.router)
    app.include_router(me_api.router)
    app.include_router(eval_api.router)
    app.include_router(chat_api.router)
    app.include_router(catalog_api.router)
    app.include_router(cart_api.router)
    app.include_router(orders_api.router)

    # Exact path /mcp (raw ASGI endpoint, not in OpenAPI). Route with a class
    # instance and methods=None matches every HTTP method on exactly "/mcp".
    app.router.routes.append(Route("/mcp", endpoint=mcp_runtime.endpoint, include_in_schema=False))

    # --- Exception handlers ---
    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        headers: dict[str, str] = {}
        if exc.status_code == 401:
            headers["WWW-Authenticate"] = "Bearer"
        if exc.status_code == 429 and isinstance(exc.details, dict) and "retry_after_seconds" in exc.details:
            headers["Retry-After"] = str(exc.details["retry_after_seconds"])
        return JSONResponse(status_code=exc.status_code, content=exc.to_rest(), headers=headers or None)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Do not echo `input`/`ctx` (may contain passwords or tokens).
        details = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": details})

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Unhandled server error on %s %s: %s",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "An unexpected error occurred."}},
        )

    # --- Middleware (added inner -> outer so CORS is outermost) ---
    if app_settings.max_body_bytes > 0:
        app.add_middleware(_BodySizeLimitMiddleware, max_body_bytes=app_settings.max_body_bytes)
    app.add_middleware(_SecurityHeadersMiddleware)
    if app_settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=app_settings.allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )
    return app


def build_runtime(settings: Settings) -> Runtime:
    engine = build_engine(settings)
    return Runtime(settings=settings, engine=engine, sessionmaker=build_sessionmaker(engine))


app = create_app()
