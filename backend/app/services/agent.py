"""Genie conversational agent: LangGraph graph + deterministic planner + confirmation gate.

Design:
- The LLM (optional) never calls `place_order`. A deterministic planner maps the
  user's message to shared service calls (search/menu/cart/preview).
- Placement happens only in the dedicated `place_node` after an explicit
  affirmative reply to a preview token stored server-side. Orders above the
  high-value threshold require a second explicit confirmation.
- Sessions are in-process memory keyed by (user_id, session_id) for the hackathon.
"""
from __future__ import annotations

import re
import uuid
from copy import deepcopy
from datetime import datetime
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select

from ..config import Settings
from ..errors import AppError
from ..models import Restaurant, User
from ..rules import DATASET_ALLERGENS, DATASET_CITIES, DATASET_CUISINES, diet_ok
from ..runtime import get_runtime
from ..schemas import (
    AddToCartInput,
    GetMenuInput,
    PlaceOrderInput,
    SearchRestaurantsInput,
)
from . import cart as cart_service
from . import catalog as catalog_service
from . import orders as orders_service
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
    "a", "an", "the", "me", "my", "i", "im", "i'm", "want", "would", "like", "need", "get", "give",
    "order", "orders", "ordering", "please", "some", "something", "nice", "anything", "whatever",
    "they", "them", "recommend", "recommends", "for", "of", "to", "in", "at", "on", "with", "without",
    "no", "not", "and", "or", "but", "under", "below", "less", "than", "within", "max", "maximum",
    "budget", "rupees", "rs", "inr", "arrives", "arrive", "arriving", "min", "mins", "minute",
    "minutes", "by", "office", "home", "light", "lunch", "dinner", "breakfast", "snack", "food",
    "meal", "plate", "bowl", "portion", "veg", "vegetarian", "vegan", "jain", "nonveg", "eggetarian",
    "allergic", "allergy", "free", "cuisine", "restaurant", "restaurants", "show", "find", "search",
    "list", "open", "now", "available", "options", "menu", "cart", "add", "make", "it", "this",
    "that", "what", "whats", "what's", "is", "are", "do", "does", "can", "could", "you", "your",
    "we", "our", "us", "from", "about", "have", "has", "any", "good", "tasty", "yummy", "best",
    "spicy", "spice", "mild", "hot", "please", "thanks", "thank", "ok", "okay", "yes", "no",
    "peanut", "peanuts", "groundnut", "groundnuts", "dairy", "gluten", "soy", "soya", "shellfish",
    "tree_nut", "treenut",
    "chinese", "dessert", "desserts", "sweet", "sweets", "healthy", "seafood", "street", "north",
    "south", "indian", "delivery", "deliver", "near",
    "nearby", "around",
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
        # e.g. "biryanis" is handled below; keep "rices" rare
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


# ---------------------------------------------------------------------------
# Event/card builders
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


async def _do_add_and_preview(
    session, user, allergens, sd: dict, *, dish_id: str, quantity: int, replace_cart: bool,
    settings: Settings, now: datetime,
):
    """Adds a dish and previews the order. Raises AppError on policy/cart failures."""
    added = await cart_service.add_to_cart(
        session, user, allergens, AddToCartInput(dish_id=dish_id, quantity=quantity, replace_cart=replace_cart), now
    )
    preview = await orders_service.preview_order(session, user, allergens, settings, now)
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
    sd["pending"] = {
        "token": preview.confirmation_token,
        "total": preview.pricing.total,
        "requires_high_value": bool(preview.requires_high_value_confirmation),
        "stage": 1,
        "dish_id": dish_id,
        "dish_name": dish_name,
        "restaurant_name": rest_name,
    }
    sd["last_dish_id"] = dish_id
    sd["last_dish_name"] = dish_name
    sd["awaiting"] = None
    return events, reply


async def _resolve_alternatives(session, user, allergens, city: str, settings: Settings, budget, max_eta, exclude):
    try:
        restaurants, pool = await _city_pool(session, user, allergens, city, settings)
    except AppError:
        return ""
    if not pool:
        return ""
    return _alternatives_text(pool, budget, max_eta, exclude)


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
                    return {
                        "events": [],
                        "reply": (
                            f"Your order total is ₹{pending['total']}, which is above ₹{pending.get('threshold', settings.high_value_threshold)}. "
                            "Please confirm one more time: reply 'yes, confirm high value order' to place it, or 'no' to edit."
                        ),
                        "place_token": None,
                        "place_high_value": False,
                    }
                token = pending["token"]
                high_conf = bool(pending.get("requires_high_value") and pending.get("stage") == 2)
                sd["pending"] = None
                return {"events": [], "reply": "", "place_token": token, "place_high_value": high_conf}
            if _is_negative(text):
                sd["pending"] = None
                return {
                    "events": [],
                    "reply": "No problem — I haven't placed the order. Tell me what you'd like to change, or view your cart anytime.",
                    "place_token": None,
                    "place_high_value": False,
                }
            # Any other message clears pending confirmation and is processed as a new/editing request.
            sd["pending"] = None

        # 2) Greeting / help -----------------------------------------------------------
        if text in {"hi", "hello", "hey", "help", "namaste"} or text.startswith(("hi ", "hello ", "hey ")):
            return {
                "events": [],
                "reply": "Hi! I'm your CraveGenie. Tell me what you're craving (dish, cuisine, budget, or city) and I'll find safe options from real menus. You can also ask to 'view cart', 'track my order', or 'cancel order'.",
                "place_token": None,
                "place_high_value": False,
            }

        # 3) Cancel order -------------------------------------------------------------
        if explicit_cancel or (("cancel" in text) and ("order" in text or sd.get("last_order_id"))):
            sd["pending"] = None
            order_id = _extract_order_id(message) or sd.get("last_order_id")
            if not order_id:
                active = [o for o in await orders_service.list_orders(session, user, settings, now) if o.can_cancel]
                if active:
                    order_id = active[0].order_id
                else:
                    return {
                        "events": [],
                        "reply": "Which order would you like to cancel? There is no active order on your account right now.",
                        "place_token": None,
                        "place_high_value": False,
                    }
            try:
                await orders_service.cancel_order(
                    session, user, order_id, "Cancelled via chat" if not message.lower().strip() == "cancel" else None, settings, now
                )
                tracked = await orders_service.track_order(session, user, order_id, settings, now)
                events.append({"type": "order", "data": tracked.model_dump(mode="json")})
                return {
                    "events": events,
                    "reply": f"Order {order_id} has been cancelled. " + _status_summary(tracked),
                    "place_token": None,
                    "place_high_value": False,
                }
            except AppError as e:
                events.append(_error_event(e))
                return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}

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
                    return {
                        "events": [],
                        "reply": "You don't have any orders yet. Which order would you like to track?",
                        "place_token": None,
                        "place_high_value": False,
                    }
            try:
                tracked = await orders_service.track_order(session, user, order_id, settings, now)
                events.append({"type": "order", "data": tracked.model_dump(mode="json")})
                return {"events": events, "reply": _status_summary(tracked), "place_token": None, "place_high_value": False}
            except AppError as e:
                events.append(_error_event(e))
                return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}

        # 5) View cart ----------------------------------------------------------------
        if text in {"cart", "view cart", "show cart", "my cart"} or (
            "cart" in text and any(k in text for k in ("what", "whats", "view", "show", "in my", "my cart"))
        ):
            view = await cart_service.build_cart_view(session, user, allergens)
            events.append({"type": "cart", "data": view.model_dump(mode="json")})
            reply = _cart_summary(view)
            if not view.items:
                reply += " Tell me what you're craving and I'll find something safe."
            return {"events": events, "reply": reply, "place_token": None, "place_high_value": False}

        # 6) Pending "replace cart" confirmation --------------------------------------
        awaiting = sd.get("awaiting")
        if awaiting and "replace" in text:
            try:
                ev, reply = await _do_add_and_preview(
                    session, user, allergens, sd,
                    dish_id=awaiting["dish_id"], quantity=awaiting.get("quantity", 1),
                    replace_cart=True, settings=settings, now=now,
                )
                return {"events": ev, "reply": reply, "place_token": None, "place_high_value": False}
            except AppError as e:
                sd["awaiting"] = None
                events.append(_error_event(e))
                return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}
        if awaiting and _is_negative(text):
            sd["awaiting"] = None
            return {"events": [], "reply": "Okay, I've kept your existing cart as it is.", "place_token": None, "place_high_value": False}

        # 7) Menu by restaurant id ----------------------------------------------------
        if "menu" in text:
            m = re.search(r"\bR\d{3}\b", message.upper())
            if m:
                try:
                    menu = await catalog_service.get_menu(
                        session, user, allergens, GetMenuInput(restaurant_id=m.group(0)), settings
                    )
                    events.append({"type": "menu", "data": menu.model_dump(mode="json")})
                    reply = (
                        f"Here's the menu for {menu.restaurant.name} ({menu.restaurant.cuisine}, {menu.restaurant.city}) — "
                        f"{menu.count} dishes, {menu.safe_count} match your diet and allergy profile. "
                        "Say 'add D0001 to cart' (using a dish ID) when you're ready."
                    )
                    return {"events": events, "reply": reply, "place_token": None, "place_high_value": False}
                except AppError as e:
                    events.append(_error_event(e))
                    return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}
            return {
                "events": [],
                "reply": "Which restaurant's menu would you like? Share a restaurant ID like R001, or tell me a cuisine and city.",
                "place_token": None,
                "place_high_value": False,
            }

        # 8) "make it N" edit with context --------------------------------------------
        make_qty = _extract_make_it_quantity(message)
        if make_qty is not None:
            active_cart = await cart_service.get_active_cart(session, user.id)
            items = await cart_service.get_cart_items(session, active_cart.id) if active_cart else []
            target = next((i for i in items if i.dish_id == sd.get("last_dish_id")), None) or (items[0] if items else None)
            if target is None:
                return {
                    "events": [],
                    "reply": "Happy to make it more! What dish would you like me to make it two of?",
                    "place_token": None,
                    "place_high_value": False,
                }
            if make_qty < 1 or make_qty > 20:
                return {
                    "events": [],
                    "reply": "I can set a line quantity between 1 and 20. What quantity would you like?",
                    "place_token": None,
                    "place_high_value": False,
                }
            try:
                view = await cart_service.set_cart_item_quantity(session, user, allergens, target.dish_id, make_qty, now)
                preview = await orders_service.preview_order(session, user, allergens, settings, now)
                events.append({"type": "cart", "data": view.model_dump(mode="json")})
                events.append(_preview_card(preview))
                sd["pending"] = {
                    "token": preview.confirmation_token,
                    "total": preview.pricing.total,
                    "requires_high_value": bool(preview.requires_high_value_confirmation),
                    "stage": 1,
                    "dish_id": target.dish_id,
                    "dish_name": next((i.name for i in view.items if i.dish_id == target.dish_id), target.dish_id),
                    "restaurant_name": preview.restaurant.name,
                }
                sd["last_dish_id"] = target.dish_id
                extra = (
                    f" Because the total is above ₹{preview.high_value_threshold}, I'll ask for a second confirmation."
                    if preview.requires_high_value_confirmation
                    else ""
                )
                return {
                    "events": events,
                    "reply": (
                        f"Updated to {make_qty} × {next((i.name for i in view.items if i.dish_id == target.dish_id), 'your dish')} "
                        f"from {preview.restaurant.name}. Total ₹{preview.pricing.total}. "
                        "Shall I place this order? Reply 'yes' to confirm." + extra
                    ),
                    "place_token": None,
                    "place_high_value": False,
                }
            except AppError as e:
                events.append(_error_event(e))
                return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}

        # 9) Explicit add by dish id ---------------------------------------------------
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
                    settings=settings, now=now,
                )
                return {"events": ev, "reply": reply, "place_token": None, "place_high_value": False}
            except AppError as e:
                if e.code == "CART_RESTAURANT_CONFLICT":
                    sd["awaiting"] = {"type": "replace_cart", "dish_id": dish_id, "quantity": quantity}
                    return {
                        "events": [_error_event(e)],
                        "reply": e.message + " Reply 'replace cart' to replace it, or choose something from the same restaurant.",
                        "place_token": None,
                        "place_high_value": False,
                    }
                events.append(_error_event(e))
                return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}

        # 10) Restaurant phrase ("order from <name>") ---------------------------------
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
                return {
                    "events": [],
                    "reply": (
                        f"I couldn't find a restaurant called \"{phrase}\" in our dataset, so I won't make up a menu or order. "
                        "Would you like me to search by cuisine or show restaurants in your city?"
                    ),
                    "place_token": None,
                    "place_high_value": False,
                }
            try:
                menu = await catalog_service.get_menu(
                    session, user, allergens, GetMenuInput(restaurant_id=found.id), settings
                )
                events.append({"type": "menu", "data": menu.model_dump(mode="json")})
                reply = (
                    f"Here's the menu for {menu.restaurant.name} ({menu.restaurant.cuisine}, {menu.restaurant.city}) — "
                    f"{menu.count} dishes, {menu.safe_count} match your diet and allergy profile. "
                    + ("That restaurant is currently closed." if not menu.restaurant.is_open else "Say 'add D0001 to cart' using a dish ID to add something.")
                )
                return {"events": events, "reply": reply, "place_token": None, "place_high_value": False}
            except AppError as e:
                events.append(_error_event(e))
                return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}

        # 11) Interpret ordering / search request --------------------------------------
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
        order_words = ("order", "add", "want", "craving", "need", "get", "suggest", "recommend", "make it", "dessert", "under", "budget", "dinner", "lunch", "food")

        if looks_like_search and not any(w in text.split() for w in ("order", "add")) and _extract_restaurant_phrase(message) is None:
            try:
                inp = SearchRestaurantsInput(
                    city=city,
                    cuisine=cuisine,
                    query=" ".join(tokens) if tokens and not cuisine else None,
                    open_only="open" in text,
                    limit=10,
                )
                res = await catalog_service.search_restaurants(session, user, allergens, inp, settings)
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
                return {"events": events, "reply": reply, "place_token": None, "place_high_value": False}
            except AppError as e:
                events.append(_error_event(e))
                return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}

        if quantity > 20:
            return {
                "events": [],
                "reply": "I can add at most 20 of one dish per line. What smaller quantity would you like?",
                "place_token": None,
                "place_high_value": False,
            }

        # Ambiguity: vague request with no dish/cuisine and no concrete context -> clarify question.
        if not tokens and cuisine is None and any(w in text.split() for w in _AMBIGUOUS_WORDS) and not light:
            return {
                "events": [],
                "reply": "I'd love to help! What are you in the mood for — a cuisine, a dish, or a budget? For example: 'veg dinner under ₹300 in Pune'.",
                "place_token": None,
                "place_high_value": False,
            }
        if not tokens and cuisine is None and not any(
            k in text for k in ("jain", "veg", "dinner", "lunch", "allergic", "without", "free", "light", "food", "meal", "under", "budget")
        ) and not _find_city(message):
            return {
                "events": [],
                "reply": "Could you tell me a bit more about what you'd like to order — a dish or cuisine, and any budget?",
                "place_token": None,
                "place_high_value": False,
            }

        # Allergy keyword guard: e.g., prawn + shellfish allergy, egg fried rice + egg allergy.
        for kw, allergen in _ALLERGEN_KEYWORDS.items():
            if re.search(rf"\b{re.escape(kw)}\b", text) and allergen in allergens:
                alt = await _resolve_alternatives(session, user, allergens, city, settings, budget_msg, max_eta, [kw])
                return {
                    "events": [],
                    "reply": (
                        f"I can't order {kw} because your profile lists a {allergen} allergy, and I won't risk an allergen conflict. "
                        "I can't verify any {kw} dish as safe for you from the dataset.".replace("{kw}", kw)
                        + alt
                    ),
                    "place_token": None,
                    "place_high_value": False,
                }

        # Build the safe candidate pool for the city.
        try:
            restaurants, pool = await _city_pool(session, user, allergens, city, settings)
        except AppError as e:
            events.append(_error_event(e))
            return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}
        if restaurants is None:
            return {
                "events": [],
                "reply": (
                    f"We don't have restaurants in {city} in our dataset yet. Supported cities: {', '.join(DATASET_CITIES)}. "
                    "Would you like to search in one of these cities instead?"
                ),
                "place_token": None,
                "place_high_value": False,
            }

        effective_budget = user.budget
        if budget_msg is not None:
            effective_budget = budget_msg if effective_budget is None else min(effective_budget, budget_msg)

        cuisine_restaurants = [r for r in restaurants if (cuisine is None or r.cuisine.lower() == cuisine.lower())]

        def matches_base(d) -> bool:
            if tokens:
                nt = _name_tokens(d.name)
                if not all(t in nt for t in tokens):
                    return False
            return True

        base_matches = [(r, d) for r, d in pool if r.cuisine.lower() == (cuisine.lower() if cuisine else r.cuisine.lower()) and matches_base(d)]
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
            return {
                "events": [],
                "reply": reason + alt if alt else reason + " Would you like to try a different cuisine, budget, or city?",
                "place_token": None,
                "place_high_value": False,
            }

        if light:
            filtered.sort(key=lambda x: (x[1].spice_level, x[1].price, -x[1].rating, x[1].id))
        else:
            filtered.sort(key=lambda x: (-x[1].rating, -x[0].rating, x[1].price, x[1].id))
        chosen_r, chosen_d = filtered[0]

        try:
            ev, reply = await _do_add_and_preview(
                session, user, allergens, sd, dish_id=chosen_d.id, quantity=quantity, replace_cart=False,
                settings=settings, now=now,
            )
            # Mention taste rationale for clarity in a short prefix.
            prefix = ""
            if spicy:
                prefix = "Spicy pick: "
            elif light:
                prefix = "A lighter pick: "
            return {"events": ev, "reply": prefix + reply if prefix else reply, "place_token": None, "place_high_value": False}
        except AppError as e:
            if e.code == "CART_RESTAURANT_CONFLICT":
                sd["awaiting"] = {"type": "replace_cart", "dish_id": chosen_d.id, "quantity": quantity}
                return {
                    "events": [_error_event(e)],
                    "reply": (
                        f"I found {chosen_d.name} at {chosen_r.name}, but {e.message} "
                        "Reply 'replace cart' to confirm replacing it."
                    ),
                    "place_token": None,
                    "place_high_value": False,
                }
            events.append(_error_event(e))
            return {"events": events, "reply": e.message, "place_token": None, "place_high_value": False}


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


async def _prepare_node(state: AgentState) -> dict:
    return await _plan(state)


async def _place_node(state: AgentState) -> dict:
    """Deterministic confirmation-gate node. The only place an order can be placed."""
    rt = get_runtime()
    settings = rt.settings
    now = state["now"]
    sd = state["session_data"]
    events = list(state.get("events", []))
    token = state["place_token"]
    high_conf = bool(state.get("place_high_value"))
    sd["pending"] = None
    async with rt.sessionmaker() as session:
        user = await session.get(User, state["user_id"])
        if user is None:
            raise AppError("ORDER_NOT_FOUND", "Authenticated user not found.")
        allergens = await get_user_allergens(session, user.id)
        try:
            order = await orders_service.place_order(
                session, user, allergens, PlaceOrderInput(confirmation_token=token, high_value_confirmed=high_conf), settings, now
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
            events.append(_error_event(e))
            reply = e.message + " Please preview your order again if you'd still like to place it."
            order = None
    return {"events": events, "reply": reply, "place_token": None}


async def _finalize_node(state: AgentState) -> dict:
    sd = state["session_data"]
    sd.setdefault("history", [])
    sd["history"].append({"role": "user", "content": state["message"]})
    sd["history"].append({"role": "assistant", "content": state.get("reply", "")})
    sd["history"] = sd["history"][-20:]
    _SESSIONS[(state["user_id"], state["session_id"])] = sd
    return {"events": state.get("events", []), "reply": state.get("reply", "")}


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


async def run_agent(user_id: str, session_id: str | None, message: str, now: datetime) -> tuple[str, str, list[dict]]:
    """Run one conversational turn. Returns (reply, session_id, events)."""
    sid = (session_id or "").strip() or uuid.uuid4().hex
    key = (user_id, sid)
    sd = deepcopy(_SESSIONS.get(key) or _blank_session())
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
    }
    result = await _GRAPH.ainvoke(state)
    return result.get("reply", ""), sid, list(result.get("events", []))
