"""Preference memory derived from past orders + one-transaction reorder.

Only non-cancelled orders count as preferences. Everything is computed from
the user's own orders (never client-supplied identity) and reorders revalidate
the full cart policy (open restaurant, diet, allergens, budget, limits) before
mutating anything.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import as_utc, utcnow
from ..errors import AppError
from ..models import Cart, CartItem, Dish, Order, OrderItem, Restaurant, User
from ..schemas import (
    CartView,
    PreferenceDishView,
    PreferenceRestaurantView,
    PreferencesView,
    ReorderRequest,
)
from .cart import (
    MAX_CART_ITEMS,
    MAX_LINE_QUANTITY,
    build_cart_view,
    get_active_cart,
    get_cart_items,
    validate_dish_policy,
)
from .catalog import load_declared_allergens


async def _load_history(
    session: AsyncSession, user_id: str
) -> tuple[list[Order], dict[str, list[OrderItem]], dict[str, Restaurant]]:
    orders = list(
        (
            await session.execute(
                select(Order)
                .where(Order.user_id == user_id, Order.status != "CANCELLED")
                .order_by(Order.placed_at.desc(), Order.id.desc())
            )
        )
        .scalars()
        .all()
    )
    if not orders:
        return [], {}, {}
    order_ids = [o.id for o in orders]
    items = list(
        (
            await session.execute(
                select(OrderItem).where(OrderItem.order_id.in_(order_ids)).order_by(OrderItem.id)
            )
        )
        .scalars()
        .all()
    )
    items_by_order: dict[str, list[OrderItem]] = {}
    for item in items:
        items_by_order.setdefault(item.order_id, []).append(item)
    restaurant_ids = {o.restaurant_id for o in orders}
    restaurants = {
        r.id: r
        for r in (await session.execute(select(Restaurant).where(Restaurant.id.in_(restaurant_ids)))).scalars().all()
    }
    return orders, items_by_order, restaurants


async def get_preferences(session: AsyncSession, user: User) -> PreferencesView:
    """Summarize favorite restaurant/dish and the usual items from the last order."""
    orders, items_by_order, restaurants = await _load_history(session, user.id)
    if not orders:
        return PreferencesView(
            total_orders=0,
            last_order_id=None,
            last_order_at=None,
            favorite_restaurant=None,
            favorite_dish=None,
            usual_items=[],
        )

    last = orders[0]
    last_restaurant = restaurants.get(last.restaurant_id)

    # Aggregate dish stats across all non-cancelled orders (newest first).
    dish_stats: dict[str, dict] = {}
    for rank, order in enumerate(orders):
        for item in items_by_order.get(order.id, []):
            stat = dish_stats.get(item.dish_id)
            if stat is None:
                stat = {
                    "dish_id": item.dish_id,
                    "name": item.name,
                    "quantity": 0,
                    "times_ordered": 0,
                    "restaurant_id": order.restaurant_id,
                    "unit_price": item.unit_price,
                    "best_rank": rank,
                    "last_rank": rank,
                }
                dish_stats[item.dish_id] = stat
            stat["quantity"] += item.quantity
            stat["times_ordered"] += 1
            if rank < stat["best_rank"]:
                stat["best_rank"] = rank
                stat["name"] = item.name
                stat["unit_price"] = item.unit_price
            stat["last_rank"] = max(stat["last_rank"], rank)

    def _dish_view(stat: dict, *, quantity: int | None = None) -> PreferenceDishView:
        rest = restaurants.get(stat["restaurant_id"])
        return PreferenceDishView(
            dish_id=stat["dish_id"],
            name=stat["name"],
            quantity=int(quantity if quantity is not None else stat["quantity"]),
            times_ordered=int(stat["times_ordered"]),
            restaurant_id=stat["restaurant_id"],
            restaurant_name=rest.name if rest is not None else "Unknown restaurant",
            unit_price=int(stat["unit_price"]),
        )

    favorite_dish = None
    if dish_stats:
        best = min(
            dish_stats.values(),
            key=lambda s: (-s["quantity"], -s["times_ordered"], s["best_rank"], s["dish_id"]),
        )
        favorite_dish = _dish_view(best)

    usual_items = [
        _dish_view(
            dish_stats[item.dish_id],
            quantity=item.quantity,
        )
        for item in items_by_order.get(last.id, [])
        if item.dish_id in dish_stats
    ]

    # Favorite restaurant: most non-cancelled orders, tie-break by most recent.
    rest_counts: dict[str, int] = {}
    rest_latest: dict[str, tuple[int, datetime]] = {}
    for rank, order in enumerate(orders):
        rest_counts[order.restaurant_id] = rest_counts.get(order.restaurant_id, 0) + 1
        if order.restaurant_id not in rest_latest:
            rest_latest[order.restaurant_id] = (rank, as_utc(order.placed_at))
    favorite_restaurant = None
    if rest_counts:
        fav_id = min(rest_counts, key=lambda rid: (-rest_counts[rid], rest_latest[rid][0], rid))
        fav = restaurants.get(fav_id)
        if fav is not None:
            favorite_restaurant = PreferenceRestaurantView(
                id=fav.id,
                name=fav.name,
                city=fav.city,
                cuisine=fav.cuisine,
                is_open=bool(fav.is_open),
                order_count=rest_counts[fav_id],
                last_ordered_at=rest_latest[fav_id][1],
            )

    return PreferencesView(
        total_orders=len(orders),
        last_order_id=last.order_number,
        last_order_at=as_utc(last.placed_at),
        favorite_restaurant=favorite_restaurant,
        favorite_dish=favorite_dish,
        usual_items=usual_items,
    )


async def reorder_usual(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    inp: ReorderRequest | None = None,
    now: datetime | None = None,
) -> CartView:
    """Rebuild the cart from the user's latest non-cancelled order.

    All policy checks (closed restaurant, dish existence, diet, allergens,
    budget, line/cart limits) happen before any cart mutation, then the cart is
    replaced in a single transaction. A cart from a different restaurant needs
    explicit `replace_cart=true` (same consent rule as add_to_cart).
    """
    inp = inp or ReorderRequest()
    now = now or utcnow()

    stmt = select(Order).where(Order.user_id == user.id, Order.status != "CANCELLED")
    if inp.restaurant_id:
        stmt = stmt.where(Order.restaurant_id == inp.restaurant_id)
    order = (
        await session.execute(stmt.order_by(Order.placed_at.desc(), Order.id.desc()).limit(1))
    ).scalar_one_or_none()
    if order is None:
        raise AppError(
            "NO_ORDER_HISTORY",
            "No past order is available to reorder yet.",
            {"restaurant_id": inp.restaurant_id} if inp.restaurant_id else None,
        )
    items = list(
        (await session.execute(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id)))
        .scalars()
        .all()
    )
    if not items:
        raise AppError("NO_ORDER_HISTORY", "No past order is available to reorder yet.")

    restaurant = await session.get(Restaurant, order.restaurant_id)
    if restaurant is None:
        raise AppError("RESTAURANT_NOT_FOUND", f"Restaurant {order.restaurant_id} was not found.")
    if not restaurant.is_open:
        raise AppError(
            "RESTAURANT_CLOSED",
            f"{restaurant.name} is currently closed and cannot accept orders.",
            {"restaurant_id": restaurant.id},
        )

    quantities: dict[str, int] = {}
    for item in items:
        quantities[item.dish_id] = quantities.get(item.dish_id, 0) + item.quantity
    for dish_id, qty in quantities.items():
        if qty > MAX_LINE_QUANTITY:
            raise AppError(
                "QUANTITY_LIMIT_EXCEEDED",
                f"You can order at most {MAX_LINE_QUANTITY} of one dish per line.",
                {"dish_id": dish_id, "limit": MAX_LINE_QUANTITY},
            )
    if sum(quantities.values()) > MAX_CART_ITEMS:
        raise AppError(
            "QUANTITY_LIMIT_EXCEEDED",
            f"A cart can hold at most {MAX_CART_ITEMS} items.",
            {"limit": MAX_CART_ITEMS},
        )

    dish_ids = list(quantities)
    dishes = {
        d.id: d for d in (await session.execute(select(Dish).where(Dish.id.in_(dish_ids)))).scalars().all()
    }
    allergen_map = await load_declared_allergens(session, dish_ids)
    rows: list[tuple[Dish, int]] = []
    subtotal = 0
    for dish_id, qty in quantities.items():
        dish = dishes.get(dish_id)
        if dish is None or dish.restaurant_id != restaurant.id:
            raise AppError("DISH_NOT_FOUND", f"Dish {dish_id} is no longer available.", {"dish_id": dish_id})
        declared = allergen_map.get(dish.id, [])
        validate_dish_policy(dish=dish, declared=declared, user=user, profile_allergens=profile_allergens)
        rows.append((dish, qty))
        subtotal += qty * dish.price
    if user.budget is not None and subtotal > user.budget:
        raise AppError(
            "BUDGET_EXCEEDED",
            f"Reordering your usual would total ₹{subtotal}, above your budget of ₹{user.budget}.",
            {"budget": user.budget, "current_subtotal": None, "new_subtotal": subtotal},
        )

    cart = await get_active_cart(session, user.id, lock=True)
    existing_items = await get_cart_items(session, cart.id) if cart is not None else []
    if (
        cart is not None
        and existing_items
        and cart.restaurant_id != restaurant.id
        and not inp.replace_cart
    ):
        old_rest = await session.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
        raise AppError(
            "CART_RESTAURANT_CONFLICT",
            f"Your cart has items from {old_rest.name if old_rest else 'another restaurant'}. "
            f"Confirm replacing the cart to reorder from {restaurant.name}.",
            {"current_restaurant_id": cart.restaurant_id, "requested_restaurant_id": restaurant.id},
        )

    if cart is None:
        cart = Cart(
            id=str(uuid.uuid4()),
            user_id=user.id,
            restaurant_id=restaurant.id,
            status="active",
            version=0,
        )
        session.add(cart)
        await session.flush()
    else:
        await session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        cart.restaurant_id = restaurant.id
    for dish, qty in rows:
        session.add(
            CartItem(cart_id=cart.id, dish_id=dish.id, quantity=qty, unit_price=dish.price)
        )
    cart.version += 1
    cart.updated_at = now
    await session.commit()
    return await build_cart_view(session, user, profile_allergens)
