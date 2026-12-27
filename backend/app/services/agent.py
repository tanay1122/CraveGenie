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
    RecommendedDish,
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
        # Conversation context for option-first discovery and follow-up refinements.
        "context": None,
        "cart_focus": False,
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
    "around", "hungry", "starving", "famished", "craving", "cravings", "crave", "mood",
    "cheaper", "cheap", "affordable", "inexpensive", "suggest", "suggestion", "suggestions",
    "recommendation", "recommendations", "decide", "choose", "picks", "browse",
    "display", "help", "eat", "having", "grab", "tonight",
    "today", "later", "right", "all", "remaining", "results", "result", "matches", "match",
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


def _is_show_all_options(text: str) -> bool:
    """Follow-up asking for the rest of the current result set."""
    return bool(
        re.search(
            r"\b(?:show|see|list|view|display)?\s*(?:me\s+)?(?:all|the rest of|other|more|remaining)\s+"
            r"(?:the\s+)?(?:options?|results?|choices?|matches|dishes)\b",
            text,
        )
        or text.strip() in {"all options", "all results", "other options", "more options", "show options", "options"}
        or re.search(r"\bwhat else(?:\s+(?:do you have|is there|have you got))?\b", text)
    )


def _is_cheaper_request(text: str) -> bool:
    return bool(
        re.search(r"\b(?:cheaper|lower[- ]priced|less\s+expensive|more\s+affordable|budget[- ]friendly)\b", text)
        or re.search(r"\b(?:too\s+expensive|costs?\s+too\s+much|price\s+too\s+high)\b", text)
    )


def _is_other_restaurants(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:any\s+)?(?:other|more|different|another|alternative)\s+(?:restaurants?|places?|options?)\b"
            r"|\brestaurants?\s+(?:other|else|different)\b"
            r"|\bwhat\s+other\s+restaurants?\b"
            r"|\b(?:show|list|see|view|display)\s+(?:me\s+)?all\s+(?:the\s+)?restaurants?\b",
            text,
        )
        or text.strip()
        in {"other restaurants", "any other restaurants", "more restaurants", "different restaurants", "all restaurants"}
    )


def _find_meal(text: str) -> str | None:
    for word in ("breakfast", "lunch", "dinner", "snack"):
        if re.search(rf"\b{word}\b", text):
            return word
    return None


def _has_any_food_constraint(text: str) -> bool:
    return bool(
        _find_meal(text)
        or "spic" in text
        or "light" in text
        or "healthy" in text
        or _extract_budget(text) is not None
        or _extract_max_eta(text) is not None
        or _find_cuisine(text) is not None
    )


def _is_explicit_order(text: str) -> bool:
    """Wording that signals the user wants us to act/order right away (legacy direct flow)."""
    return bool(
        re.search(
            r"\b(?:order|ordering)\b"
            r"|\b(?:get|bring|send|fetch)\s+me\b"
            r"|\b(?:i\s+want|i'd\s+like|i\s+would\s+like|i'll\s+have|i\s+will\s+have|"
            r"can\s+i\s+get|could\s+i\s+get|can\s+you\s+get|could\s+you\s+get|give\s+me)\b"
            r"|\badd\s+.+\s+(?:to|in|into)\s+(?:my\s+|the\s+)?cart\b",
            text,
        )
    )


def _wants_discovery(text: str) -> bool:
    """True for browsing/recommendation phrasing that should not mutate the cart."""
    if re.search(r"\b(?:want|like|wanna)\s+to\s+(?:see|view|browse|know|explore)\b", text):
        return True
    if re.search(
        r"\b(?:what\s+(?:should|can|could)\s+i\s+(?:eat|have|order|get)|"
        r"what\s+to\s+(?:eat|have|order|get)|surprise\s+me|"
        r"(?:you|genie)\s+(?:pick|choose|decide)|dealer'?s\s+choice)\b",
        text,
    ):
        return True
    if re.search(r"\b(?:craving|crave|feel\s+like|in\s+the\s+mood\s+for|looking\s+for|look\s+for)\b", text):
        return True
    if re.search(r"\b(?:want|need)\s+(?:some\s+|a\s+)?(?:dinner|lunch|breakfast|snack)\b", text):
        return True
    if _is_explicit_order(text):
        return False
    if re.search(r"\b(?:hungry|starving|famished)\b", text):
        return True
    if re.search(
        r"\b(?:what\s+(?:should|can|could)\s+i\s+(?:eat|have|order|get)|what\s+do\s+you\s+(?:recommend|suggest|have)|"
        r"what(?:'s| is| are)?\s+for\s+(?:breakfast|lunch|dinner|snack)|"
        r"what(?:'s| is| are)?\s+(?:good|available|on)|help\s+me\s+(?:find|choose|decide|pick))\b",
        text,
    ):
        return True
    if re.search(r"\b(?:recommend|suggest|recommendations?|suggestions?)\b", text):
        return True
    if re.search(r"\b(?:craving|crave|feel\s+like|looking\s+for|look\s+for)\b", text):
        return True
    # Any find/show/search/list/browse verb that is not about restaurants, the
    # menu, or the cart is option-first discovery ("find biryani", "show dinner").
    if re.search(r"\b(?:find|show|search|list|browse|display|see)\b", text):
        return not bool(re.search(r"\b(?:restaurants?|places?|cart|menu)\b", text))
    if re.search(
        r"\b(?:dinner|lunch|breakfast|snack|food|meal)\s+(?:options?|ideas?|suggestions?|recommendations?)\b",
        text,
    ):
        return True
    # "something spicy", "something cheap", "anything light" etc. are discovery unless the
    # user used an explicit order verb (handled above). Exact "something nice" stays ambiguous.
    if re.search(
        r"^(?:i\s+)?(?:want\s+|need\s+|am\s+in\s+the\s+mood\s+for\s+)?(?:something|anything)\s+"
        r"(?:spicy|hot|light|healthy|cheap|cheaper|affordable|veg|vegetarian|jain|nonveg|indian|chinese|sweet)\b",
        text,
    ):
        return True
    # Bare meal words are a browsing request ("dinner?"), not an order.
    if text.strip() in {"dinner", "lunch", "breakfast", "snack"}:
        return True
    return False


def _parse_add_by_name(message: str) -> tuple[str, int] | None:
    """Parse 'add <dish name> to my cart' style requests (not dish IDs)."""
    cleaned = message.strip()
    if re.search(r"\bD\d{4}\b", cleaned, re.IGNORECASE):
        return None
    m = re.search(
        r"\b(?:add|put|throw|toss)\s+(.+?)\s+(?:to|in|into)\s+(?:my\s+|the\s+)?(?:cart|basket)\b",
        cleaned,
        re.IGNORECASE,
    )
    if not m:
        return None
    phrase = m.group(1).strip(" .,!?")
    if not phrase:
        return None
    quantity = 1
    qty_match = re.match(
        r"^(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten)\s+(.+)$", phrase, re.IGNORECASE
    )
    if qty_match:
        tok = qty_match.group(1).lower()
        if tok not in {"a", "an"}:
            quantity = int(tok) if tok.isdigit() else _NUMBER_WORDS.get(tok, 1)
            phrase = qty_match.group(2).strip()
    phrase = re.sub(r"^(?:some|a|an)\s+", "", phrase, flags=re.IGNORECASE).strip()
    phrase = re.sub(r"\s*(?:please|for me)$", "", phrase, flags=re.IGNORECASE).strip()
    return (phrase, quantity) if phrase else None


def _diet_label(diet: str) -> str:
    return {
        "veg": "vegetarian",
        "jain": "Jain",
        "eggetarian": "eggetarian",
        "nonveg": "non-vegetarian",
    }.get((diet or "").lower(), diet or "dietary")


def _allergen_label(allergens: list[str]) -> str:
    clean = [a.replace("_", " ") for a in sorted(set(allergens))]
    if not clean:
        return ""
    if len(clean) == 1:
        return clean[0]
    return ", ".join(clean[:-1]) + " and " + clean[-1]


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
    sd["cart_focus"] = True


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
            {"supported_cities": await catalog_service.available_cities(session)},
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
        if not getattr(d, "safe_for_user", True):
            continue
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
    return (
        f" Some options from real menu data that fit your diet and allergen filters: {items}. "
        "Please confirm allergen details with the restaurant before ordering. Would you like one of these?"
    )


def _no_qualifying_alternatives_text(budget: int | None) -> str:
    budget_note = f" within your ₹{budget} budget" if budget is not None else ""
    return (
        f" I couldn't find any qualifying alternatives{budget_note} "
        "that match your diet and allergen filters."
    )


async def _resolve_alternatives(session, user, allergens, city: str, settings: Settings, budget, max_eta, exclude):
    try:
        restaurants, pool = await _city_pool(session, user, allergens, city, settings)
    except AppError:
        return ""
    if not pool:
        return ""
    return _alternatives_text(pool, budget, max_eta, exclude)


def _recommended_payload(r, d) -> dict:
    return RecommendedDish(**d.model_dump(), restaurant_name=r.name, restaurant_cuisine=r.cuisine).model_dump(mode="json")


def _filter_dish_pool(pool, spec: dict) -> list[tuple[Any, Any]]:
    """Pure filter/sort over (restaurant, DishResult) pairs using a stored option spec."""
    cuisine = (spec.get("cuisine") or "").strip().lower()
    tokens = [t for t in (spec.get("tokens") or []) if t]
    spicy = bool(spec.get("spicy"))
    light = bool(spec.get("light"))
    max_eta = spec.get("max_eta")
    max_price = spec.get("max_price")
    min_price = spec.get("min_price")
    exclude_tokens = [t.lower() for t in (spec.get("exclude_tokens") or []) if t]
    restaurant_id = spec.get("restaurant_id")
    veg_only = bool(spec.get("veg_only"))
    jain_only = bool(spec.get("jain_only"))
    out: list[tuple[Any, Any]] = []
    for r, d in pool:
        if restaurant_id and r.id != restaurant_id:
            continue
        if cuisine and r.cuisine.lower() != cuisine:
            continue
        if veg_only and d.veg_type != "veg":
            continue
        if jain_only and not d.jain_friendly:
            continue
        nt = _name_tokens(d.name)
        if tokens and not all(t in nt for t in tokens):
            continue
        if exclude_tokens and any(t in d.name.lower() for t in exclude_tokens):
            continue
        if spicy and d.spice_level < 3:
            continue
        if light and d.spice_level > 2:
            continue
        if max_eta is not None and d.eta_minutes > max_eta:
            continue
        if max_price is not None and d.price > max_price:
            continue
        if min_price is not None and d.price < min_price:
            continue
        out.append((r, d))
    sort_mode = spec.get("sort") or "best"
    if sort_mode == "price":
        out.sort(key=lambda x: (x[1].price, -x[1].rating, -x[0].rating, x[1].id))
    elif sort_mode == "light":
        out.sort(key=lambda x: (x[1].spice_level, x[1].price, -x[0].rating, x[1].id))
    else:
        out.sort(key=lambda x: (-x[1].rating, -x[0].rating, x[1].price, x[1].id))
    return out


def _take_diverse_options(
    candidates: list[tuple[Any, Any]], *, limit: int, exclude_ids: set[str] | None = None
) -> list[tuple[Any, Any]]:
    """Pick up to `limit` options, spreading across restaurants first."""
    blocked = set(exclude_ids or ())
    picked: list[tuple[Any, Any]] = []
    used_restaurants: set[str] = set()
    for r, d in candidates:
        if d.id in blocked or r.id in used_restaurants:
            continue
        picked.append((r, d))
        blocked.add(d.id)
        used_restaurants.add(r.id)
        if len(picked) >= limit:
            return picked
    for r, d in candidates:
        if d.id in blocked:
            continue
        picked.append((r, d))
        blocked.add(d.id)
        if len(picked) >= limit:
            break
    return picked


def _recommendation_event(
    results: list[dict],
    *,
    city_supported: bool = True,
    supported_cities: list[str] | None = None,
    title: str | None = None,
    note: str | None = None,
    total: int | None = None,
) -> dict:
    return {
        "type": "recommended_dishes",
        "data": {
            "results": results,
            "city_supported": city_supported,
            "supported_cities": list(supported_cities) if supported_cities is not None else [],
            "title": title,
            "note": note,
            "total": total if total is not None else len(results),
        },
    }


def _describe_option_scope(
    spec: dict, city: str, *, meal: str | None = None, user=None, include_tokens: bool = True
) -> str:
    parts: list[str] = []
    if spec.get("spicy"):
        parts.append("spicy")
    if spec.get("light"):
        parts.append("lighter")
    if spec.get("cuisine"):
        cuisine = str(spec["cuisine"])
        parts.append("dessert" if cuisine.lower() == "desserts" else cuisine)
    if include_tokens and spec.get("tokens"):
        parts.append(" ".join(str(t) for t in spec["tokens"]))
    if spec.get("veg_only"):
        parts.append("vegetarian")
    if spec.get("jain_only"):
        parts.append("Jain")
    if meal:
        parts.append(meal)
    if not parts:
        parts.append("safe")
    parts.append("options")
    text = f"{' '.join(parts)} in {city}"
    cap = spec.get("max_price")
    if cap is not None:
        text += f" up to ₹{cap}"
    if user is not None:
        text += f" for your {_diet_label(user.diet)} profile"
    return text


def _context_label(spec: dict, city: str, meal: str | None) -> str:
    parts: list[str] = []
    if spec.get("cuisine"):
        cuisine = str(spec["cuisine"])
        parts.append("dessert" if cuisine.lower() == "desserts" else cuisine)
    if spec.get("tokens"):
        parts.append(" ".join(str(t) for t in spec["tokens"]))
    if spec.get("spicy"):
        parts.append("spicy")
    if spec.get("light"):
        parts.append("lighter")
    if spec.get("veg_only"):
        parts.append("vegetarian")
    if spec.get("jain_only"):
        parts.append("Jain")
    if meal:
        parts.append(meal)
    if not parts:
        parts.append("matching")
    label = " ".join(parts) + f" dishes in {city}"
    cap = spec.get("max_price")
    if cap is not None:
        label += f" up to ₹{cap}"
    return label


def _options_list_text(results: list[dict], limit: int = 4) -> str:
    parts = []
    for item in results[:limit]:
        parts.append(
            f"{item['name']} (₹{item['price']}, {item['restaurant_name']} · {item['restaurant_cuisine']})"
        )
    return "; ".join(parts)


def _save_dish_context(
    sd: dict,
    *,
    city: str,
    meal: str | None,
    spec: dict,
    results: list[dict],
    mode: str,
    requested_budget: int | None,
    note: str | None = None,
    original_spec: dict | None = None,
) -> None:
    prev = sd.get("context") if isinstance(sd.get("context"), dict) else {}
    keep_prev = prev.get("kind") == "dishes" and mode != "new" and prev.get("spec") == (original_spec or spec)
    prev_shown = prev.get("shown_dish_ids", []) if keep_prev else []
    shown_ids = list(prev_shown)
    for item in results:
        if item["id"] not in shown_ids:
            shown_ids.append(item["id"])
    prices = [item["price"] for item in results if isinstance(item.get("price"), int)]
    shown_restaurants = list(prev.get("shown_restaurant_ids", [])) if keep_prev else []
    for item in results:
        rid = item.get("restaurant_id")
        if rid and rid not in shown_restaurants:
            shown_restaurants.append(rid)
    min_price = min(prices) if prices else (prev.get("min_shown_price") if keep_prev else None)
    sd["context"] = {
        "kind": "dishes",
        "city": city,
        "meal": meal,
        "spec": spec,
        "original_spec": original_spec or spec,
        "label": _context_label(original_spec or spec, city, meal),
        "mode": mode,
        "requested_budget": requested_budget,
        "note": note,
        "shown_dish_ids": shown_ids,
        "shown_restaurant_ids": shown_restaurants,
        "last_results": [
            {
                "id": item["id"],
                "name": item["name"],
                "price": item["price"],
                "restaurant_id": item.get("restaurant_id"),
                "restaurant_name": item.get("restaurant_name"),
                "restaurant_cuisine": item.get("restaurant_cuisine"),
            }
            for item in results
        ],
        "min_shown_price": min_price,
        "total_last": len(results),
    }


async def _present_option_results(
    session,
    user,
    allergens: list[str],
    sd: dict,
    *,
    city: str,
    meal: str | None,
    original_spec: dict,
    results_pairs: list[tuple[Any, Any]],
    mode: str,
    total_available: int,
    requested_budget: int | None,
    lead: str,
    note: str | None = None,
    limit: int = 4,
    exclude_ids: set[str] | None = None,
    sort: str | None = None,
    append_shown: bool = True,
    title: str | None = None,
    next_step: str | None = None,
) -> tuple[list[dict], str]:
    """Build recommendation event + natural reply from already-filtered candidates."""
    chosen = _take_diverse_options(results_pairs, limit=limit, exclude_ids=exclude_ids)
    payload = [_recommended_payload(r, d) for r, d in chosen]
    spec = dict(original_spec)
    if sort:
        spec["sort"] = sort
    if append_shown:
        _save_dish_context(
            sd, city=city, meal=meal, spec=spec, results=payload, mode=mode,
            requested_budget=requested_budget, note=note, original_spec=original_spec,
        )
    else:
        prev = sd.get("context") if isinstance(sd.get("context"), dict) else {}
        remainder_ids = list(prev.get("shown_dish_ids", [])) + [item["id"] for item in payload]
        prev["shown_dish_ids"] = remainder_ids
        for item in payload:
            rid = item.get("restaurant_id")
            if rid and rid not in prev.get("shown_restaurant_ids", []):
                prev.setdefault("shown_restaurant_ids", []).append(rid)
        prev["last_results"] = [
            {
                "id": item["id"], "name": item["name"], "price": item["price"],
                "restaurant_id": item.get("restaurant_id"), "restaurant_name": item.get("restaurant_name"),
                "restaurant_cuisine": item.get("restaurant_cuisine"),
            }
            for item in payload
        ]
        prices = [item["price"] for item in payload if isinstance(item.get("price"), int)]
        previous_min = prev.get("min_shown_price")
        mins = [p for p in (previous_min, min(prices) if prices else None) if isinstance(p, int)]
        prev["min_shown_price"] = min(mins) if mins else None
        sd["context"] = prev
    sd["cart_focus"] = False
    event = _recommendation_event(
        payload,
        title=title,
        note=note,
        total=total_available,
        supported_cities=await catalog_service.available_cities(session),
    )
    if not payload:
        return [], lead
    pieces: list[str] = [lead.strip()]
    if total_available > len(payload):
        pieces.append(f"Showing {len(payload)} of {total_available} matches.")
    listing = _options_list_text(payload)
    pieces.append(f"{listing}.")
    tail = next_step if next_step is not None else (
        "Tell me if you want one added (for example 'add <dish name> to my cart' — I'll preview before anything is placed), "
        "or refine with 'something cheaper', 'show all options', or 'any other restaurants?'."
    )
    if tail.strip():
        pieces.append(tail.strip())
    reply = " ".join(p for p in pieces if p)
    return [event], reply


def _cities_text(cities: list[str]) -> str:
    return ", ".join(cities) if cities else "none available yet"


async def _load_city_full(session, user, allergens, city: str, settings: Settings):
    """Return (restaurants, menus_by_restaurant_id) including unsafe dishes for diagnosis."""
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
            {"supported_cities": await catalog_service.available_cities(session)},
        )
    menus = await catalog_service._load_city_menu(session, user, allergens, restaurants, location, settings)
    return restaurants, menus


def _safe_pool_from_menus(restaurants, menus) -> list[tuple[Any, Any]]:
    pool: list[tuple[Any, Any]] = []
    for r in restaurants:
        if not r.is_open:
            continue
        for d in menus.get(r.id, []):
            if d.safe_for_user:
                pool.append((r, d))
    return pool


def _pick_alternative_pairs(
    pool: list[tuple[Any, Any]], *, budget: int | None, tokens: list[str] | None = None, limit: int = 3
) -> list[tuple[Any, Any]]:
    tokens = [t for t in (tokens or []) if t]
    affordable = [(r, d) for r, d in pool if budget is None or d.price <= budget]
    if tokens:
        similar = [(r, d) for r, d in affordable if all(t in _name_tokens(d.name) for t in tokens)]
        if similar:
            similar.sort(key=lambda x: (-x[1].rating, x[1].price, -x[0].rating, x[1].id))
            return _take_diverse_options(similar, limit=limit)
        partial = [(r, d) for r, d in affordable if any(t in _name_tokens(d.name) for t in tokens)]
        if partial:
            partial.sort(
                key=lambda x: (
                    -sum(1 for t in tokens if t in _name_tokens(x[1].name)),
                    -x[1].rating,
                    x[1].price,
                    -x[0].rating,
                    x[1].id,
                )
            )
            return _take_diverse_options(partial, limit=limit)
    affordable.sort(key=lambda x: (-x[1].rating, -x[0].rating, x[1].price, x[1].id))
    return _take_diverse_options(affordable, limit=limit)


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
# Option-first discovery + conversational follow-ups
# ---------------------------------------------------------------------------
def _option_title(spec: dict, meal: str | None) -> str:
    if spec.get("spicy"):
        base = "Spicy"
    elif spec.get("light"):
        base = "Lighter"
    elif spec.get("cuisine"):
        cuisine = str(spec["cuisine"])
        base = "Dessert" if cuisine.lower() == "desserts" else cuisine
    elif spec.get("tokens"):
        base = " ".join(str(t).title() for t in spec["tokens"])
    else:
        base = "Safe"
    if meal:
        base = f"{base} {meal}"
    return f"{base} options"


def _cart_remaining_budget(user, cart_view) -> int | None:
    if user.budget is None:
        return None
    return max(0, int(user.budget) - int(cart_view.pricing.total))


def _block_reason_for_dish(user, allergens: list[str], r, d) -> str:
    if not r.is_open:
        return f"{r.name} is currently closed, so I can't order from there"
    if not d.diet_ok:
        diet = (user.diet or "").lower()
        if diet == "veg":
            return "it contains meat or egg, which doesn't fit your vegetarian profile"
        if diet == "jain":
            if d.veg_type != "veg":
                return "it contains meat or egg, which doesn't fit your Jain profile"
            return "it isn't Jain-friendly, so it doesn't fit your Jain profile"
        if diet == "eggetarian":
            return "it contains meat, which doesn't fit your eggetarian profile"
        return f"it doesn't fit your {_diet_label(user.diet)} profile"
    if d.allergen_conflict:
        listed = ", ".join(a.replace("_", " ") for a in d.allergen_conflict)
        return f"it contains a declared allergen from your profile ({listed})"
    if d.allergen_unverifiable:
        custom = sorted(a for a in allergens if a not in DATASET_ALLERGENS)
        return (
            "your profile includes a custom allergen ("
            + ", ".join(custom)
            + ") that our dataset can't verify"
        )
    if d.allergen_unknown:
        return (
            "its allergen information is unknown in the dataset (no declared allergens), "
            "so I can't confirm it is safe for your allergy profile"
        )
    return "it doesn't fit your dietary or allergy profile"


def _token_profile_conflict_reason(user, allergens: list[str], tokens: list[str]) -> str:
    if not tokens:
        return ""
    tok_set = set(tokens)
    joined = " ".join(tokens)
    meat_tokens = {
        "chicken", "mutton", "beef", "pork", "fish", "prawn", "shrimp", "lamb", "meat",
        "seafood", "crab", "lobster", "keema", "gosht",
    }
    egg_tokens = {"egg", "omelette", "omelet"}
    diet = (user.diet or "").lower()
    if tok_set & meat_tokens:
        if diet == "veg":
            return f"your vegetarian profile doesn't include meat dishes like {joined}"
        if diet == "jain":
            return f"your Jain profile doesn't include meat dishes like {joined}"
        if diet == "eggetarian":
            return f"your eggetarian profile doesn't include meat dishes like {joined}"
    if tok_set & egg_tokens and diet in ("veg", "jain"):
        return f"your {_diet_label(user.diet)} profile doesn't include egg dishes like {joined}"
    known = set(allergens)
    for tok in tokens:
        for kw, allergen in _ALLERGEN_KEYWORDS.items():
            if (tok == kw or tok == _stem(kw)) and allergen in known:
                return (
                    f"your profile lists a {allergen.replace('_', ' ')} allergy and {tok} dishes may conflict with it"
                )
    return ""


def _save_restaurant_context(
    sd: dict,
    *,
    city: str,
    cuisine: str | None,
    query: str | None,
    open_only: bool,
    results,
    total: int,
    city_supported: bool,
    supported_cities: list[str],
    shown_ids: list[str] | None = None,
) -> None:
    if shown_ids is None:
        shown_ids = [r.id if hasattr(r, "id") else r["id"] for r in results]
    sd["context"] = {
        "kind": "restaurants",
        "city": city,
        "cuisine": cuisine,
        "query": query,
        "open_only": bool(open_only),
        "shown_restaurant_ids": list(shown_ids),
        "total": total,
        "city_supported": bool(city_supported),
        "supported_cities": list(supported_cities),
    }
    sd["cart_focus"] = False


async def _safe_alternative_offer(
    session,
    sd: dict,
    city: str,
    safe_pool: list[tuple[Any, Any]],
    tokens: list[str] | None,
    budget: int | None,
    *,
    meal: str | None = None,
    limit: int = 3,
):
    pairs = _pick_alternative_pairs(safe_pool, budget=budget, tokens=tokens, limit=limit)
    if not pairs:
        return None
    payload = [_recommended_payload(r, d) for r, d in pairs]
    spec: dict[str, Any] = {"sort": "best"}
    if budget is not None:
        spec["max_price"] = budget
    _save_dish_context(
        sd,
        city=city,
        meal=meal,
        spec=spec,
        results=payload,
        mode="new",
        requested_budget=budget,
    )
    sd["cart_focus"] = False
    event = _recommendation_event(
        payload,
        title="Safe alternatives",
        total=len(payload),
        supported_cities=await catalog_service.available_cities(session),
    )
    listing = (
        " Safe alternatives from open restaurants: "
        + _options_list_text(payload)
        + ". Nothing has been added to your cart — tell me 'add <dish name> to my cart' if you want one."
    )
    return [event], listing


def _no_alternative_tail(safe_pool: list[tuple[Any, Any]], city: str, budget: int | None) -> str:
    if not safe_pool:
        return f" I couldn't find any safe alternatives for your profile in {city}."
    if budget is not None:
        cheapest = min(d.price for _, d in safe_pool)
        if cheapest > budget:
            return (
                f" The lowest-priced safe option for your profile in {city} is ₹{cheapest}, "
                f"above your ₹{budget} limit."
            )
    return ""


async def _handle_discovery(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    text: str,
    city: str,
    settings: Settings,
    trace: list[dict],
) -> dict:
    meal = _find_meal(text)
    cuisine = _find_cuisine(message)
    tokens = _food_tokens(message)
    spicy = bool(re.search(r"\bspicy\b|\bhot\b", text))
    light = "light" in text
    max_eta = _extract_max_eta(message)
    msg_budget = _extract_budget(message)
    effective_budget = user.budget
    if msg_budget is not None:
        effective_budget = msg_budget if effective_budget is None else min(int(effective_budget), msg_budget)
    requested_budget = effective_budget
    veg_only = bool(re.search(r"\b(?:veg|vegetarian)\b", text)) and not re.search(r"\bnon\s*veg\b", text)
    jain_only = bool(re.search(r"\bjain\b", text))

    spec: dict[str, Any] = {}
    if cuisine:
        spec["cuisine"] = cuisine
    if tokens:
        spec["tokens"] = tokens
    if spicy:
        spec["spicy"] = True
    if light:
        spec["light"] = True
    if max_eta is not None:
        spec["max_eta"] = max_eta
    if effective_budget is not None:
        spec["max_price"] = effective_budget
    if veg_only:
        spec["veg_only"] = True
    if jain_only:
        spec["jain_only"] = True

    search_args: dict[str, Any] = {
        "city": city,
        "cuisine": cuisine,
        "query": " ".join(tokens) or None,
        "budget": effective_budget,
        "meal": meal,
    }
    started = time.perf_counter()
    traced = False

    def _finish(
        events: list[dict], reply: str, summary: str, *, err: AppError | None = None
    ) -> dict:
        nonlocal traced
        if not traced:
            traced = True
            if err is not None:
                trace.append(_trace_exc("search_dishes", search_args, started, err))
            else:
                trace.append(_trace_entry("search_dishes", search_args, True, started, summary=summary))
        return _out(events, reply)

    custom_allergens = sorted(a for a in allergens if a not in DATASET_ALLERGENS)
    if custom_allergens:
        named = ", ".join(custom_allergens)
        _save_dish_context(
            sd, city=city, meal=meal, spec=spec, results=[], mode="new", requested_budget=requested_budget
        )
        return _finish(
            [],
            (
                f"Your profile lists a custom allergen ({named}) that our dataset can't verify, "
                "so I can't confirm any dish is safe for you or offer a safe recommendation. "
                "Please check directly with the restaurant or update your allergy profile."
            ),
            "Profile has custom allergen(s) that cannot be verified",
        )

    guard_text = _strip_allergen_declarations(text)
    for kw, allergen in _ALLERGEN_KEYWORDS.items():
        if re.search(rf"\b{re.escape(kw)}\b", guard_text) and allergen in allergens:
            alt = await _resolve_alternatives(
                session, user, allergens, city, settings, effective_budget, max_eta, [kw]
            )
            return _finish(
                [],
                (
                    f"I can't order {kw} because your profile lists a {allergen.replace('_', ' ')} allergy, "
                    f"and I won't risk an allergen conflict. I can't verify any {kw} dish as safe for you from the dataset."
                    + (alt or _no_qualifying_alternatives_text(effective_budget))
                ),
                (
                    "Blocked allergen keyword; found safe alternatives"
                    if alt
                    else "Blocked allergen keyword; no safe alternatives found"
                ),
            )

    try:
        restaurants, menus = await _load_city_full(session, user, allergens, city, settings)
    except AppError as e:
        return _finish([_error_event(e)], e.message, f"Search error: {e.code}", err=e)

    if restaurants is None:
        _save_dish_context(
            sd, city=city, meal=meal, spec=spec, results=[], mode="new", requested_budget=requested_budget
        )
        sd["cart_focus"] = False
        supported = await catalog_service.available_cities(session)
        return _finish(
            [],
            (
                f"We don't have restaurants in {city} in our dataset yet. "
                f"Supported cities: {_cities_text(supported)}. Would you like to search in one of these cities instead?"
            ),
            f"No dataset restaurants in {city}",
        )

    safe_pool = _safe_pool_from_menus(restaurants, menus)
    if not safe_pool:
        _save_dish_context(
            sd, city=city, meal=meal, spec=spec, results=[], mode="new", requested_budget=requested_budget
        )
        supported = await catalog_service.available_cities(session)
        event = _recommendation_event(
            [],
            title=_option_title(spec, meal),
            total=0,
            note="No safe dishes for this profile.",
            supported_cities=supported,
        )
        return _finish(
            [event],
            (
                f"I couldn't find any safe dishes in {city} for your {_diet_label(user.diet)} profile"
                + (" and allergy profile" if allergens else "")
                + ". Nothing has been added to your cart."
            ),
            f"No safe dishes for profile in {city}",
        )

    matches = _filter_dish_pool(safe_pool, spec)
    scope = _describe_option_scope(spec, city, meal=meal, user=user)
    if matches:
        events, reply = await _present_option_results(
            session,
            user,
            allergens,
            sd,
            city=city,
            meal=meal,
            original_spec=spec,
            results_pairs=matches,
            mode="new",
            total_available=len(matches),
            requested_budget=requested_budget,
            lead=f"Sure — here are {scope}. Nothing has been added to your cart yet.",
            title=_option_title(spec, meal),
        )
        shown = len(events[0]["data"]["results"]) if events else 0
        return _finish(events, reply, f"Found {len(matches)} safe option(s); showing {shown}")

    hard_budget = user.budget
    budget_raised = (
        hard_budget != requested_budget
        and requested_budget is not None
        and (hard_budget is None or hard_budget > requested_budget)
    )
    if budget_raised:
        relaxed_spec = {k: v for k, v in spec.items() if k != "max_price"}
        if hard_budget is not None:
            relaxed_spec["max_price"] = hard_budget
        relaxed_spec["sort"] = "price"
        relaxed_matches = _filter_dish_pool(safe_pool, relaxed_spec)
        if relaxed_matches:
            min_price = min(d.price for _, d in relaxed_matches)
            if hard_budget is not None:
                detail = f"above your ₹{requested_budget} request but within your ₹{hard_budget} profile budget"
            else:
                detail = f"above your requested ₹{requested_budget} limit"
            lead = (
                f"I couldn't find any {scope}. The closest matching safe options start at ₹{min_price}, "
                f"{detail}. Nothing has been added to your cart yet."
            )
            events, reply = await _present_option_results(
                session,
                user,
                allergens,
                sd,
                city=city,
                meal=meal,
                original_spec=relaxed_spec,
                results_pairs=relaxed_matches,
                mode="closest",
                total_available=len(relaxed_matches),
                requested_budget=requested_budget,
                lead=lead,
                sort="price",
                title="Closest options",
                next_step=(
                    "Tell me a higher budget if you'd like to raise your limit, or 'add <dish name> to my cart' "
                    "to preview one — nothing is placed until you confirm."
                ),
            )
            return _finish(
                events, reply, f"No match under ₹{requested_budget}; showed {len(relaxed_matches)} closest above it"
            )

    alt_spec: dict[str, Any] = {"sort": "best"}
    if effective_budget is not None:
        alt_spec["max_price"] = effective_budget
    if veg_only:
        alt_spec["veg_only"] = True
    if jain_only:
        alt_spec["jain_only"] = True
    alt_matches = _filter_dish_pool(safe_pool, alt_spec)
    if alt_matches:
        budget_note = f" within ₹{effective_budget}" if effective_budget is not None else ""
        lead = (
            f"I couldn't find any {scope}. "
            f"Here are some safe alternatives for your {_diet_label(user.diet)} profile{budget_note}. "
            "Nothing has been added to your cart yet."
        )
        events, reply = await _present_option_results(
            session,
            user,
            allergens,
            sd,
            city=city,
            meal=None,
            original_spec=alt_spec,
            results_pairs=alt_matches,
            mode="new",
            total_available=len(alt_matches),
            requested_budget=requested_budget,
            lead=lead,
            title="Safe alternatives",
        )
        return _finish(events, reply, f"No exact match; showed {len(alt_matches)} safe alternatives")

    closest_spec: dict[str, Any] = {"sort": "price"}
    if hard_budget is not None:
        closest_spec["max_price"] = hard_budget
    closest_matches = _filter_dish_pool(safe_pool, closest_spec)
    if closest_matches:
        cheapest = min(d.price for _, d in closest_matches)
        if requested_budget is not None and hard_budget is not None:
            detail = f"above your ₹{requested_budget} request but within your profile budget of ₹{hard_budget}"
        elif requested_budget is not None:
            detail = f"above your ₹{requested_budget} request"
        else:
            detail = "within your profile budget"
        lead = (
            f"I couldn't find any {scope}. The closest safe options start at ₹{cheapest}, "
            f"{detail}, and they're different from what you asked for. Nothing has been added to your cart yet."
        )
        next_step = (
            "Raise your budget if you'd like to try one, or tell me 'add <dish name> to my cart' to preview it — "
            "nothing is placed until you confirm."
            if requested_budget is not None
            else "Tell me 'add <dish name> to my cart' to preview one, or refine with 'something cheaper' or 'show all options'."
        )
        events, reply = await _present_option_results(
            session,
            user,
            allergens,
            sd,
            city=city,
            meal=None,
            original_spec=closest_spec,
            results_pairs=closest_matches,
            mode="closest",
            total_available=len(closest_matches),
            requested_budget=requested_budget,
            lead=lead,
            sort="price",
            title="Closest options",
            next_step=next_step,
        )
        return _finish(events, reply, f"No match; showed {len(closest_matches)} closest safe options")

    reason = f"I couldn't find any {scope}."
    _save_dish_context(
        sd,
        city=city,
        meal=meal,
        spec=spec,
        results=[],
        mode="new",
        requested_budget=requested_budget,
        note="No safe options matched.",
    )
    event = _recommendation_event(
        [],
        title=_option_title(spec, meal),
        total=0,
        note="No safe options matched.",
        supported_cities=await catalog_service.available_cities(session),
    )
    reason = f"I couldn't find any {scope}. Nothing has been added to your cart. Try a different cuisine, dish, or budget."
    return _finish(
        [event],
        reason,
        "No safe options matched",
    )


async def _handle_next_dish_options(
    session,
    user,
    allergens: list[str],
    sd: dict,
    text: str,
    settings: Settings,
    trace: list[dict],
) -> dict:
    ctx = sd.get("context") if isinstance(sd.get("context"), dict) else None
    if not ctx or ctx.get("kind") != "dishes":
        started = time.perf_counter()
        trace.append(_trace_entry("search_dishes", {}, True, started, summary="No dish context to page"))
        return _out(
            [],
            "I don't have a current dish search to show more options for. Tell me what you're craving (a dish, cuisine, or budget) and I'll pull up safe options.",
        )
    city = ctx.get("city") or user.city.strip()
    spec = dict(ctx.get("spec") or ctx.get("original_spec") or {})
    meal = ctx.get("meal")
    label = ctx.get("label") or _context_label(spec, city, meal)
    shown = [i for i in (ctx.get("shown_dish_ids") or []) if isinstance(i, str)]
    shown_set = set(shown)
    search_args = {
        "city": city,
        "query": " ".join(spec.get("tokens") or []) or None,
        "cuisine": spec.get("cuisine"),
        "budget": spec.get("max_price"),
        "exclude_shown": len(shown_set),
    }
    started = time.perf_counter()
    traced = False

    def _finish(
        events: list[dict], reply: str, summary: str, *, err: AppError | None = None
    ) -> dict:
        nonlocal traced
        if not traced:
            traced = True
            if err is not None:
                trace.append(_trace_exc("search_dishes", search_args, started, err))
            else:
                trace.append(_trace_entry("search_dishes", search_args, True, started, summary=summary))
        return _out(events, reply)

    try:
        restaurants, menus = await _load_city_full(session, user, allergens, city, settings)
    except AppError as e:
        return _finish([_error_event(e)], e.message, f"Search error: {e.code}", err=e)
    if restaurants is None:
        return _finish(
            [],
            (
                f"We don't have restaurants in {city} in our dataset yet. "
                f"Supported cities: {_cities_text(await catalog_service.available_cities(session))}."
            ),
            f"No dataset restaurants in {city}",
        )
    safe_pool = _safe_pool_from_menus(restaurants, menus)
    matches = _filter_dish_pool(safe_pool, spec)
    if not matches:
        return _finish(
            [],
            f"I couldn't find any safe options for {label} that fit your profile. Try a different cuisine or budget.",
            "No safe options matched previous context",
        )
    remaining = [p for p in matches if p[1].id not in shown_set]
    if not remaining:
        return _finish(
            [],
            (
                f"That's all {len(matches)} safe options I found for {label}. Nothing has been added to your cart yet — "
                "tell me 'add <dish name> to my cart' to preview one, or ask for 'any other restaurants?'."
            ),
            f"All {len(matches)} matching options already shown",
        )
    events, reply = await _present_option_results(
        session,
        user,
        allergens,
        sd,
        city=city,
        meal=meal,
        original_spec=ctx.get("original_spec") or spec,
        results_pairs=remaining,
        mode=ctx.get("mode") or "refine",
        total_available=len(remaining),
        requested_budget=ctx.get("requested_budget"),
        lead=f"Here are more safe options for {label}. Nothing has been added to your cart yet.",
        limit=4,
        exclude_ids=shown_set,
        append_shown=False,
        title="More options",
    )
    shown_now = len(events[0]["data"]["results"]) if events else 0
    return _finish(events, reply, f"Showing next {shown_now} of {len(remaining)} remaining options")


async def _handle_show_all_options(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    text: str,
    settings: Settings,
    trace: list[dict],
) -> dict:
    ctx = sd.get("context") if isinstance(sd.get("context"), dict) else None
    if ctx and ctx.get("kind") == "restaurants":
        return await _handle_other_restaurants(session, user, allergens, sd, message, text, settings, trace)
    return await _handle_next_dish_options(session, user, allergens, sd, text, settings, trace)


async def _handle_other_restaurants(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    text: str,
    settings: Settings,
    trace: list[dict],
) -> dict:
    ctx = sd.get("context") if isinstance(sd.get("context"), dict) else None
    msg_city = _find_city(message)
    msg_cuisine = _find_cuisine(message)
    msg_tokens = _food_tokens(message)
    msg_query = " ".join(msg_tokens) if msg_tokens else None
    if ctx and ctx.get("kind") == "restaurants":
        city = msg_city or ctx.get("city") or user.city.strip()
        cuisine = msg_cuisine or ctx.get("cuisine")
        query = msg_query if msg_query is not None else (ctx.get("query") if msg_city is None else None)
        open_only = bool(ctx.get("open_only")) or ("open" in text)
        same_scope = (
            city.lower() == str(ctx.get("city") or "").lower()
            and cuisine == ctx.get("cuisine")
            and (msg_query is None or msg_query == ctx.get("query"))
        )
        shown = list(ctx.get("shown_restaurant_ids") or []) if same_scope else []
    elif ctx and ctx.get("kind") == "dishes":
        spec = ctx.get("spec") or {}
        city = msg_city or ctx.get("city") or user.city.strip()
        cuisine = msg_cuisine or spec.get("cuisine")
        query = msg_query or (" ".join(spec.get("tokens") or []) or None)
        open_only = "open" in text
        same_scope = city.lower() == str(ctx.get("city") or "").lower()
        shown = list(ctx.get("shown_restaurant_ids") or []) if same_scope else []
    else:
        city = msg_city or user.city.strip()
        cuisine = msg_cuisine
        query = msg_query
        open_only = "open" in text
        same_scope = False
        shown = []
    if cuisine:
        query = None
    if query:
        query = query[:100]
    inp = SearchRestaurantsInput(
        city=city,
        cuisine=cuisine,
        query=query,
        open_only=open_only,
        limit=25,
    )
    try:
        res = await _traced_search_restaurants(session, user, allergens, inp, settings, trace)
    except AppError as e:
        return _out([_error_event(e)], e.message)

    if not res.city_supported:
        _save_restaurant_context(
            sd,
            city=city,
            cuisine=cuisine,
            query=query,
            open_only=open_only,
            results=[],
            total=0,
            city_supported=False,
            supported_cities=res.supported_cities,
            shown_ids=[],
        )
        events = [{"type": "restaurant_list", "data": res.model_dump(mode="json")}]
        reply = (
            f"We don't have restaurants in {city} in our dataset yet. "
            f"Supported cities: {', '.join(res.supported_cities)}. Would you like to search one of these?"
        )
        return _out(events, reply)

    shown_set = set(shown)
    remaining = [r for r in res.results if r.id not in shown_set]
    if not remaining:
        _save_restaurant_context(
            sd,
            city=city,
            cuisine=cuisine,
            query=query,
            open_only=open_only,
            results=[],
            total=res.total,
            city_supported=True,
            supported_cities=res.supported_cities,
            shown_ids=shown,
        )
        if res.total == 0:
            cuisine_note = f" for {cuisine}" if cuisine else ""
            reply = (
                f"I couldn't find any matching restaurants{cuisine_note} in {city}. "
                "Try a different cuisine or ask me for safe dish options."
            )
        elif shown:
            reply = (
                f"That's all {res.total} matching restaurant(s) I found in {city} — you've already seen them. "
                "Ask 'show all options' to revisit dishes, or try a different cuisine."
            )
        else:
            reply = f"I couldn't find any new restaurants in {city}. Try a different cuisine or ask me for safe dish options."
        return _out([], reply)

    page = remaining[:5]
    new_shown = list(shown) + [r.id for r in page]
    more = len(remaining) - len(page)
    _save_restaurant_context(
        sd,
        city=city,
        cuisine=cuisine,
        query=query,
        open_only=open_only,
        results=page,
        total=res.total,
        city_supported=True,
        supported_cities=res.supported_cities,
        shown_ids=new_shown,
    )
    data = res.model_dump(mode="json")
    data["results"] = [r.model_dump(mode="json") for r in page]
    data["limit"] = 5
    data["offset"] = len(shown)
    data["total"] = res.total
    events = [{"type": "restaurant_list", "data": data}]
    names = "; ".join(
        f"{r.name} ({r.cuisine}, ⭐ {r.rating}, {r.safe_dish_count} safe dishes)" for r in page
    )
    if len(shown) == 0 and not same_scope:
        reply = f"Here are {len(page)} restaurant(s) in {city}: {names}."
    else:
        reply = f"Here are {len(page)} more restaurant(s) in {city}: {names}."
    if more > 0:
        reply += f" Ask 'any other restaurants?' for {more} more."
    else:
        reply += " That's all of them — ask 'show all options' to revisit dishes or refine your search."
    return _out(events, reply)


async def _cheaper_from_cart(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    text: str,
    cart_view,
    settings: Settings,
    trace: list[dict],
) -> dict:
    items = list(cart_view.items)
    target = next((i for i in items if i.dish_id == sd.get("last_dish_id")), None) or items[0]
    anchor_price = int(target.unit_price)
    cart_ids = {i.dish_id for i in items}
    city = (
        _find_city(message)
        or (cart_view.restaurant.city if cart_view.restaurant else None)
        or user.city.strip()
    )
    cap = anchor_price - 1
    if user.budget is not None:
        remaining = _cart_remaining_budget(user, cart_view) or 0
        swap_budget = (remaining + int(target.line_total)) // max(1, int(target.quantity))
        cap = min(cap, swap_budget)
    search_args = {
        "city": city,
        "max_price": cap,
        "anchor_dish": target.name,
        "exclude_cart": len(cart_ids),
    }
    started = time.perf_counter()
    traced = False

    def _finish(
        events: list[dict], reply: str, summary: str, *, err: AppError | None = None
    ) -> dict:
        nonlocal traced
        if not traced:
            traced = True
            if err is not None:
                trace.append(_trace_exc("search_dishes", search_args, started, err))
            else:
                trace.append(_trace_entry("search_dishes", search_args, True, started, summary=summary))
        return _out(events, reply)

    try:
        restaurants, menus = await _load_city_full(session, user, allergens, city, settings)
    except AppError as e:
        return _finish([_error_event(e)], e.message, f"Search error: {e.code}", err=e)
    if restaurants is None:
        return _finish(
            [],
            (
                f"I couldn't check cheaper options in {city} because we don't have restaurants there in our dataset yet. "
                f"Supported cities: {_cities_text(await catalog_service.available_cities(session))}. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            f"No dataset restaurants in {city}",
        )
    safe_pool = _safe_pool_from_menus(restaurants, menus)
    restaurant_id = cart_view.restaurant.id if cart_view.restaurant else None
    same_spec: dict[str, Any] = {"max_price": cap, "sort": "price"}
    if restaurant_id:
        same_spec["restaurant_id"] = restaurant_id
    same_matches = [p for p in _filter_dish_pool(safe_pool, same_spec) if p[1].id not in cart_ids]
    if same_matches:
        events, reply = await _present_option_results(
            session,
            user,
            allergens,
            sd,
            city=city,
            meal=None,
            original_spec=same_spec,
            results_pairs=same_matches,
            mode="refine",
            total_available=len(same_matches),
            requested_budget=user.budget,
            lead=(
                f"Here are cheaper safe options from {cart_view.restaurant.name} than {target.name} (₹{anchor_price}). "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            limit=4,
            exclude_ids=cart_ids,
            sort="price",
            title="Cheaper options",
            next_step=(
                f"Tell me 'swap {target.name} for <dish name>' to preview the swap, or 'add <dish name> to my cart' "
                "to preview adding one — nothing is placed until you confirm."
            ),
        )
        return _finish(
            events, reply, f"Found {len(same_matches)} cheaper option(s) at {cart_view.restaurant.name}"
        )
    wide_spec: dict[str, Any] = {"max_price": cap, "sort": "price"}
    wide_matches = [p for p in _filter_dish_pool(safe_pool, wide_spec) if p[1].id not in cart_ids]
    if wide_matches:
        restaurant_note = f" at {cart_view.restaurant.name}" if cart_view.restaurant else ""
        events, reply = await _present_option_results(
            session,
            user,
            allergens,
            sd,
            city=city,
            meal=None,
            original_spec=wide_spec,
            results_pairs=wide_matches,
            mode="refine",
            total_available=len(wide_matches),
            requested_budget=user.budget,
            lead=(
                f"There are no cheaper safe options{restaurant_note} than {target.name} (₹{anchor_price}), "
                f"so here are cheaper safe picks from other restaurants in {city}. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            limit=4,
            exclude_ids=cart_ids,
            sort="price",
            title="Cheaper options",
            next_step=(
                "Tell me 'add <dish name> to my cart' to preview one (I'll ask before replacing your current cart), "
                "or refine with 'show all options'."
            ),
        )
        return _finish(events, reply, f"Found {len(wide_matches)} cheaper option(s) elsewhere in {city}")
    return _finish(
        [],
        (
            f"I couldn't find a cheaper safe option than {target.name} (₹{anchor_price}) in {city} for your profile. "
            "I haven't changed your cart, and nothing has been added yet. Try asking for something else or raising your budget."
        ),
        "No cheaper safe options found",
    )


async def _cheaper_from_dish_context(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    settings: Settings,
    trace: list[dict],
) -> dict:
    prev = sd.get("context") if isinstance(sd.get("context"), dict) else {}
    last_prices = [
        item["price"] for item in prev.get("last_results", []) if isinstance(item.get("price"), int)
    ]
    anchor = min(last_prices) if last_prices else prev.get("min_shown_price")
    if not isinstance(anchor, int):
        return await _cheaper_fallback(session, user, allergens, sd, message, settings, trace)
    base_spec = dict(prev.get("original_spec") or prev.get("spec") or {})
    base_spec.pop("sort", None)
    base_spec.pop("min_price", None)
    cap = anchor - 1
    if user.budget is not None:
        cap = min(cap, int(user.budget))
    base_spec["max_price"] = cap
    base_spec["sort"] = "price"
    city = _find_city(message) or prev.get("city") or user.city.strip()
    meal = prev.get("meal")
    label = prev.get("label") or _context_label(
        prev.get("original_spec") or prev.get("spec") or {}, prev.get("city") or city, meal
    )
    shown = set(prev.get("shown_dish_ids") or [])
    search_args = {
        "city": city,
        "query": " ".join(base_spec.get("tokens") or []) or None,
        "cuisine": base_spec.get("cuisine"),
        "budget": cap,
        "anchor_price": anchor,
    }
    started = time.perf_counter()
    traced = False

    def _finish(
        events: list[dict], reply: str, summary: str, *, err: AppError | None = None
    ) -> dict:
        nonlocal traced
        if not traced:
            traced = True
            if err is not None:
                trace.append(_trace_exc("search_dishes", search_args, started, err))
            else:
                trace.append(_trace_entry("search_dishes", search_args, True, started, summary=summary))
        return _out(events, reply)

    try:
        restaurants, menus = await _load_city_full(session, user, allergens, city, settings)
    except AppError as e:
        return _finish([_error_event(e)], e.message, f"Search error: {e.code}", err=e)
    if restaurants is None:
        return _finish(
            [],
            (
                f"We don't have restaurants in {city} in our dataset yet. "
                f"Supported cities: {_cities_text(await catalog_service.available_cities(session))}. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            f"No dataset restaurants in {city}",
        )
    safe_pool = _safe_pool_from_menus(restaurants, menus)
    matches = [p for p in _filter_dish_pool(safe_pool, base_spec) if p[1].id not in shown]
    if matches:
        events, reply = await _present_option_results(
            session,
            user,
            allergens,
            sd,
            city=city,
            meal=None,
            original_spec=base_spec,
            results_pairs=matches,
            mode="refine",
            total_available=len(matches),
            requested_budget=cap,
            lead=(
                f"Here are cheaper safe options than the ₹{anchor} picks shown for {label}. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            limit=4,
            exclude_ids=shown,
            sort="price",
            title="Cheaper options",
        )
        return _finish(events, reply, f"Found {len(matches)} cheaper option(s) under ₹{anchor}")
    return _finish(
        [],
        (
            f"I couldn't find a cheaper safe option than the ₹{anchor} picks for {label}. "
            "I haven't changed your cart, and nothing has been added yet. Try a different cuisine or budget."
        ),
        "No cheaper safe options under anchor",
    )


async def _cheaper_from_restaurant_context(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    settings: Settings,
    trace: list[dict],
) -> dict:
    ctx = sd.get("context") if isinstance(sd.get("context"), dict) else {}
    city = _find_city(message) or ctx.get("city") or user.city.strip()
    search_args = {"city": city, "query": ctx.get("query"), "cuisine": ctx.get("cuisine")}
    started = time.perf_counter()
    traced = False

    def _finish(
        events: list[dict], reply: str, summary: str, *, err: AppError | None = None
    ) -> dict:
        nonlocal traced
        if not traced:
            traced = True
            if err is not None:
                trace.append(_trace_exc("search_dishes", search_args, started, err))
            else:
                trace.append(_trace_entry("search_dishes", search_args, True, started, summary=summary))
        return _out(events, reply)

    try:
        restaurants, menus = await _load_city_full(session, user, allergens, city, settings)
    except AppError as e:
        return _finish([_error_event(e)], e.message, f"Search error: {e.code}", err=e)
    if restaurants is None:
        return _finish(
            [],
            (
                f"We don't have restaurants in {city} in our dataset yet. "
                f"Supported cities: {_cities_text(await catalog_service.available_cities(session))}. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            f"No dataset restaurants in {city}",
        )
    safe_pool = _safe_pool_from_menus(restaurants, menus)
    if not safe_pool:
        return _finish(
            [],
            (
                f"I couldn't find any safe dishes in {city} for your profile. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            "No safe dishes in city",
        )
    shown = set(ctx.get("shown_restaurant_ids") or [])
    shown_prices = [d.price for r, d in safe_pool if r.id in shown]
    anchor = min(shown_prices) if shown_prices else min(d.price for _, d in safe_pool)
    cap = anchor - 1
    if user.budget is not None:
        cap = min(cap, int(user.budget))
    spec: dict[str, Any] = {"max_price": cap, "sort": "price"}
    matches = _filter_dish_pool(safe_pool, spec)
    if matches:
        events, reply = await _present_option_results(
            session,
            user,
            allergens,
            sd,
            city=city,
            meal=None,
            original_spec=spec,
            results_pairs=matches,
            mode="refine",
            total_available=len(matches),
            requested_budget=cap,
            lead=(
                f"Here are cheaper safe options in {city} than the ₹{anchor} lowest price among the restaurants shown. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            limit=4,
            sort="price",
            title="Cheaper options",
        )
        return _finish(events, reply, f"Found {len(matches)} cheaper option(s) under ₹{anchor}")
    return _finish(
        [],
        (
            f"I couldn't find a cheaper safe dish than ₹{anchor} in {city} for your profile. "
            "I haven't changed your cart, and nothing has been added yet. Try a different city or cuisine."
        ),
        "No cheaper safe options under restaurant anchor",
    )


async def _cheaper_fallback(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    settings: Settings,
    trace: list[dict],
) -> dict:
    city = _find_city(message) or user.city.strip()
    search_args = {"city": city, "max_price": user.budget, "sort": "price"}
    started = time.perf_counter()
    traced = False

    def _finish(
        events: list[dict], reply: str, summary: str, *, err: AppError | None = None
    ) -> dict:
        nonlocal traced
        if not traced:
            traced = True
            if err is not None:
                trace.append(_trace_exc("search_dishes", search_args, started, err))
            else:
                trace.append(_trace_entry("search_dishes", search_args, True, started, summary=summary))
        return _out(events, reply)

    try:
        restaurants, menus = await _load_city_full(session, user, allergens, city, settings)
    except AppError as e:
        return _finish([_error_event(e)], e.message, f"Search error: {e.code}", err=e)
    if restaurants is None:
        return _finish(
            [],
            (
                f"We don't have restaurants in {city} in our dataset yet. "
                f"Supported cities: {_cities_text(await catalog_service.available_cities(session))}. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            f"No dataset restaurants in {city}",
        )
    safe_pool = _safe_pool_from_menus(restaurants, menus)
    if not safe_pool:
        return _finish(
            [],
            (
                f"I couldn't find any safe dishes in {city} for your profile. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            "No safe dishes in city",
        )
    spec: dict[str, Any] = {"sort": "price"}
    if user.budget is not None:
        spec["max_price"] = int(user.budget)
    matches = _filter_dish_pool(safe_pool, spec)
    if matches:
        events, reply = await _present_option_results(
            session,
            user,
            allergens,
            sd,
            city=city,
            meal=None,
            original_spec=spec,
            results_pairs=matches,
            mode="new",
            total_available=len(matches),
            requested_budget=user.budget,
            lead=(
                f"Here are the most budget-friendly safe options for your profile in {city}. "
                "I haven't changed your cart, and nothing has been added yet."
            ),
            limit=4,
            sort="price",
            title="Cheaper options",
        )
        return _finish(events, reply, f"Found {len(matches)} budget-friendly safe option(s)")

    cheapest = min(d.price for _, d in safe_pool)
    above_spec: dict[str, Any] = {"sort": "price"}
    above_matches = _filter_dish_pool(safe_pool, above_spec)
    lead = (
        f"I couldn't find any safe option within your ₹{user.budget} budget in {city} for your profile — "
        f"the lowest-priced safe dish starts at ₹{cheapest}. Here are the closest safe options, all above your budget. "
        "I haven't changed your cart, and nothing has been added yet."
    )
    next_step = (
        f"Raise your budget above ₹{cheapest} if you'd like one of these, then tell me 'add <dish name> to my cart' — "
        "I'll only preview and nothing is placed without your confirmation."
    )
    events, reply = await _present_option_results(
        session,
        user,
        allergens,
        sd,
        city=city,
        meal=None,
        original_spec=above_spec,
        results_pairs=above_matches,
        mode="closest",
        total_available=len(above_matches),
        requested_budget=user.budget,
        lead=lead,
        limit=4,
        sort="price",
        title="Closest options",
        next_step=next_step,
    )
    return _finish(events, reply, f"Budget below lowest safe price ₹{cheapest}; showed closest above budget")


async def _handle_cheaper(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    text: str,
    settings: Settings,
    trace: list[dict],
) -> dict:
    cart_view = await _traced_view_cart(session, user, allergens, trace)
    ctx = sd.get("context") if isinstance(sd.get("context"), dict) else None
    has_items = bool(cart_view.items)
    kind = ctx.get("kind") if ctx else None
    if has_items and (sd.get("cart_focus") or kind != "dishes"):
        return await _cheaper_from_cart(session, user, allergens, sd, message, text, cart_view, settings, trace)
    if kind == "dishes":
        return await _cheaper_from_dish_context(session, user, allergens, sd, message, settings, trace)
    if has_items:
        return await _cheaper_from_cart(session, user, allergens, sd, message, text, cart_view, settings, trace)
    if kind == "restaurants":
        return await _cheaper_from_restaurant_context(session, user, allergens, sd, message, settings, trace)
    return await _cheaper_fallback(session, user, allergens, sd, message, settings, trace)


async def _handle_add_by_name(
    session,
    user,
    allergens: list[str],
    sd: dict,
    message: str,
    settings: Settings,
    now: datetime,
    trace: list[dict],
) -> dict | None:
    parsed = _parse_add_by_name(message)
    if parsed is None:
        return None
    phrase, quantity = parsed
    sd["awaiting"] = None
    started = time.perf_counter()
    traced = False

    def _trace_search(summary: str, *, ok: bool = True, err: AppError | None = None) -> None:
        nonlocal traced
        if traced:
            return
        traced = True
        if err is not None:
            trace.append(_trace_exc("search_dishes", search_args, started, err))
        else:
            trace.append(_trace_entry("search_dishes", search_args, True, started, summary=summary))

    search_args: dict[str, Any] = {"query": phrase, "quantity": quantity}

    def _finish(
        events: list[dict], reply: str, summary: str, *, err: AppError | None = None
    ) -> dict:
        _trace_search(summary, err=err)
        return _out(events, reply)

    if quantity > 20:
        return _finish(
            [],
            "I can add at most 20 of one dish per line. What smaller quantity would you like?",
            "Requested quantity above per-line limit",
        )

    found_rest = None
    m_from = re.search(r"\bfrom\s+(.+)$", phrase, re.IGNORECASE)
    if m_from:
        rest_phrase = m_from.group(1).strip(" .,!?")
        phrase = phrase[: m_from.start()].strip(" .,!?")
        if rest_phrase:
            found_rest = (
                await session.execute(
                    select(Restaurant)
                    .where(func.lower(Restaurant.name) == rest_phrase.lower())
                    .order_by(Restaurant.id)
                )
            ).scalars().first()
            if found_rest is None:
                found_rest = (
                    await session.execute(
                        select(Restaurant)
                        .where(func.lower(Restaurant.name).like(f"%{rest_phrase.lower()}%"))
                        .order_by(Restaurant.id)
                    )
                ).scalars().first()
            if found_rest is None:
                return _finish(
                    [],
                    (
                        f"I couldn't find a restaurant called \"{rest_phrase}\" in our dataset, so I can't add that dish. "
                        "Tell me a dish and I'll look for safe options from real menus."
                    ),
                    f"Restaurant '{rest_phrase}' not found",
                )

    budget_msg = _extract_budget(phrase)
    cuisine_hint = _find_cuisine(phrase)
    tokens = _food_tokens(phrase)
    display = re.sub(
        r"(?:\b(?:under|below|less\s+than|within|max(?:imum)?|budget(?:\s+of)?|upto|up\s+to|no\s+more\s+than)\s*)?"
        r"(?:rs\.?|₹|inr)\s*\d+\b"
        r"|\b(?:under|below|less\s+than|within|max(?:imum)?|budget(?:\s+of)?|upto|up\s+to|no\s+more\s+than)\s+\d+\b",
        " ",
        phrase,
        flags=re.IGNORECASE,
    )
    display = re.sub(r"\s+", " ", display).strip(" .,!?")
    if not display:
        display = phrase or "that dish"
    city = found_rest.city if found_rest is not None else (_find_city(message) or user.city.strip())
    search_args.update(
        {
            "city": city,
            "cuisine": cuisine_hint,
            "restaurant_id": found_rest.id if found_rest is not None else None,
            "tokens": tokens,
        }
    )

    if not tokens and cuisine_hint is None:
        return _finish(
            [],
            (
                f"What dish would you like me to add from {found_rest.name}? "
                "Tell me 'add <dish name> to my cart' or 'add D0001 to cart'."
                if found_rest is not None
                else "What dish would you like me to add? Tell me 'add <dish name> to my cart' or 'add D0001 to cart'."
            ),
            "Clarification needed: no dish name in add-by-name request",
        )

    custom_allergens = sorted(a for a in allergens if a not in DATASET_ALLERGENS)
    if custom_allergens:
        named = ", ".join(custom_allergens)
        return _finish(
            [],
            (
                f"Your profile lists a custom allergen ({named}) that our dataset can't verify, "
                f"so I couldn't find a verifiable safe option for \"{display}\" and haven't added it to your cart. "
                "Please check directly with the restaurant or update your allergy profile."
            ),
            "Profile has custom allergen(s) that cannot be verified",
        )

    cart_before = await cart_service.build_cart_view(session, user, allergens)
    msg_cap = int(budget_msg) // quantity if budget_msg is not None else None
    if user.budget is not None:
        remaining = max(0, int(user.budget) - int(cart_before.pricing.total))
        alt_limit = remaining // quantity
    else:
        alt_limit = None
    if msg_cap is not None:
        alt_limit = msg_cap if alt_limit is None else min(alt_limit, msg_cap)

    def _cap_for(r) -> int | None:
        cap: int | None = None
        if user.budget is not None:
            if cart_before.restaurant is not None and r.id == cart_before.restaurant.id:
                cap = max(0, int(user.budget) - int(cart_before.pricing.total)) // quantity
            else:
                cap = int(user.budget) // quantity
        if msg_cap is not None:
            cap = msg_cap if cap is None else min(cap, msg_cap)
        return cap

    try:
        restaurants, menus = await _load_city_full(session, user, allergens, city, settings)
    except AppError as e:
        return _finish([_error_event(e)], e.message, f"Search error: {e.code}", err=e)
    if restaurants is None:
        return _finish(
            [],
            (
                f"We don't have restaurants in {city} in our dataset yet. "
                f"Supported cities: {_cities_text(await catalog_service.available_cities(session))}. "
                "Try one of these cities, or tell me a dish in your profile city."
            ),
            f"No dataset restaurants in {city}",
        )

    all_matches: list[tuple[Any, Any]] = []
    for r in restaurants:
        if found_rest is not None and r.id != found_rest.id:
            continue
        if cuisine_hint and r.cuisine.lower() != cuisine_hint.lower():
            continue
        for d in menus.get(r.id, []):
            nt = _name_tokens(d.name)
            if tokens and not all(t in nt for t in tokens):
                continue
            if not tokens and cuisine_hint is None:
                continue
            all_matches.append((r, d))

    safe_pool = _safe_pool_from_menus(restaurants, menus)
    safe_open = [p for p in all_matches if p[0].is_open and p[1].safe_for_user]
    if safe_open:
        def _rank_open(pair):
            r, d = pair
            cap = _cap_for(r)
            affordable = 0 if (cap is None or d.price <= cap) else 1
            return (affordable, -float(d.rating), d.price, d.id)

        safe_open.sort(key=_rank_open)
        chosen_r, chosen_d = safe_open[0]
        _trace_search(f"Matched {chosen_d.name} (₹{chosen_d.price}) at {chosen_r.name}")
        try:
            ev, reply = await _do_add_and_preview(
                session,
                user,
                allergens,
                sd,
                dish_id=chosen_d.id,
                quantity=quantity,
                replace_cart=False,
                settings=settings,
                now=now,
                trace=trace,
            )
            return _out(ev, reply)
        except AppError as e:
            if e.code == "CART_RESTAURANT_CONFLICT":
                sd["awaiting"] = {"type": "replace_cart", "dish_id": chosen_d.id, "quantity": quantity}
                return _out(
                    [_error_event(e)],
                    e.message + " Reply 'replace cart' to replace it, or pick something from your current restaurant.",
                )
            if e.code == "BUDGET_EXCEEDED":
                base = (
                    f"I couldn't find a safe match for \"{display}\" within your budget "
                    f"because {e.message.rstrip('.')}."
                )
                events = [_error_event(e)]
                offer = await _safe_alternative_offer(
                    session, sd, city, safe_pool, tokens, alt_limit, meal=_find_meal(message)
                )
                if offer is not None:
                    alt_events, listing = offer
                    events.extend(alt_events)
                    reply = base + listing
                else:
                    reply = base + _no_alternative_tail(safe_pool, city, alt_limit)
                return _out(events, reply)
            events = [_error_event(e)]
            return _out(events, e.message)

    if all_matches:
        def _rank_blocked(pair):
            r, d = pair
            exact = 1 if d.name.lower() == display.lower() else 0
            return (0 if r.is_open else 1, -exact, -float(d.rating), d.price, d.id)

        rep_r, rep_d = min(all_matches, key=_rank_blocked)
        reason = _block_reason_for_dish(user, allergens, rep_r, rep_d)
        base = f"I couldn't find a safe match for \"{display}\" because {reason}."
        events: list[dict] = []
        offer = await _safe_alternative_offer(
            session, sd, city, safe_pool, tokens, alt_limit, meal=_find_meal(message)
        )
        if offer is not None:
            alt_events, listing = offer
            events.extend(alt_events)
            reply = base + listing
        else:
            reply = base + _no_alternative_tail(safe_pool, city, alt_limit)
        return _finish(events, reply, f"No safe match: {reason}")

    base = f"I couldn't find \"{display}\" in our dataset in {city}."
    extras: list[str] = []
    if found_rest is not None:
        extras.append(f"I checked the menu at {found_rest.name}, but there is no matching dish.")
    elif cuisine_hint and not any(
        r.cuisine.lower() == cuisine_hint.lower() and r.is_open for r in restaurants
    ):
        extras.append(f"There are no {cuisine_hint} restaurants in {city} in our dataset.")
    conflict = _token_profile_conflict_reason(user, allergens, tokens)
    if conflict:
        extras.append(f"Also, {conflict}.")
    events = []
    offer = await _safe_alternative_offer(
        session, sd, city, safe_pool, tokens, alt_limit, meal=_find_meal(message)
    )
    prefix = base + (" " + " ".join(extras) if extras else "")
    if offer is not None:
        alt_events, listing = offer
        events.extend(alt_events)
        reply = prefix + listing
    else:
        reply = prefix + _no_alternative_tail(safe_pool, city, alt_limit)
    return _finish(events, reply, f"No dish matched '{display}'")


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
        view_cart_request = text in {"cart", "view cart", "show cart", "my cart"} or (
            "cart" in text and any(k in text for k in ("what", "whats", "view", "show", "in my", "my cart"))
        )
        if view_cart_request and not re.search(
            r"\b(?:add|put|throw|toss|remove|drop|delete|swap|replace)\b", text
        ):
            view = await _traced_view_cart(session, user, allergens, trace)
            events.append({"type": "cart", "data": view.model_dump(mode="json")})
            sd["cart_focus"] = bool(view.items)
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
                if taste_mode == "another":
                    ctx = sd.get("context") if isinstance(sd.get("context"), dict) else None
                    if ctx and ctx.get("kind") == "restaurants":
                        return await _handle_other_restaurants(
                            session, user, allergens, sd, message, text, settings, trace
                        )
                    if ctx and ctx.get("kind") == "dishes":
                        return await _handle_next_dish_options(
                            session, user, allergens, sd, text, settings, trace
                        )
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

        # 14b) Explicit "add <dish name> to my cart" ----------------------------------
        handled = await _handle_add_by_name(
            session, user, allergens, sd, message, settings, now, trace
        )
        if handled is not None:
            return handled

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

        # 15b) Conversational follow-ups: show all / other restaurants / cheaper / discovery
        if _is_show_all_options(text):
            return await _handle_show_all_options(
                session, user, allergens, sd, message, text, settings, trace
            )
        if _is_other_restaurants(text):
            return await _handle_other_restaurants(
                session, user, allergens, sd, message, text, settings, trace
            )
        if _is_cheaper_request(text):
            return await _handle_cheaper(
                session, user, allergens, sd, message, text, settings, trace
            )
        if _wants_discovery(text):
            ctx = sd.get("context") if isinstance(sd.get("context"), dict) else None
            city = _find_city(message) or (ctx.get("city") if ctx else None) or user.city.strip()
            return await _handle_discovery(
                session, user, allergens, sd, message, text, city, settings, trace
            )

        # 16) Interpret ordering / search request --------------------------------------
        city = _find_city(message) or user.city.strip()
        cuisine = _find_cuisine(message)
        tokens = _food_tokens(message)
        budget_msg = _extract_budget(message)
        max_eta = _extract_max_eta(message)
        spicy = bool(re.search(r"\bspicy\b|\bhot\b", text))
        light = "light" in text
        quantity = _extract_quantity(message)
        effective_budget = user.budget
        if budget_msg is not None:
            effective_budget = budget_msg if effective_budget is None else min(effective_budget, budget_msg)

        search_words = ("show", "find", "search", "list", "restaurants", "where", "options", "what cuisines")
        looks_like_search = any(w in text.split() or f" {w} " in f" {text} " for w in search_words) or (
            cuisine is not None and not tokens and _find_city(message) is not None and not re.search(r"\b(allergic|without|free|under|below|budget|order|want|get|need)\b", text)
        )

        if looks_like_search and not any(w in text.split() for w in ("order", "add")) and _extract_restaurant_phrase(message) is None:
            try:
                query = " ".join(tokens) if tokens and not cuisine else None
                inp = SearchRestaurantsInput(
                    city=city,
                    cuisine=cuisine,
                    query=query,
                    open_only="open" in text,
                    limit=10,
                )
                res = await _traced_search_restaurants(session, user, allergens, inp, settings, trace)
                events.append({"type": "restaurant_list", "data": res.model_dump(mode="json")})
                _save_restaurant_context(
                    sd,
                    city=city,
                    cuisine=cuisine,
                    query=query,
                    open_only="open" in text,
                    results=res.results,
                    total=res.total,
                    city_supported=res.city_supported,
                    supported_cities=res.supported_cities,
                    shown_ids=[r.id for r in res.results] if res.city_supported else [],
                )
                if not res.city_supported:
                    reply = (
                        f"We don't have restaurants in {city} in our dataset yet. "
                        f"Supported cities: {', '.join(res.supported_cities)}. Would you like to search one of these?"
                    )
                elif res.total == 0:
                    search_note = (
                        f" a {cuisine} search"
                        if cuisine
                        else (f' a search for "{query}"' if query else " a restaurant search")
                    )
                    reply = (
                        f"No restaurants matched{search_note} in {city}. "
                        "Try another cuisine or dish, or ask me for a safe recommendation."
                    )
                else:
                    names = "; ".join(f"{r.name} ({r.cuisine}, ⭐ {r.rating}, {r.safe_dish_count} safe dishes)" for r in res.results[:3])
                    reply = f"I found {res.total} matching restaurants in {city}. Top picks: {names}."
                    if res.total > len(res.results):
                        reply += " Ask 'any other restaurants?' to see more."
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
                alt = await _resolve_alternatives(
                    session, user, allergens, city, settings, effective_budget, max_eta, [kw]
                )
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
                        + (alt or _no_qualifying_alternatives_text(effective_budget))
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
                    f"We don't have restaurants in {city} in our dataset yet. "
                    f"Supported cities: {_cities_text(await catalog_service.available_cities(session))}. "
                    "Would you like to search in one of these cities instead?"
                ),
            )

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
            reply = (
                (reason + alt)
                if alt
                else (reason + _no_qualifying_alternatives_text(effective_budget) + " Would you like to try a different cuisine, budget, or city?")
            )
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




