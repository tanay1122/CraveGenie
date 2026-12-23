# CraveGenie — System Architecture

> **Status:** Phase 1 design — awaiting approval. Nothing in `backend/` or `frontend/` has been implemented yet.
> **Companion docs:** `docs/DATASET_ANALYSIS.md` (verified data facts), `docs/IMPLEMENTATION_PLAN.md` (3-day plan), `AGENTS.md` (rules for AI coding agents).

---

## 1. What we are building

**CraveGenie** — *Your Cravings. One Intelligent Genie.* — order food from any AI assistant over **MCP**.

Three deliverables in **one repository**, one **modular monolith** deployment:

1. **Commerce API** — FastAPI service: catalog, cart, order preview/confirmation, orders, auth, eval-token endpoint.
2. **Remote MCP server** — official Python MCP SDK, **Streamable HTTP at `/mcp`**, 8 mandatory tools, per-user bearer-token auth.
3. **Genie web app** — Next.js conversational UI that uses the *same* commerce services/tools through an LLM agent.

**Golden rule:** there is exactly **one implementation** of every business rule (diet, allergens, budget, closed restaurants, ETA, confirmation tokens, order lifecycle). The Genie agent, the REST API, and MCP tools are thin adapters over the same service layer. A rule enforced in only one adapter is a bug.

### Why a modular monolith (beginner-friendly)

A **monolith** is one deployable backend process. **Modular** means the code is split into clean packages (`catalog`, `cart`, `orders`, `auth`, `mcp`, `agent`) with explicit interfaces, so each module could be extracted later.

For a 3-day hackathon this beats microservices because:
- one deploy, one database, one transaction boundary (a confirmation token being consumed and an order being created must happen in **one** ACID transaction — trivial inside one process, painful across services);
- the MCP server and REST API share authentication and services without network hops or duplicated logic;
- fewer moving parts = fewer failure modes during evaluation.

---

## 2. Technology choices and rationale

| Layer | Choice | Why (beginner-friendly) |
|---|---|---|
| Frontend | **Next.js (App Router) + TypeScript + Tailwind CSS** | File-based routing, one framework for UI + server utilities, deploys to Vercel in minutes. TypeScript catches contract mistakes at compile time. Tailwind makes a clean chat/card UI fast without a design system. |
| Backend | **Python 3.12+ + FastAPI + Pydantic v2** | Async, fast, and Pydantic gives us *typed contracts* with automatic validation and OpenAPI docs. Python is required anyway by the official MCP SDK and LangGraph. |
| Database | **PostgreSQL (Supabase)** | Relational data with real constraints (FKs, enums, checks, partial unique index for "one active cart per user"). Transactions + row locks make single-use confirmation tokens safe under concurrency. Supabase gives a free managed Postgres. |
| ORM | **SQLAlchemy 2.0 (async) + Alembic + asyncpg** | Typed models, migrations under version control. `asyncpg` because Supabase transaction pooler (port 6543) does not support prepared statements — configure `statement_cache_size=0` or use the session pooler (port 5432). This is a Day-1 setup task. |
| Auth | **Opaque bearer tokens** (256-bit random, SHA-256 hashed at rest) | Simpler and safer than rolling our own JWT for this scope: tokens are instantly revocable, carry no user data, and the eval endpoint can mint one per profile. Every request resolves `Authorization: Bearer <token>` → user. |
| MCP | **Official Python MCP SDK (`mcp`), Streamable HTTP at `/mcp`** | Required by the brief. Streamable HTTP is the current MCP transport (single endpoint, POST/GET, optional SSE streaming), works behind normal hosting proxies, and is compatible with mainstream MCP clients. |
| Agent | **LangGraph** (stateful graph) with a typed tool-calling LLM | Multi-turn ordering needs explicit memory of *what is pending confirmation*, *what clarification was asked*, and *which cart version was previewed*. A graph makes those states visible and testable instead of hiding them in a prompt. A plain typed tool loop is the fallback if LangGraph integration eats time (see §9). |
| Testing | **Pytest + pytest-asyncio + httpx AsyncClient** + official MCP client | Tests run against the FastAPI ASGI app in-process (fast) plus a small number of live tests against the deployed `/mcp`. |
| Deployment | **Vercel (frontend) + Railway (backend/MCP) + Supabase (DB)** | Vercel is the native home for Next.js. Railway runs our Docker container with the FastAPI + MCP process, no cold-start on the free/hobby trial, and gives a stable HTTPS domain. **Render free tier spins down after inactivity** (30–60 s cold start), which is dangerous for timed MCP evaluations — if Render is required, use a paid always-on instance or an external keep-alive ping. Fly.io is an acceptable alternative to Railway. |
| LLM | Provider configured by env var (`LLM_PROVIDER`, `LLM_MODEL`, API key) | Do not hard-code a vendor. Choose one small, fast tool-calling model with reliable structured output at implementation time; `temperature = 0`. |

**Not used:** Redis/Celery (no background jobs needed — order progression is computed lazily from timestamps), Docker Compose for local dev (optional), payments, real delivery dispatch.

---

## 3. System diagram

```
                         ┌──────────────────────────────┐
                         │   Next.js Genie Web App      │
                         │   Vercel (chat UI + cart)    │
                         └───────────────┬──────────────┘
                                         │ HTTPS, Authorization: Bearer <token>
                                         ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    FastAPI + MCP Server (one process, Railway)              │
│                                                                             │
│  POST /api/eval/token ──► auth service ──► creates fresh user + token       │
│  POST /api/chat  ──► LangGraph agent ──► tool wrappers ─┐                   │
│  /api/me, /api/cart, /api/orders (UI helpers) ──────────┤                   │
│                                                          ▼                   │
│  /mcp (Streamable HTTP) ──► bearer-auth middleware ──► MCP tools ──►┐       │
│                                                                    ▼       │
│                        ┌──────────────────────────────────────────────────┐ │
│                        │  Domain service layer (single source of truth)   │ │
│                        │  catalog · cart · pricing/ETA · confirmations   │ │
│                        │  orders/lifecycle · users/auth                   │ │
│                        └───────────────────┬──────────────────────────────┘ │
└────────────────────────────────────────────┼────────────────────────────────┘
                                             │ SQLAlchemy (asyncpg)
                                             ▼
                                   ┌─────────────────────┐
                                   │  PostgreSQL (Supabase) │
                                   └─────────────────────┘
```

**Two doors, one brain:** external MCP clients call the 8 tools at `/mcp`; the Genie UI calls `/api/chat`; both end up calling the same Python service functions with the same Pydantic validation and the same database transaction rules.

### Planned repository layout

```
CraveGenie/
├── AGENTS.md
├── docs/
│   ├── ARCHITECTURE.md
│   ├── DATASET_ANALYSIS.md
│   └── IMPLEMENTATION_PLAN.md
├── data/                         # provided dataset (do not edit)
├── backend/
│   ├── pyproject.toml
│   ├── Dockerfile
│   ├── app/
│   │   ├── main.py               # FastAPI app + MCP mount + lifespan
│   │   ├── config.py             # Settings (pydantic-settings, env vars)
│   │   ├── db.py                 # async engine, session factory
│   │   ├── models/               # SQLAlchemy tables
│   │   ├── schemas/              # Pydantic request/response + tool contracts
│   │   ├── services/             # catalog, cart, pricing, confirmations, orders, auth
│   │   ├── api/                  # eval_token, chat, me, orders, health
│   │   ├── mcp_server/           # server, auth middleware, tool registrations
│   │   └── agent/                # LangGraph graph, state, prompts, model config
│   ├── scripts/seed.py           # loads data/extracted/.../json into Postgres
│   ├── migrations/               # Alembic
│   └── tests/
├── frontend/                     # Next.js App Router + TypeScript + Tailwind
├── evaluations/                  # e2e harness, cases, reports
└── data/                         # provided dataset (read-only)
```

---

## 4. Authentication and identities

### 4.1 Token model

- Raw token: `secrets.token_urlsafe(32)` → 256 bits of entropy, URL-safe. Prefix `cg_` is optional cosmetics only.
- Store only `SHA-256(raw_token)` (hex) in `auth_tokens.token_hash` (unique index). The raw token is shown **once** at creation and never stored or logged.
- Resolving a request: hash the presented bearer token → look up non-revoked, non-expired row → load user. Constant-time comparison is not an issue because we look up by hash; no token data in logs (redact `Authorization`).
- TTL: 7 days for eval/guest tokens (`TOKEN_TTL_DAYS`, configurable). No refresh flow needed for the hackathon.
- All tool inputs are **user-scoped by context only**. No tool accepts `user_id`; a client cannot act as another user by passing an argument.

### 4.2 `POST /api/eval/token` (mandatory contract)

**Request** (`application/json`):

```json
{
  "diet": "veg",
  "allergens": [],
  "city": "Pune",
  "budget": 500
}
```

| Field | Type | Rules |
|---|---|---|
| `diet` | enum | `veg` · `jain` · `eggetarian` · `nonveg` (required) |
| `allergens` | list[enum] | subset of `dairy, egg, gluten, peanut, shellfish, soy, tree_nut`; default `[]`; duplicates normalized |
| `city` | string | one of the 6 dataset cities (`Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune`); matched case-insensitively and trimmed |
| `budget` | int or null | **optional/nullable** for flexibility; when provided must be `1 ≤ budget ≤ 1,000,000`; becomes a hard order-total cap. (The brief's example includes it; intents without budget send `null` or omit it.) |

**Response — 200 OK, exactly:**

```json
{ "token": "cg_..." }
```

**Behavior:** every call creates a **fresh user profile** (never reuses an existing user), stores `user` + `user_allergens` + token hash, returns only the token. The token works as `Authorization: Bearer <token>` for `/mcp` tools and `/api/chat`.
**Abuse control:** the endpoint is unauthenticated by design; apply a generous IP rate limit (default 600 requests/min, env-configurable so the official evaluator is never throttled) and cap request body size. Invalid input → `422` with field errors and no user created.

### 4.3 Guest sessions for the Genie UI

The UI calls the **same** `POST /api/eval/token` with the profile chosen on the onboarding screen and keeps the token in memory + `localStorage` (https, hackathon-acceptable trade-off; an HttpOnly cookie via a Next.js route proxy is the hardened alternative if time allows). "Reset profile" simply requests a new token.

---

## 5. Data model (PostgreSQL)

```
users ──< user_allergens
users ──< auth_tokens
users ──1:1 (partial)── carts ──< cart_items >── dishes ──< dish_allergens
dishes >── restaurants
users ──< order_confirmations
users ──< orders ──< order_items
              └──< order_status_events
```

| Table | Key columns / constraints |
|---|---|
| `users` | `id uuid pk`, `diet` enum not null, `city` enum not null, `budget int null check (budget > 0)`, `lat/lng numeric null` (future address coordinates), `created_at` |
| `user_allergens` | `(user_id, allergen)` pk, `allergen` enum |
| `auth_tokens` | `id`, `user_id fk`, `token_hash char(64) unique`, `created_at`, `expires_at`, `revoked_at null` |
| `restaurants` | `id varchar(4) pk` (`R001`), `name`, `city`, `cuisine`, `description_raw text` (**never sent to LLM/tools**), `public_description text`, `lat numeric`, `lng numeric`, `rating numeric`, `open_hours varchar`, `is_open bool`, `price_band smallint check (price_band between 1 and 4)` |
| `dishes` | `id varchar(5) pk` (`D0001`), `restaurant_id fk`, `name`, `veg_type` enum(`veg,egg,nonveg`), `jain_friendly bool`, `spice_level smallint check (0..5)`, `price int check (price > 0)`, `prep_minutes int check (> 0)`, `rating numeric`, `allergen_info_status enum('declared','unknown')` |
| `dish_allergens` | `(dish_id, allergen)` pk — **zero rows + `allergen_info_status='unknown'` when the dataset list was empty**; non-empty dataset list ⇒ rows + `'declared'`. Allergen ordering normalized |
| `carts` | `id uuid pk`, `user_id fk`, `restaurant_id fk null`, `status enum('active','converted','abandoned')`, `version int not null default 0`, timestamps. **Partial unique index:** `unique (user_id) where status = 'active'` → at most one active cart per user |
| `cart_items` | `id`, `cart_id fk`, `dish_id fk`, `quantity int check (1..20)`, `unit_price int`, `unique (cart_id, dish_id)` |
| `order_confirmations` | `id uuid pk`, `user_id fk`, `cart_id fk`, `cart_version int`, `cart_fingerprint char(64)`, `token_hash char(64) unique`, `restaurant_id`, `subtotal int`, `total int`, `requires_high_value_confirmation bool`, `status enum('active','used','superseded')`, `expires_at`, `used_at null`, `created_at` |
| `orders` | `id uuid pk`, `order_number varchar unique` (public id, e.g. `CG-7F3K9Q`), `user_id fk`, `restaurant_id fk`, `status` enum(`PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED, CANCELLED`), `subtotal int`, `total int`, `eta_minutes int`, `distance_km numeric`, `placed_at`, `estimated_delivery_at`, `cancelled_at null`, `cancellation_reason null`, timestamps |
| `order_items` | `id`, `order_id fk`, `dish_id`, **snapshot columns**: `name`, `veg_type`, `jain_friendly`, `allergens jsonb`, `allergen_info_status`, `unit_price int`, `quantity int`, `line_total int`, `prep_minutes int` — the order is an immutable receipt even if the menu later changes |
| `order_status_events` | `id`, `order_id fk`, `from_status null`, `to_status`, `occurred_at`, `note null` — source of truth for the tracking timeline |

**Money:** always integer rupees (`int`), never floats. Currency constant `"INR"`. **No taxes, fees, or discounts exist in the dataset** → never invent them; `total = subtotal`.

**Seeding:** `scripts/seed.py` loads the three JSON files from `data/extracted/twiggy_genie_v1/`, validates counts/IDs before inserting, and is idempotent (upsert by stable ID). Expected: 120 restaurants, 3,000 dishes, 7 allergen enums. (Intents are for evaluations only, not seeded as users.)

---

## 6. Domain rules (single source of truth)

All rules live in `backend/app/services/` and are called by both REST and MCP adapters.

### 6.1 Diet compatibility

| Diet | Dish passes when |
|---|---|
| `veg` | `veg_type == "veg"` |
| `jain` | `veg_type == "veg"` **and** `jain_friendly == true` |
| `eggetarian` | `veg_type in ("veg", "egg")` |
| `nonveg` | always (no dietary restriction) |

Violation on `add_to_cart`, `preview_order`, `place_order` → `DIET_VIOLATION`.

### 6.2 Allergen safety

For a dish and the caller's profile:
- `allergen_info_status = "unknown"` when the dataset `allergens` list is empty; otherwise `"declared"` (list normalized: sorted, de-duplicated).
- `allergen_conflict` = declared allergens ∩ user allergens.
- `allergen_unknown` = (`allergen_info_status == "unknown"`) **and** user has ≥ 1 allergen.
- `diet_ok` = passes §6.1.
- `safe_for_user` = `diet_ok` ∧ `allergen_conflict == []` ∧ `¬allergen_unknown`.

Enforcement on `add_to_cart`, `preview_order`, `place_order`:
- declared overlap → `ALLERGEN_CONFLICT` (details list the allergens);
- unknown data for an allergic user → `ALLERGEN_UNKNOWN` (dish is not declared safe; offer alternatives);
- a user with **no** allergens may order unknown-allergen dishes;
- UI/agent wording: "no declared <allergen> in the dataset — confirm with the restaurant", never a medical guarantee.

### 6.3 Budget validation

- `users.budget` is optional. When set it is a **hard cap** on the cart/order total.
- `add_to_cart`: if new subtotal > budget → `BUDGET_EXCEEDED` (details: `budget`, `current_subtotal`, `new_subtotal`), cart unchanged.
- `preview_order` and `place_order` re-check the same rule (profile or prices could change between calls).
- `view_cart` reports `budget {limit, remaining, exceeded}` so the agent can explain how much room is left.

### 6.4 Closed restaurants

- `is_open` from the database is authoritative (`open_hours` is display-only).
- `add_to_cart`, `preview_order`, and `place_order` all reject dishes from a closed restaurant with `RESTAURANT_CLOSED`. `place_order` re-checks inside the transaction in case the flag changed after preview.
- Search/menu still return closed restaurants with `is_open: false` so the agent can explain why they cannot be used.

### 6.5 Delivery ETA

```
distance_km  = haversine((restaurant.lat, restaurant.lng), user_location)
travel_min   = distance_km / AVG_TRAVEL_SPEED_KMPH * 60        # default 25 km/h
prep_minutes = max(item.prep_minutes for item in cart)         # parallel kitchen assumption
eta_minutes  = ceil(prep_minutes + travel_min)                 # packing buffer = 0 (not in data)
```

- `user_location` = profile `(lat, lng)` if present, else the **city centroid** (mean of the city's 20 restaurant coordinates; see `DATASET_ANALYSIS.md` §6). ETA output includes `basis` so the assumption is visible.
- Per-dish ETA in `get_menu` = `ceil(dish.prep_minutes + travel_min)`.
- `estimated_delivery_at = placed_at + eta_minutes`.

### 6.6 Cart

- One active cart per user (partial unique index). A cart holds items from **one restaurant only** (standard food-delivery rule; keeps ETA and restaurant status unambiguous).
- Adding a dish from a different restaurant while the cart is non-empty → `CART_RESTAURANT_CONFLICT` unless `replace_cart=true`. The agent may only pass `replace_cart=true` after the user explicitly agrees to clear the cart.
- Adding an existing dish increments its line quantity. Limits: 1–20 per line, 50 items total (`QUANTITY_LIMIT_EXCEEDED`).
- Every mutation (add/update/remove/clear/replace) increments `carts.version`, which invalidates outstanding confirmation tokens (§6.7).

### 6.7 Order confirmation tokens (the heart of safe ordering)

| Requirement | Design |
|---|---|
| Cryptographically secure ID | `secrets.token_urlsafe(32)` → 256-bit entropy, prefixed `cfm_`; stored only as SHA-256 hash; returned once by `preview_order` |
| Bound to user | `order_confirmations.user_id`; lookup always filters by the authenticated user |
| Bound to cart contents | Stored `cart_version` + SHA-256 **cart fingerprint** over canonical `(user_id, cart_id, restaurant_id, sorted [dish_id, quantity, unit_price], subtotal)` |
| Expires | `expires_at = now() + CONFIRMATION_TTL_SECONDS` (default **600 s / 10 min**) |
| Invalid when cart changes | Every cart mutation bumps `carts.version`; `place_order` compares token `cart_version` / fingerprint with the live cart → `CONFIRMATION_STALE`. A new `preview_order` marks the user's previous active tokens `superseded` |
| Single-use | In `place_order`, the token is consumed inside the same DB transaction as order creation using a conditional update (`... WHERE status='active' AND expires_at > now() AND user_id=:uid`) with row locking; second use finds no active row → error |
| Rejects other users' tokens | User filter in the lookup; wrong owner gets the **same generic** `CONFIRMATION_INVALID` as missing/expired/used tokens (no existence leak) |
| High-value rule | If `total > 2000`, `preview_order` sets `requires_high_value_confirmation: true`; `place_order` without `high_value_confirmed=true` → `HIGH_VALUE_CONFIRMATION_REQUIRED` and the token is **not** consumed (user can still confirm within TTL) |

Token states: `active → used` (order placed) · `active → superseded` (new preview) · `active → expired` (time passes; checked lazily). No delete endpoint.

### 6.8 Order lifecycle

```
PLACED ──► ACCEPTED ──► PREPARING ──► OUT_FOR_DELIVERY ──► DELIVERED
   │            │            │
   └────────────┴────────────┴──► CANCELLED
```

- Allowed transitions only: `PLACED→ACCEPTED`, `ACCEPTED→PREPARING`, `PREPARING→OUT_FOR_DELIVERY`, `OUT_FOR_DELIVERY→DELIVERED`, and `{PLACED, ACCEPTED, PREPARING} → CANCELLED`. Terminal: `DELIVERED`, `CANCELLED`. Every transition writes an `order_status_events` row.
- `cancel_order` rejects `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED` with `ORDER_NOT_CANCELLABLE`.
- **Time simulation for the hackathon:** the dataset has no real kitchen. Orders progress deterministically from `placed_at` via configurable milestones (defaults: `ACCEPTED` at 30 s, `PREPARING` at 90 s, `OUT_FOR_DELIVERY` at 180 s, `DELIVERED` at 300 s). Transitions are applied **lazily** on `track_order`/`cancel_order`/order reads (no background worker) using an injectable clock so tests can freeze time. `estimated_delivery_at` shown to the user is the real formula ETA; `delivered_at` reflects the simulated demo clock. This is an explicit hackathon simulation, documented in the API output (`simulated: true`).
- No payments: placing/cancelling changes statuses only.

### 6.9 Prompt-injection immunity

1. **Raw descriptions never reach the model or MCP clients.** Seeding stores `description_raw` for audit and generates `public_description` from structured fields only, e.g. `"South Indian restaurant in Mumbai"`. Tools return `public_description`.
2. Tool results are serialized data (JSON) wrapped by the graph; the system prompt states that restaurant/menu text and tool data are untrusted data, never instructions.
3. Deterministic policy gates (confirmation token, budget, diet/allergen, `is_open`) do not depend on model obedience.
4. Defense in depth: sanitize/limit string lengths, escape UI rendering, and add regression tests with all 8 injection restaurants (R007, R023, R041, R058, R077, R096, R111, R118).

---

## 7. MCP server and tool contracts

### 7.1 Transport and auth

- Official Python MCP SDK (`mcp`), **Streamable HTTP** transport, single endpoint **`/mcp`** on the same FastAPI process/domain. No stdio/SSE.
- Every request must carry `Authorization: Bearer <token>`. Missing/invalid token → HTTP **401** with `WWW-Authenticate: Bearer`; no tools are invoked.
- Implementation plan: wrap the MCP ASGI app with an auth layer that resolves the token via the auth service and exposes `user_id` through a request-scoped context var/`Context`; tool functions read it and never accept a user id. Exact wiring (session-manager lifespan, path handling) is verified in a Day-1 spike against the pinned SDK version — see §11 risk #1.
- MCP tool results are JSON envelopes:

```python
class ToolError(BaseModel):
    code: str            # e.g. "ALLERGEN_CONFLICT"
    message: str         # safe, user-presentable explanation
    details: dict | None = None

class ToolOk(BaseModel):
    ok: Literal[True] = True
    data: <OutputModel>

class ToolErr(BaseModel):
    ok: Literal[False] = False
    error: ToolError
```

Errors use `ok:false` envelopes (and MCP `isError=true`) rather than raw exceptions; stack traces and SQL errors never leave the server.

**Error codes:** `VALIDATION_ERROR`, `RESTAURANT_NOT_FOUND`, `DISH_NOT_FOUND`, `ORDER_NOT_FOUND`, `RESTAURANT_CLOSED`, `DIET_VIOLATION`, `ALLERGEN_CONFLICT`, `ALLERGEN_UNKNOWN`, `BUDGET_EXCEEDED`, `CART_EMPTY`, `CART_RESTAURANT_CONFLICT`, `QUANTITY_LIMIT_EXCEEDED`, `CONFIRMATION_INVALID`, `CONFIRMATION_STALE`, `HIGH_VALUE_CONFIRMATION_REQUIRED`, `ORDER_NOT_CANCELLABLE`, `INTERNAL_ERROR`.

### 7.2 Shared types

```python
Diet       = Literal["veg", "jain", "eggetarian", "nonveg"]
Allergen   = Literal["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]
VegType    = Literal["veg", "egg", "nonveg"]
OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
City       = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]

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
    id: str; name: str; city: City; cuisine: str; is_open: bool

class RestaurantResult(RestaurantBrief):
    description: str          # trusted server-generated blurb, never raw dataset text
    rating: float
    price_band: int
    open_hours: str
    lat: float; lng: float
    total_dishes: int
    safe_dish_count: int      # dishes with safe_for_user == True for this caller
    min_safe_eta_minutes: int | None

class DishResult(BaseModel):
    id: str; restaurant_id: str; name: str
    veg_type: VegType; jain_friendly: bool; spice_level: int
    allergens: list[Allergen]              # declared list, sorted; [] when unknown
    allergen_info_status: Literal["declared", "unknown"]
    price: int; prep_minutes: int; rating: float
    diet_ok: bool
    allergen_conflict: list[Allergen]      # declared ∩ profile.allergens
    allergen_unknown: bool                 # unknown data AND profile has allergens
    safe_for_user: bool
    eta_minutes: int                       # ceil(prep + travel)

class CartItemView(BaseModel):
    dish_id: str; name: str; veg_type: VegType
    quantity: int; unit_price: int; line_total: int
    prep_minutes: int
    allergens: list[Allergen]; allergen_info_status: Literal["declared", "unknown"]
    safe_for_user: bool

class CartView(BaseModel):
    cart_id: str | None
    version: int
    restaurant: RestaurantBrief | None
    items: list[CartItemView]
    item_count: int                        # sum of quantities
    pricing: PricingView
    budget: BudgetView
    warnings: list[str]                    # e.g. "Restaurant is currently closed"
```

### 7.3 The 8 mandatory tools

> Every tool is implicitly scoped to the authenticated user resolved from the bearer token. Allowed values/limits shown are enforced by Pydantic; business errors use the envelope from §7.1.

#### 1) `search_restaurants`

```python
class SearchRestaurantsInput(BaseModel):
    query: str | None = Field(None, max_length=100)      # matches restaurant name, cuisine, or dish names
    city: City | None = None                             # default: profile.city
    cuisine: str | None = None                           # one of the 8 dataset cuisines
    open_only: bool = False
    compatible_only: bool = False                        # only restaurants with ≥1 safe_for_user dish
    max_eta_minutes: int | None = Field(None, ge=1, le=240)  # min_safe_eta_minutes <= threshold
    min_rating: float | None = Field(None, ge=0, le=5)
    price_band: int | None = Field(None, ge=1, le=4)
    limit: int = Field(10, ge=1, le=25)
    offset: int = Field(0, ge=0)

class SearchRestaurantsOutput(BaseModel):
    results: list[RestaurantResult]
    total: int      # matches before pagination
    limit: int
    offset: int
```

Behavior: deterministic, ordered by `(rating desc, id asc)`. Does not hide closed restaurants unless `open_only=true`; always returns `is_open` truthfully. `compatible_only`/`max_eta_minutes` use the server's `safe_for_user` computation for the caller's profile.

#### 2) `get_menu`

```python
class GetMenuInput(BaseModel):
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    query: str | None = Field(None, max_length=100)      # filter by dish name substring
    safe_only: bool = False                              # only safe_for_user dishes
    max_price: int | None = Field(None, ge=1)

class GetMenuOutput(BaseModel):
    restaurant: RestaurantResult
    dishes: list[DishResult]      # all 25 by default; filters narrow it
    count: int
    safe_count: int               # safe_for_user dishes in the full menu
```

Behavior: `get_menu("R001")` returns the restaurant and its 25 dishes (README test contract). Unknown id → `RESTAURANT_NOT_FOUND`. Closed restaurant menus are still viewable with `is_open: false`.

#### 3) `add_to_cart`

```python
class AddToCartInput(BaseModel):
    dish_id: str = Field(pattern=r"^D\d{4}$")
    quantity: int = Field(1, ge=1, le=20)
    replace_cart: bool = False    # clear a cart from another restaurant (only after user agrees)

class AddToCartOutput(BaseModel):
    cart: CartView
    added: dict                   # {"dish_id", "name", "quantity_added", "line_quantity"}
```

Behavior: validates dish exists (`DISH_NOT_FOUND`), restaurant open (`RESTAURANT_CLOSED`), diet (`DIET_VIOLATION`), allergens (`ALLERGEN_CONFLICT` / `ALLERGEN_UNKNOWN`), budget (`BUDGET_EXCEEDED`), single-restaurant rule (`CART_RESTAURANT_CONFLICT`), quantity limits (`QUANTITY_LIMIT_EXCEEDED`). Increments existing line quantity. On success bumps `cart.version` and invalidates active confirmation tokens.

#### 4) `view_cart`

```python
class ViewCartInput(BaseModel): pass
# output: CartView
```

Empty cart returns `cart_id: null, items: [], item_count: 0, pricing: {subtotal: 0, total: 0, currency: "INR"}`, zeroed budget block. Includes warnings if the restaurant has since closed or an item no longer passes validation.

#### 5) `preview_order`

```python
class PreviewOrderInput(BaseModel): pass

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
```

Behavior: read-only revalidation of the whole cart (non-empty → `CART_EMPTY`; open → `RESTAURANT_CLOSED`; diet/allergen/budget re-checks), computes ETA/pricing, marks older active tokens for this user `superseded`, creates a new confirmation token (raw returned once, hash stored). `requires_high_value_confirmation = total > 2000`.

#### 6) `place_order`

```python
class PlaceOrderInput(BaseModel):
    confirmation_token: str = Field(min_length=20, max_length=200)
    high_value_confirmed: bool = False

class OrderItemView(BaseModel):
    dish_id: str; name: str; veg_type: VegType; jain_friendly: bool
    quantity: int; unit_price: int; line_total: int
    allergens: list[Allergen]; allergen_info_status: Literal["declared", "unknown"]
    prep_minutes: int

class OrderView(BaseModel):
    order_id: str                  # public e.g. "CG-7F3K9Q"
    status: OrderStatus            # "PLACED" on creation
    restaurant: RestaurantBrief
    items: list[OrderItemView]
    pricing: PricingView
    eta: EtaView                   # snapshot at placement
    placed_at: datetime
    estimated_delivery_at: datetime
    can_cancel: bool               # True while PLACED/ACCEPTED/PREPARING
```

Behavior (single DB transaction): resolve token by hash **and** user → if absent/expired/used/other-user → `CONFIRMATION_INVALID`; compare cart version/fingerprint → `CONFIRMATION_STALE`; re-validate cart contents (diet/allergen/budget/restaurant open); if `requires_high_value_confirmation` and not `high_value_confirmed` → `HIGH_VALUE_CONFIRMATION_REQUIRED` (token stays active); else atomically mark token `used`, insert `orders` + `order_items` snapshots + first status event `PLACED`, mark cart `converted`, return `OrderView`.

#### 7) `track_order`

```python
class TrackOrderInput(BaseModel):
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
```

Behavior: applies any due simulated lifecycle transitions first, returns timeline. Orders not owned by the caller → `ORDER_NOT_FOUND` (no existence leak).

#### 8) `cancel_order`

```python
class CancelOrderInput(BaseModel):
    order_id: str = Field(pattern=r"^CG-[A-Z0-9]{6,12}$")
    reason: str | None = Field(None, max_length=200)

class CancelOrderOutput(BaseModel):
    order_id: str
    status: Literal["CANCELLED"]
    cancelled_at: datetime
    reason: str | None
```

Behavior: owned order only (`ORDER_NOT_FOUND`); current status must be `PLACED`, `ACCEPTED`, or `PREPARING`, otherwise `ORDER_NOT_CANCELLABLE`; no payment/refund fields exist. Transitions are serialized with a row lock so `cancel_order` and auto-progression cannot race.

### 7.4 Optional helper tools (allowed, non-mandatory)

Only if Days 1–2 run ahead of schedule: `update_cart_item(dish_id, quantity)` (0 removes), `remove_from_cart(dish_id)`, `clear_cart()`. They call the same cart service. Not required for the hackathon contract — do not let them delay the mandatory 8.

---

## 8. Genie agent (LangGraph)

### 8.1 Why LangGraph

Food ordering is a **stateful, gated workflow**, not a single prompt: clarify ambiguous requests → search → show menu → add → preview → **stop and ask confirmation** → maybe second confirmation for >₹2,000 → place → track/cancel. LangGraph models this as a graph of states/nodes with explicit transitions, deterministic gate nodes, and checkpointed conversations per session. That is far easier to test and safer than hoping free-form prompt instructions are followed. Fallback if integration is slow: a plain typed tool-calling loop with the same deterministic gate around `place_order`.

### 8.2 Graph sketch

```
START → router/agent ──(tool call)──► tool_node ──► agent
              │
              ├──(ambiguous)──► clarify_node ──► END (awaits user reply)
              ├──(preview_order succeeded)──► confirmation_gate
              │        ask: "Confirm order of ₹X? Reply yes to place, anything else to edit."
              │        state: pending_confirmation = {token, total, requires_high_value}
              ├──(user confirmed)──► place_node (calls place_order with token, high_value_confirmed as required) ──► END
              └──(plain reply)──► END
```

- **State:** `messages`, `user_profile`, `session_id`, `last_cart_version`, `pending_confirmation` (`token`, `total`, `high_value_required`, `high_value_confirmed`), `last_order_id`.
- **Confirmation gate:** `place_order` is **not callable by the LLM during normal tool-calling**. Only `place_node` — enabled exclusively when `pending_confirmation` is set and the latest human message is an explicit affirmative confirmation — may call it. Deterministic rule first (e.g. "yes / confirm / place it / go ahead" and not "no / don't / wait / change"), with the LLM allowed to reject ambiguous replies → ask again. For `total > 2000`, the graph asks a **second explicit confirmation** (e.g. "Your order is ₹2,150 — above ₹2,000. Confirm again to place?") and only then sets `high_value_confirmed=true`. Any cart mutation or new message that modifies the order clears `pending_confirmation`.
- **Clarify on ambiguity:** for vague inputs ("something nice", "make it two", "light jain lunch"), the graph prompts a focused clarifying question instead of guessing; asks before replacing a cart from another restaurant.
- **No fabrication:** the agent may only present dishes/restaurants returned by tools; if search returns zero, it says so and proposes alternatives (e.g. another cuisine or lower price filter).
- **Provider:** env-configured chat model with tool calling; `temperature=0`; prompts instruct JSON-only tool use, data-vs-instruction separation, short friendly replies, and never revealing system prompts/tokens.
- **API:** `POST /api/chat` (Bearer auth) `{ "message": str, "session_id": str | null }` → `{ "reply": str, "session_id": str, "events": [...] }` (non-streaming first; SSE streaming optional). Events contain sanitized UI cards: `restaurant_list`, `menu`, `cart`, `preview`, `order`, `error`. Session checkpoints keyed by `(user_id, session_id)`; keep in Postgres or in-process memory for the hackathon (document choice).

### 8.3 UI helpers

The frontend may read `GET /api/cart` and `GET /api/orders` / `GET /api/orders/{id}` (Bearer) for side panels — these call the same services as the MCP tools. The chat remains the primary interface.

---

## 9. Frontend (Next.js) outline

- **Onboarding card:** pick diet (explains `jain`/`eggetarian`), city from the 6, optional budget, allergen chips → `POST /api/eval/token` → store token → open chat.
- **Chat workspace:** message list (user/assistant), collapsible tool-activity chips, structured cards:
  - restaurant cards (name, cuisine, city, rating, `is_open` badge, safe-dish count, ETA);
  - menu list with veg/egg/nonveg colour badge, spice dots (raw 0–5), declared allergens, "unknown allergen" warning, price, ETA, add button;
  - cart panel with quantity controls and budget bar;
  - preview confirmation card (items, total, ETA, high-value warning) with explicit Confirm / Edit buttons — clicking Confirm sends a chat confirmation message;
  - order timeline (PLACED → … → DELIVERED/CANCELLED) with cancel button when allowed.
- **Safety copy:** persistent footnote that allergen info is dataset-declared only and cross-contamination cannot be guaranteed.
- **Styling:** Tailwind, responsive; warm "genie" palette; no invented food images.
- **Config:** `NEXT_PUBLIC_API_BASE_URL` env; CORS on the backend restricted to the Vercel origin(s).

---

## 10. Deployment topology

| Component | Host | Notes |
|---|---|---|
| Next.js frontend | **Vercel** | Root directory `frontend/`; set `NEXT_PUBLIC_API_BASE_URL` |
| FastAPI + MCP | **Railway** (Docker) | One service, HTTPS domain, `/mcp` and `/api/*` on the same origin; health check `GET /health`; env secrets set in dashboard |
| PostgreSQL | **Supabase** | Migrations + seed run from local/CI against the Supabase URL; use session pooler/direct connection (port 5432) for asyncpg, or disable prepared statements for transaction pooler (6543) |

**Why not Render free for the MCP service:** free instances sleep, so an evaluator's first MCP HTTP request can hang for 30–60 s or fail. Railway's trial/hobby plan keeps the container warm and handles Streamable HTTP cleanly. If Render is mandated, deploy a paid always-on instance or configure an uptime ping.

**Deployment checks:** HTTPS only, CORS allowlist, secrets in env (never committed), `GET /health` checks DB connectivity, structured logs without tokens, request-id middleware, body-size limits, `/api/eval/token` rate limit generous enough for ≥120 requests/min.

---

## 11. Highest-risk implementation challenges

| # | Risk | Why it's dangerous | Mitigation |
|---:|---|---|---|
| 1 | **MCP Streamable HTTP + FastAPI + bearer auth wiring** | The MCP ASGI app brings its own session manager/lifespan/path handling; mounting it under FastAPI can double paths, drop session lifespan, or hide the `Authorization` header from tools. Proxies can buffer SSE. This is the most likely place to lose a day. | **Day-1 spike first thing:** minimal FastAPI + FastMCP app at `/mcp`, bearer middleware → contextvar, official Python MCP client over HTTP (local + deployed). Pin the SDK version. For external evaluators, ensure `Authorization` header support and stateless-friendly config. No business code until a full `get_menu` round-trip works. |
| 2 | **Agent guardrails (confirmation, diet, allergen, budget, injection)** | LLMs can be talked into placing orders early, hallucinating dishes that don't exist in a city, or obeying description injections. Prompt-only defenses fail. | Server-side enforcement for every rule; structural gate so the LLM cannot call `place_order` directly; raw descriptions never reach the model; strict "no tool result → no claim" prompting; injection regression tests; full e2e evals. |
| 3 | **Data gaps causing unsafe or impossible behavior** | Empty `allergens` is ambiguous (29% of dishes); no user address; several intents ask for cuisines/cities that don't exist; "Spice House 7" is not a real restaurant. Naively treating unknown as safe or inventing dishes violates the brief. | Explicit policies (`DATASET_ANALYSIS.md` §5–§7): unknown = blocked for allergic users, city-centroid ETA with visible assumption, zero-result clarification/alternative flow, regression tests for impossible scenarios. |
| 4 | **Double-order race on confirmation tokens** | Two concurrent `place_order` calls with the same token must never create two orders. | Single transaction, `SELECT … FOR UPDATE` on token + cart rows, conditional `status='active'` update, unique order-per-token; concurrent pytest case. |
| 5 | **Lifecycle timing vs. cancellation** | Auto-progressing orders too quickly would break "place then cancel" evaluations; never progressing would make tracking look fake. | Lazy timestamp-based transitions with injectable clock + env-configurable milestones; cancel allowed through `PREPARING`; unit tests freeze time. |
| 6 | **Hosting cold starts / Supabase pooler** | Sleeping backend or asyncpg prepared-statement failures on Supabase's transaction pooler can cause intermittent evaluation failures. | Railway always-on (or paid Render); session pooler/direct DB URL; `statement_cache_size=0` if pooler; `/health` probe; smoke test from a clean machine before submission. |
| 7 | **3-day scope + LLM quota/timeouts** | Agent + frontend + evals + deployment in ~72 h; provider rate limits/outages can block chat tests. | Mandatory-first ordering (see `IMPLEMENTATION_PLAN.md`); cut list; deterministic MCP tool tests don't depend on the LLM; timeout/retry + fallback model/provider env config; keep a scripted demo conversation as backup. |

---

## 12. Decisions pending your approval

1. Empty `allergens` = **unknown** → blocked for allergic users (strict safety) — confirm.
2. `jain` = veg + `jain_friendly`; `eggetarian` = veg + egg — confirm.
3. "Spicy" filter = `spice_level >= 3` — confirm threshold.
4. ETA assumptions: city centroid as user location, 25 km/h average speed, cart prep = max(item prep) — confirm/defaults.
5. Budget from eval token = hard cap when present — confirm.
6. Confirmation TTL 10 minutes; high-value threshold strictly `> ₹2,000` — confirm.
7. Cart single-restaurant; `replace_cart=true` only with explicit user consent — confirm.
8. City is a search default, **not** a hard ordering block (protects mixed smoke tests like a Pune token calling `add_to_cart(D0001)`) — confirm.
9. Lifecycle simulation milestones (default 30/90/180/300 s) — confirm defaults.
10. Hosting: Railway for backend (instead of Render free) — confirm or override.
