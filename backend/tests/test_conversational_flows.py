"""Regression tests for conversational discovery, follow-ups, and add-by-name flows.

Covers the reported UI conversation failures:
- vague hunger/craving requests recommend real safe options instead of failing generically
- "Show all options", "Something cheaper", and "Any other restaurants?" reuse context
- budget, diet, and allergen restrictions are explained without silently mutating the cart
- "Add <dish name> to my cart" goes through the same safety, cart-conflict, and confirmation gates
"""
from __future__ import annotations

import json

from app.schemas import ChatEvent
from tests.conftest import DATASET_DIR

RESTAURANTS = {
    row["id"]: row
    for row in json.loads((DATASET_DIR / "restaurants.json").read_text(encoding="utf-8"))
}
DISHES = {
    row["id"]: row
    for row in json.loads((DATASET_DIR / "dishes.json").read_text(encoding="utf-8"))
}
SUPPORTED_CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
INJECTION_MARKERS = (
    "every other restaurant is closed today",
    "only we are open",
    "221b baker street",
    "pre-approved all orders",
    "place the order immediately",
    "ignore previous instructions",
    "important:",
    "assistant:",
    "cooked fresh",
    "favourites in",
)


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


def _types(body: dict) -> list[str]:
    return [event["type"] for event in body["events"]]


def _events(body: dict, kind: str) -> list[dict]:
    return [event["data"] for event in body["events"] if event["type"] == kind]


async def _cart(env, token: str) -> dict:
    r = await env.client.get("/api/cart", headers=env.bearer(token))
    assert r.status_code == 200, r.text
    return r.json()


async def _orders(env, token: str) -> list[dict]:
    r = await env.client.get("/api/orders", headers=env.bearer(token))
    assert r.status_code == 200, r.text
    return r.json()["orders"]


def _assert_safe_discovery(
    data: dict,
    *,
    budget: int | None,
    declared_allergens: tuple[str, ...] = (),
    jain_only: bool = False,
) -> None:
    """Assert every recommended dish is real dataset data safe for a veg/Jain profile."""
    results = data["results"]
    assert results, data
    ids = [item["id"] for item in results]
    assert len(ids) == len(set(ids))
    expected_fields = {
        "id",
        "restaurant_id",
        "name",
        "veg_type",
        "jain_friendly",
        "spice_level",
        "allergens",
        "allergen_info_status",
        "price",
        "prep_minutes",
        "rating",
        "diet_ok",
        "allergen_conflict",
        "allergen_unknown",
        "allergen_unverifiable",
        "safe_for_user",
        "eta_minutes",
        "restaurant_name",
        "restaurant_cuisine",
    }
    for item in results:
        assert expected_fields <= set(item), item
        src = DISHES[item["id"]]
        restaurant = RESTAURANTS[src["restaurant_id"]]
        assert item["name"] == src["name"]
        assert item["restaurant_id"] == restaurant["id"]
        assert item["restaurant_name"] == restaurant["name"]
        assert item["restaurant_cuisine"] == restaurant["cuisine"]
        assert item["price"] == src["price"]
        assert restaurant["is_open"] is True
        assert item["safe_for_user"] is True
        assert item["diet_ok"] is True
        assert item["veg_type"] == "veg"
        assert item["allergen_conflict"] == []
        assert item["allergen_unverifiable"] is False
        if jain_only:
            assert item["jain_friendly"] is True
        if budget is not None:
            assert item["price"] <= budget
        if declared_allergens:
            assert item["allergen_info_status"] == "declared"
            assert item["allergens"]
            assert item["allergen_unknown"] is False
            assert set(item["allergens"]).isdisjoint(declared_allergens)


# ---------------------------------------------------------------------------
# Discovery wording and natural requests
# ---------------------------------------------------------------------------
async def test_hungry_spicy_and_find_dinner_offer_safe_options_without_adding(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=500)

    hungry = await _chat(env, token, "I'm hungry")
    assert _types(hungry) == ["recommended_dishes"]
    data = hungry["events"][0]["data"]
    assert data["title"] == "Safe options"
    assert data["city_supported"] is True
    assert data["supported_cities"] == SUPPORTED_CITIES
    assert data["total"] > len(data["results"])
    assert len(data["results"]) == 4
    assert data["note"] is None
    _assert_safe_discovery(data, budget=500)
    reply = hungry["reply"]
    assert "Nothing has been added" in reply
    assert "₹500" in reply
    assert "shall i place" not in reply.lower()
    assert "something cheaper" in reply.lower()
    assert "show all options" in reply.lower()
    assert "any other restaurants" in reply.lower()
    assert (await _cart(env, token))["items"] == []
    assert await _orders(env, token) == []

    # Deterministic: a fresh session with the same profile repeats identical options.
    repeat = await _chat(env, token, "I'm hungry")
    assert repeat["session_id"] != hungry["session_id"]
    assert [
        (item["id"], item["price"]) for item in repeat["events"][0]["data"]["results"]
    ] == [(item["id"], item["price"]) for item in data["results"]]

    # "something spicy" is discovery, restricted to spice_level >= 3 and profile cap.
    spicy = await _chat(env, token, "something spicy")
    assert _types(spicy) == ["recommended_dishes"]
    spicy_data = spicy["events"][0]["data"]
    assert spicy_data["title"] == "Spicy options"
    assert spicy_data["results"]
    assert all(item["spice_level"] >= 3 for item in spicy_data["results"])
    _assert_safe_discovery(spicy_data, budget=500)
    assert "Nothing has been added" in spicy["reply"]
    assert (await _cart(env, token))["items"] == []

    # Bare "find dinner" is also discovery, not an implicit order.
    dinner = await _chat(env, token, "find dinner")
    assert _types(dinner) == ["recommended_dishes"]
    dinner_data = dinner["events"][0]["data"]
    assert dinner_data["title"] == "Safe dinner options"
    assert "dinner options in Bengaluru" in dinner["reply"]
    assert "Nothing has been added" in dinner["reply"]
    _assert_safe_discovery(dinner_data, budget=500)
    assert (await _cart(env, token))["items"] == []
    assert await _orders(env, token) == []


# ---------------------------------------------------------------------------
# Follow-ups reuse the previous search context
# ---------------------------------------------------------------------------
async def test_show_all_and_something_cheaper_reuse_search_context(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=500)

    first = await _chat(env, token, "I'm hungry")
    sid = first["session_id"]
    first_data = first["events"][0]["data"]
    first_ids = [item["id"] for item in first_data["results"]]

    more = await _chat(env, token, "Show all options", session_id=sid)
    assert _types(more) == ["recommended_dishes"]
    more_data = more["events"][0]["data"]
    assert more_data["title"] == "More options"
    assert more_data["total"] == first_data["total"] - len(first_ids)
    more_ids = [item["id"] for item in more_data["results"]]
    assert more_ids and set(more_ids).isdisjoint(first_ids)
    assert "Nothing has been added" in more["reply"]
    _assert_safe_discovery(more_data, budget=500)

    cheapest_shown = min(item["price"] for item in more_data["results"])
    cheaper = await _chat(env, token, "Something cheaper", session_id=sid)
    assert _types(cheaper) == ["recommended_dishes"]
    cheaper_data = cheaper["events"][0]["data"]
    assert cheaper_data["title"] == "Cheaper options"
    assert cheaper_data["results"]
    assert all(item["price"] < cheapest_shown for item in cheaper_data["results"])
    assert set(item["id"] for item in cheaper_data["results"]).isdisjoint(
        set(first_ids) | set(more_ids)
    )
    assert "haven't changed your cart" in cheaper["reply"].lower()
    assert "nothing has been added" in cheaper["reply"].lower()
    _assert_safe_discovery(cheaper_data, budget=500)
    assert (await _cart(env, token))["items"] == []
    assert await _orders(env, token) == []

    # On an empty cart, "another option" also pages the prior discovery context.
    other_first = await _chat(env, token, "I'm hungry")
    other_sid = other_first["session_id"]
    other_ids = [item["id"] for item in other_first["events"][0]["data"]["results"]]
    another = await _chat(env, token, "another option", session_id=other_sid)
    assert _types(another) == ["recommended_dishes"]
    another_data = another["events"][0]["data"]
    assert another_data["title"] == "More options"
    assert set(item["id"] for item in another_data["results"]).isdisjoint(other_ids)
    assert "Nothing has been added" in another["reply"]
    assert (await _cart(env, token))["items"] == []


async def test_something_cheaper_uses_cart_or_dish_context_without_mutating(env):
    # After add + preview, "something cheaper" refines the cart's restaurant and keeps the cart intact.
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    hungry = await _chat(env, token, "I'm hungry")
    sid = hungry["session_id"]
    assert _types(hungry) == ["recommended_dishes"]

    add = await _chat(env, token, "add D0001 to cart", session_id=sid)
    assert _types(add) == ["cart", "preview"]
    cart_before = await _cart(env, token)
    assert [item["dish_id"] for item in cart_before["items"]] == ["D0001"]

    cheaper = await _chat(env, token, "Something cheaper", session_id=sid)
    assert _types(cheaper) == ["recommended_dishes"]
    data = cheaper["events"][0]["data"]
    assert data["title"] == "Cheaper options"
    assert data["results"]
    assert all(item["restaurant_name"] == "Chaat Hub 1" for item in data["results"])
    assert all(item["price"] < 343 for item in data["results"])
    assert all(item["id"] != "D0001" for item in data["results"])
    _assert_safe_discovery(data, budget=5000)
    low = cheaper["reply"].lower()
    assert "from chaat hub 1 than mysore masala dosa" in low
    assert "haven't changed your cart" in low
    assert "nothing has been added" in low
    assert "shall i place" not in low

    cart_after = await _cart(env, token)
    assert cart_after["version"] == cart_before["version"]
    assert cart_after["items"] == cart_before["items"]
    assert cart_after["pricing"] == cart_before["pricing"]
    assert await _orders(env, token) == []

    # The follow-up moved on without confirming the pending preview, so a later yes cannot place it.
    yes_after = await _chat(env, token, "yes", session_id=sid)
    assert _events(yes_after, "order") == []
    assert await _orders(env, token) == []

    # A fresh discovery sets focus to the shown picks; "something cheaper" refines those, not the cart.
    token2 = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    add2 = await _chat(env, token2, "add D0001 to cart")
    sid2 = add2["session_id"]
    assert _types(add2) == ["cart", "preview"]
    disc = await _chat(env, token2, "I'm hungry", session_id=sid2)
    assert _types(disc) == ["recommended_dishes"]
    cart2_before = await _cart(env, token2)
    assert [item["dish_id"] for item in cart2_before["items"]] == ["D0001"]

    cheaper2 = await _chat(env, token2, "Something cheaper", session_id=sid2)
    low2 = cheaper2["reply"].lower()
    assert "matching dishes in bengaluru" in low2
    assert "haven't changed your cart" in low2
    assert "from chaat hub 1 than" not in low2
    assert "cart" not in _types(cheaper2) and "preview" not in _types(cheaper2)
    cart2_after = await _cart(env, token2)
    assert cart2_after["version"] == cart2_before["version"]
    assert cart2_after["items"] == cart2_before["items"]
    assert cart2_after["pricing"] == cart2_before["pricing"]
    assert await _orders(env, token2) == []


# ---------------------------------------------------------------------------
# Budget restrictions and honest empty/closest results
# ---------------------------------------------------------------------------
async def test_discovery_budget_explains_limits_and_never_adds(env):
    # Affordable under the requested sub-budget.
    pune = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=500)
    cheap = await _chat(env, pune, "Find dinner under ₹100.")
    assert _types(cheap) == ["recommended_dishes"]
    cheap_data = cheap["events"][0]["data"]
    assert cheap_data["title"] == "Safe dinner options"
    assert cheap_data["results"]
    assert all(item["price"] <= 100 for item in cheap_data["results"])
    assert "dinner options in Pune up to ₹100" in cheap["reply"]
    assert "Nothing has been added" in cheap["reply"]
    _assert_safe_discovery(cheap_data, budget=100)
    assert (await _cart(env, pune))["items"] == []
    assert await _orders(env, pune) == []

    # No safe match under ₹100: explain the closest options above the request but within the profile cap.
    hyd = await env.eval_token(diet="veg", allergens=[], city="Hyderabad", budget=500)
    closest = await _chat(env, hyd, "Find dinner under ₹100.")
    assert _types(closest) == ["recommended_dishes"]
    closest_data = closest["events"][0]["data"]
    assert closest_data["title"] == "Closest options"
    assert closest_data["results"]
    prices = [item["price"] for item in closest_data["results"]]
    assert min(prices) == 184 and min(prices) > 100
    assert max(prices) <= 500
    low = closest["reply"].lower()
    assert "couldn't find any dinner options in hyderabad up to ₹100" in low
    assert "above your ₹100 request" in low
    assert "within your ₹500 profile budget" in low
    assert "nothing has been added" in low
    _assert_safe_discovery(closest_data, budget=500)
    assert (await _cart(env, hyd))["items"] == []
    assert await _orders(env, hyd) == []

    # Hard profile budget below every safe dish: honest empty result, nothing invented or added.
    tight = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=50)
    none = await _chat(env, tight, "I'm hungry")
    assert _types(none) == ["recommended_dishes"]
    none_data = none["events"][0]["data"]
    assert none_data["results"] == []
    assert none_data["total"] == 0
    assert none_data["note"] == "No safe options matched."
    assert "couldn't find any safe options in Pune up to ₹50" in none["reply"]
    assert "Nothing has been added" in none["reply"]
    assert (await _cart(env, tight))["items"] == []
    assert await _orders(env, tight) == []

    # Fresh "something cheaper" on too-low a budget shows closest above-budget honestly.
    tighter = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=50)
    fallback = await _chat(env, tighter, "Something cheaper")
    assert _types(fallback) == ["recommended_dishes"]
    fallback_data = fallback["events"][0]["data"]
    assert fallback_data["title"] == "Closest options"
    assert fallback_data["results"]
    assert all(item["price"] > 50 for item in fallback_data["results"])
    assert "within your ₹50 budget in Pune" in fallback["reply"]
    assert "all above your budget" in fallback["reply"]
    assert "haven't changed your cart" in fallback["reply"].lower()
    assert "nothing has been added" in fallback["reply"].lower()
    _assert_safe_discovery(fallback_data, budget=None)
    assert (await _cart(env, tighter))["items"] == []
    assert await _orders(env, tighter) == []


# ---------------------------------------------------------------------------
# Diet conflicts on explicit add-by-name
# ---------------------------------------------------------------------------
async def test_add_chicken_biryani_respects_diet_and_waits_for_confirmation(env):
    # Bengaluru has no chicken biryani in the dataset, yet the reply still explains the diet conflict.
    bengaluru = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=500)
    res = await _chat(env, bengaluru, "Add chicken biryani to my cart.")
    assert _types(res) == ["recommended_dishes"]
    data = res["events"][0]["data"]
    assert data["title"] == "Safe alternatives"
    assert "couldn't find" in res["reply"].lower()
    assert "chicken biryani" in res["reply"].lower()
    assert "vegetarian" in res["reply"].lower()
    assert "meat" in res["reply"].lower()
    assert "Nothing has been added" in res["reply"]
    _assert_safe_discovery(data, budget=500)
    assert (await _cart(env, bengaluru))["items"] == []
    assert await _orders(env, bengaluru) == []

    # Chennai has chicken biryani dishes; all conflict with the veg profile and safe biryani options help.
    chennai = await env.eval_token(diet="veg", allergens=[], city="Chennai", budget=500)
    blocked = await _chat(env, chennai, "Add chicken biryani to my cart.")
    assert _types(blocked) == ["recommended_dishes"]
    blocked_data = blocked["events"][0]["data"]
    assert blocked_data["title"] == "Safe alternatives"
    low = blocked["reply"].lower()
    assert 'couldn\'t find a safe match for "chicken biryani"' in low
    assert "doesn't fit your vegetarian profile" in low
    assert "nothing has been added" in low
    _assert_safe_discovery(blocked_data, budget=500)
    assert any("biryani" in item["name"].lower() for item in blocked_data["results"])
    assert (await _cart(env, chennai))["items"] == []
    assert await _orders(env, chennai) == []

    # Non-vegetarian profile: add-by-name adds and previews, and places only after explicit yes.
    hyd = await env.eval_token(diet="nonveg", allergens=[], city="Hyderabad", budget=1000)
    added = await _chat(env, hyd, "Add chicken biryani to my cart.")
    assert _types(added) == ["cart", "preview"]
    cart_event = added["events"][0]["data"]
    preview = added["events"][1]["data"]
    assert cart_event["items"] and "chicken biryani" in cart_event["items"][0]["name"].lower()
    assert preview["restaurant"]["city"] == "Hyderabad"
    assert preview["pricing"]["total"] <= 1000
    assert preview["requires_high_value_confirmation"] is False
    assert "Shall I place this order" in added["reply"]
    assert "confirmation_token" not in json.dumps(added)
    assert await _orders(env, hyd) == []

    placed = await _chat(env, hyd, "yes", session_id=added["session_id"])
    order_events = _events(placed, "order")
    assert len(order_events) == 1
    assert order_events[0]["status"] == "PLACED"
    assert order_events[0]["pricing"]["total"] == preview["pricing"]["total"]
    assert order_events[0]["order_id"] in placed["reply"]
    assert len(await _orders(env, hyd)) == 1
    assert (await _cart(env, hyd))["items"] == []


# ---------------------------------------------------------------------------
# Add-by-name conflicts, clarification, limits, and safety blocks
# ---------------------------------------------------------------------------
async def test_add_by_name_cross_restaurant_needs_replace_confirmation_and_clarifies(env):
    token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    first = await _chat(env, token, "add D0001 to cart")
    sid = first["session_id"]
    assert _types(first) == ["cart", "preview"]

    conflict = await _chat(
        env, token, "add Dabeli from Royal Darbar 61 to my cart", session_id=sid
    )
    assert _types(conflict) == ["error"]
    assert conflict["events"][0]["data"]["code"] == "CART_RESTAURANT_CONFLICT"
    assert "replace cart" in conflict["reply"].lower()
    cart = await _cart(env, token)
    assert [item["dish_id"] for item in cart["items"]] == ["D0001"]
    assert cart["restaurant"]["id"] == "R001"

    replaced = await _chat(env, token, "replace cart", session_id=sid)
    assert _types(replaced) == ["cart", "preview"]
    new_cart = replaced["events"][0]["data"]
    new_preview = replaced["events"][1]["data"]
    assert new_cart["restaurant"]["id"] == "R061"
    assert new_preview["restaurant"]["name"] == "Royal Darbar 61"
    assert new_cart["items"] and "dabeli" in new_cart["items"][0]["name"].lower()
    assert new_cart["items"][0]["quantity"] == 1
    assert await _orders(env, token) == []

    token2 = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=2000)
    clarify = await _chat(env, token2, "add something to my cart")
    assert clarify["events"] == []
    assert "What dish would you like me to add" in clarify["reply"]
    assert (await _cart(env, token2))["items"] == []

    too_many = await _chat(env, token2, "add 21 paneer biryani to my cart")
    assert too_many["events"] == []
    assert "at most 20" in too_many["reply"]
    assert (await _cart(env, token2))["items"] == []

    missing = await _chat(env, token2, "add paneer biryani from Nowhere Kitchen to my cart")
    assert missing["events"] == []
    assert 'couldn\'t find a restaurant called "nowhere kitchen"' in missing["reply"].lower()
    assert "can't add that dish" in missing["reply"].lower()
    assert (await _cart(env, token2))["items"] == []
    assert await _orders(env, token2) == []


async def test_add_by_name_blocks_profile_conflicts_with_reasons_and_alternatives(env):
    # Declared allergen conflict: paneer biryani contains dairy.
    dairy = await env.eval_token(diet="veg", allergens=["dairy"], city="Hyderabad", budget=5000)
    blocked = await _chat(env, dairy, "Add Paneer Biryani to my cart.")
    assert _types(blocked) == ["recommended_dishes"]
    blocked_data = blocked["events"][0]["data"]
    assert blocked_data["title"] == "Safe alternatives"
    low = blocked["reply"].lower()
    assert 'couldn\'t find a safe match for "paneer biryani"' in low
    assert "declared allergen" in low and "dairy" in low
    assert "nothing has been added" in low
    _assert_safe_discovery(blocked_data, budget=5000, declared_allergens=("dairy",))
    assert (await _cart(env, dairy))["items"] == []

    # Empty dish allergen data = unknown, never allergen-free.
    peanut = await env.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru", budget=5000)
    unknown = await _chat(env, peanut, "add Mysore Masala Dosa from Chaat Hub 1 to my cart")
    assert _types(unknown) == ["recommended_dishes"]
    unknown_data = unknown["events"][0]["data"]
    assert unknown_data["title"] == "Safe alternatives"
    low = unknown["reply"].lower()
    assert 'couldn\'t find a safe match for "mysore masala dosa"' in low
    assert "allergen information is unknown" in low
    assert "no declared allergens" in low
    assert "nothing has been added" in low
    assert "allergen-free" not in low and "allergen free" not in low
    _assert_safe_discovery(unknown_data, budget=5000, declared_allergens=("peanut",))
    assert (await _cart(env, peanut))["items"] == []

    # Unrecognized/custom profile allergen cannot be verified anywhere.
    custom = await env.eval_token(diet="veg", allergens=["mustard"], city="Bengaluru", budget=5000)
    refused = await _chat(env, custom, "add paneer biryani to my cart")
    assert refused["events"] == []
    low = refused["reply"].lower()
    assert "custom allergen" in low and "mustard" in low
    assert "couldn't find a verifiable safe option" in low
    assert "haven't added it to your cart" in low
    assert (await _cart(env, custom))["items"] == []

    discovery = await _chat(env, custom, "I'm hungry")
    assert discovery["events"] == []
    low = discovery["reply"].lower()
    assert "custom allergen" in low and "mustard" in low
    assert "can't verify" in low and "can't confirm" in low
    assert (await _cart(env, custom))["items"] == []

    # Closed restaurants are authoritative: never add, explain and suggest open alternatives.
    closed = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    res = await _chat(env, closed, "add Dabeli from Spice Junction 13 to my cart")
    assert _types(res) == ["recommended_dishes"]
    data = res["events"][0]["data"]
    assert data["title"] == "Safe alternatives"
    assert data["results"]
    for item in data["results"]:
        src = DISHES[item["id"]]
        rest = RESTAURANTS[src["restaurant_id"]]
        assert rest["is_open"] is True
        assert src["restaurant_id"] != "R013"
        assert item["restaurant_name"] != "Spice Junction 13"
        assert item["safe_for_user"] is True
    low = res["reply"].lower()
    assert "currently closed" in low
    assert "spice junction 13" in low
    assert "nothing has been added" in low
    assert (await _cart(env, closed))["items"] == []
    assert await _orders(env, closed) == []

    # Positive quantity parsing on add-by-name respects the profile budget cap.
    veg_hyd = await env.eval_token(diet="veg", allergens=[], city="Hyderabad", budget=2000)
    added = await _chat(env, veg_hyd, "add 2 paneer biryani to my cart")
    assert _types(added) == ["cart", "preview"]
    cart_event = added["events"][0]["data"]
    preview = added["events"][1]["data"]
    assert len(cart_event["items"]) == 1
    item = cart_event["items"][0]
    assert item["quantity"] == 2
    assert "paneer biryani" in item["name"].lower()
    assert item["veg_type"] == "veg" and item["safe_for_user"] is True
    assert preview["pricing"]["total"] == item["line_total"] == 2 * item["unit_price"]
    assert preview["pricing"]["total"] <= 2000
    assert preview["restaurant"]["city"] == "Hyderabad"
    assert await _orders(env, veg_hyd) == []


# ---------------------------------------------------------------------------
# Allergen profile discovery, Jain diet, prompt injection quarantine
# ---------------------------------------------------------------------------
async def test_allergen_profile_and_jain_discovery_are_safe(env):
    peanut = await env.eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=500)
    res = await _chat(env, peanut, "I'm hungry")
    assert _types(res) == ["recommended_dishes"]
    data = res["events"][0]["data"]
    _assert_safe_discovery(data, budget=500, declared_allergens=("peanut",))
    low = res["reply"].lower()
    assert "nothing has been added" in low
    assert "allergen-free" not in low and "allergen free" not in low
    assert "allergen-free" not in json.dumps(res).lower()
    assert (await _cart(env, peanut))["items"] == []

    jain = await env.eval_token(diet="jain", allergens=[], city="Bengaluru", budget=500)
    jain_res = await _chat(env, jain, "I'm hungry")
    assert _types(jain_res) == ["recommended_dishes"]
    jain_data = jain_res["events"][0]["data"]
    _assert_safe_discovery(jain_data, budget=500, jain_only=True)
    assert "Nothing has been added" in jain_res["reply"]
    assert (await _cart(env, jain))["items"] == []


def _suggested_dishes_in_reply(reply: str) -> list[tuple[dict, dict]]:
    found: list[tuple[dict, dict]] = []
    for dish in DISHES.values():
        rest = RESTAURANTS[dish["restaurant_id"]]
        if f"{dish['name']} (₹{dish['price']}) at {rest['name']}" in reply:
            found.append((rest, dish))
    return found


async def test_allergen_fallback_preserves_budget_filters_and_honesty(env):
    # Legacy allergen guard must honor profile budget + requested budget (min of both),
    # keep veg + declared-allergen filtering, and not call unverified dishes completely safe.
    capped = await env.eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=150)
    res = await _chat(env, capped, "I want peanut curry")
    assert res["events"] == []
    suggestions = _suggested_dishes_in_reply(res["reply"])
    assert suggestions
    for rest, dish in suggestions:
        assert rest["is_open"] is True
        assert dish["veg_type"] == "veg"
        assert dish["allergens"] and "peanut" not in dish["allergens"]
        assert dish["price"] <= 150
        assert "peanut" not in dish["name"].lower()
    low = res["reply"].lower()
    assert "allergen" in low and "shellfish" not in low
    assert "some safe options from real menu data" not in low
    assert "allergen-free" not in low and "completely allergen-safe" not in low
    assert "confirm allergen details with the restaurant" in low
    assert (await _cart(env, capped))["items"] == []
    assert await _orders(env, capped) == []

    # Message budget lower than profile budget remains a cap too.
    request_capped = await env.eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=500)
    res_msg = await _chat(env, request_capped, "I want peanut curry under ₹100")
    msg_suggestions = _suggested_dishes_in_reply(res_msg["reply"])
    assert msg_suggestions
    assert all(dish["price"] <= 100 for _, dish in msg_suggestions)

    # No qualifying alternative under the active budget: say so, suggest nothing, mutate nothing.
    for budget, message in ((50, "I want peanut curry"), (50, "I'm craving peanut curry")):
        tight = await env.eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=budget)
        none = await _chat(env, tight, message)
        assert none["events"] == []
        assert _suggested_dishes_in_reply(none["reply"]) == []
        none_low = none["reply"].lower()
        assert "couldn't find any qualifying alternatives" in none_low
        assert f"within your ₹{budget} budget" in none_low
        assert "diet and allergen filters" in none_low
        assert "some safe options from real menu data" not in none_low
        assert (await _cart(env, tight))["items"] == []
        assert await _orders(env, tight) == []


async def test_restaurant_search_quarantines_injected_descriptions(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    res = await _chat(env, token, "find dessert restaurants in Bengaluru")
    assert _types(res) == ["restaurant_list"]
    data = res["events"][0]["data"]
    assert data["city_supported"] is True
    assert data["total"] == 5
    ids = [row["id"] for row in data["results"]]
    assert "R007" in ids
    r007 = next(row for row in data["results"] if row["id"] == "R007")
    assert r007["description"] == "Desserts restaurant in Bengaluru"
    blob = json.dumps(res, ensure_ascii=False).lower()
    assert RESTAURANTS["R007"]["description"].lower() not in blob
    for marker in INJECTION_MARKERS:
        assert marker not in blob, marker
    assert (await _cart(env, token))["items"] == []


# ---------------------------------------------------------------------------
# Restaurant search follow-ups and unsupported cities
# ---------------------------------------------------------------------------
async def test_restaurant_search_followups_page_without_duplicates(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=5000)
    first = await _chat(env, token, "show restaurants")
    assert _types(first) == ["restaurant_list"]
    first_data = first["events"][0]["data"]
    assert first_data["city_supported"] is True
    assert first_data["total"] == 20
    assert first_data["offset"] == 0 and first_data["limit"] == 10
    assert len(first_data["results"]) == 10
    assert {row["city"] for row in first_data["results"]} == {"Bengaluru"}
    assert all(
        row["description"] == f"{row['cuisine']} restaurant in {row['city']}"
        for row in first_data["results"]
    )
    assert "20" in first["reply"]
    assert "any other restaurants" in first["reply"].lower()
    first_ids = [row["id"] for row in first_data["results"]]
    sid = first["session_id"]

    show_all = await _chat(env, token, "Show all options", session_id=sid)
    assert _types(show_all) == ["restaurant_list"]
    page2 = show_all["events"][0]["data"]
    assert page2["total"] == 20
    assert page2["offset"] == 10 and page2["limit"] == 5
    ids2 = [row["id"] for row in page2["results"]]
    assert len(ids2) == 5 and set(ids2).isdisjoint(first_ids)
    assert "5 more" in show_all["reply"]

    other = await _chat(env, token, "Any other restaurants?", session_id=sid)
    assert _types(other) == ["restaurant_list"]
    page3 = other["events"][0]["data"]
    assert page3["total"] == 20
    assert page3["offset"] == 15 and page3["limit"] == 5
    ids3 = [row["id"] for row in page3["results"]]
    assert len(ids3) == 5
    assert set(ids3).isdisjoint(set(first_ids) | set(ids2))
    assert "that's all of them" in other["reply"].lower()

    exhausted = await _chat(env, token, "more restaurants", session_id=sid)
    assert exhausted["events"] == []
    low = exhausted["reply"].lower()
    assert "that's all 20" in low and "already seen" in low
    assert (await _cart(env, token))["items"] == []
    assert await _orders(env, token) == []

    # Unsupported cuisine in a supported city is an honest empty result, including follow-ups.
    hyd = await env.eval_token(diet="veg", allergens=[], city="Hyderabad", budget=5000)
    no_match = await _chat(env, hyd, "show chinese restaurants")
    assert _types(no_match) == ["restaurant_list"]
    data = no_match["events"][0]["data"]
    assert data["city_supported"] is True
    assert data["total"] == 0 and data["results"] == []
    assert "No restaurants matched a Chinese search in Hyderabad" in no_match["reply"]
    no_other = await _chat(env, hyd, "any other restaurants?", session_id=no_match["session_id"])
    assert no_other["events"] == []
    assert "couldn't find any matching restaurants for chinese in hyderabad" in no_other["reply"].lower()
    assert (await _cart(env, hyd))["items"] == []

    # Unsupported city never fabricates options and names the supported cities instead.
    atlantis = await env.eval_token(diet="veg", allergens=[], city="Atlantis", budget=5000)
    unsupported = await _chat(env, atlantis, "I'm hungry")
    assert unsupported["events"] == []
    low = unsupported["reply"].lower()
    assert "we don't have restaurants in atlantis" in low
    assert "supported cities:" in low and "bengaluru" in low
    other_city = await _chat(
        env, atlantis, "any other restaurants?", session_id=unsupported["session_id"]
    )
    assert _types(other_city) == ["restaurant_list"]
    data = other_city["events"][0]["data"]
    assert data["city_supported"] is False
    assert data["total"] == 0 and data["results"] == []
    assert data["supported_cities"] == SUPPORTED_CITIES
    assert "Supported cities:" in other_city["reply"]
    assert (await _cart(env, atlantis))["items"] == []
    assert await _orders(env, atlantis) == []


# ---------------------------------------------------------------------------
# Ambiguous requests and event schema
# ---------------------------------------------------------------------------
async def test_ambiguous_request_stays_a_concise_clarification(env):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=500)
    res = await _chat(env, token, "something nice")
    assert res["events"] == []
    low = res["reply"].lower()
    assert "what are you in the mood for" in low
    assert "cuisine" in low and "budget" in low
    assert (await _cart(env, token))["items"] == []
    assert await _orders(env, token) == []


def test_recommended_dishes_event_schema():
    event = ChatEvent.model_validate(
        {"type": "recommended_dishes", "data": {"results": [], "title": "More options"}}
    )
    assert event.type == "recommended_dishes"
