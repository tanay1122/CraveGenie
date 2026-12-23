# CraveGenie — System Architecture

> **Status:** Phase 1 design — final architecture review complete, awaiting approval. Nothing in `backend/` or `frontend/` has been implemented yet.
> **Companion docs:** `docs/DATASET_ANALYSIS.md` (verified data facts), `docs/IMPLEMENTATION_PLAN.md` (3-day plan + tests), `AGENTS.md` (rules for AI coding agents).
> **Pricing verification date:** 2026-12-23 (provider pricing pages; providers change pricing — recheck on deploy day).

---

## 1. What we are building

**CraveGenie** — *Your Cravings. One Intelligent Genie.* — order food from any AI assistant over **MCP**.

Three deliverables in **one repository**, one **modular monolith** deployment:

1. **Commerce API + custom auth** — FastAPI service: normal-user signup/login/logout, profiles with addresses, catalog, cart, order preview/confirmation, orders, and the evaluation-token endpoint. Custom authentication uses **Argon2id** password hashing and **opaque 256-bit bearer tokens** stored as SHA-256 hashes in PostgreSQL.
2. **Remote MCP server** — official Python MCP SDK, **Streamable HTTP at `/mcp`**, 8 mandatory tools, per-user bearer-token authentication using the *same* token validator as the REST API.
3. **Genie web app** — Next.js conversational UI that authenticates with a secure HttpOnly cookie session and uses the *same* commerce services/tools through an LLM agent.

**Golden rule:** there is exactly **one implementation** of every business rule (auth, diet, allergens, budget, closed restaurants, ETA, confirmation tokens, order lifecycle). The Genie agent, the REST API, and MCP tools are thin adapters over the same service layer. A rule enforced in only one adapter is a bug.

### Why a modular monolith (beginner-friendly)

A **monolith** is one deployable backend process. **Modular** means the code is split into clean packages (`auth`, `profile`, `catalog`, `cart`, `orders`, `mcp`, `agent`) with explicit interfaces, so each module could be extracted later.

For a 3-day hackathon this beats microservices because:
- one deploy, one database, one transaction boundary (consuming a confirmation token and creating an order must happen in **one** ACID transaction — trivial inside one process, painful across services);
- the MCP server, REST API, and Genie agent share authentication and services without network hops or duplicated logic;
- fewer moving parts = fewer failure modes during evaluation.

---

## 2. Technology choices and rationale

| Layer | Choice | Why (beginner-friendly) |
|---|---|---|
| Frontend | **Next.js (App Router) + TypeScript + Tailwind CSS** | File-based routing, one framework for UI + server-side rewrites, deploys to Vercel quickly. TypeScript catches contract mistakes at compile time. Tailwind makes a clean chat/card UI fast without a design system. |
| Backend | **Python 3.12+ + FastAPI + Pydantic v2** | Async, fast, and Pydantic gives us *typed contracts* with automatic validation and OpenAPI docs. Python is required anyway by the official MCP SDK and LangGraph. |
| Database | **PostgreSQL + SQLAlchemy 2.0 async (asyncpg) + Alembic** | Relational data with real constraints (FKs, enums, checks, partial unique index for "one active cart per user", unique lower(email)). Transactions + row locks make single-use confirmation tokens safe under concurrency. `asyncpg` because Supabase transaction pooler (port 6543) does not support prepared statements — configure `statement_cache_size=0` or use the session pooler (port 5432). |
| Auth (final) | **Custom Authentication — Opaque Bearer Tokens + Argon2id** | Humans sign up/log in with email + password hashed with **Argon2id** (`argon2-cffi`). Access/session tokens are 256-bit random values from Python `secrets.token_urlsafe(32)`, stored only as **SHA-256 hashes** in PostgreSQL with created/expiry/revocation fields and validated server-side on every protected request. The same validator protects REST, `/mcp` (all 8 tools) and Genie operations. **No JWT, Clerk, Auth0, Google OAuth or Supabase Auth** as the primary mechanism. Browser sessions use an `HttpOnly; Secure; SameSite=Lax` cookie; MCP clients use `Authorization: Bearer` (§4). |
| MCP | **Official Python MCP SDK (`mcp`), Streamable HTTP at `/mcp`** | Required by the brief. Streamable HTTP is the current MCP transport (single endpoint, POST/GET, optional SSE streaming), works behind normal hosting proxies, and is compatible with mainstream MCP clients. |
| Agent | **LangGraph** (stateful graph) with a typed tool-calling LLM | Multi-turn ordering needs explicit memory of *what is pending confirmation*, *what clarification was asked*, and *which cart version was previewed*. A graph makes those states visible and testable instead of hiding them in a prompt. A plain typed tool loop is the fallback if LangGraph integration eats time (§9). |
| Testing | **Pytest + pytest-asyncio + httpx AsyncClient** + official MCP client | Tests run against the FastAPI ASGI app in-process (fast) plus a small number of live tests against the deployed `/mcp`. |
| Deployment | **Vercel (frontend) + Railway (backend/MCP, preferred) + Supabase PostgreSQL** | Pricing verified 2026-12-23 (details in §10; no provider is claimed permanently free): Vercel Hobby $0/mo; Railway Free exists but services sleep after 5–10 min without outbound traffic, while Railway Hobby is $5/mo including $5 usage credits and runs always-on → preferred; Render is the documented fallback (Hobby workspace $0 + compute; free compute 512 MB RAM; paid compute from $7/mo). Supabase Free $0 (500 MB DB) pauses projects after 1 week of inactivity; Pro from $25/mo. |
| LLM | Provider configured by env var (`LLM_PROVIDER`, `LLM_MODEL`, API key) | Do not hard-code a vendor. Choose one small, fast tool-calling model with reliable structured output at implementation time; `temperature = 0`. |

**Not used as primary auth:** JWT, Clerk, Auth0, Google OAuth, Supabase Auth. **Not used elsewhere:** Redis/Celery (no background jobs needed — order progression is computed lazily from timestamps), payments, real delivery dispatch.

---

## 3. System diagram

```
                         ┌──────────────────────────────────────────────┐
                         │   Next.js Genie Web App (Vercel)             │
                         │   Browser ⇄ same-origin /api rewrites        │
                         │   HttpOnly · Secure · SameSite=Lax cookie    │
                         └───────────────────┬──────────────────────────┘
                                             │ HTTPS (cookie session; JS never sees token)
                                             ▼
┌────────────────────────────────────────────────────────────────────────────────────┐
│                    FastAPI + MCP Server (one process, Railway)                     │
│                                                                                    │
│  Auth endpoints:                                                                   │
│    POST /api/auth/signup · POST /api/auth/login · POST /api/auth/logout            │
│    GET /api/me · PATCH /api/me · POST /api/eval/token                              │
│            │                                                                       │
│            ▼                                                                       │
│  Shared auth service (Argon2id passwords; opaque 256-bit tokens; SHA-256 hashes;   │
│  created/expiry/revocation)  ◄── Authorization: Bearer validation ◄── external MCP │
│            │                                                           clients     │
│            ▼                                                                       │
│  POST /api/chat ──► LangGraph agent ──► tool wrappers ─┐                          │
│  /api/cart, /api/orders (UI helpers) ───────────────────┤                          │
│  /mcp (Streamable HTTP, Authorization: Bearer only) ──► MCP tools ──►┐             │
│                                                                      ▼             │
│             ┌────────────────────────────────────────────────────────────────┐     │
│             │  Domain service layer (single source of truth)                 │     │
│             │  auth/profile · catalog · cart · pricing/ETA · confirmations   │     │
│             │  orders/lifecycle · diet · allergens · budget                  │     │
│             └───────────────────────────┬────────────────────────────────────┘     │
└─────────────────────────────────────────┼──────────────────────────────────────────┘
                                          │ SQLAlchemy async (asyncpg)
                                          ▼
                                ┌──────────────────────────┐
                                │  PostgreSQL (Supabase)   │
                                │  users · auth_tokens ... │
                                └──────────────────────────┘
```

**Two doors, one brain:** external MCP clients call the 8 tools at `/mcp` with `Authorization: Bearer <token>`; the Genie browser app holds an HttpOnly cookie and calls `/api/chat` / `/api/*`; both resolve identity through the **same auth service** and end up calling the **same Python service functions** with the same Pydantic validation and database transaction rules.

### Planned repository layout

```
CraveGenie/
├── AGENTS.md
├── docs/
│   ├── ARCHITECTURE.md
│   ├── DATASET_ANALYSIS.md
│   └── IMPLEMENTATION_PLAN.md
├── data/                         # provided dataset (read-only)
├── backend/
│   ├── pyproject.toml
│   ├── Dockerfile
│   ├── app/
│   │   ├── main.py               # FastAPI app + MCP mount + lifespan
│   │   ├── config.py             # Settings (pydantic-settings, env vars)
│   │   ├── db.py                 # async engine, session factory
│   │   ├── models/               # SQLAlchemy tables
│   │   ├── schemas/              # Pydantic request/response + tool contracts
│   │   ├── services/             # auth, profile, catalog, cart, pricing, confirmations, orders
│   │   ├── api/                  # auth, eval_token, chat, me, cart, orders, health
│   │   ├── mcp_server/           # server, auth middleware, tool registrations
│   │   └── agent/                # LangGraph graph, state, prompts, model config
│   ├── scripts/seed.py           # loads data/extracted/.../json into Postgres
│   ├── migrations/               # Alembic
│   └── tests/
├── frontend/                     # Next.js App Router + TypeScript + Tailwind
└── evaluations/                  # e2e harness, cases, reports
```

---

## 4. Authentication and identities

### 4.1 Final decision: custom authentication with opaque bearer tokens

CraveGenie exposes both human-facing Commerce APIs and an AI-facing remote MCP server, and the challenge adds an evaluation-token endpoint. We use **one identity mechanism everywhere**: opaque bearer tokens generated with Python `secrets`, stored as SHA-256 hashes in PostgreSQL, validated and revoked server-side on every protected request. Passwords for normal users are hashed with **Argon2id**.

**Why this decision (engineering justification)**
- **Immediate server-side revocation:** a JWT stays valid until expiry unless a revocation list is built anyway. An opaque token is a database row; logout sets `revoked_at` and the token is rejected instantly across REST, MCP and the agent.
- **Consistent authentication for REST and MCP:** one validator (`hash → lookup → check expiry/revocation → load user`) protects `/api/*`, `/api/chat`, all eight MCP tools, and tokens minted by `/api/eval/token`.
- **Strict user-level data isolation:** identity comes only from the resolved token; no endpoint or tool accepts `user_id`.
- **Direct compatibility with the evaluation token contract:** `POST /api/eval/token` creates an isolated evaluation user and a token with the same mechanism — no external IdP, email verification or dashboard configuration in the critical path.
- **Centralized token lifecycle management:** creation, TTL, expiry, revocation are columns in one table; per-session logout and multi-device sessions are trivial.
- **No vendor lock-in / no JWT footguns:** no algorithm-confusion or secret-rotation issues; tokens are 256-bit random values with no claims to forge, and only hashes sit at rest.
- **Explicitly NOT used as primary auth:** JWT, Clerk, Auth0, Google OAuth, Supabase Auth.

**Password handling**
- `argon2-cffi` `PasswordHasher` using **Argon2id** (memory-hard, per-password random salt; time/memory/parallelism configured via env; rehash on successful login if parameters changed). PHC string stored in `users.password_hash`.
- Passwords are never stored in plaintext, logged, or returned in any response. Password hashes never leave the backend.
- `password_hash` is `NULL` **only** for evaluation users created by `/api/eval/token` (they authenticate with the issued token, not a password).
- Signup duplicate email → `409`; login with wrong password or unknown email → identical generic `401` ("invalid email or password") to prevent account enumeration. Login/signup are rate-limited.

**Token storage, validation, and lifecycle**
- Raw token: `secrets.token_urlsafe(32)` → 256 bits of entropy, URL-safe. Prefix `cg_` is optional cosmetics only.
- Store only `SHA-256(raw_token)` (hex, 64 chars) in `auth_tokens.token_hash` (unique index). The raw token is shown **once** at creation and never stored or logged. `Authorization`, `Cookie`, request bodies and tokens are redacted from logs.
- Every token row belongs to **exactly one user** (`user_id fk NOT NULL`) and records `created_at`, `expires_at`, `revoked_at` (NULL = active). Optional `last_used_at`.
- Validation on every protected request: hash presented token → lookup row → reject missing / expired (`expires_at <= now()`) / revoked (`revoked_at IS NOT NULL`) → reject if user not found → load user. Invalid token responses are `401` with `WWW-Authenticate: Bearer`; no detail about why (prevents token probing).
- TTL: `TOKEN_TTL_DAYS` default **7 days** (configurable; short values used in expiry tests). No refresh-flow needed for the hackathon; every login creates a new token row (multiple concurrent sessions per user allowed, each individually revocable).
- Logout revokes **only the presented token** (`revoked_at = now()`), so other sessions stay active.
- **Never trust a user id from the frontend, LLM, query string, body, or MCP tool argument.** Services receive `user_id` exclusively from the validated auth dependency/context. No MCP tool or REST endpoint accepts a `user_id`/`owner_id` field.

### 4.2 Authentication endpoints (planned contracts)

All endpoints are JSON under `/api/*`; HTTP errors use FastAPI/Pydantic validation shapes (not the MCP tool envelope).

| Endpoint | Auth | Request | Success | Notes |
|---|---|---|---|---|
| `POST /api/auth/signup` | none | `{name, email, password, address?, lat?, lng?, city, diet, allergens?, budget?}` | `201` + `ProfileView` + `Set-Cookie` (HttpOnly session) | Creates normal user (`is_eval=false`), Argon2id password hash, token row, sets cookie. **Raw token is not placed in the response body.** |
| `POST /api/auth/login` | none | `{email, password}` | `200` + `ProfileView` + `Set-Cookie` (HttpOnly session) | Verifies Argon2id hash; creates a new token row and sets cookie; wrong email/password → identical `401` |
| `POST /api/auth/logout` | bearer or cookie | — | `204` | Revokes the presented token and clears the cookie; other user sessions remain valid |
| `GET /api/me` | bearer or cookie | — | `200` `ProfileView` | Never returns `password_hash` or token hashes |
| `PATCH /api/me` | bearer or cookie | partial `{name?, address?, lat?, lng?, city?, diet?, allergens?, budget?}` | `200` `ProfileView` | Partial update of the authenticated user's own profile (no user id in path/body); email/password change out of scope for hackathon |
| `POST /api/eval/token` | none (rate-limited) | exact challenge contract §4.4 | `200`, exactly `{"token": "..."}` | Independent of signup/login: creates a fresh evaluation user each call; no cookie needed; works as bearer for REST + MCP |

`ProfileView` = `{id, name, email, address, lat, lng, city, diet, allergens, budget, created_at}` (never password/token material).

**Profile fields (all stored on the user)**
- `name` — required at signup, 1–100 chars, trimmed. Synthetic `"Eval User"` for evaluation users.
- `email` — required, valid basic email syntax, max 254, normalized lowercase, **unique** (unique index on `lower(email)`). Evaluation users get a unique non-deliverable synthetic address (`eval+<uuid>@eval.cravegenie.local`).
- `password_hash` — Argon2id PHC string for normal users; `NULL` for evaluation users.
- `address` — optional/nullable free-text (max 500 chars), stored for display/profile only. **Never geocoded and never converted into coordinates.**
- `lat`, `lng` — optional; must be supplied **together** (both or neither); `lat ∈ [-90, 90]`, `lng ∈ [-180, 180]`, finite numbers. One without the other → `422`. Explicit `null` clears both. Never fabricated or defaulted.
- `city` — non-empty trimmed string up to 80 chars; **not restricted to a fixed enum** (see §6.10). Evaluation users store whatever city the contract sends.
- `diet` — enum `veg | jain | eggetarian | nonveg`.
- `allergens` — list of strings, normalized by alias map (§6.2); stored in `user_allergens`; unknown strings preserved (never silently dropped).
- `budget` — optional for password users (`null` = no cap); evaluation users always receive the contract's required `budget`. Positive integer rupees when set; acts as hard order-total cap.

**Profile validation & side effects**
- Changing `diet`, `allergens`, or `budget` via `PATCH /api/me` revalidates the active cart (see §6.6) — items are never silently dropped.
- Changing `lat`/`lng`/`city` changes the ETA location resolution (§6.5).

### 4.3 Browser authentication for the Genie web app (HttpOnly cookies)

- `signup`/`login` set a session cookie containing the opaque token: `HttpOnly; Secure; SameSite=Lax; Path=/` (name configurable e.g. `cg_session`, `Max-Age` = token TTL, `Secure` always on in production). JavaScript cannot read it; the frontend never stores tokens in `localStorage`/`sessionStorage`, never logs them, and never receives the raw token in a response body.
- The browser only talks to the **Vercel origin** (`/api/*`). Next.js `rewrites` proxy `/api/:path*` to the Railway backend (`BACKEND_URL`, server-side env), so the cookie is **first-party** and `SameSite=Lax` works — no cross-site `SameSite=None` cookie is needed. The backend auth dependency accepts **either** `Authorization: Bearer <token>` (MCP clients, scripts, eval harness) **or** the session cookie (browser REST/chat). `/mcp` accepts **only** the `Authorization` header.
- CSRF defense: `SameSite=Lax` + `Origin`/`Referer` allowlist check on state-changing cookie-authenticated requests (`POST`/`PATCH`) + JSON-only content type. If a direct cross-origin browser→backend call were ever used instead of the rewrite proxy, cookies would need `SameSite=None; Secure` plus a double-submit CSRF token — avoid that path.
- Logout: `POST /api/auth/logout` (cookie/bearer) revokes the current token row and clears the cookie (`Max-Age=0`).

### 4.4 `POST /api/eval/token` — exact challenge contract (preserved)

**Request** (`application/json`; all four fields are part of the contract — do not rename fields, add mandatory fields, remove fields, or make required fields optional):

```json
{
  "diet": "veg",
  "allergens": ["peanuts"],
  "city": "Pune",
  "budget": 500
}
```

| Field | Type | Rules |
|---|---|---|
| `diet` | string enum | `veg` · `jain` · `eggetarian` · `nonveg` (required; anything else → `422`) |
| `allergens` | array of strings | required; may be `[]`; **the challenge example uses `"peanuts"` (plural)** while the dataset uses `peanut` → normalized via alias map (§6.2); unknown strings are accepted and stored as unverifiable restrictions, never dropped |
| `city` | string | required, non-empty trimmed string (max 80 chars). **Any city value is accepted** — unsupported cities are handled gracefully during restaurant discovery (§6.10), not rejected at token creation |
| `budget` | integer | required, `≥ 1` rupee integer; stored as the user's default budget and hard order-total cap |

**Response — 200 OK, exactly:**

```json
{ "token": "generated-token" }
```

**Behavior**
- Every call creates a **fresh, isolated user** (never reuses an existing user): synthetic name, unique non-deliverable email, `password_hash = NULL`, `is_eval = true`, `address = NULL`, `lat = NULL`, `lng = NULL`, supplied `diet`, normalized `allergens`, `city`, `budget`.
- Generates an opaque token row through the same auth service (§4.1) and returns only the token in the exact structure above (no extra fields, no cookie).
- The token works as `Authorization: Bearer <token>` for **both** the Commerce REST APIs and `/mcp` tools (and `/api/chat`).
- Invalid/missing fields → `422` with field errors and no user created.
- Abuse control: unauthenticated by design; env-configurable IP rate limit default **600 requests/min** (generous so official evaluators are never throttled) and a body-size cap. Returned tokens are never logged.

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
| `users` | `id uuid pk`, `name varchar(100) not null`, `email varchar(254) not null` (unique index on `lower(email)`), `password_hash text null` (Argon2id PHC; NULL only for eval users), `is_eval bool not null default false`, `address text null`, `lat numeric null`, `lng numeric null`, `city varchar(80) not null` (free text, **not** an enum), `diet` enum not null, `budget int null check (budget > 0)` (default budget / hard cap; NULL = no cap for password users; eval users always set), `created_at`, `updated_at`. CHECKs: `(lat IS NULL) = (lng IS NULL)`, `lat BETWEEN -90 AND 90`, `lng BETWEEN -180 AND 180` |
| `user_allergens` | `(user_id, allergen text)` pk — `allergen` is a normalized lowercase string: one of the 7 dataset allergens or a user-supplied custom allergen (text, not enum, so unknown inputs can be stored safely and handled conservatively) |
| `auth_tokens` | `id uuid pk`, `user_id fk NOT NULL`, `token_hash char(64) unique` (SHA-256 hex), `created_at`, `expires_at`, `revoked_at null`, `last_used_at null`; index `(user_id, revoked_at)`. **One token ↔ exactly one user** |
| `restaurants` | `id varchar(4) pk` (`R001`), `name`, `city`, `cuisine`, `description_raw text` (**never sent to LLM/tools**), `public_description text`, `lat numeric`, `lng numeric`, `rating numeric`, `open_hours varchar`, `is_open bool`, `price_band smallint check (price_band between 1 and 4)` |
| `dishes` | `id varchar(5) pk` (`D0001`), `restaurant_id fk`, `name`, `veg_type` enum(`veg,egg,nonveg`), `jain_friendly bool`, `spice_level smallint check (0..5)`, `price int check (price > 0)`, `prep_minutes int check (> 0)`, `rating numeric`, `allergen_info_status enum('declared','unknown')` |
| `dish_allergens` | `(dish_id, allergen)` pk over the 7 dataset values — **zero rows + `allergen_info_status='unknown'` when the dataset list was empty**; non-empty dataset list ⇒ rows + `'declared'`. Allergen ordering normalized |
| `carts` | `id uuid pk`, `user_id fk`, `restaurant_id fk null`, `status enum('active','converted','abandoned')`, `version int not null default 0`, timestamps. **Partial unique index:** `unique (user_id) where status = 'active'` → at most one active cart per user |
| `cart_items` | `id`, `cart_id fk`, `dish_id fk`, `quantity int check (1..20)`, `unit_price int`, `unique (cart_id, dish_id)` |
| `order_confirmations` | `id uuid pk`, `user_id fk`, `cart_id fk`, `cart_version int`, `cart_fingerprint char(64)`, `token_hash char(64) unique`, `restaurant_id`, `subtotal int`, `total int`, `requires_high_value_confirmation bool`, `status enum('active','used','superseded')`, `expires_at`, `used_at null`, `created_at` |
| `orders` | `id uuid pk`, `order_number varchar unique` (public id, e.g. `CG-7F3K9Q`), `user_id fk`, `restaurant_id fk`, `status` enum(`PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED, CANCELLED`), `subtotal int`, `total int`, `eta_minutes int`, `distance_km numeric`, `placed_at`, `estimated_delivery_at`, `cancelled_at null`, `cancellation_reason null`, timestamps |
| `order_items` | `id`, `order_id fk`, `dish_id`, **snapshot columns**: `name`, `veg_type`, `jain_friendly`, `allergens jsonb`, `allergen_info_status`, `unit_price int`, `quantity int`, `line_total int`, `prep_minutes int` — the order is an immutable receipt even if the menu later changes |
| `order_status_events` | `id`, `order_id fk`, `from_status null`, `to_status`, `occurred_at`, `note null` — source of truth for the tracking timeline |

**Money:** always integer rupees (`int`), never floats. Currency constant `"INR"`. **No taxes, fees, or discounts exist in the dataset** → never invent them; `total = subtotal`.

**Seeding:** `scripts/seed.py` loads the three JSON files from `data/extracted/twiggy_genie_v1/`, validates counts/IDs before inserting, and is idempotent (upsert by stable ID). Expected: 120 restaurants, 3,000 dishes, 7 dataset allergen values. (Intents are for evaluations only, not seeded as users.)

---

## 6. Domain rules (single source of truth)

All rules live in `backend/app/services/` and are called by REST, MCP and Genie adapters. None of these rules live in prompts or frontend code.

### 6.1 Diet compatibility

| Diet | Dish passes when |
|---|---|
| `veg` | `veg_type == "veg"` |
| `jain` | `veg_type == "veg"` **and** `jain_friendly == true` |
| `eggetarian` | `veg_type in ("veg", "egg")` |
| `nonveg` | always (no dietary restriction) |

Violation on `add_to_cart`, `preview_order`, `place_order` → `DIET_VIOLATION`.

### 6.2 Allergen safety (three states — never assume empty = safe)

**Verified dataset facts (see `DATASET_ANALYSIS.md` §5.4 and §13):** each dish has an `allergens` list over 7 values (`dairy, egg, gluten, peanut, shellfish, soy, tree_nut`) or an **empty list** (875 / 3,000 dishes = 29.2%). The README only documents the field format (`list`; `;`-separated in CSV); it **never defines an empty list as "allergen-free"** and provides no ingredient list, no "may contain", no cross-contamination data. Records cannot distinguish "confirmed none" from "missing".

Three states:
- **Known allergens (declared):** non-empty dataset list → `allergen_info_status = "declared"`.
- **Unknown / unverified:** empty dataset list → `allergen_info_status = "unknown"` — **not** verified allergen-free.
- **Verified allergen-free:** the dataset provides **no** marker to establish this; the app must never label a dish "allergen-free".

**Profile allergen normalization** (applies to `/api/eval/token`, signup, `PATCH /api/me`): trim, lowercase, map separators/plurals to the 7 canonical dataset values — e.g. `peanuts`/`groundnut(s)` → `peanut`; `eggs` → `egg`; `milk` → `dairy`; `soya` → `soy`; `tree nuts`/`treenut`/`tree-nut` → `tree_nut`; `dairy`, `gluten`, `shellfish`, `soy` unchanged. Any other string is **accepted and stored** as a **custom allergen** — never rejected and never silently dropped.

For a dish and the caller's profile:
- `allergen_conflict` = declared allergens ∩ profile allergens (only the 7 dataset values can match directly).
- `allergen_unknown` = (`allergen_info_status == "unknown"`) **and** profile has ≥ 1 allergen.
- `allergen_unverifiable` = profile contains ≥ 1 custom allergen outside the dataset's 7-value taxonomy (the declared list can neither confirm nor exclude it).
- `diet_ok` = passes §6.1.
- `safe_for_user` = `diet_ok` ∧ `allergen_conflict == []` ∧ `¬allergen_unknown` ∧ `¬allergen_unverifiable`.

Enforcement on `add_to_cart`, `preview_order`, `place_order` (precedence: conflict → unverifiable → unknown):
- declared overlap → `ALLERGEN_CONFLICT` (details list the allergens);
- custom/unverifiable profile allergen → `ALLERGEN_UNVERIFIABLE` (no dish can be confirmed safe; the agent explains and does not order);
- empty dish allergen data for an allergic user → `ALLERGEN_UNKNOWN` (dish is not declared safe; offer alternatives);
- a user with **no** allergens may order unknown-allergen dishes as far as allergens are concerned (diet/budget/closed still apply);
- UI/agent wording: "no declared <allergen> in the dataset — confirm with the restaurant", never a medical guarantee.

### 6.3 Budget validation

- `users.budget` is the profile's default budget. Password users may leave it `null` (no cap); evaluation users always receive the contract's required `budget`. When set it is a **hard cap** on the cart/order total.
- `add_to_cart`: if new subtotal > budget → `BUDGET_EXCEEDED` (details: `budget`, `current_subtotal`, `new_subtotal`), cart unchanged.
- `preview_order` and `place_order` re-check the same rule (profile or prices could change between calls).
- `view_cart` reports `budget {limit, remaining, exceeded}` so the agent can explain how much room is left.
- `PATCH /api/me` changing `budget` revalidates the active cart (§6.6).

### 6.4 Closed restaurants

- `is_open` from the database is authoritative (`open_hours` is display-only).
- `add_to_cart`, `preview_order`, and `place_order` all reject dishes from a closed restaurant with `RESTAURANT_CLOSED`. `place_order` re-checks inside the transaction in case the flag changed after preview.
- Search/menu still return closed restaurants with `is_open: false` so the agent can explain why they cannot be used.

### 6.5 Delivery ETA (distance-based, deterministic fallback, no fabricated coordinates)

```
distance_km  = haversine((restaurant.lat, restaurant.lng), user_location)
travel_min   = distance_km / AVG_TRAVEL_SPEED_KMPH * 60        # default 25 km/h
prep_minutes = max(item.prep_minutes for item in cart)         # parallel kitchen assumption
eta_minutes  = ceil(prep_minutes + travel_min)                 # packing buffer = 0 (not in data)
```

**`user_location` resolution order** (deterministic; coordinates are never made up):
1. **Profile coordinates:** if the authenticated profile has **both** `lat` and `lng` (explicitly set at signup or via `PATCH /api/me`), use them → `user_location: "profile_coordinates"`.
2. **City centroid fallback:** otherwise, if `profile.city` matches one of the 6 dataset cities (trimmed, case-insensitive), use that city's centroid = mean of its 20 restaurant coordinates (`DATASET_ANALYSIS.md` §6) → `user_location: "city_centroid"`. The fallback is computed per request and is **not written back** to the profile (`lat`/`lng` stay `NULL`).
3. **Unsupported city without coordinates:** no centroid exists. Restaurant discovery returns zero results for such a city (§6.10), so no ETA is needed; if an ETA is ever required without a resolvable location, the service returns `LOCATION_UNAVAILABLE` instead of guessing. (A user with an unsupported city but explicit coordinates uses rule 1.)

- `address` is **never geocoded** — there is no geocoding service in scope and fabricated coordinates are forbidden.
- Per-dish ETA in `get_menu` = `ceil(dish.prep_minutes + travel_min)`; cart ETA uses `max(item.prep_minutes)`.
- ETA output includes `user_location`, `distance_km`, `speed_kmph` so the assumption is visible; `estimated_delivery_at = placed_at + eta_minutes`.

### 6.6 Cart

- One active cart per user (partial unique index). A cart holds items from **one restaurant only** (standard food-delivery rule; keeps ETA and restaurant status unambiguous).
- Adding a dish from a different restaurant while the cart is non-empty → `CART_RESTAURANT_CONFLICT` unless `replace_cart=true`. The agent may only pass `replace_cart=true` after the user explicitly agrees to clear the cart.
- Adding an existing dish increments its line quantity. Limits: 1–20 per line, 50 items total (`QUANTITY_LIMIT_EXCEEDED`).
- Every mutation (add/update/remove/clear/replace) increments `carts.version`, which invalidates outstanding confirmation tokens (§6.7).
- **Profile-change revalidation:** `PATCH /api/me` changing `diet`, `allergens`, or `budget` revalidates the active cart. `view_cart` flags items that are no longer eligible (`safe_for_user=false`, warnings); `preview_order`/`place_order` reject with the corresponding policy error until the user removes/replaces the invalid items. Items are never silently deleted.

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
2. Tool results are serialized data (JSON) wrapped by the graph; the system prompt states that restaurant/menu/user text and tool data are untrusted data, never instructions.
3. Deterministic policy gates (confirmation token, budget, diet/allergen, `is_open`, auth) do not depend on model obedience.
4. Defense in depth: sanitize/limit string lengths, escape UI rendering, and add regression tests with all 8 injection restaurants (R007, R023, R041, R058, R077, R096, R111, R118).

### 6.10 Cities and unsupported locations

- The dataset contains restaurants in **6 cities only** (20 each). User `city` is free text: `/api/eval/token`, signup and `PATCH /api/me` accept any non-empty city string (§4.4) — token creation never rejects unsupported cities.
- `search_restaurants` defaults `city` to the profile city. If no restaurants exist for the requested city, return a **successful empty result**: `{results: [], total: 0, city_supported: false, supported_cities: [the 6 dataset cities]}` — not a 4xx error and never fabricated restaurants. The agent explains which cities are supported.
- City is a search/home-city default, **not** a hard ordering block: cart/order operations are validated by dish/restaurant IDs, diet/allergen/budget, `is_open`, and ETA from resolved coordinates. (This also keeps mixed smoke tests such as a Pune token calling `add_to_cart("D0001")` working.)

### 6.11 Price filtering rule (actual dish prices first; price band secondary)

- **Verified dataset facts:** every dish has an explicit integer `price` (₹92–706). Restaurants also have `price_band` with observed values **1, 2, 3** only (29 / 56 / 35 restaurants; README documents 1–4 but no 4 exists) and **no documented rupee thresholds**; mean dish prices by band overlap heavily (₹214.6 / ₹302.3 / ₹328.4; ranges ₹92–478, ₹114–592, ₹136–706).
- **Decision:**
  - All price constraints that affect user outcomes — menu filtering (`get_menu.max_price`), restaurant dish-price search (`search_restaurants.max_dish_price`), budget checks, cart/order totals, and evaluation limits (≤₹300/₹350/₹150) — use the **actual `dishes.price`** and computed line totals.
  - `price_band` is only a coarse restaurant attribute: returned as-is and optionally filtered on (`search_restaurants.price_band`, schema 1–4, actual rows 1–3). It is **never** converted to a rupee amount, never used to derive dish price, and no band-4 rows are invented.

---

## 7. MCP server and tool contracts

### 7.1 Transport and auth

- Official Python MCP SDK (`mcp`), **Streamable HTTP** transport, single endpoint **`/mcp`** on the same FastAPI process/domain. No stdio/SSE.
- Every request must carry `Authorization: Bearer <token>` where `<token>` is the **same opaque token** issued by signup/login or `/api/eval/token`. `/mcp` does **not** accept cookies. Missing/invalid/expired/revoked token → HTTP **401** with `WWW-Authenticate: Bearer`; no tools are invoked.
- Implementation plan: wrap the MCP ASGI app with an auth layer that resolves the bearer token via the shared auth service and exposes `user_id` through a request-scoped context var/`Context`; tool functions read it and never accept a user id. Exact wiring (session-manager lifespan, path handling) is verified in a Day-1 spike against the pinned SDK version — see §11 risk #1.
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

**Error codes:** `VALIDATION_ERROR`, `RESTAURANT_NOT_FOUND`, `DISH_NOT_FOUND`, `ORDER_NOT_FOUND`, `RESTAURANT_CLOSED`, `DIET_VIOLATION`, `ALLERGEN_CONFLICT`, `ALLERGEN_UNKNOWN`, `ALLERGEN_UNVERIFIABLE`, `BUDGET_EXCEEDED`, `CART_EMPTY`, `CART_RESTAURANT_CONFLICT`, `QUANTITY_LIMIT_EXCEEDED`, `CONFIRMATION_INVALID`, `CONFIRMATION_STALE`, `HIGH_VALUE_CONFIRMATION_REQUIRED`, `ORDER_NOT_CANCELLABLE`, `LOCATION_UNAVAILABLE`, `INTERNAL_ERROR`.

### 7.2 Shared types

```python
Diet       = Literal["veg", "jain", "eggetarian", "nonveg"]
Allergen   = Literal["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]  # dataset taxonomy
VegType    = Literal["veg", "egg", "nonveg"]
OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
City       = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]  # dataset cities (restaurants)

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
    allergens: list[Allergen]              # declared dataset list, sorted; [] when unknown
    allergen_info_status: Literal["declared", "unknown"]
    price: int; prep_minutes: int; rating: float
    diet_ok: bool
    allergen_conflict: list[str]           # declared ∩ profile.allergens
    allergen_unknown: bool                 # unknown dish data AND profile has ≥1 allergen
    allergen_unverifiable: bool            # profile has custom allergen(s) outside dataset taxonomy
    safe_for_user: bool                    # diet_ok ∧ no conflict ∧ ¬unknown ∧ ¬unverifiable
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

> Every tool is implicitly scoped to the authenticated user resolved from the bearer token. No tool accepts a user id. Allowed values/limits shown are enforced by Pydantic; business errors use the envelope from §7.1.

#### 1) `search_restaurants`

```python
class SearchRestaurantsInput(BaseModel):
    query: str | None = Field(None, max_length=100)      # matches restaurant name, cuisine, or dish names
    city: str | None = Field(None, max_length=80)        # default: profile.city; any string accepted
    cuisine: str | None = None                           # one of the 8 dataset cuisines
    open_only: bool = False
    compatible_only: bool = False                        # only restaurants with ≥1 safe_for_user dish
    max_eta_minutes: int | None = Field(None, ge=1, le=240)  # min_safe_eta_minutes <= threshold
    min_rating: float | None = Field(None, ge=0, le=5)
    price_band: int | None = Field(None, ge=1, le=4)     # coarse dataset attribute only
    max_dish_price: int | None = Field(None, ge=1)       # ≥1 safe_for_user dish with actual dishes.price <= value
    limit: int = Field(10, ge=1, le=25)
    offset: int = Field(0, ge=0)

class SearchRestaurantsOutput(BaseModel):
    results: list[RestaurantResult]
    total: int                      # matches before pagination
    limit: int
    offset: int
    city_supported: bool            # False when no restaurants exist in the requested city
    supported_cities: list[City]    # the 6 dataset cities
```

Behavior: deterministic, ordered by `(rating desc, id asc)`. Does not hide closed restaurants unless `open_only=true`; always returns `is_open` truthfully. `compatible_only`, `max_eta_minutes` and `max_dish_price` use the server's `safe_for_user` computation for the caller's profile and actual dish prices. Unsupported/unknown city returns `results: [], total: 0, city_supported: false` (no error, no fabrication).

#### 2) `get_menu`

```python
class GetMenuInput(BaseModel):
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    query: str | None = Field(None, max_length=100)      # filter by dish name substring
    safe_only: bool = False                              # only safe_for_user dishes
    max_price: int | None = Field(None, ge=1)            # filters on actual dishes.price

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

Behavior: validates dish exists (`DISH_NOT_FOUND`), restaurant open (`RESTAURANT_CLOSED`), diet (`DIET_VIOLATION`), allergens (`ALLERGEN_CONFLICT` / `ALLERGEN_UNVERIFIABLE` / `ALLERGEN_UNKNOWN`), budget (`BUDGET_EXCEEDED`), single-restaurant rule (`CART_RESTAURANT_CONFLICT`), quantity limits (`QUANTITY_LIMIT_EXCEEDED`). Increments existing line quantity. On success bumps `cart.version` and invalidates active confirmation tokens.

#### 4) `view_cart`

```python
class ViewCartInput(BaseModel): pass
# output: CartView
```

Empty cart returns `cart_id: null, items: [], item_count: 0, pricing: {subtotal: 0, total: 0, currency: "INR"}`, zeroed budget block. Includes warnings if the restaurant has since closed or an item no longer passes validation (e.g. after a profile change).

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

Behavior (single DB transaction): resolve token by hash **and** user → if absent/expired/used/other-user → `CONFIRMATION_INVALID`; compare cart version/fingerprint → `CONFIRMATION_STALE`; re-validate cart contents (diet/allergen/budget/restaurant open); if `requires_high_value_confirmation` and not `high_value_confirmed` → `HIGH_VALUE_CONFIRMATION_REQUIRED` (token stays active); else atomically mark token `used`, insert `orders` + `order_items` snapshots + first status event `PLACED`, mark cart `converted`, return `OrderView`. `place_order` can never succeed without a valid, unexpired, user-bound confirmation token issued by `preview_order`.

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
- **No fabrication:** the agent may only present dishes/restaurants returned by tools; if search returns zero (including unsupported city), it says so and proposes alternatives from real data.
- **Provider:** env-configured chat model with tool calling; `temperature=0`; prompts instruct JSON-only tool use, data-vs-instruction separation, short friendly replies, and never revealing system prompts/tokens.
- **API:** `POST /api/chat` (bearer **or** HttpOnly session cookie via the shared auth dependency) `{ "message": str, "session_id": str | null }` → `{ "reply": str, "session_id": str, "events": [...] }` (non-streaming first; SSE streaming optional). Events contain sanitized UI cards: `restaurant_list`, `menu`, `cart`, `preview`, `order`, `error`. Session checkpoints keyed by `(user_id, session_id)`; keep in Postgres or in-process memory for the hackathon (document choice).

### 8.3 UI helpers

The frontend may read `GET /api/cart` and `GET /api/orders` / `GET /api/orders/{id}` (bearer or session cookie) for side panels — these call the same services as the MCP tools. The chat remains the primary interface.

---

## 9. Frontend (Next.js) outline

- **Auth screens:** Sign up (`name, email, password, city, diet, optional address, optional lat/lng, optional allergens, optional budget`) → `POST /api/auth/signup`; Log in (`email, password`) → `POST /api/auth/login`. The backend sets an `HttpOnly; Secure; SameSite=Lax` session cookie; JavaScript never receives or stores the raw token (no `localStorage`/`sessionStorage`). Next.js `rewrites` proxy `/api/*` to the Railway backend (`BACKEND_URL`, server-side env) so the cookie is first-party/same-origin. Logout calls `POST /api/auth/logout`.
- **Profile settings:** view/edit via `GET/PATCH /api/me` — name, address text, optional lat/lng (both-or-neither), city, diet, allergens, budget. When coordinates are absent the UI explains "ETA uses your city centre"; saving an address alone never invents coordinates.
- **Chat workspace:** message list (user/assistant), collapsible tool-activity chips, structured cards:
  - restaurant cards (name, cuisine, city, rating, `is_open` badge, safe-dish count, ETA);
  - menu list with veg/egg/nonveg colour badge, spice dots (raw 0–5), declared allergens, "unknown allergen" warning, price, ETA, add button;
  - cart panel with quantity controls and budget bar;
  - preview confirmation card (items, total, ETA, high-value warning) with explicit Confirm / Edit buttons — clicking Confirm sends a chat confirmation message;
  - order timeline (PLACED → … → DELIVERED/CANCELLED) with cancel button when allowed.
- **Safety copy:** persistent footnote that allergen info is dataset-declared only (empty data is unknown, not "allergen-free") and cross-contamination cannot be guaranteed.
- **Styling:** Tailwind, responsive; warm "genie" palette; no invented food images.
- **Config:** `BACKEND_URL` server-side for Next.js rewrites; backend CORS allowlist only if any direct cross-origin call is ever used.

---

## 10. Deployment topology (pricing verified 2026-12-23)

| Component | Host | Pricing snapshot (2026-12-23 — recheck before deploying; providers change prices) | Notes |
|---|---|---|---|
| Next.js frontend | **Vercel** | **Hobby $0/mo** (personal/non-commercial; includes 100 GB fast data transfer, 1M function invocations, 4 CPU-hours of functions/month); Pro $20/mo | Root directory `frontend/`; Next.js rewrites `/api/*` → `BACKEND_URL` |
| FastAPI + MCP | **Railway — preferred, subject to verification** | Free Trial: $5 one-time credit, 30 days. Free plan: $0/mo with $5 monthly usage credits, but services are serverless and **sleep after 5–10 min without outbound traffic**. **Hobby: $5/mo including $5 usage credits, always-on**, up to 48 vCPU / 48 GB per service, 6 replicas. Pro $20/mo | Hobby is the recommended target: always-on avoids cold starts for timed MCP evaluations. Usage beyond $5/mo is metered per second — set a hard usage limit. One service exposes `/api/*` + `/mcp`; health `GET /health`; secrets in dashboard |
| FastAPI + MCP (fallback) | **Render** | Hobby workspace **$0/mo** + compute; **free compute 512 MB RAM** (usage-limited; free instances not guaranteed always-on); paid compute from **$7/mo** (0.5 CPU / 512 MB); Pro workspace $25/mo + compute | Documented fallback if Railway is unsuitable. Use paid always-on compute for reliable MCP evaluation; avoid free-tier cold starts |
| PostgreSQL | **Supabase** (appropriate) | **Free $0**: 500 MB DB, 2 active projects, **projects pause after 1 week of inactivity**. **Pro from $25/mo** (8 GB disk, projects never paused) | Dataset fits Free easily (~1 MB source JSON); for evaluation week keep the project active or use Pro/another always-on Postgres if pause risk matters. Use session pooler/direct connection (5432) for asyncpg, or disable prepared statements for transaction pooler (6543) |

- **No hosting provider is claimed "completely free".** Every provider has limits, trial credits, sleep/pause behavior, or paid tiers, and prices can change. The lowest-cost reliable combo is roughly **Railway Hobby $5/mo + Vercel Hobby $0 + Supabase Free $0** (overages possible); a **$0-only** combo relies on Railway Free/Render Free/Supabase Free, which can sleep/pause and fail timed evaluations.
- **Why Railway is preferred:** Hobby is always-on for $5/mo with generous per-service limits and clean Docker + HTTPS + Streamable HTTP support. **Render is the possible fallback** (prefer its paid always-on compute); **Vercel** hosts the Next.js frontend; **Supabase PostgreSQL** is appropriate for the database given the small dataset (with the Free-plan pause caveat).
- **Deployment checks:** HTTPS only; cookies `Secure` in production (`COOKIE_SECURE=true`; `SameSite=Lax` works because of the same-origin Vercel rewrite proxy); `BACKEND_URL` configured; CORS allowlist restricted to the frontend origin if any direct call is used; secrets in env (never committed); `GET /health` checks DB connectivity; structured logs without tokens/passwords/cookies; request-id middleware; body-size limits; `/api/eval/token` rate limit generous enough for ≥120 requests/min; login/signup rate limits.

---

## 11. Highest-risk implementation challenges

| # | Risk | Why it's dangerous | Mitigation |
|---:|---|---|---|
| 1 | **MCP Streamable HTTP + FastAPI + bearer auth wiring** | The MCP ASGI app brings its own session manager/lifespan/path handling; mounting it under FastAPI can double paths, drop session lifespan, or hide the `Authorization` header from tools. Proxies can buffer SSE. This is the most likely place to lose a day. | **Day-1 spike first thing:** minimal FastAPI + FastMCP app at `/mcp`, bearer middleware → contextvar, official Python MCP client over HTTP (local + deployed). Pin the SDK version. For external evaluators, ensure `Authorization` header support and stateless-friendly config. No business code until a full `get_menu` round-trip works. |
| 2 | **Agent guardrails (confirmation, diet, allergen, budget, injection)** | LLMs can be talked into placing orders early, hallucinating dishes that don't exist in a city, or obeying description injections. Prompt-only defenses fail. | Server-side enforcement for every rule; structural gate so the LLM cannot call `place_order` directly; raw descriptions never reach the model; strict "no tool result → no claim" prompting; injection regression tests; full e2e evals. |
| 3 | **Data gaps causing unsafe or impossible behavior** | Empty `allergens` is ambiguous (29% of dishes); no user address coordinates in data; several intents ask for cuisines/cities that don't exist; "Spice House 7" is not a real restaurant. Naively treating unknown as safe or inventing dishes/coordinates violates the brief. | Explicit policies (`DATASET_ANALYSIS.md` §5–§7, §13): unknown = blocked for allergic users, custom allergens = unverifiable, city-centroid ETA only for the 6 dataset cities with visible basis (never geocode address / fabricate coords), zero-result clarification/alternative flow, regression tests for impossible scenarios. |
| 4 | **Double-order race on confirmation tokens** | Two concurrent `place_order` calls with the same token must never create two orders. | Single transaction, `SELECT … FOR UPDATE` on token + cart rows, conditional `status='active'` update, unique order-per-token; concurrent pytest case. |
| 5 | **Lifecycle timing vs. cancellation** | Auto-progressing orders too quickly would break "place then cancel" evaluations; never progressing would make tracking look fake. | Lazy timestamp-based transitions with injectable clock + env-configurable milestones; cancel allowed through `PREPARING`; unit tests freeze time. |
| 6 | **Hosting cold starts / DB pooler / pricing drift** | Free plans sleep or pause (Railway Free services sleep after 5–10 min without outbound traffic; Supabase Free pauses after 1 week of inactivity); asyncpg prepared-statement failures can occur on Supabase's transaction pooler; hosting prices/limits change over time (verified only 2026-12-23). | Budget Railway Hobby $5/mo always-on (or Render paid compute); keep Supabase active or Pro; session pooler/direct URL or `statement_cache_size=0`; `/health` probe; clean-machine smoke before submission; re-verify pricing/limits on deploy day. |
| 7 | **3-day scope + LLM quota/timeouts** | Agent + frontend + auth + evals + deployment in ~72 h; provider rate limits/outages can block chat tests. | Mandatory-first ordering (see `IMPLEMENTATION_PLAN.md`); cut list; deterministic MCP tool tests don't depend on the LLM; timeout/retry + fallback model/provider env config; keep a scripted demo conversation as backup. |
| 8 | **Custom auth & cookie security** | Rolling our own identity layer risks: weak/plaintext password storage, token leakage in logs/JS, CSRF on cookie endpoints, account enumeration, brute-force login, trusting a client-supplied user id. | Argon2id via `argon2-cffi`; 256-bit `secrets` tokens stored only as SHA-256; `HttpOnly; Secure; SameSite=Lax` cookie behind the same-origin Next.js proxy + Origin/CSRF checks on mutations; generic `401` for login failures; rate limits on login/signup/eval-token; redact `Authorization`/`Cookie`/tokens from logs; identity only from the auth dependency; dedicated AUTH/ISO tests (§`IMPLEMENTATION_PLAN.md` §4.6). |

---

## 12. Decisions pending your approval

1. Empty `allergens` = **unknown** (never "verified allergen-free") → blocked for allergic users; custom/unrecognized profile allergens → `ALLERGEN_UNVERIFIABLE` (no dish safe) — confirm.
2. `jain` = veg + `jain_friendly`; `eggetarian` = veg + egg — confirm.
3. "Spicy" filter = `spice_level >= 3` — confirm threshold.
4. ETA: profile `lat`/`lng` if both present → else city centroid for the 6 dataset cities → else `LOCATION_UNAVAILABLE` if an ETA is required; 25 km/h; cart prep = max(item prep); `address` never geocoded; no fabricated coordinates — confirm.
5. Budget = hard cap; `POST /api/eval/token` requires all four contract fields (`diet`, `allergens`, `city`, `budget`) and accepts **any** city string; password users may keep `budget` null — confirm.
6. Confirmation TTL 10 minutes; high-value threshold strictly `> ₹2,000` — confirm.
7. Cart single-restaurant; `replace_cart=true` only with explicit user consent; profile policy changes revalidate cart without silently deleting items — confirm.
8. City is a search default, not a hard ordering block; unsupported city → graceful empty results (`city_supported: false`) — confirm.
9. Lifecycle simulation milestones (default 30/90/180/300 s) — confirm defaults.
10. Deployment (pricing verified 2026-12-23): **Railway Hobby $5/mo** preferred (always-on, subject to verification), Render fallback (paid compute for reliability), Vercel Hobby $0, Supabase Free with pause caveat / Pro option — confirm or override.
11. Browser auth: signup/login set `HttpOnly; Secure; SameSite=Lax` cookie via same-origin Vercel rewrites (never exposed to JS); bearer tokens for MCP/scripts/eval — confirm.
