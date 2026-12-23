"""Order read/track/cancel helpers for the web UI (same services as MCP tools)."""
from __future__ import annotations

import re

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import AppError
from ..schemas import (
    CancelOrderOutput,
    CancelRestRequest,
    OrderListOutput,
    OrderView,
    PlaceOrderInput,
    PreviewOrderOutput,
    TrackOrderOutput,
)
from ..services import auth as auth_service
from ..services import orders as orders_service
from .deps import AuthContext, get_auth_context, get_runtime, get_session

router = APIRouter(prefix="/api/orders", tags=["orders"])

_ORDER_ID_RE = re.compile(r"^CG-[A-Z0-9]{6,12}$")


def _validated_order_id(order_id: str) -> str:
    normalized = order_id.strip().upper()
    if not _ORDER_ID_RE.match(normalized):
        raise AppError("ORDER_NOT_FOUND", f"Order {order_id} was not found.")
    return normalized


@router.get("", response_model=OrderListOutput)
async def list_orders(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> OrderListOutput:
    rt = get_runtime(request)
    orders = await orders_service.list_orders(session, ctx.user, rt.settings, rt.now())
    return OrderListOutput(orders=orders)


@router.post("/preview", response_model=PreviewOrderOutput)
async def preview_order(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> PreviewOrderOutput:
    """Create a single-use confirmation token bound to the current cart version."""
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await orders_service.preview_order(session, ctx.user, allergens, rt.settings, rt.now())


@router.post("", response_model=OrderView)
async def place_order(
    data: PlaceOrderInput,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> OrderView:
    """Place an order only with a valid confirmation token from preview."""
    rt = get_runtime(request)
    allergens = await auth_service.get_user_allergens(session, ctx.user.id)
    return await orders_service.place_order(session, ctx.user, allergens, data, rt.settings, rt.now())


@router.get("/{order_id}", response_model=TrackOrderOutput)
async def get_order(
    order_id: str,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> TrackOrderOutput:
    rt = get_runtime(request)
    order_number = _validated_order_id(order_id)
    return await orders_service.track_order(session, ctx.user, order_number, rt.settings, rt.now())


@router.post("/{order_id}/cancel", response_model=CancelOrderOutput)
async def cancel_order(
    order_id: str,
    request: Request,
    payload: CancelRestRequest | None = Body(default=None),
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> CancelOrderOutput:
    rt = get_runtime(request)
    order_number = _validated_order_id(order_id)
    reason = payload.reason if payload is not None else None
    return await orders_service.cancel_order(session, ctx.user, order_number, reason, rt.settings, rt.now())
