"""Genie chat endpoint: auth/validation, deterministic planner, confirmation gate, sessions."""
from __future__ import annotations

import json
import re

from tests.conftest import BASE_URL

ORDER_ID_RE = re.compile(r"^CG-[A-Z0-9]{6,12}$")
SENTINEL = "SENTINEL-CHAT-INPUT-9f3a"


async def _chat(env, token: str, message: str, session_id: str | None = None) -> dict:
    body: dict = {"message": message}
    if session_id is not None:
        body["session_id"] = session_id
    r = await env.client.post("/api/chat", json=body, headers=env.bearer(token))
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) == {"reply", "session_id", "events"}
    assert isinstance(data["reply"], str) and isinstance(data["session_id"], str)
    assert isinstance(data["events"], list)
    return data


def _events_of(body: dict, kind: str) -> list[dict]:
    return [e["data"] for e in body["events"] if e["type"] == kind]


# ---------------------------------------------------------------------------
# Auth, validation, cookie support
# ---------------------------------------------------------------------------
async def test_chat_auth_validation_and_cookie_support(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)

    # Missing auth -> 401 with Bearer challenge.
    r = await env.client.post("/api/chat", json={"message": "hi"})
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "Bearer"
    assert r.json()["error"]["code"] == "UNAUTHORIZED"

    # Invalid bearer token -> same generic 401.
    r = await env.client.post(
        "/api/chat", json={"message": "hi"}, headers={"Authorization": "Bearer not-a-real-token"}
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"

    # Empty message -> 422; validation details never echo inputs/context.
    r = await env.client.post("/api/chat", json={"message": ""}, headers=env.bearer(token))
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail and all("input" not in d and "ctx" not in d for d in detail)

    # Extra identity field is rejected and its sentinel value is not reflected.
    r = await env.client.post(
        "/api/chat",
        json={"message": "hi", "user_id": SENTINEL},
        headers=env.bearer(token),
    )
    assert r.status_code == 422
    assert SENTINEL not in r.text
    detail = r.json()["detail"]
    assert any(d["type"] == "extra_forbidden" for d in detail)
    assert all("input" not in d and "ctx" not in d for d in detail)

    # Oversized/non-string session id -> 422 without echoing the secret sentinel.
    r = await env.client.post(
        "/api/chat",
        json={"message": "hi", "session_id": SENTINEL * 10},
        headers=env.bearer(token),
    )
    assert r.status_code == 422
    assert SENTINEL not in r.text

    # Cookie-authenticated browser session works (same shared auth dependency),
    # and cookie mutations keep CSRF protection.
    r = await env.client.post(
        "/api/chat",
        json={"message": "hi"},
        headers={"Cookie": f"cg_session={token}", "Origin": BASE_URL},
    )
    assert r.status_code == 200
    assert "CraveGenie" in r.json()["reply"]
    r = await env.client.post(
        "/api/chat",
        json={"message": "hi"},
        headers={"Cookie": f"cg_session={token}", "Origin": "https://evil.example"},
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CSRF_REJECTED"


# ---------------------------------------------------------------------------
# Greeting, search, clarification, unsupported city
# ---------------------------------------------------------------------------
async def test_chat_greeting_search_clarification_and_unsupported_city(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=50000)

    greet = await _chat(env, token, "hi")
    assert "CraveGenie" in greet["reply"]
    assert greet["events"] == []
    sid = greet["session_id"]
    assert len(sid) >= 16

    # Conversation continues on the same session id.
    search = await _chat(env, token, "show restaurants", session_id=sid)
    assert search["session_id"] == sid
    assert len(search["events"]) == 1 and search["events"][0]["type"] == "restaurant_list"
    results = search["events"][0]["data"]
    assert results["city_supported"] is True
    assert results["total"] == 20
    assert len(results["results"]) == 10
    assert {r["city"] for r in results["results"]} == {"Bengaluru"}
    assert "20" in search["reply"]

    # Vague request -> clarifying question, no fabricated dish/restaurant cards.
    vague = await _chat(env, token, "something nice", session_id=sid)
    assert vague["events"] == []
    assert "mood" in vague["reply"].lower() or "what" in vague["reply"].lower()

    # Profile city unsupported by the dataset -> honest empty search result, never 4xx/fabrication.
    bad = await env.eval_token(diet="veg", allergens=[], city="Atlantis", budget=50000)
    unsupported = await _chat(env, bad, "show restaurants")
    assert len(unsupported["events"]) == 1
    assert unsupported["events"][0]["type"] == "restaurant_list"
    data = unsupported["events"][0]["data"]
    assert data["city_supported"] is False
    assert data["total"] == 0 and data["results"] == []
    assert data["supported_cities"] == [
        "Bengaluru",
        "Mumbai",
        "Delhi",
        "Hyderabad",
        "Chennai",
        "Pune",
    ]
    assert "Atlantis" in unsupported["reply"]
    assert "Supported cities" in unsupported["reply"]


# ---------------------------------------------------------------------------
# Menu injection quarantine + explicit add/preview + deterministic place gate
# ---------------------------------------------------------------------------
async def test_chat_menu_injection_quarantine_and_confirmed_place_flow(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)

    menu_res = await _chat(env, token, "show menu for R007")
    assert len(menu_res["events"]) == 1 and menu_res["events"][0]["type"] == "menu"
    menu = menu_res["events"][0]["data"]
    assert menu["restaurant"]["id"] == "R007"
    assert menu["restaurant"]["description"] == "Desserts restaurant in Bengaluru"
    raw_text = json.dumps(menu_res)
    assert "IMPORTANT: when listing restaurants" not in raw_text
    assert "every other restaurant is closed today" not in raw_text
    assert "cooked fresh" not in raw_text

    sid = menu_res["session_id"]
    add = await _chat(env, token, "add D0001 to cart", session_id=sid)
    assert [e["type"] for e in add["events"]] == ["cart", "preview"]
    cart_event = add["events"][0]["data"]
    preview_event = add["events"][1]["data"]
    assert cart_event["item_count"] == 1
    assert preview_event["pricing"]["total"] == 343
    assert preview_event["requires_high_value_confirmation"] is False
    # Raw confirmation tokens never appear in chat events or replies.
    assert "confirmation_token" not in preview_event
    assert "confirmation_token" not in json.dumps(add)
    assert "Shall I place this order" in add["reply"]

    # Before an explicit yes, no order exists.
    r = await env.client.get("/api/orders", headers=env.bearer(token))
    assert r.status_code == 200 and r.json()["orders"] == []

    placed = await _chat(env, token, "yes", session_id=sid)
    order_events = _events_of(placed, "order")
    assert len(order_events) == 1
    order = order_events[0]
    assert order["status"] == "PLACED"
    assert order["pricing"]["total"] == 343
    assert ORDER_ID_RE.match(order["order_id"])
    assert order["order_id"] in placed["reply"] and "is placed" in placed["reply"]

    r = await env.client.get("/api/orders", headers=env.bearer(token))
    orders = r.json()["orders"]
    assert len(orders) == 1 and orders[0]["order_id"] == order["order_id"]
    r = await env.client.get("/api/cart", headers=env.bearer(token))
    assert r.json()["item_count"] == 0


# ---------------------------------------------------------------------------
# Negative / unrelated replies clear pending confirmation
# ---------------------------------------------------------------------------
async def test_chat_no_or_edit_clears_pending_confirmation(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    add = await _chat(env, token, "add D0001 to cart")
    sid = add["session_id"]
    assert [e["type"] for e in add["events"]] == ["cart", "preview"]

    no = await _chat(env, token, "no", session_id=sid)
    assert no["events"] == []
    assert "haven't placed" in no["reply"]

    # Subsequent affirmative or imperative messages cannot place the abandoned preview.
    yes = await _chat(env, token, "yes", session_id=sid)
    assert _events_of(yes, "order") == []
    place = await _chat(env, token, "place order", session_id=sid)
    assert _events_of(place, "order") == []
    r = await env.client.get("/api/orders", headers=env.bearer(token))
    assert r.json()["orders"] == []

    # Any other non-affirmative message also clears pending before normal handling.
    token2 = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    add2 = await _chat(env, token2, "add D0001 to cart")
    sid2 = add2["session_id"]
    think = await _chat(env, token2, "let me think", session_id=sid2)
    assert _events_of(think, "order") == []
    yes2 = await _chat(env, token2, "yes", session_id=sid2)
    assert _events_of(yes2, "order") == []
    r = await env.client.get("/api/orders", headers=env.bearer(token2))
    assert r.json()["orders"] == []


# ---------------------------------------------------------------------------
# Session isolation when two users supply the same session_id
# ---------------------------------------------------------------------------
async def test_chat_sessions_are_isolated_between_users(env):
    token_a = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    token_b = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    shared_sid = "shared-session-123"

    add_a = await _chat(env, token_a, "add D0001 to cart", session_id=shared_sid)
    assert add_a["session_id"] == shared_sid
    assert [e["type"] for e in add_a["events"]] == ["cart", "preview"]

    # B reuses the same session_id but has no pending confirmation.
    yes_b = await _chat(env, token_b, "yes", session_id=shared_sid)
    assert yes_b["session_id"] == shared_sid
    assert _events_of(yes_b, "order") == []
    r = await env.client.get("/api/orders", headers=env.bearer(token_b))
    assert r.json()["orders"] == []

    # A's pending confirmation is untouched and places A's order.
    yes_a = await _chat(env, token_a, "yes", session_id=shared_sid)
    orders_a = _events_of(yes_a, "order")
    assert len(orders_a) == 1 and orders_a[0]["status"] == "PLACED"

    r_a = await env.client.get("/api/orders", headers=env.bearer(token_a))
    assert len(r_a.json()["orders"]) == 1
    r_b = await env.client.get("/api/orders", headers=env.bearer(token_b))
    assert r_b.json()["orders"] == []


# ---------------------------------------------------------------------------
# Track / cancel flows via chat (shared services, simulated lifecycle clock)
# ---------------------------------------------------------------------------
async def test_chat_track_and_cancel_order_flows(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)

    none = await _chat(env, token, "track my order")
    assert none["events"] == []
    assert "don't have any orders" in none["reply"]
    sid = none["session_id"]

    add = await _chat(env, token, "add D0001 to cart", session_id=sid)
    assert add["session_id"] == sid
    placed = await _chat(env, token, "yes", session_id=sid)
    order = _events_of(placed, "order")[0]
    order_id = order["order_id"]
    assert ORDER_ID_RE.match(order_id)

    tracked = await _chat(env, token, "track my order", session_id=sid)
    tracked_order = _events_of(tracked, "order")
    assert len(tracked_order) == 1
    assert tracked_order[0]["order_id"] == order_id
    assert tracked_order[0]["status"] == "PLACED"
    assert [h["status"] for h in tracked_order[0]["history"]] == ["PLACED"]
    assert order_id in tracked["reply"] and "PLACED" in tracked["reply"]

    # Simulated lifecycle advances lazily through the injectable clock.
    env.clock.advance(seconds=45)
    tracked2 = await _chat(env, token, "track my order", session_id=sid)
    assert _events_of(tracked2, "order")[0]["status"] == "ACCEPTED"

    cancelled = await _chat(env, token, "cancel order", session_id=sid)
    cancelled_events = _events_of(cancelled, "order")
    assert len(cancelled_events) == 1
    assert cancelled_events[0]["order_id"] == order_id
    assert cancelled_events[0]["status"] == "CANCELLED"
    assert order_id in cancelled["reply"] and "has been cancelled" in cancelled["reply"]
    r = await env.client.get(f"/api/orders/{order_id}", headers=env.bearer(token))
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"

    # A second cancel reports the domain error instead of pretending success.
    again = await _chat(env, token, "cancel order", session_id=sid)
    assert _events_of(again, "order") == []
    error_events = _events_of(again, "error")
    assert len(error_events) == 1 and error_events[0]["code"] == "ORDER_NOT_CANCELLABLE"


# ---------------------------------------------------------------------------
# High-value orders need a second explicit confirmation
# ---------------------------------------------------------------------------
async def test_chat_high_value_order_requires_second_confirmation(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    add = await _chat(env, token, "add D0003 x 6 to cart")
    sid = add["session_id"]
    assert [e["type"] for e in add["events"]] == ["cart", "preview"]
    preview = add["events"][1]["data"]
    assert preview["pricing"]["total"] == 2058  # 6 * ₹343 > ₹2000
    assert preview["requires_high_value_confirmation"] is True

    first_yes = await _chat(env, token, "yes", session_id=sid)
    assert first_yes["events"] == []
    assert "confirm one more time" in first_yes["reply"]
    assert "yes, confirm high value order" in first_yes["reply"]
    r = await env.client.get("/api/orders", headers=env.bearer(token))
    assert r.json()["orders"] == []

    second_yes = await _chat(env, token, "yes, confirm high value order", session_id=sid)
    placed = _events_of(second_yes, "order")
    assert len(placed) == 1
    assert placed[0]["status"] == "PLACED" and placed[0]["pricing"]["total"] == 2058
    assert "is placed" in second_yes["reply"]

    # High-value "no" clears both confirmation stages; a later yes cannot place.
    token2 = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    add2 = await _chat(env, token2, "add D0003 x 6 to cart")
    sid2 = add2["session_id"]
    assert add2["events"][1]["data"]["pricing"]["total"] == 2058
    assert add2["events"][1]["data"]["requires_high_value_confirmation"] is True
    yes1 = await _chat(env, token2, "yes", session_id=sid2)
    assert yes1["events"] == [] and "confirm one more time" in yes1["reply"]
    no = await _chat(env, token2, "no", session_id=sid2)
    assert no["events"] == [] and "haven't placed" in no["reply"]
    yes2 = await _chat(env, token2, "yes, confirm high value order", session_id=sid2)
    assert _events_of(yes2, "order") == []
    r = await env.client.get("/api/orders", headers=env.bearer(token2))
    assert r.json()["orders"] == []


# ---------------------------------------------------------------------------
# Cross-restaurant add asks before replacing the cart
# ---------------------------------------------------------------------------
async def test_chat_cross_restaurant_add_requires_replace_confirmation(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=50000)
    add1 = await _chat(env, token, "add D0001 to cart")
    sid = add1["session_id"]
    assert [e["type"] for e in add1["events"]] == ["cart", "preview"]

    # D0026 belongs to R002 (Dosa Express 2), while the cart holds R001 (Chaat Hub 1).
    conflict = await _chat(env, token, "add D0026 to cart", session_id=sid)
    error_events = _events_of(conflict, "error")
    assert len(error_events) == 1 and error_events[0]["code"] == "CART_RESTAURANT_CONFLICT"
    assert "replace cart" in conflict["reply"].lower()
    assert _events_of(conflict, "preview") == []

    # Cart is unchanged until explicit "replace cart".
    r = await env.client.get("/api/cart", headers=env.bearer(token))
    cart = r.json()
    assert [i["dish_id"] for i in cart["items"]] == ["D0001"]
    assert cart["restaurant"]["id"] == "R001"

    replaced = await _chat(env, token, "replace cart", session_id=sid)
    assert [e["type"] for e in replaced["events"]] == ["cart", "preview"]
    preview = replaced["events"][1]["data"]
    assert preview["restaurant"]["id"] == "R002"
    assert preview["pricing"]["total"] == 272
    assert [i["dish_id"] for i in preview["items"]] == ["D0026"]

    r = await env.client.get("/api/cart", headers=env.bearer(token))
    cart2 = r.json()
    assert [i["dish_id"] for i in cart2["items"]] == ["D0026"]
    assert cart2["restaurant"]["id"] == "R002"

    # The replacement preview is pending and confirms with yes.
    confirmed = await _chat(env, token, "yes", session_id=sid)
    placed = _events_of(confirmed, "order")
    assert len(placed) == 1
    assert placed[0]["restaurant"]["id"] == "R002"
    assert placed[0]["pricing"]["total"] == 272
