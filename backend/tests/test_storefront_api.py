"""Storefront REST adapters: catalog discovery, cart mutations, preview/place.

These endpoints are thin adapters over the same services used by MCP/chat, so
the tests assert behavior parity: profile-aware visibility, unsupported cities
return empty results, closed restaurants / diet / allergen / budget guards hold,
and orders only place with a fresh single-use confirmation token.
"""
from __future__ import annotations

import json

from tests.conftest import DATASET_DIR, TestEnv


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _restaurant_facts(city: str) -> tuple[set[str], set[str]]:
    rows = json.loads((DATASET_DIR / "restaurants.json").read_text(encoding="utf-8"))
    in_city = {r["id"] for r in rows if r["city"].lower() == city.lower()}
    closed = {r["id"] for r in rows if not r["is_open"]}
    return in_city, closed


def _error_code(resp) -> str:
    body = resp.json()
    assert "error" in body, body
    return body["error"]["code"]


async def test_catalog_meta_is_public_and_storefront_endpoints_require_auth(env: TestEnv):
    meta = await env.client.get("/api/catalog/meta")
    assert meta.status_code == 200, meta.text
    data = meta.json()
    assert data["cities"] == ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
    assert len(data["cuisines"]) == 8 and "Biryani" in data["cuisines"]
    assert data["allergens"] == ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]

    assert (await env.client.get("/api/restaurants")).status_code == 401
    assert (await env.client.get("/api/restaurants/R001/menu")).status_code == 401
    assert (await env.client.get("/api/dishes/recommended")).status_code == 401
    assert (await env.client.post("/api/cart/items", json={"dish_id": "D0001"})).status_code == 401
    assert (await env.client.patch("/api/cart/items/D0001", json={"quantity": 2})).status_code == 401
    assert (await env.client.delete("/api/cart/items/D0001")).status_code == 401
    assert (await env.client.delete("/api/cart")).status_code == 401
    assert (await env.client.post("/api/orders/preview")).status_code == 401
    assert (
        await env.client.post("/api/orders", json={"confirmation_token": "x" * 30})
    ).status_code == 401


async def test_restaurant_search_filters_and_unsupported_city(env: TestEnv):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)

    r = await env.client.get("/api/restaurants", params={"limit": 25}, headers=_auth(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 20 and len(data["results"]) == 20
    assert data["city_supported"] is True and data["supported_cities"] == [
        "Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"
    ]
    ratings = [x["rating"] for x in data["results"]]
    assert ratings == sorted(ratings, reverse=True)
    assert all(x["city"] == "Bengaluru" for x in data["results"])
    assert all(x["description"] for x in data["results"])
    assert all("total_dishes" in x and x["min_safe_eta_minutes"] is not None for x in data["results"])

    # Closed restaurants are hidden when open_only=true and present otherwise.
    all_ids = {x["id"] for x in data["results"]}
    city_ids, closed_ids = _restaurant_facts("Bengaluru")
    assert all_ids == city_ids
    assert closed_ids & city_ids
    r = await env.client.get("/api/restaurants", params={"open_only": "true", "limit": 25}, headers=_auth(token))
    open_ids = {x["id"] for x in r.json()["results"]}
    assert "R013" in closed_ids and not (open_ids & closed_ids)
    assert r.json()["total"] == len(city_ids - closed_ids)

    # Server-side filters are real.
    r = await env.client.get("/api/restaurants", params={"cuisine": "South Indian", "limit": 25}, headers=_auth(token))
    assert r.json()["total"] > 0
    assert all(x["cuisine"] == "South Indian" for x in r.json()["results"])

    r = await env.client.get("/api/restaurants", params={"query": "Chaat Hub", "limit": 25}, headers=_auth(token))
    assert {x["id"] for x in r.json()["results"]} == {"R001"}

    r = await env.client.get("/api/restaurants", params={"min_rating": 4.5, "limit": 25}, headers=_auth(token))
    assert all(x["rating"] >= 4.5 for x in r.json()["results"])

    r = await env.client.get("/api/restaurants", params={"price_band": 1, "limit": 25}, headers=_auth(token))
    assert r.json()["total"] > 0 and all(x["price_band"] == 1 for x in r.json()["results"])

    # Unsupported city is a successful empty result, never an error.
    r = await env.client.get("/api/restaurants", params={"city": "Atlantis"}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["results"] == [] and r.json()["city_supported"] is False

    # Pagination.
    r = await env.client.get("/api/restaurants", params={"limit": 5, "offset": 20}, headers=_auth(token))
    assert r.json()["results"] == [] and r.json()["total"] == 20


async def test_menu_and_recommended_dishes_are_profile_aware(env: TestEnv):
    veg_peanut = await env.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru", budget=100000)

    menu = await env.client.get("/api/restaurants/R001/menu", headers=_auth(veg_peanut))
    assert menu.status_code == 200, menu.text
    m = menu.json()
    assert m["restaurant"]["id"] == "R001" and m["restaurant"]["is_open"] is True
    assert len(m["dishes"]) == 25
    # Profile-aware flags: non-veg dishes are not diet_ok; unknown allergens block peanut-allergic users.
    dosa = next(d for d in m["dishes"] if d["id"] == "D0001")
    assert dosa["diet_ok"] is True and dosa["allergen_unknown"] is True and dosa["safe_for_user"] is False
    chicken = next(d for d in m["dishes"] if d["id"] == "D0002")
    assert chicken["diet_ok"] is False and chicken["safe_for_user"] is False

    safe = await env.client.get(
        "/api/restaurants/R001/menu", params={"safe_only": "true"}, headers=_auth(veg_peanut)
    )
    safe_data = safe.json()
    assert safe_data["count"] == safe_data["safe_count"] >= 1
    assert all(d["safe_for_user"] and d["veg_type"] == "veg" for d in safe_data["dishes"])
    assert "peanut" not in {a for d in safe_data["dishes"] for a in d["allergens"]}

    searched = await env.client.get(
        "/api/restaurants/R001/menu", params={"query": "dosa"}, headers=_auth(veg_peanut)
    )
    assert all("dosa" in d["name"].lower() for d in searched.json()["dishes"])

    # Closed restaurants can still be browsed (menu read), with is_open=false surfaced.
    closed = await env.client.get("/api/restaurants/R013/menu", headers=_auth(veg_peanut))
    assert closed.status_code == 200
    assert closed.json()["restaurant"]["is_open"] is False

    missing = await env.client.get("/api/restaurants/R9999/menu", headers=_auth(veg_peanut))
    assert missing.status_code == 404 and _error_code(missing) == "RESTAURANT_NOT_FOUND"
    assert (await env.client.get("/api/restaurants/R999/menu", headers=_auth(veg_peanut))).status_code == 404

    # Recommended dishes: safe, open, varied, real names/prices.
    rec = await env.client.get("/api/dishes/recommended", params={"limit": 8}, headers=_auth(veg_peanut))
    assert rec.status_code == 200, rec.text
    rec_data = rec.json()
    assert rec_data["city_supported"] is True and len(rec_data["results"]) == 8
    assert len({d["id"] for d in rec_data["results"]}) == 8
    assert len({d["restaurant_id"] for d in rec_data["results"]}) >= 2
    _, closed_ids = _restaurant_facts("Bengaluru")
    for dish in rec_data["results"]:
        assert dish["safe_for_user"] is True
        assert dish["veg_type"] == "veg"
        assert dish["allergen_info_status"] == "declared"
        assert "peanut" not in dish["allergens"]
        assert dish["restaurant_id"] not in closed_ids
        assert dish["restaurant_name"] and dish["restaurant_cuisine"]

    cheap = await env.client.get(
        "/api/dishes/recommended", params={"limit": 10, "max_price": 150}, headers=_auth(veg_peanut)
    )
    assert cheap.status_code == 200
    assert all(d["price"] <= 150 for d in cheap.json()["results"])

    unsupported = await env.client.get(
        "/api/dishes/recommended", params={"city": "Atlantis"}, headers=_auth(veg_peanut)
    )
    assert unsupported.status_code == 200
    assert unsupported.json()["results"] == [] and unsupported.json()["city_supported"] is False


async def test_cart_rest_mutations_and_guards(env: TestEnv):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    h = _auth(token)

    # Add + increment through POST.
    r = await env.client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["added"]["name"] == "Mysore Masala Dosa"
    assert body["cart"]["item_count"] == 1 and body["cart"]["pricing"]["subtotal"] == 343
    assert body["cart"]["version"] == 1

    r = await env.client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 2}, headers=h)
    assert r.json()["cart"]["items"][0]["quantity"] == 3 and r.json()["cart"]["version"] == 2

    # PATCH sets an absolute quantity.
    r = await env.client.patch("/api/cart/items/D0001", json={"quantity": 2}, headers=h)
    assert r.status_code == 200, r.text
    cart = r.json()
    assert cart["items"][0]["quantity"] == 2 and cart["pricing"]["subtotal"] == 686 and cart["version"] == 3

    # Second restaurant requires explicit replace_cart consent.
    conflict = await env.client.post("/api/cart/items", json={"dish_id": "D0027", "quantity": 1}, headers=h)
    assert conflict.status_code == 409 and _error_code(conflict) == "CART_RESTAURANT_CONFLICT"
    replaced = await env.client.post(
        "/api/cart/items", json={"dish_id": "D0027", "quantity": 1, "replace_cart": True}, headers=h
    )
    assert replaced.status_code == 200
    assert replaced.json()["cart"]["restaurant"]["id"] == "R002"
    assert [i["dish_id"] for i in replaced.json()["cart"]["items"]] == ["D0027"]

    # Setting quantity 0 removes the line; cart becomes empty.
    r = await env.client.patch("/api/cart/items/D0027", json={"quantity": 0}, headers=h)
    assert r.status_code == 200
    assert r.json()["cart_id"] is None and r.json()["items"] == [] and r.json()["pricing"]["subtotal"] == 0
    gone = await env.client.delete("/api/cart/items/D0027", headers=h)
    assert gone.status_code == 404 and _error_code(gone) == "DISH_NOT_FOUND"

    # DELETE item and DELETE cart.
    await env.client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    r = await env.client.delete("/api/cart/items/D0001", headers=h)
    assert r.status_code == 200 and r.json()["items"] == []
    await env.client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    r = await env.client.delete("/api/cart", headers=h)
    assert r.status_code == 200 and r.json()["items"] == []

    # Closed restaurant, diet and budget guards hold on REST too.
    closed = await env.client.post("/api/cart/items", json={"dish_id": "D0301"}, headers=h)
    assert closed.status_code == 409 and _error_code(closed) == "RESTAURANT_CLOSED"

    veg = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    diet = await env.client.post("/api/cart/items", json={"dish_id": "D0002"}, headers=_auth(veg))
    assert diet.status_code == 422 and _error_code(diet) == "DIET_VIOLATION"

    tight = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=500)
    over = await env.client.post(
        "/api/cart/items", json={"dish_id": "D0001", "quantity": 2}, headers=_auth(tight)
    )
    assert over.status_code == 422 and _error_code(over) == "BUDGET_EXCEEDED"

    # PATCH and a second line also enforce the budget and leave the cart unchanged.
    started = await env.client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=_auth(tight))
    assert started.status_code == 200
    over_patch = await env.client.patch("/api/cart/items/D0001", json={"quantity": 2}, headers=_auth(tight))
    assert over_patch.status_code == 422 and _error_code(over_patch) == "BUDGET_EXCEEDED"
    over_add = await env.client.post("/api/cart/items", json={"dish_id": "D0005"}, headers=_auth(tight))
    assert over_add.status_code == 422 and _error_code(over_add) == "BUDGET_EXCEEDED"
    still = await env.client.get("/api/cart", headers=_auth(tight))
    assert still.json()["items"][0]["quantity"] == 1 and still.json()["pricing"]["subtotal"] == 343

    # Cross-user isolation.
    await env.client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    other = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    other_cart = await env.client.get("/api/cart", headers=_auth(other))
    assert other_cart.json()["items"] == []


async def test_rest_preview_and_place_confirmation_rules(env: TestEnv):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    h = _auth(token)

    empty_preview = await env.client.post("/api/orders/preview", headers=h)
    assert empty_preview.status_code == 400 and _error_code(empty_preview) == "CART_EMPTY"

    # --- Low-value order: preview -> explicit place with token ---
    await env.client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    preview = await env.client.post("/api/orders/preview", headers=h)
    assert preview.status_code == 200, preview.text
    p = preview.json()
    assert len(p["confirmation_token"]) >= 20
    assert p["requires_high_value_confirmation"] is False
    assert p["high_value_threshold"] == 2000
    assert p["restaurant"]["id"] == "R001"
    assert p["pricing"] == {"subtotal": 343, "total": 343, "currency": "INR"}
    assert p["eta"]["total_minutes"] > 0 and p["eta"]["user_location"] == "city_centroid"
    assert p["expires_in_seconds"] == 600

    placed = await env.client.post("/api/orders", json={"confirmation_token": p["confirmation_token"]}, headers=h)
    assert placed.status_code == 200, placed.text
    order = placed.json()
    assert order["order_id"].startswith("CG-") and order["status"] == "PLACED"
    assert order["pricing"]["total"] == 343 and order["items"][0]["quantity"] == 1
    assert order["can_cancel"] is True

    # Single-use: replaying the same token fails with the generic invalid error.
    replay = await env.client.post("/api/orders", json={"confirmation_token": p["confirmation_token"]}, headers=h)
    assert replay.status_code == 400 and _error_code(replay) == "CONFIRMATION_INVALID"

    cart_after = await env.client.get("/api/cart", headers=h)
    assert cart_after.json()["items"] == []
    orders = await env.client.get("/api/orders", headers=h)
    assert [o["order_id"] for o in orders.json()["orders"]] == [order["order_id"]]

    # --- High-value order (> ₹2,000): needs high_value_confirmed; failed attempt keeps token alive ---
    await env.client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 6}, headers=h)
    hp = (await env.client.post("/api/orders/preview", headers=h)).json()
    assert hp["pricing"]["total"] == 2058 and hp["requires_high_value_confirmation"] is True
    needs = await env.client.post("/api/orders", json={"confirmation_token": hp["confirmation_token"]}, headers=h)
    assert needs.status_code == 409 and _error_code(needs) == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    confirmed = await env.client.post(
        "/api/orders",
        json={"confirmation_token": hp["confirmation_token"], "high_value_confirmed": True},
        headers=h,
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["pricing"]["total"] == 2058

    # --- Stale preview after a cart mutation ---
    await env.client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    sp = (await env.client.post("/api/orders/preview", headers=h)).json()
    await env.client.patch("/api/cart/items/D0001", json={"quantity": 2}, headers=h)
    stale = await env.client.post("/api/orders", json={"confirmation_token": sp["confirmation_token"]}, headers=h)
    assert stale.status_code == 409 and _error_code(stale) == "CONFIRMATION_STALE"

    # --- Confirmation token is bound to the user ---
    fresh = (await env.client.post("/api/orders/preview", headers=h)).json()
    other = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    stolen = await env.client.post(
        "/api/orders", json={"confirmation_token": fresh["confirmation_token"]}, headers=_auth(other)
    )
    assert stolen.status_code == 400 and _error_code(stolen) == "CONFIRMATION_INVALID"
    # Original user can still use their token.
    ok = await env.client.post("/api/orders", json={"confirmation_token": fresh["confirmation_token"]}, headers=h)
    assert ok.status_code == 200
