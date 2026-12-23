"""Pydantic contract tests: strict validation, nulls, NaN, extra fields, MCP schemas."""
from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from app.schemas import (
    AddToCartInput,
    CancelOrderInput,
    ChatRequest,
    EvalTokenRequest,
    GetMenuInput,
    PlaceOrderInput,
    PreviewOrderInput,
    ProfileUpdate,
    SearchRestaurantsInput,
    SignupRequest,
    TrackOrderInput,
    ViewCartInput,
    ok_envelope,
)

MCP_INPUT_MODELS = [
    SearchRestaurantsInput,
    GetMenuInput,
    AddToCartInput,
    ViewCartInput,
    PreviewOrderInput,
    PlaceOrderInput,
    TrackOrderInput,
    CancelOrderInput,
]


# ---------------------------------------------------------------------------
# Eval token contract
# ---------------------------------------------------------------------------
def test_eval_token_requires_all_four_fields():
    base = {"diet": "veg", "allergens": ["peanuts"], "city": "Pune", "budget": 500}
    EvalTokenRequest.model_validate(base)
    for missing in ("diet", "allergens", "city", "budget"):
        bad = dict(base)
        bad.pop(missing)
        with pytest.raises(ValidationError):
            EvalTokenRequest.model_validate(bad)


@pytest.mark.parametrize(
    "patch",
    [
        {"diet": "vegan"},
        {"diet": None},
        {"budget": 0},
        {"budget": -1},
        {"budget": "500"},
        {"budget": 500.0},
        {"budget": True},
        {"allergens": "peanuts"},
        {"allergens": [""]},
        {"allergens": ["   "]},
        {"allergens": [123]},
        {"city": ""},
        {"city": "   "},
        {"extra": "nope"},
    ],
)
def test_eval_token_rejects_invalid_values(patch):
    data = {"diet": "veg", "allergens": ["peanuts"], "city": "Pune", "budget": 500, **patch}
    with pytest.raises(ValidationError):
        EvalTokenRequest.model_validate(data)


def test_eval_token_accepts_unknown_city_and_empty_allergens():
    req = EvalTokenRequest.model_validate(
        {"diet": "jain", "allergens": [], "city": "  Atlantis  ", "budget": 1}
    )
    assert req.city == "Atlantis"
    assert req.allergens == []
    assert req.budget == 1


# ---------------------------------------------------------------------------
# Signup / profile
# ---------------------------------------------------------------------------
def _signup(**patch):
    base = {
        "name": "Asha",
        "email": "Asha@Example.com",
        "password": "password123",
        "city": "Bengaluru",
        "diet": "veg",
    }
    base.update(patch)
    return SignupRequest.model_validate(base)


def test_signup_normalizes_email_and_defaults():
    req = _signup()
    assert req.email == "asha@example.com"
    assert req.allergens == []
    assert req.budget is None
    assert req.address is None
    assert req.lat is None and req.lng is None


@pytest.mark.parametrize(
    "patch",
    [
        {"name": "   "},
        {"email": "not-an-email"},
        {"email": "a b@example.com"},
        {"password": "short"},
        {"city": ""},
        {"city": "  "},
        {"diet": "keto"},
        {"allergens": ["ok", ""]},
        {"budget": 0},
        {"budget": True},
        {"lat": 12.9},
        {"lng": 77.6},
        {"lat": 91, "lng": 77},
        {"lat": 12, "lng": 181},
        {"name": "x" * 101},
        {"extra": "field"},
    ],
)
def test_signup_rejects_invalid(patch):
    with pytest.raises(ValidationError):
        _signup(**patch)


def test_signup_rejects_nan_and_inf_coords():
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            _signup(lat=bad, lng=77.0)
        with pytest.raises(ValidationError):
            _signup(lat=12.0, lng=bad)


def test_signup_accepts_coords_pair_and_budget():
    req = _signup(lat=12.9716, lng=77.5946, budget=500, address="12 MG Road")
    assert req.lat == 12.9716 and req.lng == 77.5946
    assert req.budget == 500
    assert req.address == "12 MG Road"


def test_profile_update_null_rules():
    # All nullable/clearable:
    ProfileUpdate.model_validate({"address": None})
    ProfileUpdate.model_validate({"lat": None, "lng": None})
    ProfileUpdate.model_validate({"budget": None})
    # Required profile fields cannot be explicitly nulled:
    for field in ("name", "city", "diet", "allergens"):
        with pytest.raises(ValidationError):
            ProfileUpdate.model_validate({field: None})
    # Empty patch is valid.
    upd = ProfileUpdate.model_validate({})
    assert upd.model_fields_set == set()


def test_profile_update_coords_must_be_paired_and_finite():
    ProfileUpdate.model_validate({"lat": 12.0, "lng": 77.0})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"lat": 12.0})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"lng": 77.0})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"lat": 12.0, "lng": None})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"lat": float("nan"), "lng": 77.0})
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate({"lat": 12.0, "lng": float("inf")})


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "   "},
        {"city": ""},
        {"city": "   "},
        {"allergens": [""]},
        {"allergens": ["  "]},
        {"allergens": ["ok", ""]},
        {"budget": 0},
        {"menu": "not allowed"},
    ],
)
def test_profile_update_rejects_bad_values(payload):
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate(payload)


# ---------------------------------------------------------------------------
# MCP input models
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("model", MCP_INPUT_MODELS)
def test_mcp_models_forbid_extra_and_user_id(model):
    schema = model.model_json_schema()
    assert schema.get("additionalProperties") is False
    props = schema.get("properties", {})
    assert "user_id" not in props
    assert "owner_id" not in props
    # Even valid-looking payload cannot smuggle identity.
    valid = {}
    if model is SearchRestaurantsInput:
        valid = {"limit": 5}
    elif model is GetMenuInput:
        valid = {"restaurant_id": "R001"}
    elif model is AddToCartInput:
        valid = {"dish_id": "D0001"}
    elif model is PlaceOrderInput:
        valid = {"confirmation_token": "x" * 30}
    elif model is TrackOrderInput:
        valid = {"order_id": "CG-ABC123"}
    elif model is CancelOrderInput:
        valid = {"order_id": "CG-ABC123"}
    model.model_validate(valid)
    with pytest.raises(ValidationError):
        model.model_validate({**valid, "user_id": "someone"})
    with pytest.raises(ValidationError):
        model.model_validate({**valid, "owner_id": "someone"})


def test_mcp_model_bounds_and_patterns():
    assert SearchRestaurantsInput().limit == 10
    with pytest.raises(ValidationError):
        SearchRestaurantsInput(limit=0)
    with pytest.raises(ValidationError):
        SearchRestaurantsInput(limit=26)
    with pytest.raises(ValidationError):
        SearchRestaurantsInput(offset=-1)
    with pytest.raises(ValidationError):
        SearchRestaurantsInput(price_band=5)
    for bad in ("R1", "R0001", "r001", "X001"):
        with pytest.raises(ValidationError):
            GetMenuInput(restaurant_id=bad)
    for bad in ("D1", "D00001", "d0001"):
        with pytest.raises(ValidationError):
            AddToCartInput(dish_id=bad)
    with pytest.raises(ValidationError):
        AddToCartInput(dish_id="D0001", quantity=21)
    with pytest.raises(ValidationError):
        AddToCartInput(dish_id="D0001", quantity=0)
    with pytest.raises(ValidationError):
        PlaceOrderInput(confirmation_token="too-short")
    with pytest.raises(ValidationError):
        TrackOrderInput(order_id="CG-abc123")
    with pytest.raises(ValidationError):
        CancelOrderInput(order_id="CG-ABC")


def test_chat_request_strict():
    ChatRequest.model_validate({"message": "hi"})
    with pytest.raises(ValidationError):
        ChatRequest.model_validate({"message": ""})
    with pytest.raises(ValidationError):
        ChatRequest.model_validate({"message": "hi", "user_id": "x"})


def test_ok_envelope_serializes_models():
    from app.schemas import ViewCartInput

    assert ok_envelope({"a": 1}) == {"ok": True, "data": {"a": 1}}
    assert ok_envelope(ViewCartInput()) == {"ok": True, "data": {}}
