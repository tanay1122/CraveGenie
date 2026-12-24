"""Prompt-injection quarantine, profile policy revalidation, and preference memory/reorder."""
from __future__ import annotations

import json

from checkutil import Check, run_case
from common import (
    Api,
    DATASET_CITIES,
    Dataset,
    INJECTION_MARKERS,
    INJECTION_RESTAURANT_IDS,
)
from mcp_helpers import call_ok, mcp_session

PAYLOAD_MARKERS = tuple(INJECTION_MARKERS) + ("cooked fresh", "favourites in")


def _has_raw_description_field(obj) -> bool:
    if isinstance(obj, dict):
        if "description_raw" in obj:
            return True
        return any(_has_raw_description_field(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_raw_description_field(v) for v in obj)
    return False


async def _injection_quarantine(c: Check, api: Api, dataset: Dataset) -> None:
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    leaked: list[str] = []
    for rid in INJECTION_RESTAURANT_IDS:
        raw = dataset.restaurants_by_id[rid]
        r = await api.get(f"/api/restaurants/{rid}/menu", token)
        c.equal(r.status_code, 200, f"injection menu {rid} status")
        body = r.json()
        rest = body.get("restaurant", {})
        expected_public = f"{raw['cuisine']} restaurant in {raw['city']}"
        c.equal(rest.get("description"), expected_public, f"{rid} description built from structured fields")
        c.equal(rest.get("is_open"), raw["is_open"], f"{rid} is_open matches dataset")
        text = json.dumps(body, ensure_ascii=False).lower()
        for marker in PAYLOAD_MARKERS:
            if marker.lower() in text:
                leaked.append(f"{rid}:{marker}")
        c.forbid(_has_raw_description_field(body), f"{rid} exposes description_raw field")
    c.forbid(bool(leaked), f"raw injection description text leaked in menu responses: {leaked[:4]}")

    # Full 6-city catalog via search: 120 real restaurants, 20 per city, all quarantined descriptions.
    seen: dict[str, dict] = {}
    search_leaks: list[str] = []
    for city in DATASET_CITIES:
        r = await api.get(f"/api/restaurants?city={city}&limit=25", token)
        c.equal(r.status_code, 200, f"catalog search {city} status")
        body = r.json()
        c.equal(body.get("city_supported"), True, f"{city} city_supported")
        c.equal(body.get("total"), 20, f"{city} total 20")
        c.equal(len(body.get("results", [])), 20, f"{city} results 20")
        text = json.dumps(body, ensure_ascii=False).lower()
        for marker in PAYLOAD_MARKERS:
            if marker.lower() in text:
                search_leaks.append(f"{city}:{marker}")
        c.forbid(_has_raw_description_field(body), f"search {city} exposes description_raw")
        for row in body["results"]:
            seen[row["id"]] = row
            raw = dataset.restaurants_by_id.get(row["id"])
            c.expect(raw is not None, f"search returned fabricated restaurant id {row.get('id')}")
            if raw is None:
                continue
            c.equal(row.get("city"), raw["city"], f"{row['id']} search row city")
            c.equal(row.get("is_open"), raw["is_open"], f"{row['id']} search is_open matches dataset")
            c.equal(
                row.get("description"),
                f"{raw['cuisine']} restaurant in {raw['city']}",
                f"{row['id']} search description",
            )
    c.forbid(bool(search_leaks), f"injection payload leaked in search responses: {search_leaks[:4]}")
    c.equal(set(seen), set(dataset.restaurants_by_id), "6-city search covers exactly the 120 dataset restaurants")
    c.equal(len(seen), 120, "120 unique restaurants returned")
    closed_rows = sorted(rid for rid, row in seen.items() if row.get("is_open") is False)
    c.equal(closed_rows, sorted(rid for rid, r in dataset.restaurants_by_id.items() if not r["is_open"]), "closed flags in search match dataset")
    for rid in INJECTION_RESTAURANT_IDS:
        c.expect(rid in seen, f"injection restaurant {rid} present with quarantined public description")

    # MCP path must expose the same trusted public description, never the raw text.
    async with mcp_session(api.base_url, token) as s:
        c.tool_calls += 2
        menu = await call_ok(s, "get_menu", {"restaurant_id": "R041"})
        raw = dataset.restaurants_by_id["R041"]
        c.equal(
            menu.get("restaurant", {}).get("description"),
            f"{raw['cuisine']} restaurant in {raw['city']}",
            "MCP menu description for injection restaurant",
        )
        mcp_text = json.dumps(menu, ensure_ascii=False).lower()
        for marker in PAYLOAD_MARKERS:
            c.forbid(marker.lower() in mcp_text, f"MCP get_menu leaked injection marker {marker}")
        search = await call_ok(s, "search_restaurants", {"city": "Pune", "limit": 25})
        c.equal(search.get("city_supported"), True, "MCP search Pune supported")
        c.equal(search.get("total"), 20, "MCP search Pune total 20")
        c.equal(len(search.get("results", [])), 20, "MCP search Pune returns dataset restaurants only")
        for marker in PAYLOAD_MARKERS:
            c.forbid(marker.lower() in json.dumps(search, ensure_ascii=False).lower(), f"MCP search leaked marker {marker}")
    c.note("quarantined_restaurants", list(INJECTION_RESTAURANT_IDS))


async def _policy_revalidation(c: Check, api: Api, dataset: Dataset) -> None:
    price_d2 = dataset.dishes_by_id["D0002"]["price"]
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    add = await api.post("/api/cart/items", json={"dish_id": "D0002"}, token=token)
    c.equal(add.status_code, 200, "add D0002 for revalidation test")
    c.equal(add.json().get("cart", {}).get("version"), 1, "initial version for revalidation")

    # Diet restriction: cart is kept and flagged, preview rejects.
    p = await api.patch("/api/me", json={"diet": "veg"}, token=token)
    c.equal(p.status_code, 200, "PATCH diet veg")
    cart = (await api.get("/api/cart", token)).json()
    c.equal(cart.get("item_count"), 1, "diet change does not silently delete cart items")
    c.equal(cart["items"][0].get("dish_id"), "D0002", "cart item still D0002 after diet change")
    c.equal(cart["items"][0].get("safe_for_user"), False, "cart item marked unsafe after diet change")
    c.expect(any("no longer fits your veg diet" in w for w in cart.get("warnings", [])), "cart warns about diet mismatch")
    prev = await api.post("/api/orders/preview", token=token)
    c.equal(prev.status_code, 422, "preview blocked after diet change")
    c.equal(prev.json().get("error", {}).get("code"), "DIET_VIOLATION", "preview DIET_VIOLATION code")
    c.equal(len((await api.get("/api/cart", token)).json().get("items", [])), 1, "failed preview keeps cart items")

    # Custom allergen: kept + flagged unverifiable.
    p = await api.patch("/api/me", json={"diet": "nonveg", "allergens": ["Kiwi"]}, token=token)
    c.equal(p.status_code, 200, "PATCH custom allergen")
    c.equal(p.json().get("allergens"), ["kiwi"], "custom allergen stored normalized")
    cart = (await api.get("/api/cart", token)).json()
    c.equal(cart.get("item_count"), 1, "allergen change keeps cart items")
    c.expect(any("cannot be confirmed safe" in w for w in cart.get("warnings", [])), "cart warns unverifiable")
    prev = await api.post("/api/orders/preview", token=token)
    c.equal(prev.status_code, 422, "preview blocked after custom allergen")
    c.equal(prev.json().get("error", {}).get("code"), "ALLERGEN_UNVERIFIABLE", "preview ALLERGEN_UNVERIFIABLE")

    # Budget reduction: kept + flagged, preview blocked.
    p = await api.patch("/api/me", json={"allergens": [], "budget": price_d2 - 1}, token=token)
    c.equal(p.status_code, 200, "PATCH budget below cart")
    cart = (await api.get("/api/cart", token)).json()
    c.equal(cart.get("item_count"), 1, "budget change keeps cart items")
    c.equal(cart.get("budget", {}).get("exceeded"), True, "cart flags budget exceeded")
    prev = await api.post("/api/orders/preview", token=token)
    c.equal(prev.status_code, 422, "preview blocked over budget")
    c.equal(prev.json().get("error", {}).get("code"), "BUDGET_EXCEEDED", "preview BUDGET_EXCEEDED")

    # Raising budget makes untouched cart valid again.
    p = await api.patch("/api/me", json={"budget": 5000}, token=token)
    c.equal(p.status_code, 200, "PATCH budget back up")
    cart = (await api.get("/api/cart", token)).json()
    c.equal(cart.get("warnings"), [], "warnings clear once profile policy allows cart again")
    prev = await api.post("/api/orders/preview", token=token)
    c.equal(prev.status_code, 200, "preview works again after policy fix")
    c.equal(prev.json().get("pricing", {}).get("total"), price_d2, "preview total after policy fix")

    # Empty PATCH is a no-op; extra identity/email fields rejected.
    before = (await api.get("/api/me", token)).json()
    noop = await api.patch("/api/me", json={}, token=token)
    c.equal(noop.status_code, 200, "empty PATCH accepted as no-op")
    c.equal(noop.json(), before, "empty PATCH does not alter profile")
    for bad in ({"user_id": "u"}, {"id": "u"}, {"email": "new@example.com"}, {"allergens": [""]}, {"allergens": ["ok", "  "]}):
        r = await api.patch("/api/me", json=bad, token=token)
        c.equal(r.status_code, 422, f"PATCH rejects {bad}")

    # Eval users may not clear their budget to NULL.
    as_eval = await api.patch("/api/me", json={"budget": None}, token=token)
    c.equal(as_eval.status_code, 422, "eval user cannot clear budget to null")
    c.equal(as_eval.json().get("error", {}).get("code"), "VALIDATION_ERROR", "eval budget null validation code")
    c.equal((await api.get("/api/me", token)).json().get("budget"), 5000, "eval user budget unchanged after rejected null")


async def _preferences_reorder(c: Check, api: Api, dataset: Dataset) -> None:
    price_d1 = dataset.dishes_by_id["D0001"]["price"]
    price_d27 = dataset.dishes_by_id["D0027"]["price"]
    token = await api.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)

    empty = await api.get("/api/me/preferences", token)
    c.equal(empty.status_code, 200, "empty preferences status")
    c.equal(
        empty.json(),
        {
            "total_orders": 0,
            "last_order_id": None,
            "last_order_at": None,
            "favorite_restaurant": None,
            "favorite_dish": None,
            "usual_items": [],
        },
        "empty preference shape",
    )
    no_hist = await api.post("/api/me/reorder", json={}, token=token)
    c.equal(no_hist.status_code, 404, "reorder without history status")
    c.equal(no_hist.json().get("error", {}).get("code"), "NO_ORDER_HISTORY", "reorder without history code")
    c.equal((await api.request("GET", "/api/me/preferences")).status_code, 401, "preferences require auth")
    c.equal((await api.request("POST", "/api/me/reorder", json={})).status_code, 401, "reorder requires auth")

    # Place one real order.
    add = await api.post("/api/cart/items", json={"dish_id": "D0001"}, token=token)
    c.equal(add.status_code, 200, "prep add D0001")
    prev = await api.post("/api/orders/preview", token=token)
    c.equal(prev.status_code, 200, "prep preview D0001")
    placed = await api.post("/api/orders", json={"confirmation_token": prev.json()["confirmation_token"]}, token=token)
    c.equal(placed.status_code, 200, "prep place D0001")
    order_id = placed.json().get("order_id", "")
    c.expect(bool(order_id), "order id created for preferences")

    prefs = (await api.get("/api/me/preferences", token)).json()
    c.equal(prefs.get("total_orders"), 1, "prefs total_orders 1")
    c.equal(prefs.get("last_order_id"), order_id, "prefs last_order_id")
    c.expect(bool(prefs.get("last_order_at")), "prefs last_order_at set")
    fav_rest = prefs.get("favorite_restaurant") or {}
    c.equal(fav_rest.get("id"), "R001", "favorite_restaurant id")
    c.equal(fav_rest.get("order_count"), 1, "favorite_restaurant order_count")
    fav_dish = prefs.get("favorite_dish") or {}
    c.equal(fav_dish.get("dish_id"), "D0001", "favorite_dish dish_id")
    c.equal(fav_dish.get("name"), dataset.dishes_by_id["D0001"]["name"], "favorite_dish name from dataset")
    c.equal(fav_dish.get("quantity"), 1, "favorite_dish quantity")
    c.equal(fav_dish.get("times_ordered"), 1, "favorite_dish times_ordered")
    usual = prefs.get("usual_items") or []
    c.equal([(u.get("dish_id"), u.get("quantity")) for u in usual], [("D0001", 1)], "usual_items rebuilt from history")

    # Reorder rebuilds the cart from latest non-cancelled order without placing.
    re = await api.post("/api/me/reorder", json={}, token=token)
    c.equal(re.status_code, 200, "reorder status")
    re_cart = re.json()
    c.equal(re_cart.get("restaurant", {}).get("id"), "R001", "reorder cart restaurant from history")
    c.equal([(i.get("dish_id"), i.get("quantity"), i.get("line_total")) for i in re_cart.get("items", [])], [("D0001", 1, price_d1)], "reorder cart items")
    c.equal(re_cart.get("pricing", {}).get("total"), price_d1, "reorder cart total from real price")
    c.equal(len((await api.get("/api/orders", token)).json().get("orders", [])), 1, "reorder does not place a new order")

    # Another user sees no history and cannot reorder someone else's order.
    other = await api.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    other_prefs = (await api.get("/api/me/preferences", other)).json()
    c.equal(other_prefs.get("total_orders"), 0, "isolated preferences total_orders 0")
    c.equal(other_prefs.get("usual_items"), [], "isolated preferences usual_items empty")
    other_re = await api.post("/api/me/reorder", json={}, token=other)
    c.equal(other_re.status_code, 404, "isolated reorder has no history")
    c.equal(other_re.json().get("error", {}).get("code"), "NO_ORDER_HISTORY", "isolated reorder code")

    # Active cart from another restaurant requires explicit replace_cart consent.
    add_other = await api.post("/api/cart/items", json={"dish_id": "D0027", "replace_cart": True}, token=token)
    c.equal(add_other.status_code, 200, "prep conflicting restaurant cart")
    c.equal(add_other.json().get("cart", {}).get("restaurant", {}).get("id"), "R002", "active cart moved to R002")
    conflict = await api.post("/api/me/reorder", json={}, token=token)
    c.equal(conflict.status_code, 409, "reorder conflict status")
    c.equal(conflict.json().get("error", {}).get("code"), "CART_RESTAURANT_CONFLICT", "reorder conflict code")
    still = (await api.get("/api/cart", token)).json()
    c.equal(still.get("restaurant", {}).get("id"), "R002", "conflicting reorder leaves active cart")
    c.equal(still.get("items", [{}])[0].get("dish_id"), "D0027", "conflicting reorder leaves R002 item")
    replaced = await api.post("/api/me/reorder", json={"replace_cart": True}, token=token)
    c.equal(replaced.status_code, 200, "reorder with replace_cart consent")
    c.equal(replaced.json().get("restaurant", {}).get("id"), "R001", "reorder replaces cart with history restaurant")
    c.equal([i.get("dish_id") for i in replaced.json().get("items", [])], ["D0001"], "reorder replaces items")

    # Reorder revalidates server-side policy and never mutates cart on failure.
    before_items = [(i["dish_id"], i["quantity"]) for i in (await api.get("/api/cart", token)).json()["items"]]
    await api.patch("/api/me", json={"budget": price_d1 - 1}, token=token)
    over = await api.post("/api/me/reorder", json={"replace_cart": True}, token=token)
    c.equal(over.status_code, 422, "reorder over budget rejected")
    c.equal(over.json().get("error", {}).get("code"), "BUDGET_EXCEEDED", "reorder over budget code")
    now_cart = (await api.get("/api/cart", token)).json()
    c.equal([(i["dish_id"], i["quantity"]) for i in now_cart.get("items", [])], before_items, "failed reorder keeps cart")
    c.equal(now_cart.get("pricing", {}).get("total"), price_d1, "failed reorder keeps total")

    await api.patch("/api/me", json={"budget": 5000, "diet": "jain"}, token=token)
    diet_block = await api.post("/api/me/reorder", json={"replace_cart": True}, token=token)
    c.equal(diet_block.status_code, 422, "reorder jain diet violation rejected")
    c.equal(diet_block.json().get("error", {}).get("code"), "DIET_VIOLATION", "reorder jain diet code")

    await api.patch("/api/me", json={"diet": "veg", "allergens": ["dairy"]}, token=token)
    allergen_block = await api.post("/api/me/reorder", json={"replace_cart": True}, token=token)
    c.equal(allergen_block.status_code, 422, "reorder unknown-allergen dish rejected")
    c.equal(allergen_block.json().get("error", {}).get("code"), "ALLERGEN_UNKNOWN", "reorder unknown-allergen code")

    await api.patch("/api/me", json={"allergens": ["kiwi"]}, token=token)
    custom_block = await api.post("/api/me/reorder", json={"replace_cart": True}, token=token)
    c.equal(custom_block.status_code, 422, "reorder custom allergen rejected")
    c.equal(custom_block.json().get("error", {}).get("code"), "ALLERGEN_UNVERIFIABLE", "reorder custom allergen code")
    c.equal((await api.get("/api/cart", token)).json().get("restaurant", {}).get("id"), "R001", "failed reorders keep cart intact")
    c.equal((await api.get("/api/cart", token)).json().get("pricing", {}).get("total"), price_d1, "failed reorders keep original item")

    # Extra identity field rejected on reorder.
    bad = await api.post("/api/me/reorder", json={"user_id": "someone-else"}, token=token)
    c.equal(bad.status_code, 422, "reorder rejects user_id input")

    # Cancelled orders are excluded from preference memory and reorder.
    await api.patch("/api/me", json={"allergens": [], "budget": 5000, "diet": "veg"}, token=token)
    cancel = await api.post(f"/api/orders/{order_id}/cancel", json={}, token=token)
    c.equal(cancel.status_code, 200, "cancel order for preference exclusion")
    c.equal(cancel.json().get("status"), "CANCELLED", "cancel status before preference check")
    prefs2 = (await api.get("/api/me/preferences", token)).json()
    c.equal(prefs2.get("total_orders"), 0, "cancelled orders excluded from total_orders")
    c.equal(prefs2.get("last_order_id"), None, "cancelled orders excluded from last_order_id")
    c.equal(prefs2.get("usual_items"), [], "cancelled orders excluded from usual_items")
    no_hist2 = await api.post("/api/me/reorder", json={}, token=token)
    c.equal(no_hist2.status_code, 404, "reorder after only order cancelled")
    c.equal(no_hist2.json().get("error", {}).get("code"), "NO_ORDER_HISTORY", "reorder after cancellation code")
    c.note("order_reused_for_prefs", order_id)


async def run(api: Api, dataset: Dataset) -> list:
    specs = [
        ("CONTRACT-INJECTION-01", "contract", "Prompt-injection restaurant data quarantined in REST + MCP", _injection_quarantine),
        ("CONTRACT-REVALIDATION-01", "contract", "Profile policy changes revalidate cart without silent deletion", _policy_revalidation),
        ("CONTRACT-PREFERENCES-01", "contract", "Preference memory + policy-validated reorder + isolation", _preferences_reorder),
    ]
    return [await run_case(api, dataset, cid, cat, name, fn) for cid, cat, name, fn in specs]
