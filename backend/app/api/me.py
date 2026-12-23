"""Authenticated profile endpoints (bearer or session cookie)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import ProfileUpdate, ProfileView
from ..services import auth as auth_service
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
