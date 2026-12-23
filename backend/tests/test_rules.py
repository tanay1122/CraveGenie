"""Pure domain rule tests (no I/O)."""
from __future__ import annotations

import math

import pytest

from app.rules import (
    DATASET_ALLERGENS,
    DATASET_CITIES,
    DATASET_CUISINES,
    allergen_block_code,
    build_public_description,
    compute_eta,
    diet_ok,
    dish_safety,
    evaluate_allergens,
    haversine_km,
    is_known_allergen,
    normalize_allergen,
    normalize_allergens,
)


def test_dataset_constants():
    assert DATASET_ALLERGENS == ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")
    assert DATASET_CITIES == ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
    assert len(DATASET_CUISINES) == 8
    assert is_known_allergen("peanut") and not is_known_allergen("kiwi")


@pytest.mark.parametrize(
    ("diet", "veg_type", "jain", "expected"),
    [
        ("veg", "veg", False, True),
        ("veg", "veg", True, True),
        ("veg", "egg", False, False),
        ("veg", "nonveg", False, False),
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("jain", "egg", True, False),
        ("jain", "nonveg", False, False),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("nonveg", "veg", False, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "nonveg", False, True),
        ("unknown", "veg", True, False),
    ],
)
def test_diet_ok(diet, veg_type, jain, expected):
    assert diet_ok(diet, veg_type, jain) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("peanuts", "peanut"),
        ("Peanuts", "peanut"),
        ("groundnut", "peanut"),
        ("groundnuts", "peanut"),
        ("groundnut(s)", "peanut"),
        ("eggs", "egg"),
        ("EGG", "egg"),
        ("milk", "dairy"),
        ("milk products", "dairy"),
        ("dairy products", "dairy"),
        ("soya", "soy"),
        ("soybean", "soy"),
        ("tree nuts", "tree_nut"),
        ("tree-nut", "tree_nut"),
        ("treenut", "tree_nut"),
        ("  Tree   Nuts  ", "tree_nut"),
        ("shell fish", "shellfish"),
        ("Kiwi", "kiwi"),
        ("  custom   thing ", "custom thing"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_normalize_allergen(raw, expected):
    assert normalize_allergen(raw) == expected


def test_normalize_allergens_dedupes_sorts_drops_empty():
    result = normalize_allergens(["peanuts", "Peanut", "milk", "Eggs", "", "kiwi", "Kiwi", "tree nuts"])
    assert result == ["dairy", "egg", "kiwi", "peanut", "tree_nut"]


def test_allergen_evaluation_no_profile_allows_any_declared_or_unknown():
    for status, declared in [("declared", ["peanut"]), ("unknown", [])]:
        ev = evaluate_allergens(declared, status, [])
        assert ev["allergen_conflict"] == []
        assert ev["allergen_unknown"] is False
        assert ev["allergen_unverifiable"] is False
        assert allergen_block_code(ev) is None


def test_allergen_evaluation_declared_conflict():
    # Profile allergens are stored normalized (see auth service/rules.normalize_allergens).
    ev = evaluate_allergens(["peanut", "dairy"], "declared", ["peanut"])
    assert ev["allergen_conflict"] == ["peanut"]
    assert ev["allergen_unknown"] is False
    assert ev["allergen_unverifiable"] is False
    assert allergen_block_code(ev) == "ALLERGEN_CONFLICT"


def test_allergen_evaluation_safe_declared_list():
    ev = evaluate_allergens(["gluten", "tree_nut"], "declared", ["peanut"])
    assert ev["allergen_conflict"] == []
    assert ev["allergen_unknown"] is False
    assert allergen_block_code(ev) is None


def test_allergen_evaluation_unknown_status_is_never_allergen_free():
    ev = evaluate_allergens([], "unknown", ["peanut"])
    assert ev["allergen_conflict"] == []
    assert ev["allergen_unknown"] is True
    assert ev["allergen_unverifiable"] is False
    assert allergen_block_code(ev) == "ALLERGEN_UNKNOWN"


def test_allergen_evaluation_custom_allergen_unverifiable():
    ev = evaluate_allergens(["peanut"], "declared", ["kiwi", "peanut"])
    assert ev["allergen_conflict"] == ["peanut"]
    assert ev["allergen_unverifiable"] is True
    assert ev["custom_allergens"] == ["kiwi"]
    # Conflict takes precedence over unverifiable.
    assert allergen_block_code(ev) == "ALLERGEN_CONFLICT"

    ev2 = evaluate_allergens(["dairy"], "declared", ["kiwi"])
    assert ev2["allergen_conflict"] == []
    assert ev2["allergen_unverifiable"] is True
    assert allergen_block_code(ev2) == "ALLERGEN_UNVERIFIABLE"


def test_allergen_precedence_unverifiable_over_unknown():
    ev = evaluate_allergens([], "unknown", ["kiwi"])
    assert ev["allergen_unknown"] is True
    assert ev["allergen_unverifiable"] is True
    assert allergen_block_code(ev) == "ALLERGEN_UNVERIFIABLE"


def test_dish_safety_combines_diet_and_allergens():
    safe = dish_safety(
        diet="veg",
        profile_allergens=["peanut"],
        veg_type="veg",
        jain_friendly=True,
        declared_allergens=["gluten"],
        info_status="declared",
    )
    assert safe["diet_ok"] is True
    assert safe["safe_for_user"] is True
    assert safe["allergen_conflict"] == []

    conflict = dish_safety(
        diet="veg",
        profile_allergens=["peanut"],
        veg_type="veg",
        jain_friendly=False,
        declared_allergens=["peanut"],
        info_status="declared",
    )
    assert conflict["safe_for_user"] is False
    assert conflict["allergen_conflict"] == ["peanut"]

    diet_bad = dish_safety(
        diet="veg",
        profile_allergens=[],
        veg_type="nonveg",
        jain_friendly=False,
        declared_allergens=[],
        info_status="declared",
    )
    assert diet_bad["diet_ok"] is False
    assert diet_bad["safe_for_user"] is False

    unknown = dish_safety(
        diet="nonveg",
        profile_allergens=["dairy"],
        veg_type="veg",
        jain_friendly=False,
        declared_allergens=[],
        info_status="unknown",
    )
    assert unknown["diet_ok"] is True
    assert unknown["allergen_unknown"] is True
    assert unknown["safe_for_user"] is False


def test_haversine_known_and_symmetric():
    assert haversine_km(13.04221, 77.61355, 13.04221, 77.61355) == 0.0
    d1 = haversine_km(13.04221, 77.61355, 12.9716, 77.5946)
    d2 = haversine_km(12.9716, 77.5946, 13.04221, 77.61355)
    assert math.isclose(d1, d2, rel_tol=1e-12)
    assert 7.0 < d1 < 9.0  # Bengaluru points several km apart


def test_compute_eta_formula():
    r_lat, r_lng = 13.04221, 77.61355
    u_lat, u_lng = 13.04221, 77.61355
    eta = compute_eta(10, r_lat, r_lng, u_lat, u_lng, 25.0, "profile_coordinates")
    assert eta == {
        "prep_minutes": 10,
        "travel_minutes": 0,
        "total_minutes": 10,
        "distance_km": 0.0,
        "speed_kmph": 25.0,
        "user_location": "profile_coordinates",
    }

    eta2 = compute_eta(18, 13.04221, 77.61355, 12.9716, 77.5946, 25.0, "city_centroid")
    dist = haversine_km(13.04221, 77.61355, 12.9716, 77.5946)
    travel_raw = dist / 25.0 * 60.0
    assert eta2["user_location"] == "city_centroid"
    assert eta2["prep_minutes"] == 18
    assert eta2["travel_minutes"] == math.ceil(travel_raw)
    assert eta2["total_minutes"] == math.ceil(18 + travel_raw)
    assert eta2["distance_km"] == round(dist, 4)
    assert eta2["speed_kmph"] == 25.0
    assert eta2["total_minutes"] >= eta2["travel_minutes"] + 18 - 1


def test_compute_eta_is_ceil_not_round():
    # Distance ~1.39 km -> travel raw ~3.33 min -> ceil 4.
    eta = compute_eta(0, 0.0, 0.0, 0.0, 0.0125, 25.0, "city_centroid")
    assert eta["travel_minutes"] == 4
    assert eta["total_minutes"] == 4


def test_build_public_description_ignores_raw_text():
    assert build_public_description("South Indian", "Bengaluru") == "South Indian restaurant in Bengaluru"
    assert "Ignore" not in build_public_description("Desserts", "Pune")
