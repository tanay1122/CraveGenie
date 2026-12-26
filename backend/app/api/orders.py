"""Order read/track/cancel/stream helpers for the web UI (same services as MCP tools)."""
from __future__ import annotations

import asyncio
import json
import re
import time

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import AppError
from ..models import User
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
TERMINAL_STATUSES = {"DELIVERED", "CANCELLED"}
ORDER_STREAM_KEEPALIVE_SECONDS = 15.0


def _validated_order_id(order_id: str) -> str:
    normalized = order_id.strip().upper()
    if not _ORDER_ID_RE.match(normalized):
        raise AppError("ORDER_NOT_FOUND", f"Order {order_id} was not found.")
    return normalized


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"


def _order_signature(tracked: TrackOrderOutput) -> tuple:
    return (
        tracked.status,
        tracked.remaining_eta_minutes,
        tracked.can_cancel,
        len(tracked.history),
    )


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


@router.get("/{order_id}/stream")
async def stream_order(
    order_id: str,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> StreamingResponse:
    """SSE live order tracking: `order` snapshots until a terminal state or timeout.

    Ownership is checked before streaming starts (wrong user/unknown order -> the
    normal JSON 404 `ORDER_NOT_FOUND`). Each poll calls the shared `track_order`
    service so lifecycle milestones and history stay consistent with REST/MCP.
    """
    rt = get_runtime(request)
    settings = rt.settings
    order_number = _validated_order_id(order_id)
    user_id = ctx.user.id

    async with rt.sessionmaker() as session:
        user = await session.get(User, user_id)
        if user is None:
            raise AppError("ORDER_NOT_FOUND", f"Order {order_number} was not found.")
        initial = await orders_service.track_order(session, user, order_number, settings, rt.now())

    poll_seconds = max(0.05, float(settings.order_stream_poll_seconds))
    max_seconds = max(poll_seconds, float(settings.order_stream_max_seconds))

    async def event_generator():
        last_sig = _order_signature(initial)
        last_status = initial.status
        yield _sse("order", initial.model_dump(mode="json"))
        if initial.status in TERMINAL_STATUSES:
            yield _sse("done", {"order_id": order_number, "status": initial.status})
            return
        started = time.monotonic()
        last_sent = started
        while True:
            if await request.is_disconnected():
                return
            if time.monotonic() - started > max_seconds:
                yield _sse("timeout", {"order_id": order_number, "status": last_status})
                return
            await asyncio.sleep(poll_seconds)
            if await request.is_disconnected():
                return
            try:
                async with rt.sessionmaker() as session:
                    user = await session.get(User, user_id)
                    if user is None:
                        yield _sse("error", {"code": "ORDER_NOT_FOUND", "message": "Order was not found."})
                        return
                    tracked = await orders_service.track_order(
                        session, user, order_number, settings, rt.now()
                    )
            except AppError as exc:
                yield _sse("error", {"code": exc.code, "message": exc.message})
                return
            last_status = tracked.status
            sig = _order_signature(tracked)
            if sig != last_sig:
                last_sig = sig
                last_sent = time.monotonic()
                yield _sse("order", tracked.model_dump(mode="json"))
            if tracked.status in TERMINAL_STATUSES:
                yield _sse("done", {"order_id": order_number, "status": tracked.status})
                return
            # Keep idle proxies from timing out while waiting for the next lifecycle milestone.
            if (
                time.monotonic() - last_sent >= ORDER_STREAM_KEEPALIVE_SECONDS
                and time.monotonic() - started < max_seconds - 1
            ):
                last_sent = time.monotonic()
                yield ": keepalive\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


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
