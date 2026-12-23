"""Cart service + /api/cart tests: single restaurant, safety, budget, limits, isolation."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.errors import AppError
from app.models import Cart, Restaurant
from app.schemas import AddToCartInput
from app.services import auth as auth_service
from app.services import cart as cart_service
from tests.conftest import TestEnv


async def _load_user(env: TestEnv, token: str):
    async with env.db() as session:
        user = await auth_service.validate_token(session, token, env.clock.now)
        assert user is not None
        allergens = await auth_service.get_user_allergens(session, user.id)
        return user, allergens


async def _add(env: TestEnv, token: str, dish_id: str, quantity: int = 1, replace_cart: bool = False):
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        return await cart_service.add_to_cart(
            session,
            user,
            allergens,
            AddToCartInput(dish_id=dish_id, quantity=quantity, replace_cart=replace_cart),
            now=env.clock.now,
        )


async def _add_error(env: TestEnv, token: str, dish_id: str, quantity: int = 1, replace_cart: bool = False) -> AppError:
    with pytest.raises(AppError) as exc:
        await _add(env, token, dish_id, quantity, replace_cart)
    return exc.value


async def _set_qty(env: TestEnv, token: str, dish_id: str, quantity: int):
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        return await cart_service.set_cart_item_quantity(
            session, user, allergens, dish_id, quantity, now=env.clock.now
        )


async def _get_cart(env: TestEnv, token: str) -> dict:
    r = await env.client.get("/api/cart", headers=env.bearer(token))
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Basic cart lifecycle + REST view + user isolation
# ---------------------------------------------------------------------------
async def test_empty_cart_add_increment_and_rest_view(env):
    r = await env.client.get("/api/cart")
    assert r.status_code == 401

    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    cart = await _get_cart(env, token)
    assert cart == {
        "cart_id": None,
        "version": 0,
        "restaurant": None,
        "items": [],
        "item_count": 0,
        "pricing": {"subtotal": 0, "total": 0, "currency": "INR"},
        "budget": {"limit": 5000, "remaining": 5000, "exceeded": False},
        "warnings": [],
    }

    out = await _add(env, token, "D0001", 1)
    assert out.added == {
        "dish_id": "D0001",
        "name": "Mysore Masala Dosa",
        "quantity_added": 1,
        "line_quantity": 1,
    }
    view = out.cart
    assert view.cart_id is not None
    assert view.version == 1
    assert view.restaurant.id == "R001" and view.restaurant.is_open is True
    assert view.item_count == 1
    assert view.pricing.subtotal == 343 and view.pricing.total == 343
    assert view.budget.limit == 5000 and view.budget.remaining == 4657 and view.budget.exceeded is False
    assert view.warnings == []
    item = view.items[0]
    assert item.dish_id == "D0001"
    assert item.name == "Mysore Masala Dosa"
    assert item.veg_type == "veg"
    assert item.quantity == 1
    assert item.unit_price == 343 and item.line_total == 343
    assert item.prep_minutes == 10
    assert item.allergens == []
    assert item.allergen_info_status == "unknown"
    assert item.safe_for_user is True

    out2 = await _add(env, token, "D0001", 2)
    assert out2.added["line_quantity"] == 3 and out2.added["quantity_added"] == 2
    assert out2.cart.version == 2
    assert out2.cart.item_count == 3
    assert len(out2.cart.items) == 1
    assert out2.cart.items[0].quantity == 3
    assert out2.cart.pricing.subtotal == 1029

    out3 = await _add(env, token, "D0003", 1)
    assert out3.cart.version == 3
    assert out3.cart.item_count == 4
    assert [i.dish_id for i in out3.cart.items] == ["D0001", "D0003"]
    assert out3.cart.pricing.subtotal == 1372
    assert out3.cart.items[1].allergens == ["gluten", "tree_nut"]
    assert out3.cart.items[1].allergen_info_status == "declared"
    assert out3.cart.items[1].safe_for_user is True

    rest_cart = await _get_cart(env, token)
    assert rest_cart == out3.cart.model_dump(mode="json")

    # A second user never sees or mutates the first user's cart.
    other = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    assert (await _get_cart(env, other))["item_count"] == 0
    o = await _add(env, other, "D0026", 1)
    assert o.cart.restaurant.id == "R002"
    assert [i.dish_id for i in o.cart.items] == ["D0026"]
    first = await _get_cart(env, token)
    assert [i["dish_id"] for i in first["items"]] == ["D0001", "D0003"]
    assert first["item_count"] == 4


# ---------------------------------------------------------------------------
# Rejections: missing dish, closed restaurant, diet, allergens
# ---------------------------------------------------------------------------
async def test_cart_rejects_missing_dish_closed_restaurant_and_diet(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    err = await _add_error(env, token, "D9999")
    assert err.code == "DISH_NOT_FOUND"
    err = await _add_error(env, token, "D0301")  # belongs to closed R013
    assert err.code == "RESTAURANT_CLOSED"
    assert err.details["restaurant_id"] == "R013"
    assert (await _get_cart(env, token))["item_count"] == 0

    token_veg = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=50000)
    err = await _add_error(env, token_veg, "D0002")  # Chettinad Chicken (nonveg)
    assert err.code == "DIET_VIOLATION"
    assert (await _add(env, token_veg, "D0001", 1)).cart.item_count == 1

    token_jain = await env.eval_token(diet="jain", allergens=[], city="Bengaluru", budget=50000)
    assert (await _add_error(env, token_jain, "D0001")).code == "DIET_VIOLATION"  # veg, not jain
    assert (await _add_error(env, token_jain, "D0002")).code == "DIET_VIOLATION"
    assert (await _add(env, token_jain, "D0003", 1)).cart.item_count == 1  # veg + jain

    token_egg = await env.eval_token(diet="eggetarian", allergens=[], city="Delhi", budget=50000)
    assert (await _add(env, token_egg, "D0056", 1)).cart.items[0].dish_id == "D0056"
    assert (await _add_error(env, token_egg, "D0002")).code == "DIET_VIOLATION"

    token_nonveg = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    assert (await _add(env, token_nonveg, "D0002", 1)).cart.items[0].veg_type == "nonveg"


async def test_cart_three_allergen_states_and_precedence(env):
    # Declared conflict blocks.
    t1 = await env.eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=50000)
    err = await _add_error(env, t1, "D0010")  # declared peanut
    assert err.code == "ALLERGEN_CONFLICT"
    assert err.details["allergens"] == ["peanut"]
    # Empty allergen list = unknown, never allergen-free.
    err = await _add_error(env, t1, "D0001")  # no declared data
    assert err.code == "ALLERGEN_UNKNOWN"
    assert (await _get_cart(env, t1))["item_count"] == 0
    # Declared and free of the profile allergen is allowed.
    out = await _add(env, t1, "D0003", 1)
    assert out.cart.items[0].dish_id == "D0003" and out.cart.items[0].safe_for_user is True

    # Unrecognized/custom allergen -> unverifiable (allergen-free impossible to verify).
    t2 = await env.eval_token(diet="nonveg", allergens=["kiwi"], city="Bengaluru", budget=50000)
    err = await _add_error(env, t2, "D0003")
    assert err.code == "ALLERGEN_UNVERIFIABLE"
    assert err.details["custom_allergens"] == ["kiwi"]
    # Declared peanut isn't a conflict for a kiwi-only profile, so unverifiable still blocks it.
    err = await _add_error(env, t2, "D0010")
    assert err.code == "ALLERGEN_UNVERIFIABLE"

    # Conflict takes precedence over unverifiable when profile has both peanut and kiwi.
    t3 = await env.eval_token(diet="nonveg", allergens=["peanut", "kiwi"], city="Bengaluru", budget=50000)
    err = await _add_error(env, t3, "D0001")  # unknown data + custom allergen
    assert err.code == "ALLERGEN_UNVERIFIABLE"
    err = await _add_error(env, t3, "D0010")  # declared peanut + custom allergen
    assert err.code == "ALLERGEN_CONFLICT"
    assert err.details["allergens"] == ["peanut"]
    # Diet violation is checked before allergens.
    t4 = await env.eval_token(diet="veg", allergens=["peanut", "kiwi"], city="Bengaluru", budget=50000)
    assert (await _add_error(env, t4, "D0002")).code == "DIET_VIOLATION"


# ---------------------------------------------------------------------------
# Budget hard cap, quantity limits, failed mutations leave cart unchanged
# ---------------------------------------------------------------------------
async def test_budget_hard_cap_on_add(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=300)
    err = await _add_error(env, token, "D0001", 1)
    assert err.code == "BUDGET_EXCEEDED"
    assert err.details == {"budget": 300, "current_subtotal": 0, "new_subtotal": 343}
    cart = await _get_cart(env, token)
    assert cart["cart_id"] is None and cart["item_count"] == 0 and cart["version"] == 0

    token2 = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    await _add(env, token2, "D0001", 2)  # 686 <= 1000
    err = await _add_error(env, token2, "D0003", 1)  # 1029 > 1000
    assert err.code == "BUDGET_EXCEEDED"
    assert err.details == {"budget": 1000, "current_subtotal": 686, "new_subtotal": 1029}
    cart = await _get_cart(env, token2)
    # Failed add did not mutate items or bump the version.
    assert cart["version"] == 1
    assert [(i["dish_id"], i["quantity"]) for i in cart["items"]] == [("D0001", 2)]
    assert cart["pricing"]["total"] == 686

    # Exact budget equality is allowed (hard cap is `total <= budget`).
    token3 = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=343)
    out = await _add(env, token3, "D0001", 1)
    assert out.cart.pricing.total == 343 and out.cart.budget.exceeded is False


async def test_quantity_limits_and_set_quantity(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
    out = await _add(env, token, "D0001", 20)
    assert out.cart.item_count == 20 and out.cart.version == 1
    err = await _add_error(env, token, "D0001", 1)
    assert err.code == "QUANTITY_LIMIT_EXCEEDED"
    assert err.details == {"dish_id": "D0001", "current_quantity": 20, "limit": 20}
    cart = await _get_cart(env, token)
    assert cart["version"] == 1 and cart["items"][0]["quantity"] == 20

    # Fill the cart up to 50 items total (20 + 20 + 10).
    await _add(env, token, "D0003", 20)
    out = await _add(env, token, "D0004", 10)
    assert out.cart.item_count == 50 and out.cart.version == 3
    err = await _add_error(env, token, "D0005", 1)
    assert err.code == "QUANTITY_LIMIT_EXCEEDED"
    assert err.details["limit"] == 50
    cart = await _get_cart(env, token)
    assert cart["item_count"] == 50 and cart["version"] == 3

    # set_cart_item_quantity: over line limit rejected; zero removes; total limit enforced.
    with pytest.raises(AppError) as exc:
        await _set_qty(env, token, "D0004", 21)
    assert exc.value.code == "QUANTITY_LIMIT_EXCEEDED"
    # Reducing D0004 to 5 then raising D0001 (already 20 -> cannot raise further), but set D0003 20->20 ok
    view = await _set_qty(env, token, "D0004", 5)
    assert view.item_count == 45 and view.version == 4
    with pytest.raises(AppError) as exc:
        await _set_qty(env, token, "D0004", 16)  # total would be 56
    assert exc.value.code == "QUANTITY_LIMIT_EXCEEDED"
    view = await _set_qty(env, token, "D0004", 0)
    assert view.item_count == 40 and view.version == 5
    assert [i.dish_id for i in view.items] == ["D0001", "D0003"]

    # set_cart_item_quantity respects budget; rejected update leaves quantity unchanged.
    cheap = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    await _add(env, cheap, "D0001", 1)
    with pytest.raises(AppError) as exc:
        await _set_qty(env, cheap, "D0001", 3)  # 1029 > 1000
    assert exc.value.code == "BUDGET_EXCEEDED"
    cart = await _get_cart(env, cheap)
    assert cart["version"] == 1 and cart["items"][0]["quantity"] == 1
    view = await _set_qty(env, cheap, "D0001", 2)
    assert view.version == 2 and view.pricing.total == 686
    with pytest.raises(AppError) as exc:
        await _set_qty(env, cheap, "D9999", 1)
    assert exc.value.code == "DISH_NOT_FOUND"
    # Removing a dish not present in cart.
    with pytest.raises(AppError) as exc:
        await _set_qty(env, cheap, "D0003", 0)
    assert exc.value.code == "DISH_NOT_FOUND"


# ---------------------------------------------------------------------------
# Single-restaurant rule, replace_cart, remove-last / clear rebind
# ---------------------------------------------------------------------------
async def test_single_restaurant_conflict_and_explicit_replace(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
    await _add(env, token, "D0001", 1)  # R001
    err = await _add_error(env, token, "D0026", 1)  # R002
    assert err.code == "CART_RESTAURANT_CONFLICT"
    assert err.details == {"current_restaurant_id": "R001", "requested_restaurant_id": "R002"}
    cart = await _get_cart(env, token)
    assert cart["version"] == 1
    assert cart["restaurant"]["id"] == "R001"
    assert [i["dish_id"] for i in cart["items"]] == ["D0001"]

    # replace_cart=True (only after explicit consent) swaps the cart contents.
    out = await _add(env, token, "D0026", 2, replace_cart=True)
    assert out.cart.version == 2
    assert out.cart.restaurant.id == "R002"
    assert [(i.dish_id, i.quantity) for i in out.cart.items] == [("D0026", 2)]
    assert out.cart.pricing.subtotal == 544
    assert out.cart.cart_id is not None

    # Same restaurant adds never require replace_cart.
    out2 = await _add(env, token, "D0027", 1)
    assert out2.cart.version == 3
    assert [i.dish_id for i in out2.cart.items] == ["D0026", "D0027"]


async def test_remove_last_item_and_clear_cart_rebind_restaurant(env):
    # Remove last item through set_cart_item_quantity(0), then add a different restaurant.
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
    await _add(env, token, "D0001", 1)
    view = await _set_qty(env, token, "D0001", 0)
    assert view.items == [] and view.item_count == 0
    # Underlying active cart still exists with restaurant_id cleared.
    user, _ = await _load_user(env, token)
    async with env.db() as session:
        row = await cart_service.get_active_cart(session, user.id)
        assert row is not None and row.restaurant_id is None and row.status == "active"
        assert await cart_service.get_cart_items(session, row.id) == []

    out = await _add(env, token, "D0026", 1)  # different restaurant, no conflict
    assert out.cart.restaurant.id == "R002"
    assert [i.dish_id for i in out.cart.items] == ["D0026"]
    assert out.cart.pricing.subtotal == 272

    # clear_cart then add a third restaurant.
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        cleared = await cart_service.clear_cart(session, user, allergens, now=env.clock.now)
    assert cleared.items == [] and cleared.item_count == 0
    out2 = await _add(env, token, "D0003", 1)
    assert out2.cart.restaurant.id == "R001"
    assert [i.dish_id for i in out2.cart.items] == ["D0003"]

    # Only one active cart row exists per user.
    async with env.db() as session:
        rows = (await session.execute(select(Cart).where(Cart.user_id == user.id, Cart.status == "active"))).scalars().all()
        assert len(rows) == 1


async def test_set_quantity_rejects_closed_restaurant(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
    await _add(env, token, "D0001", 1)
    async with env.db() as session:
        r = await session.get(Restaurant, "R001")
        r.is_open = False
        await session.commit()
    with pytest.raises(AppError) as exc:
        await _set_qty(env, token, "D0001", 2)
    assert exc.value.code == "RESTAURANT_CLOSED"
    # Cart view warns that the restaurant is closed but keeps items visible.
    cart = await _get_cart(env, token)
    assert cart["item_count"] == 1
    assert any("Restaurant is currently closed" in w for w in cart["warnings"])
