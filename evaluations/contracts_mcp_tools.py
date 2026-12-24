"""MCP tool catalogue, Streamable HTTP tool envelopes, validation, and full lifecycle."""
from __future__ import annotations

import json
import re

from checkutil import Check, run_case
from common import Api, Dataset
from mcp_helpers import call_error, call_ok, mcp_session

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


async def _ok(c: Check, session, name: str, arguments: dict | None = None) -> dict:
    c.tool_calls += 1
    return await call_ok(session, name, arguments)


async def _err(c: Check, session, name: str, arguments: dict | None = None) -> dict:
    c.tool_calls += 1
    return await call_error(session, name, arguments)


def _check_envelope(c: Check, envelope: dict, label: str) -> None:
    c.equal(set(envelope), {"ok", "data"}, f"{label} ok envelope keys")
    c.equal(envelope.get("ok"), True, f"{label} ok flag")


async def _catalogue_lifecycle(c: Check, api: Api, dataset: Dataset) -> None:
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as session:
        listed = await session.list_tools()
        tools = {t.name: t for t in listed.tools}
        c.equal(set(tools), MANDATORY_TOOLS, "MCP tool catalogue")
        c.equal(len(listed.tools), 8, "exactly 8 mandatory tools")
        for name, tool in tools.items():
            schema = tool.inputSchema
            c.equal(schema.get("additionalProperties"), False, f"{name} schema additionalProperties:false")
            props = schema.get("properties", {})
            c.failures.extend(
                [f"{name} exposes identity argument {k}" for k in ("user_id", "owner_id") if k in props]
            )
            c.expect(isinstance(tool.description, str) and len(tool.description) > 10, f"{name} has description")
        c.expect("dish_id" in tools["add_to_cart"].inputSchema.get("required", []), "add_to_cart requires dish_id")
        c.expect("restaurant_id" in tools["get_menu"].inputSchema.get("required", []), "get_menu requires restaurant_id")
        c.expect("confirmation_token" in tools["place_order"].inputSchema.get("required", []), "place_order requires confirmation_token")
        c.expect("order_id" in tools["track_order"].inputSchema.get("required", []), "track_order requires order_id")
        c.expect("order_id" in tools["cancel_order"].inputSchema.get("required", []), "cancel_order requires order_id")

        # 1) search_restaurants
        search = await _ok(c, session, "search_restaurants", {"limit": 25})
        _check_envelope(c, {"ok": True, "data": search}, "search_restaurants")
        c.equal(search.get("total"), 20, "Bengaluru restaurant total")
        c.equal(len(search.get("results", [])), 20, "Bengaluru results length")
        c.expect(all(r.get("city") == "Bengaluru" for r in search.get("results", [])), "search scoped to profile city")

        # 2) get_menu
        menu = await _ok(c, session, "get_menu", {"restaurant_id": "R001"})
        c.equal(len(menu.get("dishes", [])), 25, "R001 dish count")
        c.equal(menu.get("count"), 25, "R001 count field")
        rest = menu.get("restaurant", {})
        c.equal(rest.get("id"), "R001", "menu restaurant id")
        c.equal(rest.get("description"), "South Indian restaurant in Bengaluru", "public description built from structured fields")

        # 3) add_to_cart
        added = await _ok(c, session, "add_to_cart", {"dish_id": "D0001"})
        c.equal(added.get("added", {}).get("dish_id"), "D0001", "added dish id")
        c.equal(added.get("cart", {}).get("item_count"), 1, "cart item count after add")
        c.equal(added.get("cart", {}).get("pricing", {}).get("total"), 343, "cart total after add")

        # 4) view_cart
        cart = await _ok(c, session, "view_cart", {})
        _check_envelope(c, {"ok": True, "data": cart}, "view_cart")
        c.equal([i.get("dish_id") for i in cart.get("items", [])], ["D0001"], "view_cart items")
        c.equal(cart.get("pricing", {}).get("total"), 343, "view_cart total")
        rest_cart = (await api.get("/api/cart", token)).json()
        c.equal(rest_cart.get("cart_id"), cart.get("cart_id"), "REST and MCP share the same cart")

        # 5) preview_order
        preview = await _ok(c, session, "preview_order", {})
        c.equal(preview.get("pricing", {}).get("total"), 343, "preview total")
        c.equal(preview.get("requires_high_value_confirmation"), False, "preview high-value flag")
        c.equal(preview.get("high_value_threshold"), 2000, "high-value threshold")
        c.equal(preview.get("expires_in_seconds"), 600, "confirmation TTL 10 minutes")
        conf_token = preview.get("confirmation_token", "")
        c.expect(isinstance(conf_token, str) and conf_token.startswith("cfm_") and len(conf_token) >= 40, "preview returns 256-bit confirmation token")
        c.equal(preview.get("eta", {}).get("user_location"), "city_centroid", "ETA location source without profile coords")

        # 6) place_order
        placed = await _ok(c, session, "place_order", {"confirmation_token": conf_token})
        c.equal(placed.get("status"), "PLACED", "placed order initial status")
        c.equal(placed.get("pricing", {}).get("total"), 343, "placed total equals subtotal")
        order_id = placed.get("order_id", "")
        c.expect(bool(ORDER_ID_RE.match(order_id)), "placed order id format")
        c.expect(conf_token not in json.dumps(placed), "confirmation token not echoed on placement")

        # 7) track_order
        tracked = await _ok(c, session, "track_order", {"order_id": order_id})
        c.equal(tracked.get("status"), "PLACED", "tracked status")
        c.equal([h.get("status") for h in tracked.get("history", [])], ["PLACED"], "placement history")
        c.expect(isinstance(tracked.get("remaining_eta_minutes"), int) and tracked["remaining_eta_minutes"] > 0, "remaining ETA > 0")

        # 8) cancel_order
        cancelled = await _ok(c, session, "cancel_order", {"order_id": order_id, "reason": "Changed mind"})
        c.equal(cancelled.get("status"), "CANCELLED", "cancelled status")
        c.equal(cancelled.get("reason"), "Changed mind", "cancel reason")
        after = await _ok(c, session, "track_order", {"order_id": order_id})
        c.equal(after.get("status"), "CANCELLED", "tracked terminal cancelled")
        c.equal([h.get("status") for h in after.get("history", [])], ["PLACED", "CANCELLED"], "cancel history timeline")
        c.equal(after.get("can_cancel"), False, "terminal order cannot cancel")

        # Single-use token: reuse and bogus tokens yield the identical generic error.
        reused = await _err(c, session, "place_order", {"confirmation_token": conf_token})
        bogus_value = "cfm_" + "Z" * 40
        bogus = await _err(c, session, "place_order", {"confirmation_token": bogus_value})
        c.equal(reused.get("code"), "CONFIRMATION_INVALID", "reused confirmation code")
        c.equal(bogus.get("code"), "CONFIRMATION_INVALID", "bogus confirmation code")
        c.equal(reused.get("message"), bogus.get("message"), "used/bogus confirmation errors indistinguishable")
        c.forbid(conf_token in json.dumps(reused) or bogus_value in json.dumps(bogus), "confirmation token values not echoed")

        orders = (await api.get("/api/orders", token)).json().get("orders", [])
        c.equal(len(orders), 1, "order count via REST after lifecycle")
        c.equal(orders[0].get("status"), "CANCELLED", "order status reflected in REST")
        c.note("order_flow", "search>menu>add>view>preview>place>track>cancel")


async def _validation_envelopes(c: Check, api: Api, dataset: Dataset) -> None:
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    async with mcp_session(api.base_url, token) as session:
        sentinel = "SENTINEL-UNIQUE-9000"
        # Unknown tool.
        c.tool_calls += 1
        is_error, envelope = await _raw_call(session, "delete_everything", {"sentinel": sentinel})
        c.equal(is_error, True, "unknown tool isError")
        c.equal(envelope.get("ok"), False, "unknown tool ok=false")
        c.equal(set(envelope), {"ok", "error"}, "error envelope top-level keys")
        c.equal(envelope.get("error", {}).get("code"), "VALIDATION_ERROR", "unknown tool code")
        c.expect("delete_everything" in envelope.get("error", {}).get("message", ""), "unknown tool named in error")
        c.forbid(sentinel in json.dumps(envelope), "unknown tool sentinel argument echoed")

        # Invalid tool arguments never echo submitted sentinel values.
        raw = await _raw_call(session, "add_to_cart", {"dish_id": sentinel, "quantity": 0})
        c.tool_calls += 1
        c.equal(raw[0], True, "invalid add args isError")
        c.equal(raw[1].get("error", {}).get("code"), "VALIDATION_ERROR", "invalid add args code")
        c.forbid(sentinel in json.dumps(raw[1]), "invalid dish sentinel echoed")

        # Extra identity field is rejected and not echoed.
        victim = "victim-user-id-SENTINEL"
        raw = await _raw_call(session, "add_to_cart", {"dish_id": "D0001", "user_id": victim})
        c.tool_calls += 1
        c.equal(raw[1].get("error", {}).get("code"), "VALIDATION_ERROR", "identity field rejected")
        c.forbid(victim in json.dumps(raw[1]), "victim identity value echoed")

        # Quantity outside schema limits.
        for qty in (0, 21, -1):
            raw = await _raw_call(session, "add_to_cart", {"dish_id": "D0001", "quantity": qty})
            c.tool_calls += 1
            c.equal(raw[1].get("error", {}).get("code"), "VALIDATION_ERROR", f"quantity {qty!r} rejected")

        # Required fields / malformed IDs.
        for tool, args in (
            ("get_menu", {}),
            ("get_menu", {"restaurant_id": "not-an-id"}),
            ("track_order", {"order_id": "bad"}),
            ("cancel_order", {"order_id": 123}),
            ("place_order", {"confirmation_token": 123}),
        ):
            err = await _err(c, session, tool, args)
            c.equal(err.get("code"), "VALIDATION_ERROR", f"{tool} {args} validation error")

        # Domain errors use ok=false envelopes.
        err = await _err(c, session, "get_menu", {"restaurant_id": "R999"})
        c.equal(err.get("code"), "RESTAURANT_NOT_FOUND", "unknown restaurant code")
        err = await _err(c, session, "add_to_cart", {"dish_id": "D9999"})
        c.equal(err.get("code"), "DISH_NOT_FOUND", "unknown dish code")
        bogus_token = "S" * 32
        err = await _err(c, session, "place_order", {"confirmation_token": bogus_token})
        c.equal(err.get("code"), "CONFIRMATION_INVALID", "bogus confirmation code")
        c.forbid(bogus_token in json.dumps(err), "bogus confirmation token not echoed")
        err = await _err(c, session, "cancel_order", {"order_id": "CG-ZZZ999"})
        c.equal(err.get("code"), "ORDER_NOT_FOUND", "foreign/unknown order cancel code")
        err = await _err(c, session, "track_order", {"order_id": "CG-ZZZ999"})
        c.equal(err.get("code"), "ORDER_NOT_FOUND", "foreign/unknown order track code")

        # Rejected calls never mutate the cart.
        cart = await _ok(c, session, "view_cart", {})
        c.equal(cart.get("item_count"), 0, "rejected calls leave cart empty")
        c.equal(cart.get("items"), [], "rejected calls leave cart items empty")

        # Preview on an empty cart uses the documented error code.
        err = await _err(c, session, "preview_order", {})
        c.equal(err.get("code"), "CART_EMPTY", "preview empty cart code")


async def _raw_call(session, name: str, arguments: dict) -> tuple[bool, dict]:
    from mcp_helpers import parse_envelope

    result = await session.call_tool(name, arguments)
    return bool(result.isError), parse_envelope(result)


async def run(api: Api, dataset: Dataset) -> list:
    specs = [
        ("CONTRACT-MCP-TOOLS-01", "contract", "MCP 8-tool catalogue, envelopes, README lifecycle, single-use token", _catalogue_lifecycle),
        ("CONTRACT-MCP-VALIDATION-01", "contract", "MCP validation envelopes, no argument echo, identity rejection", _validation_envelopes),
    ]
    return [await run_case(api, dataset, cid, cat, name, fn) for cid, cat, name, fn in specs]
