"""Authenticated profile endpoints (bearer or session cookie)."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    CartView,
    PreferencesView,
    ProfileUpdate,
    ProfileView,
    ReorderRequest,
)
from ..services import auth as auth_service
from ..services import preferences as preferences_service
from .deps import AuthContext, get_auth_context, get_runtime, get_session, get_settings

router = APIRouter(prefix="/api", tags=["profile"])


@router.get("/me", response_model=ProfileView)
async def read_me(
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> ProfileView:
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return auth_service.profile_view(ctx.user, allergens)


@router.patch("/me", response_model=ProfileView)
async def patch_me(
    data: ProfileUpdate,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> ProfileView:
    rt = get_runtime(request)
    _ = get_settings(request)
    return await auth_service.update_profile(session, ctx.user, data, rt.now())


@router.get("/me/preferences", response_model=PreferencesView)
async def read_my_preferences(
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> PreferencesView:
    """Preference memory derived from the authenticated user's past orders."""
    return await preferences_service.get_preferences(session, ctx.user)


@router.post("/me/reorder", response_model=CartView)
async def reorder_my_usual(
    request: Request,
    payload: ReorderRequest | None = Body(default=None),
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> CartView:
    """Rebuild the cart from the latest non-cancelled order (same cart policy rules)."""
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await preferences_service.reorder_usual(
        session, ctx.user, allergens, payload or ReorderRequest(), rt.now()
    )
