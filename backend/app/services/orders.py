"""Order preview, confirmation tokens, placement, lifecycle simulation, tracking, cancellation."""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..db import as_utc, utcnow
from ..errors import AppError
from ..models import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    OrderStatusEvent,
    Restaurant,
    User,
)
from ..rules import compute_eta, dish_safety
from ..schemas import (
    CancelOrderOutput,
    CartItemView,
    EtaView,
    OrderEventView,
    OrderItemView,
    OrderView,
    PlaceOrderInput,
    PreviewOrderOutput,
    PricingView,
    TrackOrderOutput,
)
from ..security import generate_confirmation_token, generate_order_number, hash_token
from .cart import (
    budget_view,
    cart_fingerprint,
    get_active_cart,
    get_cart_items,
    validate_dish_policy,
)
from .catalog import load_declared_allergens, resolve_user_location, restaurant_brief

LIFECYCLE_ORDER = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = {"PLACED", "ACCEPTED", "PREPARING"}
TERMINAL = {"DELIVERED", "CANCELLED"}


def _milestone_seconds(settings: Settings) -> dict[str, int]:
    return {
        "ACCEPTED": settings.order_accept_seconds,
        "PREPARING": settings.order_prepare_seconds,
        "OUT_FOR_DELIVERY": settings.order_dispatch_seconds,
        "DELIVERED": settings.order_deliver_seconds,
    }


async def _load_cart_details(
    session: AsyncSession, cart: Cart
) -> tuple[list[CartItem], dict[str, Dish], dict[str, list[str]]]:
    items = await get_cart_items(session, cart.id)
    dish_ids = [i.dish_id for i in items]
    dishes = {d.id: d for d in (await session.execute(select(Dish).where(Dish.id.in_(dish_ids)))).scalars().all()}
    allergen_map = await load_declared_allergens(session, dish_ids)
    return items, dishes, allergen_map


async def _revalidate_cart_items(
    session: AsyncSession, user: User, profile_allergens: list[str], cart: Cart
) -> tuple[Restaurant, list[tuple[CartItem, Dish, list[str]]], int, int]:
    """
    Revalidate a cart for preview/place. Returns (restaurant, rows, subtotal, prep_minutes_max).
    Raises CART_EMPTY, RESTAURANT_CLOSED, DIET/ALLERGEN*/BUDGET_EXCEEDED.
    """
    items, dishes, allergen_map = await _load_cart_details(session, cart)
    if not items or cart.restaurant_id is None:
        raise AppError("CART_EMPTY", "Your cart is empty. Add a dish before previewing an order.")
    restaurant = await session.get(Restaurant, cart.restaurant_id)
    if restaurant is None:
        raise AppError("RESTAURANT_NOT_FOUND", "The cart's restaurant was not found.")
    if not restaurant.is_open:
        raise AppError(
            "RESTAURANT_CLOSED",
            f"{restaurant.name} is currently closed and cannot accept orders.",
            {"restaurant_id": restaurant.id},
        )
    rows: list[tuple[CartItem, Dish, list[str]]] = []
    subtotal = 0
    prep_max = 0
    for it in items:
        dish = dishes.get(it.dish_id)
        if dish is None:
            raise AppError("DISH_NOT_FOUND", f"Dish {it.dish_id} is no longer available.", {"dish_id": it.dish_id})
        if dish.restaurant_id != restaurant.id:
            raise AppError("CART_RESTAURANT_CONFLICT", "Cart contains items from multiple restaurants.")
        declared = allergen_map.get(dish.id, [])
        validate_dish_policy(dish=dish, declared=declared, user=user, profile_allergens=profile_allergens)
        rows.append((it, dish, declared))
        subtotal += it.quantity * it.unit_price
        prep_max = max(prep_max, dish.prep_minutes)
    if user.budget is not None and subtotal > user.budget:
        raise AppError(
            "BUDGET_EXCEEDED",
            f"Cart total ₹{subtotal} exceeds your budget of ₹{user.budget}.",
            {"budget": user.budget, "current_subtotal": subtotal, "new_subtotal": subtotal},
        )
    return restaurant, rows, subtotal, prep_max


def _cart_item_views(rows: list[tuple[CartItem, Dish, list[str]]], user: User, profile_allergens: list[str]) -> list[CartItemView]:
    views: list[CartItemView] = []
    for it, dish, declared in rows:
        safety = dish_safety(
            diet=user.diet,
            profile_allergens=profile_allergens,
            veg_type=dish.veg_type,
            jain_friendly=bool(dish.jain_friendly),
            declared_allergens=declared,
            info_status=dish.allergen_info_status,
        )
        views.append(
            CartItemView(
                dish_id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                quantity=it.quantity,
                unit_price=it.unit_price,
                line_total=it.quantity * it.unit_price,
                prep_minutes=dish.prep_minutes,
                allergens=declared,
                allergen_info_status=dish.allergen_info_status,
                safe_for_user=bool(safety["safe_for_user"]),
            )
        )
    return views


async def _compute_cart_eta(
    session: AsyncSession, user: User, restaurant: Restaurant, prep_max: int, settings: Settings
) -> dict:
    location = await resolve_user_location(session, user)
    if location is None:
        raise AppError(
            "LOCATION_UNAVAILABLE",
            "We could not resolve a delivery location for ETA. Add coordinates or choose a supported city.",
        )
    lat, lng, loc_kind = location
    return compute_eta(
        prep_max,
        float(restaurant.lat),
        float(restaurant.lng),
        lat,
        lng,
        settings.avg_travel_speed_kmph,
        loc_kind,
    )


async def preview_order(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    settings: Settings,
    now: datetime | None = None,
) -> PreviewOrderOutput:
    now = now or utcnow()
    cart = await get_active_cart(session, user.id, lock=True)
    if cart is None:
        raise AppError("CART_EMPTY", "Your cart is empty. Add a dish before previewing an order.")
    restaurant, rows, subtotal, prep_max = await _revalidate_cart_items(session, user, profile_allergens, cart)
    eta = await _compute_cart_eta(session, user, restaurant, prep_max, settings)
    total = subtotal
    requires_high_value = total > settings.high_value_threshold

    # Supersede older active confirmations for this user.
    await session.execute(
        update(OrderConfirmation)
        .where(OrderConfirmation.user_id == user.id, OrderConfirmation.status == "active")
        .values(status="superseded")
        .execution_options(synchronize_session=False)
    )
    raw_token = generate_confirmation_token()
    fp = cart_fingerprint(
        user_id=user.id,
        cart_id=cart.id,
        restaurant_id=restaurant.id,
        items=[(it.dish_id, it.quantity, it.unit_price) for it, _, _ in rows],
        subtotal=subtotal,
    )
    expires_at = now + timedelta(seconds=settings.confirmation_ttl_seconds)
    session.add(
        OrderConfirmation(
            id=str(uuid.uuid4()),
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            cart_fingerprint=fp,
            token_hash=hash_token(raw_token),
            restaurant_id=restaurant.id,
            subtotal=subtotal,
            total=total,
            requires_high_value_confirmation=requires_high_value,
            status="active",
            expires_at=expires_at,
            created_at=now,
        )
    )
    await session.commit()
    return PreviewOrderOutput(
        confirmation_token=raw_token,
        expires_at=expires_at,
        expires_in_seconds=settings.confirmation_ttl_seconds,
        requires_high_value_confirmation=requires_high_value,
        high_value_threshold=settings.high_value_threshold,
        restaurant=restaurant_brief(restaurant),
        items=_cart_item_views(rows, user, profile_allergens),
        pricing=PricingView(subtotal=subtotal, total=total),
        eta=EtaView(**eta),
        budget=budget_view(user.budget, subtotal),
    )


def _order_item_views(order_items: list[OrderItem]) -> list[OrderItemView]:
    return [
        OrderItemView(
            dish_id=oi.dish_id,
            name=oi.name,
            veg_type=oi.veg_type,
            jain_friendly=bool(oi.jain_friendly),
            quantity=oi.quantity,
            unit_price=oi.unit_price,
            line_total=oi.line_total,
            allergens=list(oi.allergens or []),
            allergen_info_status=oi.allergen_info_status,
            prep_minutes=oi.prep_minutes,
        )
        for oi in order_items
    ]


def _order_eta(order: Order) -> EtaView:
    if order.eta_snapshot:
        return EtaView(**order.eta_snapshot)
    # Fallback for legacy rows: reconstruct a consistent view.
    return EtaView(
        prep_minutes=0,
        travel_minutes=order.eta_minutes,
        total_minutes=order.eta_minutes,
        distance_km=float(order.distance_km),
        speed_kmph=25.0,
        user_location="city_centroid",
    )


async def _order_view(session: AsyncSession, order: Order, now: datetime) -> OrderView:
    restaurant = await session.get(Restaurant, order.restaurant_id)
    if restaurant is None:
        raise AppError("RESTAURANT_NOT_FOUND", "Order restaurant not found.")
    items = list(
        (await session.execute(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id))).scalars().all()
    )
    est = as_utc(order.estimated_delivery_at)
    if order.status in TERMINAL:
        remaining = 0
    else:
        remaining = max(0, int(math.ceil((est - now).total_seconds() / 60.0)))
    return OrderView(
        order_id=order.order_number,
        status=order.status,
        restaurant=restaurant_brief(restaurant),
        items=_order_item_views(items),
        pricing=PricingView(subtotal=order.subtotal, total=order.total),
        eta=_order_eta(order),
        placed_at=as_utc(order.placed_at),
        estimated_delivery_at=est,
        remaining_eta_minutes=remaining,
        can_cancel=order.status in CANCELLABLE,
        cancelled_at=as_utc(order.cancelled_at),
        cancellation_reason=order.cancellation_reason,
    )


async def _raise_cart_stale(session: AsyncSession, conf: OrderConfirmation, now: datetime) -> None:
    """Cart changed after preview: stale if the token is still active; if a
    concurrent placement already consumed it, use the same generic invalid error."""
    row = (
        await session.execute(
            select(OrderConfirmation.status, OrderConfirmation.expires_at).where(OrderConfirmation.id == conf.id)
        )
    ).one_or_none()
    if row is None or row.status != "active" or as_utc(row.expires_at) <= now:
        raise AppError(
            "CONFIRMATION_INVALID",
            "This confirmation is invalid or has expired. Please preview your order again.",
        )
    raise AppError(
        "CONFIRMATION_STALE",
        "Your cart changed after this preview. Please preview the order again before confirming.",
    )


async def place_order(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    inp: PlaceOrderInput,
    settings: Settings,
    now: datetime | None = None,
) -> OrderView:
    now = now or utcnow()
    token_hash = hash_token(inp.confirmation_token)
    # Serialize on the confirmation row; wrong user / missing / used / expired -> identical generic error.
    conf = (
        await session.execute(
            select(OrderConfirmation)
            .where(
                OrderConfirmation.token_hash == token_hash,
                OrderConfirmation.user_id == user.id,
                OrderConfirmation.status == "active",
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if conf is None or as_utc(conf.expires_at) <= now:
        raise AppError(
            "CONFIRMATION_INVALID",
            "This confirmation is invalid or has expired. Please preview your order again.",
        )

    cart = await get_active_cart(session, user.id, lock=True)
    if cart is None or cart.id != conf.cart_id:
        await _raise_cart_stale(session, conf, now)
    if cart.version != conf.cart_version:
        # Cart mutations (add/update/clear/replace) always bump version, so this
        # is a stale confirmation even when the cart no longer has any items.
        await _raise_cart_stale(session, conf, now)
    restaurant, rows, subtotal, prep_max = await _revalidate_cart_items(session, user, profile_allergens, cart)
    fp = cart_fingerprint(
        user_id=user.id,
        cart_id=cart.id,
        restaurant_id=restaurant.id,
        items=[(it.dish_id, it.quantity, it.unit_price) for it, _, _ in rows],
        subtotal=subtotal,
    )
    if conf.cart_fingerprint != fp or conf.restaurant_id != restaurant.id:
        await _raise_cart_stale(session, conf, now)
    if conf.requires_high_value_confirmation and not inp.high_value_confirmed:
        raise AppError(
            "HIGH_VALUE_CONFIRMATION_REQUIRED",
            f"This order total is ₹{conf.total}, above ₹{settings.high_value_threshold}. "
            "Please confirm the high-value order explicitly.",
            {"total": conf.total, "threshold": settings.high_value_threshold},
        )
    eta = await _compute_cart_eta(session, user, restaurant, prep_max, settings)

    # Atomic single-use consumption: conditional update.
    result = await session.execute(
        update(OrderConfirmation)
        .where(
            OrderConfirmation.id == conf.id,
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.status == "active",
            OrderConfirmation.expires_at > now,
        )
        .values(status="used", used_at=now)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        await session.rollback()
        raise AppError(
            "CONFIRMATION_INVALID",
            "This confirmation is invalid or has expired. Please preview your order again.",
        )

    order = Order(
        id=str(uuid.uuid4()),
        order_number="",
        user_id=user.id,
        restaurant_id=restaurant.id,
        status="PLACED",
        subtotal=subtotal,
        total=subtotal,
        eta_minutes=eta["total_minutes"],
        distance_km=eta["distance_km"],
        eta_snapshot=eta,
        placed_at=now,
        estimated_delivery_at=now + timedelta(minutes=eta["total_minutes"]),
        created_at=now,
        updated_at=now,
    )
    for _ in range(8):
        candidate = generate_order_number()
        exists = (await session.execute(select(Order.id).where(Order.order_number == candidate))).scalar_one_or_none()
        if not exists:
            order.order_number = candidate
            break
    else:  # pragma: no cover
        order.order_number = "CG-" + uuid.uuid4().hex[:8].upper()
    session.add(order)
    await session.flush()
    for it, dish, declared in rows:
        session.add(
            OrderItem(
                order_id=order.id,
                dish_id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=bool(dish.jain_friendly),
                allergens=list(declared),
                allergen_info_status=dish.allergen_info_status,
                unit_price=it.unit_price,
                quantity=it.quantity,
                line_total=it.quantity * it.unit_price,
                prep_minutes=dish.prep_minutes,
            )
        )
    session.add(
        OrderStatusEvent(order_id=order.id, from_status=None, to_status="PLACED", occurred_at=now, note="Order placed")
    )
    cart.status = "converted"
    cart.restaurant_id = None
    cart.version += 1
    cart.updated_at = now
    await session.commit()
    return await _order_view(session, order, now)


async def _apply_lifecycle(session: AsyncSession, order: Order, settings: Settings, now: datetime) -> bool:
    """Lazily advance simulated milestones. Returns True if any transition occurred."""
    if order.status in TERMINAL:
        return False
    placed = as_utc(order.placed_at)
    elapsed = (now - placed).total_seconds()
    milestones = _milestone_seconds(settings)
    current_idx = LIFECYCLE_ORDER.index(order.status)
    target_idx = current_idx
    for idx in range(current_idx + 1, len(LIFECYCLE_ORDER)):
        status = LIFECYCLE_ORDER[idx]
        if elapsed >= milestones[status]:
            target_idx = idx
        else:
            break
    if target_idx == current_idx:
        return False
    prev = order.status
    for idx in range(current_idx + 1, target_idx + 1):
        status = LIFECYCLE_ORDER[idx]
        occurred = placed + timedelta(seconds=milestones[status])
        session.add(
            OrderStatusEvent(
                order_id=order.id,
                from_status=prev,
                to_status=status,
                occurred_at=occurred,
                note="Simulated lifecycle",
            )
        )
        prev = status
    order.status = LIFECYCLE_ORDER[target_idx]
    order.updated_at = now
    await session.flush()
    return True


async def _load_owned_order(session: AsyncSession, user: User, order_number: str, lock: bool = True) -> Order | None:
    stmt = select(Order).where(Order.order_number == order_number, Order.user_id == user.id)
    if lock:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def track_order(
    session: AsyncSession,
    user: User,
    order_number: str,
    settings: Settings,
    now: datetime | None = None,
) -> TrackOrderOutput:
    now = now or utcnow()
    order = await _load_owned_order(session, user, order_number, lock=True)
    if order is None:
        raise AppError("ORDER_NOT_FOUND", f"Order {order_number} was not found.")
    changed = await _apply_lifecycle(session, order, settings, now)
    if changed:
        await session.commit()
    restaurant = await session.get(Restaurant, order.restaurant_id)
    if restaurant is None:
        raise AppError("RESTAURANT_NOT_FOUND", "Order restaurant not found.")
    items = list(
        (await session.execute(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id))).scalars().all()
    )
    events = list(
        (
            await session.execute(
                select(OrderStatusEvent).where(OrderStatusEvent.order_id == order.id).order_by(OrderStatusEvent.id)
            )
        )
        .scalars()
        .all()
    )
    est = as_utc(order.estimated_delivery_at)
    if order.status in TERMINAL:
        remaining = 0
    else:
        remaining = max(0, int(math.ceil((est - now).total_seconds() / 60.0)))
    return TrackOrderOutput(
        order_id=order.order_number,
        status=order.status,
        restaurant=restaurant_brief(restaurant),
        items=_order_item_views(items),
        pricing=PricingView(subtotal=order.subtotal, total=order.total),
        placed_at=as_utc(order.placed_at),
        estimated_delivery_at=est,
        remaining_eta_minutes=remaining,
        can_cancel=order.status in CANCELLABLE,
        history=[OrderEventView(status=e.to_status, at=as_utc(e.occurred_at)) for e in events],
        cancelled_at=as_utc(order.cancelled_at),
        cancellation_reason=order.cancellation_reason,
    )


async def cancel_order(
    session: AsyncSession,
    user: User,
    order_number: str,
    reason: str | None,
    settings: Settings,
    now: datetime | None = None,
) -> CancelOrderOutput:
    now = now or utcnow()
    order = await _load_owned_order(session, user, order_number, lock=True)
    if order is None:
        raise AppError("ORDER_NOT_FOUND", f"Order {order_number} was not found.")
    await _apply_lifecycle(session, order, settings, now)
    if order.status not in CANCELLABLE:
        await session.commit()  # persist any lifecycle transitions
        raise AppError(
            "ORDER_NOT_CANCELLABLE",
            f"Order {order_number} is {order.status} and can no longer be cancelled.",
            {"status": order.status},
        )
    prev = order.status
    order.status = "CANCELLED"
    order.cancelled_at = now
    order.cancellation_reason = reason
    order.updated_at = now
    session.add(
        OrderStatusEvent(
            order_id=order.id,
            from_status=prev,
            to_status="CANCELLED",
            occurred_at=now,
            note=reason or "Cancelled by user",
        )
    )
    await session.commit()
    return CancelOrderOutput(order_id=order.order_number, status="CANCELLED", cancelled_at=now, reason=reason)


async def list_orders(session: AsyncSession, user: User, settings: Settings, now: datetime | None = None) -> list[OrderView]:
    now = now or utcnow()
    orders = list(
        (
            await session.execute(
                select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc(), Order.id.desc())
            )
        )
        .scalars()
        .all()
    )
    views: list[OrderView] = []
    for order in orders:
        if order.status not in TERMINAL:
            await _apply_lifecycle(session, order, settings, now)
        views.append(await _order_view(session, order, now))
    await session.commit()
    return views
