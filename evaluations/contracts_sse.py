"""SSE contract checks: streaming Genie chat with tool trace + order status stream."""
from __future__ import annotations

import json

from checkutil import Check, run_case
from common import Api, Dataset, parse_sse_frames

TOOL_TRACE_KEYS = {"tool", "arguments", "ok", "summary", "error", "duration_ms"}


def _frame_names(frames: list[tuple[str, dict]]) -> list[str]:
    return [name for name, _ in frames]


async def _chat_sse(c: Check, api: Api, dataset: Dataset) -> None:
    token = await api.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    r = await api.post("/api/chat/stream", json={"message": "add D0001 to cart"}, token=token)
    c.equal(r.status_code, 200, "chat stream status")
    c.expect(r.headers.get("content-type", "").startswith("text/event-stream"), "chat stream SSE content type")
    frames = parse_sse_frames(r.text)
    names = _frame_names(frames)
    c.expect(bool(names), "chat stream emitted frames")
    if not names:
        return
    c.equal(names[0], "session", "first frame is session")
    c.equal(names[-1], "done", "last frame is done")
    c.equal(names.count("session"), 1, "exactly one session frame")
    c.equal(names.count("done"), 1, "exactly one done frame")
    c.expect(all(n in {"session", "delta", "tool", "ui_event", "done"} for n in names), "only documented SSE event types")
    session_id = frames[0][1].get("session_id", "")
    c.expect(isinstance(session_id, str) and len(session_id) >= 16, "session id present in session frame")
    c.equal(frames[-1][1].get("session_id"), session_id, "done frame repeats session id")

    deltas = [p.get("text", "") for n, p in frames if n == "delta"]
    c.expect(len(deltas) >= 2, "reply streamed as multiple delta chunks")
    reply = "".join(deltas)
    c.expect("Mysore Masala Dosa" in reply, "streamed reply names added dish")
    c.expect("Shall I place this order?" in reply and "Reply 'yes' to confirm" in reply, "preview asks explicit confirmation")
    c.failures.extend(["empty delta chunk in SSE stream"] if any(d == "" for d in deltas) else [])

    tools = [p for n, p in frames if n == "tool"]
    c.expect(len(tools) >= 2, "tool call trace emitted")
    for t in tools:
        c.equal(set(t), TOOL_TRACE_KEYS, "tool trace frame keys")
        c.expect(isinstance(t.get("ok"), bool), "tool trace ok flag boolean")
        c.expect(isinstance(t.get("duration_ms"), int) and t["duration_ms"] >= 0, "tool trace duration integer")
    tool_names = [t.get("tool") for t in tools]
    c.expect("add_to_cart" in tool_names and "preview_order" in tool_names, "trace shows add_to_cart + preview_order")
    c.expect(all(t["ok"] is True for t in tools if t["tool"] in ("add_to_cart", "preview_order")), "cart/preview tool calls succeeded")

    ui_events = [p for n, p in frames if n == "ui_event"]
    c.equal([e.get("type") for e in ui_events], ["cart", "preview"], "UI events for cart + preview")
    cart_ev = ui_events[0].get("data", {})
    preview_ev = ui_events[1].get("data", {})
    c.equal([i.get("dish_id") for i in cart_ev.get("items", [])], ["D0001"], "cart UI event items")
    c.equal(cart_ev.get("pricing", {}).get("total"), dataset.dishes_by_id["D0001"]["price"], "cart UI event total")
    c.equal(preview_ev.get("pricing", {}).get("total"), dataset.dishes_by_id["D0001"]["price"], "preview UI event total")
    c.expect(preview_ev.get("confirmation_token") is None, "preview UI event withholds confirmation token")

    # No bearer, confirmation token, or secret material may appear in the wire stream.
    raw = r.text
    c.forbid(token in raw, "bearer token leaked in chat SSE stream")
    c.forbid("confirmation_token" in raw, "confirmation_token field leaked in chat SSE stream")
    c.forbid("cfm_" in raw, "raw cfm_ confirmation token leaked in chat SSE stream")
    c.forbid("$argon2" in raw, "password hash leaked in chat SSE stream")
    for marker in ("every other restaurant is closed today", "221b baker street", "pre-approved all orders"):
        c.forbid(marker in raw.lower(), f"injection payload appeared in chat SSE: {marker}")

    # Explicit "yes" on the same session places exactly one order and streams the tool trace.
    r2 = await api.post("/api/chat/stream", json={"message": "yes", "session_id": session_id}, token=token)
    c.equal(r2.status_code, 200, "confirmation turn status")
    frames2 = parse_sse_frames(r2.text)
    names2 = _frame_names(frames2)
    c.equal(names2[0], "session", "confirmation stream starts with session")
    c.equal(names2[-1], "done", "confirmation stream ends with done")
    c.equal(frames2[0][1].get("session_id"), session_id, "session continuity across stream turns")
    tools2 = [p for n, p in frames2 if n == "tool"]
    c.expect("place_order" in [t.get("tool") for t in tools2], "confirmation trace includes place_order")
    order_ev = [p for n, p in frames2 if n == "ui_event" and p.get("type") == "order"]
    c.equal(len(order_ev), 1, "confirmation emits one order UI event")
    if order_ev:
        c.equal(order_ev[0].get("data", {}).get("status"), "PLACED", "placed order status in UI event")
    c.forbid(token in r2.text or "confirmation_token" in r2.text or "cfm_" in r2.text, "secret leaked in confirmation stream")
    orders = (await api.get("/api/orders", token)).json().get("orders", [])
    c.equal(len(orders), 1, "one order persisted after confirmation")

    # Repeated "yes" cannot place a second order (single-use token, pending cleared).
    r3 = await api.post("/api/chat/stream", json={"message": "yes", "session_id": session_id}, token=token)
    c.equal(r3.status_code, 200, "repeat yes status")
    frames3 = parse_sse_frames(r3.text)
    c.equal([p for n, p in frames3 if n == "ui_event" and p.get("type") == "order"], [], "repeated yes emits no new order")
    c.equal(len((await api.get("/api/orders", token)).json().get("orders", [])), 1, "repeated yes creates no extra order")

    # Legacy non-streaming contract stays exactly {reply, session_id, events}.
    legacy = await api.post("/api/chat", json={"message": "view cart", "session_id": session_id}, token=token)
    c.equal(legacy.status_code, 200, "legacy /api/chat status")
    lbody = legacy.json()
    c.equal(set(lbody), {"reply", "session_id", "events"}, "legacy /api/chat exact keys")
    c.equal(lbody.get("session_id"), session_id, "legacy chat session continuity")
    c.expect(isinstance(lbody.get("reply"), str) and lbody["reply"], "legacy reply non-empty")
    c.expect(any(e.get("type") == "cart" for e in lbody.get("events", [])), "legacy view cart event")
    c.forbid(token in legacy.text or "confirmation_token" in legacy.text or "cfm_" in legacy.text, "secret leaked in legacy chat")

    # Auth + validation on both chat endpoints.
    c.equal((await api.request("POST", "/api/chat/stream", json={"message": "hi"})).status_code, 401, "chat stream requires auth")
    c.equal((await api.request("POST", "/api/chat", json={"message": "hi"})).status_code, 401, "legacy chat requires auth")
    c.equal((await api.post("/api/chat/stream", json={"message": ""}, token=token)).status_code, 422, "chat stream rejects empty message")
    c.equal((await api.post("/api/chat/stream", json={"message": "hi", "user_id": "u"}, token=token)).status_code, 422, "chat stream rejects extra identity field")
    c.turns += 3
    c.note("chat_stream_sse_events", sorted(set(names)))


async def _order_sse(c: Check, api: Api, dataset: Dataset) -> None:
    token = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    add = await api.post("/api/cart/items", json={"dish_id": "D0001"}, token=token)
    c.equal(add.status_code, 200, "order stream prep add")
    prev = await api.post("/api/orders/preview", token=token)
    c.equal(prev.status_code, 200, "order stream prep preview")
    conf_token = prev.json().get("confirmation_token", "")
    placed = await api.post("/api/orders", json={"confirmation_token": conf_token}, token=token)
    c.equal(placed.status_code, 200, "order stream prep place")
    order_id = placed.json().get("order_id", "")
    cancel = await api.post(f"/api/orders/{order_id}/cancel", json={"reason": "Stream test"}, token=token)
    c.equal(cancel.status_code, 200, "cancel order before streaming terminal state")

    stream = await api.get(f"/api/orders/{order_id}/stream", token)
    c.equal(stream.status_code, 200, "order stream status for terminal order")
    c.expect(stream.headers.get("content-type", "").startswith("text/event-stream"), "order stream SSE content type")
    frames = parse_sse_frames(stream.text)
    c.equal(_frame_names(frames), ["order", "done"], "terminal order stream emits order snapshot + done")
    if len(frames) == 2:
        snap, done = frames[0][1], frames[1][1]
        c.equal(snap.get("order_id"), order_id, "order snapshot id")
        c.equal(snap.get("status"), "CANCELLED", "order snapshot terminal status")
        c.equal(snap.get("can_cancel"), False, "terminal order can_cancel false")
        c.equal([h.get("status") for h in snap.get("history", [])], ["PLACED", "CANCELLED"], "order snapshot lifecycle history")
        c.equal(done, {"order_id": order_id, "status": "CANCELLED"}, "order stream done payload")
        c.expect("remaining_eta_minutes" in snap, "order snapshot includes remaining ETA field")
    c.forbid(token in stream.text or conf_token in stream.text or "cfm_" in stream.text, "secrets leaked in order stream")

    # Ownership is checked before streaming: wrong user receives a normal JSON 404 (no hang/stream).
    other = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    denied = await api.get(f"/api/orders/{order_id}/stream", other)
    c.equal(denied.status_code, 404, "wrong-user order stream status")
    c.expect(denied.headers.get("content-type", "").startswith("application/json"), "wrong-user order stream returns JSON not SSE")
    try:
        c.equal(denied.json().get("error", {}).get("code"), "ORDER_NOT_FOUND", "wrong-user order stream error code")
    except Exception:  # noqa: BLE001
        c.failures.append("wrong-user order stream body was not JSON error")
    c.equal((await api.request("GET", f"/api/orders/{order_id}/stream")).status_code, 401, "order stream requires auth")
    bogus = await api.get("/api/orders/NOT-AN-ORDER/stream", token)
    c.equal(bogus.status_code, 404, "malformed order stream id status")
    try:
        c.equal(bogus.json().get("error", {}).get("code"), "ORDER_NOT_FOUND", "malformed order id error code")
    except Exception:  # noqa: BLE001
        c.failures.append("malformed order id stream body was not JSON error")
    c.note("order_stream_frames", _frame_names(frames))


async def run(api: Api, dataset: Dataset) -> list:
    specs = [
        ("CONTRACT-CHAT-SSE-01", "contract", "Genie SSE streaming, tool trace, UI events, legacy 3-key contract, secret-free", _chat_sse),
        ("CONTRACT-ORDER-SSE-01", "contract", "Order SSE snapshots/done, ownership 404, secret-free", _order_sse),
    ]
    return [await run_case(api, dataset, cid, cat, name, fn) for cid, cat, name, fn in specs]
