"""Authentication endpoints: signup, login, logout (opaque tokens + HttpOnly cookie)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import AppError
from ..schemas import LoginRequest, ProfileView, SignupRequest
from ..security import normalize_email
from ..services import auth as auth_service
from .deps import (
    AuthContext,
    clear_session_cookie,
    enforce_rate_limit,
    get_auth_context,
    get_runtime,
    get_session,
    get_settings,
    set_session_cookie,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/signup", response_model=ProfileView, status_code=201)
async def signup(
    data: SignupRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> ProfileView:
    settings = get_settings(request)
    enforce_rate_limit(request, "signup", settings.signup_rate_limit_per_min)
    rt = get_runtime(request)
    user, raw_token = await auth_service.signup(session, settings, data, rt.now())
    allergens = await auth_service.get_user_allergens(session, user.id)
    set_session_cookie(response, raw_token, settings)
    return auth_service.profile_view(user, allergens)


@router.post("/login", response_model=ProfileView)
async def login(
    data: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> ProfileView:
    settings = get_settings(request)
    enforce_rate_limit(request, "login", settings.login_rate_limit_per_min)
    rt = get_runtime(request)
    user, raw_token = await auth_service.login(
        session, settings, normalize_email(data.email), data.password, rt.now()
    )
    allergens = await auth_service.get_user_allergens(session, user.id)
    set_session_cookie(response, raw_token, settings)
    return auth_service.profile_view(user, allergens)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> Response:
    settings = get_settings(request)
    rt = get_runtime(request)
    revoked = await auth_service.revoke_token(session, ctx.raw_token, rt.now())
    if not revoked:
        raise AppError("UNAUTHORIZED", "Authentication required.", status_code=401)
    out = Response(status_code=204)
    clear_session_cookie(out, settings)
    return out
