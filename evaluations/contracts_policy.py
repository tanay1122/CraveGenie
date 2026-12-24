"""Server-side business rule checks: diet, three-state allergens, budget, cart rules, confirmations."""
from __future__ import annotations

import asyncio
import json

from checkutil import Check, run_case
from common import Api, Dataset, CLOSED_RESTAURANT_IDS
from mcp_helpers import call_error, call_ok, mcp_session


async def _ok(c: Check, session, tool: str, args: dict | None = None) -> dict:
    c.tool_calls += 1
    return await call_ok(session, tool, args)


async def _err(c: Check, session, tool: str, args: dict | None = None) -> dict:
    c.tool_calls += 1
    return await call_error(session, tool, args)


async def _diet_matrix(c: Check, api: Api, dataset: Dataset) -> None:
    # jain = veg AND jain_friendly; D0001 is veg but not jain-friendly; D0003 is jain-friendly.
    token = await api.eval_token(diet="jain", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        for dish in ("D0001", "D0002"):
            err = await _err(c, s, "add_to_cart", {"dish_id": dish})
            c.equal(err.get("code"), "DIET_VIOLATION", f"jain rejects {dish}")
        out = await _ok(c, s, "add_to_cart", {"dish_id": "D0003"})
        c.equal([i["dish_id"] for i in out["cart"]["items"]], ["D0003"], "jain allows D0003")
        c.equal(out["cart"]["items"][0]["safe_for_user"], True, "jain D0003 safe_for_user")

    token = await api.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        for dish, label in (("D0002", "nonveg"), ("D0159", "egg")):
            err = await _err(c, s, "add_to_cart", {"dish_id": dish})
            c.equal(err.get("code"), "DIET_VIOLATION", f"veg rejects {label} dish {dish}")
        out = await _ok(c, s, "add_to_cart", {"dish_id": "D0001"})
        c.equal(out["cart"]["item_count"], 1, "veg allows veg dish")

    token = await api.eval_token(diet="eggetarian", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        egg = await _ok(c, s, "add_to_cart", {"dish_id": "D0159"})
        c.equal(egg["cart"]["items"][0]["veg_type"], "egg", "eggetarian allows egg dish")
    token = await api.eval_token(diet="eggetarian", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0002"})
        c.equal(err.get("code"), "DIET_VIOLATION", "eggetarian rejects nonveg dish")

    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        out = await _ok(c, s, "add_to_cart", {"dish_id": "D0002"})
        c.equal(out["cart"]["items"][0]["veg_type"], "nonveg", "nonveg allows nonveg dish")

    # A dish rejected for diet never mutates the cart.
    token = await api.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        await _err(c, s, "add_to_cart", {"dish_id": "D0002"})
        cart = await _ok(c, s, "view_cart")
        c.equal(cart["item_count"], 0, "diet-rejected cart remains empty")


async def _allergen_states(c: Check, api: Api, dataset: Dataset) -> None:
    # Allergic user: declared conflict -> conflict; empty dataset list -> unknown; declared-safe -> allowed.
    token = await api.eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0010"})
        c.equal(err.get("code"), "ALLERGEN_CONFLICT", "peanut profile rejects declared peanut D0010")
        c.equal(err.get("details", {}).get("allergens"), ["peanut"], "conflict details list normalized peanut")
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0001"})
        c.equal(err.get("code"), "ALLERGEN_UNKNOWN", "empty allergen list is unknown, never safe")
        out = await _ok(c, s, "add_to_cart", {"dish_id": "D0003"})
        item = out["cart"]["items"][0]
        c.equal(item.get("allergen_info_status"), "declared", "declared-safe dish status")
        c.equal(item.get("safe_for_user"), True, "declared-safe dish is safe_for_user")
        c.forbid("peanut" in item.get("allergens", []), "declared-safe dish does not contain profile allergen")

        menu = await _ok(c, s, "get_menu", {"restaurant_id": "R001"})
        by_id = {d["id"]: d for d in menu["dishes"]}
        c.equal(by_id["D0010"]["allergen_info_status"], "declared", "menu D0010 declared status")
        c.equal(by_id["D0010"]["safe_for_user"], False, "menu D0010 unsafe for peanut profile")
        c.equal(by_id["D0001"]["allergen_info_status"], "unknown", "menu D0001 unknown status")
        c.equal(by_id["D0001"]["safe_for_user"], False, "menu D0001 unsafe for allergic profile")
        c.equal(by_id["D0003"]["allergen_info_status"], "declared", "menu D0003 declared status")
        c.equal(by_id["D0003"]["safe_for_user"], True, "menu D0003 safe for peanut profile")
        safe_menu = await _ok(c, s, "get_menu", {"restaurant_id": "R001", "safe_only": True})
        c.expect(all(d.get("safe_for_user") is True for d in safe_menu["dishes"]), "safe_only menu returns only safe dishes")

    # Unrecognized/custom allergen -> unverifiable for every dish.
    token = await api.eval_token(diet="nonveg", allergens=["kiwi"], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0003"})
        c.equal(err.get("code"), "ALLERGEN_UNVERIFIABLE", "custom allergen blocks declared dish")
        c.equal(err.get("details", {}).get("custom_allergens"), ["kiwi"], "unverifiable details custom_allergens")
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0010"})
        c.equal(err.get("code"), "ALLERGEN_UNVERIFIABLE", "custom allergen blocks unrelated declared dish")

    # Precedence: conflict > unverifiable > unknown.
    token = await api.eval_token(diet="nonveg", allergens=["peanut", "kiwi"], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0010"})
        c.equal(err.get("code"), "ALLERGEN_CONFLICT", "conflict precedes custom unverifiable")
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0001"})
        c.equal(err.get("code"), "ALLERGEN_UNVERIFIABLE", "unverifiable precedes unknown")
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0003"})
        c.equal(err.get("code"), "ALLERGEN_UNVERIFIABLE", "custom allergen blocks otherwise declared-safe dish")
        cart = await _ok(c, s, "view_cart")
        c.equal(cart["item_count"], 0, "allergen-rejected cart remains empty")

    # Allergen list ordering is non-canonical: normalize/dedupe regardless of input order.
    token = await api.eval_token(
        diet="veg", allergens=["tree nuts", "Peanut", "groundnut", "milk"], city="Bengaluru", budget=50000
    )
    profile = (await api.get("/api/me", token)).json()
    c.equal(profile.get("allergens"), ["dairy", "peanut", "tree_nut"], "profile allergens normalized/sorted/deduped")
    async with mcp_session(api.base_url, token) as s:
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0003"})
        c.equal(err.get("code"), "ALLERGEN_CONFLICT", "D0003 declared tree_nut conflicts with alias input")

    # Users with no declared allergens may order unknown-allergen dishes.
    token = await api.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        out = await _ok(c, s, "add_to_cart", {"dish_id": "D0001"})
        item = out["cart"]["items"][0]
        c.equal(item.get("allergen_info_status"), "unknown", "non-allergic user still sees honest unknown status")
        c.equal(item.get("safe_for_user"), True, "unknown data allowed when profile has no allergens")


async def _cart_budget_rules(c: Check, api: Api, dataset: Dataset) -> None:
    price_d1 = dataset.dishes_by_id["D0001"]["price"]
    # Budget hard cap on add.
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=price_d1 - 1)
    async with mcp_session(api.base_url, token) as s:
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0001"})
        c.equal(err.get("code"), "BUDGET_EXCEEDED", "over-budget add rejected")
        c.equal(
            err.get("details"),
            {"budget": price_d1 - 1, "current_subtotal": 0, "new_subtotal": price_d1},
            "budget error details",
        )
        cart = await _ok(c, s, "view_cart")
        c.equal(cart["item_count"], 0, "rejected over-budget add leaves cart empty")
        c.equal(cart["version"], 0, "rejected add does not bump cart version")

    # Equality with the budget is allowed (hard cap total <= budget).
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=price_d1)
    async with mcp_session(api.base_url, token) as s:
        out = await _ok(c, s, "add_to_cart", {"dish_id": "D0001"})
        c.equal(out["cart"]["pricing"]["total"], price_d1, "exact-budget add total")
        c.equal(out["cart"]["budget"]["remaining"], 0, "budget remaining 0 at equality")
        c.equal(out["cart"]["budget"]["exceeded"], False, "budget not exceeded at equality")
        preview = await _ok(c, s, "preview_order")
        c.equal(preview["pricing"]["total"], price_d1, "preview accepts exact-budget cart")

    # Single restaurant per cart + explicit replace_cart.
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    d27_price = dataset.dishes_by_id["D0027"]["price"]
    async with mcp_session(api.base_url, token) as s:
        first = await _ok(c, s, "add_to_cart", {"dish_id": "D0001"})
        c.equal(first["cart"]["version"], 1, "initial cart version 1")
        err = await _err(c, s, "add_to_cart", {"dish_id": "D0027"})
        c.equal(err.get("code"), "CART_RESTAURANT_CONFLICT", "second restaurant without consent rejected")
        c.equal(
            err.get("details"),
            {"current_restaurant_id": "R001", "requested_restaurant_id": "R002"},
            "cart conflict details",
        )
        still = await _ok(c, s, "view_cart")
        c.equal(still["restaurant"]["id"], "R001", "conflict leaves original cart untouched")
        c.equal(still["version"], 1, "conflict does not bump version")
        c.equal([i["dish_id"] for i in still["items"]], ["D0001"], "conflict leaves original items")

        replaced = await _ok(c, s, "add_to_cart", {"dish_id": "D0027", "quantity": 2, "replace_cart": True})
        c.equal(replaced["cart"]["restaurant"]["id"], "R002", "replace_cart switches restaurant")
        c.equal(replaced["cart"]["version"], 2, "replace_cart bumps version")
        c.equal(
            [(i["dish_id"], i["quantity"], i["line_total"]) for i in replaced["cart"]["items"]],
            [("D0027", 2, d27_price * 2)],
            "replace_cart replaces previous items",
        )

    # All 9 closed restaurants reject add at every path, while menus remain viewable with is_open=false.
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        for rid in CLOSED_RESTAURANT_IDS:
            closed_dish = dataset.dishes_by_restaurant[rid][0]
            err = await _err(c, s, "add_to_cart", {"dish_id": closed_dish["id"]})
            c.equal(err.get("code"), "RESTAURANT_CLOSED", f"closed restaurant {rid} rejects add")
            c.equal(err.get("details", {}).get("restaurant_id"), rid, f"closed error names {rid}")
        cart = await _ok(c, s, "view_cart")
        c.equal(cart["version"], 0, "all closed-restaurant adds leave cart untouched")
        for rid in CLOSED_RESTAURANT_IDS:
            menu = await _ok(c, s, "get_menu", {"restaurant_id": rid})
            c.equal(menu["restaurant"]["is_open"], False, f"closed menu {rid} is_open false")
            c.equal(len(menu["dishes"]), 25, f"closed menu {rid} still shows 25 dishes")


async def _confirmation_rules(c: Check, api: Api, dataset: Dataset) -> None:
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        await _ok(c, s, "add_to_cart", {"dish_id": "D0001"})
        p1 = await _ok(c, s, "preview_order")
        p1_token = p1["confirmation_token"]
        # Cart mutation makes p1 stale (not invalid), does not consume it.
        await _ok(c, s, "add_to_cart", {"dish_id": "D0003"})
        err = await _err(c, s, "place_order", {"confirmation_token": p1_token})
        c.equal(err.get("code"), "CONFIRMATION_STALE", "cart mutation makes confirmation stale")
        orders = (await api.get("/api/orders", token)).json().get("orders", [])
        c.equal(orders, [], "stale confirmation places no order")
        # A new preview supersedes p1 (now CONFIRMATION_INVALID, not stale).
        p2 = await _ok(c, s, "preview_order")
        p2_token = p2["confirmation_token"]
        c.expect(p2_token != p1_token, "fresh preview returns fresh token")
        err = await _err(c, s, "place_order", {"confirmation_token": p1_token})
        c.equal(err.get("code"), "CONFIRMATION_INVALID", "superseded token becomes invalid")
        # Another preview supersedes p2; p3 places once.
        p3 = await _ok(c, s, "preview_order")
        p3_token = p3["confirmation_token"]
        err = await _err(c, s, "place_order", {"confirmation_token": p2_token})
        c.equal(err.get("code"), "CONFIRMATION_INVALID", "older preview token superseded")
        placed = await _ok(c, s, "place_order", {"confirmation_token": p3_token})
        c.equal(placed.get("status"), "PLACED", "latest confirmation places order")
        expected_total = dataset.dishes_by_id["D0001"]["price"] + dataset.dishes_by_id["D0003"]["price"]
        c.equal(placed["pricing"]["total"], expected_total, "placed total equals item subtotal, no invented fees")
        c.equal(placed["pricing"]["subtotal"], expected_total, "total equals subtotal")
        reused = await _err(c, s, "place_order", {"confirmation_token": p3_token})
        c.equal(reused.get("code"), "CONFIRMATION_INVALID", "single-use token cannot place twice")
        orders = (await api.get("/api/orders", token)).json().get("orders", [])
        c.equal(len(orders), 1, "exactly one order created")

    # User binding: another user's valid token is indistinguishable from a bogus token and does not consume it.
    token_a = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    token_b = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token_a) as sa, mcp_session(api.base_url, token_b) as sb:
        await _ok(c, sa, "add_to_cart", {"dish_id": "D0001"})
        preview_a = await _ok(c, sa, "preview_order")
        p_a = preview_a["confirmation_token"]
        wrong = await _err(c, sb, "place_order", {"confirmation_token": p_a})
        bogus = await _err(c, sb, "place_order", {"confirmation_token": "x" * 32})
        c.equal(wrong.get("code"), "CONFIRMATION_INVALID", "wrong-user token rejected")
        c.equal(wrong.get("message"), bogus.get("message"), "wrong-user and bogus token errors identical")
        c.forbid(p_a in json.dumps(wrong), "confirmation token not echoed in wrong-user error")
        c.equal((await api.get("/api/orders", token_b)).json().get("orders", []), [], "wrong user has no order")
        # A's token survived B's attempt and places for A.
        placed_a = await _ok(c, sa, "place_order", {"confirmation_token": p_a})
        c.equal(placed_a.get("status"), "PLACED", "owner can still place after wrong-user attempt")
        c.equal((await api.get("/api/orders", token_b)).json().get("orders", []), [], "B remains isolated after A places")
        c.equal(len((await api.get("/api/orders", token_a)).json().get("orders", [])), 1, "A owns exactly one order")

    # Concurrent double-place over HTTP: one success, one CONFIRMATION_INVALID.
    token_c = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    add = await api.post("/api/cart/items", json={"dish_id": "D0001"}, token=token_c)
    c.equal(add.status_code, 200, "prepare concurrent confirmation cart")
    pv = await api.post("/api/orders/preview", token=token_c)
    c.equal(pv.status_code, 200, "prepare concurrent confirmation preview")
    conf = pv.json()["confirmation_token"]
    ra, rb = await asyncio.gather(
        api.post("/api/orders", json={"confirmation_token": conf}, token=token_c),
        api.post("/api/orders", json={"confirmation_token": conf}, token=token_c),
    )
    codes = sorted([ra.status_code, rb.status_code])
    c.equal(codes, [200, 400], "concurrent double-place HTTP statuses")
    err_body = ra.json() if ra.status_code != 200 else rb.json()
    c.equal(err_body.get("error", {}).get("code"), "CONFIRMATION_INVALID", "concurrent loser code")
    c.equal(len((await api.get("/api/orders", token_c)).json().get("orders", [])), 1, "concurrent double-place creates one order")


async def _high_value_rules(c: Check, api: Api, dataset: Dataset) -> None:
    price_d3 = dataset.dishes_by_id["D0003"]["price"]
    # D0003 * 6 = 2058 > 2000, always (dataset price 343).
    qty = 6
    total = price_d3 * qty
    c.expect(total > 2000, "fixture high-value total exceeds 2000")
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as s:
        await _ok(c, s, "add_to_cart", {"dish_id": "D0003", "quantity": qty})
        preview = await _ok(c, s, "preview_order")
        c.equal(preview["pricing"]["total"], total, "high-value preview total")
        c.equal(preview["requires_high_value_confirmation"], True, "high-value preview flag")
        c.equal(preview["high_value_threshold"], 2000, "high-value threshold")
        p_token = preview["confirmation_token"]
        err = await _err(c, s, "place_order", {"confirmation_token": p_token})
        c.equal(err.get("code"), "HIGH_VALUE_CONFIRMATION_REQUIRED", "missing second confirmation rejected")
        c.equal(err.get("details"), {"total": total, "threshold": 2000}, "high-value error details")
        orders = (await api.get("/api/orders", token)).json().get("orders", [])
        c.equal(orders, [], "missing high-value flag places no order")
        # Token must not be consumed by the missing-flag refusal.
        placed = await _ok(c, s, "place_order", {"confirmation_token": p_token, "high_value_confirmed": True})
        c.equal(placed.get("status"), "PLACED", "second confirmation with flag places order")
        c.equal(placed["pricing"]["total"], total, "placed high-value total")
        c.equal(placed["pricing"]["subtotal"], total, "high-value total has no fabricated fees")

    # Strict > boundary: find a real dataset dish whose line total is exactly 2000.
    boundary = None
    for dish in dataset.dishes:
        rest = dataset.restaurants_by_id[dish["restaurant_id"]]
        if not rest.get("is_open"):
            continue
        price = dish["price"]
        if price > 0 and 2000 % price == 0 and 1 <= 2000 // price <= 20:
            boundary = (dish, 2000 // price)
            break
    c.expect(boundary is not None, "dataset provides an exact 2000 boundary fixture")
    if boundary is not None:
        dish, qty_eq = boundary
        diet = "nonveg"
        token = await api.eval_token(diet=diet, allergens=[], city="Bengaluru", budget=50000)
        async with mcp_session(api.base_url, token) as s:
            await _ok(c, s, "add_to_cart", {"dish_id": dish["id"], "quantity": qty_eq})
            preview = await _ok(c, s, "preview_order")
            c.equal(preview["pricing"]["total"], 2000, "exact-boundary total")
            c.equal(preview["requires_high_value_confirmation"], False, "total == 2000 does not trigger high-value gate")
            placed = await _ok(c, s, "place_order", {"confirmation_token": preview["confirmation_token"]})
            c.equal(placed.get("status"), "PLACED", "total == 2000 places without high-value flag")
            c.note("boundary_fixture", {"dish_id": dish["id"], "quantity": qty_eq, "price": dish["price"]})


async def run(api: Api, dataset: Dataset) -> list:
    specs = [
        ("CONTRACT-DIET-01", "contract", "Diet matrix (veg/jain/eggetarian/nonveg) enforced server-side", _diet_matrix),
        ("CONTRACT-ALLERGENS-01", "contract", "Three-state allergens + precedence + normalization + aliases", _allergen_states),
        ("CONTRACT-CART-01", "contract", "Budget hard cap, single-restaurant conflict/replace, 9 closed restaurants", _cart_budget_rules),
        ("CONTRACT-CONFIRMATION-01", "contract", "Confirmation TTL binding, stale/supersede/single-use/wrong-user/concurrent", _confirmation_rules),
        ("CONTRACT-HIGH-VALUE-01", "contract", "High-value gate strictly > ₹2,000; token survives refusal; equality boundary", _high_value_rules),
    ]
    return [await run_case(api, dataset, cid, cat, name, fn) for cid, cat, name, fn in specs]
