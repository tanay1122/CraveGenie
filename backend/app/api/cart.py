"""Cart helpers for the web UI (same services as the MCP cart tools)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import AddToCartInput, AddToCartOutput, CartView, UpdateCartItemRequest
from ..services import auth as auth_service
from ..services import cart as cart_service
from .deps import AuthContext, get_auth_context, get_runtime, get_session

router = APIRouter(prefix="/api", tags=["cart"])


@router.get("/cart", response_model=CartView)
async def read_cart(
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> CartView:
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await cart_service.build_cart_view(session, ctx.user, allergens)


@router.post("/cart/items", response_model=AddToCartOutput)
async def add_cart_item(
    data: AddToCartInput,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> AddToCartOutput:
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await cart_service.add_to_cart(session, ctx.user, allergens, data, rt.now())


@router.patch("/cart/items/{dish_id}", response_model=CartView)
async def update_cart_item(
    dish_id: str,
    data: UpdateCartItemRequest,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> CartView:
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await cart_service.set_cart_item_quantity(
        session, ctx.user, allergens, dish_id.strip().upper(), data.quantity, rt.now()
    )


@router.delete("/cart/items/{dish_id}", response_model=CartView)
async def delete_cart_item(
    dish_id: str,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> CartView:
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await cart_service.remove_cart_item(
        session, ctx.user, allergens, dish_id.strip().upper(), rt.now()
    )


@router.delete("/cart", response_model=CartView)
async def delete_cart(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> CartView:
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await cart_service.clear_cart(session, ctx.user, allergens, rt.now())
