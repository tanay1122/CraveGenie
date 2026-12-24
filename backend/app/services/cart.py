"""Cart service: one active cart per user, single-restaurant rule, budget + policy checks."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..db import utcnow
from ..errors import AppError
from ..models import Cart, CartItem, Dish, Restaurant, User
from ..rules import allergen_block_code, dish_safety, evaluate_allergens, normalize_allergens
from ..schemas import (
    AddToCartInput,
    AddToCartOutput,
    BudgetView,
    CartItemView,
    CartView,
    PricingView,
)
from .catalog import load_declared_allergens, restaurant_brief

MAX_LINE_QUANTITY = 20
MAX_CART_ITEMS = 50


async def get_active_cart(session: AsyncSession, user_id: str, lock: bool = False) -> Cart | None:
    stmt = select(Cart).where(Cart.user_id == user_id, Cart.status == "active")
    if lock:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_cart_items(session: AsyncSession, cart_id: str) -> list[CartItem]:
    return list(
        (await session.execute(select(CartItem).where(CartItem.cart_id == cart_id).order_by(CartItem.id))).scalars().all()
    )


def validate_dish_policy(
    *,
    dish: Dish,
    declared: list[str],
    user: User,
    profile_allergens: list[str],
) -> None:
    """Raises the proper policy error (precedence: diet, allergen conflict, unverifiable, unknown)."""
    if diet_fail := not _diet_ok(user.diet, dish.veg_type, bool(dish.jain_friendly)):
        raise AppError(
            "DIET_VIOLATION",
            f"{dish.name} does not fit your {user.diet} diet.",
            {"dish_id": dish.id, "diet": user.diet},
        )
    evaluation = evaluate_allergens(declared, dish.allergen_info_status, profile_allergens)
    code = allergen_block_code(evaluation)
    if code == "ALLERGEN_CONFLICT":
        raise AppError(
            "ALLERGEN_CONFLICT",
            f"{dish.name} contains a declared allergen from your profile: {', '.join(evaluation['allergen_conflict'])}.",
            {"dish_id": dish.id, "allergens": evaluation["allergen_conflict"]},
        )
    if code == "ALLERGEN_UNVERIFIABLE":
        raise AppError(
            "ALLERGEN_UNVERIFIABLE",
            "Your allergen profile includes a custom allergen that the dataset cannot verify; no dish can be confirmed safe.",
            {"dish_id": dish.id, "custom_allergens": evaluation["custom_allergens"]},
        )
    if code == "ALLERGEN_UNKNOWN":
        raise AppError(
            "ALLERGEN_UNKNOWN",
            f"Allergen information for {dish.name} is unknown (no declared allergen data), so it cannot be treated as safe for your allergy profile.",
            {"dish_id": dish.id, "allergen_info_status": dish.allergen_info_status},
        )


def _diet_ok(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    from ..rules import diet_ok

    return diet_ok(diet, veg_type, jain_friendly)


def budget_view(budget: int | None, subtotal: int) -> BudgetView:
    if budget is None:
        return BudgetView(limit=None, remaining=None, exceeded=False)
    remaining = budget - subtotal
    return BudgetView(limit=budget, remaining=remaining, exceeded=subtotal > budget)


async def build_cart_view(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    cart: Cart | None = None,
) -> CartView:
    cart = cart if cart is not None else await get_active_cart(session, user.id)
    empty = CartView(
        cart_id=None,
        version=0,
        restaurant=None,
        items=[],
        item_count=0,
        pricing=PricingView(subtotal=0, total=0),
        budget=budget_view(user.budget, 0),
        warnings=[],
    )
    if cart is None:
        return empty
    items = await get_cart_items(session, cart.id)
    if not items or cart.restaurant_id is None:
        return empty
    restaurant = await session.get(Restaurant, cart.restaurant_id)
    dish_ids = [i.dish_id for i in items]
    dishes = {d.id: d for d in (await session.execute(select(Dish).where(Dish.id.in_(dish_ids)))).scalars().all()}
    allergen_map = await load_declared_allergens(session, dish_ids)
    views: list[CartItemView] = []
    warnings: list[str] = []
    subtotal = 0
    item_count = 0
    if restaurant is None or not restaurant.is_open:
        warnings.append("Restaurant is currently closed")
    for it in items:
        dish = dishes.get(it.dish_id)
        if dish is None:
            warnings.append(f"Item {it.dish_id} is no longer available")
            continue
        declared = allergen_map.get(dish.id, [])
        safety = dish_safety(
            diet=user.diet,
            profile_allergens=profile_allergens,
            veg_type=dish.veg_type,
            jain_friendly=bool(dish.jain_friendly),
            declared_allergens=declared,
            info_status=dish.allergen_info_status,
        )
        line_total = it.quantity * it.unit_price
        subtotal += line_total
        item_count += it.quantity
        views.append(
            CartItemView(
                dish_id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                quantity=it.quantity,
                unit_price=it.unit_price,
                line_total=line_total,
                prep_minutes=dish.prep_minutes,
                allergens=declared,
                allergen_info_status=dish.allergen_info_status,
                safe_for_user=bool(safety["safe_for_user"]),
            )
        )
        if not safety["diet_ok"]:
            warnings.append(f"{dish.name} no longer fits your {user.diet} diet")
        elif safety["allergen_conflict"]:
            warnings.append(f"{dish.name} contains a declared allergen from your profile")
        elif safety["allergen_unverifiable"] or safety["allergen_unknown"]:
            warnings.append(f"{dish.name} cannot be confirmed safe for your allergy profile")
    if user.budget is not None and subtotal > user.budget:
        warnings.append(f"Cart total ₹{subtotal} exceeds your budget of ₹{user.budget}")
    brief = restaurant_brief(restaurant) if restaurant is not None else None
    return CartView(
        cart_id=cart.id,
        version=cart.version,
        restaurant=brief,
        items=views,
        item_count=item_count,
        pricing=PricingView(subtotal=subtotal, total=subtotal),
        budget=budget_view(user.budget, subtotal),
        warnings=warnings,
    )


def cart_fingerprint(
    *,
    user_id: str,
    cart_id: str,
    restaurant_id: str | None,
    items: list[tuple[str, int, int]],
    subtotal: int,
) -> str:
    payload = {
        "user_id": user_id,
        "cart_id": cart_id,
        "restaurant_id": restaurant_id,
        "items": sorted([list(x) for x in items], key=lambda x: (x[0], x[1], x[2])),
        "subtotal": subtotal,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


async def add_to_cart(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    inp: AddToCartInput,
    now: datetime | None = None,
) -> AddToCartOutput:
    now = now or utcnow()
    dish = await session.get(Dish, inp.dish_id)
    if dish is None:
        raise AppError("DISH_NOT_FOUND", f"Dish {inp.dish_id} was not found.")
    restaurant = await session.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise AppError("RESTAURANT_NOT_FOUND", f"Restaurant {dish.restaurant_id} was not found.")
    if not restaurant.is_open:
        raise AppError(
            "RESTAURANT_CLOSED",
            f"{restaurant.name} is currently closed and cannot accept orders.",
            {"restaurant_id": restaurant.id},
        )
    allergen_map = await load_declared_allergens(session, [dish.id])
    declared = allergen_map.get(dish.id, [])
    validate_dish_policy(dish=dish, declared=declared, user=user, profile_allergens=profile_allergens)

    cart = await get_active_cart(session, user.id, lock=True)
    existing_items: list[CartItem] = []
    if cart is not None:
        existing_items = await get_cart_items(session, cart.id)
    replacing = False
    if cart is not None and existing_items and cart.restaurant_id != dish.restaurant_id:
        if not inp.replace_cart:
            old_rest = await session.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
            raise AppError(
                "CART_RESTAURANT_CONFLICT",
                f"Your cart has items from {old_rest.name if old_rest else 'another restaurant'}. "
                f"Confirm replacing the cart to order from {restaurant.name}.",
                {"current_restaurant_id": cart.restaurant_id, "requested_restaurant_id": restaurant.id},
            )
        replacing = True

    same_cart_items = [] if replacing or cart is None else [i for i in existing_items if i.cart_id == cart.id]
    line = next((i for i in same_cart_items if i.dish_id == dish.id), None)
    new_line_qty = (line.quantity if line else 0) + inp.quantity
    if new_line_qty > MAX_LINE_QUANTITY:
        raise AppError(
            "QUANTITY_LIMIT_EXCEEDED",
            f"You can order at most {MAX_LINE_QUANTITY} of one dish per line.",
            {"dish_id": dish.id, "current_quantity": line.quantity if line else 0, "limit": MAX_LINE_QUANTITY},
        )
    new_total_items = sum(i.quantity for i in same_cart_items) + inp.quantity
    if new_total_items > MAX_CART_ITEMS:
        raise AppError(
            "QUANTITY_LIMIT_EXCEEDED",
            f"A cart can hold at most {MAX_CART_ITEMS} items.",
            {"limit": MAX_CART_ITEMS},
        )
    current_subtotal = sum(i.quantity * i.unit_price for i in same_cart_items)
    new_subtotal = current_subtotal + inp.quantity * dish.price
    if user.budget is not None and new_subtotal > user.budget:
        raise AppError(
            "BUDGET_EXCEEDED",
            f"Adding {inp.quantity} × {dish.name} would total ₹{new_subtotal}, above your budget of ₹{user.budget}.",
            {"budget": user.budget, "current_subtotal": current_subtotal, "new_subtotal": new_subtotal},
        )

    # All checks passed -> mutate inside the transaction.
    if cart is None:
        cart = Cart(id=str(uuid.uuid4()), user_id=user.id, restaurant_id=dish.restaurant_id, status="active", version=0)
        session.add(cart)
        await session.flush()
    elif replacing:
        await session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        cart.restaurant_id = dish.restaurant_id
        line = None
    else:
        # An existing active cart can be empty (last item removed/cleared) with
        # restaurant_id=None; adding a dish must (re)bind the cart to its restaurant.
        if cart.restaurant_id is None:
            cart.restaurant_id = dish.restaurant_id
    if line is None:
        session.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish.id,
                quantity=inp.quantity,
                unit_price=dish.price,
            )
        )
        line_quantity = inp.quantity
    else:
        line.quantity += inp.quantity
        line_quantity = line.quantity
    cart.version += 1
    cart.updated_at = now
    await session.flush()
    await session.commit()
    view = await build_cart_view(session, user, profile_allergens)
    return AddToCartOutput(
        cart=view,
        added={
            "dish_id": dish.id,
            "name": dish.name,
            "quantity_added": inp.quantity,
            "line_quantity": line_quantity,
        },
    )


async def set_cart_item_quantity(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    dish_id: str,
    quantity: int,
    now: datetime | None = None,
) -> CartView:
    """Set a line quantity (0 removes). Bumps version; revalidates policy/budget."""
    now = now or utcnow()
    cart = await get_active_cart(session, user.id, lock=True)
    if cart is None:
        raise AppError("CART_EMPTY", "Your cart is empty.")
    items = await get_cart_items(session, cart.id)
    line = next((i for i in items if i.dish_id == dish_id), None)
    if line is None:
        raise AppError("DISH_NOT_FOUND", f"Dish {dish_id} is not in your cart.")
    if quantity == 0:
        await session.delete(line)
        cart.version += 1
        cart.updated_at = now
        if len(items) == 1:
            cart.restaurant_id = None
        await session.commit()
        return await build_cart_view(session, user, profile_allergens)
    if quantity < 0 or quantity > MAX_LINE_QUANTITY:
        raise AppError("QUANTITY_LIMIT_EXCEEDED", f"Quantity must be between 1 and {MAX_LINE_QUANTITY}.", {"limit": MAX_LINE_QUANTITY})
    new_total_items = sum(i.quantity for i in items if i.id != line.id) + quantity
    if new_total_items > MAX_CART_ITEMS:
        raise AppError("QUANTITY_LIMIT_EXCEEDED", f"A cart can hold at most {MAX_CART_ITEMS} items.", {"limit": MAX_CART_ITEMS})
    dish = await session.get(Dish, dish_id)
    if dish is None:
        raise AppError("DISH_NOT_FOUND", f"Dish {dish_id} was not found.")
    restaurant = await session.get(Restaurant, dish.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise AppError("RESTAURANT_CLOSED", "This restaurant is currently closed.", {"restaurant_id": dish.restaurant_id})
    declared = (await load_declared_allergens(session, [dish.id])).get(dish.id, [])
    validate_dish_policy(dish=dish, declared=declared, user=user, profile_allergens=profile_allergens)
    new_subtotal = sum((quantity if i.id == line.id else i.quantity) * i.unit_price for i in items)
    if user.budget is not None and new_subtotal > user.budget:
        raise AppError(
            "BUDGET_EXCEEDED",
            f"Cart total would be ₹{new_subtotal}, above your budget of ₹{user.budget}.",
            {"budget": user.budget, "current_subtotal": sum(i.quantity * i.unit_price for i in items), "new_subtotal": new_subtotal},
        )
    line.quantity = quantity
    cart.version += 1
    cart.updated_at = now
    await session.commit()
    return await build_cart_view(session, user, profile_allergens)


async def remove_cart_item(
    session: AsyncSession, user: User, profile_allergens: list[str], dish_id: str, now: datetime | None = None
) -> CartView:
    return await set_cart_item_quantity(session, user, profile_allergens, dish_id, 0, now)


async def replace_cart_item(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    old_dish_id: str,
    new_dish_id: str,
    quantity: int | None = None,
    now: datetime | None = None,
) -> CartView:
    """Swap one cart line for another policy-safe dish from the same restaurant.

    Used by conversational edits ("make it milder", "swap X for Y"). All checks
    (policy, budget, line/cart limits) run before mutation; version bumps once.
    """
    now = now or utcnow()
    cart = await get_active_cart(session, user.id, lock=True)
    if cart is None:
        raise AppError("CART_EMPTY", "Your cart is empty.")
    items = await get_cart_items(session, cart.id)
    old_line = next((i for i in items if i.dish_id == old_dish_id), None)
    if old_line is None:
        raise AppError("DISH_NOT_FOUND", f"Dish {old_dish_id} is not in your cart.")
    if old_dish_id == new_dish_id:
        raise AppError("VALIDATION_ERROR", "The replacement dish must be different from the current dish.")
    new_dish = await session.get(Dish, new_dish_id)
    if new_dish is None:
        raise AppError("DISH_NOT_FOUND", f"Dish {new_dish_id} was not found.")
    if new_dish.restaurant_id != cart.restaurant_id:
        raise AppError(
            "CART_RESTAURANT_CONFLICT",
            "Replacement dishes must come from the same restaurant as your cart.",
            {"current_restaurant_id": cart.restaurant_id, "requested_restaurant_id": new_dish.restaurant_id},
        )
    restaurant = await session.get(Restaurant, new_dish.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise AppError(
            "RESTAURANT_CLOSED",
            f"{restaurant.name if restaurant else 'This restaurant'} is currently closed and cannot accept orders.",
            {"restaurant_id": new_dish.restaurant_id},
        )
    declared = (await load_declared_allergens(session, [new_dish.id])).get(new_dish.id, [])
    validate_dish_policy(dish=new_dish, declared=declared, user=user, profile_allergens=profile_allergens)

    target_qty = old_line.quantity if quantity is None else quantity
    if target_qty < 1 or target_qty > MAX_LINE_QUANTITY:
        raise AppError(
            "QUANTITY_LIMIT_EXCEEDED",
            f"Quantity must be between 1 and {MAX_LINE_QUANTITY}.",
            {"limit": MAX_LINE_QUANTITY},
        )
    existing_new = next((i for i in items if i.dish_id == new_dish_id and i.id != old_line.id), None)
    new_line_qty = target_qty + (existing_new.quantity if existing_new is not None else 0)
    if new_line_qty > MAX_LINE_QUANTITY:
        raise AppError(
            "QUANTITY_LIMIT_EXCEEDED",
            f"You can order at most {MAX_LINE_QUANTITY} of one dish per line.",
            {"dish_id": new_dish.id, "limit": MAX_LINE_QUANTITY},
        )
    resulting: list[tuple[str, int, int]] = []
    for item in items:
        if item.id == old_line.id:
            continue
        if existing_new is not None and item.id == existing_new.id:
            resulting.append((new_dish.id, new_line_qty, new_dish.price))
        else:
            resulting.append((item.dish_id, item.quantity, item.unit_price))
    if existing_new is None:
        resulting.append((new_dish.id, target_qty, new_dish.price))
    if sum(q for _, q, _ in resulting) > MAX_CART_ITEMS:
        raise AppError(
            "QUANTITY_LIMIT_EXCEEDED",
            f"A cart can hold at most {MAX_CART_ITEMS} items.",
            {"limit": MAX_CART_ITEMS},
        )
    new_subtotal = sum(q * price for _, q, price in resulting)
    if user.budget is not None and new_subtotal > user.budget:
        raise AppError(
            "BUDGET_EXCEEDED",
            f"Swapping to {new_dish.name} would total ₹{new_subtotal}, above your budget of ₹{user.budget}.",
            {
                "budget": user.budget,
                "current_subtotal": sum(i.quantity * i.unit_price for i in items),
                "new_subtotal": new_subtotal,
            },
        )

    if existing_new is None:
        old_line.dish_id = new_dish.id
        old_line.quantity = target_qty
        old_line.unit_price = new_dish.price
    else:
        await session.delete(old_line)
        existing_new.quantity = new_line_qty
        existing_new.unit_price = new_dish.price
    cart.version += 1
    cart.updated_at = now
    await session.commit()
    return await build_cart_view(session, user, profile_allergens)


async def clear_cart(
    session: AsyncSession, user: User, profile_allergens: list[str], now: datetime | None = None
) -> CartView:
    now = now or utcnow()
    cart = await get_active_cart(session, user.id, lock=True)
    if cart is None:
        return await build_cart_view(session, user, profile_allergens)
    await session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    cart.version += 1
    cart.updated_at = now
    await session.commit()
    return await build_cart_view(session, user, profile_allergens)
