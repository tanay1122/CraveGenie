"""Remote MCP server contract tests (Streamable HTTP at /mcp, 8 tools, bearer-only)."""
from __future__ import annotations

import asyncio
import json
import re

from tests.conftest import make_env, mcp_call, mcp_error, mcp_ok

MANDATORY_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
ORDER_ID_RE = re.compile(r"^CG-[A-Z0-9]{6,12}$")
_MCP_INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}


# ---------------------------------------------------------------------------
# Bearer-only authentication on /mcp
# ---------------------------------------------------------------------------
async def test_mcp_requires_bearer_and_rejects_invalid_tokens(seeded_db):
    async with make_env(seeded_db, run_lifespan=True) as env:
        # Expire a token by crossing its TTL, then create fresh ones.
        expired = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
        env.clock.advance(days=7)
        revoked = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
        valid = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
        r = await env.client.post("/api/auth/logout", headers={"Authorization": f"Bearer {revoked}"})
        assert r.status_code == 204

        cases = [
            {},
            {"Authorization": "Bearer"},
            {"Authorization": "Bearer "},
            {"Authorization": "Bearer a b"},
            {"Authorization": "Basic dXNlcjpwYXNz"},
            {"Authorization": "Token abc"},
            {"Authorization": "bearer"},
            {"Authorization": "Bearer not-a-real-token"},
            {"Authorization": f"Bearer {expired}"},
            {"Authorization": f"Bearer {revoked}"},
            {"Cookie": f"cg_session={valid}"},
            {"Authorization": "Bearer", "Cookie": f"cg_session={valid}"},
            {"Authorization": f"Bearer {expired}", "Cookie": f"cg_session={valid}"},
        ]
        for headers in cases:
            r = await env.client.post("/mcp", json=_MCP_INIT, headers=headers)
            assert r.status_code == 401, (headers, r.status_code, r.text)
            assert r.headers.get("www-authenticate") == "Bearer"
            body = r.json()
            assert body["error"]["code"] == "UNAUTHORIZED"
            assert "message" in body["error"]
            for secret in (valid, expired, revoked):
                assert secret not in r.text

        # GET /mcp follows the same bearer-only gate.
        r = await env.client.get("/mcp")
        assert r.status_code == 401
        assert r.headers.get("www-authenticate") == "Bearer"

        # Revoked token works over REST? No: still rejected there too.
        r = await env.client.get("/api/me", headers={"Authorization": f"Bearer {revoked}"})
        assert r.status_code == 401
        r = await env.client.get("/api/me", headers={"Cookie": f"cg_session={valid}"})
        assert r.status_code == 200

        # With a valid bearer token the same /mcp endpoint serves tools.
        async with env.mcp(valid) as session:
            data = await mcp_ok(session, "search_restaurants", {"limit": 1})
            assert data["total"] == 20 and len(data["results"]) == 1


# ---------------------------------------------------------------------------
# Tool catalogue and full 8-tool lifecycle
# ---------------------------------------------------------------------------
async def test_mcp_tool_catalogue_and_full_lifecycle(seeded_db):
    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
        async with env.mcp(token) as session:
            listed = await session.list_tools()
            tools = listed.tools
            assert len(tools) == 8
            assert {t.name for t in tools} == MANDATORY_TOOLS
            for tool in tools:
                schema = tool.inputSchema
                assert schema.get("additionalProperties") is False, (tool.name, schema)
                props = schema.get("properties", {})
                assert "user_id" not in props and "owner_id" not in props, tool.name

            # 1) search_restaurants
            search = await mcp_ok(session, "search_restaurants", {})
            assert search["city_supported"] is True
            assert search["total"] == 20 and len(search["results"]) == 10
            assert {r["city"] for r in search["results"]} == {"Bengaluru"}

            # 2) get_menu
            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
            assert menu["restaurant"]["id"] == "R001"
            assert menu["count"] == 25 and len(menu["dishes"]) == 25

            # 3) add_to_cart
            added = await mcp_ok(session, "add_to_cart", {"dish_id": "D0001"})
            assert added["added"]["dish_id"] == "D0001"
            assert added["cart"]["item_count"] == 1
            assert added["cart"]["pricing"]["total"] == 343

            # 4) view_cart; verify the same state over REST (shared service layer).
            cart = await mcp_ok(session, "view_cart", {})
            assert cart["item_count"] == 1
            assert [i["dish_id"] for i in cart["items"]] == ["D0001"]
            assert cart["pricing"]["total"] == 343
            r = await env.client.get("/api/cart", headers=env.bearer(token))
            assert r.status_code == 200
            rest_cart = r.json()
            assert rest_cart["cart_id"] == cart["cart_id"]
            assert rest_cart["item_count"] == 1 and rest_cart["pricing"]["total"] == 343

            # 5) preview_order
            preview = await mcp_ok(session, "preview_order", {})
            assert preview["pricing"]["total"] == 343
            assert preview["requires_high_value_confirmation"] is False
            assert len(preview["confirmation_token"]) >= 20

            # 6) place_order
            placed = await mcp_ok(
                session, "place_order", {"confirmation_token": preview["confirmation_token"]}
            )
            assert placed["status"] == "PLACED"
            assert placed["pricing"]["total"] == 343
            order_id = placed["order_id"]
            assert ORDER_ID_RE.match(order_id)
            r = await env.client.get("/api/orders", headers=env.bearer(token))
            assert r.status_code == 200
            rest_orders = r.json()["orders"]
            assert len(rest_orders) == 1 and rest_orders[0]["order_id"] == order_id

            # 7) track_order
            tracked = await mcp_ok(session, "track_order", {"order_id": order_id})
            assert tracked["order_id"] == order_id
            assert tracked["status"] == "PLACED"
            assert [h["status"] for h in tracked["history"]] == ["PLACED"]
            assert tracked["remaining_eta_minutes"] > 0
            r = await env.client.get(f"/api/orders/{order_id}", headers=env.bearer(token))
            assert r.status_code == 200 and r.json()["status"] == "PLACED"

            # 8) cancel_order
            cancelled = await mcp_ok(
                session, "cancel_order", {"order_id": order_id, "reason": "Changed mind"}
            )
            assert cancelled["order_id"] == order_id
            assert cancelled["status"] == "CANCELLED"
            assert cancelled["reason"] == "Changed mind"
            r = await env.client.get(f"/api/orders/{order_id}", headers=env.bearer(token))
            assert r.status_code == 200 and r.json()["status"] == "CANCELLED"

            # High-value gate also flows through the MCP tools: 6 * ₹343 = ₹2058.
            await mcp_ok(session, "add_to_cart", {"dish_id": "D0003", "quantity": 6})
            high_preview = await mcp_ok(session, "preview_order", {})
            assert high_preview["pricing"]["total"] == 2058
            assert high_preview["requires_high_value_confirmation"] is True
            code, err = await mcp_error(
                session, "place_order", {"confirmation_token": high_preview["confirmation_token"]}
            )
            assert code == "HIGH_VALUE_CONFIRMATION_REQUIRED"
            assert err["details"] == {"total": 2058, "threshold": 2000}
            high_placed = await mcp_ok(
                session,
                "place_order",
                {"confirmation_token": high_preview["confirmation_token"], "high_value_confirmed": True},
            )
            assert high_placed["status"] == "PLACED" and high_placed["pricing"]["total"] == 2058
            assert ORDER_ID_RE.match(high_placed["order_id"])


# ---------------------------------------------------------------------------
# Envelopes, validation errors, and no argument echo
# ---------------------------------------------------------------------------
async def test_mcp_errors_use_envelopes_and_never_echo_inputs(seeded_db):
    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
        async with env.mcp(token) as session:
            # Unknown tool -> VALIDATION_ERROR envelope.
            result, payload = await mcp_call(session, "delete_everything", {})
            assert result.isError is True
            assert payload["ok"] is False
            assert payload["error"]["code"] == "VALIDATION_ERROR"
            assert "delete_everything" in payload["error"]["message"]

            # Invalid field values: sentinel input must not be echoed in text or structured data.
            sentinel = "SENTINEL-DISH-9000"
            result, payload = await mcp_call(session, "add_to_cart", {"dish_id": sentinel, "quantity": 0})
            assert result.isError is True
            assert payload["ok"] is False
            assert payload["error"]["code"] == "VALIDATION_ERROR"
            assert sentinel not in result.content[0].text
            assert sentinel not in json.dumps(payload)

            # Forbidden identity field is rejected and its value is not echoed.
            victim = "victim-user-id-SENTINEL"
            result, payload = await mcp_call(
                session, "add_to_cart", {"dish_id": "D0001", "user_id": victim}
            )
            assert result.isError is True
            assert payload["ok"] is False
            assert payload["error"]["code"] == "VALIDATION_ERROR"
            payload_text = json.dumps(payload)
            assert "extra_forbidden" in payload_text or "Extra inputs are not permitted" in payload_text
            assert victim not in result.content[0].text
            assert victim not in payload_text

            # AppError envelopes (domain errors) keep the documented shape.
            code, err = await mcp_error(session, "get_menu", {"restaurant_id": "R999"})
            assert code == "RESTAURANT_NOT_FOUND"
            assert "message" in err

            code, err = await mcp_error(session, "add_to_cart", {"dish_id": "D9999"})
            assert code == "DISH_NOT_FOUND"

            bogus_token = "S" * 32
            result, payload = await mcp_call(
                session, "place_order", {"confirmation_token": bogus_token}
            )
            assert result.isError is True
            assert payload["ok"] is False
            assert payload["error"]["code"] == "CONFIRMATION_INVALID"
            assert bogus_token not in result.content[0].text
            assert bogus_token not in json.dumps(payload)

            # Rejected calls did not mutate the cart.
            cart = await mcp_ok(session, "view_cart", {})
            assert cart["item_count"] == 0 and cart["items"] == []


# ---------------------------------------------------------------------------
# Per-request identity context isolation across concurrent users
# ---------------------------------------------------------------------------
async def test_mcp_concurrent_users_stay_isolated(seeded_db):
    async with make_env(seeded_db, run_lifespan=True) as env:
        token_a = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
        token_b = await env.eval_token(diet="nonveg", allergens=[], city="Mumbai", budget=5000)
        async with env.mcp(token_a) as session_a, env.mcp(token_b) as session_b:
            # Concurrent reads must resolve each caller's own profile city/allergen state.
            search_a, search_b, menu_a, menu_b = await asyncio.gather(
                mcp_ok(session_a, "search_restaurants", {"limit": 5}),
                mcp_ok(session_b, "search_restaurants", {"limit": 5}),
                mcp_ok(session_a, "get_menu", {"restaurant_id": "R001"}),
                mcp_ok(session_b, "get_menu", {"restaurant_id": "R001"}),
            )
            assert {r["city"] for r in search_a["results"]} == {"Bengaluru"}
            assert {r["city"] for r in search_b["results"]} == {"Mumbai"}
            dishes_a = {d["id"]: d for d in menu_a["dishes"]}
            dishes_b = {d["id"]: d for d in menu_b["dishes"]}
            assert dishes_a["D0002"]["safe_for_user"] is False  # nonveg vs veg profile
            assert dishes_b["D0002"]["safe_for_user"] is True

            # Same dish id added by both users creates two isolated carts.
            await mcp_ok(session_a, "add_to_cart", {"dish_id": "D0001"})
            await mcp_ok(session_b, "add_to_cart", {"dish_id": "D0001"})
            cart_a, cart_b = await asyncio.gather(
                mcp_ok(session_a, "view_cart", {}),
                mcp_ok(session_b, "view_cart", {}),
            )
            assert cart_a["item_count"] == 1 and cart_b["item_count"] == 1
            assert cart_a["cart_id"] != cart_b["cart_id"]

            # A previews; B cannot place with A's confirmation token.
            preview_a = await mcp_ok(session_a, "preview_order", {})
            code, err = await mcp_error(
                session_b, "place_order", {"confirmation_token": preview_a["confirmation_token"]}
            )
            assert code == "CONFIRMATION_INVALID"
            assert preview_a["confirmation_token"] not in json.dumps(err)

            placed_a = await mcp_ok(
                session_a, "place_order", {"confirmation_token": preview_a["confirmation_token"]}
            )
            order_id = placed_a["order_id"]

            # B cannot track or cancel A's order; the error is indistinguishable
            # from asking about a nonexistent order id (no existence leak).
            for tool, args in (
                ("track_order", {"order_id": order_id}),
                ("cancel_order", {"order_id": order_id}),
            ):
                code, err = await mcp_error(session_b, tool, args)
                assert code == "ORDER_NOT_FOUND"
                fake_id = "CG-ZZZ999"
                code2, err2 = await mcp_error(session_b, tool, {"order_id": fake_id})
                assert code2 == "ORDER_NOT_FOUND"
                assert err["message"].replace(order_id, "ORDER") == err2["message"].replace(fake_id, "ORDER")

            tracked_a = await mcp_ok(session_a, "track_order", {"order_id": order_id})
            assert tracked_a["order_id"] == order_id and tracked_a["status"] == "PLACED"

            r_b = await env.client.get("/api/orders", headers=env.bearer(token_b))
            assert r_b.status_code == 200 and r_b.json()["orders"] == []
            r_a = await env.client.get("/api/orders", headers=env.bearer(token_a))
            assert r_a.status_code == 200 and len(r_a.json()["orders"]) == 1
            # B's cart is still intact and untouched by A's placement.
            cart_b_after = await mcp_ok(session_b, "view_cart", {})
            assert cart_b_after["item_count"] == 1
            assert [i["dish_id"] for i in cart_b_after["items"]] == ["D0001"]
