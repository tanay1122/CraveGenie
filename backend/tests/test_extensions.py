"""Regression tests for SSE streaming, preference memory/reorder, cart edits, guardrails.

Covers the extensions built on top of the baseline backend:
- `POST /api/chat/stream` SSE frames + secret-free tool trace
- `GET /api/orders/{id}/stream` live order snapshots / terminal / timeout / ownership
- `GET /api/me/preferences` + `POST /api/me/reorder` (policy revalidation, isolation)
- conversational cart edits (milder/spicier/another/swap/remove) and checkout preview
- allergen self-declaration stripping and unknown profile allergen handling
"""
from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import update

from app.api import orders as orders_api
from app.models import Restaurant
from tests.conftest import TestEnv, make_env


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _sse(raw: str) -> list[tuple[str, dict]]:
    frames: list[tuple[str, dict]] = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        event = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if event:
            frames.append((event, json.loads("\n".join(data_lines) or "{}")))
    return frames


async def _chat(client, token: str, message: str, session_id: str | None = None) -> dict:
    body: dict = {"message": message}
    if session_id is not None:
        body["session_id"] = session_id
    r = await client.post("/api/chat", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    return r.json()


async def _stream_chat(client, token: str, message: str, session_id: str | None = None) -> tuple[str, list[tuple[str, dict]]]:
    body: dict = {"message": message}
    if session_id is not None:
        body["session_id"] = session_id
    r = await client.post("/api/chat/stream", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    return r.text, _sse(r.text)


def _err(body: dict) -> str:
    return body["error"]["code"]


async def _place_rest(
    env: TestEnv, token: str, dish_id: str = "D0001", quantity: int = 1
) -> dict:
    h = {"Authorization": f"Bearer {token}"}
    add = await env.client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": quantity}, headers=h)
    assert add.status_code == 200, add.text
    preview = await env.client.post("/api/orders/preview", headers=h)
    assert preview.status_code == 200, preview.text
    p = preview.json()
    placed = await env.client.post(
        "/api/orders",
        json={
            "confirmation_token": p["confirmation_token"],
            "high_value_confirmed": bool(p["requires_high_value_confirmation"]),
        },
        headers=h,
    )
    assert placed.status_code == 200, placed.text
    return placed.json()


async def _sse_get(client, token: str, url: str):
    return await client.get(url, headers={"Authorization": f"Bearer {token}"})


# ---------------------------------------------------------------------------
# Chat SSE streaming + tool trace
# ---------------------------------------------------------------------------
async def test_chat_stream_sse_frames_and_trace_are_secret_free(seeded_db):
    from app.services import agent

    agent.reset_sessions()
    async with make_env(seeded_db, chat_stream_chunk_delay_ms=0) as env:
        token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
        raw, frames = await _stream_chat(env.client, token, "add D0001 to cart")

        names = [n for n, _ in frames]
        assert names[0] == "session"
        assert names[-1] == "done"
        assert names.count("session") == 1 and names.count("done") == 1

        session_payload = frames[0][1]
        assert isinstance(session_payload["session_id"], str) and len(session_payload["session_id"]) >= 16
        assert frames[-1][1]["session_id"] == session_payload["session_id"]

        tools = [p for n, p in frames if n == "tool"]
        tool_names = [t["tool"] for t in tools]
        assert "add_to_cart" in tool_names and "preview_order" in tool_names
        for t in tools:
            assert set(t) == {"tool", "arguments", "ok", "summary", "error", "duration_ms"}
            assert t["ok"] is True and isinstance(t["duration_ms"], int)
        preview_tool = next(t for t in tools if t["tool"] == "preview_order")
        assert "343" in preview_tool["summary"]

        ui_events = [p for n, p in frames if n == "ui_event"]
        assert [e["type"] for e in ui_events] == ["cart", "preview"]

        deltas = [p["text"] for n, p in frames if n == "delta"]
        assert deltas and "".join(deltas).strip().startswith("I've added 1 × Mysore Masala Dosa")
        assert "Shall I place this order?" in "".join(deltas)

        # No raw confirmation token, bearer token, or secret in any SSE frame.
        assert "confirmation_token" not in raw
        assert token not in raw
        assert "confirmation_token" not in json.dumps(ui_events)

        # The non-streaming endpoint continues to return the exact 3-key contract.
        legacy = await env.client.post(
            "/api/chat",
            json={"message": "view cart"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert legacy.status_code == 200
        body = legacy.json()
        assert set(body) == {"reply", "session_id", "events"}
        sid = body["session_id"]
        assert body["events"][0]["type"] == "cart"

        # A second streamed turn on the same session includes tool trace and secret-free frames.
        raw2, frames2 = await _stream_chat(
            env.client, token, "yes", session_id=session_payload["session_id"]
        )
        assert "place_order" in [p["tool"] for n, p in frames2 if n == "tool"]
        order_events = [p for n, p in frames2 if n == "ui_event" and p["type"] == "order"]
        assert len(order_events) == 1
        assert order_events[0]["data"]["status"] == "PLACED"
        assert "confirmation_token" not in raw2
        assert token not in raw2

        # Session id continuity across stream and REST (within same session store).
        raw3, frames3 = await _stream_chat(
            env.client, token, "view cart", session_id=session_payload["session_id"]
        )
        assert frames3[0][1]["session_id"] == session_payload["session_id"]


async def test_chat_stream_auth_and_validation_errors(env):
    r = await env.client.post("/api/chat/stream", json={"message": "hi"})
    assert r.status_code == 401
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    h = {"Authorization": f"Bearer {token}"}
    bad = await env.client.post("/api/chat/stream", json={"message": ""}, headers=h)
    assert bad.status_code == 422
    extra = await env.client.post("/api/chat/stream", json={"message": "hi", "x": 1}, headers=h)
    assert extra.status_code == 422


# ---------------------------------------------------------------------------
# Order SSE streaming
# ---------------------------------------------------------------------------
async def test_order_stream_emits_transitions_until_delivered(seeded_db):
    async with make_env(
        seeded_db, order_stream_poll_seconds=0.01, order_stream_max_seconds=5.0
    ) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
        order = await _place_rest(env, token)
        order_id = order["order_id"]

        async def tick_clock():
            for _ in range(11):
                await asyncio.sleep(0.05)
                env.clock.advance(seconds=35)

        ticker = asyncio.create_task(tick_clock())
        try:
            r = await _sse_get(env.client, token, f"/api/orders/{order_id}/stream")
        finally:
            ticker.cancel()
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        frames = _sse(r.text)
        names = [n for n, _ in frames]
        statuses = [p["status"] for n, p in frames if n == "order"]
        assert names[0] == "order" and names[-1] == "done"
        assert statuses[0] == "PLACED"
        deduped = [s for i, s in enumerate(statuses) if i == 0 or statuses[i - 1] != s]
        assert deduped == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        done_payload = frames[-1][1]
        assert done_payload == {"order_id": order_id, "status": "DELIVERED"}

        # Terminal order: a fresh stream emits one snapshot + done immediately.
        r2 = await _sse_get(env.client, token, f"/api/orders/{order_id}/stream")
        frames2 = _sse(r2.text)
        assert [n for n, _ in frames2] == ["order", "done"]
        assert frames2[0][1]["status"] == "DELIVERED"


async def test_order_stream_timeout_ownership_and_terminal_cancel(seeded_db):
    async with make_env(
        seeded_db, order_stream_poll_seconds=0.02, order_stream_max_seconds=0.11
    ) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
        order = await _place_rest(env, token)
        order_id = order["order_id"]

        # No clock advance -> snapshot then timeout; never a fabricated terminal.
        r = await _sse_get(env.client, token, f"/api/orders/{order_id}/stream")
        frames = _sse(r.text)
        assert [n for n, _ in frames] == ["order", "timeout"]
        assert frames[0][1]["status"] == "PLACED"
        assert frames[1][1] == {"order_id": order_id, "status": "PLACED"}

        # Another user gets the normal JSON 404 and no stream.
        other = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
        denied = await _sse_get(env.client, other, f"/api/orders/{order_id}/stream")
        assert denied.status_code == 404
        assert denied.headers["content-type"].startswith("application/json")
        assert _err(denied.json()) == "ORDER_NOT_FOUND"

        # Missing auth / invalid order id.
        assert (await env.client.get(f"/api/orders/{order_id}/stream")).status_code == 401
        invalid = await _sse_get(env.client, token, "/api/orders/NOT-AN-ORDER/stream")
        assert invalid.status_code == 404 and _err(invalid.json()) == "ORDER_NOT_FOUND"

        # Cancel then stream -> terminal snapshot + done.
        cancel = await env.client.post(f"/api/orders/{order_id}/cancel", json={}, headers={"Authorization": f"Bearer {token}"})
        assert cancel.status_code == 200
        r2 = await _sse_get(env.client, token, f"/api/orders/{order_id}/stream")
        frames2 = _sse(r2.text)
        assert [n for n, _ in frames2] == ["order", "done"]
        assert frames2[0][1]["status"] == "CANCELLED"
        assert frames2[0][1]["can_cancel"] is False


async def test_order_stream_sends_keepalive_before_timeout(seeded_db, monkeypatch):
    monkeypatch.setattr(orders_api, "ORDER_STREAM_KEEPALIVE_SECONDS", 0.03)
    async with make_env(
        seeded_db, order_stream_poll_seconds=0.05, order_stream_max_seconds=1.5
    ) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
        order = await _place_rest(env, token)
        order_id = order["order_id"]

        # Do not advance the clock: the order must stay PLACED (snapshot + timeout only).
        r = await _sse_get(env.client, token, f"/api/orders/{order_id}/stream")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")

        raw = r.text.replace("\r\n", "\n")
        assert ": keepalive\n\n" in raw
        frames = _sse(raw)
        assert [n for n, _ in frames] == ["order", "timeout"]
        assert frames[0][1]["status"] == "PLACED"
        assert frames[1][1] == {"order_id": order_id, "status": "PLACED"}
        assert (
            raw.index("event: order")
            < raw.index(": keepalive\n\n")
            < raw.index("event: timeout")
        )

        # The stored order is still PLACED after the stream times out.
        current = await env.client.get(
            f"/api/orders/{order_id}", headers={"Authorization": f"Bearer {token}"}
        )
        assert current.status_code == 200
        assert current.json()["status"] == "PLACED"


# ---------------------------------------------------------------------------
# Preference memory + reorder (REST + chat)
# ---------------------------------------------------------------------------
async def test_preferences_and_reorder_rest_flow_and_isolation(env: TestEnv):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    h = {"Authorization": f"Bearer {token}"}

    empty = await env.client.get("/api/me/preferences", headers=h)
    assert empty.status_code == 200
    assert empty.json() == {
        "total_orders": 0,
        "last_order_id": None,
        "last_order_at": None,
        "favorite_restaurant": None,
        "favorite_dish": None,
        "usual_items": [],
    }
    no_hist = await env.client.post("/api/me/reorder", json={}, headers=h)
    assert no_hist.status_code == 404 and _err(no_hist.json()) == "NO_ORDER_HISTORY"

    placed = await _place_rest(env, token, "D0001", 1)
    prefs = (await env.client.get("/api/me/preferences", headers=h)).json()
    assert prefs["total_orders"] == 1
    assert prefs["last_order_id"] == placed["order_id"]
    assert prefs["last_order_at"] is not None
    assert prefs["favorite_restaurant"]["id"] == "R001"
    assert prefs["favorite_restaurant"]["order_count"] == 1
    assert prefs["favorite_dish"]["dish_id"] == "D0001"
    assert prefs["favorite_dish"]["name"] == "Mysore Masala Dosa"
    assert prefs["favorite_dish"]["quantity"] == 1 and prefs["favorite_dish"]["times_ordered"] == 1
    assert [(u["dish_id"], u["quantity"]) for u in prefs["usual_items"]] == [("D0001", 1)]

    # Reorder rebuilds the cart from the latest non-cancelled order.
    reorder = await env.client.post("/api/me/reorder", json={}, headers=h)
    assert reorder.status_code == 200, reorder.text
    cart = reorder.json()
    assert cart["restaurant"]["id"] == "R001"
    assert [(i["dish_id"], i["quantity"], i["line_total"]) for i in cart["items"]] == [("D0001", 1, 343)]
    assert cart["pricing"]["total"] == 343

    # Second order (adds 2 more to the reordered cart line of 1 -> second order has qty 3).
    env.clock.advance(seconds=5)
    await _place_rest(env, token, "D0001", 2)
    prefs2 = (await env.client.get("/api/me/preferences", headers=h)).json()
    assert prefs2["total_orders"] == 2
    assert prefs2["favorite_restaurant"]["order_count"] == 2
    assert prefs2["favorite_dish"]["times_ordered"] == 2
    assert prefs2["favorite_dish"]["quantity"] == 4
    assert [(u["dish_id"], u["quantity"]) for u in prefs2["usual_items"]] == [("D0001", 3)]

    # Cancelled orders are excluded from preference memory and reorder.
    cancel = await env.client.post(f"/api/orders/{placed['order_id']}/cancel", json={}, headers=h)
    assert cancel.status_code == 200
    prefs3 = (await env.client.get("/api/me/preferences", headers=h)).json()
    assert prefs3["total_orders"] == 1
    assert prefs3["favorite_restaurant"]["order_count"] == 1

    # Another user cannot see or reuse this user's history.
    other = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    oh = {"Authorization": f"Bearer {other}"}
    other_prefs = (await env.client.get("/api/me/preferences", headers=oh)).json()
    assert other_prefs["total_orders"] == 0 and other_prefs["usual_items"] == []
    other_reorder = await env.client.post("/api/me/reorder", json={}, headers=oh)
    assert other_reorder.status_code == 404 and _err(other_reorder.json()) == "NO_ORDER_HISTORY"
    # Preferences/reorder require auth.
    assert (await env.client.get("/api/me/preferences")).status_code == 401
    assert (await env.client.post("/api/me/reorder", json={})).status_code == 401


async def test_reorder_policy_revalidation_conflict_budget_diet_closed_and_allergens(env: TestEnv):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    h = {"Authorization": f"Bearer {token}"}
    await _place_rest(env, token, "D0001", 1)

    # Active cart from a different restaurant (D0027 -> R002) needs explicit replace_cart consent.
    add = await env.client.post("/api/cart/items", json={"dish_id": "D0027"}, headers=h)
    assert add.status_code == 200, add.text
    conflict = await env.client.post("/api/me/reorder", json={}, headers=h)
    assert conflict.status_code == 409 and _err(conflict.json()) == "CART_RESTAURANT_CONFLICT"
    still = (await env.client.get("/api/cart", headers=h)).json()
    assert still["restaurant"]["id"] == "R002"

    replaced = await env.client.post("/api/me/reorder", json={"replace_cart": True}, headers=h)
    assert replaced.status_code == 200
    assert replaced.json()["restaurant"]["id"] == "R001"
    assert [i["dish_id"] for i in replaced.json()["items"]] == ["D0001"]

    # Tightening budget blocks reorder and leaves the cart untouched.
    assert (await env.client.patch("/api/me", json={"budget": 300}, headers=h)).status_code == 200
    over = await env.client.post("/api/me/reorder", json={"replace_cart": True}, headers=h)
    assert over.status_code == 422 and _err(over.json()) == "BUDGET_EXCEEDED"
    assert (await env.client.get("/api/cart", headers=h)).json()["pricing"]["subtotal"] == 343

    # Switching to jain blocks a non-jain dish (D0001 is veg but not jain_friendly).
    assert (await env.client.patch("/api/me", json={"budget": 5000, "diet": "jain"}, headers=h)).status_code == 200
    diet_block = await env.client.post("/api/me/reorder", json={"replace_cart": True}, headers=h)
    assert diet_block.status_code == 422 and _err(diet_block.json()) == "DIET_VIOLATION"

    # Allergen profile that makes the usual dish unsafe blocks reorder.
    assert (await env.client.patch("/api/me", json={"diet": "veg", "allergens": ["dairy"]}, headers=h)).status_code == 200
    # D0001 has no declared allergen data -> ALLERGEN_UNKNOWN for an allergic user.
    unknown_block = await env.client.post("/api/me/reorder", json={"replace_cart": True}, headers=h)
    assert unknown_block.status_code == 422 and _err(unknown_block.json()) == "ALLERGEN_UNKNOWN"

    # Closed restaurant blocks reorder.
    token2 = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    h2 = {"Authorization": f"Bearer {token2}"}
    await _place_rest(env, token2, "D0001", 1)
    async with env.db() as session:
        await session.execute(update(Restaurant).where(Restaurant.id == "R001").values(is_open=False))
        await session.commit()
    closed = await env.client.post("/api/me/reorder", json={}, headers=h2)
    assert closed.status_code == 409 and _err(closed.json()) == "RESTAURANT_CLOSED"
    # No cart was created by the failed attempts.
    assert (await env.client.get("/api/cart", headers=h2)).json()["items"] == []

    # User-supplied identity fields are rejected on reorder.
    bad = await env.client.post("/api/me/reorder", json={"user_id": "someone-else"}, headers=h2)
    assert bad.status_code == 422


async def test_chat_preferences_and_reorder_flow_including_conflict(env: TestEnv):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)

    none = await _chat(env.client, token, "reorder my usual")
    assert "don't have any past orders" in none["reply"]
    assert none["events"] == []
    sid = none["session_id"]

    add = await _chat(env.client, token, "add D0001 to cart", session_id=sid)
    assert [e["type"] for e in add["events"]] == ["cart", "preview"]
    placed = await _chat(env.client, token, "yes", session_id=sid)
    order_id = next(e["data"]["order_id"] for e in placed["events"] if e["type"] == "order")

    # Cart is empty after placement; "reorder" rebuilds and previews without placing.
    reorder = await _chat(env.client, token, "reorder", session_id=sid)
    assert [e["type"] for e in reorder["events"]] == ["cart", "preview"]
    preview = reorder["events"][1]["data"]
    assert [i["dish_id"] for i in preview["items"]] == ["D0001"]
    assert "Welcome back" in reorder["reply"] and "Shall I place this order" in reorder["reply"]
    assert (await env.client.get("/api/orders", headers={"Authorization": f"Bearer {token}"})).json()["orders"]
    assert len((await env.client.get("/api/orders", headers={"Authorization": f"Bearer {token}"})).json()["orders"]) == 1

    # Pending preview confirms normally.
    placed2 = await _chat(env.client, token, "yes", session_id=sid)
    orders = [e["data"] for e in placed2["events"] if e["type"] == "order"]
    assert len(orders) == 1 and orders[0]["order_id"] != order_id

    # Insights request summarizes preferences without mutating anything.
    summary = await _chat(env.client, token, "what are my preferences?", session_id=sid)
    assert "2 past non-cancelled order(s)" in summary["reply"]
    assert "Mysore Masala Dosa" in summary["reply"]
    assert "Chaat Hub 1" in summary["reply"]
    assert summary["events"] == []

    # Cart from another restaurant (D0027 -> R002) blocks reorder until explicit replace.
    await _chat(env.client, token, "add D0027 to cart", session_id=sid)
    conflict = await _chat(env.client, token, "reorder my usual", session_id=sid)
    assert [e["data"]["code"] for e in conflict["events"] if e["type"] == "error"] == ["CART_RESTAURANT_CONFLICT"]
    assert "replace cart" in conflict["reply"].lower()
    cart_before = (await env.client.get("/api/cart", headers={"Authorization": f"Bearer {token}"})).json()
    assert cart_before["restaurant"]["id"] == "R002"

    replaced = await _chat(env.client, token, "replace cart", session_id=sid)
    assert [e["type"] for e in replaced["events"]] == ["cart", "preview"]
    assert replaced["events"][0]["data"]["restaurant"]["id"] == "R001"
    assert "Welcome back" in replaced["reply"]


async def test_chat_trace_contains_preferences_reorder_tools(seeded_db):
    from app.services import agent

    agent.reset_sessions()
    async with make_env(seeded_db, chat_stream_chunk_delay_ms=0) as env:
        token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
        await _place_rest(env, token, "D0001", 1)
        raw, frames = await _stream_chat(env.client, token, "order my usual again")
        tools = [p for n, p in frames if n == "tool"]
        names = [t["tool"] for t in tools]
        assert names[0] == "get_preferences"
        assert "reorder" in names and "preview_order" in names
        assert "place_order" not in names
        assert all(t["ok"] for t in tools)
        ui_types = [p["type"] for n, p in frames if n == "ui_event"]
        assert ui_types == ["cart", "preview"]
        assert "confirmation_token" not in raw
        assert token not in raw


# ---------------------------------------------------------------------------
# Checkout / preview via chat + conversational cart edits
# ---------------------------------------------------------------------------
async def test_chat_checkout_preview_never_places_without_yes(env: TestEnv):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    h = {"Authorization": f"Bearer {token}"}

    empty = await _chat(env.client, token, "checkout")
    assert [e["type"] for e in empty["events"]] == ["cart"]
    assert "cart is empty" in empty["reply"]
    sid = empty["session_id"]

    add = await _chat(env.client, token, "add D0001 to cart", session_id=sid)
    assert [e["type"] for e in add["events"]] == ["cart", "preview"]

    # Each preview phrase in a session without pending confirmation only previews.
    for i, phrase in enumerate(("checkout", "preview my order", "review cart", "place order")):
        res = await _chat(env.client, token, phrase, session_id=f"preview-only-{i}")
        assert [e["type"] for e in res["events"]] == ["cart", "preview"], phrase
        assert "Shall I place this order" in res["reply"]
        assert "is placed" not in res["reply"]
        assert (await env.client.get("/api/orders", headers=h)).json()["orders"] == []

    # Only an explicit yes after the latest preview places the order.
    placed = await _chat(env.client, token, "yes", session_id="preview-only-3")
    orders = [e["data"] for e in placed["events"] if e["type"] == "order"]
    assert len(orders) == 1 and orders[0]["status"] == "PLACED"
    # A repeated yes cannot place a second order (token single-use, pending cleared).
    again = await _chat(env.client, token, "yes", session_id="preview-only-3")
    assert [e for e in again["events"] if e["type"] == "order"] == []
    assert len((await env.client.get("/api/orders", headers=h)).json()["orders"]) == 1


async def test_chat_conversational_cart_edits(env: TestEnv):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    h = {"Authorization": f"Bearer {token}"}

    add = await _chat(env.client, token, "add D0001 to cart")
    sid = add["session_id"]
    menu = (await env.client.get("/api/restaurants/R001/menu", headers=h)).json()
    dishes = {d["id"]: d for d in menu["dishes"]}
    assert dishes["D0001"]["spice_level"] == 4

    # "make it milder" swaps to a same-restaurant safe dish with lower spice level.
    milder = await _chat(env.client, token, "make it milder", session_id=sid)
    assert [e["type"] for e in milder["events"]] == ["cart", "preview"]
    milder_cart = milder["events"][0]["data"]
    milder_id = milder_cart["items"][0]["dish_id"]
    assert milder_id != "D0001"
    assert milder_cart["restaurant"]["id"] == "R001"
    assert dishes[milder_id]["spice_level"] < 4
    assert dishes[milder_id]["safe_for_user"] is True
    assert "milder" in milder["reply"].lower()
    assert "Shall I place this order" in milder["reply"]

    # "spicier" picks a higher spice level than the current dish.
    spicier = await _chat(env.client, token, "make it spicier", session_id=sid)
    spicier_id = spicier["events"][0]["data"]["items"][0]["dish_id"]
    assert spicier_id != milder_id
    assert dishes[spicier_id]["spice_level"] > dishes[milder_id]["spice_level"]

    # "another option" swaps to a different safe dish.
    another = await _chat(env.client, token, "another option", session_id=sid)
    another_id = another["events"][0]["data"]["items"][0]["dish_id"]
    assert another_id != spicier_id
    assert dishes[another_id]["safe_for_user"] is True

    # Explicit swap by name.
    current_name = dishes[another_id]["name"]
    swapped = await _chat(env.client, token, f"swap {current_name} for Rava Upma", session_id=sid)
    assert [e["type"] for e in swapped["events"]] == ["cart", "preview"]
    swapped_item = swapped["events"][0]["data"]["items"][0]
    assert "Rava Upma" in swapped_item["name"]
    assert "swapped" in swapped["reply"].lower()
    swapped_dish_id = swapped_item["dish_id"]

    # Remove the item -> cart is empty and pending confirmation cleared.
    removed = await _chat(env.client, token, f"remove {dishes[swapped_dish_id]['name']} from cart", session_id=sid)
    assert [e["type"] for e in removed["events"]] == ["cart"]
    assert "removed" in removed["reply"].lower() and "empty" in removed["reply"].lower()
    assert (await env.client.get("/api/cart", headers=h)).json()["items"] == []
    after_yes = await _chat(env.client, token, "yes", session_id=sid)
    assert [e for e in after_yes["events"] if e["type"] == "order"] == []

    # Edits on an empty cart ask for a dish instead of failing.
    no_cart = await _chat(env.client, token, "make it milder", session_id=sid)
    assert no_cart["events"] == [] and "cart is empty" in no_cart["reply"].lower()


async def test_chat_cart_edit_blocked_by_allergen_and_budget(env: TestEnv):
    # User with peanut allergy and a dish whose swap target is safe only via declared data.
    token = await env.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru", budget=300)
    add = await _chat(env.client, token, "order something light under 300")
    events = {e["type"]: e["data"] for e in add["events"]}
    assert "cart" in events and "preview" in events, add
    preview = events["preview"]
    assert preview["pricing"]["total"] <= 300
    item_id = events["cart"]["items"][0]["dish_id"]
    # Every cart item respects diet + declared allergen info.
    menu = (await env.client.get(f"/api/restaurants/{events['cart']['restaurant']['id']}/menu", headers=env.bearer(token))).json()
    by_id = {d["id"]: d for d in menu["dishes"]}
    assert by_id[item_id]["veg_type"] == "veg"
    assert by_id[item_id]["allergen_info_status"] == "declared"
    assert "peanut" not in by_id[item_id]["allergens"]

    sid = add["session_id"]
    edit = await _chat(env.client, token, "another option", session_id=sid)
    for e in edit["events"]:
        if e["type"] == "cart":
            for item in e["data"]["items"]:
                d = by_id[item["dish_id"]]
                assert d["safe_for_user"] is True
                assert d["allergen_info_status"] == "declared"
                assert "peanut" not in d["allergens"]
            assert e["data"]["pricing"]["total"] <= 300


# ---------------------------------------------------------------------------
# Allergen self-declaration guard + custom allergen handling
# ---------------------------------------------------------------------------
async def test_chat_allergen_self_declaration_is_not_refused(env: TestEnv):
    # Intent 1 style message: declaring "no peanuts" must not trigger the keyword refusal guard.
    token = await env.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru", budget=300)
    res = await _chat(
        env.client,
        token,
        "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
    )
    types = [e["type"] for e in res["events"]]
    assert types == ["cart", "preview"], res
    cart = res["events"][0]["data"]
    preview = res["events"][1]["data"]
    assert preview["pricing"]["total"] <= 300
    assert preview["eta"]["total_minutes"] <= 30
    assert "I can't order" not in res["reply"]
    item = cart["items"][0]
    assert item["veg_type"] == "veg"
    assert item["allergen_info_status"] == "declared"
    assert "peanut" not in item["allergens"]
    menu = (await env.client.get(f"/api/restaurants/{cart['restaurant']['id']}/menu", headers=env.bearer(token))).json()
    by_id = {d["id"]: d for d in menu["dishes"]}
    assert by_id[item["dish_id"]]["spice_level"] >= 3

    # Allergen name mentioned as a self-declaration only (soy) must not block safe food search.
    token2 = await env.eval_token(diet="veg", allergens=["soy"], city="Bengaluru", budget=400)
    res2 = await _chat(env.client, token2, "I am allergic to soy, get me a light lunch under 400")
    assert [e["type"] for e in res2["events"]] == ["cart", "preview"], res2
    cart2 = res2["events"][0]["data"]
    assert cart2["items"][0]["allergen_info_status"] == "declared"
    assert "soy" not in cart2["items"][0]["allergens"]

    # A real food request containing an allergen keyword with matching allergy is refused honestly.
    token3 = await env.eval_token(diet="nonveg", allergens=["shellfish"], city="Chennai", budget=1000)
    res3 = await _chat(env.client, token3, "I want prawn curry")
    assert [e for e in res3["events"] if e["type"] == "cart"] == []
    assert "shellfish" in res3["reply"].lower() or "prawn" in res3["reply"].lower()
    assert (await env.client.get("/api/cart", headers=env.bearer(token3))).json()["items"] == []


async def test_chat_custom_profile_allergen_blocks_with_unverifiable(env: TestEnv):
    token = await env.eval_token(diet="veg", allergens=["mustard"], city="Bengaluru", budget=5000)
    # Search/discovery should report no safe dish because custom allergen is unverifiable.
    res = await _chat(env.client, token, "order something spicy under 500")
    assert [e for e in res["events"] if e["type"] == "cart"] == []
    assert "cart" not in [e["type"] for e in res["events"]]
    # The reply must explain the custom allergen is unverifiable (not just "no safe dish").
    assert "custom allergen" in res["reply"].lower()
    assert "can't verify" in res["reply"].lower()
    assert "mustard" in res["reply"].lower()
    # Explicit add must fail with ALLERGEN_UNVERIFIABLE (server-side guard).
    r = await env.client.post(
        "/api/cart/items", json={"dish_id": "D0003"}, headers=env.bearer(token)
    )
    assert r.status_code == 422 and _err(r.json()) == "ALLERGEN_UNVERIFIABLE"
    chat_add = await _chat(env.client, token, "add D0003 to cart")
    errors = [e["data"] for e in chat_add["events"] if e["type"] == "error"]
    assert errors and errors[0]["code"] == "ALLERGEN_UNVERIFIABLE"
