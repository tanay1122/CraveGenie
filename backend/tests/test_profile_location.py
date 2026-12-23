"""Profile PATCH rules, location/ETA resolution, and policy revalidation of carts."""
from __future__ import annotations

import math

import pytest

from app.errors import AppError
from app.rules import DATASET_CITIES, compute_eta
from app.schemas import AddToCartInput, GetMenuInput
from app.services import auth as auth_service
from app.services import cart as cart_service
from app.services import catalog as catalog_service
from app.services import orders as orders_service
from tests.conftest import DATASET_DIR

R001_LAT, R001_LNG = 13.04221, 77.61355


async def _load_user(env, token: str):
    async with env.db() as session:
        user = await auth_service.validate_token(session, token, env.clock.now)
        assert user is not None
        allergens = await auth_service.get_user_allergens(session, user.id)
        return user, allergens


async def _chat(env, token: str, message: str, session_id: str | None = None):
    body = {"message": message}
    if session_id:
        body["session_id"] = session_id
    r = await env.client.post("/api/chat", json=body, headers=env.bearer(token))
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------
# PATCH /api/me
# ---------------------------------------------------------------------------
async def test_profile_patch_updates_fields_and_never_geocodes_address(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=900)
    r = await env.client.patch(
        "/api/me",
        json={
            "name": "  Asha  ",
            "address": "12 MG Road, Bengaluru 560001",
            "city": "  Pune  ",
        },
        headers=env.bearer(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Asha"
    assert body["city"] == "Pune"
    assert body["address"] == "12 MG Road, Bengaluru 560001"
    # Address text is stored only; never geocoded into coordinates.
    assert body["lat"] is None and body["lng"] is None
    me = await env.me(token)
    assert me["address"] == "12 MG Road, Bengaluru 560001"
    assert me["lat"] is None and me["lng"] is None

    # Empty patch is a no-op.
    r = await env.client.patch("/api/me", json={}, headers=env.bearer(token))
    assert r.status_code == 200
    assert r.json() == body


async def test_profile_patch_coordinate_pair_validation(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=900)
    headers = env.bearer(token)

    for bad in (
        {"lat": 12.97},
        {"lng": 77.59},
        {"lat": 12.97, "lng": None},
        {"lat": None, "lng": 77.59},
        {"lat": 90.1, "lng": 77.59},
        {"lat": 12.97, "lng": -180.1},
        {"lat": "nan", "lng": 77.59},
    ):
        r = await env.client.patch("/api/me", json=bad, headers=headers)
        assert r.status_code == 422, bad
        assert (await env.me(token))["lat"] is None

    # Non-JSON NaN literal is also rejected by the schema.
    r = await env.client.patch(
        "/api/me",
        content='{"lat": NaN, "lng": 77.59}',
        headers={**headers, "Content-Type": "application/json"},
    )
    assert r.status_code == 422

    r = await env.client.patch("/api/me", json={"lat": 12.9716, "lng": 77.5946}, headers=headers)
    assert r.status_code == 200
    assert r.json()["lat"] == pytest.approx(12.9716)
    assert r.json()["lng"] == pytest.approx(77.5946)

    # Partial update that only sends name leaves coords untouched.
    r = await env.client.patch("/api/me", json={"name": "Asha 2"}, headers=headers)
    assert r.status_code == 200
    assert r.json()["lat"] == pytest.approx(12.9716)

    # Both null clears the pair.
    r = await env.client.patch("/api/me", json={"lat": None, "lng": None}, headers=headers)
    assert r.status_code == 200
    assert r.json()["lat"] is None and r.json()["lng"] is None


async def test_profile_patch_required_fields_city_free_text_and_allergens(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=900)
    headers = env.bearer(token)

    for bad in (
        {"city": ""},
        {"city": "   "},
        {"name": "   "},
        {"name": None},
        {"city": None},
        {"diet": None},
        {"diet": "keto"},
        {"allergens": None},
        {"allergens": [""]},
        {"allergens": ["ok", "  "]},
        {"budget": 0},
        {"budget": -100},
        {"budget": 500.0},
        {"budget": True},
        {"email": "nope@example.com"},
    ):
        r = await env.client.patch("/api/me", json=bad, headers=headers)
        assert r.status_code == 422, bad

    # City is free text (not an enum): unsupported values are stored as trimmed text.
    r = await env.client.patch("/api/me", json={"city": "  Atlantis  "}, headers=headers)
    assert r.status_code == 200
    assert r.json()["city"] == "Atlantis"

    # Allergen aliases are normalized, sorted, deduped; unknown allergens kept.
    r = await env.client.patch(
        "/api/me",
        json={"allergens": ["peanuts", "Milk", "Kiwi", "eggs", "Peanut", "tree nuts", "soya"]},
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["allergens"] == ["dairy", "egg", "kiwi", "peanut", "soy", "tree_nut"]
    assert (await env.me(token))["allergens"] == ["dairy", "egg", "kiwi", "peanut", "soy", "tree_nut"]


async def test_budget_null_semantics_for_eval_and_password_users(env):
    eval_token = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=500)
    # Eval users must keep a positive budget.
    r = await env.client.patch("/api/me", json={"budget": None}, headers=env.bearer(eval_token))
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert (await env.me(eval_token))["budget"] == 500

    r = await env.client.patch("/api/me", json={"budget": 700}, headers=env.bearer(eval_token))
    assert r.status_code == 200 and r.json()["budget"] == 700

    # Password users may keep budget null or clear it.
    r = await env.client.post(
        "/api/auth/signup",
        json={
            "name": "Budget User",
            "email": "budget@example.com",
            "password": "password123",
            "city": "Pune",
            "diet": "veg",
            "budget": 800,
        },
    )
    assert r.status_code == 201
    from http.cookies import SimpleCookie

    c = SimpleCookie()
    for header in r.headers.get_list("set-cookie"):
        c.load(header)
    token = c["cg_session"].value
    r = await env.client.patch("/api/me", json={"budget": None}, headers=env.bearer(token))
    assert r.status_code == 200 and r.json()["budget"] is None
    r = await env.client.patch("/api/me", json={"budget": 400}, headers=env.bearer(token))
    assert r.status_code == 200 and r.json()["budget"] == 400
    r = await env.client.patch("/api/me", json={"budget": None}, headers=env.bearer(token))
    assert r.status_code == 200 and r.json()["budget"] is None


# ---------------------------------------------------------------------------
# Policy changes revalidate cart without deleting items
# ---------------------------------------------------------------------------
async def test_profile_policy_changes_revalidate_cart_without_deleting_items(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        await cart_service.add_to_cart(session, user, allergens, AddToCartInput(dish_id="D0002"), now=env.clock.now)

    cart = (await env.client.get("/api/cart", headers=env.bearer(token))).json()
    assert cart["item_count"] == 1
    assert [i["dish_id"] for i in cart["items"]] == ["D0002"]
    assert cart["warnings"] == []

    # Restricting diet keeps the cart but flags/rejects it at preview time.
    r = await env.client.patch("/api/me", json={"diet": "veg"}, headers=env.bearer(token))
    assert r.status_code == 200
    cart = (await env.client.get("/api/cart", headers=env.bearer(token))).json()
    assert cart["item_count"] == 1 and cart["items"][0]["dish_id"] == "D0002"
    assert any("no longer fits your veg diet" in w for w in cart["warnings"])
    assert cart["items"][0]["safe_for_user"] is False
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        with pytest.raises(AppError) as exc:
            await orders_service.preview_order(session, user, allergens, env.settings, now=env.clock.now)
    assert exc.value.code == "DIET_VIOLATION"

    # Adding a custom allergen marks every dish unverifiable; item still not deleted.
    r = await env.client.patch(
        "/api/me", json={"diet": "nonveg", "allergens": ["kiwi"]}, headers=env.bearer(token)
    )
    assert r.status_code == 200
    cart = (await env.client.get("/api/cart", headers=env.bearer(token))).json()
    assert cart["item_count"] == 1
    assert any("cannot be confirmed safe" in w for w in cart["warnings"])
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        with pytest.raises(AppError) as exc:
            await orders_service.preview_order(session, user, allergens, env.settings, now=env.clock.now)
    assert exc.value.code == "ALLERGEN_UNVERIFIABLE"

    # Budget below cart total is flagged in cart view and blocked on preview.
    r = await env.client.patch(
        "/api/me", json={"allergens": [], "budget": 100}, headers=env.bearer(token)
    )
    assert r.status_code == 200
    cart = (await env.client.get("/api/cart", headers=env.bearer(token))).json()
    assert cart["item_count"] == 1
    assert cart["budget"]["exceeded"] is True
    assert any("exceeds your budget of ₹100" in w for w in cart["warnings"])
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        with pytest.raises(AppError) as exc:
            await orders_service.preview_order(session, user, allergens, env.settings, now=env.clock.now)
    assert exc.value.code == "BUDGET_EXCEEDED"

    # Raising the budget again makes the untouched cart valid once more.
    r = await env.client.patch("/api/me", json={"budget": 5000}, headers=env.bearer(token))
    assert r.status_code == 200
    cart = (await env.client.get("/api/cart", headers=env.bearer(token))).json()
    assert cart["item_count"] == 1 and cart["warnings"] == []
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        preview = await orders_service.preview_order(session, user, allergens, env.settings, now=env.clock.now)
    assert preview.pricing.total == 286


# ---------------------------------------------------------------------------
# ETA location resolution + unsupported city behavior
# ---------------------------------------------------------------------------
async def test_eta_uses_city_centroid_then_profile_coordinates(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    user, allergens = await _load_user(env, token)

    # City centroid = average of all dataset restaurant coords in Bengaluru.
    import json

    restaurants = json.loads((DATASET_DIR / "restaurants.json").read_text(encoding="utf-8"))
    bengaluru = [r for r in restaurants if r["city"] == "Bengaluru"]
    centroid_lat = sum(r["lat"] for r in bengaluru) / len(bengaluru)
    centroid_lng = sum(r["lng"] for r in bengaluru) / len(bengaluru)

    async with env.db() as session:
        menu = await catalog_service.get_menu(
            session, user, allergens, GetMenuInput(restaurant_id="R001"), env.settings
        )
    assert menu.restaurant.lat == pytest.approx(R001_LAT)
    assert menu.restaurant.lng == pytest.approx(R001_LNG)
    expected = compute_eta(
        10, R001_LAT, R001_LNG, centroid_lat, centroid_lng, env.settings.avg_travel_speed_kmph, "city_centroid"
    )
    d0001 = next(d for d in menu.dishes if d.id == "D0001")
    assert d0001.prep_minutes == 10
    assert d0001.eta_minutes == expected["total_minutes"]
    assert expected["user_location"] == "city_centroid"
    assert expected["distance_km"] > 0

    # Setting profile coordinates switches source to profile_coordinates (never geocoded).
    r = await env.client.patch(
        "/api/me", json={"lat": R001_LAT, "lng": R001_LNG}, headers=env.bearer(token)
    )
    assert r.status_code == 200
    user, allergens = await _load_user(env, token)
    async with env.db() as session:
        menu = await catalog_service.get_menu(
            session, user, allergens, GetMenuInput(restaurant_id="R001"), env.settings
        )
        from app.schemas import SearchRestaurantsInput

        search = await catalog_service.search_restaurants(
            session, user, allergens, SearchRestaurantsInput(city="Bengaluru", limit=25), env.settings
        )
    expected_profile = compute_eta(
        10, R001_LAT, R001_LNG, R001_LAT, R001_LNG, env.settings.avg_travel_speed_kmph, "profile_coordinates"
    )
    assert expected_profile["travel_minutes"] == 0
    assert expected_profile["total_minutes"] == 10
    assert expected_profile["distance_km"] == 0.0
    d0001 = next(d for d in menu.dishes if d.id == "D0001")
    assert d0001.eta_minutes == 10
    r001_row = next(rr for rr in search.results if rr.id == "R001")
    assert r001_row.min_safe_eta_minutes == 10
    # All results consistent with their own prep/travel minimum.
    for row in search.results:
        assert row.min_safe_eta_minutes is not None
        assert row.min_safe_eta_minutes >= 10
        assert math.isfinite(row.lat) and math.isfinite(row.lng)


async def test_unsupported_city_is_graceful_in_search_and_chat(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Atlantis", budget=50000)

    body = await _chat(env, token, "show restaurants")
    assert any(e["type"] == "restaurant_list" for e in body["events"])
    ev = next(e for e in body["events"] if e["type"] == "restaurant_list")
    assert ev["data"]["city_supported"] is False
    assert ev["data"]["total"] == 0
    assert ev["data"]["results"] == []
    assert len(ev["data"]["supported_cities"]) == 6
    assert "Atlantis" in body["reply"]
    for city in DATASET_CITIES:
        assert city in body["reply"]

    body = await _chat(env, token, "veg dinner")
    assert body["events"] == []
    assert "Atlantis" in body["reply"]
    assert "Supported cities" in body["reply"]

    # Free-text profile city can be moved to a supported city without any enum restriction.
    r = await env.client.patch("/api/me", json={"city": "Pune"}, headers=env.bearer(token))
    assert r.status_code == 200
    body = await _chat(env, token, "show restaurants")
    ev = next(e for e in body["events"] if e["type"] == "restaurant_list")
    assert ev["data"]["city_supported"] is True
    assert ev["data"]["total"] == 20
    assert {r["city"] for r in ev["data"]["results"]} == {"Pune"}


async def test_password_user_with_budget_null_ordering_via_chat(env):
    # Password users may keep budget null (no cap): high-value order still needs second confirmation.
    r = await env.client.post(
        "/api/auth/signup",
        json={
            "name": "No Cap",
            "email": "nocap@example.com",
            "password": "password123",
            "city": "Bengaluru",
            "diet": "nonveg",
        },
    )
    assert r.status_code == 201
    from http.cookies import SimpleCookie

    c = SimpleCookie()
    for header in r.headers.get_list("set-cookie"):
        c.load(header)
    token = c["cg_session"].value
    assert (await env.me(token))["budget"] is None

    body = await _chat(env, token, "add D0003 x 6 to cart")
    assert body["events"]
    preview = next(e for e in body["events"] if e["type"] == "preview")
    assert preview["data"]["pricing"]["total"] == 2058
    assert preview["data"]["budget"] == {"limit": None, "remaining": None, "exceeded": False}
    assert preview["data"]["requires_high_value_confirmation"] is True
