"""Order preview, confirmation tokens, placement, lifecycle, tracking, cancellation."""
from __future__ import annotations

import asyncio
import hashlib
import math
import re
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.db import as_utc
from app.errors import AppError
from app.models import Cart, Dish, Order, OrderConfirmation, OrderItem, OrderStatusEvent, Restaurant
from app.schemas import AddToCartInput, PlaceOrderInput, PreviewOrderOutput
from app.services import auth as auth_service
from app.services import cart as cart_service
from app.services import orders as orders_service
from tests.conftest import TestEnv, make_env

ORDER_NUMBER_RE = re.compile(r"^CG-[A-Z0-9]{6}$")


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


async def _clear(env: TestEnv, token: str):
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        return await cart_service.clear_cart(session, user, allergens, now=env.clock.now)


async def _preview(env: TestEnv, token: str) -> PreviewOrderOutput:
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        return await orders_service.preview_order(session, user, allergens, env.settings, now=env.clock.now)


async def _preview_error(env: TestEnv, token: str) -> AppError:
    with pytest.raises(AppError) as exc:
        await _preview(env, token)
    return exc.value


async def _place(env: TestEnv, token: str, confirmation_token: str, high_value_confirmed: bool = False):
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        return await orders_service.place_order(
            session,
            user,
            allergens,
            PlaceOrderInput(confirmation_token=confirmation_token, high_value_confirmed=high_value_confirmed),
            env.settings,
            now=env.clock.now,
        )


async def _place_error(
    env: TestEnv, token: str, confirmation_token: str, high_value_confirmed: bool = False
) -> AppError:
    with pytest.raises(AppError) as exc:
        await _place(env, token, confirmation_token, high_value_confirmed)
    return exc.value


async def _track(env: TestEnv, token: str, order_id: str):
    user, _ = await _load_user(env, token)
    async with env.db() as session:
        return await orders_service.track_order(session, user, order_id, env.settings, now=env.clock.now)


async def _make_order(env: TestEnv, token: str, dish_id: str = "D0001", quantity: int = 1) -> tuple[str, PreviewOrderOutput]:
    await _add(env, token, dish_id, quantity)
    preview = await _preview(env, token)
    placed = await _place(env, token, preview.confirmation_token, preview.requires_high_value_confirmation)
    return placed.order_id, preview


# ---------------------------------------------------------------------------
# Preview + confirmation persistence + supersede
# ---------------------------------------------------------------------------
async def test_preview_empty_cart_shape_and_confirmation_storage(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    err = await _preview_error(env, token)
    assert err.code == "CART_EMPTY"

    await _add(env, token, "D0001", 1)
    now = env.clock.now
    preview = await _preview(env, token)
    assert preview.confirmation_token.startswith("cfm_")
    assert len(preview.confirmation_token) > 40
    assert preview.expires_in_seconds == 600
    assert as_utc(preview.expires_at) == now + timedelta(seconds=600)
    assert preview.requires_high_value_confirmation is False
    assert preview.high_value_threshold == 2000
    assert preview.restaurant.id == "R001"
    assert [(i.dish_id, i.quantity, i.unit_price, i.line_total) for i in preview.items] == [("D0001", 1, 343, 343)]
    assert preview.pricing.subtotal == 343 and preview.pricing.total == 343
    assert preview.budget.limit == 50000 and preview.budget.remaining == 49657 and preview.budget.exceeded is False
    assert preview.eta.user_location == "city_centroid"
    assert preview.eta.prep_minutes == 10
    assert preview.eta.total_minutes == preview.eta.prep_minutes + preview.eta.travel_minutes
    assert preview.eta.distance_km > 0
    assert preview.eta.speed_kmph == 25.0

    async with env.db() as session:
        rows = (await session.execute(select(OrderConfirmation))).scalars().all()
        assert len(rows) == 1
        conf = rows[0]
        assert conf.token_hash == hashlib.sha256(preview.confirmation_token.encode()).hexdigest()
        assert preview.confirmation_token not in conf.token_hash
        assert len(conf.token_hash) == 64
        assert conf.status == "active"
        assert conf.user_id == (await _load_user(env, token))[0].id
        assert conf.cart_version == 1
        assert len(conf.cart_fingerprint) == 64
        assert conf.restaurant_id == "R001"
        assert conf.subtotal == 343 and conf.total == 343
        assert conf.requires_high_value_confirmation is False
        assert as_utc(conf.created_at) == now
        assert as_utc(conf.expires_at) == as_utc(preview.expires_at)
        assert conf.used_at is None

    # A second preview supersedes the first active token.
    preview2 = await _preview(env, token)
    assert preview2.confirmation_token != preview.confirmation_token
    async with env.db() as session:
        rows = (await session.execute(select(OrderConfirmation).order_by(OrderConfirmation.created_at))).scalars().all()
        assert sorted(r.status for r in rows) == ["active", "superseded"]
    err = await _place_error(env, token, preview.confirmation_token)
    assert err.code == "CONFIRMATION_INVALID"
    placed = await _place(env, token, preview2.confirmation_token)
    assert ORDER_NUMBER_RE.match(placed.order_id)


# ---------------------------------------------------------------------------
# Happy path placement, snapshots, events, REST views, isolation
# ---------------------------------------------------------------------------
async def test_place_order_snapshots_events_rest_views_and_isolation(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    await _add(env, token, "D0001", 2)  # 686
    await _add(env, token, "D0003", 1)  # 343 (declared gluten, tree_nut)
    now = env.clock.now
    preview = await _preview(env, token)
    assert preview.pricing.total == 1029
    assert preview.requires_high_value_confirmation is False
    order = await _place(env, token, preview.confirmation_token)

    assert ORDER_NUMBER_RE.match(order.order_id)
    assert order.status == "PLACED"
    assert order.restaurant.id == "R001" and order.restaurant.is_open is True
    assert [(i.dish_id, i.quantity, i.unit_price, i.line_total) for i in order.items] == [
        ("D0001", 2, 343, 686),
        ("D0003", 1, 343, 343),
    ]
    d0003 = order.items[1]
    assert d0003.name == "Rava Upma"
    assert d0003.jain_friendly is True
    assert d0003.allergens == ["gluten", "tree_nut"]
    assert d0003.allergen_info_status == "declared"
    assert d0003.prep_minutes == 10
    assert order.pricing.subtotal == 1029 and order.pricing.total == 1029
    assert order.eta == preview.eta
    assert as_utc(order.placed_at) == now
    assert as_utc(order.estimated_delivery_at) == now + timedelta(minutes=order.eta.total_minutes)
    assert order.can_cancel is True

    user, _ = await _load_user(env, token)
    async with env.db() as session:
        order_row = (await session.execute(select(Order))).scalar_one()
        assert order_row.order_number == order.order_id
        assert order_row.user_id == user.id
        assert order_row.status == "PLACED"
        assert order_row.subtotal == 1029 and order_row.total == 1029
        assert order_row.eta_minutes == order.eta.total_minutes
        assert order_row.eta_snapshot["user_location"] == "city_centroid"
        assert as_utc(order_row.placed_at) == now
        items = (await session.execute(select(OrderItem).order_by(OrderItem.id))).scalars().all()
        assert len(items) == 2 and items[1].allergens == ["gluten", "tree_nut"]
        events = (await session.execute(select(OrderStatusEvent))).scalars().all()
        assert len(events) == 1
        assert events[0].from_status is None and events[0].to_status == "PLACED"
        assert as_utc(events[0].occurred_at) == now
        conf = (await session.execute(select(OrderConfirmation))).scalar_one()
        assert conf.status == "used" and as_utc(conf.used_at) == now
        cart = (await session.execute(select(Cart))).scalar_one()
        assert cart.status == "converted" and cart.restaurant_id is None

    # Active cart is empty after conversion; same token is single-use.
    cart_view = (await env.client.get("/api/cart", headers=env.bearer(token))).json()
    assert cart_view["cart_id"] is None and cart_view["item_count"] == 0
    err = await _place_error(env, token, preview.confirmation_token)
    assert err.code == "CONFIRMATION_INVALID"

    headers = env.bearer(token)
    r = await env.client.get("/api/orders", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert len(body["orders"]) == 1
    assert body["orders"][0]["order_id"] == order.order_id
    assert body["orders"][0]["pricing"]["total"] == 1029

    r = await env.client.get(f"/api/orders/{order.order_id}", headers=headers)
    assert r.status_code == 200, r.text
    tracked = r.json()
    assert tracked["order_id"] == order.order_id
    assert tracked["status"] == "PLACED"
    assert tracked["can_cancel"] is True
    assert tracked["remaining_eta_minutes"] == order.eta.total_minutes
    assert [h["status"] for h in tracked["history"]] == ["PLACED"]
    assert as_utc(_parse_dt(tracked["history"][0]["at"])) == now
    assert tracked["cancelled_at"] is None and tracked["cancellation_reason"] is None
    # Case-insensitive order id normalization.
    r = await env.client.get(f"/api/orders/{order.order_id.lower()}", headers=headers)
    assert r.status_code == 200

    for bad in ("CG-BAD", "CG-ZZZZZZ", "not-an-order"):
        r = await env.client.get(f"/api/orders/{bad}", headers=headers)
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "ORDER_NOT_FOUND"

    # Snapshot is immune to later menu price mutations.
    async with env.db() as session:
        dish = await session.get(Dish, "D0001")
        dish.price = 999
        await session.commit()
    tracked = await _track(env, token, order.order_id)
    d0001 = next(i for i in tracked.items if i.dish_id == "D0001")
    assert d0001.unit_price == 343 and d0001.line_total == 686
    assert tracked.pricing.total == 1029

    # Another user cannot see/track/cancel this order.
    other = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    r = await env.client.get("/api/orders", headers=env.bearer(other))
    assert r.json() == {"orders": []}
    r = await env.client.get(f"/api/orders/{order.order_id}", headers=env.bearer(other))
    assert r.status_code == 404 and r.json()["error"]["code"] == "ORDER_NOT_FOUND"
    r = await env.client.post(
        f"/api/orders/{order.order_id}/cancel", json={"reason": "hijack"}, headers=env.bearer(other)
    )
    assert r.status_code == 404 and r.json()["error"]["code"] == "ORDER_NOT_FOUND"
    with pytest.raises(AppError) as exc:
        await _track(env, other, order.order_id)
    assert exc.value.code == "ORDER_NOT_FOUND"
    assert (await _track(env, token, order.order_id)).status == "PLACED"

    # Owner cancels via REST with reason.
    r = await env.client.post(
        f"/api/orders/{order.order_id}/cancel", json={"reason": "Changed my mind"}, headers=headers
    )
    assert r.status_code == 200, r.text
    cancelled = r.json()
    assert cancelled["order_id"] == order.order_id and cancelled["status"] == "CANCELLED"
    assert cancelled["reason"] == "Changed my mind"
    assert as_utc(_parse_dt(cancelled["cancelled_at"])) == now
    tracked = (await env.client.get(f"/api/orders/{order.order_id}", headers=headers)).json()
    assert tracked["status"] == "CANCELLED"
    assert tracked["can_cancel"] is False
    assert tracked["cancellation_reason"] == "Changed my mind"
    assert [h["status"] for h in tracked["history"]] == ["PLACED", "CANCELLED"]

    # Cancelling again is rejected; cancelling with no request body works for a new order.
    r = await env.client.post(f"/api/orders/{order.order_id}/cancel", headers=headers)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "ORDER_NOT_CANCELLABLE"

    second = await _placeholder_second_order(env, token)
    r = await env.client.post(f"/api/orders/{second.order_id}/cancel", headers=headers)
    assert r.status_code == 200
    assert r.json()["status"] == "CANCELLED" and r.json()["reason"] is None


def _parse_dt(value: str):
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def _placeholder_second_order(env: TestEnv, token: str):
    await _add(env, token, "D0001", 1)
    preview = await _preview(env, token)
    return await _place(env, token, preview.confirmation_token)


# ---------------------------------------------------------------------------
# Wrong user / missing / expired / used all share one generic error
# ---------------------------------------------------------------------------
async def test_confirmation_errors_are_generic_and_wrong_user_does_not_consume(env):
    token_a = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    token_b = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    await _add(env, token_a, "D0001", 1)
    preview_a = await _preview(env, token_a)

    # Wrong user attempts to use A's token -> generic CONFIRMATION_INVALID, token still active.
    err_wrong = await _place_error(env, token_b, preview_a.confirmation_token)
    assert err_wrong.code == "CONFIRMATION_INVALID"
    fake = await _place_error(env, token_b, "x" * 30)
    assert fake.code == "CONFIRMATION_INVALID"
    assert err_wrong.message == fake.message

    # A can still place with the token after B's failed attempt.
    placed = await _place(env, token_a, preview_a.confirmation_token)
    assert placed.status == "PLACED"

    # Reusing the consumed token yields the identical generic error.
    err_used = await _place_error(env, token_a, preview_a.confirmation_token)
    assert err_used.code == "CONFIRMATION_INVALID"
    assert err_used.message == fake.message

    # Expiry boundary: 1s before TTL works; exactly at TTL fails with the same generic error.
    token_c = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    await _add(env, token_c, "D0001", 1)
    preview_c = await _preview(env, token_c)
    env.clock.advance(seconds=599)
    placed_c = await _place(env, token_c, preview_c.confirmation_token)
    assert placed_c.status == "PLACED"

    token_d = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    await _add(env, token_d, "D0001", 1)
    preview_d = await _preview(env, token_d)
    env.clock.advance(seconds=600)
    err_expired = await _place_error(env, token_d, preview_d.confirmation_token)
    assert err_expired.code == "CONFIRMATION_INVALID"
    assert err_expired.message == fake.message

    async with env.db() as session:
        orders = (await session.execute(select(Order))).scalars().all()
        assert len(orders) == 2  # A's and C's only
        by_hash = {
            c.token_hash: c
            for c in (await session.execute(select(OrderConfirmation))).scalars().all()
        }
        conf_d = by_hash[hashlib.sha256(preview_d.confirmation_token.encode()).hexdigest()]
        assert conf_d.status == "active" and conf_d.used_at is None


# ---------------------------------------------------------------------------
# Concurrency: token single-use even with simultaneous place attempts
# ---------------------------------------------------------------------------
async def test_concurrent_double_place_only_one_order_created(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    await _add(env, token, "D0001", 1)
    preview = await _preview(env, token)

    async def attempt():
        async with env.db() as session:
            user = await auth_service.validate_token(session, token, env.clock.now)
            try:
                view = await orders_service.place_order(
                    session,
                    user,
                    [],
                    PlaceOrderInput(confirmation_token=preview.confirmation_token),
                    env.settings,
                    now=env.clock.now,
                )
                return ("ok", view.order_id)
            except AppError as exc:
                return ("err", exc.code)

    results = await asyncio.gather(attempt(), attempt())
    oks = [r for r in results if r[0] == "ok"]
    errs = [r for r in results if r[0] == "err"]
    assert len(oks) == 1 and len(errs) == 1
    assert errs[0][1] == "CONFIRMATION_INVALID"
    assert ORDER_NUMBER_RE.match(oks[0][1])

    async with env.db() as session:
        assert (await session.execute(select(func.count()).select_from(Order))).scalar_one() == 1
        conf = (await session.execute(select(OrderConfirmation))).scalar_one()
        assert conf.status == "used"


# ---------------------------------------------------------------------------
# Stale confirmations after cart mutations
# ---------------------------------------------------------------------------
async def test_confirmation_stale_after_cart_changes_and_clear(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    await _add(env, token, "D0001", 1)
    preview1 = await _preview(env, token)

    # Adding another dish bumps cart version -> stale.
    await _add(env, token, "D0003", 1)
    err = await _place_error(env, token, preview1.confirmation_token)
    assert err.code == "CONFIRMATION_STALE"
    async with env.db() as session:
        conf = (await session.execute(select(OrderConfirmation))).scalar_one()
        assert conf.status == "active" and conf.used_at is None
        assert (await session.execute(select(func.count()).select_from(Order))).scalar_one() == 0

    # A fresh preview works, and supersedes the old token (now CONFIRMATION_INVALID).
    preview2 = await _preview(env, token)
    err = await _place_error(env, token, preview1.confirmation_token)
    assert err.code == "CONFIRMATION_INVALID"

    # Clearing the cart after preview2 also makes it stale (not CART_EMPTY).
    await _clear(env, token)
    err = await _place_error(env, token, preview2.confirmation_token)
    assert err.code == "CONFIRMATION_STALE"

    # Replacing the cart with another restaurant after a preview is stale too.
    await _add(env, token, "D0001", 1)
    preview3 = await _preview(env, token)
    await _add(env, token, "D0026", 1, replace_cart=True)
    err = await _place_error(env, token, preview3.confirmation_token)
    assert err.code == "CONFIRMATION_STALE"

    # Previewing again and placing succeeds.
    preview4 = await _preview(env, token)
    placed = await _place(env, token, preview4.confirmation_token)
    assert placed.restaurant.id == "R002"
    assert placed.pricing.total == 272


# ---------------------------------------------------------------------------
# High-value gate (> ₹2000 strictly)
# ---------------------------------------------------------------------------
async def test_high_value_confirmation_gate_and_equality_boundary(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
    await _add(env, token, "D0003", 6)  # 343 * 6 = 2058 > 2000
    preview = await _preview(env, token)
    assert preview.pricing.total == 2058
    assert preview.requires_high_value_confirmation is True
    assert preview.high_value_threshold == 2000

    err = await _place_error(env, token, preview.confirmation_token, high_value_confirmed=False)
    assert err.code == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    assert err.details == {"total": 2058, "threshold": 2000}
    # Token was not consumed by the missing confirmation.
    async with env.db() as session:
        conf = (await session.execute(select(OrderConfirmation))).scalar_one()
        assert conf.status == "active" and conf.used_at is None
        assert (await session.execute(select(func.count()).select_from(Order))).scalar_one() == 0

    placed = await _place(env, token, preview.confirmation_token, high_value_confirmed=True)
    assert placed.pricing.total == 2058 and placed.status == "PLACED"

    # Custom threshold: strictly greater-than, equality does not require the extra flag.
    async with make_env(env.db_url, high_value_threshold=686) as custom:
        t_eq = await custom.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        await _add(custom, t_eq, "D0001", 2)  # exactly 686
        p_eq = await _preview(custom, t_eq)
        assert p_eq.pricing.total == 686
        assert p_eq.requires_high_value_confirmation is False
        assert p_eq.high_value_threshold == 686
        placed_eq = await _place(custom, t_eq, p_eq.confirmation_token)
        assert placed_eq.pricing.total == 686

        t_hi = await custom.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        await _add(custom, t_hi, "D0001", 3)  # 1029 > 686
        p_hi = await _preview(custom, t_hi)
        assert p_hi.requires_high_value_confirmation is True
        err = await _place_error(custom, t_hi, p_hi.confirmation_token)
        assert err.code == "HIGH_VALUE_CONFIRMATION_REQUIRED"
        assert err.details == {"total": 1029, "threshold": 686}
        placed_hi = await _place(custom, t_hi, p_hi.confirmation_token, high_value_confirmed=True)
        assert placed_hi.pricing.total == 1029


# ---------------------------------------------------------------------------
# Lifecycle milestones + cancellation windows
# ---------------------------------------------------------------------------
async def test_lifecycle_milestones_and_track_history(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    placed_at = env.clock.now
    order_id, preview = await _make_order(env, token, "D0001", 1)
    eta_total = preview.eta.total_minutes
    assert eta_total > 5  # travel from city centroid adds real minutes

    tracked = await _track(env, token, order_id)
    assert tracked.status == "PLACED"
    assert tracked.remaining_eta_minutes == eta_total
    assert tracked.can_cancel is True
    assert [(h.status, as_utc(h.at)) for h in tracked.history] == [("PLACED", placed_at)]

    # 29s: still PLACED; 30s: ACCEPTED.
    env.clock.advance(seconds=29)
    tracked = await _track(env, token, order_id)
    assert tracked.status == "PLACED" and len(tracked.history) == 1
    env.clock.advance(seconds=1)
    tracked = await _track(env, token, order_id)
    assert tracked.status == "ACCEPTED" and tracked.can_cancel is True
    assert [(h.status, as_utc(h.at)) for h in tracked.history] == [
        ("PLACED", placed_at),
        ("ACCEPTED", placed_at + timedelta(seconds=30)),
    ]

    # 89s: still ACCEPTED; 90s: PREPARING.
    env.clock.advance(seconds=59)
    assert (await _track(env, token, order_id)).status == "ACCEPTED"
    env.clock.advance(seconds=1)
    tracked = await _track(env, token, order_id)
    assert tracked.status == "PREPARING"
    assert [h.status for h in tracked.history] == ["PLACED", "ACCEPTED", "PREPARING"]
    assert as_utc(tracked.history[2].at) == placed_at + timedelta(seconds=90)

    # 179s: still PREPARING; 180s: OUT_FOR_DELIVERY (no longer cancellable).
    env.clock.advance(seconds=89)
    assert (await _track(env, token, order_id)).status == "PREPARING"
    env.clock.advance(seconds=1)
    now = env.clock.now
    tracked = await _track(env, token, order_id)
    assert tracked.status == "OUT_FOR_DELIVERY"
    assert tracked.can_cancel is False
    est = placed_at + timedelta(minutes=eta_total)
    assert tracked.remaining_eta_minutes == max(0, math.ceil((est - now).total_seconds() / 60))
    assert as_utc(tracked.history[3].at) == placed_at + timedelta(seconds=180)

    with pytest.raises(AppError) as exc:
        await _cancel(env, token, order_id, "too late")
    assert exc.value.code == "ORDER_NOT_CANCELLABLE"
    assert exc.value.details == {"status": "OUT_FOR_DELIVERY"}
    # Failed cancellation still persists the lifecycle transition.
    assert (await _track(env, token, order_id)).status == "OUT_FOR_DELIVERY"

    # 299s: still OUT_FOR_DELIVERY; 300s: DELIVERED (terminal).
    env.clock.advance(seconds=119)
    assert (await _track(env, token, order_id)).status == "OUT_FOR_DELIVERY"
    env.clock.advance(seconds=1)
    tracked = await _track(env, token, order_id)
    assert tracked.status == "DELIVERED"
    assert tracked.remaining_eta_minutes == 0 and tracked.can_cancel is False
    assert [(h.status, as_utc(h.at)) for h in tracked.history] == [
        ("PLACED", placed_at),
        ("ACCEPTED", placed_at + timedelta(seconds=30)),
        ("PREPARING", placed_at + timedelta(seconds=90)),
        ("OUT_FOR_DELIVERY", placed_at + timedelta(seconds=180)),
        ("DELIVERED", placed_at + timedelta(seconds=300)),
    ]

    with pytest.raises(AppError) as exc:
        await _cancel(env, token, order_id, "too late")
    assert exc.value.code == "ORDER_NOT_CANCELLABLE"
    assert exc.value.details == {"status": "DELIVERED"}

    # Further time never changes a terminal order; event from/to chain is persisted.
    env.clock.advance(seconds=1000)
    tracked = await _track(env, token, order_id)
    assert tracked.status == "DELIVERED" and len(tracked.history) == 5
    async with env.db() as session:
        events = (await session.execute(select(OrderStatusEvent).order_by(OrderStatusEvent.id))).scalars().all()
        assert [(e.from_status, e.to_status) for e in events] == [
            (None, "PLACED"),
            ("PLACED", "ACCEPTED"),
            ("ACCEPTED", "PREPARING"),
            ("PREPARING", "OUT_FOR_DELIVERY"),
            ("OUT_FOR_DELIVERY", "DELIVERED"),
        ]


async def _cancel(env: TestEnv, token: str, order_id: str, reason: str | None = None):
    user, _ = await _load_user(env, token)
    async with env.db() as session:
        return await orders_service.cancel_order(session, user, order_id, reason, env.settings, now=env.clock.now)


async def test_cancel_allowed_in_placed_accepted_preparing_only(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)

    # PLACED -> cancel succeeds and stays terminal forever.
    order1, _ = await _make_order(env, token, "D0001", 1)
    r = await env.client.post(
        f"/api/orders/{order1}/cancel", json={"reason": "Changed plan"}, headers=env.bearer(token)
    )
    assert r.status_code == 200
    cancelled_at = env.clock.now
    tracked = await _track(env, token, order1)
    assert tracked.status == "CANCELLED"
    assert tracked.can_cancel is False
    assert as_utc(tracked.cancelled_at) == cancelled_at
    assert tracked.cancellation_reason == "Changed plan"
    assert [(h.status, as_utc(h.at)) for h in tracked.history] == [
        ("PLACED", cancelled_at),
        ("CANCELLED", cancelled_at),
    ]
    env.clock.advance(seconds=600)
    tracked = await _track(env, token, order1)
    assert tracked.status == "CANCELLED" and len(tracked.history) == 2
    with pytest.raises(AppError) as exc:
        await _cancel(env, token, order1)
    assert exc.value.code == "ORDER_NOT_CANCELLABLE"

    # ACCEPTED -> cancel succeeds (via service, no reason).
    order2, _ = await _make_order(env, token, "D0001", 1)
    env.clock.advance(seconds=45)
    assert (await _track(env, token, order2)).status == "ACCEPTED"
    out = await _cancel(env, token, order2)
    assert out.status == "CANCELLED" and out.reason is None
    tracked = await _track(env, token, order2)
    assert [h.status for h in tracked.history] == ["PLACED", "ACCEPTED", "CANCELLED"]
    assert tracked.cancellation_reason is None

    # PREPARING -> cancel succeeds via REST with no body; reason is None.
    order3, _ = await _make_order(env, token, "D0001", 1)
    env.clock.advance(seconds=100)
    assert (await _track(env, token, order3)).status == "PREPARING"
    r = await env.client.post(f"/api/orders/{order3}/cancel", headers=env.bearer(token))
    assert r.status_code == 200
    assert r.json()["status"] == "CANCELLED" and r.json()["reason"] is None
    tracked = await _track(env, token, order3)
    assert [h.status for h in tracked.history] == ["PLACED", "ACCEPTED", "PREPARING", "CANCELLED"]

    # list_orders lazily applies lifecycle transitions too.
    order4, _ = await _make_order(env, token, "D0001", 1)
    env.clock.advance(seconds=95)
    r = await env.client.get("/api/orders", headers=env.bearer(token))
    assert r.status_code == 200
    listed = {o["order_id"]: o for o in r.json()["orders"]}
    assert listed[order4]["status"] == "PREPARING"
    assert listed[order1]["status"] == "CANCELLED"
    assert len({o["order_id"] for o in r.json()["orders"]}) == 4


# ---------------------------------------------------------------------------
# Revalidation at preview/place: budget, profile, closed restaurant, location
# ---------------------------------------------------------------------------
async def test_place_and_preview_revalidate_budget_profile_and_closed_restaurant(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    await _add(env, token, "D0002", 1)  # nonveg, unknown allergens (empty list), ₹286
    preview = await _preview(env, token)
    assert preview.pricing.total == 286

    # Budget lowered below total.
    r = await env.client.patch("/api/me", json={"budget": 100}, headers=env.bearer(token))
    assert r.status_code == 200
    assert (await _preview_error(env, token)).code == "BUDGET_EXCEEDED"
    assert (await _place_error(env, token, preview.confirmation_token)).code == "BUDGET_EXCEEDED"

    # Diet changed so cart item violates diet.
    r = await env.client.patch("/api/me", json={"budget": 50000, "diet": "veg"}, headers=env.bearer(token))
    assert r.status_code == 200
    assert (await _preview_error(env, token)).code == "DIET_VIOLATION"
    assert (await _place_error(env, token, preview.confirmation_token)).code == "DIET_VIOLATION"

    # Allergen added: unknown allergen data blocks.
    r = await env.client.patch(
        "/api/me", json={"diet": "nonveg", "allergens": ["peanut"]}, headers=env.bearer(token)
    )
    assert r.status_code == 200
    assert (await _preview_error(env, token)).code == "ALLERGEN_UNKNOWN"
    assert (await _place_error(env, token, preview.confirmation_token)).code == "ALLERGEN_UNKNOWN"

    async with env.db() as session:
        conf = (await session.execute(select(OrderConfirmation))).scalar_one()
        assert conf.status == "active" and conf.used_at is None
        assert (await session.execute(select(func.count()).select_from(Order))).scalar_one() == 0

    # Fix profile back: the original unconsumed token still places successfully.
    r = await env.client.patch("/api/me", json={"allergens": []}, headers=env.bearer(token))
    assert r.status_code == 200
    placed = await _place(env, token, preview.confirmation_token)
    assert placed.pricing.total == 286

    # Closed restaurant blocks preview and place even with a valid token.
    await _add(env, token, "D0001", 1)
    p_closed = await _preview(env, token)
    async with env.db() as session:
        rest = await session.get(Restaurant, "R001")
        rest.is_open = False
        await session.commit()
    assert (await _preview_error(env, token)).code == "RESTAURANT_CLOSED"
    assert (await _place_error(env, token, p_closed.confirmation_token)).code == "RESTAURANT_CLOSED"
    async with env.db() as session:
        assert (await session.execute(select(func.count()).select_from(Order))).scalar_one() == 1
        rest = await session.get(Restaurant, "R001")
        rest.is_open = True
        await session.commit()
    placed2 = await _place(env, token, p_closed.confirmation_token)
    assert placed2.restaurant.id == "R001"


async def test_location_unavailable_at_preview_until_coordinates_set(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Atlantis", budget=50000)
    await _add(env, token, "D0001", 1)
    err = await _preview_error(env, token)
    assert err.code == "LOCATION_UNAVAILABLE"
    async with env.db() as session:
        assert (await session.execute(select(func.count()).select_from(OrderConfirmation))).scalar_one() == 0

    # Adding explicit profile coordinates resolves location without geocoding the address.
    r = await env.client.patch(
        "/api/me",
        json={"lat": 13.04221, "lng": 77.61355, "address": "Somewhere unrecognized"},
        headers=env.bearer(token),
    )
    assert r.status_code == 200
    preview = await _preview(env, token)
    assert preview.eta.user_location == "profile_coordinates"
    assert preview.eta.distance_km == 0.0
    assert preview.eta.travel_minutes == 0
    assert preview.eta.total_minutes == 10
    placed = await _place(env, token, preview.confirmation_token)
    assert placed.pricing.total == 343
    assert placed.eta.user_location == "profile_coordinates"
    tracked = await _track(env, token, placed.order_id)
    assert tracked.status == "PLACED"
    # TrackOrderOutput has no `eta` per the documented contract; the order list
    # (OrderView) and persisted snapshot retain the placement ETA metadata.
    r = await env.client.get("/api/orders", headers=env.bearer(token))
    assert r.status_code == 200
    listed = {o["order_id"]: o for o in r.json()["orders"]}
    assert listed[placed.order_id]["eta"]["user_location"] == "profile_coordinates"
    async with env.db() as session:
        order = (
            await session.execute(select(Order).where(Order.order_number == placed.order_id))
        ).scalar_one()
        assert order.eta_snapshot["user_location"] == "profile_coordinates"
