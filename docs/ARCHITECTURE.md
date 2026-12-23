# CraveGenie — System Architecture

> **Status:** Phase 1 design — final architecture review complete, awaiting approval. Nothing in `backend/` or `frontend/` has been implemented yet.
> **Companion docs:** `docs/DATASET_ANALYSIS.md` (verified data facts), `docs/IMPLEMENTATION_PLAN.md` (3-day plan + tests), `AGENTS.md` (rules for AI coding agents).
> **Pricing verification date:** 2026-12-23 (official AWS Amplify documentation + provider pricing pages; providers change pricing/limits — recheck on deploy day).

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
| Frontend | **Next.js (App Router) + TypeScript + Tailwind CSS** | File-based routing, one framework for UI + server-side rewrites, deploys to **AWS Amplify Hosting** (Next.js SSR supported: 15.5.15+, 16.2+ recommended). TypeScript catches contract mistakes at compile time. Tailwind makes a clean chat/card UI fast without a design system. |
| Backend | **Python 3.12+ + FastAPI + Pydantic v2** | Async, fast, and Pydantic gives us *typed contracts* with automatic validation and OpenAPI docs. Python is required anyway by the official MCP SDK and LangGraph. Deployed as a **separate always-on service** (never on AWS Amplify Hosting, which has no Python runtime). |
| Database | **PostgreSQL 17 on AWS Amplify Managed PostgreSQL (preferred, subject to §10 verification) + SQLAlchemy 2.0 async (asyncpg) + Alembic** | Relational data with real constraints (FKs, enums, checks, partial unique index for "one active cart per user", unique lower(email)). Transactions + row locks make single-use confirmation tokens safe under concurrency. Amplify provides serverless PostgreSQL 17; direct connections authenticate with a short-lived AWS Sign-In token (no static DB password) over TLS — configure `asyncpg` TLS verification, a small pool, and token refresh (§10.3). **Supabase PostgreSQL remains the documented fallback** (session pooler 5432, or transaction pooler 6543 with `statement_cache_size=0`). Alembic remains our migration tool; its integration with Amplify's `migrations/` pipeline is an approval/verification gate (§10.4). |
| Auth (final) | **Custom Authentication — Opaque Bearer Tokens + Argon2id** | Humans sign up/log in with email + password hashed with **Argon2id** (`argon2-cffi`). Access/session tokens are 256-bit random values from Python `secrets.token_urlsafe(32)`, stored only as **SHA-256 hashes** in PostgreSQL with created/expiry/revocation fields and validated server-side on every protected request. The same validator protects REST, `/mcp` (all 8 tools) and Genie operations. **No JWT, Clerk, Auth0, Google OAuth, Supabase Auth, or Amplify built-in auth** as the primary mechanism. Browser sessions use an `HttpOnly; Secure; SameSite=Lax` cookie; MCP clients use `Authorization: Bearer` (§4). |
| MCP | **Official Python MCP SDK (`mcp`), Streamable HTTP at `/mcp`** | Required by the brief. Streamable HTTP is the current MCP transport (single endpoint, POST/GET, optional SSE streaming), works behind normal hosting proxies, and is compatible with mainstream MCP clients. `/mcp` stays on the separate FastAPI backend — not on Amplify Hosting and not proxied by the frontend. |
| Agent | **LangGraph** (stateful graph) with a typed tool-calling LLM | Multi-turn ordering needs explicit memory of *what is pending confirmation*, *what clarification was asked*, and *which cart version was previewed*. A graph makes those states visible and testable instead of hiding them in a prompt. A plain typed tool loop is the fallback if LangGraph integration eats time (§9). |
| Testing | **Pytest + pytest-asyncio + httpx AsyncClient** + official MCP client | Tests run against the FastAPI ASGI app in-process (fast) plus a small number of live tests against the deployed `/mcp`. |
| Deployment | **AWS Amplify Hosting (frontend) + AWS Amplify Managed PostgreSQL 17 (database) + separate FastAPI/MCP backend on Railway Hobby (preferred) or Render (fallback)** | Official AWS Amplify (Gen 3) docs/pricing verified 2026-12-23 (details in §10; no provider is claimed permanently free): Amplify Basic $0/mo (hosting + serverless PostgreSQL backend, strict allowances, sleep/pause behavior), Pro $20/mo, Pro Plus $45/mo. Amplify Hosting does **not** host the FastAPI/MCP process — it remains a separate always-on service (Railway Hobby $5/mo preferred, unchanged; Render fallback). **Supabase PostgreSQL remains the database fallback.** Recheck availability, pricing, and limits on deploy day. |
| LLM | Provider configured by env var (`LLM_PROVIDER`, `LLM_MODEL`, API key) | Do not hard-code a vendor. Choose one small, fast tool-calling model with reliable structured output at implementation time; `temperature = 0`. |

**Not used as primary auth:** JWT, Clerk, Auth0, Google OAuth, Supabase Auth, Amplify built-in auth. **Amplify's built-in auth and Data API are not used** — only the managed PostgreSQL database; our custom auth remains entirely in FastAPI/PostgreSQL. **Not used elsewhere:** Redis/Celery (no background jobs needed — order progression is computed lazily from timestamps), payments, real delivery dispatch.

---

## 3. System diagram

```
                         ┌──────────────────────────────────────────────┐
                         │  Next.js Genie App (AWS Amplify Hosting)     │
                         │   Browser ⇄ same-origin /api rewrites        │
                         │   HttpOnly · Secure · SameSite=Lax cookie    │
                         └───────────────────┬──────────────────────────┘
                                             │ HTTPS (cookie session; JS never sees token)
                                             ▼
┌────────────────────────────────────────────────────────────────────────────────────┐
│      FastAPI + MCP Server (one process, Railway preferred / Render fallback)       │
│      separate Python service — NOT hosted on AWS Amplify Hosting                   │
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
│  POST /api/chat ──► LangGraph agent ──► tool wrappers ─┐                           │
│  /api/cart, /api/orders (UI helpers) ───────────────────┤                          │
│  /mcp (Streamable HTTP, Authorization: Bearer only) ──► MCP tools ──►┐             │
│                                                                      ▼             │
│             ┌────────────────────────────────────────────────────────────────┐     │
│             │  Domain service layer (single source of truth)                 │     │
│             │  auth/profile · catalog · cart · pricing/ETA · confirmations   │     │
│             │  orders/lifecycle · diet · allergens · budget                  │     │
│             └───────────────────────────┬────────────────────────────────────┘     │
└─────────────────────────────────────────┼──────────────────────────────────────────┘
                                          │ SQLAlchemy async (asyncpg) over TLS
                                          │ short-lived IAM-auth token (no static password)
                                          ▼
                            ┌────────────────────────────────────────────┐
                            │  PostgreSQL 17 (AWS Amplify Managed)       │
                            │  users · auth_tokens · carts · orders ...  │
                            └────────────────────────────────────────────┘
```

**Hosting boundary:** AWS Amplify Hosting serves **only** the Next.js frontend; the FastAPI backend + MCP server at `/mcp` remains a separate always-on Python service (Railway preferred, Render fallback). AWS Amplify Managed PostgreSQL 17 is the preferred database — the backend connects directly over TLS with short-lived IAM-authenticated tokens (§10.3). Amplify's built-in auth and Data API are unused.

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
│   │   ├── db.py                 # async engine, session factory, DB token provider (§10.3)
│   │   ├── models/               # SQLAlchemy tables
│   │   ├── schemas/              # Pydantic request/response + tool contracts
│   │   ├── services/             # auth, profile, catalog, cart, pricing, confirmations, orders
│   │   ├── api/                  # auth, eval_token, chat, me, cart, orders, health
│   │   ├── mcp_server/           # server, auth middleware, tool registrations
│   │   └── agent/                # LangGraph graph, state, prompts, model config
│   ├── scripts/seed.py           # loads data JSON into PostgreSQL (Amplify token-auth or DATABASE_URL)
│   ├── migrations/               # Alembic
│   └── tests/
├── frontend/                     # Next.js App Router + TS + Tailwind (AWS Amplify Hosting app root)
└── evaluations/                  # e2e harness, cases, reports
```

> **Amplify app root:** the AWS Amplify Gen 3 app config (`amplify.jsonc`, and Amplify's `migrations/` folder if that pipeline is chosen for schema) belongs at the Amplify app root (`frontend/`); Alembic remains in `backend/migrations/`. Keeping one migration authority is an approval/verification gate (§10.4).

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
- **Explicitly NOT used as primary auth:** JWT, Clerk, Auth0, Google OAuth, Supabase Auth, Amplify built-in auth. (Amplify's managed PostgreSQL database is used; Amplify's built-in auth and Data API are not.)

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
- The browser only talks to the **AWS Amplify Hosting origin** (`/api/*`). Next.js `rewrites` in `next.config` (applied at the Amplify edge) proxy `/api/:path*` to the separate FastAPI backend (`BACKEND_URL`, server-side env on the Amplify app), so the cookie is **first-party** and `SameSite=Lax` works — no cross-site `SameSite=None` cookie is needed. The FastAPI backend stays a separate service (Railway preferred / Render fallback), **not** hosted on Amplify Hosting. The backend auth dependency accepts **either** `Authorization: Bearer <token>` (MCP clients, scripts, eval harness) **or** the session cookie (browser REST/chat). `/mcp` is a direct backend endpoint and accepts **only** the `Authorization` header (never proxied through the frontend).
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

- **Auth screens:** Sign up (`name, email, password, city, diet, optional address, optional lat/lng, optional allergens, optional budget`) → `POST /api/auth/signup`; Log in (`email, password`) → `POST /api/auth/login`. The backend sets an `HttpOnly; Secure; SameSite=Lax` session cookie; JavaScript never receives or stores the raw token (no `localStorage`/`sessionStorage`). Next.js `rewrites` (applied at the AWS Amplify Hosting edge) proxy `/api/*` to the separate FastAPI backend (`BACKEND_URL`, server-side env) so the cookie is first-party/same-origin. Logout calls `POST /api/auth/logout`.
- **Profile settings:** view/edit via `GET/PATCH /api/me` — name, address text, optional lat/lng (both-or-neither), city, diet, allergens, budget. When coordinates are absent the UI explains "ETA uses your city centre"; saving an address alone never invents coordinates.
- **Chat workspace:** message list (user/assistant), collapsible tool-activity chips, structured cards:
  - restaurant cards (name, cuisine, city, rating, `is_open` badge, safe-dish count, ETA);
  - menu list with veg/egg/nonveg colour badge, spice dots (raw 0–5), declared allergens, "unknown allergen" warning, price, ETA, add button;
  - cart panel with quantity controls and budget bar;
  - preview confirmation card (items, total, ETA, high-value warning) with explicit Confirm / Edit buttons — clicking Confirm sends a chat confirmation message;
  - order timeline (PLACED → … → DELIVERED/CANCELLED) with cancel button when allowed.
- **Safety copy:** persistent footnote that allergen info is dataset-declared only (empty data is unknown, not "allergen-free") and cross-contamination cannot be guaranteed.
- **Styling:** Tailwind, responsive; warm "genie" palette; no invented food images.
- **Config:** `BACKEND_URL` set as a server-side env var on the AWS Amplify Hosting frontend (plain, non-`NEXT_PUBLIC_` variable) for Next.js rewrites; no AWS credentials or DB tokens in frontend env/bundle. Backend CORS allowlist only if any direct cross-origin call is ever used.

---

## 10. Deployment topology, AWS Amplify limits, and production configuration

> **Verified 2026-12-23 against official AWS documentation:** AWS Amplify pricing page (`aws.amazon.com/amplify/pricing/`) and the AWS Amplify (Gen 3) User Guide pages *Pricing and spend limits*, *Capacity*, *Database*, *Connect to your database*, *Tables and migrations*, *Seed your database*, *PostgreSQL differences*, *Quotas for AWS Amplify*, *SSR supported features*, *Next.js*, *Environment variables*, and *Manage secrets*. AWS pricing/limits/features change — **recheck availability, pricing, and quotas on deploy day**.

### 10.1 Preferred topology (revised decision)

| Component | Where it runs | Notes |
|---|---|---|
| Next.js Genie web app | **AWS Amplify Hosting** (Amplify Gen 3) | App root `frontend/`; Next.js SSR via Amplify's adapter; `next.config` `rewrites()` proxy `/api/:path*` → `BACKEND_URL` at the Amplify edge so the browser stays same-origin. |
| FastAPI + MCP server | **Separate always-on Python service — Railway Hobby preferred ($5/mo), Render fallback (paid always-on compute)** | Existing backend-host preference unchanged, subject to re-verification. One process serves `/api/*` + `/mcp` (Streamable HTTP). **Not hosted on AWS Amplify Hosting** (Amplify's hosting compute runs Node.js SSR only; no Python runtime). `/mcp` is a direct backend endpoint, never proxied by the frontend. |
| Database | **AWS Amplify Managed PostgreSQL 17** (the serverless PostgreSQL database included with an Amplify Gen 3 backend) — preferred, subject to §10.3–§10.4 verification | PostgreSQL 17, one isolated database per backend branch. We use only its PostgreSQL protocol endpoint; **Amplify's built-in auth and Data API are unused**. Direct login is `amplify_admin` (bypasses RLS); our service layer enforces user isolation. |
| Database fallback | **Supabase PostgreSQL** | Documented fallback if Amplify PostgreSQL's availability, IAM-token access, migration integration, or pricing/limits prove unsuitable. Supabase Free $0 (500 MB DB) pauses projects after 1 week of inactivity; Pro from $25/mo. Asyncpg uses session/direct connection (5432) or transaction pooler (6543) with `statement_cache_size=0`. |
| Frontend fallback | **Vercel** (previous choice) | Emergency fallback only if Amplify Hosting proves unsuitable; re-verify plans/pricing before use. |

- **Hard boundary:** AWS Amplify Hosting does **not** host our FastAPI application or MCP server. The FastAPI backend stays a separate always-on service (Railway preferred / Render fallback) exposing `/api/*` and `/mcp`; MCP clients call it directly with `Authorization: Bearer`.
- **Other host snapshots (unchanged; recheck on deploy day):** Railway Free/Trial exist but services sleep after 5–10 min without outbound traffic; **Hobby $5/mo includes $5 usage credits and runs always-on** (up to 48 vCPU / 48 GB per service, 6 replicas; usage beyond credits is metered per second — set a hard usage limit; Pro $20/mo). Render fallback: paid always-on compute from $7/mo; free compute is 512 MB RAM and not guaranteed always-on.
- **No provider is claimed "completely free".** Indicative baseline: Amplify Basic $0/mo + Railway Hobby $5/mo ≈ **$5/mo**, plus LLM API usage. Amplify Pro would add $20/mo ($45/mo Pro Plus). External AWS resources (Route 53 custom domains, CloudWatch Logs beyond its free tier, connected S3/Bedrock resources, premium WAF rules) are billed separately. Amplify Basic has strict limits and pause/stop behavior (§10.2); budget for an upgrade if they interfere.
- **Why Amplify:** managed PostgreSQL 17 without server sizing (dataset source JSON is <1 MB) and Next.js hosting with edge rewrites keeps the first-party cookie model intact. **Why the backend stays separate:** Amplify cannot run FastAPI/MCP, and a separate always-on process preserves the single-process REST + `/mcp` + LangGraph design and shared service layer.

### 10.2 AWS Amplify plans and verified limitations (2026-12-23)

One plan covers hosting + backend per AWS account. Official plan allowances/limits:

| Allowance / limit | Basic | Pro | Pro Plus |
|---|---|---|---|
| Price (USD/month) | **$0** | **$20** | **$45** |
| Apps / environments per app / backends / concurrent backend branches | 25 / 2 / 2 / 10 | 50 / 5 / 10 / 40 | 100 / 10 / 20 / 60 |
| Hosting compute duration (SSR, middleware, image optimization **and builds** — shared) | 5 vCPU-hours | 100 vCPU-hours | 150 vCPU-hours |
| Hosting compute memory (shared) | 400 GB-hours | 1,000 GB-hours | 1,500 GB-hours |
| CDN requests / data transfer | 1M / 100 GB | 1M / 1 TB | 10M / 50 TB |
| Backend compute | **100 BCU-hours per backend** (not shared) | 300 BCU-hours (shared) | 600 BCU-hours (shared) |
| Database storage | up to 2 GB-months/account; up to 1 GB-month/branch | 10 GB-months | 20 GB-months |
| Database auto-scaling ceiling | **1 BCU** | 4 BCUs | 16 BCUs |
| Point-in-time recovery | none | 7 days | 14 days |
| VPC connectivity / gradual deployment / OIDC | no | yes | yes |
| Overage (off by default) | **not available** | optional, capped (max cap $300/mo); rates: compute memory $0.0159/GB-hr, active CPU $0.12/vCPU-hr, backend capacity $0.10/BCU-hr, DB storage $0.125/GB-month | same rates |

- **Basic sleeps vs. pauses (critical).** The backend (database + auth + data API) **sleeps after 5 minutes without traffic** and wakes in seconds; compute is not metered while asleep, and sleep is **not** a pause. On Basic, Amplify **pauses the entire backend (all branches; data kept)** when: (a) no branch is used for **7 days**, (b) the monthly **100 BCU-hours** per backend are exhausted, or (c) any branch reaches **1 GiB storage** (paid plans cap each branch at 10 GiB before pausing). A request does **not** wake a paused backend and deployments stop; run `aws amplifygen3 backend resume --app <app>` and wait a few minutes for `READY`. Resume is refused while over storage or out of BCU-hours until storage is reduced, the plan is upgraded, or the allowance resets. Storage is still metered while paused. Check status and resume before evaluations/demos; consider Pro if pauses or cold starts are unacceptable.
- **Exceeding other Basic allowances.** Exhausting hosting compute duration/memory **pauses server-side compute** and blocks new builds/apps until the allowance resets. Exceeding **CDN requests (1M) or data transfer (100 GB)** **stops serving the website** until the next billing cycle reset or a plan upgrade (overage cannot be enabled on Basic). A traffic spike can consume compute allowances even when delivery allowances remain.
- **Not covered by the plan:** connected AWS resources (S3, Bedrock, etc.), Route 53, CloudWatch Logs (Amplify ships logs there; limited free tier, billed beyond), WAF resources outside the plan/premium rule groups, and LLM provider usage.
- **Basic restrictions:** an AWS Organization can have at most 10 Basic plans; AWS may limit/prevent use for abuse; new AWS accounts may start with lower starting quotas (apps, deployments, build time, backends, branches); 1 concurrent deployment; no custom web ACLs/firewall custom rules (base DDoS protection + managed firewall rules are included); no VPC connectivity; no gradual deployment; no OIDC; no PITR.
- **SSR/runtime limits:** Next.js **15.5.15+** supported (**16.2+ recommended**; older versions fail the adapter build; before 16.2, middleware must use the edge runtime). Server code runs on **Node.js 24**; SSR memory 2,048 MB/invocation; SSR timeout 60 s, middleware 10 s; request body 6 MB; compute package 512 MB; env vars max 4 KB total per environment; edge runtime for routes not supported; build timeout 1 hour. SSR and Amplify backends exist in only **9 Regions**: N. Virginia, Ohio, Oregon, Mumbai, Sydney, Tokyo, Ireland, London, Stockholm — choose one of these for the app/database and place the external FastAPI host nearby if possible.
- **Amplify Hosting behavior we rely on:** Amplify supports Next.js SSR, streaming, redirects, rewrites, custom headers, and image optimization; it reads `redirects()`, `rewrites()`, and `headers()` from `next.config` and applies them at the edge (rules with unsupported header names/conditions can fail the build). No ISR/streaming requirement for our app; the UI stays thin and all business logic stays in FastAPI.

### 10.3 PostgreSQL connection requirements (Amplify Managed PostgreSQL)

- **Isolated PostgreSQL 17 per backend branch.** `production` and `preview` are separate environments/branches; pushing Git branches can create more branches. A new branch has the schema and **no rows or users**; deployments never copy data between branches. Seed each target branch with `scripts/seed.py`.
- **No static DB password; `DATABASE_URL` is not the production credential.** Direct clients (psql, ORMs, server code) authenticate using an **AWS Sign-In token as the PostgreSQL password**. Get connection details with `aws amplifygen3 db connect --print --env production` (host, port, database, user `amplify_admin`) and a token with `aws amplifygen3 db token`. A token can open new connections for up to **1 hour**; an already-open session stays valid up to 1 hour after connecting. A token works on every branch the AWS identity can connect to — treat it like a password: never log, commit, put in `.env`, or place in reports. Build the connection at runtime and refresh the token before expiry.
- **IAM permissions for the FastAPI backend:** the AWS principal that mints tokens needs `signin:CreateOAuth2Token`, `amplifygen3:Connect`, and `amplifygen3:GetBranch` scoped to the backend branch (least privilege). `AWS_REGION` must be the Amplify app's Region for SigV4. The FastAPI host (Railway/Render) holds AWS credentials in its secret store — prefer a host IAM role/OIDC if available, otherwise a dedicated scoped IAM user key pair that is rotated. On Amplify Hosting itself, `AWS_REGION`, `AWS_ACCESS_KEY_ID`, and `AWS_SECRET_ACCESS_KEY` are reserved names and cannot be set; the frontend never receives AWS credentials.
- **TLS:** psql/GUI direct clients use `sslmode=verify-full sslrootcert=system` (needs libpq 16+). `asyncpg` does not use libpq: configure TLS with full certificate and hostname verification against system CA roots — never disable verification.
- **Python connector gap (unresolved — Day-1 spike):** AWS documents a Node/TypeScript helper (`@aws-amplifygen3/db-js`) and the `aws amplifygen3` CLI, **not a Python helper**. Before relying on Amplify PostgreSQL, the Day-1 spike must prove Python + SQLAlchemy/asyncpg can mint/refresh the Sign-In token (e.g., a SigV4-signed AWS Sign-In request in Python, or wrapping the documented `aws amplifygen3 db token` command), connect over TLS, run Alembic/queries, and refresh under load. If this is unreliable, use the Supabase PostgreSQL fallback.
- **Role and restrictions:** direct logins use `amplify_admin`, which owns the tables and **bypasses RLS** — application queries must still be scoped by the validated `user_id` (already required). Logins are not superusers: `create role` fails, `alter system`/superuser-only settings fail, reserved schemas (`amplify`, `auth`, `extensions`, `storage`, `realtime`, etc.) cannot be created/modified, and `auth` is managed by Amplify. Our custom tables stay in `public` (`users`, `auth_tokens`, etc.) and are unrelated to Amplify's `auth."user"` (Amplify Auth is not used).
- **Connections, pool, timeouts:** per-branch database max connections: **150 at 1 BCU** (367 at 2, 800 at 4, 1,666 at 8, 1,956 at 10+); new direct connections are limited to **20/s per branch** (burst 100) and **200/s per account** (burst 400). Start with a small SQLAlchemy pool (`DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`), refresh tokens before 1 h (`DB_TOKEN_REFRESH_SECONDS=2700`), and recycle pooled connections below token expiry (`DB_POOL_RECYCLE_SECONDS=1800`). Direct-session defaults: `statement_timeout` 30 min and `idle_in_transaction_session_timeout` 10 min — keep transactions short and never wait on LLM/user input inside a transaction. Keep one backend process unless pool math is rechecked.
- **Cold starts:** the database sleeps after 5 minutes without traffic and wakes in seconds; the first request after idle may be slower. `/health` should ping the DB with a short timeout and tolerate wake-up; eval clients may retry once. **Do not run a 24/7 keep-warm loop on Basic** — continuous traffic can exhaust the 100 BCU-hour allowance and pause the backend. Accept wake latency or upgrade to Pro if unacceptable.

### 10.4 Migrations, seeding, and Alembic integration (unresolved gate)

- **SQLAlchemy 2.0 async + Alembic stays.** Alembic revisions stay in `backend/migrations/`; `scripts/seed.py` remains the idempotent JSON loader with dataset validation (120 restaurants, 3,000 dishes, 9 closed IDs, etc.) — never seed from anything except `data/extracted/twiggy_genie_v1/*.json`.
- **Amplify's own pipeline:** Amplify deployments apply new SQL files in the app root's `migrations/` folder to the branch database before building the site — each file in its own transaction, recorded by name + checksum in `amplify.migrations`. Deployments never run ORM push or `seed.sql`; SQL run over a direct connection changes data immediately and is not recorded as an Amplify migration; rolling back the website does not roll back the database. `aws amplifygen3 local migration create --description "..."` creates an Amplify SQL migration; `aws amplifygen3 deploy --env ...` applies pending migrations, and `aws amplifygen3 migration list --env production` shows status.
- **Pick exactly one schema authority (never let both apply DDL):**
  1. **Recommended candidate — Alembic owns schema:** run `alembic upgrade head` against Amplify PG from the FastAPI release/operator pipeline using the IAM-token connection; keep the Amplify app-root `migrations/` empty so Amplify deployments never apply DDL. Verify on Day 1 that an empty migrations folder is valid and that Amplify does not reset externally applied schema.
  2. **Alternative — Amplify `migrations/` owns deployment-time schema:** put the SQL there and keep equivalent Alembic revisions in sync for local/test databases (verify parity in CI). Avoids external migration execution but duplicates files.
  If neither is reliable, use Supabase PostgreSQL, where Alembic runs directly via `DATABASE_URL`.
- **Seeding:** after migrations, run `python scripts/seed.py` against the target branch with the IAM-token connection (or `DATABASE_URL` for local/fallback); verify counts and spot checks from `DATASET_ANALYSIS.md` including §13. New branches start empty, so every test/eval branch must be seeded.

### 10.5 Frontend hosting, API proxy, and auth cookies

- Amplify Gen 3 detects Next.js and uses its adapter (`amplify.jsonc`, output `.amplify`); app root is `frontend/`. Configure `BACKEND_URL` as a plain server-side variable per Amplify environment, e.g. `aws amplifygen3 var set BACKEND_URL <https://backend-host> --env production` (next deploy picks it up; all env vars in an environment share a 4 KB limit).
- Next.js `rewrites()` in `next.config` are read and applied at the Amplify edge, proxying `/api/:path*` → `${BACKEND_URL}/api/:path*`. The browser sees only the Amplify origin, so the session cookie stays first-party (`HttpOnly; Secure; SameSite=Lax; Path=/`, host-only — no `Domain` for the backend host). **Verify in the M2 spike** that the rewrite forwards `Cookie` and returns `Set-Cookie` unchanged. `/mcp` is not proxied; MCP clients call the backend directly.
- **Amplify env/secrets:** all variables are KMS-encrypted; secrets set via `aws amplifygen3 var set KEY --secret --env production` cannot be read back. Never give a secret a `NEXT_PUBLIC_*`, `VITE_*`, or `PUBLIC_*` name (those are embedded in browser JS). The frontend needs no secrets today (only non-secret `BACKEND_URL`); never put AWS credentials, DB tokens, or LLM keys in the frontend. Preview environments have their own origins and env values — never use live credentials there.
- **CORS:** same-origin rewrites avoid CORS. If a direct cross-origin call is ever added, set `CORS_ORIGINS` to the exact Amplify origin and keep the allowlist strict. Keep server-side work light (SSR timeout 60 s, request body 6 MB); business logic stays in FastAPI.

### 10.6 Environment variables and secrets management

The full variable list is in `IMPLEMENTATION_PLAN.md` §6. Ownership summary:

| Host | Variables | Secrets |
|---|---|---|
| AWS Amplify Hosting (frontend) | `BACKEND_URL` (per environment; plain, server-side, not `NEXT_PUBLIC_`) | none currently; any future frontend secret via `aws amplifygen3 var set KEY --secret --env production` (KMS-encrypted, unreadable back) |
| FastAPI backend (Railway/Render) | `AMPLIFY_DB_BRANCH_ARN`, `AMPLIFY_DB_HOST/PORT/NAME/USER`, `AWS_REGION`, `DB_TOKEN_REFRESH_SECONDS`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE_SECONDS`, plus existing app vars (cookie, TTL, milestones, rate limits, CORS, LLM config); `DATABASE_URL` only for local/test/Supabase fallback | **AWS credentials** for token minting (host IAM role/OIDC preferred, else `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`, optional `AWS_SESSION_TOKEN`), `LLM_API_KEY`; stored in the backend host secret store. The DB token itself is minted at runtime and never stored in env. |

- **Secrets rules:** never commit `.env`, AWS keys, LLM keys, bearer/confirmation tokens, DB tokens, or credentialed connection URIs; keep env files git-ignored. Keep preview and production secrets separate. Redact `Authorization`, `Cookie`, `Set-Cookie`, passwords, and DB tokens from logs, error messages, and reports; disable SQL echo in production. Rotate any leaked credential/token immediately. Scope the IAM principal that mints DB tokens to the three required actions, ideally resource-scoped to the branch.
- **Local development/fallback:** use a git-ignored `backend/.env` with `DATABASE_URL` pointing at local PostgreSQL or the Supabase fallback; for Amplify work use `aws amplifygen3 local ...` or a dedicated dev branch. Never test against production data.

### 10.7 Production configuration and deployment checklist

1. **Before demo/eval:** confirm the Amplify backend is `READY` (not paused; run `aws amplifygen3 backend resume --app <app>` if needed and wait) and the database is reachable; check Amplify usage (BCU-hours, storage, SSR compute, CDN requests/data transfer) against Basic limits; re-verify AWS, Railway/Render, and LLM pricing/limits/availability on deploy day.
2. **Migrations + seed:** apply schema through the single chosen migration authority; run the idempotent JSON seed; verify counts, closed IDs, 875 unknown-allergen dishes, and that only `public_description` is exposed (raw descriptions never leave the server).
3. **Auth/cookie:** `COOKIE_SECURE=true`; signup/login cookies `HttpOnly; Secure; SameSite=Lax; Path=/` through the Amplify rewrite; no raw tokens in JS, response bodies, or logs; `/mcp` bearer-only; evaluation-token contract unchanged with a generous rate limit (≥120 req/min); login/signup rate limits enabled.
4. **Connectivity/security:** HTTPS only; `CORS_ORIGINS` restricted to the Amplify origin only if direct cross-origin calls exist; `GET /health` includes a fast DB check without exposing secrets; request-id logging; body-size limits; token/password/cookie redaction; one FastAPI process exposes both `/api/*` and `/mcp`; clean-machine smoke from a fresh terminal before submission.
5. **Fallbacks:** if the Amplify DB connector, migrations, or Basic limits block us, switch `DATABASE_URL` to Supabase PostgreSQL, rerun Alembic + seed (backend code otherwise unchanged), and keep the frontend on Amplify Hosting. If Amplify Hosting itself is unsuitable, fall back to Vercel for the frontend. The backend stays on Railway Hobby (preferred) or Render paid compute.

### 10.8 Unresolved decisions / verification gates (approval or Day-1 spike)

1. **Python IAM-token connector for Amplify PostgreSQL:** no official Python helper is documented (Node/TS helper + CLI only). The spike must prove native Python SigV4 token minting/refresh + TLS + asyncpg/SQLAlchemy; otherwise choose the Supabase PostgreSQL fallback.
2. **Single migration authority:** Alembic against Amplify PG with an empty Amplify `migrations/` folder (recommended candidate) vs Amplify-applied SQL mirrored in Alembic — verify empty-migrations behavior and that Amplify does not reset externally managed schema.
3. **Amplify plan and Region:** Basic $0 (5-min sleep, 7-day/100-BCU-hour/1-GiB pauses, 1 BCU ceiling, no PITR/VPC/custom firewall) vs Pro $20/mo (more compute, 7-day PITR, VPC, optional overage); choose one of the 9 supported Regions.
4. **FastAPI/MCP host:** Railway Hobby $5/mo preferred remains unchanged — confirm or override (Render fallback). Amplify Hosting cannot run FastAPI or `/mcp`; if AWS-only backend hosting is later required, that needs a separate Python compute choice and pricing check.
5. **Amplify Hosting + account verification:** verify in the Day-1/M2 spikes that Next.js rewrites at the Amplify edge preserve `Cookie`/`Set-Cookie` for our app, that Next.js ≥16.2 (or ≥15.5.15) builds with the adapter, and that the Gen 3 Basic plan + managed PostgreSQL backend is available to the AWS account in the chosen Region.

---

## 11. Highest-risk implementation challenges

| # | Risk | Why it's dangerous | Mitigation |
|---:|---|---|---|
| 1 | **MCP Streamable HTTP + FastAPI + bearer auth wiring** | The MCP ASGI app brings its own session manager/lifespan/path handling; mounting it under FastAPI can double paths, drop session lifespan, or hide the `Authorization` header from tools. Proxies can buffer SSE. This is the most likely place to lose a day. | **Day-1 spike first thing:** minimal FastAPI + FastMCP app at `/mcp`, bearer middleware → contextvar, official Python MCP client over HTTP (local + deployed). Pin the SDK version. For external evaluators, ensure `Authorization` header support and stateless-friendly config. No business code until a full `get_menu` round-trip works. |
| 2 | **Agent guardrails (confirmation, diet, allergen, budget, injection)** | LLMs can be talked into placing orders early, hallucinating dishes that don't exist in a city, or obeying description injections. Prompt-only defenses fail. | Server-side enforcement for every rule; structural gate so the LLM cannot call `place_order` directly; raw descriptions never reach the model; strict "no tool result → no claim" prompting; injection regression tests; full e2e evals. |
| 3 | **Data gaps causing unsafe or impossible behavior** | Empty `allergens` is ambiguous (29% of dishes); no user address coordinates in data; several intents ask for cuisines/cities that don't exist; "Spice House 7" is not a real restaurant. Naively treating unknown as safe or inventing dishes/coordinates violates the brief. | Explicit policies (`DATASET_ANALYSIS.md` §5–§7, §13): unknown = blocked for allergic users, custom allergens = unverifiable, city-centroid ETA only for the 6 dataset cities with visible basis (never geocode address / fabricate coords), zero-result clarification/alternative flow, regression tests for impossible scenarios. |
| 4 | **Double-order race on confirmation tokens** | Two concurrent `place_order` calls with the same token must never create two orders. | Single transaction, `SELECT … FOR UPDATE` on token + cart rows, conditional `status='active'` update, unique order-per-token; concurrent pytest case. |
| 5 | **Lifecycle timing vs. cancellation** | Auto-progressing orders too quickly would break "place then cancel" evaluations; never progressing would make tracking look fake. | Lazy timestamp-based transitions with injectable clock + env-configurable milestones; cancel allowed through `PREPARING`; unit tests freeze time. |
| 6 | **AWS Amplify PostgreSQL: IAM-token connector, Basic pauses/cold starts, migration authority, pricing drift** | DB auth needs a short-lived (≤1 h) AWS Sign-In token minted with AWS credentials; AWS documents only a Node/TS helper, not Python. Basic backend sleeps after 5 min idle (wakes in seconds) and **pauses all branches** after 7 days inactivity, 100 BCU-hours, or 1 GiB branch storage — a request does not wake a pause; direct sessions have 30-min statement / 10-min idle-in-transaction timeouts; Amplify's `migrations/` pipeline can conflict with Alembic; provider prices/limits change (verified 2026-12-23). | Day-1 spike proves Python token mint/refresh + TLS + asyncpg/SQLAlchemy + Alembic + seeding against Amplify PG before building on it; pick one migration authority (§10.4); small pool + recycle below token TTL; tolerate wake-up cold starts; check status and run `aws amplifygen3 backend resume` before evals; no 24/7 keep-warm loop on Basic; monitor BCU/storage/compute usage; use Supabase PostgreSQL fallback (standard Alembic/`DATABASE_URL`) or Amplify Pro if limits interfere; re-verify on deploy day. |
| 7 | **3-day scope + LLM quota/timeouts** | Agent + frontend + auth + evals + deployment in ~72 h; provider rate limits/outages can block chat tests. | Mandatory-first ordering (see `IMPLEMENTATION_PLAN.md`); cut list; deterministic MCP tool tests don't depend on the LLM; timeout/retry + fallback model/provider env config; keep a scripted demo conversation as backup. |
| 8 | **Custom auth & cookie security** | Rolling our own identity layer risks: weak/plaintext password storage, token leakage in logs/JS, CSRF on cookie endpoints, account enumeration, brute-force login, trusting a client-supplied user id. | Argon2id via `argon2-cffi`; 256-bit `secrets` tokens stored only as SHA-256; `HttpOnly; Secure; SameSite=Lax` cookie behind the same-origin Next.js proxy + Origin/CSRF checks on mutations; generic `401` for login failures; rate limits on login/signup/eval-token; redact `Authorization`/`Cookie`/tokens from logs; identity only from the auth dependency; dedicated AUTH/ISO tests (§`IMPLEMENTATION_PLAN.md` §4.6). |
| 9 | **AWS Amplify Hosting: rewrite/cookie passthrough, SSR limits, Basic compute allowances** | Amplify Hosting runs Node.js 24 SSR only (not FastAPI/MCP), requires Next.js 15.5.15+ (16.2+ recommended), caps SSR at 60 s / 6 MB request / 2,048 MB memory, env vars at 4 KB; Basic has 5 vCPU-h + 400 GB-h compute shared with builds, 1M CDN requests / 100 GB transfer; compute exhaustion pauses server-side compute/builds and delivery exhaustion stops the site until reset; rewrites are applied at the edge and must preserve cookies for first-party session auth. | M2 spike verifies `/api/*` rewrite through Amplify Hosting preserves `Cookie`/`Set-Cookie`; keep Next.js a thin UI and all business logic in FastAPI; set `BACKEND_URL` server-side per environment; keep FastAPI + `/mcp` on Railway/Render direct URL; monitor Amplify usage; fall back to Vercel frontend if Amplify Hosting is unsuitable; re-verify limits/pricing on deploy day. |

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
10. Deployment (pricing verified 2026-12-23): **AWS Amplify Hosting** preferred for the Next.js frontend and **AWS Amplify Managed PostgreSQL 17** preferred for the database (Amplify Basic $0/mo, Pro $20/mo if limits require), with FastAPI + `/mcp` remaining a **separate** always-on service on **Railway Hobby $5/mo** (preferred, unchanged) or Render fallback; **Supabase PostgreSQL** remains the database fallback if Amplify DB/connector/migrations/limits are unsuitable — confirm or override.
11. Browser auth: signup/login set `HttpOnly; Secure; SameSite=Lax` cookie via same-origin AWS Amplify Hosting Next.js rewrites (never exposed to JS); bearer tokens for MCP/scripts/eval — confirm.

> **AWS integration gates:** unresolved AWS integration decisions (Python IAM-token connector, Alembic vs. Amplify migrations, Basic vs. Pro/Region, backend host, Amplify cookie passthrough) are detailed in §10.8 and must be cleared by approval or the Day-1/M2 spikes before relying on them.
