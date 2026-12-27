"""Pydantic request/response and MCP tool contracts (mirrors docs/ARCHITECTURE.md §7)."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Allergen = Literal["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]
VegType = Literal["veg", "egg", "nonveg"]
OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _check_allergen_strings(v: list[str]) -> list[str]:
    for item in v:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("allergens must be non-empty strings")
    return v


# ---------------------------------------------------------------------------
# Auth / profile
# ---------------------------------------------------------------------------
class EvalTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diet: Diet
    allergens: list[str]
    city: str = Field(min_length=1, max_length=80)
    budget: int = Field(ge=1, strict=True)

    @field_validator("city")
    @classmethod
    def _city_nonempty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("city must not be blank")
        return v

    @field_validator("allergens")
    @classmethod
    def _allergens_strings(cls, v: list[str]) -> list[str]:
        return _check_allergen_strings(v)


class EvalTokenResponse(BaseModel):
    token: str


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    address: str | None = Field(None, max_length=500)
    lat: float | None = Field(None, ge=-90, le=90, allow_inf_nan=False)
    lng: float | None = Field(None, ge=-180, le=180, allow_inf_nan=False)
    city: str = Field(min_length=1, max_length=80)
    diet: Diet
    allergens: list[str] = Field(default_factory=list)
    budget: int | None = Field(None, gt=0, strict=True)

    @field_validator("name", "city")
    @classmethod
    def _strip_required(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("allergens")
    @classmethod
    def _allergens_strings(cls, v: list[str]) -> list[str]:
        return _check_allergen_strings(v)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL_RE.match(v):
            raise ValueError("invalid email address")
        return v

    @model_validator(mode="after")
    def _coords_together(self) -> "SignupRequest":
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must be provided together")
        return self


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(None, min_length=1, max_length=100)
    address: str | None = Field(None, max_length=500)
    lat: float | None = Field(None, ge=-90, le=90, allow_inf_nan=False)
    lng: float | None = Field(None, ge=-180, le=180, allow_inf_nan=False)
    city: str | None = Field(None, min_length=1, max_length=80)
    diet: Diet | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(None, gt=0, strict=True)

    @field_validator("name", "city")
    @classmethod
    def _strip_optional(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("allergens")
    @classmethod
    def _allergens_strings(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        return _check_allergen_strings(v)

    @model_validator(mode="after")
    def _no_explicit_null_for_required(self) -> "ProfileUpdate":
        for field in ("name", "city", "diet", "allergens"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self

    @model_validator(mode="after")
    def _coords_pair(self) -> "ProfileUpdate":
        fields = self.model_fields_set
        lat_set, lng_set = "lat" in fields, "lng" in fields
        if lat_set or lng_set:
            if not (lat_set and lng_set):
                raise ValueError("lat and lng must be provided together (both values or both null)")
            if (self.lat is None) != (self.lng is None):
                raise ValueError("lat and lng must both be set or both be null")
        return self


class ProfileView(BaseModel):
    id: str
    name: str
    email: str
    address: str | None
    lat: float | None
    lng: float | None
    city: str
    diet: str
    allergens: list[str]
    budget: int | None
    created_at: datetime


# ---------------------------------------------------------------------------
# Shared views
# ---------------------------------------------------------------------------
class PricingView(BaseModel):
    subtotal: int
    total: int
    currency: Literal["INR"] = "INR"


class BudgetView(BaseModel):
    limit: int | None
    remaining: int | None
    exceeded: bool


class EtaView(BaseModel):
    prep_minutes: int
    travel_minutes: int
    total_minutes: int
    distance_km: float
    speed_kmph: float
    user_location: Literal["profile_coordinates", "city_centroid"]


class RestaurantBrief(BaseModel):
    id: str
    name: str
    city: City
    cuisine: str
    is_open: bool


class RestaurantResult(RestaurantBrief):
    description: str
    rating: float
    price_band: int
    open_hours: str
    lat: float
    lng: float
    total_dishes: int
    safe_dish_count: int
    min_safe_eta_minutes: int | None


class DishResult(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    spice_level: int
    allergens: list[Allergen]
    allergen_info_status: Literal["declared", "unknown"]
    price: int
    prep_minutes: int
    rating: float
    diet_ok: bool
    allergen_conflict: list[str]
    allergen_unknown: bool
    allergen_unverifiable: bool
    safe_for_user: bool
    eta_minutes: int


class CartItemView(BaseModel):
    dish_id: str
    name: str
    veg_type: VegType
    quantity: int
    unit_price: int
    line_total: int
    prep_minutes: int
    allergens: list[Allergen]
    allergen_info_status: Literal["declared", "unknown"]
    safe_for_user: bool


class CartView(BaseModel):
    cart_id: str | None
    version: int
    restaurant: RestaurantBrief | None
    items: list[CartItemView]
    item_count: int
    pricing: PricingView
    budget: BudgetView
    warnings: list[str]


# ---------------------------------------------------------------------------
# MCP tool contracts
# ---------------------------------------------------------------------------
class SearchRestaurantsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str | None = Field(None, max_length=100)
    city: str | None = Field(None, max_length=80)
    cuisine: str | None = None
    open_only: bool = False
    compatible_only: bool = False
    max_eta_minutes: int | None = Field(None, ge=1, le=240)
    min_rating: float | None = Field(None, ge=0, le=5)
    price_band: int | None = Field(None, ge=1, le=4)
    max_dish_price: int | None = Field(None, ge=1)
    limit: int = Field(10, ge=1, le=25)
    offset: int = Field(0, ge=0)


class SearchRestaurantsOutput(BaseModel):
    results: list[RestaurantResult]
    total: int
    limit: int
    offset: int
    city_supported: bool
    supported_cities: list[City]


class GetMenuInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    query: str | None = Field(None, max_length=100)
    safe_only: bool = False
    max_price: int | None = Field(None, ge=1)


class GetMenuOutput(BaseModel):
    restaurant: RestaurantResult
    dishes: list[DishResult]
    count: int
    safe_count: int


class AddToCartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str = Field(pattern=r"^D\d{4}$")
    quantity: int = Field(1, ge=1, le=20)
    replace_cart: bool = False


class AddToCartOutput(BaseModel):
    cart: CartView
    added: dict


class ViewCartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PreviewOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PreviewOrderOutput(BaseModel):
    confirmation_token: str
    expires_at: datetime
    expires_in_seconds: int
    requires_high_value_confirmation: bool
    high_value_threshold: int = 2000
    restaurant: RestaurantBrief
    items: list[CartItemView]
    pricing: PricingView
    eta: EtaView
    budget: BudgetView


class PlaceOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_token: str = Field(min_length=20, max_length=200)
    high_value_confirmed: bool = False


class OrderItemView(BaseModel):
    dish_id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    quantity: int
    unit_price: int
    line_total: int
    allergens: list[Allergen]
    allergen_info_status: Literal["declared", "unknown"]
    prep_minutes: int


class OrderView(BaseModel):
    order_id: str
    status: OrderStatus
    restaurant: RestaurantBrief
    items: list[OrderItemView]
    pricing: PricingView
    eta: EtaView
    placed_at: datetime
    estimated_delivery_at: datetime
    remaining_eta_minutes: int
    can_cancel: bool
    cancelled_at: datetime | None = None
    cancellation_reason: str | None = None


class TrackOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(pattern=r"^CG-[A-Z0-9]{6,12}$")


class OrderEventView(BaseModel):
    status: OrderStatus
    at: datetime


class TrackOrderOutput(BaseModel):
    order_id: str
    status: OrderStatus
    restaurant: RestaurantBrief
    items: list[OrderItemView]
    pricing: PricingView
    placed_at: datetime
    estimated_delivery_at: datetime
    remaining_eta_minutes: int
    can_cancel: bool
    history: list[OrderEventView]
    cancelled_at: datetime | None
    cancellation_reason: str | None


class CancelOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(pattern=r"^CG-[A-Z0-9]{6,12}$")
    reason: str | None = Field(None, max_length=200)


class CancelOrderOutput(BaseModel):
    order_id: str
    status: Literal["CANCELLED"]
    cancelled_at: datetime
    reason: str | None


class OrderListOutput(BaseModel):
    orders: list[OrderView]


# ---------------------------------------------------------------------------
# Storefront REST helpers (thin adapters over the shared services)
# ---------------------------------------------------------------------------
class UpdateCartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: int = Field(ge=0, le=20)


class RecommendedDish(DishResult):
    restaurant_name: str
    restaurant_cuisine: str


class RecommendedDishesOutput(BaseModel):
    results: list[RecommendedDish]
    city_supported: bool
    supported_cities: list[City]


class CatalogMetaOutput(BaseModel):
    cities: list[City]
    cuisines: list[str]
    allergens: list[Allergen]


# ---------------------------------------------------------------------------
# Preference memory / reorder helpers
# ---------------------------------------------------------------------------
class PreferenceDishView(BaseModel):
    dish_id: str
    name: str
    quantity: int
    times_ordered: int
    restaurant_id: str
    restaurant_name: str
    unit_price: int


class PreferenceRestaurantView(BaseModel):
    id: str
    name: str
    city: City
    cuisine: str
    is_open: bool
    order_count: int
    last_ordered_at: datetime


class PreferencesView(BaseModel):
    total_orders: int
    last_order_id: str | None
    last_order_at: datetime | None
    favorite_restaurant: PreferenceRestaurantView | None
    favorite_dish: PreferenceDishView | None
    usual_items: list[PreferenceDishView]


class ReorderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    restaurant_id: str | None = Field(None, pattern=r"^R\d{3}$")
    replace_cart: bool = False


# ---------------------------------------------------------------------------
# Chat streaming trace (SSE `tool` event payload)
# ---------------------------------------------------------------------------
class ToolTraceEvent(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    ok: bool
    summary: str | None = None
    error: dict[str, Any] | None = None
    duration_ms: int = 0


# ---------------------------------------------------------------------------
# REST helpers / chat
# ---------------------------------------------------------------------------
class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(None, max_length=100)


class ChatEvent(BaseModel):
    type: Literal[
        "restaurant_list", "menu", "cart", "preview", "order", "error", "info", "recommended_dishes"
    ]
    data: dict[str, Any]


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    events: list[ChatEvent]


class CancelRestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(None, max_length=200)


class ToolError(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


def ok_envelope(data: Any) -> dict:
    if isinstance(data, BaseModel):
        data = data.model_dump(mode="json")
    return {"ok": True, "data": data}
