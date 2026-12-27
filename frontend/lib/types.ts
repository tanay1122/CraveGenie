export const DIET_VALUES = ["veg", "jain", "eggetarian", "nonveg"] as const;

export type Diet = (typeof DIET_VALUES)[number];

export const DIET_OPTIONS: ReadonlyArray<{
  value: Diet;
  label: string;
  description: string;
}> = [
  { value: "veg", label: "Vegetarian", description: "Vegetarian dishes only" },
  { value: "jain", label: "Jain", description: "Vegetarian and Jain-friendly dishes" },
  {
    value: "eggetarian",
    label: "Eggetarian",
    description: "Vegetarian and egg dishes",
  },
  { value: "nonveg", label: "Non-vegetarian", description: "All dish types" },
];

export interface ProfileView {
  id: string;
  name: string;
  email: string;
  address: string | null;
  lat: number | null;
  lng: number | null;
  city: string;
  diet: string;
  allergens: string[];
  budget: number | null;
  created_at: string;
}

export type ProfileUpdate = Partial<
  Pick<
    ProfileView,
    "name" | "address" | "lat" | "lng" | "city" | "diet" | "allergens" | "budget"
  >
>;

export interface SignupPayload {
  name: string;
  email: string;
  password: string;
  city: string;
  diet: Diet;
  allergens?: string[];
  budget?: number | null;
  address?: string | null;
}

export interface PricingView {
  subtotal: number | null;
  total: number | null;
  currency: string;
}

export interface BudgetView {
  limit: number | null;
  remaining: number | null;
  exceeded: boolean;
}

export interface RestaurantView {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  is_open: boolean;
  description: string;
  rating: number | null;
  price_band: number | null;
  open_hours: string;
  total_dishes: number | null;
  safe_dish_count: number | null;
  min_safe_eta_minutes: number | null;
}

export interface DishView {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number | null;
  allergens: string[];
  allergen_info_status: string;
  price: number | null;
  prep_minutes: number | null;
  rating: number | null;
  diet_ok: boolean | null;
  allergen_conflict: string[];
  allergen_unknown: boolean;
  allergen_unverifiable: boolean;
  safe_for_user: boolean | null;
  eta_minutes: number | null;
}

export interface RestaurantListData {
  results: RestaurantView[];
  total: number | null;
  city_supported: boolean | null;
  supported_cities: string[];
  note: string | null;
}

export interface MenuData {
  restaurant: RestaurantView | null;
  dishes: DishView[];
  count: number | null;
  safe_count: number | null;
}

export interface CartItemView {
  dish_id: string;
  name: string;
  veg_type: string;
  quantity: number;
  unit_price: number | null;
  line_total: number | null;
  prep_minutes: number | null;
  allergens: string[];
  allergen_info_status: string;
  safe_for_user: boolean | null;
}

export interface CartView {
  cart_id: string | null;
  version: number | null;
  restaurant: RestaurantView | null;
  items: CartItemView[];
  item_count: number;
  pricing: PricingView;
  budget: BudgetView | null;
  warnings: string[];
}

export interface EtaView {
  prep_minutes: number | null;
  travel_minutes: number | null;
  total_minutes: number | null;
  distance_km: number | null;
  speed_kmph: number | null;
  user_location: string | null;
}

export interface PreviewView {
  expires_at: string | null;
  expires_in_seconds: number | null;
  requires_high_value_confirmation: boolean;
  high_value_threshold: number;
  restaurant: RestaurantView | null;
  items: CartItemView[];
  pricing: PricingView;
  eta: EtaView | null;
  budget: BudgetView | null;
}

export interface OrderHistoryEntry {
  status: string;
  at: string | null;
}

export interface OrderView {
  order_id: string;
  status: string;
  restaurant: RestaurantView | null;
  items: CartItemView[];
  pricing: PricingView;
  eta: EtaView | null;
  placed_at: string | null;
  estimated_delivery_at: string | null;
  remaining_eta_minutes: number | null;
  can_cancel: boolean;
  history: OrderHistoryEntry[];
  cancelled_at: string | null;
  cancellation_reason: string | null;
}

export interface ErrorEventData {
  code: string;
  message: string;
}

export interface InfoEventData {
  title: string | null;
  message: string;
}

export interface RestaurantListEvent {
  type: "restaurant_list";
  data: RestaurantListData;
}

export interface MenuEvent {
  type: "menu";
  data: MenuData;
}

export interface CartEvent {
  type: "cart";
  data: CartView;
}

export interface PreviewEvent {
  type: "preview";
  data: PreviewView;
}

export interface OrderEvent {
  type: "order";
  data: OrderView;
}

export interface ErrorEvent {
  type: "error";
  data: ErrorEventData;
}

export interface InfoEvent {
  type: "info";
  data: InfoEventData;
}

export interface RecommendedDishesEvent {
  type: "recommended_dishes";
  data: RecommendedDishesData;
}

export type UiEvent =
  | RestaurantListEvent
  | MenuEvent
  | CartEvent
  | PreviewEvent
  | OrderEvent
  | ErrorEvent
  | InfoEvent
  | RecommendedDishesEvent;

export interface ChatResponse {
  reply: string;
  session_id: string;
  events: UiEvent[];
}

export interface CancelOrderResponse {
  order_id: string;
  status: string;
  cancelled_at: string | null;
  reason: string | null;
}

// ---------------------------------------------------------------------------
// Storefront REST helpers (thin adapters over the shared backend services)
// ---------------------------------------------------------------------------
export interface CatalogMeta {
  cities: string[];
  cuisines: string[];
  allergens: string[];
}

export interface StorefrontQuery {
  query?: string;
  city?: string;
  cuisine?: string;
  open_only?: boolean;
  compatible_only?: boolean;
  max_eta_minutes?: number;
  min_rating?: number;
  price_band?: number;
  max_dish_price?: number;
  limit?: number;
  offset?: number;
}

export interface RecommendedDish extends DishView {
  restaurant_name: string;
  restaurant_cuisine: string;
}

export interface RecommendedDishesData {
  results: RecommendedDish[];
  city_supported: boolean | null;
  supported_cities: string[];
  title: string | null;
  note: string | null;
  total: number | null;
}

export interface AddToCartResult {
  cart: CartView;
  added: Record<string, unknown> | null;
}

/**
 * A checkout preview including the single-use confirmation token.
 * The token lives only in React state (never localStorage/sessionStorage).
 */
export interface PreviewSession {
  preview: PreviewView;
  confirmationToken: string;
  expiresAt: string | null;
}

// ---------------------------------------------------------------------------
// Streaming chat trace, preference memory & reorder (G1/G2/G3)
// ---------------------------------------------------------------------------
export interface ToolTraceError {
  code?: string;
  message?: string;
  [key: string]: unknown;
}

export interface ToolTraceEvent {
  tool: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  summary: string | null;
  error: ToolTraceError | null;
  duration_ms: number;
}

export interface PreferenceDish {
  dish_id: string;
  name: string;
  quantity: number;
  times_ordered: number;
  restaurant_id: string;
  restaurant_name: string;
  unit_price: number | null;
}

export interface PreferenceRestaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  is_open: boolean;
  order_count: number;
  last_ordered_at: string | null;
}

export interface PreferencesView {
  total_orders: number;
  last_order_id: string | null;
  last_order_at: string | null;
  favorite_restaurant: PreferenceRestaurant | null;
  favorite_dish: PreferenceDish | null;
  usual_items: PreferenceDish[];
}

export interface ReorderRequest {
  restaurant_id?: string | null;
  replace_cart?: boolean;
}

export interface ChatStreamHandlers {
  onSession?: (sessionId: string) => void;
  onTool?: (trace: ToolTraceEvent) => void;
  onUiEvent?: (event: UiEvent) => void;
  onDelta?: (text: string) => void;
  onDone?: (sessionId: string) => void;
}

export interface OrderStreamHandlers {
  onOrder?: (order: OrderView) => void;
  onDone?: (status: string) => void;
  onTimeout?: () => void;
  onError?: (error: ErrorEventData) => void;
}
