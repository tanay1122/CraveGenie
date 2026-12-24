"""Genie conversational agent: LangGraph graph + deterministic planner + confirmation gate.

Design:
- The LLM (optional) never calls `place_order`. A deterministic planner maps the
  user's message to shared service calls (search/menu/cart/preview/preferences).
- Placement happens only in the dedicated `place_node` after an explicit
  affirmative reply to a preview token stored server-side. Orders above the
  high-value threshold require a second explicit confirmation.
- Sessions are in-process memory keyed by (user_id, session_id).
- `run_agent_detailed` also returns a readable, secret-free tool-call trace used
  by the SSE chat stream (`POST /api/chat/stream`).
"""
from __future__ import annotations

import re
import time
import uuid
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select

from ..config import Settings
from ..errors import AppError
from ..models import Restaurant, User
from ..rules import DATASET_ALLERGENS, DATASET_CITIES
from ..runtime import get_runtime
from ..schemas import (
    AddToCartInput,
    GetMenuInput,
    PlaceOrderInput,
    ReorderRequest,
    SearchRestaurantsInput,
)
from . import cart as cart_service
from . import catalog as catalog_service
from . import orders as orders_service
from . import preferences as preferences_service
from .auth import get_user_allergens

# ---------------------------------------------------------------------------
# Session store (in-process; keyed by (user_id, session_id))
# ---------------------------------------------------------------------------
_SESSIONS: dict[tuple[str, str], dict[str, Any]] = {}


def _blank_session() -> dict[str, Any]:
    return {
        "pending": None,
        "awaiting": None,
        "last_dish_id": None,
        "last_dish_name": None,
        "last_order_id": None,
        "history": [],
    }


def reset_sessions() -> None:
    _SESSIONS.clear()


# ---------------------------------------------------------------------------
# Small deterministic NLU helpers
# ---------------------------------------------------------------------------
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "a couple": 2, "couple": 2,
}
_CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "madras": "Chennai", "new delhi": "Delhi"}

_STOPWORDS = {
    "a", "an", "the", "me", "my", "i", "im", "i'm", "am", "is", "are", "was", "were", "be",
    "want", "would", "like", "need", "get", "give", "order", "orders", "ordered", "ordering",
    "please", "some", "something", "nice", "anything", "whatever", "everything", "else",
    "they", "them", "recommend", "recommends", "for", "of", "to", "in", "at", "on", "with",
    "without", "no", "not", "and", "or", "but", "under", "below", "less", "more", "most",
    "than", "within", "max", "maximum", "budget", "rupees", "rs", "inr", "arrives", "arrive",
    "arriving", "min", "mins", "minute", "minutes", "by", "office", "home", "light", "lunch",
    "dinner", "breakfast", "snack", "food", "meal", "plate", "bowl", "portion", "veg",
    "vegetarian", "vegan", "jain", "nonveg", "eggetarian", "allergic", "allergy", "free",
    "cuisine", "restaurant", "restaurants", "show", "find", "search", "list", "open", "now",
    "available", "options", "option", "alternative", "alternatives", "choice", "menu", "cart",
    "items", "item", "dish", "dishes", "add", "make", "it", "this", "that", "what", "whats",
    "what's", "do", "does", "can", "could", "you", "your", "we", "our", "us", "from", "about",
    "have", "has", "any", "good", "tasty", "yummy", "best", "spicy", "spice", "spices", "mild",
    "milder", "spicier", "spiciest", "hot", "hotter", "reduce", "increase", "lower", "higher",
    "extra", "swap", "replace", "remove", "removing", "drop", "delete", "clear", "empty", "edit",
    "change", "update", "another", "different", "other", "instead", "checkout", "preview",
    "review", "usual", "again", "reorder", "repeat", "favorite", "favourite", "favorites",
    "favourites", "preferences", "preference", "history", "past", "previous", "last", "please",
    "thanks", "thank", "ok", "okay", "yes", "no", "one", "two", "three", "four", "five", "six",
    "seven", "eight", "nine", "ten", "couple", "both", "also", "just", "really", "very", "much",
    "peanut", "peanuts", "groundnut", "groundnuts", "dairy", "gluten", "soy", "soya", "shellfish",
    "tree_nut", "treenut", "chinese", "dessert", "desserts", "sweet", "sweets", "healthy",
    "seafood", "street", "north", "south", "indian", "delivery", "deliver", "near", "nearby",
    "around",
}
# (Kept explicit above so tokens like "egg", "biryani", "paneer" remain searchable dish words.)

_AMBIGUOUS_WORDS = {"something", "nice", "anything", "whatever", "surprise", "good", "tasty", "yummy", "food"}

_ALLERGEN_KEYWORDS: dict[str, str] = {
    "prawn": "shellfish", "prawns": "shellfish", "shrimp": "shellfish", "crab": "shellfish",
    "lobster": "shellfish", "shellfish": "shellfish", "egg": "egg", "eggs": "egg", "omelette": "egg",
    "peanut": "peanut", "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "paneer": "dairy", "cheese": "dairy", "milk": "dairy", "curd": "dairy", "yogurt": "dairy",
    "butter": "dairy", "cream": "dairy", "ghee": "dairy", "gluten": "gluten", "wheat": "gluten",
    "soy": "soy", "soya": "soy", "tofu": "soy", "almond": "tree_nut", "cashew": "tree_nut",
    "pistachio": "tree_nut", "walnut": "tree_nut",
}

# Used only to remove self-declared allergy phrases ("I am allergic to soy",
# "no peanuts", "gluten free", "without dairy") before the keyword guard. The
# profile allergens remain authoritative on the server.
_ALLERGEN_TERM_PATTERN = (
    r"(?:peanuts?|groundnuts?|dairy(?:\s+products?)?|milk(?:\s+products?)?|eggs?|gluten|wheat|"
    r"soy(?:beans?)?|soya|shellfish|prawns?|shrimp|crab|lobster|"
    r"tree[\s_-]?nuts?|treenuts?|almonds?|cashews?|pistachios?|walnuts?|"
    r"paneer|cheese|curd|yogurt|butter|cream|ghee|tofu)"
)


def _strip_allergen_declarations(text: str) -> str:
    """Remove phrases that *declare* an allergy rather than request that food."""
    term = _ALLERGEN_TERM_PATTERN
    listed = rf"{term}(?:\s*(?:,|and|or)\s*{term})*"
    patterns = (
        rf"\b(?:i\s+am|i'm|im|we\s+are|we're)\s+allergic\s+to\s+{listed}",
        rf"\b(?:allergic\s+to|allergy\s+to|intolerant\s+to)\s+{listed}",
        rf"\b(?:no|without|avoid|free\s+of|free\s+from)\s+{listed}",
        rf"\b{listed}\s*[-\s]?free\b",
    )
    out = text
    for pattern in patterns:
        out = re.sub(pattern, " ", out)
    return re.sub(r"\s+", " ", out).strip()


def _norm(text: str) -> str:
    t = re.sub(r"[^\w\s']", " ", text.lower())
    return re.sub(r"\s+", " ", t).strip()


def _is_affirmative(text: str) -> bool:
    t = _norm(text)
    if not t:
        return False
    padded = f" {t} "
    for neg in (" no ", " not ", " dont ", " don't ", " wait ", " cancel ", " change ", " edit ", " stop ", " instead "):
        if neg in padded:
            return False
    if t in {
        "yes", "y", "yeah", "yep", "confirm", "confirmed", "ok", "okay", "sure", "go ahead", "do it",
        "proceed", "place it", "place order", "place the order", "confirm it", "confirm order",
        "confirm high value", "confirm high value order", "confirm again", "yes confirm",
        "yes confirm high value", "yes place it", "yes place the order",
    }:
        return True
    return t.startswith(("yes ", "yeah ", "yep ", "confirm ", "place it", "place the order", "place order", "go ahead", "proceed"))


def _is_negative(text: str) -> bool:
    t = _norm(text)
    if not t:
        return False
    if t in {"no", "nope", "nah", "not yet", "wait", "cancel", "stop", "change", "edit", "dont", "don't"}:
        return True
    return t.startswith(("no ", "nope", "not now", "not yet", "don t", "don't", "dont ", "cancel ", "wait ", "change ", "edit ", "stop "))


def _stem(word: str) -> str:
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("es") and not w.endswith(("ses", "xes", "zes")):
        if w.endswith("is") or w.endswith("es") and w[:-2].isalpha() and len(w) > 4 and w.endswith("es") and w[-3] not in "sxz":
            return w[:-2] if w.endswith("es") and w[-3] in "tdrkn" else w[:-1]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _name_tokens(name: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z]+", name.lower())}


def _food_tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z]+", text.lower())
    out: list[str] = []
    for w in words:
        if len(w) < 2 or w in _STOPWORDS:
            continue
        if w in _CITY_ALIASES or w in (c.lower() for c in DATASET_CITIES):
            continue
        stemmed = _stem(w)
        if stemmed in _STOPWORDS:
            continue
        if stemmed and stemmed not in out:
            out.append(stemmed)
    return out


def _find_city(text: str) -> str | None:
    low = text.lower()
    for c in DATASET_CITIES:
        if re.search(rf"\b{re.escape(c.lower())}\b", low):
            return c
    for alias, city in _CITY_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", low):
            return city
    return None


def _find_cuisine(text: str) -> str | None:
    low = text.lower()
    if "chinese" in low:
        return "Chinese"
    if "dessert" in low or "sweet" in low or "mithai" in low:
        return "Desserts"
    if "north indian" in low:
        return "North Indian"
    if "south indian" in low:
        return "South Indian"
    if "street food" in low or "chaat" in low:
        return "Street Food"
    if "healthy" in low or "salad" in low:
        return "Healthy"
    if "seafood" in low and not any(k in low for k in ("prawn", "fish", "curry")):
        return "Seafood"
    return None


def _extract_budget(text: str) -> int | None:
    low = text.lower()
    m = re.search(
        r"(?:under|below|less than|within|max(?:imum)?|budget(?: of)?|upto|up to|no more than|<=)\s*(?:rs\.?|₹|inr)?\s*(\d+)",
        low,
    )
    if m:
        return int(m.group(1))
    m = re.search(r"(?:rs\.?|₹|inr)\s*(\d+)", low)
    if m:
        return int(m.group(1))
    return None


def _extract_max_eta(text: str) -> int | None:
    low = text.lower()
    m = re.search(r"(?:arrives? in|arrive in|within|eta(?: of)?|in)\s*(\d+)\s*(?:min|mins|minutes)\b", low)
    return int(m.group(1)) if m else None


def _extract_quantity(text: str) -> int:
    low = text.lower()
    m = re.search(r"\border\s+(\d+)\b", low)
    if m:
        return int(m.group(1))
    m = re.search(r"\bfor\s+(two|three|four|five|six|seven|eight|nine|ten|\d+)\b", low)
    if m:
        tok = m.group(1)
        return int(tok) if tok.isdigit() else _NUMBER_WORDS.get(tok, 1)
    m = re.search(r"\b(\d+)\s+(?:x\s+)?(?:paneer|chicken|prawn|egg|veg|jain|dish|dishes|plates|bowls|portions)\b", low)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(?:add|get|want|need)\s+(\d+)\b", low)
    if m:
        return int(m.group(1))
    return 1


def _extract_make_it_quantity(text: str) -> int | None:
    m = re.search(r"\bmake it\s+(two|three|four|five|six|seven|eight|nine|ten|\d+)\b", text.lower())
    if not m:
        return None
    tok = m.group(1)
    return int(tok) if tok.isdigit() else _NUMBER_WORDS.get(tok, 1)


def _extract_order_id(text: str) -> str | None:
    m = re.search(r"\bCG-[A-Z0-9]{6,12}\b", text.upper())
    return m.group(0) if m else None


def _extract_restaurant_phrase(text: str) -> str | None:
    m = re.search(
        r"\bfrom\s+([a-z0-9][a-z0-9\s&'.-]{1,70}?)(?:\s*,|\s+whatever|\s+and\s+|\s+please|\s+who|\s*$)",
        text.strip(),
        re.IGNORECASE,
    )
    if m:
        phrase = m.group(1).strip(" .,-")
        if phrase and phrase.lower() not in {"my cart", "the menu"}:
            return phrase
    return None


def _extract_taste_edit(text: str) -> str | None:
    if re.search(
        r"\b(?:milder|less\s+spicy|less\s+spice|reduce\s+(?:the\s+)?(?:spice|spiciness|heat)|not\s+so\s+spicy|lower\s+(?:the\s+)?(?:spice|heat))\b",
        text,
    ):
        return "milder"
    if re.search(
        r"\b(?:spicier|more\s+spicy|extra\s+spicy|increase\s+(?:the\s+)?(?:spice|spiciness|heat)|hotter)\b",
        text,
    ):
        return "spicier"
    if re.search(
        r"\b(?:another\s+(?:option|one|dish)|something\s+else|different\s+(?:dish|option)|other\s+option)\b",
        text,
    ):
        return "another"
    return None


def _parse_swap(text_raw: str) -> tuple[str, str] | None:
    m = re.search(
        r"\b(?:swap|replace|change)\s+(.+?)\s+(?:for|with)\s+(.+?)\s*[.!?]*$",
        text_raw.strip(),
        re.IGNORECASE,
    )
    if not m:
        return None
    old_phrase, new_phrase = m.group(1).strip(), m.group(2).strip()
    if not old_phrase or not new_phrase:
        return None
    if re.sub(r"\s+", " ", old_phrase.lower()) in {"cart", "the cart", "my cart"}:
        return None
    if re.search(r"\bcart\b", old_phrase.lower()):
        return None
    return old_phrase, new_phrase


def _is_replace_cart_confirmation(text: str) -> bool:
    if text in {"replace", "replace cart", "yes replace", "yes replace cart", "confirm replace cart"}:
        return True
    return bool(re.search(r"\breplace\s+(?:the\s+|my\s+)?cart\b", text))


# ---------------------------------------------------------------------------
# Event/card builders and tool trace helpers
# ---------------------------------------------------------------------------
def _error_event(e: AppError) -> dict:
    return {"type": "error", "data": {"code": e.code, "message": e.message}}


def _preview_card(preview) -> dict:
    data = preview.model_dump(mode="json")
    data.pop("confirmation_token", None)  # never expose raw token to UI/history
    return {"type": "preview", "data": data}


def _cart_summary(cart) -> str:
    if not cart.items:
        return "Your cart is empty."
    parts = [f"{i.quantity} × {i.name} (₹{i.line_total})" for i in cart.items]
    rest = f" from {cart.restaurant.name}" if cart.restaurant else ""
    text = "; ".join(parts) + rest + f". Total ₹{cart.pricing.total}."
    if cart.budget.limit is not None:
        text += f" Budget limit ₹{cart.budget.limit}, remaining ₹{cart.budget.remaining}."
    if cart.warnings:
        text += " Note: " + "; ".join(cart.warnings) + "."
    return text


def _status_summary(tracked) -> str:
    hist = " → ".join(h.status for h in tracked.history)
    text = f"Order {tracked.order_id} is {tracked.status}. Timeline: {hist}. Total ₹{tracked.pricing.total}."
    if tracked.status == "DELIVERED":
        text += " Delivered."
    elif tracked.status == "CANCELLED":
        text += " Cancelled."
    else:
        text += f" Estimated remaining time about {tracked.remaining_eta_minutes} min."
    if tracked.can_cancel:
        text += " You can still cancel it by saying 'cancel order'."
    return text


def _trace_entry(
    tool: str,
    arguments: dict[str, Any],
    ok: bool,
    started: float,
    *,
    summary: str | None = None,
    error: dict[str, Any] | None = None,
) -> dict:
    cleaned = {k: v for k, v in (arguments or {}).items() if v is not None}
    return {
        "tool": tool,
        "arguments": cleaned,
        "ok": bool(ok),
        "summary": summary,
        "error": error,
        "duration_ms": max(0, int((time.perf_counter() - started) * 1000)),
    }


def _trace_exc(tool: str, arguments: dict[str, Any], started: float, exc: AppError) -> dict:
    return _trace_entry(
        tool, arguments, False, started, error={"code": exc.code, "message": exc.message}
    )


def _second_confirmation_note(preview) -> str:
    if not preview.requires_high_value_confirmation:
        return ""
    return (
        f" Because the total is above ₹{preview.high_value_threshold}, "
        "I will ask you to confirm one more time before placing it."
    )


def _activate_preview(sd: dict, preview, *, dish_id: str | None = None, dish_name: str | None = None) -> None:
    sd["pending"] = {
        "token": preview.confirmation_token,
        "total": preview.pricing.total,
        "requires_high_value": bool(preview.requires_high_value_confirmation),
        "stage": 1,
        "dish_id": dish_id if dish_id is not None else sd.get("last_dish_id"),
        "dish_name": dish_name if dish_name is not None else sd.get("last_dish_name"),
        "restaurant_name": preview.restaurant.name,
    }
    if dish_id is not None:
        sd["last_dish_id"] = dish_id
    if dish_name is not None:
        sd["last_dish_name"] = dish_name
    sd["awaiting"] = None


def _edit_confirmation_reply(lead: str, preview) -> str:
    return (
        f"{lead} Total ₹{preview.pricing.total}. "
        "Shall I place this order? Reply 'yes' to confirm, or tell me what to change."
        + _second_confirmation_note(preview)
    )


# ---------------------------------------------------------------------------
# Traced wrappers over the shared service layer (used by REST, MCP and agent)
# ---------------------------------------------------------------------------
async def _traced_add_to_cart(session, user, allergens, inp: AddToCartInput, now, trace: list[dict]):
    args = {"dish_id": inp.dish_id, "quantity": inp.quantity, "replace_cart": inp.replace_cart}
    started = time.perf_counter()
    try:
        out = await cart_service.add_to_cart(session, user, allergens, inp, now)
    except AppError as e:
        trace.append(_trace_exc("add_to_cart", args, started, e))
        raise
    trace.append(
        _trace_entry(
            "add_to_cart", args, True, started,
            summary=f"{out.added['line_quantity']} × {out.added['name']} in cart (total ₹{out.cart.pricing.total})",
        )
    )
    return out


async def _traced_preview_order(session, user, allergens, settings: Settings, now, trace: list[dict]):
    started = time.perf_counter()
    try:
        preview = await orders_service.preview_order(session, user, allergens, settings, now)
    except AppError as e:
        trace.append(_trace_exc("preview_order", {}, started, e))
        raise
    trace.append(
        _trace_entry(
            "preview_order", {}, True, started,
            summary=(
                f"Total ₹{preview.pricing.total}, ETA {preview.eta.total_minutes} min, "
                f"expires in {preview.expires_in_seconds}s"
            ),
        )
    )
    return preview


async def _traced_view_cart(session, user, allergens, trace: list[dict]):
    started = time.perf_counter()
    try:
        view = await cart_service.build_cart_view(session, user, allergens)
    except AppError as e:
        trace.append(_trace_exc("view_cart", {}, started, e))
        raise
    summary = "Cart is empty" if not view.items else f"{view.item_count} item(s), total ₹{view.pricing.total}"
    trace.append(_trace_entry("view_cart", {}, True, started, summary=summary))
    return view


async def _traced_get_menu(session, user, allergens, restaurant_id: str, settings: Settings, trace: list[dict]):
    args = {"restaurant_id": restaurant_id}
    started = time.perf_counter()
    try:
        menu = await catalog_service.get_menu(
            session, user, allergens, GetMenuInput(restaurant_id=restaurant_id), settings
        )
    except AppError as e:
        trace.append(_trace_exc("get_menu", args, started, e))
        raise
    trace.append(
        _trace_entry("get_menu", args, True, started, summary=f"{menu.count} dishes ({menu.safe_count} safe)")
    )
    return menu


async def _traced_search_restaurants(session, user, allergens, inp: SearchRestaurantsInput, settings: Settings, trace: list[dict]):
    args = {
        "city": inp.city,
        "cuisine": inp.cuisine,
        "query": inp.query,
        "open_only": inp.open_only,
        "limit": inp.limit,
    }
    started = time.perf_counter()
    try:
        res = await catalog_service.search_restaurants(session, user, allergens, inp, settings)
    except AppError as e:
        trace.append(_trace_exc("search_restaurants", args, started, e))
        raise
    summary = (
        f"{res.total} matching restaurant(s) in {inp.city}"
        if res.city_supported
        else f"City not supported: {inp.city}"
    )
    trace.append(_trace_entry("search_restaurants", args, True, started, summary=summary))
    return res


async def _traced_set_quantity(session, user, allergens, dish_id: str, quantity: int, now, trace: list[dict]):
    args = {"dish_id": dish_id, "quantity": quantity}
    started = time.perf_counter()
    try:
        view = await cart_service.set_cart_item_quantity(session, user, allergens, dish_id, quantity, now)
    except AppError as e:
        trace.append(_trace_exc("update_cart_item", args, started, e))
        raise
    summary = "Removed from cart" if quantity == 0 else f"Quantity set to {quantity}"
    trace.append(_trace_entry("update_cart_item", args, True, started, summary=summary))
    return view


async def _traced_replace_cart_item(
    session, user, allergens, old_dish_id: str, new_dish_id: str, quantity: int | None, now, trace: list[dict]
):
    args = {"action": "swap", "old_dish_id": old_dish_id, "new_dish_id": new_dish_id, "quantity": quantity}
    started = time.perf_counter()
    try:
        view = await cart_service.replace_cart_item(
            session, user, allergens, old_dish_id, new_dish_id, quantity, now
        )
    except AppError as e:
        trace.append(_trace_exc("update_cart_item", args, started, e))
        raise
    trace.append(
        _trace_entry(
            "update_cart_item", args, True, started,
            summary=f"Swapped {old_dish_id} → {new_dish_id} (total ₹{view.pricing.total})",
        )
    )
    return view


async def _traced_track_order(session, user, order_id: str, settings: Settings, now, trace: list[dict]):
    args = {"order_id": order_id}
    started = time.perf_counter()
    try:
        tracked = await orders_service.track_order(session, user, order_id, settings, now)
    except AppError as e:
        trace.append(_trace_exc("track_order", args, started, e))
        raise
    trace.append(
        _trace_entry(
            "track_order", args, True, started,
            summary=f"{tracked.order_id} is {tracked.status} (ETA {tracked.remaining_eta_minutes} min)",
        )
    )
    return tracked


async def _traced_cancel_order(
    session, user, order_id: str, reason: str | None, settings: Settings, now, trace: list[dict]
):
    args = {"order_id": order_id, "reason": reason}
    started = time.perf_counter()
    try:
        out = await orders_service.cancel_order(session, user, order_id, reason, settings, now)
    except AppError as e:
        trace.append(_trace_exc("cancel_order", args, started, e))
        raise
    trace.append(_trace_entry("cancel_order", args, True, started, summary=f"{out.order_id} cancelled"))
    return out


async def _traced_get_preferences(session, user, trace: list[dict]):
    started = time.perf_counter()
    try:
        prefs = await preferences_service.get_preferences(session, user)
    except AppError as e:
        trace.append(_trace_exc("get_preferences", {}, started, e))
        raise
    fav = prefs.favorite_dish.name if prefs.favorite_dish else None
    summary = f"{prefs.total_orders} past non-cancelled order(s)" + (f", favorite {fav}" if fav else "")
    trace.append(_trace_entry("get_preferences", {}, True, started, summary=summary))
    return prefs


async def _traced_reorder(
    session, user, allergens, inp: ReorderRequest, now, trace: list[dict]
):
    args = {"restaurant_id": inp.restaurant_id, "replace_cart": inp.replace_cart}
    started = time.perf_counter()
    try:
        cart = await preferences_service.reorder_usual(session, user, allergens, inp, now)
    except AppError as e:
        trace.append(_trace_exc("reorder", args, started, e))
        raise
    trace.append(
        _trace_entry(
            "reorder", args, True, started,
            summary=f"{cart.item_count} item(s) in cart, total ₹{cart.pricing.total}",
        )
    )
    return cart


# ---------------------------------------------------------------------------
# Planner helpers (DB-backed)
# ---------------------------------------------------------------------------
async def _city_pool(session, user, allergens, city: str, settings: Settings):
    """Return (restaurants, pool) or (None, None) if city unsupported. Pool = open + safe dishes."""
    restaurants = list(
        (await session.execute(select(Restaurant).where(func.lower(Restaurant.city) == city.lower()))).scalars().all()
    )
    if not restaurants:
        return None, None
    location = await catalog_service.resolve_user_location(session, user)
    if location is None:
        raise AppError(
            "LOCATION_UNAVAILABLE",
            "I need a delivery location to estimate ETA. Set your profile city to one of the supported cities or add coordinates.",
            {"supported_cities": list(DATASET_CITIES)},
        )
    menus = await catalog_service._load_city_menu(session, user, allergens, restaurants, location, settings)
    pool = []
    for r in restaurants:
        if not r.is_open:
            continue
        for d in menus.get(r.id, []):
            if d.safe_for_user:
                pool.append((r, d))
    return restaurants, pool


def _alternatives_text(pool, budget: int | None, max_eta: int | None, exclude_keywords: list[str]) -> str:
    alts = []
    for r, d in pool:
        low = d.name.lower()
        if any(k in low for k in exclude_keywords):
            continue
        if budget is not None and d.price > budget:
            continue
        if max_eta is not None and d.eta_minutes > max_eta:
            continue
        alts.append((r, d))
    alts.sort(key=lambda x: (-x[1].rating, -x[0].rating, x[1].price, x[1].id))
    seen_names: set[str] = set()
    picked = []
    for r, d in alts:
        key = d.name.lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        picked.append((r, d))
        if len(picked) >= 2:
            break
    if not picked:
        return ""
    items = ", ".join(f"{d.name} (₹{d.price}) at {r.name}" for r, d in picked)
    return f" Some safe options from real menu data: {items}. Would you like one of these?"


async def _resolve_alternatives(session, user, allergens, city: str, settings: Settings, budget, max_eta, exclude):
    try:
        restaurants, pool = await _city_pool(session, user, allergens, city, settings)
    except AppError:
        return ""
    if not pool:
        return ""
    return _alternatives_text(pool, budget, max_eta, exclude)


async def _do_add_and_preview(
    session, user, allergens, sd: dict, *, dish_id: str, quantity: int, replace_cart: bool,
    settings: Settings, now: datetime, trace: list[dict],
):
    """Adds a dish and previews the order. Raises AppError on policy/cart failures."""
    added = await _traced_add_to_cart(
        session, user, allergens, AddToCartInput(dish_id=dish_id, quantity=quantity, replace_cart=replace_cart), now, trace
    )
    preview = await _traced_preview_order(session, user, allergens, settings, now, trace)
    events = [
        {"type": "cart", "data": added.cart.model_dump(mode="json")},
        _preview_card(preview),
    ]
    dish_name = added.added["name"]
    line_qty = added.added["line_quantity"]
    rest_name = preview.restaurant.name
    if preview.requires_high_value_confirmation:
        second = (
            f" Because the total is above ₹{preview.high_value_threshold}, I will ask you to confirm one more time before placing it."
        )
    else:
        second = ""
    reply = (
        f"I've added {line_qty} × {dish_name} from {rest_name}. "
        f"Total ₹{preview.pricing.total} (subtotal ₹{preview.pricing.subtotal}), "
        f"estimated arrival about {preview.eta.total_minutes} min. "
        "Shall I place this order? Reply 'yes' to confirm, or tell me what to change." + second
    )
    _activate_preview(sd, preview, dish_id=dish_id, dish_name=dish_name)
    return events, reply


async def _do_reorder_and_preview(
    session, user, allergens, sd: dict, settings: Settings, now: datetime, trace: list[dict],
    *, replace_cart: bool = False, restaurant_id: str | None = None,
):
    inp = ReorderRequest(restaurant_id=restaurant_id, replace_cart=replace_cart)
    cart = await _traced_reorder(session, user, allergens, inp, now, trace)
    preview = await _traced_preview_order(session, user, allergens, settings, now, trace)
    events = [
        {"type": "cart", "data": cart.model_dump(mode="json")},
        _preview_card(preview),
    ]
    if len(cart.items) == 1:
        _activate_preview(sd, preview, dish_id=cart.items[0].dish_id, dish_name=cart.items[0].name)
    else:
        _activate_preview(sd, preview)
    items_text = "; ".join(f"{i.quantity} × {i.name} (₹{i.line_total})" for i in cart.items)
    reply = (
        f"Welcome back! I've rebuilt your usual order from {preview.restaurant.name}: {items_text}. "
        f"Total ₹{preview.pricing.total}, estimated arrival about {preview.eta.total_minutes} min. "
        "Shall I place this order? Reply 'yes' to confirm, or tell me what to change."
        + _second_confirmation_note(preview)
    )
    return events, reply


def _find_menu_dish(dishes, phrase: str):
    if not phrase:
        return None
    id_match = re.search(r"\bD\d{4}\b", phrase.upper())
    if id_match:
        return next((d for d in dishes if d.id == id_match.group(0)), None)
    tokens = _food_tokens(phrase)
    if not tokens:
        return None
    exact = [d for d in dishes if all(t in _name_tokens(d.name) for t in tokens)]
    if not exact:
        return None
    exact.sort(key=lambda d: (-d.rating, d.price, d.id))
    return exact[0]


def _resolve_cart_line(items, sd: dict, phrase: str | None):
    if phrase:
        id_match = re.search(r"\bD\d{4}\b", phrase.upper())
        if id_match:
            found = next((i for i in items if i.dish_id == id_match.group(0)), None)
            if found is not None:
                return found
        tokens = _food_tokens(phrase)
        if tokens:
            exact = [i for i in items if all(t in _name_tokens(i.name) for t in tokens)]
            if exact:
                return exact[0]
            partial = [i for i in items if any(t in _name_tokens(i.name) for t in tokens)]
            if len(partial) == 1:
                return partial[0]
            if partial:
                partial.sort(key=lambda i: -sum(1 for t in tokens if t in _name_tokens(i.name)))
                return partial[0]
            return None
    if sd.get("last_dish_id"):
        last = next((i for i in items if i.dish_id == sd["last_dish_id"]), None)
        if last is not None:
            return last
    if len(items) == 1:
        return items[0]
    return None


def _swap_fits_budget(user, items, old_line, new_dish) -> bool:
    if user.budget is None:
        return True
    subtotal = sum(i.quantity * i.unit_price for i in items)
    new_subtotal = subtotal - old_line.quantity * old_line.unit_price + old_line.quantity * new_dish.price
    return new_subtotal <= user.budget


def _out(
    events: list[dict],
    reply: str,
    *,
    place_token: str | None = None,
    place_high_value: bool = False,
) -> dict:
    return {
        "events": events,
        "reply": reply,
        "place_token": place_token,
        "place_high_value": place_high_value,
    }


# ---------------------------------------------------------------------------
# Planner: executes everything except final placement
# ---------------------------------------------------------------------------
async def _plan(state: "AgentState") -> dict:
    rt = get_runtime()
    settings = rt.settings
    now = state["now"]
    message = state["message"].strip()
    text = _norm(message)
    sd = state["session_data"]
    trace = state.setdefault("trace", [])

    events: list[dict] = []

    async with rt.sessionmaker() as session:
        user = await session.get(User, state["user_id"])
        if user is None:
            raise AppError("ORDER_NOT_FOUND", "Authenticated user not found.")
        allergens = await get_user_allergens(session, user.id)

        explicit_cancel = bool(
            re.search(r"\bcancel\s+(?:my\s+|the\s+)?order\b|\bcancel\s+CG-", text)
        ) or (("cancel" in text) and _extract_order_id(message) is not None)

        # 1) Pending confirmation gate ------------------------------------------------
        pending = sd.get("pending")
        if pending and not explicit_cancel:
            if _is_affirmative(text):
                if pending.get("requires_high_value") and pending.get("stage", 1) == 1:
                    pending["stage"] = 2
                    sd["pending"] = pending
                    return _out(
                        [],
                        (
                            f"Your order total is ₹{pending['total']}, which is above ₹{pending.get('threshold', settings.high_value_threshold)}. "
                            "Please confirm one more time: reply 'yes, confirm high value order' to place it, or 'no' to edit."
                        ),
                    )
                token = pending["token"]
                high_conf = bool(pending.get("requires_high_value") and pending.get("stage") == 2)
                sd["pending"] = None
                return _out([], "", place_token=token, place_high_value=high_conf)
            if _is_negative(text):
                sd["pending"] = None
                return _out(
                    [],
                    "No problem — I haven't placed the order. Tell me what you'd like to change, or view your cart anytime.",
                )
            # Any other message clears pending confirmation and is processed as a new/editing request.
            sd["pending"] = None

        # 2) Greeting / help -----------------------------------------------------------
        if text in {"hi", "hello", "hey", "help", "namaste"} or text.startswith(("hi ", "hello ", "hey ")):
            return _out(
                [],
                "Hi! I'm your CraveGenie. Tell me what you're craving (dish, cuisine, budget, or city) and I'll find safe options from real menus. You can also ask to 'view cart', 'track my order', or 'cancel order'.",
            )

        # 3) Cancel order -------------------------------------------------------------
        if explicit_cancel or (("cancel" in text) and ("order" in text or sd.get("last_order_id"))):
            sd["pending"] = None
            order_id = _extract_order_id(message) or sd.get("last_order_id")
            if not order_id:
                active = [o for o in await orders_service.list_orders(session, user, settings, now) if o.can_cancel]
                if active:
                    order_id = active[0].order_id
                else:
                    return _out(
                        [],
                        "Which order would you like to cancel? There is no active order on your account right now.",
                    )
            reason = "Cancelled via chat" if not message.lower().strip() == "cancel" else None
            try:
                await _traced_cancel_order(session, user, order_id, reason, settings, now, trace)
                tracked = await _traced_track_order(session, user, order_id, settings, now, trace)
                events.append({"type": "order", "data": tracked.model_dump(mode="json")})
                sd["awaiting"] = None
                return _out(events, f"Order {order_id} has been cancelled. " + _status_summary(tracked))
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)

        # 4) Track order --------------------------------------------------------------
        if "track" in text or "order status" in text or "where is my order" in text or (
            _extract_order_id(message) and not any(k in text for k in ("cancel", "menu"))
        ):
            order_id = _extract_order_id(message) or sd.get("last_order_id")
            if not order_id:
                existing = await orders_service.list_orders(session, user, settings, now)
                if existing:
                    order_id = existing[0].order_id
                else:
                    return _out([], "You don't have any orders yet. Which order would you like to track?")
            try:
                tracked = await _traced_track_order(session, user, order_id, settings, now, trace)
                events.append({"type": "order", "data": tracked.model_dump(mode="json")})
                return _out(events, _status_summary(tracked))
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)

        # 5) Checkout / review cart preview (never places without explicit yes) --------
        checkout_intent = bool(
            re.search(
                r"\b(?:checkout|check\s*out|preview\s+(?:my\s+|the\s+)?order|"
                r"review\s+(?:my\s+|the\s+)?(?:cart|order)|"
                r"place\s+(?:my\s+|the\s+)?order|order\s+summary)\b",
                text,
            )
        )
        if checkout_intent:
            try:
                cart_view = await _traced_view_cart(session, user, allergens, trace)
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)
            cart_event = {"type": "cart", "data": cart_view.model_dump(mode="json")}
            if not cart_view.items:
                return _out(
                    [cart_event],
                    "Your cart is empty — add a dish first and I'll preview the order before you confirm.",
                )
            try:
                preview = await _traced_preview_order(session, user, allergens, settings, now, trace)
            except AppError as e:
                events.append(cart_event)
                events.append(_error_event(e))
                return _out(events, e.message)
            _activate_preview(sd, preview)
            events.extend([cart_event, _preview_card(preview)])
            items_text = "; ".join(f"{i.quantity} × {i.name} (₹{i.line_total})" for i in preview.items)
            reply = (
                f"Here's your order preview from {preview.restaurant.name}: {items_text}. "
                f"Total ₹{preview.pricing.total}, estimated arrival about {preview.eta.total_minutes} min. "
                "Shall I place this order? Reply 'yes' to confirm, or tell me what to change."
                + _second_confirmation_note(preview)
            )
            return _out(events, reply)

        # 6) View cart ----------------------------------------------------------------
        if text in {"cart", "view cart", "show cart", "my cart"} or (
            "cart" in text and any(k in text for k in ("what", "whats", "view", "show", "in my", "my cart"))
        ):
            view = await _traced_view_cart(session, user, allergens, trace)
            events.append({"type": "cart", "data": view.model_dump(mode="json")})
            reply = _cart_summary(view)
            if not view.items:
                reply += " Tell me what you're craving and I'll find something safe."
            return _out(events, reply)

        # 7) Pending "replace cart" confirmation --------------------------------------
        awaiting = sd.get("awaiting")
        if awaiting and _is_replace_cart_confirmation(text):
            if awaiting.get("action") == "reorder":
                try:
                    ev, reply = await _do_reorder_and_preview(
                        session, user, allergens, sd, settings, now, trace, replace_cart=True
                    )
                    return _out(ev, reply)
                except AppError as e:
                    sd["awaiting"] = None
                    events.append(_error_event(e))
                    return _out(events, e.message)
            try:
                ev, reply = await _do_add_and_preview(
                    session, user, allergens, sd,
                    dish_id=awaiting["dish_id"], quantity=awaiting.get("quantity", 1),
                    replace_cart=True, settings=settings, now=now, trace=trace,
                )
                return _out(ev, reply)
            except AppError as e:
                sd["awaiting"] = None
                events.append(_error_event(e))
                return _out(events, e.message)
        if awaiting and _is_negative(text):
            sd["awaiting"] = None
            return _out([], "Okay, I've kept your existing cart as it is.")

        # 8) Preference memory / reorder ----------------------------------------------
        if re.search(
            r"\b(?:reorder|order\s+(?:it\s+)?again|order\s+(?:my\s+|the\s+)?usual|usual\s+order|"
            r"repeat\s+(?:my\s+|the\s+)?(?:last\s+)?order|my\s+usual|favorites?|favourites?|"
            r"preferences?|order\s+history)\b",
            text,
        ):
            prefs = await _traced_get_preferences(session, user, trace)
            wants_reorder = bool(
                re.search(
                    r"\b(?:reorder|order\s+(?:it\s+)?again|order\s+(?:my\s+|the\s+)?usual|usual\s+order|"
                    r"repeat\s+(?:my\s+|the\s+)?(?:last\s+)?order)\b",
                    text,
                )
            )
            if wants_reorder:
                if prefs.total_orders == 0:
                    return _out(
                        [],
                        "You don't have any past orders yet, so there's no usual to reorder. Tell me what you're craving and I'll find something safe.",
                    )
                try:
                    ev, reply = await _do_reorder_and_preview(
                        session, user, allergens, sd, settings, now, trace
                    )
                    return _out(ev, reply)
                except AppError as e:
                    if e.code == "CART_RESTAURANT_CONFLICT":
                        sd["awaiting"] = {"type": "replace_cart", "action": "reorder"}
                        return _out(
                            [_error_event(e)],
                            e.message + " Reply 'replace cart' to replace it, or keep your current cart.",
                        )
                    events.append(_error_event(e))
                    return _out(events, e.message)
            if prefs.total_orders == 0:
                return _out(
                    [],
                    "I don't have any past orders for you yet, so no favorites to show. Once you place an order, I can remember your usual and reorder it.",
                )
            parts = [f"You have {prefs.total_orders} past non-cancelled order(s)."]
            if prefs.favorite_restaurant:
                parts.append(
                    f"Favorite restaurant: {prefs.favorite_restaurant.name} "
                    f"({prefs.favorite_restaurant.cuisine}, {prefs.favorite_restaurant.city})."
                )
            if prefs.favorite_dish:
                parts.append(
                    f"Favorite dish: {prefs.favorite_dish.name} from {prefs.favorite_dish.restaurant_name}."
                )
            if prefs.usual_items:
                usual = ", ".join(f"{u.quantity} × {u.name}" for u in prefs.usual_items)
                parts.append(f"Your usual from the last order: {usual}.")
            parts.append("Say 'reorder' or 'order my usual' to add that to your cart.")
            return _out([], " ".join(parts))

        # 9) Menu by restaurant id ----------------------------------------------------
        if "menu" in text:
            m = re.search(r"\bR\d{3}\b", message.upper())
            if m:
                try:
                    menu = await _traced_get_menu(
                        session, user, allergens, m.group(0), settings, trace
                    )
                    events.append({"type": "menu", "data": menu.model_dump(mode="json")})
                    reply = (
                        f"Here's the menu for {menu.restaurant.name} ({menu.restaurant.cuisine}, {menu.restaurant.city}) — "
                        f"{menu.count} dishes, {menu.safe_count} match your diet and allergy profile. "
                        "Say 'add D0001 to cart' (using a dish ID) when you're ready."
                    )
                    return _out(events, reply)
                except AppError as e:
                    events.append(_error_event(e))
                    return _out(events, e.message)
            return _out(
                [],
                "Which restaurant's menu would you like? Share a restaurant ID like R001, or tell me a cuisine and city.",
            )

        # 10) "make it N" edit with context --------------------------------------------
        make_qty = _extract_make_it_quantity(message)
        if make_qty is not None:
            cart_view = await cart_service.build_cart_view(session, user, allergens)
            items = cart_view.items
            target = next((i for i in items if i.dish_id == sd.get("last_dish_id")), None) or (items[0] if items else None)
            if target is None:
                return _out(
                    [],
                    "Happy to make it more! What dish would you like me to make it two of?",
                )
            if make_qty < 1 or make_qty > 20:
                return _out(
                    [],
                    "I can set a line quantity between 1 and 20. What quantity would you like?",
                )
            try:
                view = await _traced_set_quantity(
                    session, user, allergens, target.dish_id, make_qty, now, trace
                )
                events.append({"type": "cart", "data": view.model_dump(mode="json")})
                preview = await _traced_preview_order(session, user, allergens, settings, now, trace)
                events.append(_preview_card(preview))
                dish_name = next((i.name for i in view.items if i.dish_id == target.dish_id), target.dish_id)
                _activate_preview(sd, preview, dish_id=target.dish_id, dish_name=dish_name)
                extra = (
                    f" Because the total is above ₹{preview.high_value_threshold}, I'll ask for a second confirmation."
                    if preview.requires_high_value_confirmation
                    else ""
                )
                return _out(
                    events,
                    (
                        f"Updated to {make_qty} × {dish_name} "
                        f"from {preview.restaurant.name}. Total ₹{preview.pricing.total}. "
                        "Shall I place this order? Reply 'yes' to confirm." + extra
                    ),
                )
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)

        # 11) Conversational cart edits: milder / spicier / another option ------------
        taste_mode = _extract_taste_edit(text)
        if taste_mode is not None:
            sd["awaiting"] = None
            cart_view = await cart_service.build_cart_view(session, user, allergens)
            items = cart_view.items
            if cart_view.restaurant is None or not items:
                return _out(
                    [],
                    "Your cart is empty — add a dish first and then I can offer a milder, spicier, or different option.",
                )
            restaurant_id = cart_view.restaurant.id
            target = next((i for i in items if i.dish_id == sd.get("last_dish_id")), None) or items[0]
            try:
                menu = await _traced_get_menu(
                    session, user, allergens, restaurant_id, settings, trace
                )
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)
            current = next((d for d in menu.dishes if d.id == target.dish_id), None)
            if current is None:
                return _out(
                    [],
                    f"I couldn't find {target.name} on the current menu to compare options. Try 'view cart' or tell me a replacement dish.",
                )
            candidates = [
                d for d in menu.dishes
                if d.safe_for_user and d.id != current.id and _swap_fits_budget(user, items, target, d)
            ]
            if taste_mode == "milder":
                candidates = [d for d in candidates if d.spice_level < current.spice_level]
            elif taste_mode == "spicier":
                candidates = [d for d in candidates if d.spice_level > current.spice_level]
            if not candidates:
                label = {"milder": "milder", "spicier": "spicier", "another": "different"}[taste_mode]
                budget_note = " and budget" if user.budget is not None else ""
                return _out(
                    [],
                    f"I couldn't find a safe {label} option from {menu.restaurant.name} that fits your profile{budget_note}. Try 'view cart' or tell me what you'd like instead.",
                )
            current_tokens = _name_tokens(current.name)

            def _shared(d) -> int:
                return len(current_tokens & _name_tokens(d.name))

            if taste_mode == "milder":
                candidates.sort(key=lambda d: (-_shared(d), -d.spice_level, -d.rating, d.price, d.id))
            elif taste_mode == "spicier":
                candidates.sort(key=lambda d: (-_shared(d), -d.spice_level, -d.rating, d.price, d.id))
            else:
                candidates.sort(key=lambda d: (-_shared(d), -d.rating, d.price, d.id))
            new_dish = candidates[0]
            try:
                view = await _traced_replace_cart_item(
                    session, user, allergens, target.dish_id, new_dish.id, target.quantity, now, trace
                )
                events.append({"type": "cart", "data": view.model_dump(mode="json")})
                preview = await _traced_preview_order(session, user, allergens, settings, now, trace)
                events.append(_preview_card(preview))
                _activate_preview(sd, preview, dish_id=new_dish.id, dish_name=new_dish.name)
                if taste_mode == "milder":
                    lead = (
                        f"Done — I swapped {current.name} for a milder {new_dish.name} "
                        f"from {preview.restaurant.name} (spice level {current.spice_level} → {new_dish.spice_level})."
                    )
                elif taste_mode == "spicier":
                    lead = (
                        f"Done — I swapped {current.name} for a spicier {new_dish.name} "
                        f"from {preview.restaurant.name} (spice level {current.spice_level} → {new_dish.spice_level})."
                    )
                else:
                    lead = (
                        f"Done — here's another safe option: {new_dish.name} instead of {current.name} "
                        f"from {preview.restaurant.name}."
                    )
                return _out(events, _edit_confirmation_reply(lead, preview))
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)

        # 12) Explicit swap ("swap X for Y" / "replace X with Y") ---------------------
        swap_request = _parse_swap(message)
        if swap_request is not None:
            sd["awaiting"] = None
            old_phrase, new_phrase = swap_request
            cart_view = await cart_service.build_cart_view(session, user, allergens)
            items = cart_view.items
            if cart_view.restaurant is None or not items:
                return _out([], "Your cart is empty — add a dish before swapping items.")
            restaurant_id = cart_view.restaurant.id
            old_line = _resolve_cart_line(items, sd, old_phrase)
            if old_line is None:
                names = ", ".join(i.name for i in items)
                return _out(
                    [],
                    f"I couldn't find \"{old_phrase}\" in your cart. Your cart has: {names}. Which one would you like to swap?",
                )
            try:
                menu = await _traced_get_menu(
                    session, user, allergens, restaurant_id, settings, trace
                )
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)
            affordable = [
                d for d in menu.dishes
                if d.safe_for_user and d.id != old_line.dish_id and _swap_fits_budget(user, items, old_line, d)
            ]
            new_dish = _find_menu_dish(affordable, new_phrase)
            if new_dish is None:
                return _out(
                    [],
                    f"I couldn't find a safe replacement matching \"{new_phrase}\" at {menu.restaurant.name} "
                    "that fits your profile and budget. Try naming a dish from that menu or say 'another option'.",
                )
            try:
                view = await _traced_replace_cart_item(
                    session, user, allergens, old_line.dish_id, new_dish.id, old_line.quantity, now, trace
                )
                events.append({"type": "cart", "data": view.model_dump(mode="json")})
                preview = await _traced_preview_order(session, user, allergens, settings, now, trace)
                events.append(_preview_card(preview))
                _activate_preview(sd, preview, dish_id=new_dish.id, dish_name=new_dish.name)
                lead = (
                    f"Done — I swapped {old_line.name} for {new_dish.name} from {preview.restaurant.name}."
                )
                return _out(events, _edit_confirmation_reply(lead, preview))
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)

        # 13) Remove an item from the cart --------------------------------------------
        remove_match = re.search(
            r"\b(?:remove|drop|delete)\s+(.+?)(?:\s+from\s+(?:my\s+|the\s+)?cart)?\s*[.!?]*$",
            message,
            re.IGNORECASE,
        )
        if remove_match:
            sd["awaiting"] = None
            phrase = remove_match.group(1).strip()
            cart_view = await cart_service.build_cart_view(session, user, allergens)
            items = cart_view.items
            if not items:
                return _out([], "Your cart is already empty.")
            target = _resolve_cart_line(items, sd, phrase)
            if target is None:
                names = ", ".join(i.name for i in items)
                return _out(
                    [],
                    f"I couldn't find \"{phrase}\" in your cart. Your cart has: {names}. Which item would you like me to remove?",
                )
            old_name = target.name
            try:
                view = await _traced_set_quantity(
                    session, user, allergens, target.dish_id, 0, now, trace
                )
                events.append({"type": "cart", "data": view.model_dump(mode="json")})
                if not view.items:
                    sd["pending"] = None
                    sd["last_dish_id"] = None
                    sd["last_dish_name"] = None
                    sd["awaiting"] = None
                    return _out(
                        events,
                        f"I've removed {old_name} from your cart. Your cart is now empty — tell me what you'd like to add.",
                    )
                preview = await _traced_preview_order(session, user, allergens, settings, now, trace)
                events.append(_preview_card(preview))
                _activate_preview(sd, preview)
                lead = f"I've removed {old_name} from your cart."
                return _out(events, _edit_confirmation_reply(lead, preview))
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)

        # 14) Explicit add by dish id --------------------------------------------------
        m_add = re.search(r"\badd\s+(D\d{4})\b", message, re.IGNORECASE)
        if m_add:
            dish_id = m_add.group(1).upper()
            qm = re.search(r"\b(?:x|qty|quantity)?\s*(\d+)\s*x?\b", message.lower().replace(dish_id.lower(), " "))
            quantity = 1
            if qm and 1 <= int(qm.group(1)) <= 20:
                quantity = int(qm.group(1))
            try:
                ev, reply = await _do_add_and_preview(
                    session, user, allergens, sd, dish_id=dish_id, quantity=quantity, replace_cart=False,
                    settings=settings, now=now, trace=trace,
                )
                return _out(ev, reply)
            except AppError as e:
                if e.code == "CART_RESTAURANT_CONFLICT":
                    sd["awaiting"] = {"type": "replace_cart", "dish_id": dish_id, "quantity": quantity}
                    return _out(
                        [_error_event(e)],
                        e.message + " Reply 'replace cart' to replace it, or choose something from the same restaurant.",
                    )
                events.append(_error_event(e))
                return _out(events, e.message)

        # 15) Restaurant phrase ("order from <name>") ---------------------------------
        phrase = _extract_restaurant_phrase(message)
        if phrase:
            found = (
                await session.execute(select(Restaurant).where(func.lower(Restaurant.name) == phrase.lower()))
            ).scalars().first()
            if found is None:
                found = (
                    await session.execute(select(Restaurant).where(func.lower(Restaurant.name).like(f"%{phrase.lower()}%")))
                ).scalars().first()
            if found is None:
                return _out(
                    [],
                    (
                        f"I couldn't find a restaurant called \"{phrase}\" in our dataset, so I won't make up a menu or order. "
                        "Would you like me to search by cuisine or show restaurants in your city?"
                    ),
                )
            try:
                menu = await _traced_get_menu(
                    session, user, allergens, found.id, settings, trace
                )
                events.append({"type": "menu", "data": menu.model_dump(mode="json")})
                reply = (
                    f"Here's the menu for {menu.restaurant.name} ({menu.restaurant.cuisine}, {menu.restaurant.city}) — "
                    f"{menu.count} dishes, {menu.safe_count} match your diet and allergy profile. "
                    + ("That restaurant is currently closed." if not menu.restaurant.is_open else "Say 'add D0001 to cart' using a dish ID to add something.")
                )
                return _out(events, reply)
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)

        # 16) Interpret ordering / search request --------------------------------------
        city = _find_city(message) or user.city.strip()
        cuisine = _find_cuisine(message)
        tokens = _food_tokens(message)
        budget_msg = _extract_budget(message)
        max_eta = _extract_max_eta(message)
        spicy = bool(re.search(r"\bspicy\b|\bhot\b", text))
        light = "light" in text
        quantity = _extract_quantity(message)

        search_words = ("show", "find", "search", "list", "restaurants", "where", "options", "what cuisines")
        looks_like_search = any(w in text.split() or f" {w} " in f" {text} " for w in search_words) or (
            cuisine is not None and not tokens and _find_city(message) is not None and not re.search(r"\b(allergic|without|free|under|below|budget|order|want|get|need)\b", text)
        )

        if looks_like_search and not any(w in text.split() for w in ("order", "add")) and _extract_restaurant_phrase(message) is None:
            try:
                inp = SearchRestaurantsInput(
                    city=city,
                    cuisine=cuisine,
                    query=" ".join(tokens) if tokens and not cuisine else None,
                    open_only="open" in text,
                    limit=10,
                )
                res = await _traced_search_restaurants(session, user, allergens, inp, settings, trace)
                events.append({"type": "restaurant_list", "data": res.model_dump(mode="json")})
                if not res.city_supported:
                    reply = (
                        f"We don't have restaurants in {city} in our dataset yet. "
                        f"Supported cities: {', '.join(res.supported_cities)}. Would you like to search one of these?"
                    )
                elif res.total == 0:
                    reply = f"No restaurants matched that search in {city}. Try another cuisine or dish, or ask me for a safe recommendation."
                else:
                    names = "; ".join(f"{r.name} ({r.cuisine}, ⭐ {r.rating}, {r.safe_dish_count} safe dishes)" for r in res.results[:3])
                    reply = f"I found {res.total} matching restaurants in {city}. Top picks: {names}."
                return _out(events, reply)
            except AppError as e:
                events.append(_error_event(e))
                return _out(events, e.message)

        if quantity > 20:
            return _out(
                [],
                "I can add at most 20 of one dish per line. What smaller quantity would you like?",
            )

        # Ambiguity: vague request with no dish/cuisine and no concrete constraint -> clarify.
        # Declarations like "no peanuts"/"vegetarian", budgets, spice/light or ETA limits
        # count as concrete constraints even when every word is a stopword.
        has_concrete = bool(
            tokens
            or cuisine
            or spicy
            or light
            or budget_msg is not None
            or max_eta is not None
            or _find_city(message)
            or re.search(r"\b(?:veg|vegetarian|jain|egg|nonveg|non-veg|allergic|allergy|without|no)\b", text)
        )
        if not has_concrete and any(w in text.split() for w in _AMBIGUOUS_WORDS):
            return _out(
                [],
                "I'd love to help! What are you in the mood for — a cuisine, a dish, or a budget? For example: 'veg dinner under ₹300 in Pune'.",
            )
        if not tokens and cuisine is None and not has_concrete:
            return _out(
                [],
                "Could you tell me a bit more about what you'd like to order — a dish or cuisine, and any budget?",
            )

        # Allergy keyword guard: e.g., prawn + shellfish allergy, egg fried rice + egg allergy.
        # Self-declarations ("no peanuts", "I am allergic to soy", "gluten free") are
        # stripped before checking so safe food requests are not falsely refused.
        guard_text = _strip_allergen_declarations(text)
        for kw, allergen in _ALLERGEN_KEYWORDS.items():
            if re.search(rf"\b{re.escape(kw)}\b", guard_text) and allergen in allergens:
                guard_started = time.perf_counter()
                alt = await _resolve_alternatives(session, user, allergens, city, settings, budget_msg, max_eta, [kw])
                trace.append(
                    _trace_entry(
                        "search_dishes",
                        {"city": city, "query": " ".join(_food_tokens(message)) or None, "excluded_keyword": kw},
                        True, guard_started,
                        summary=(
                            "Blocked allergen keyword; found safe alternatives"
                            if alt
                            else "Blocked allergen keyword; no safe alternatives found"
                        ),
                    )
                )
                return _out(
                    [],
                    (
                        f"I can't order {kw} because your profile lists a {allergen} allergy, and I won't risk an allergen conflict. "
                        f"I can't verify any {kw} dish as safe for you from the dataset."
                        + alt
                    ),
                )

        # Build the safe candidate pool for the city.
        search_started = time.perf_counter()
        search_args: dict[str, Any] = {
            "city": city,
            "cuisine": cuisine,
            "query": " ".join(tokens) or None,
            "spicy": spicy,
            "quantity": quantity,
        }
        # A custom/unrecognized profile allergen makes every dish unverifiable:
        # explain that honestly instead of a generic "no safe dish" message.
        custom_allergens = sorted(a for a in allergens if a not in DATASET_ALLERGENS)
        if custom_allergens:
            named = ", ".join(custom_allergens)
            trace.append(
                _trace_entry(
                    "search_dishes", search_args, True, search_started,
                    summary="Profile has custom allergen(s) that cannot be verified",
                )
            )
            return _out(
                [],
                f"Your profile lists a custom allergen ({named}) that our dataset can't verify, "
                "so I can't confirm any dish is safe for you or add one to your cart. "
                "Please check directly with the restaurant or update your allergy profile.",
            )

        try:
            restaurants, pool = await _city_pool(session, user, allergens, city, settings)
        except AppError as e:
            trace.append(_trace_exc("search_dishes", search_args, search_started, e))
            events.append(_error_event(e))
            return _out(events, e.message)
        if restaurants is None:
            trace.append(
                _trace_entry(
                    "search_dishes", search_args, True, search_started,
                    summary=f"No dataset restaurants in {city}",
                )
            )
            return _out(
                [],
                (
                    f"We don't have restaurants in {city} in our dataset yet. Supported cities: {', '.join(DATASET_CITIES)}. "
                    "Would you like to search in one of these cities instead?"
                ),
            )

        effective_budget = user.budget
        if budget_msg is not None:
            effective_budget = budget_msg if effective_budget is None else min(effective_budget, budget_msg)
        search_args["budget"] = effective_budget
        search_args["max_eta_minutes"] = max_eta

        def matches_base(d) -> bool:
            if tokens:
                nt = _name_tokens(d.name)
                if not all(t in nt for t in tokens):
                    return False
            return True

        base_matches = [
            (r, d) for r, d in pool
            if r.cuisine.lower() == (cuisine.lower() if cuisine else r.cuisine.lower()) and matches_base(d)
        ]
        filtered: list[tuple[Any, Any]] = []
        for r, d in base_matches:
            if spicy and d.spice_level < 3:
                continue
            if max_eta is not None and d.eta_minutes > max_eta:
                continue
            if effective_budget is not None and d.price * quantity > effective_budget:
                continue
            filtered.append((r, d))

        if not filtered:
            trace.append(
                _trace_entry(
                    "search_dishes", search_args, True, search_started,
                    summary="No matching safe dishes",
                )
            )
            # Honest refusal / explanation + real safe alternatives.
            reason = ""
            if cuisine and not [r for r in restaurants if r.cuisine.lower() == cuisine.lower() and r.is_open]:
                reason = f"No {cuisine} restaurants are available in {city} in our dataset."
            elif base_matches and cuisine and not tokens and not [x for x in base_matches]:
                reason = f"No safe {cuisine} dishes are available in {city} for your diet and allergy profile."
            elif base_matches and not tokens and cuisine:
                reason = f"No safe {cuisine} dishes are available in {city} for your diet and allergy profile."
            elif tokens:
                dish_phrase = " ".join(tokens)
                if base_matches:
                    parts = []
                    if spicy:
                        parts.append("spicy")
                    if max_eta is not None:
                        parts.append(f"arriving within {max_eta} minutes")
                    if effective_budget is not None:
                        parts.append(f"within ₹{effective_budget} for {quantity}")
                    reason = (
                        f"I found safe {dish_phrase} options in {city}, but none fit "
                        + (" and ".join(parts) if parts else "your current constraints")
                        + "."
                    )
                else:
                    reason = (
                        f"I couldn't find any safe {dish_phrase} option in {city} that fits your diet and allergy profile, so I won't substitute something unsafe."
                    )
            elif cuisine:
                reason = f"No safe {cuisine} dishes are available in {city} for your diet and allergy profile."
            else:
                reason = f"I couldn't find a safe dish in {city} that fits your diet and allergy profile" + (
                    f" within ₹{effective_budget}" if effective_budget is not None else ""
                ) + "."
            alt = await _resolve_alternatives(
                session, user, allergens, city, settings, effective_budget, max_eta, tokens[:1] if tokens else []
            )
            reply = (reason + alt) if alt else (reason + " Would you like to try a different cuisine, budget, or city?")
            return _out([], reply)

        if light:
            filtered.sort(key=lambda x: (x[1].spice_level, x[1].price, -x[1].rating, x[1].id))
        else:
            filtered.sort(key=lambda x: (-x[1].rating, -x[0].rating, x[1].price, x[1].id))
        chosen_r, chosen_d = filtered[0]
        trace.append(
            _trace_entry(
                "search_dishes", search_args, True, search_started,
                summary=(
                    f"Picked {chosen_d.name} (₹{chosen_d.price}, ETA {chosen_d.eta_minutes} min) "
                    f"from {chosen_r.name}"
                ),
            )
        )

        try:
            ev, reply = await _do_add_and_preview(
                session, user, allergens, sd, dish_id=chosen_d.id, quantity=quantity, replace_cart=False,
                settings=settings, now=now, trace=trace,
            )
            # Mention taste rationale for clarity in a short prefix.
            prefix = ""
            if spicy:
                prefix = "Spicy pick: "
            elif light:
                prefix = "A lighter pick: "
            return _out(ev, prefix + reply if prefix else reply)
        except AppError as e:
            if e.code == "CART_RESTAURANT_CONFLICT":
                sd["awaiting"] = {"type": "replace_cart", "dish_id": chosen_d.id, "quantity": quantity}
                return _out(
                    [_error_event(e)],
                    (
                        f"I found {chosen_d.name} at {chosen_r.name}, but {e.message} "
                        "Reply 'replace cart' to confirm replacing it."
                    ),
                )
            events.append(_error_event(e))
            return _out(events, e.message)


# ---------------------------------------------------------------------------
# LangGraph state graph
# ---------------------------------------------------------------------------
class AgentState(TypedDict, total=False):
    user_id: str
    session_id: str
    message: str
    now: datetime
    session_data: dict
    events: list[dict]
    reply: str
    place_token: str | None
    place_high_value: bool
    trace: list[dict]


@dataclass
class AgentResult:
    reply: str
    session_id: str
    events: list[dict]
    tool_calls: list[dict]


async def _prepare_node(state: AgentState) -> dict:
    return await _plan(state)


async def _place_node(state: AgentState) -> dict:
    """Deterministic confirmation-gate node. The only place an order can be placed."""
    rt = get_runtime()
    settings = rt.settings
    now = state["now"]
    sd = state["session_data"]
    events = list(state.get("events", []))
    trace = state.setdefault("trace", [])
    token = state["place_token"]
    high_conf = bool(state.get("place_high_value"))
    sd["pending"] = None
    place_args = {"high_value_confirmed": high_conf}
    started = time.perf_counter()
    async with rt.sessionmaker() as session:
        user = await session.get(User, state["user_id"])
        if user is None:
            raise AppError("ORDER_NOT_FOUND", "Authenticated user not found.")
        allergens = await get_user_allergens(session, user.id)
        try:
            order = await orders_service.place_order(
                session, user, allergens, PlaceOrderInput(confirmation_token=token, high_value_confirmed=high_conf), settings, now
            )
            trace.append(
                _trace_entry(
                    "place_order", place_args, True, started,
                    summary=f"{order.order_id} placed, total ₹{order.pricing.total}",
                )
            )
            events.append({"type": "order", "data": order.model_dump(mode="json")})
            sd["last_order_id"] = order.order_id
            sd["last_dish_id"] = None
            reply = (
                f"Order {order.order_id} is placed! {order.items[0].quantity if order.items else 1} item(s) from "
                f"{order.restaurant.name}, total ₹{order.pricing.total}, estimated arrival about {order.eta.total_minutes} min. "
                "Say 'track my order' to follow it, or 'cancel order' while it's still early."
            )
        except AppError as e:
            trace.append(_trace_exc("place_order", place_args, started, e))
            events.append(_error_event(e))
            reply = e.message + " Please preview your order again if you'd still like to place it."
            order = None
    return {"events": events, "reply": reply, "place_token": None, "trace": trace}


async def _finalize_node(state: AgentState) -> dict:
    sd = state["session_data"]
    sd.setdefault("history", [])
    sd["history"].append({"role": "user", "content": state["message"]})
    sd["history"].append({"role": "assistant", "content": state.get("reply", "")})
    sd["history"] = sd["history"][-20:]
    _SESSIONS[(state["user_id"], state["session_id"])] = sd
    return {
        "events": state.get("events", []),
        "reply": state.get("reply", ""),
        "trace": state.get("trace", []),
    }


def _route_after_plan(state: AgentState) -> str:
    return "place" if state.get("place_token") else "finalize"


def _build_graph():
    g = StateGraph(AgentState)
    g.add_node("prepare", _prepare_node)
    g.add_node("place", _place_node)
    g.add_node("finalize", _finalize_node)
    g.add_edge(START, "prepare")
    g.add_conditional_edges("prepare", _route_after_plan, {"place": "place", "finalize": "finalize"})
    g.add_edge("place", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


_GRAPH = _build_graph()


async def run_agent_detailed(
    user_id: str, session_id: str | None, message: str, now: datetime
) -> AgentResult:
    """Run one conversational turn and return reply/session/events plus a tool trace."""
    sid = (session_id or "").strip() or uuid.uuid4().hex
    key = (user_id, sid)
    sd = deepcopy(_SESSIONS.get(key) or _blank_session())
    trace: list[dict] = []
    state: AgentState = {
        "user_id": user_id,
        "session_id": sid,
        "message": message,
        "now": now,
        "session_data": sd,
        "events": [],
        "reply": "",
        "place_token": None,
        "place_high_value": False,
        "trace": trace,
    }
    result = await _GRAPH.ainvoke(state)
    return AgentResult(
        reply=result.get("reply", ""),
        session_id=sid,
        events=list(result.get("events", [])),
        tool_calls=list(result.get("trace", trace)),
    )


async def run_agent(user_id: str, session_id: str | None, message: str, now: datetime) -> tuple[str, str, list[dict]]:
    """Run one conversational turn. Returns (reply, session_id, events)."""
    result = await run_agent_detailed(user_id, session_id, message, now)
    return result.reply, result.session_id, result.events




