"""Thin REST adapters over the shared catalog services for the web storefront.

No business rules live here: search/menu visibility, allergen safety and ETA all
come from `app.services.catalog`, exactly like the MCP tools and chat agent.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import AppError
from ..rules import DATASET_ALLERGENS
from ..schemas import (
    CatalogMetaOutput,
    GetMenuInput,
    GetMenuOutput,
    RecommendedDishesOutput,
    SearchRestaurantsInput,
    SearchRestaurantsOutput,
)
from ..services import auth as auth_service
from ..services import catalog as catalog_service
from .deps import AuthContext, get_auth_context, get_runtime, get_session

router = APIRouter(prefix="/api", tags=["catalog"])

_RESTAURANT_ID_RE = re.compile(r"^R\d{3}$")


def _validated_restaurant_id(restaurant_id: str) -> str:
    normalized = restaurant_id.strip().upper()
    if not _RESTAURANT_ID_RE.match(normalized):
        raise AppError("RESTAURANT_NOT_FOUND", f"Restaurant {restaurant_id} was not found.")
    return normalized


@router.get("/catalog/meta", response_model=CatalogMetaOutput)
async def catalog_meta(session: AsyncSession = Depends(get_session)) -> CatalogMetaOutput:
    """Public catalog facts derived from real catalog rows (no user data)."""
    return CatalogMetaOutput(
        cities=await catalog_service.available_cities(session),
        cuisines=await catalog_service.available_cuisines(session),
        allergens=list(DATASET_ALLERGENS),
    )


@router.get("/restaurants", response_model=SearchRestaurantsOutput)
async def list_restaurants(
    request: Request,
    query: str | None = Query(None, max_length=100),
    city: str | None = Query(None, max_length=80),
    cuisine: str | None = Query(None, max_length=60),
    open_only: bool = False,
    compatible_only: bool = False,
    max_eta_minutes: int | None = Query(None, ge=1, le=240),
    min_rating: float | None = Query(None, ge=0, le=5),
    price_band: int | None = Query(None, ge=1, le=4),
    max_dish_price: int | None = Query(None, ge=1),
    limit: int = Query(25, ge=1, le=25),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> SearchRestaurantsOutput:
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    inp = SearchRestaurantsInput(
        query=query,
        city=city,
        cuisine=cuisine,
        open_only=open_only,
        compatible_only=compatible_only,
        max_eta_minutes=max_eta_minutes,
        min_rating=min_rating,
        price_band=price_band,
        max_dish_price=max_dish_price,
        limit=limit,
        offset=offset,
    )
    return await catalog_service.search_restaurants(session, ctx.user, allergens, inp, rt.settings)


@router.get("/restaurants/{restaurant_id}/menu", response_model=GetMenuOutput)
async def restaurant_menu(
    restaurant_id: str,
    request: Request,
    query: str | None = Query(None, max_length=100),
    safe_only: bool = False,
    max_price: int | None = Query(None, ge=1),
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> GetMenuOutput:
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    inp = GetMenuInput(
        restaurant_id=_validated_restaurant_id(restaurant_id),
        query=query,
        safe_only=safe_only,
        max_price=max_price,
    )
    return await catalog_service.get_menu(session, ctx.user, allergens, inp, rt.settings)


@router.get("/dishes/recommended", response_model=RecommendedDishesOutput)
async def list_recommended_dishes(
    request: Request,
    city: str | None = Query(None, max_length=80),
    limit: int = Query(8, ge=1, le=20),
    max_price: int | None = Query(None, ge=1),
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> RecommendedDishesOutput:
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await catalog_service.recommended_dishes(
        session,
        ctx.user,
        allergens,
        city=city,
        limit=limit,
        max_price=max_price,
        settings=rt.settings,
    )
