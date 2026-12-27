import type {
  AddToCartResult,
  BudgetView,
  CancelOrderResponse,
  CartItemView,
  CartView,
  CatalogMeta,
  ChatResponse,
  DishView,
  ErrorEventData,
  EtaView,
  InfoEventData,
  MenuData,
  OrderHistoryEntry,
  OrderView,
  PreferenceDish,
  PreferenceRestaurant,
  PreferencesView,
  PreviewSession,
  PreviewView,
  PricingView,
  ProfileView,
  RecommendedDish,
  RecommendedDishesData,
  RestaurantListData,
  RestaurantView,
  ToolTraceEvent,
  UiEvent,
} from "./types";

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function asText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (Array.isArray(value)) {
    return value
      .map((entry) => asText(entry).trim())
      .filter(Boolean)
      .join(", ");
  }
  return "";
}

function asNullableText(value: unknown): string | null {
  const text = asText(value).trim();
  return text ? text : null;
}

function asId(value: unknown): string {
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return "";
}

function asNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function asPositiveInt(value: unknown): number | null {
  const parsed = asNumber(value);
  if (parsed === null) return null;
  const rounded = Math.trunc(parsed);
  return rounded > 0 ? rounded : null;
}

function asBoolean(value: unknown): boolean {
  return typeof value === "boolean" ? value : false;
}

function asNullableBoolean(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

function uniqueStrings(values: string[]): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const value of values) {
    const trimmed = value.trim();
    const key = trimmed.toLowerCase();
    if (!key || seen.has(key)) continue;
    seen.add(key);
    result.push(trimmed);
  }
  return result;
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return uniqueStrings(
    value.filter((entry): entry is string => typeof entry === "string"),
  );
}

function isPresent<T>(value: T | null): value is T {
  return value !== null;
}

export function normalizeProfile(raw: unknown): ProfileView | null {
  if (!isRecord(raw)) return null;
  const id = asId(raw.id) || asId(raw.user_id);
  if (!id) return null;
  return {
    id,
    name: asString(raw.name).trim(),
    email: asString(raw.email).trim(),
    address: asNullableText(raw.address),
    lat: asNumber(raw.lat),
    lng: asNumber(raw.lng),
    city: asString(raw.city).trim(),
    diet: asString(raw.diet).trim().toLowerCase(),
    allergens: asStringArray(raw.allergens).map((allergen) =>
      allergen.toLowerCase(),
    ),
    budget: asNumber(raw.budget),
    created_at: asString(raw.created_at),
  };
}

export function normalizePricing(raw: unknown): PricingView {
  const rec = isRecord(raw) ? raw : {};
  return {
    subtotal: asNumber(rec.subtotal),
    total: asNumber(rec.total),
    currency: asString(rec.currency).trim() || "INR",
  };
}

export function normalizeBudget(raw: unknown): BudgetView | null {
  if (!isRecord(raw)) return null;
  return {
    limit: asNumber(raw.limit),
    remaining: asNumber(raw.remaining),
    exceeded: asBoolean(raw.exceeded),
  };
}

export function normalizeRestaurant(raw: unknown): RestaurantView | null {
  if (!isRecord(raw)) return null;
  const id = asId(raw.id) || asId(raw.restaurant_id);
  const name = asString(raw.name).trim();
  if (!id && !name) return null;
  const description =
    asText(raw.description).trim() || asText(raw.public_description).trim();
  return {
    id,
    name,
    city: asText(raw.city).trim(),
    cuisine: asText(raw.cuisine).trim(),
    is_open: asBoolean(raw.is_open),
    description,
    rating: asNumber(raw.rating),
    price_band: asNumber(raw.price_band),
    open_hours: asText(raw.open_hours).trim(),
    total_dishes: asNumber(raw.total_dishes),
    safe_dish_count: asNumber(raw.safe_dish_count),
    min_safe_eta_minutes: asNumber(raw.min_safe_eta_minutes),
  };
}

export function normalizeDish(raw: unknown): DishView | null {
  if (!isRecord(raw)) return null;
  const id = asId(raw.id) || asId(raw.dish_id);
  const name = asString(raw.name).trim();
  if (!id && !name) return null;
  return {
    id,
    restaurant_id: asId(raw.restaurant_id),
    name,
    veg_type: asString(raw.veg_type).trim().toLowerCase(),
    jain_friendly: asBoolean(raw.jain_friendly),
    spice_level: asNumber(raw.spice_level),
    allergens: asStringArray(raw.allergens).map((allergen) =>
      allergen.toLowerCase(),
    ),
    allergen_info_status: asString(raw.allergen_info_status).trim().toLowerCase(),
    price: asNumber(raw.price),
    prep_minutes: asNumber(raw.prep_minutes),
    rating: asNumber(raw.rating),
    diet_ok: asNullableBoolean(raw.diet_ok),
    allergen_conflict: asStringArray(raw.allergen_conflict).map((allergen) =>
      allergen.toLowerCase(),
    ),
    allergen_unknown: asBoolean(raw.allergen_unknown),
    allergen_unverifiable: asBoolean(raw.allergen_unverifiable),
    safe_for_user: asNullableBoolean(raw.safe_for_user),
    eta_minutes: asNumber(raw.eta_minutes),
  };
}

export function normalizeRestaurantListData(raw: unknown): RestaurantListData {
  const rec = isRecord(raw) ? raw : {};
  const results = asArray(rec.results)
    .map(normalizeRestaurant)
    .filter(isPresent);
  const total = asNumber(rec.total);
  return {
    results,
    total: total ?? results.length,
    city_supported:
      typeof rec.city_supported === "boolean" ? rec.city_supported : null,
    supported_cities: asStringArray(rec.supported_cities),
    note: asNullableText(rec.note) ?? asNullableText(rec.message),
  };
}

export function normalizeMenuData(raw: unknown): MenuData {
  const rec = isRecord(raw) ? raw : {};
  const dishes = asArray(rec.dishes).map(normalizeDish).filter(isPresent);
  return {
    restaurant: normalizeRestaurant(rec.restaurant),
    dishes,
    count: asNumber(rec.count) ?? dishes.length,
    safe_count: asNumber(rec.safe_count),
  };
}

export function normalizeCatalogMeta(raw: unknown): CatalogMeta | null {
  if (!isRecord(raw)) return null;
  const cities = asStringArray(raw.cities);
  const cuisines = asStringArray(raw.cuisines);
  const allergens = asStringArray(raw.allergens).map((a) => a.toLowerCase());
  if (cities.length === 0 && cuisines.length === 0) return null;
  return { cities, cuisines, allergens };
}

export function normalizeRecommendedDish(raw: unknown): RecommendedDish | null {
  const dish = normalizeDish(raw);
  if (!dish || !isRecord(raw)) return null;
  return {
    ...dish,
    restaurant_name: asText(raw.restaurant_name).trim(),
    restaurant_cuisine: asText(raw.restaurant_cuisine).trim(),
  };
}

export function normalizeRecommendedDishes(raw: unknown): RecommendedDishesData {
  const rec = isRecord(raw) ? raw : {};
  const results = asArray(rec.results)
    .map(normalizeRecommendedDish)
    .filter(isPresent);
  const total = asNumber(rec.total);
  return {
    results,
    city_supported:
      typeof rec.city_supported === "boolean" ? rec.city_supported : null,
    supported_cities: asStringArray(rec.supported_cities),
    title: asNullableText(rec.title),
    note: asNullableText(rec.note),
    total: total === null ? null : Math.trunc(total),
  };
}

export function normalizeAddToCartResult(raw: unknown): AddToCartResult | null {
  if (!isRecord(raw)) return null;
  if (!isRecord(raw.cart)) return null;
  return {
    cart: normalizeCart(raw.cart),
    added: isRecord(raw.added) ? raw.added : null,
  };
}

export function normalizePreviewSession(raw: unknown): PreviewSession | null {
  if (!isRecord(raw)) return null;
  const token = asString(raw.confirmation_token).trim();
  if (!token) return null;
  return {
    preview: normalizePreviewData(raw),
    confirmationToken: token,
    expiresAt: asNullableText(raw.expires_at),
  };
}

export function normalizeCartItem(raw: unknown): CartItemView | null {
  if (!isRecord(raw)) return null;
  const name = asString(raw.name).trim();
  const dishId = asId(raw.dish_id) || asId(raw.id);
  if (!name && !dishId) return null;
  const quantity = asPositiveInt(raw.quantity) ?? 1;
  const unitPrice = asNumber(raw.unit_price);
  const lineTotal = asNumber(raw.line_total);
  return {
    dish_id: dishId,
    name,
    veg_type: asString(raw.veg_type).trim().toLowerCase(),
    quantity,
    unit_price: unitPrice,
    line_total:
      lineTotal ?? (unitPrice !== null ? unitPrice * quantity : null),
    prep_minutes: asNumber(raw.prep_minutes),
    allergens: asStringArray(raw.allergens).map((allergen) =>
      allergen.toLowerCase(),
    ),
    allergen_info_status: asString(raw.allergen_info_status).trim().toLowerCase(),
    safe_for_user: asNullableBoolean(raw.safe_for_user),
  };
}

export function normalizeCart(raw: unknown): CartView {
  const rec = isRecord(raw) ? raw : {};
  const items = asArray(rec.items)
    .map(normalizeCartItem)
    .filter(isPresent);
  const computedCount = items.reduce((sum, item) => sum + item.quantity, 0);
  return {
    cart_id: asId(rec.cart_id) || null,
    version: asNumber(rec.version),
    restaurant: normalizeRestaurant(rec.restaurant),
    items,
    item_count: asNumber(rec.item_count) ?? computedCount,
    pricing: normalizePricing(rec.pricing),
    budget: normalizeBudget(rec.budget),
    warnings: asStringArray(rec.warnings),
  };
}

function normalizeEta(raw: unknown): EtaView | null {
  if (!isRecord(raw)) return null;
  return {
    prep_minutes: asNumber(raw.prep_minutes),
    travel_minutes: asNumber(raw.travel_minutes),
    total_minutes: asNumber(raw.total_minutes),
    distance_km: asNumber(raw.distance_km),
    speed_kmph: asNumber(raw.speed_kmph),
    user_location: asNullableText(raw.user_location),
  };
}

export function normalizePreviewData(raw: unknown): PreviewView {
  const rec = isRecord(raw) ? raw : {};
  const items = asArray(rec.items)
    .map(normalizeCartItem)
    .filter(isPresent);
  // confirmation_token is intentionally never copied into UI state.
  return {
    expires_at: asNullableText(rec.expires_at),
    expires_in_seconds: asNumber(rec.expires_in_seconds),
    requires_high_value_confirmation: asBoolean(
      rec.requires_high_value_confirmation,
    ),
    high_value_threshold: asNumber(rec.high_value_threshold) ?? 2000,
    restaurant: normalizeRestaurant(rec.restaurant),
    items,
    pricing: normalizePricing(rec.pricing),
    eta: normalizeEta(rec.eta),
    budget: normalizeBudget(rec.budget),
  };
}

export function normalizeOrder(raw: unknown): OrderView | null {
  if (!isRecord(raw)) return null;
  const orderId = asId(raw.order_id) || asId(raw.id);
  if (!orderId) return null;
  const items = asArray(raw.items)
    .map(normalizeCartItem)
    .filter(isPresent);
  const history: OrderHistoryEntry[] = [];
  for (const entry of asArray(raw.history)) {
    if (!isRecord(entry)) continue;
    const status = asString(entry.status).trim();
    if (!status) continue;
    history.push({
      status,
      at: asNullableText(entry.at) ?? asNullableText(entry.created_at),
    });
  }
  return {
    order_id: orderId,
    status: asString(raw.status).trim() || "UNKNOWN",
    restaurant: normalizeRestaurant(raw.restaurant),
    items,
    pricing: normalizePricing(raw.pricing),
    eta: normalizeEta(raw.eta),
    placed_at: asNullableText(raw.placed_at),
    estimated_delivery_at: asNullableText(raw.estimated_delivery_at),
    remaining_eta_minutes: asNumber(raw.remaining_eta_minutes),
    can_cancel: asBoolean(raw.can_cancel),
    history,
    cancelled_at: asNullableText(raw.cancelled_at),
    cancellation_reason:
      asNullableText(raw.cancellation_reason) ?? asNullableText(raw.reason),
  };
}

export function normalizeOrdersResponse(raw: unknown): OrderView[] {
  const list = Array.isArray(raw)
    ? raw
    : isRecord(raw) && Array.isArray(raw.orders)
      ? raw.orders
      : [];
  return list.map(normalizeOrder).filter(isPresent);
}

export function normalizeCancelResponse(
  raw: unknown,
): CancelOrderResponse | null {
  if (!isRecord(raw)) return null;
  const orderId = asId(raw.order_id) || asId(raw.id);
  if (!orderId) return null;
  return {
    order_id: orderId,
    status: asString(raw.status).trim() || "CANCELLED",
    cancelled_at: asNullableText(raw.cancelled_at),
    reason: asNullableText(raw.reason) ?? asNullableText(raw.cancellation_reason),
  };
}

function normalizeErrorData(raw: unknown): ErrorEventData {
  let source: unknown = raw;
  if (isRecord(raw) && isRecord(raw.error)) source = raw.error;
  if (isRecord(source)) {
    const code = asString(source.code).trim() || "ERROR";
    let message = asString(source.message).trim();
    if (!message && typeof source.detail === "string") {
      message = source.detail.trim();
    }
    return {
      code,
      message: message || "Something went wrong while processing that request.",
    };
  }
  if (typeof raw === "string" && raw.trim()) {
    return { code: "ERROR", message: raw.trim() };
  }
  return {
    code: "ERROR",
    message: "Something went wrong while processing that request.",
  };
}

function normalizeInfoData(raw: unknown): InfoEventData {
  if (typeof raw === "string") {
    return {
      title: null,
      message: raw.trim() || "Update from the Genie.",
    };
  }
  if (isRecord(raw)) {
    const message =
      asString(raw.message).trim() ||
      asString(raw.text).trim() ||
      asString(raw.detail).trim();
    return {
      title: asNullableText(raw.title),
      message: message || "Update from the Genie.",
    };
  }
  return { title: null, message: "Update from the Genie." };
}

export function normalizeEvent(raw: unknown): UiEvent | null {
  if (!isRecord(raw)) return null;
  const type = asString(raw.type).trim();
  const data = raw.data;
  switch (type) {
    case "restaurant_list":
      return { type: "restaurant_list", data: normalizeRestaurantListData(data) };
    case "menu":
      return { type: "menu", data: normalizeMenuData(data) };
    case "cart":
      return { type: "cart", data: normalizeCart(data) };
    case "preview":
      return { type: "preview", data: normalizePreviewData(data) };
    case "order": {
      const order = normalizeOrder(data);
      if (order) return { type: "order", data: order };
      return {
        type: "info",
        data: {
          title: "Order update",
          message:
            "The order details were not included in this update. Check the Orders panel for the latest status.",
        },
      };
    }
    case "error":
      return {
        type: "error",
        data: normalizeErrorData(data === undefined ? raw : data),
      };
    case "info":
      return { type: "info", data: normalizeInfoData(data) };
    case "recommended_dishes":
      return { type: "recommended_dishes", data: normalizeRecommendedDishes(data) };
    default:
      return null;
  }
}

export function normalizeEvents(raw: unknown): UiEvent[] {
  if (!Array.isArray(raw)) return [];
  return raw.map(normalizeEvent).filter(isPresent);
}

export function normalizeChatResponse(raw: unknown): ChatResponse | null {
  if (!isRecord(raw)) return null;
  if (typeof raw.reply !== "string") return null;
  const events = normalizeEvents(raw.events);
  const reply = raw.reply;
  if (!reply.trim() && events.length === 0) return null;
  return {
    reply,
    session_id: asString(raw.session_id),
    events,
  };
}

export function normalizeToolTrace(raw: unknown): ToolTraceEvent | null {
  if (!isRecord(raw)) return null;
  const tool = asString(raw.tool).trim();
  if (!tool) return null;
  const args: Record<string, unknown> = {};
  if (isRecord(raw.arguments)) {
    for (const [key, value] of Object.entries(raw.arguments)) {
      if (value !== undefined) args[key] = value;
    }
  }
  let error: ToolTraceEvent["error"] = null;
  if (isRecord(raw.error)) {
    error = { ...raw.error };
    if (typeof error.code !== "string") delete error.code;
    if (typeof error.message !== "string") delete error.message;
  }
  return {
    tool,
    arguments: args,
    ok: asBoolean(raw.ok),
    summary: asNullableText(raw.summary),
    error,
    duration_ms: Math.max(0, Math.round(asNumber(raw.duration_ms) ?? 0)),
  };
}

function normalizePreferenceDish(raw: unknown): PreferenceDish | null {
  if (!isRecord(raw)) return null;
  const dishId = asId(raw.dish_id);
  const name = asString(raw.name).trim();
  if (!dishId && !name) return null;
  return {
    dish_id: dishId,
    name,
    quantity: Math.max(1, Math.round(asNumber(raw.quantity) ?? 1)),
    times_ordered: Math.max(0, Math.round(asNumber(raw.times_ordered) ?? 0)),
    restaurant_id: asId(raw.restaurant_id),
    restaurant_name: asText(raw.restaurant_name).trim(),
    unit_price: asNumber(raw.unit_price),
  };
}

function normalizePreferenceRestaurant(
  raw: unknown,
): PreferenceRestaurant | null {
  if (!isRecord(raw)) return null;
  const id = asId(raw.id);
  const name = asString(raw.name).trim();
  if (!id && !name) return null;
  return {
    id,
    name,
    city: asText(raw.city).trim(),
    cuisine: asText(raw.cuisine).trim(),
    is_open: asBoolean(raw.is_open),
    order_count: Math.max(0, Math.round(asNumber(raw.order_count) ?? 0)),
    last_ordered_at: asNullableText(raw.last_ordered_at),
  };
}

export function normalizePreferences(raw: unknown): PreferencesView | null {
  if (!isRecord(raw)) return null;
  const usual = asArray(raw.usual_items)
    .map(normalizePreferenceDish)
    .filter(isPresent);
  return {
    total_orders: Math.max(0, Math.round(asNumber(raw.total_orders) ?? 0)),
    last_order_id: asNullableText(raw.last_order_id),
    last_order_at: asNullableText(raw.last_order_at),
    favorite_restaurant: normalizePreferenceRestaurant(raw.favorite_restaurant),
    favorite_dish: normalizePreferenceDish(raw.favorite_dish),
    usual_items: usual,
  };
}
