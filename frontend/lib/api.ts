import {
  isRecord,
  normalizeAddToCartResult,
  normalizeCancelResponse,
  normalizeCart,
  normalizeCatalogMeta,
  normalizeChatResponse,
  normalizeEvent,
  normalizeMenuData,
  normalizeOrder,
  normalizeOrdersResponse,
  normalizePreferences,
  normalizePreviewSession,
  normalizeProfile,
  normalizeRecommendedDishes,
  normalizeRestaurantListData,
  normalizeToolTrace,
} from "./normalize";
import type {
  AddToCartResult,
  CancelOrderResponse,
  CartView,
  CatalogMeta,
  ChatResponse,
  ChatStreamHandlers,
  MenuData,
  OrderStreamHandlers,
  OrderView,
  PreferencesView,
  PreviewSession,
  ProfileUpdate,
  ProfileView,
  RecommendedDishesData,
  ReorderRequest,
  RestaurantListData,
  SignupPayload,
  StorefrontQuery,
  UiEvent,
} from "./types";

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly details?: unknown;

  constructor(
    message: string,
    code: string,
    status: number,
    details?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

function formatValidationDetail(detail: unknown): string | null {
  if (typeof detail === "string") {
    return detail.trim() || null;
  }
  if (Array.isArray(detail)) {
    const messages: string[] = [];
    for (const item of detail) {
      if (typeof item === "string" && item.trim()) {
        messages.push(item.trim());
        continue;
      }
      if (!isRecord(item)) continue;
      const msg =
        typeof item.msg === "string"
          ? item.msg
          : typeof item.message === "string"
            ? item.message
            : "";
      if (!msg.trim()) continue;
      const locParts = Array.isArray(item.loc)
        ? item.loc
            .filter((part) => part !== "body")
            .map((part) => String(part))
            .filter(Boolean)
        : [];
      const prefix = locParts.length > 0 ? `${locParts.join(".")}: ` : "";
      messages.push(`${prefix}${msg.trim()}`);
    }
    return messages.length > 0 ? messages.join("; ") : null;
  }
  if (isRecord(detail)) {
    if (typeof detail.message === "string") return detail.message.trim() || null;
    if (typeof detail.msg === "string") return detail.msg.trim() || null;
  }
  return null;
}

function fallbackMessageForStatus(status: number): string {
  switch (status) {
    case 400:
      return "That request couldn't be processed. Please check the details and try again.";
    case 401:
      return "Invalid email or password, or your session has expired. Please log in again.";
    case 403:
      return "You don't have permission to do that.";
    case 404:
      return "We couldn't find what you were looking for.";
    case 409:
      return "That conflicts with existing data. Please check and try again.";
    case 422:
      return "Please check the information you entered and try again.";
    case 429:
      return "Too many attempts. Please wait a moment and try again.";
    default:
      return status >= 500
        ? "The server ran into a problem. Please try again in a moment."
        : `The request failed (HTTP ${status}). Please try again.`;
  }
}

function parseErrorPayload(
  payload: unknown,
  status: number,
): { message: string; code: string; details?: unknown } {
  let code = `HTTP_${status}`;
  let message = "";
  let details: unknown;

  if (isRecord(payload)) {
    const nested = payload.error;
    if (isRecord(nested)) {
      if (typeof nested.code === "string" && nested.code.trim()) {
        code = nested.code.trim();
      }
      if (typeof nested.message === "string" && nested.message.trim()) {
        message = nested.message.trim();
      }
      if (nested.details !== undefined) details = nested.details;
    } else if (typeof nested === "string" && nested.trim()) {
      message = nested.trim();
    }

    if (typeof payload.code === "string" && payload.code.trim()) {
      code = payload.code.trim();
    }
    if (!message && typeof payload.message === "string" && payload.message.trim()) {
      message = payload.message.trim();
    }
    if (!message && payload.detail !== undefined) {
      message = formatValidationDetail(payload.detail) ?? "";
    }
    if (!message && typeof payload.error === "string") {
      message = payload.error.trim();
    }
    if (details === undefined && payload.details !== undefined) {
      details = payload.details;
    }
  }

  return {
    message: message || fallbackMessageForStatus(status),
    code,
    details,
  };
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (isRecord(error) && error.name === "AbortError")
  );
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
}

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) continue;
    if (typeof value === "string" && value.trim() === "") continue;
    search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

async function apiRequest(path: string, options: RequestOptions = {}): Promise<unknown> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  const init: RequestInit = {
    method,
    credentials: "include",
    cache: "no-store",
    headers,
    signal: options.signal,
  };

  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }

  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if (isAbortError(error)) throw error;
    throw new ApiError(
      "Couldn't reach the CraveGenie server. Check your connection and try again.",
      "NETWORK_ERROR",
      0,
    );
  }

  let text = "";
  try {
    text = await response.text();
  } catch {
    text = "";
  }

  let payload: unknown = null;
  let parsedJson = false;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
      parsedJson = true;
    } catch {
      parsedJson = false;
    }
  }

  if (!response.ok) {
    if (!parsedJson && text.trim()) {
      payload = { detail: text.trim().slice(0, 400) };
    }
    const parsed = parseErrorPayload(payload, response.status);
    throw new ApiError(parsed.message, parsed.code, response.status, parsed.details);
  }

  if (response.status === 204) return null;
  if (text && !parsedJson) {
    throw new ApiError(
      "The server sent an unexpected response. Make sure the backend is running and BACKEND_URL is set correctly.",
      "INVALID_RESPONSE",
      response.status,
    );
  }
  return payload;
}

function invalidResponseError(): ApiError {
  return new ApiError(
    "The server returned data in an unexpected format. Please try again.",
    "INVALID_RESPONSE",
    200,
  );
}

export function getErrorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error && error.message.trim()) return error.message;
  return "Something went wrong. Please try again.";
}

export function isUnauthorizedError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

export function isAbort(error: unknown): boolean {
  return isAbortError(error);
}

export async function signup(payload: SignupPayload): Promise<ProfileView> {
  const raw = await apiRequest("/api/auth/signup", { method: "POST", body: payload });
  const profile = normalizeProfile(raw);
  if (!profile) throw invalidResponseError();
  return profile;
}

export async function login(email: string, password: string): Promise<ProfileView> {
  const raw = await apiRequest("/api/auth/login", {
    method: "POST",
    body: { email, password },
  });
  const profile = normalizeProfile(raw);
  if (!profile) throw invalidResponseError();
  return profile;
}

export async function logout(): Promise<void> {
  await apiRequest("/api/auth/logout", { method: "POST" });
}

export async function fetchMe(signal?: AbortSignal): Promise<ProfileView | null> {
  try {
    const raw = await apiRequest("/api/me", { signal });
    const profile = normalizeProfile(raw);
    if (!profile) throw invalidResponseError();
    return profile;
  } catch (error) {
    if (isUnauthorizedError(error)) return null;
    throw error;
  }
}

export async function updateMe(payload: ProfileUpdate): Promise<ProfileView> {
  const raw = await apiRequest("/api/me", { method: "PATCH", body: payload });
  const profile = normalizeProfile(raw);
  if (!profile) throw invalidResponseError();
  return profile;
}

export async function sendChat(
  message: string,
  sessionId: string | null,
): Promise<ChatResponse> {
  const raw = await apiRequest("/api/chat", {
    method: "POST",
    body: { message, session_id: sessionId },
  });
  const parsed = normalizeChatResponse(raw);
  if (!parsed) throw invalidResponseError();
  return parsed;
}

export async function fetchCart(signal?: AbortSignal): Promise<CartView> {
  const raw = await apiRequest("/api/cart", { signal });
  return normalizeCart(raw);
}

export async function fetchOrders(signal?: AbortSignal): Promise<OrderView[]> {
  const raw = await apiRequest("/api/orders", { signal });
  return normalizeOrdersResponse(raw);
}

export async function fetchOrder(
  orderId: string,
  signal?: AbortSignal,
): Promise<OrderView> {
  const raw = await apiRequest(`/api/orders/${encodeURIComponent(orderId)}`, {
    signal,
  });
  const order = normalizeOrder(raw);
  if (!order) throw invalidResponseError();
  return order;
}

export async function cancelOrder(
  orderId: string,
  reason?: string,
): Promise<CancelOrderResponse> {
  const trimmedReason = reason?.trim();
  const raw = await apiRequest(
    `/api/orders/${encodeURIComponent(orderId)}/cancel`,
    {
      method: "POST",
      body: trimmedReason ? { reason: trimmedReason } : {},
    },
  );
  const parsed = normalizeCancelResponse(raw);
  if (!parsed) throw invalidResponseError();
  return parsed;
}

// ---------------------------------------------------------------------------
// Storefront (catalog, cart, checkout, recommendations)
// ---------------------------------------------------------------------------
export async function fetchCatalogMeta(signal?: AbortSignal): Promise<CatalogMeta> {
  const raw = await apiRequest("/api/catalog/meta", { signal });
  const meta = normalizeCatalogMeta(raw);
  if (!meta) throw invalidResponseError();
  return meta;
}

export async function fetchRestaurants(
  query: StorefrontQuery = {},
  signal?: AbortSignal,
): Promise<RestaurantListData> {
  const qs = buildQuery({
    query: query.query,
    city: query.city,
    cuisine: query.cuisine,
    open_only: query.open_only,
    compatible_only: query.compatible_only,
    max_eta_minutes: query.max_eta_minutes,
    min_rating: query.min_rating,
    price_band: query.price_band,
    max_dish_price: query.max_dish_price,
    limit: query.limit,
    offset: query.offset,
  });
  const raw = await apiRequest(`/api/restaurants${qs}`, { signal });
  return normalizeRestaurantListData(raw);
}

export async function fetchMenu(
  restaurantId: string,
  options: { query?: string; safe_only?: boolean; max_price?: number } = {},
  signal?: AbortSignal,
): Promise<MenuData> {
  const qs = buildQuery({
    query: options.query,
    safe_only: options.safe_only,
    max_price: options.max_price,
  });
  const raw = await apiRequest(
    `/api/restaurants/${encodeURIComponent(restaurantId)}/menu${qs}`,
    { signal },
  );
  return normalizeMenuData(raw);
}

export async function fetchRecommendedDishes(
  options: { city?: string; limit?: number; max_price?: number } = {},
  signal?: AbortSignal,
): Promise<RecommendedDishesData> {
  const qs = buildQuery({
    city: options.city,
    limit: options.limit,
    max_price: options.max_price,
  });
  const raw = await apiRequest(`/api/dishes/recommended${qs}`, { signal });
  return normalizeRecommendedDishes(raw);
}

export async function addToCartItem(
  dishId: string,
  quantity = 1,
  replaceCart = false,
): Promise<AddToCartResult> {
  const raw = await apiRequest("/api/cart/items", {
    method: "POST",
    body: { dish_id: dishId, quantity, replace_cart: replaceCart },
  });
  const parsed = normalizeAddToCartResult(raw);
  if (!parsed) throw invalidResponseError();
  return parsed;
}

export async function updateCartItem(
  dishId: string,
  quantity: number,
): Promise<CartView> {
  const raw = await apiRequest(`/api/cart/items/${encodeURIComponent(dishId)}`, {
    method: "PATCH",
    body: { quantity },
  });
  return normalizeCart(raw);
}

export async function removeCartItem(dishId: string): Promise<CartView> {
  const raw = await apiRequest(`/api/cart/items/${encodeURIComponent(dishId)}`, {
    method: "DELETE",
  });
  return normalizeCart(raw);
}

export async function clearCartRequest(): Promise<CartView> {
  const raw = await apiRequest("/api/cart", { method: "DELETE" });
  return normalizeCart(raw);
}

export async function previewOrder(): Promise<PreviewSession> {
  const raw = await apiRequest("/api/orders/preview", { method: "POST" });
  const parsed = normalizePreviewSession(raw);
  if (!parsed) throw invalidResponseError();
  return parsed;
}

export async function placeOrder(
  confirmationToken: string,
  highValueConfirmed = false,
): Promise<OrderView> {
  const raw = await apiRequest("/api/orders", {
    method: "POST",
    body: {
      confirmation_token: confirmationToken,
      high_value_confirmed: highValueConfirmed,
    },
  });
  const order = normalizeOrder(raw);
  if (!order) throw invalidResponseError();
  return order;
}

// ---------------------------------------------------------------------------
// Streaming chat + order SSE, preference memory & reorder (G1/G2/G3)
// ---------------------------------------------------------------------------
interface SseFrame {
  event: string;
  data: string;
}

async function readSse(
  response: Response,
  onFrame: (frame: SseFrame) => void,
): Promise<void> {
  if (!response.body) {
    throw new ApiError(
      "The server did not start a live stream. Please try again.",
      "STREAM_UNAVAILABLE",
      response.status,
    );
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const flushBlock = (block: string) => {
    let event = "message";
    const dataLines: string[] = [];
    for (const rawLine of block.split("\n")) {
      const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        event = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (dataLines.length > 0) {
      onFrame({ event, data: dataLines.join("\n") });
    }
  };

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    buffer = buffer.replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      flushBlock(buffer.slice(0, boundary));
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");
    }
  }
  buffer += decoder.decode();
  if (buffer.trim()) flushBlock(buffer);
}

function parseSseJson(data: string): unknown {
  try {
    return JSON.parse(data) as unknown;
  } catch {
    return null;
  }
}

async function errorFromStreamResponse(response: Response): Promise<ApiError> {
  let text = "";
  try {
    text = await response.text();
  } catch {
    text = "";
  }
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = { detail: text.trim().slice(0, 400) };
    }
  }
  const parsed = parseErrorPayload(payload, response.status);
  return new ApiError(parsed.message, parsed.code, response.status, parsed.details);
}

export async function streamChat(
  message: string,
  sessionId: string | null,
  handlers: ChatStreamHandlers = {},
  signal?: AbortSignal,
): Promise<ChatResponse> {
  let response: Response;
  try {
    response = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "include",
      cache: "no-store",
      headers: {
        Accept: "text/event-stream",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ message, session_id: sessionId }),
      signal,
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    throw new ApiError(
      "Couldn't reach the CraveGenie server. Check your connection and try again.",
      "NETWORK_ERROR",
      0,
    );
  }

  if (!response.ok) {
    // Older/alternate proxies may not forward the stream route; fall back to
    // the JSON endpoint when it simply does not exist.
    if ([404, 405, 501].includes(response.status)) {
      const fallback = await sendChat(message, sessionId);
      if (fallback.session_id) handlers.onSession?.(fallback.session_id);
      for (const event of fallback.events) handlers.onUiEvent?.(event);
      if (fallback.reply) handlers.onDelta?.(fallback.reply);
      handlers.onDone?.(fallback.session_id);
      return fallback;
    }
    throw await errorFromStreamResponse(response);
  }

  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    const raw = (await response.json()) as unknown;
    const parsed = normalizeChatResponse(raw);
    if (!parsed) throw invalidResponseError();
    if (parsed.session_id) handlers.onSession?.(parsed.session_id);
    for (const event of parsed.events) handlers.onUiEvent?.(event);
    if (parsed.reply) handlers.onDelta?.(parsed.reply);
    handlers.onDone?.(parsed.session_id);
    return parsed;
  }

  let reply = "";
  let resolvedSession = sessionId ?? "";
  const events: UiEvent[] = [];

  await readSse(response, ({ event, data }) => {
    const payload = parseSseJson(data);
    if (!isRecord(payload)) return;
    switch (event) {
      case "session": {
        const id = typeof payload.session_id === "string" ? payload.session_id : "";
        if (id) {
          resolvedSession = id;
          handlers.onSession?.(id);
        }
        break;
      }
      case "tool": {
        const trace = normalizeToolTrace(payload);
        if (trace) handlers.onTool?.(trace);
        break;
      }
      case "ui_event": {
        const parsed = normalizeEvent({ type: payload.type, data: payload.data });
        if (parsed) {
          events.push(parsed);
          handlers.onUiEvent?.(parsed);
        }
        break;
      }
      case "delta": {
        const text = typeof payload.text === "string" ? payload.text : "";
        if (text) {
          reply += text;
          handlers.onDelta?.(text);
        }
        break;
      }
      case "done": {
        const id = typeof payload.session_id === "string" ? payload.session_id : "";
        if (id) resolvedSession = id;
        handlers.onDone?.(resolvedSession);
        break;
      }
      default:
        break;
    }
  });

  return { reply, session_id: resolvedSession, events };
}

export async function fetchPreferences(
  signal?: AbortSignal,
): Promise<PreferencesView> {
  const raw = await apiRequest("/api/me/preferences", { signal });
  const parsed = normalizePreferences(raw);
  if (!parsed) throw invalidResponseError();
  return parsed;
}

export async function reorderUsual(
  payload: ReorderRequest = {},
): Promise<CartView> {
  const body: ReorderRequest = {};
  if (payload.restaurant_id) body.restaurant_id = payload.restaurant_id;
  if (payload.replace_cart) body.replace_cart = true;
  const raw = await apiRequest("/api/me/reorder", { method: "POST", body });
  return normalizeCart(raw);
}

export async function streamOrder(
  orderId: string,
  handlers: OrderStreamHandlers = {},
  signal?: AbortSignal,
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(
      `/api/orders/${encodeURIComponent(orderId)}/stream`,
      {
        credentials: "include",
        cache: "no-store",
        headers: { Accept: "text/event-stream" },
        signal,
      },
    );
  } catch (error) {
    if (isAbortError(error)) throw error;
    throw new ApiError(
      "Couldn't reach the CraveGenie server. Check your connection and try again.",
      "NETWORK_ERROR",
      0,
    );
  }

  if (!response.ok) throw await errorFromStreamResponse(response);

  await readSse(response, ({ event, data }) => {
    const payload = parseSseJson(data);
    if (event === "order") {
      const order = normalizeOrder(payload);
      if (order) handlers.onOrder?.(order);
      return;
    }
    if (event === "done") {
      const status =
        isRecord(payload) && typeof payload.status === "string"
          ? payload.status
          : "DELIVERED";
      handlers.onDone?.(status);
      return;
    }
    if (event === "timeout") {
      handlers.onTimeout?.();
      return;
    }
    if (event === "error") {
      const parsed = normalizeEvent({ type: "error", data: payload });
      if (parsed && parsed.type === "error") handlers.onError?.(parsed.data);
    }
  });
}
