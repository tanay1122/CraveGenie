"""Pure domain rules shared by REST, MCP tools and the agent (no I/O)."""
from __future__ import annotations

import math
import re

DATASET_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
)
DATASET_CITIES: tuple[str, ...] = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
DIETS: tuple[str, ...] = ("veg", "jain", "eggetarian", "nonveg")
DATASET_CUISINES: tuple[str, ...] = (
    "Biryani",
    "Chinese",
    "Desserts",
    "Healthy",
    "North Indian",
    "Seafood",
    "South Indian",
    "Street Food",
)

_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "groundnut(s)": "peanut",
    "egg": "egg",
    "eggs": "egg",
    "dairy": "dairy",
    "milk": "dairy",
    "milk products": "dairy",
    "dairy products": "dairy",
    "gluten": "gluten",
    "shellfish": "shellfish",
    "shell fish": "shellfish",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "tree-nut": "tree_nut",
    "tree-nuts": "tree_nut",
}


def normalize_allergen(raw: str) -> str:
    """Normalize one allergen string. Unknown values are preserved (custom)."""
    s = re.sub(r"\s+", " ", str(raw).strip().lower())
    s = s.strip(" ,;")
    if not s:
        return ""
    if s in _ALIASES:
        return _ALIASES[s]
    # Try hyphen/underscore-insensitive lookup for known aliases only.
    key = re.sub(r"[-_]+", " ", s)
    key = re.sub(r"\s+", " ", key).strip()
    return _ALIASES.get(key, s)


def normalize_allergens(values: list[str] | tuple[str, ...] | None) -> list[str]:
    out: list[str] = []
    for v in values or []:
        n = normalize_allergen(v)
        if n and n not in out:
            out.append(n)
    return sorted(out)


def is_known_allergen(value: str) -> bool:
    return value in DATASET_ALLERGENS


def diet_ok(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "nonveg":
        return True
    return False


def evaluate_allergens(
    declared: list[str] | tuple[str, ...],
    info_status: str,
    profile_allergens: list[str] | tuple[str, ...],
) -> dict:
    """Three-state allergen evaluation. Empty dataset list = unknown, never 'free'."""
    profile = set(profile_allergens or [])
    declared_set = set(declared or [])
    conflict = sorted(declared_set & (profile & set(DATASET_ALLERGENS)))
    custom = sorted(a for a in profile if a not in DATASET_ALLERGENS)
    unverifiable = len(custom) > 0
    unknown = info_status == "unknown" and len(profile) > 0
    return {
        "allergen_conflict": conflict,
        "allergen_unknown": unknown,
        "allergen_unverifiable": unverifiable,
        "custom_allergens": custom,
    }


def allergen_block_code(evaluation: dict) -> str | None:
    """Precedence: conflict -> unverifiable -> unknown. None means allowed."""
    if evaluation["allergen_conflict"]:
        return "ALLERGEN_CONFLICT"
    if evaluation["allergen_unverifiable"]:
        return "ALLERGEN_UNVERIFIABLE"
    if evaluation["allergen_unknown"]:
        return "ALLERGEN_UNKNOWN"
    return None


def dish_safety(
    *,
    diet: str,
    profile_allergens: list[str],
    veg_type: str,
    jain_friendly: bool,
    declared_allergens: list[str],
    info_status: str,
) -> dict:
    d_ok = diet_ok(diet, veg_type, jain_friendly)
    evaluation = evaluate_allergens(declared_allergens, info_status, profile_allergens)
    safe = d_ok and allergen_block_code(evaluation) is None
    return {"diet_ok": d_ok, **evaluation, "safe_for_user": safe}


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def compute_eta(
    prep_minutes: int,
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: float,
    user_lng: float,
    speed_kmph: float,
    user_location: str,
) -> dict:
    distance = haversine_km(float(restaurant_lat), float(restaurant_lng), float(user_lat), float(user_lng))
    travel_raw = distance / speed_kmph * 60.0
    travel_minutes = int(math.ceil(travel_raw))
    total_minutes = int(math.ceil(prep_minutes + travel_raw))
    return {
        "prep_minutes": int(prep_minutes),
        "travel_minutes": travel_minutes,
        "total_minutes": total_minutes,
        "distance_km": round(distance, 4),
        "speed_kmph": float(speed_kmph),
        "user_location": user_location,
    }


def build_public_description(cuisine: str, city: str) -> str:
    """Trusted blurb built only from structured fields (never raw description text)."""
    return f"{cuisine} restaurant in {city}"
