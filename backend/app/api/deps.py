"""Shared FastAPI dependencies: DB session, bearer/cookie auth, rate limiting, cookies."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlparse

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..errors import AppError
from ..models import User
from ..runtime import Runtime
from ..services import auth as auth_service


def get_runtime(request: Request) -> Runtime:
    rt = getattr(request.app.state, "runtime", None)
    if rt is None:  # pragma: no cover - only if lifespan did not run
        raise AppError("INTERNAL_ERROR", "Service is not initialized.", status_code=503)
    return rt


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


async def get_session(request: Request) -> AsyncSession:
    rt = get_runtime(request)
    async with rt.sessionmaker() as session:
        yield session


@dataclass
class AuthContext:
    user: User
    raw_token: str
    via_cookie: bool


def _bearer_token(request: Request) -> tuple[bool, str | None]:
    """Return (header_present, token). Only exact 'Bearer <token>' is accepted."""
    header = request.headers.get("authorization")
    if header is None:
        return False, None
    parts = header.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        return True, None
    return True, parts[1]


def _unauthorized(message: str = "Authentication required.") -> AppError:
    return AppError("UNAUTHORIZED", message, status_code=401)


def _origin_allowed(request: Request, settings: Settings) -> bool:
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    candidate = origin
    if not candidate and referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.netloc:
            candidate = f"{parsed.scheme}://{parsed.netloc}"
    if not candidate:
        # Non-browser clients (curl, tests) do not send Origin/Referer.
        return True
    allowed = set(settings.allowed_origins)
    # Direct same-origin REST calls (no frontend proxy) are allowed.
    host = request.headers.get("host")
    if host:
        allowed.add(f"{request.url.scheme}://{host}")
        allowed.add(f"http://{host}")
        allowed.add(f"https://{host}")
    return candidate.rstrip("/") in {a.rstrip("/") for a in allowed}


def _enforce_csrf(request: Request, settings: Settings) -> None:
    """Origin/Referer allowlist + JSON-only bodies for cookie-authenticated mutations."""
    if request.method not in {"POST", "PATCH", "PUT", "DELETE"}:
        return
    if not _origin_allowed(request, settings):
        raise AppError("CSRF_REJECTED", "Request origin is not allowed.", status_code=403)
    content_length = request.headers.get("content-length")
    has_body = (content_length is not None and content_length != "0") or "transfer-encoding" in request.headers
    if has_body:
        content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise AppError("UNSUPPORTED_MEDIA_TYPE", "Content-Type must be application/json.", status_code=415)


async def get_auth_context(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> AuthContext:
    settings = get_settings(request)
    rt = get_runtime(request)
    header_present, bearer = _bearer_token(request)
    if header_present:
        if not bearer:
            raise _unauthorized()
        user = await auth_service.validate_token(session, bearer, rt.now())
        if user is None:
            raise _unauthorized()
        return AuthContext(user=user, raw_token=bearer, via_cookie=False)

    cookie_token = request.cookies.get(settings.cookie_name)
    if not cookie_token:
        raise _unauthorized()
    user = await auth_service.validate_token(session, cookie_token, rt.now())
    if user is None:
        raise _unauthorized()
    _enforce_csrf(request, settings)
    return AuthContext(user=user, raw_token=cookie_token, via_cookie=True)


async def get_current_user(ctx: AuthContext = Depends(get_auth_context)) -> User:
    return ctx.user


def set_session_cookie(response: Response, raw_token: str, settings: Settings) -> None:
    response.set_cookie(
        key=settings.cookie_name,
        value=raw_token,
        max_age=settings.token_ttl_days * 24 * 60 * 60,
        httponly=True,
        secure=bool(settings.cookie_secure),
        samesite=settings.cookie_samesite,
        path="/",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.cookie_name,
        path="/",
        httponly=True,
        secure=bool(settings.cookie_secure),
        samesite=settings.cookie_samesite,
    )


class RateLimiter:
    """Small in-process sliding-window limiter per key (single-process monolith)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str, limit: int, window_seconds: float = 60.0) -> None:
        if limit <= 0:
            return
        now = time.monotonic()
        bucket = self._hits.setdefault(key, deque())
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
            err = AppError(
                "RATE_LIMITED",
                "Too many requests. Please wait a moment and try again.",
                {"retry_after_seconds": retry_after},
                status_code=429,
            )
            raise err
        bucket.append(now)

    def reset(self) -> None:
        self._hits.clear()


def client_key(request: Request) -> str:
    # request.client.host already reflects proxy headers when uvicorn's proxy
    # header handling is enabled by the hosting platform.
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(request: Request, bucket: str, limit: int) -> None:
    limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if limiter is not None:
        limiter.check(f"{bucket}:{client_key(request)}", limit)
