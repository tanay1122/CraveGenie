# CraveGenie — System Architecture

> **Implementation status (verified 2026-12-26):** implemented and tested locally — backend `pytest -q` **201 passed**, end-to-end evaluations **69/69 (100%)** against a local backend (`http://127.0.0.1:8001`, report generated `2026-12-26T11:02:27Z`, $0.0000 LLM cost), and frontend checks (`npx tsc --noEmit`, `npm run lint`, `npm run build`) pass. **Not deployed yet:** no production URL, `amplify.jsonc`, Dockerfile, or CI config is committed; live AWS Amplify/PostgreSQL connectivity is unverified.
> **Companion docs:** [`README.md`](../README.md) (local setup, test login, testing/evaluation results, AI usage log), `docs/DATASET_ANALYSIS.md` (verified data facts), `docs/IMPLEMENTATION_PLAN.md` (planning/history), `AGENTS.md` (rules for AI coding agents).
> **Pricing verification date:** 2026-12-23 (official AWS Amplify documentation + provider pricing pages; providers change pricing/limits — recheck on deploy day). See §13 for the verification snapshot and known gaps.

---

## 1. What we are building

**CraveGenie** — *Your Cravings. One Intelligent Genie.* — order food from any AI assistant over **MCP**.

Three deliverables in **one repository**, one **modular monolith** deployment:

1. **Commerce API + custom auth** — FastAPI service: normal-user signup/login/logout, profiles with optional address/coordinates, catalog, cart, order preview/confirmation, orders, cancellation, preferences/reorder, and the evaluation-token endpoint. Custom authentication uses **Argon2id** password hashing and **opaque 256-bit bearer tokens** stored as SHA-256 hashes (SQLite for local dev/tests; PostgreSQL planned for production).
2. **Remote MCP server** — official Python MCP SDK, **Streamable HTTP at `/mcp`**, exactly the 8 mandatory tools, per-user bearer-token authentication using the *same* token validator as the REST API.
3. **Genie web app** — Next.js conversational UI that authenticates with an `HttpOnly; Secure; SameSite=Lax` cookie session and calls the *same* commerce services through a deterministic LangGraph agent (no external LLM calls in the current implementation).

**Golden rule:** there is exactly **one implementation** of every business rule (auth, diet, allergens, budget, closed restaurants, ETA, confirmation tokens, order lifecycle, preferences/reorder). Pure rules live in `backend/app/rules.py`; database-backed rules live in `backend/app/services/`. The Genie agent, the REST API, and MCP tools are thin adapters over the same service layer. A rule enforced in only one adapter is a bug.

**Current implementation snapshot (what actually exists in this repository):**

- `backend/app/` is one FastAPI process (`main.py`) serving REST under `/api/*`, health endpoints (`/health`, `/health/ready`, `/ready`), and the raw ASGI `/mcp` endpoint. Models are in `models.py`, shared Pydantic contracts in `schemas.py`, settings in `config.py`, DB engine/token handling in `db.py`, and the process runtime/clock in `runtime.py`.
- Services are in `services/`: `auth`, `catalog`, `cart`, `orders`, `preferences`, and `agent`. There is no separate `agent/` package; the deterministic LangGraph planner lives in `services/agent.py`. `LLM_PROVIDER`, `LLM_MODEL`, and `LLM_API_KEY` are reserved settings and are **not wired** into the agent.
- `backend/migrations/versions/0001_initial_schema.py` is the single Alembic revision; `backend/scripts/seed.py` validates and idempotently seeds the JSON dataset. Local SQLite is the default; PostgreSQL/Amplify connectivity is planned and unverified.
- `frontend/` is a Next.js 16.5.3 App Router app calling only same-origin `/api/*`, rewritten server-side to `BACKEND_URL`. `evaluations/` holds the 69-case end-to-end runner and reports (`latest.md`, `latest.json`).
- **Not yet present:** deployment configuration (`amplify.jsonc`, Dockerfile, Procfile, CI), production URLs, external LLM integration, payments/real dispatch/notifications, optional MCP helper tools (§7.4), and committed frontend automated tests. See §13.

### Why a modular monolith (beginner-friendly)

A **monolith** is one deployable backend process. **Modular** means the code is split into clean modules (`auth`, `catalog`, `cart`, `orders`, `preferences`, `mcp_server`, `agent`) with explicit interfaces, so each module could be extracted later.

For a 3-day hackathon this beats microservices because:
- one deploy, one database, one transaction boundary (consuming a confirmation token and creating an order must happen in **one** ACID transaction — trivial inside one process, painful across services);
- the MCP server, REST API, and Genie agent share authentication and services without network hops or duplicated logic;
- fewer moving parts = fewer failure modes during evaluation;
- in-process chat sessions and rate limiting stay simple (with the single-process trade-offs noted in §2.1).

---

## 2. Technology choices and rationale

| Layer | Choice (as implemented / planned) | Why (beginner-friendly) |
|---|---|---|
| Frontend | **Next.js 16.5.3 (App Router) + React ^19.3.1 + TypeScript ^5.9.3 + Tailwind CSS ^4.3.5 + ESLint ^9.39.5** | File-based routing, one framework for UI + server-side rewrites, planned deploy on **AWS Amplify Hosting**. TypeScript catches contract mistakes at compile time. Tailwind makes a clean chat/card UI fast without a design system. |
| Backend | **Python ≥3.12 + FastAPI (≥0.115) + Pydantic v2 (≥2.7) + pydantic-settings + Uvicorn** | Async, fast, and Pydantic gives *typed contracts* with automatic validation and OpenAPI docs (except the raw `/mcp` route). Python is required by the official MCP SDK and LangGraph. One process serves `/api/*`, health, and `/mcp` locally; production is planned as a separate always-on service (never on AWS Amplify Hosting). |
| Database | **SQLAlchemy 2.0 async + Alembic; SQLite (`aiosqlite`) default locally/tests; PostgreSQL (`asyncpg`) via `DATABASE_URL` or planned AWS Amplify Managed PostgreSQL 17 (`AMPLIFY_DB_*`)** | Relational constraints and indexes (FKs, checks, partial unique index for "one active cart per user", unique `lower(email)`), plus transactions/row locks for single-use confirmation tokens. Local default is zero-setup SQLite (`backend/cravegenie.db`) with WAL/busy-timeout pragmas; production PostgreSQL/Alembic (`0001_initial_schema`) is the planned path. `db.py` contains an `AmplifyTokenProvider` CLI wrapper (`aws amplifygen3 db token`) with token caching/refresh — implemented but **not verified against a live Amplify branch**. Supabase PostgreSQL remains the documented fallback. |
| Auth (final) | **Custom Authentication — Opaque Bearer Tokens + Argon2id** | Humans sign up/log in with email + password hashed with **Argon2id** (`argon2-cffi`). Tokens are 256-bit random values from Python `secrets.token_urlsafe(32)`, stored only as **SHA-256 hex** in `auth_tokens` with created/expiry/revocation fields and validated server-side on every protected request. The same validator protects REST, `/mcp` (all 8 tools) and Genie operations. **No JWT, Clerk, Auth0, Google OAuth, Supabase Auth, or Amplify built-in auth** as the primary mechanism. Browser sessions use an `HttpOnly; Secure; SameSite=Lax` cookie (`cg_session` by default); MCP clients use `Authorization: Bearer` (§4). |
| MCP | **Official Python MCP SDK (`mcp>=1.2,<2`), Streamable HTTP at `/mcp`** | Required by the brief. Streamable HTTP is the current MCP transport and works behind normal hosting proxies. Implementation uses `StreamableHTTPSessionManager` in **stateless, JSON-response mode**, wrapped by a bearer-only raw ASGI auth layer and mounted at exactly `/mcp` (outside OpenAPI, never proxied by the frontend). |
| Agent | **LangGraph (`langgraph>=1.0`) deterministic rule-based planner** | Multi-turn ordering needs explicit state: what is pending confirmation, what clarification was asked, which cart version was previewed. The graph (`prepare → place | finalize`) makes those states visible and testable instead of hiding them in a prompt. The planner is rule-based with **no external LLM calls**; `LLM_*` settings remain reserved for possible future work. |
| Testing | **`pytest` + `pytest-asyncio` backend suite (201 tests); `evaluations/run_evals.py` (69 end-to-end cases over REST/MCP/SSE); frontend `tsc --noEmit` + ESLint + `next build`** | Backend tests run against the FastAPI app in-process with SQLite (fast, isolated). Evaluations exercise a running backend over its public REST, MCP, and SSE contracts. No committed frontend automated test suite or automated browser/E2E UI tests exist yet; frontend verification is type-check, lint, production build, and indirect coverage through backend REST contract tests and evaluations. |
| Deployment | **Planned, not deployed:** AWS Amplify Hosting (frontend, `frontend/` app root) + separate always-on FastAPI/MCP backend on Railway Hobby (preferred) or Render (fallback) + AWS Amplify Managed PostgreSQL 17 (preferred; Supabase fallback) | No production URL, `amplify.jsonc`, Dockerfile, Procfile, or CI config is committed. Pricing/limits snapshot verified 2026-12-23 in §10; recheck on deploy day. Amplify Hosting does **not** host FastAPI/MCP; Amplify PostgreSQL/connector/migration gates remain open (§10.8). No provider is claimed permanently free. |
| LLM | **`LLM_PROVIDER=none` (default); `LLM_MODEL`, `LLM_API_KEY` reserved** | **Not wired into runtime code.** The deterministic LangGraph planner makes no external LLM calls, so chat and evaluations run without any key and at **$0.0000** LLM cost. If a provider is added later, keep `temperature=0` and preserve the server-side deterministic gates. |

**Not used as primary auth:** JWT, Clerk, Auth0, Google OAuth, Supabase Auth, Amplify built-in auth. **Amplify's built-in auth and Data API are not used** — only the database path is planned; custom auth remains entirely in FastAPI. **Not used/implemented:** Redis/Celery background workers (order progression is computed lazily from timestamps), payments/refunds, real delivery dispatch, notifications.

### 2.1 Trade-offs and limitations (current implementation)

- **Deterministic planner vs. an external LLM:** predictable behavior, zero API keys/cost, stable streaming and evaluations. The trade-off is narrower free-form natural-language understanding than a general LLM; intents are handled by deterministic parsing rules. The reserved `LLM_*` settings are not connected to the agent.
- **Opaque DB tokens vs. JWT:** instant server-side revocation and one validator across REST/MCP, at the cost of one DB lookup per authenticated request. No JWT signing keys or claim validation exist.
- **SQLite local default vs. PostgreSQL production:** zero-setup local development/tests and portable SQLAlchemy models. SQLite has different locking/concurrency behavior (and timezone-naive storage normalized to UTC in `db.py`); PostgreSQL/Alembic is implemented in configuration and migrations but has not been verified against a live PostgreSQL/Amplify branch. `AmplifyTokenProvider` shells out to `aws amplifygen3 db token` and requires the AWS CLI + Amplify Gen 3 plugin/credentials in the host environment.
- **Single process with in-memory state:** a modular monolith is simple to run and test, but Genie sessions (`_SESSIONS`), the sliding-window rate limiter, and MCP session management live in process memory. Restarts clear them, and multiple workers/replicas would not share chat history or rate-limit buckets. The documented topology is one always-on backend process.
- **Stateless MCP JSON responses:** every `/mcp` request authenticates independently with `Authorization: Bearer` and returns JSON results; there is no long-lived tool-result SSE session.
- **Lazy simulated lifecycle:** no worker/redis needed and tests can freeze time via the injectable clock. Order progression is simulated demo behavior, not real kitchen/delivery dispatch; status advances only when orders are read/tracked/cancelled/streamed.
- **Rewrite proxy + CSRF/CORS:** the browser talks only to the frontend origin, keeping cookies first-party and invisible to JS. However, cookie-authenticated mutations still send the frontend `Origin` through the rewrite, so `CORS_ORIGINS` must list the exact frontend origin(s) (including `http://localhost:3000` locally) or those calls return `403 CSRF_REJECTED`. `COOKIE_SECURE=true` is required in production; plain-HTTP curl tests may need a temporary local `COOKIE_SECURE=false`.
- **Out of scope / not present:** payments, refunds, real delivery, notifications, external LLM integration, optional MCP helper tools, production deployment artifacts, and a committed frontend automated test suite.

---

## 3. System diagram (current local topology + planned deployment)

**Current local topology (implemented and verified locally):**

```
                         ┌──────────────────────────────────────────────────────┐
                         │  Next.js 16 Genie App (http://localhost:3000)        │
                         │   Browser ⇄ same-origin /api/* rewrites              │
                         │   HttpOnly · Secure · SameSite=Lax cookie            │
                         └───────────────────┬──────────────────────────────────┘
                                             │ local HTTP (cookie session; JS never sees raw token)
                                             ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│      FastAPI + MCP Server — ONE local process (`uvicorn app.main:app --port 8001`)       │
│                                                                                        │
│  Auth: POST /api/auth/signup · login · logout                                          │
│        GET /api/me · PATCH /api/me · GET /api/me/preferences · POST /api/me/reorder    │
│        POST /api/eval/token                                                            │
│            │                                                                           │
│            ▼                                                                           │
│  Shared auth service (Argon2id passwords; opaque 256-bit tokens; SHA-256 hashes;      │
│  created/expiry/revocation)  ◄── Authorization: Bearer validation ◄── external MCP     │
│            │                                                           clients          │
│            ▼                                                                           │
│  /api/chat, /api/chat/stream (SSE) ──► deterministic LangGraph Genie agent             │
│  /api/catalog/*, /api/cart/*, /api/orders/* (REST/SSE UI helpers) ──┐                  │
│  /mcp (Streamable HTTP, Authorization: Bearer only, 8 tools) ───────┤                  │
│                                                                      ▼                 │
│             ┌───────────────────────────────────────────────────────────────────┐     │
│             │  Domain service layer (single source of truth)                    │     │
│             │  auth/profile · catalog · cart · pricing/ETA · confirmations      │     │
│             │  orders/lifecycle · preferences/reorder · diet · allergens        │     │
│             └───────────────────────────┬───────────────────────────────────────┘     │
└─────────────────────────────────────────┼──────────────────────────────────────────────┘
                                          │ SQLAlchemy 2.0 async (aiosqlite local; asyncpg for PG)
                                          ▼
                    ┌────────────────────────────────────────────┐
                    │  Local SQLite `backend/cravegenie.db`       │
                    │  users · auth_tokens · carts · orders ...   │
                    └────────────────────────────────────────────┘
```

**Planned production topology (NOT deployed yet — no configs or credentials committed):**

```
Browser ──HTTPS──► AWS Amplify Hosting (Next.js app root `frontend/`)
                   │ `/api/:path*` rewrite at the Amplify edge → BACKEND_URL
                   ▼
             Separate always-on FastAPI + MCP service (Railway Hobby preferred / Render fallback)
                   │ SQLAlchemy async over TLS; `aws amplifygen3 db token` short-lived password
                   ▼
             AWS Amplify Managed PostgreSQL 17 (preferred) or Supabase PostgreSQL (fallback)
```

**Hosting boundary (planned):** AWS Amplify Hosting is planned to serve **only** the Next.js frontend; the FastAPI backend + MCP server at `/mcp` stays a separate always-on Python service (Railway preferred, Render fallback). AWS Amplify Managed PostgreSQL 17 is the preferred production database — the backend connects directly over TLS with short-lived IAM-authenticated tokens (§10.3). Amplify's built-in auth and Data API are unused. None of this is deployed or live-verified yet; the second diagram is the target topology only.

**Two doors, one brain:** external MCP clients call the 8 tools at `/mcp` with `Authorization: Bearer <token>`; the Genie browser app holds an HttpOnly cookie and calls `/api/chat`, `/api/chat/stream` and the other `/api/*` helpers; both resolve identity through the **same auth service** and end up calling the **same Python service functions** with the same Pydantic validation and database transaction rules.

### Repository layout (current)

```
CraveGenie/
├── AGENTS.md
├── README.md
├── docs/
│   ├── ARCHITECTURE.md
│   ├── DATASET_ANALYSIS.md
│   └── IMPLEMENTATION_PLAN.md
├── data/extracted/twiggy_genie_v1/   # immutable dataset: *.json, *.csv, README.md, intents.json
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── .env.example                  # documented settings (copy to git-ignored .env)
│   ├── app/
│   │   ├── main.py                   # FastAPI app, middleware, raw /mcp mount, lifespan
│   │   ├── config.py                 # Settings (pydantic-settings, env vars)
│   │   ├── db.py                     # async engine/session factory, SQLite pragmas, AmplifyTokenProvider
│   │   ├── runtime.py                # process runtime (settings, engine, sessionmaker, injectable clock)
│   │   ├── models.py                 # SQLAlchemy tables (single module)
│   │   ├── schemas.py                # Pydantic REST + MCP contracts (single module)
│   │   ├── rules.py                  # pure rules: diet/allergens/ETA/public description
│   │   ├── errors.py                 # AppError + REST/MCP mapping
│   │   ├── security.py               # Argon2id + opaque token/confirmation/order-number helpers
│   │   ├── seed.py                   # dataset validation + idempotent upsert
│   │   ├── api/                      # auth, me, eval_token, catalog, cart, orders, chat, health, deps
│   │   ├── mcp_server/               # server (8 tools, raw ASGI endpoint), context (ContextVar)
│   │   └── services/                 # auth, catalog, cart, orders, preferences, agent
│   ├── migrations/                   # Alembic: env.py, script.py.mako, versions/0001_initial_schema.py
│   ├── scripts/seed.py               # CLI seed — requires tables; validates + upserts JSON dataset
│   └── tests/                        # 14 pytest modules + conftest (201 tests)
├── frontend/                         # Next.js 16.5.3 App Router + React 19 + TS + Tailwind v4
│   ├── next.config.ts                # /api/:path* → ${BACKEND_URL}/api/:path* rewrite
│   ├── .env.example                  # BACKEND_URL=http://localhost:8000
│   ├── app/                          # layout.tsx, page.tsx, offers/, restaurant/[id]/, checkout/, orders/, profile/
│   ├── components/                   # AppFrame, AppProvider, AuthScreen, GeniePanel, HomePage, OffersPage,
│   │                                 # RestaurantPage, CheckoutPage, OrdersPage, ProfilePage, CartDrawer, DishCard,
│   │                                 # RestaurantCard, ReplaceCartDialog, CancelOrderControl, QuantityStepper,
│   │                                 # OrderParts, FoodImage, ui, Icons
│   ├── lib/                          # api.ts, types.ts, format.ts, recent.ts, images.ts, normalize.ts
│   └── public/images/                # local cuisine/dish/hero images (no invented dish photos)
└── evaluations/                      # run_evals.py, intents.py, contracts_*.py, checkutil.py, common.py,
                                      # mcp_helpers.py, reports/latest.{json,md}
```

> **Remote MCP tool subset (implemented):** `/mcp` exposes exactly the 8 mandatory tools (§7.3). The optional helper tools from §7.4 are not exposed; equivalent cart mutation helpers exist only as authenticated REST endpoints for the web UI.

> **Not present in this repo yet (planned deployment items):** `amplify.jsonc`, Amplify-root `migrations/`, `amplify.yml`, Dockerfile, Procfile, CI workflow, deployed production URLs, external LLM provider integration, or committed frontend automated tests. Amplify Gen 3 app config would belong at the Amplify app root (`frontend/`); Alembic stays in `backend/migrations/`. Keeping one migration authority is a deployment gate (§10.4, §10.8).

---

## 4. Authentication and identities

### 4.1 Final decision: custom authentication with opaque bearer tokens (implemented)

CraveGenie exposes both human-facing Commerce APIs and an AI-facing remote MCP server, and the challenge adds an evaluation-token endpoint. We use **one identity mechanism everywhere**: opaque bearer tokens generated with Python `secrets`, stored as SHA-256 hashes (SQLite locally; PostgreSQL planned for production), validated and revoked server-side on every protected request. Passwords for normal users are hashed with **Argon2id**.

**Why this decision (engineering justification)**
- **Immediate server-side revocation:** a JWT stays valid until expiry unless a revocation list is built anyway. An opaque token is a database row; logout sets `revoked_at` and the token is rejected instantly across REST, MCP and the agent.
- **Consistent authentication for REST and MCP:** one validator (`hash → lookup → reject revoked/expired → load user`) protects `/api/*`, `/api/chat`, `/api/chat/stream`, all eight MCP tools, and tokens minted by `/api/eval/token`.
- **Strict user-level data isolation:** identity comes only from the resolved token; no endpoint or tool accepts `user_id`.
- **Direct compatibility with the evaluation token contract:** `POST /api/eval/token` creates an isolated evaluation user and a token with the same mechanism — no external IdP, email verification or dashboard configuration in the critical path.
- **Centralized token lifecycle management:** creation, TTL, expiry, revocation are columns in one table; per-session logout and multi-device sessions are trivial.
- **No vendor lock-in / no JWT footguns:** no algorithm-confusion or secret-rotation issues; tokens are 256-bit random values with no claims to forge, and only hashes sit at rest.
- **Explicitly NOT used as primary auth:** JWT, Clerk, Auth0, Google OAuth, Supabase Auth, Amplify built-in auth. (Amplify's managed PostgreSQL database is planned to be used; Amplify's built-in auth and Data API are not.)

**Password handling (implemented in `security.py` / `services/auth.py`)**
- `argon2-cffi` `PasswordHasher` using **Argon2id** (memory-hard, per-password random salt; time/memory/parallelism configured via `ARGON2_*` env vars). PHC string stored in `users.password_hash`. Current `verify_password` checks the stored PHC string; automatic rehash-on-login is **not** implemented.
- Signup requires a password of 8–128 chars; login accepts the submitted password (1–128 chars) and only succeeds on a matching Argon2id verify. Passwords are never stored in plaintext, logged, or returned in any response. Password hashes never leave the backend.
- `password_hash` is `NULL` **only** for evaluation users created by `/api/eval/token` (they authenticate with the issued token, not a password).
- Signup duplicate email → `409 EMAIL_TAKEN`; login with wrong password or unknown email → identical generic `401 INVALID_CREDENTIALS` ("Invalid email or password") to prevent account enumeration. Login (10/min), signup (5/min) and eval-token (600/min) are rate-limited per client IP by an **in-process sliding-window limiter** (`api/deps.py`); over limit → `429 RATE_LIMITED` with `Retry-After`.

**Token storage, validation, and lifecycle (implemented)**
- Raw token: `secrets.token_urlsafe(32)` → 256 bits of entropy, URL-safe. **No prefix** is added to bearer/session tokens (the `cfm_` prefix is only for confirmation tokens, §6.7).
- Store only `SHA-256(raw_token)` (hex, 64 chars) in `auth_tokens.token_hash` (unique index). The raw token is returned **once** (cookie on signup/login, JSON on `/api/eval/token`) and never stored or logged. `Authorization`, `Cookie`, request bodies and tokens are redacted from logs.
- Every token row belongs to **exactly one user** (`user_id fk NOT NULL`) and records `created_at`, `expires_at`, `revoked_at` (NULL = active), and optional `last_used_at` (column exists; **currently not populated** by the request path).
- Validation on every protected request: hash presented token → lookup row → reject missing / revoked (`revoked_at IS NOT NULL`) / expired (`expires_at <= now()`) → reject if user not found → load user. 401 responses use JSON `{"error": {"code": "UNAUTHORIZED", "message": "Authentication required."}}` with `WWW-Authenticate: Bearer`; no detail about why (prevents token probing).
- TTL: `TOKEN_TTL_DAYS` default **7 days** (configurable; short values used in expiry tests). No refresh-flow needed for the hackathon; every login creates a new token row (multiple concurrent sessions per user allowed, each individually revocable).
- Logout revokes **only the presented token** (`revoked_at = now()`), so other sessions stay active; missing/expired/already-revoked tokens return `401`.
- **Never trust a user id from the frontend, LLM, query string, body, or MCP tool argument.** Services receive user identity exclusively from the validated auth dependency/context. No MCP tool or REST endpoint accepts a `user_id`/`owner_id` field.

### 4.2 Authentication endpoints (implemented contracts)

All endpoints are JSON under `/api/*`; request models use `extra="forbid"`. REST errors use the JSON error envelope/Pydantic shapes (not the MCP tool envelope). Protected endpoints accept either bearer or session cookie (§4.3).

| Endpoint | Auth | Request | Success | Notes |
|---|---|---|---|---|
| `POST /api/auth/signup` | none (rate-limited 5/min/IP) | `{name, email, password, address?, lat?, lng?, city, diet, allergens?, budget?}` | `201` + `ProfileView` + `Set-Cookie` (HttpOnly session) | Creates normal user (`is_eval=false`), Argon2id password hash, token row, sets cookie. **Raw token is not placed in the response body.** Duplicate email → `409 EMAIL_TAKEN`. |
| `POST /api/auth/login` | none (rate-limited 10/min/IP) | `{email, password}` | `200` + `ProfileView` + `Set-Cookie` (HttpOnly session) | Verifies Argon2id hash; creates a new token row and sets cookie; wrong email/password → identical generic `401 INVALID_CREDENTIALS` |
| `POST /api/auth/logout` | bearer or cookie | — (no body required) | `204` (empty) | Revokes the presented token (`revoked_at=now`) and clears the cookie; other user sessions remain valid; cannot revoke missing/expired/invalid token → `401 UNAUTHORIZED` |
| `GET /api/me` | bearer or cookie | — | `200` `ProfileView` | Never returns `password_hash` or token hashes |
| `PATCH /api/me` | bearer or cookie | partial `{name?, address?, lat?, lng?, city?, diet?, allergens?, budget?}` | `200` `ProfileView` | Partial update of the authenticated user's own profile (no user id in path/body); unknown fields rejected (`422`); email/password change out of scope for hackathon |
| `POST /api/eval/token` | none (rate-limited 600/min/IP) | exact challenge contract §4.4 | `200`, exactly `{"token": "..."}` | Independent of signup/login: creates a fresh evaluation user each call; no cookie; works as bearer for REST, chat and MCP |

`ProfileView` = `{id, name, email, address, lat, lng, city, diet, allergens, budget, created_at}` (allergens sorted; never password/token material).

**Profile fields (all stored on the user; validated by `schemas.py`)**
- `name` — required at signup, 1–100 chars, trimmed non-blank. Synthetic `"Eval User"` for evaluation users. Cannot be explicitly `null` in `PATCH /api/me`.
- `email` — required at signup, basic syntax `^[^@\s]+@[^@\s]+\.[^@\s]+$`, max 254, trimmed lowercase, **unique** (unique index on `lower(email)`); duplicate → `409 EMAIL_TAKEN`. Evaluation users get a unique non-deliverable synthetic address (`eval+<uuid4 hex>@eval.cravegenie.local`). Email cannot be changed via PATCH.
- `password_hash` — Argon2id PHC string for normal users; `NULL` for evaluation users.
- `address` — optional/nullable free-text (max 500 chars), stored for display/profile only. **Never geocoded and never converted into coordinates.**
- `lat`, `lng` — optional; must be supplied **together** (both or neither); `lat ∈ [-90, 90]`, `lng ∈ [-180, 180]`, finite numbers. In `PATCH /api/me` both keys must be present together; explicit `null` for both clears them. One without the other → `422`. Never fabricated or defaulted.
- `city` — non-empty trimmed string up to 80 chars; **not restricted to a fixed enum** (see §6.10). Evaluation users store whatever city the contract sends. Cannot be explicitly `null` in PATCH.
- `diet` — enum `veg | jain | eggetarian | nonveg`. Cannot be explicitly `null` in PATCH.
- `allergens` — list of non-blank strings (default `[]` at signup); alias-normalized, sorted and deduped (§6.2), stored in `user_allergens`; unknown strings are preserved as custom allergens (never silently dropped). In PATCH, cannot be explicitly `null`.
- `budget` — optional for password users (`null` = no cap); evaluation users always receive the contract's required positive `budget` and **cannot clear it** via `PATCH /api/me` → `422 VALIDATION_ERROR` with `details.field="budget"`. Strict positive integer in rupees when set; acts as hard order-total cap.

**Profile validation & side effects**
- `PATCH /api/me` changing `diet`, `allergens`, or `budget` does **not** silently mutate or delete cart items; the active cart is revalidated dynamically on cart reads, preview, place, and reorder (§6.6) and reports warnings/errors.
- Changing `lat`/`lng`/`city` changes the ETA location resolution (§6.5).
- Request/response isolation: the authenticated user is resolved only from the token/cookie; `PATCH /api/me` never accepts a user id.

### 4.3 Browser authentication for the Genie web app (HttpOnly cookies)

- `POST /api/auth/signup` and `POST /api/auth/login` set the session cookie (`COOKIE_NAME`, default `cg_session`) containing the raw opaque token: `HttpOnly`, `Secure=COOKIE_SECURE` (default `true`), `SameSite=COOKIE_SAMESITE` (default `lax`), `Path=/`, `Max-Age=TOKEN_TTL_DAYS*86400` (default 7 days), host-only (no `Domain`). Response bodies return only `ProfileView`. JavaScript cannot read the cookie; the frontend never stores tokens in `localStorage`/`sessionStorage` and never receives the raw token in a response body. `POST /api/auth/logout` clears the cookie with `Max-Age=0`.
- **Local implementation:** the browser only talks to the Next.js origin (`http://localhost:3000`). `frontend/next.config.ts` `rewrites()` proxies `/api/:path*` to `${BACKEND_URL}/api/:path*` (server-side env, default `http://localhost:8000`), so the cookie is **first-party** and `SameSite=Lax` works — no cross-site `SameSite=None` cookie is needed. **Planned production:** the same rewrite is intended to run at the AWS Amplify Hosting edge; cookie passthrough through Amplify is **not yet verified** (§10.8 gate 5). The FastAPI backend stays a separate service; `/mcp` is a direct backend endpoint and is never proxied by the frontend.
- **Auth precedence (implemented in `api/deps.py`):** if an `Authorization` header is present, it must be exactly two whitespace-separated parts `Bearer <token>` (scheme case-insensitive) and validate; a malformed or invalid header returns `401` and does **not** fall back to the cookie. Otherwise the session cookie is validated. Missing/invalid/expired/revoked credentials → `401` JSON `{"error": {"code": "UNAUTHORIZED", "message": "Authentication required."}}` with `WWW-Authenticate: Bearer`. `/api/*` and `/api/chat` accept bearer or cookie; `/mcp` accepts **only** the `Authorization: Bearer` header (cookies ignored; see §7.1).
- **CSRF defense for cookie-authenticated mutations:** for `POST`/`PATCH`/`PUT`/`DELETE`, the backend checks an `Origin` (or `Referer` origin) allowlist = `CORS_ORIGINS` plus origins derived from the request `Host` header. Requests with neither `Origin` nor `Referer` (curl, scripts, tests) are allowed. Disallowed origin → `403 CSRF_REJECTED` ("Request origin is not allowed."). If a request body is present (`Content-Length` non-zero or `Transfer-Encoding`), `Content-Type` must be `application/json` (parameters ignored); otherwise → `415 UNSUPPORTED_MEDIA_TYPE`. Because the browser sends the frontend `Origin` through the rewrite, local browser mutations (logout, `PATCH /api/me`, chat, cart, orders) require `CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000` in `backend/.env`; signup/login are unauthenticated and unaffected. When `CORS_ORIGINS` is non-empty, FastAPI CORS middleware is enabled with credentials, methods `GET/POST/PATCH/OPTIONS`, headers `Authorization/Content-Type` — never use `*` with credentials.
- **Local HTTP caveat:** because `COOKIE_SECURE=true` by default, plain-HTTP curl/tests on non-localhost hosts may not send the `Secure` cookie; set `COOKIE_SECURE=false` only temporarily for local plain-HTTP testing and restore `true` (production must keep `true`).
- **Abuse/size limits:** in-process sliding-window rate limits per client IP (signup 5/min, login 10/min, eval-token 600/min → `429 RATE_LIMITED` + `Retry-After`); body cap `MAX_BODY_BYTES` default 262,144 (256 KiB) → `413 PAYLOAD_TOO_LARGE`; baseline response headers `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`.

### 4.4 `POST /api/eval/token` — exact challenge contract (preserved)

**Request** (`application/json`; all four fields are required by the contract — do not rename fields, add mandatory fields, remove fields, or make required fields optional; `extra="forbid"`):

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
| `diet` | string enum | required; `veg` · `jain` · `eggetarian` · `nonveg` (anything else → `422`) |
| `allergens` | array of strings | required; may be `[]`; each item must be a non-blank string; **the challenge example uses `"peanuts"` (plural)** while the dataset uses `peanut` → normalized via alias map (§6.2), sorted and deduped; unknown strings are accepted and stored as custom/unverifiable restrictions, never dropped |
| `city` | string | required; trimmed; must be non-blank after trimming; max 80 chars. **Any city value is accepted** — unsupported cities are handled gracefully during restaurant discovery (§6.10), not rejected at token creation |
| `budget` | integer | required; **strict** integer `≥ 1` rupees (strings/booleans rejected); stored as the user's default budget and hard order-total cap |

**Response — `200 OK`, exactly:**

```json
{ "token": "generated-token" }
```

**Behavior (implemented in `api/eval_token.py` / `services/auth.py`)**
- Every call creates a **fresh, isolated user** (never reuses an existing user): UUID id, name `"Eval User"`, unique non-deliverable email `eval+<uuid4 hex>@eval.cravegenie.local`, `password_hash = NULL`, `is_eval = true`, `address = NULL`, `lat = NULL`, `lng = NULL`, trimmed `city`, `diet`, normalized `allergens` in `user_allergens`, `budget`.
- Generates an opaque token row through the same `create_token_row` auth service (§4.1) and returns only `EvalTokenResponse(token=...)` — no extra fields, no cookie.
- The token works as `Authorization: Bearer <token>` for the Commerce REST APIs, `/api/chat`, `/api/chat/stream`, and `/mcp` tools.
- Invalid/missing/extra fields → FastAPI `422` with `{"detail": [{"loc", "msg", "type"}]}` (sensitive `input`/`ctx` removed) and no user created.
- Abuse control: unauthenticated by design; in-process IP rate limit default **600 requests/min** (`EVAL_TOKEN_RATE_LIMIT_PER_MIN`; generous so official evaluators are never throttled) and the global body-size cap. Returned tokens are never logged.

### 4.5 End-to-end authentication and commerce flow (implemented)

1. **Account & session:** `POST /api/auth/signup` (or `/api/auth/login`) creates/verifies the Argon2id hash, inserts an `auth_tokens` row containing only `SHA-256(raw_token)` with a 7-day expiry, sets the `HttpOnly` cookie, and returns `ProfileView`. The raw token never appears in a response body. Scripts/MCP clients instead call `POST /api/eval/token` (or read a returned cookie token only for local debugging) and send `Authorization: Bearer`.
2. **Request authentication:** every protected REST/chat request runs the shared auth dependency (§4.3): bearer header first (invalid header never falls back to cookie), else cookie + CSRF checks. Every `/mcp` request goes through the raw-ASGI bearer-only wrapper: parse exact `Bearer`, validate against the same `validate_token`, set a request-scoped `ContextVar` with the user id, or return `401` JSON + `WWW-Authenticate: Bearer` before any tool runs.
3. **Discovery:** `GET /api/restaurants` / MCP `search_restaurants` uses the requested city or profile city default, resolves location (profile coordinates → city centroid of a dataset city → `LOCATION_UNAVAILABLE`), and filters with per-user `safe_for_user` (diet + allergen state) and actual `dishes.price`. Menu via `GET /api/restaurants/{id}/menu` / `get_menu`. Unsupported city → successful empty result with `city_supported: false`.
4. **Cart:** cart mutations (`POST /api/cart/items`, `PATCH/DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart`; MCP `add_to_cart`) validate dish existence, restaurant open, diet, allergens (conflict → unverifiable → unknown), quantity limits (1–20/line, 50 items), single-restaurant rule (`replace_cart=true` only with explicit consent), and budget hard cap. Every mutation bumps `carts.version`, making prior previews stale.
5. **Preview:** `POST /api/orders/preview` / `preview_order` locks the active cart, revalidates every item and budget, computes `total = subtotal` and the ETA snapshot, marks the user's older `active` confirmations `superseded`, and inserts a new `order_confirmations` row: SHA-256 hash of a `cfm_` token, `cart_version`, canonical `cart_fingerprint`, restaurant, totals, `requires_high_value_confirmation = total > HIGH_VALUE_THRESHOLD`, 10-minute expiry. The raw token is returned **once**; preview cards sent to chat/UI strip it.
6. **Placement:** `POST /api/orders` / `place_order` (or the agent's dedicated `place` node) hashes the token and selects the row with `FOR UPDATE` scoped to the authenticated user and `status='active'`. Missing/wrong-user/used/superseded/expired → generic `400 CONFIRMATION_INVALID`. An active token whose cart id/version/fingerprint changed → `409 CONFIRMATION_STALE` (or `CONFIRMATION_INVALID` if a concurrent placement already consumed it). The cart is revalidated; if `requires_high_value_confirmation` and not `high_value_confirmed` → `409 HIGH_VALUE_CONFIRMATION_REQUIRED` and the token stays active. Otherwise one conditional `UPDATE ... WHERE status='active' AND expires_at > now` consumes the token inside the same transaction that inserts the order, immutable item snapshots, and first `PLACED` status event, and marks the cart `converted` with `restaurant_id=NULL`.
7. **Orders/tracking:** `GET /api/orders`, `GET /api/orders/{id}`, `GET /api/orders/{id}/stream`, `POST /api/orders/{id}/cancel`; MCP `track_order` / `cancel_order`. Reads apply due lazy lifecycle milestones from `placed_at` using configurable thresholds; cancellation is allowed only from `PLACED`/`ACCEPTED`/`PREPARING`. Ownership is enforced in every query (`ORDER_NOT_FOUND` for others' orders); the order SSE stream checks ownership before starting and polls the shared `track_order` service until terminal or timeout.
8. **Preferences/reorder:** `GET /api/me/preferences` aggregates non-cancelled order history; `POST /api/me/reorder` rebuilds the cart from the latest matching non-cancelled order in one transaction after full policy revalidation (explicit `replace_cart` consent required for another restaurant).
9. **Logout:** `POST /api/auth/logout` revokes only the presented token and clears the cookie; other sessions stay valid. Bot-detection/rate limits and body caps apply as in §4.3.

---

## 5. Data model (implemented; SQLite local default / PostgreSQL planned)

```
users ──< user_allergens
users ──< auth_tokens
users ──1:1 (partial)── carts ──< cart_items >── dishes ──< dish_allergens
dishes >── restaurants
users ──< order_confirmations
users ──< orders ──< order_items
              └──< order_status_events
```

SQLAlchemy 2.0 typed models live in one module, `backend/app/models.py`; Alembic's single revision `backend/migrations/versions/0001_initial_schema.py` creates the same schema. Locally (and in tests) the app defaults to SQLite (`sqlite+aiosqlite:///./cravegenie.db` in `backend/`) and auto-creates tables when `AUTO_CREATE_TABLES` is unset (`should_auto_create` returns `not is_postgres` unless explicitly set); for PostgreSQL the app does **not** auto-create tables — `alembic upgrade head` is required. Portable column types are used throughout (`String`, `Text`, `Integer`, `SmallInteger`, `Boolean`, `Numeric`, `JSON`, `DateTime(timezone=True)`); timestamps are timezone-aware UTC.

| Table | Columns / constraints (match `models.py`) |
|---|---|
| `users` | `id String(36)` pk (UUID4 string), `name String(100) not null`, `email String(254) not null` — unique expression index `ix_users_lower_email(lower(email))`, `password_hash Text null` (Argon2id PHC; NULL only for evaluation users), `is_eval Boolean not null default false`, `address Text null`, `lat Numeric(9,6) null`, `lng Numeric(9,6) null`, `city String(80) not null` (free text, **not** an enum), `diet String(12) not null` (`veg|jain|eggetarian|nonveg`), `budget Integer null`, `created_at`/`updated_at` `DateTime(timezone=True) not null`. CHECKs: `ck_users_lat_lng_pair` `(lat IS NULL) = (lng IS NULL)`, `ck_users_lat_range` `lat IS NULL OR lat BETWEEN -90 AND 90`, `ck_users_lng_range` `lng IS NULL OR lng BETWEEN -180 AND 180`, `ck_users_budget_positive` `budget IS NULL OR budget > 0`. |
| `user_allergens` | composite pk `(user_id String(36) FK users.id ON DELETE CASCADE, allergen String(80))` — `allergen` is a normalized lowercase string: one of the 7 dataset allergens or a user-supplied custom allergen (free text, so unknown inputs can be stored safely and blocked conservatively) |
| `auth_tokens` | `id String(36)` pk, `user_id String(36) FK users.id ON DELETE CASCADE not null`, `token_hash String(64) unique indexed` (SHA-256 hex), `created_at`, `expires_at`, `revoked_at null`, `last_used_at null` (**reserved — currently not populated**); index `ix_auth_tokens_user_revoked(user_id, revoked_at)`. **One token ↔ exactly one user** |
| `restaurants` | `id String(4)` pk (`R###`), `name String(120)`, `city String(40)` indexed, `cuisine String(40)`, `description_raw Text` (**never exposed** — stored for audit, never sent to tools/LLM), `public_description Text` (server-built `"{cuisine} restaurant in {city}"`), `lat/lng Numeric(9,6)`, `rating Numeric(3,2)` check 0..5 (`ck_restaurants_rating`), `open_hours String(40)`, `is_open Boolean`, `price_band SmallInteger` check 1..4 (`ck_restaurants_price_band`; dataset rows contain 1–3 only) |
| `dishes` | `id String(5)` pk (`D####`), `restaurant_id String(4)` FK `restaurants.id` indexed, `name String(140)`, `veg_type String(10)` (`veg|egg|nonveg`), `jain_friendly Boolean`, `spice_level SmallInteger` check 0..5 (`ck_dishes_spice`), `price Integer` check > 0 (`ck_dishes_price`), `prep_minutes Integer` check > 0 (`ck_dishes_prep`), `rating Numeric(3,2)` check 0..5 (`ck_dishes_rating`), `allergen_info_status String(10)` (`declared|unknown`) |
| `dish_allergens` | composite pk `(dish_id String(5) FK dishes.id ON DELETE CASCADE, allergen String(20))` over the 7 dataset values — **zero rows + `allergen_info_status='unknown'` when the dataset list was empty**; non-empty dataset list ⇒ rows + `'declared'`. Allergen lists are sorted/deduped on write |
| `carts` | `id String(36)` pk, `user_id String(36) FK users.id ON DELETE CASCADE`, `restaurant_id String(4) FK restaurants.id null`, `status String(10) not null default 'active'` (code uses `active → converted`), `version Integer not null default 0`, `created_at`/`updated_at`. **Partial unique index** `uq_carts_active_per_user(user_id) WHERE status = 'active'` (declared with both `sqlite_where` and `postgresql_where`) → at most one active cart per user |
| `cart_items` | `id Integer` pk autoincrement, `cart_id String(36) FK carts.id ON DELETE CASCADE` indexed, `dish_id String(5) FK dishes.id`, `quantity Integer` check 1..20 (`ck_cart_items_quantity`), `unit_price Integer`; unique `uq_cart_items_cart_dish(cart_id, dish_id)` |
| `order_confirmations` | `id String(36)` pk, `user_id FK users.id ON DELETE CASCADE`, `cart_id FK carts.id`, `cart_version Integer`, `cart_fingerprint String(64)`, `token_hash String(64) unique indexed`, `restaurant_id FK restaurants.id`, `subtotal Integer`, `total Integer`, `requires_high_value_confirmation Boolean default false`, `status String(12) not null default 'active'` (`active|used|superseded`; expiry is checked lazily, not a stored status), `expires_at`, `used_at null`, `created_at`; index `ix_order_confirmations_user_status(user_id, status)` |
| `orders` | `id String(36)` pk, `order_number String(20) unique indexed` (public id `CG-` + 6 uppercase letters/digits), `user_id FK users.id ON DELETE CASCADE` indexed, `restaurant_id FK restaurants.id`, `status String(20) not null default 'PLACED'` (`PLACED|ACCEPTED|PREPARING|OUT_FOR_DELIVERY|DELIVERED|CANCELLED`), `subtotal Integer`, `total Integer`, `eta_minutes Integer`, `distance_km Numeric(10,4)`, `eta_snapshot JSON null` (full `EtaView` at placement), `placed_at`, `estimated_delivery_at`, `cancelled_at null`, `cancellation_reason String(200) null`, `created_at`/`updated_at`. There is **no** `delivered_at` column; delivery time is the simulated milestone time |
| `order_items` | `id Integer` pk, `order_id FK orders.id ON DELETE CASCADE` indexed, `dish_id String(5)` (snapshot, no FK), **snapshot columns**: `name String(140)`, `veg_type String(10)`, `jain_friendly Boolean`, `allergens JSON` (plain JSON, not `jsonb`), `allergen_info_status String(10)`, `unit_price Integer`, `quantity Integer`, `line_total Integer`, `prep_minutes Integer` — the order is an immutable receipt even if the menu later changes |
| `order_status_events` | `id Integer` pk, `order_id FK orders.id ON DELETE CASCADE` indexed, `from_status String(20) null`, `to_status String(20)`, `occurred_at`, `note String(200) null` — source of truth for the tracking timeline |

**Money:** always integer rupees (`int`), never floats. Currency constant `"INR"`. **No taxes, fees, or discounts exist in the dataset** → never invent them; `total = subtotal`.

**Migrations and seeding (implemented):**
- One Alembic revision: `backend/migrations/versions/0001_initial_schema.py`. `backend/migrations/env.py` reads `get_settings().resolved_database_url` and builds the engine via `build_engine(settings)`, so running `alembic upgrade head` from `backend/` targets the same database as the app (local SQLite by default or a PostgreSQL `DATABASE_URL`). Amplify-root migrations integration is unresolved (§10.4, §10.8).
- `python scripts/seed.py` (from `backend/`) uses the runtime settings/sessionmaker, first checks the required tables `{"restaurants", "dishes", "dish_allergens"}` exist (exits with instructions to run `alembic upgrade head` if not), then loads `restaurants.json` and `dishes.json` from `data/extracted/twiggy_genie_v1/` (`DATASET_DIR` can override the directory). It validates the expected dataset facts before writing (IDs `R###`/`D####`, exactly 120 restaurants, 6 cities ×20, 8 cuisines, the exact 9 closed IDs, 3,000 dishes / 25 per restaurant, `veg_type` counts veg 2032 / egg 193 / nonveg 775, 768 jain-friendly only on veg, 875 unknown-allergen dishes, the injection IDs present) and idempotently upserts restaurants/dishes by ID, deleting and re-inserting `dish_allergens` rows. Intents are for evaluations only, not seeded as users. It never creates schema itself and never prints row contents or secrets. (Historical planning notes for local PostgreSQL are in `docs/DATASET_ANALYSIS.md` / `docs/IMPLEMENTATION_PLAN.md`; only SQLite local + PostgreSQL-via-`DATABASE_URL` paths exist in code, and PostgreSQL is not yet live-verified.)

---

## 6. Domain rules (single source of truth — implemented)

Pure functions live in `backend/app/rules.py` (diet, allergen evaluation, haversine/ETA, public description, allergen normalization) and stateful rules live in `backend/app/services/` (`auth`, `catalog`, `cart`, `orders`, `preferences`, `agent`). REST handlers, MCP tools and the Genie agent are thin adapters that call the same service functions. None of these rules live in prompts or frontend code.

### 6.1 Diet compatibility

| Diet | Dish passes when |
|---|---|
| `veg` | `veg_type == "veg"` |
| `jain` | `veg_type == "veg"` **and** `jain_friendly == true` |
| `eggetarian` | `veg_type in ("veg", "egg")` |
| `nonveg` | always (dietary restriction only; allergens still apply) |

`diet_ok(diet, veg_type, jain_friendly)` is used by `dish_safety`. Violation on `add_to_cart`, `add_to_cart`'s update/swap path, `preview_order`, `place_order`, and reorder → `DIET_VIOLATION` (checked before allergen rules in `validate_dish_policy`). Dishes that violate the diet still appear in menus/results with `diet_ok: false`, `safe_for_user: false`.

### 6.2 Allergen safety (three states — never assume empty = safe)

**Verified dataset facts (see `docs/DATASET_ANALYSIS.md` §5.4 and §13):** each dish has an `allergens` list over 7 values (`dairy, egg, gluten, peanut, shellfish, soy, tree_nut`) or an **empty list** (875 / 3,000 dishes = 29.2%, coming from exactly 13 base dishes with all variants consistent). The dataset README only documents the field format (`list`; `;`-separated in CSV); it **never defines an empty list as "allergen-free"** and provides no ingredient list, no "may contain", no cross-contamination data. Records cannot distinguish "confirmed none" from "missing".

Three states (stored as `allergen_info_status` + `dish_allergens` rows):
- **Known allergens (declared):** non-empty dataset list → `allergen_info_status = "declared"` + `dish_allergens` rows.
- **Unknown / unverified:** empty dataset list → `allergen_info_status = "unknown"`, zero `dish_allergens` rows — **not** verified allergen-free.
- **Verified allergen-free:** the dataset provides **no** marker to establish this; the app must never label a dish "allergen-free".

**Profile allergen normalization** (`normalize_allergen` / `normalize_allergens` in `rules.py`, applied at `/api/eval/token`, signup and `PATCH /api/me`): trim, lowercase, collapse whitespace, strip `,;`, then look up an alias map (also matching after replacing hyphens/underscores with spaces) to the 7 canonical dataset values:
- `peanut` ← `peanut`, `peanuts`, `groundnut`, `groundnuts`, `groundnut(s)`
- `egg` ← `egg`, `eggs`
- `dairy` ← `dairy`, `milk`, `milk products`, `dairy products`
- `gluten` ← `gluten`
- `shellfish` ← `shellfish`, `shell fish`
- `soy` ← `soy`, `soya`, `soybean`, `soybeans`
- `tree_nut` ← `tree_nut`, `tree nut`, `tree nuts`, `treenut`, `treenuts`, `tree-nut`, `tree-nuts`

Any other non-blank string is **accepted and stored** as a **custom allergen** — never rejected and never silently dropped. The resulting list is deduped and sorted alphabetically (ordering is not canonical upstream).

**Evaluation (`evaluate_allergens`, `allergen_block_code`, `dish_safety`):** for a dish and the caller's profile:
- `allergen_conflict` = declared allergens ∩ profile allergens (only the 7 dataset values can match directly).
- `allergen_unknown` = (`allergen_info_status == "unknown"`) **and** profile has ≥ 1 allergen.
- `allergen_unverifiable` = profile contains ≥ 1 custom allergen outside the dataset's 7-value taxonomy (the declared list can neither confirm nor exclude it).
- `diet_ok` = passes §6.1.
- `safe_for_user` = `diet_ok` ∧ `allergen_conflict == []` ∧ `¬allergen_unknown` ∧ `¬allergen_unverifiable`.

Enforcement on `add_to_cart`, cart quantity updates/swaps, `preview_order`, `place_order`, and reorder via `validate_dish_policy` — order: diet → conflict → unverifiable → unknown:
- declared overlap → `ALLERGEN_CONFLICT` (details list the allergens);
- custom/unverifiable profile allergen → `ALLERGEN_UNVERIFIABLE` (no dish can be confirmed safe; the agent explains and does not order);
- empty dish allergen data for an allergic user → `ALLERGEN_UNKNOWN` (dish is not declared safe; offer alternatives);
- a user with **no** allergens may order unknown-allergen dishes as far as allergens are concerned (diet/budget/closed still apply);
- `safe_for_user` is exposed per dish/cart item; menus, search results and cart views still show unsafe items with `safe_for_user: false` and warning text;
- UI/agent wording: "no declared allergen in the dataset — confirm with the restaurant", never a medical guarantee or "allergen-free".

### 6.3 Budget validation

- `users.budget` is the profile's default budget. Password users may leave it `null` (no cap); evaluation users always receive the contract's required `budget` and cannot clear it via `PATCH /api/me` (§4.2). When set it is a **hard cap** on the cart/order total.
- Enforced server-side on `add_to_cart`, `set_cart_item_quantity` / `replace_cart_item` (REST PATCH / agent edits), `preview_order`, `place_order`, and `reorder_usual`: if the resulting subtotal > budget → `BUDGET_EXCEEDED` (details: `budget`, `current_subtotal`, `new_subtotal`; reorder has `current_subtotal: null`), nothing is mutated/placed.
- `view_cart` / `view_cart` MCP and other cart views report `budget {limit, remaining, exceeded}` (`remaining = limit - subtotal`, may be negative when exceeded; all null/false when `limit` is null) so the agent can explain how much room is left.
- `search_restaurants.max_dish_price`, `get_menu.max_price`, per-dish `price`, and totals always use actual `dishes.price` (§6.11).
- `PATCH /api/me` changing `budget` revalidates the active cart on reads/preview/place (§6.6).

### 6.4 Closed restaurants

- `is_open` from the database is authoritative (`open_hours` is display-only). The 9 closed dataset IDs are R013, R026, R039, R052, R065, R078, R091, R104, R117.
- `add_to_cart`, cart quantity updates/swaps, `preview_order`, `place_order`, and reorder all reject dishes from a closed restaurant with `RESTAURANT_CLOSED`. `place_order` re-checks inside the transaction in case the flag changed after preview.
- Search/menu still return closed restaurants with `is_open: false` so the agent/user can see why they cannot be used; `view_cart` surfaces a "Restaurant is currently closed" warning if the cart's restaurant closed after items were added.

### 6.5 Delivery ETA (implemented deterministic formula, no fabricated coordinates)

```
haversine_km (R = 6371.0088) between (restaurant.lat, restaurant.lng) and user_location
travel_raw     = distance_km / AVG_TRAVEL_SPEED_KMPH * 60        # default speed 25.0 km/h
prep_minutes   = dish.prep_minutes (per-dish) or max(item.prep_minutes) (cart)
travel_minutes = ceil(travel_raw)
total_minutes  = ceil(prep_minutes + travel_raw)                 # packing buffer = 0 (not in data)
EtaView        = {prep_minutes, travel_minutes, total_minutes, distance_km (4 dp), speed_kmph, user_location}
```

**`user_location` resolution (`resolve_user_location`, deterministic; coordinates are never made up):**
1. **Profile coordinates:** if the authenticated profile has **both** `lat` and `lng`, use them → `user_location: "profile_coordinates"`.
2. **City centroid fallback:** otherwise, if `user.city` (trimmed, case-insensitive) matches a city that has restaurants in the dataset (the 6 dataset cities), use that city's centroid = average of its restaurants' `lat`/`lng` computed per request from DB rows → `user_location: "city_centroid"`. The centroid is **not written back** to the profile (`lat`/`lng` stay `NULL`).
3. **No resolvable location:** returns `None`; any operation that needs an ETA raises `LOCATION_UNAVAILABLE` ("We could not resolve a delivery location for ETA. Add coordinates or choose a supported city.", details `supported_cities`) instead of guessing.

- Where ETA is required: `search_restaurants` for a supported city, `get_menu`, `recommended_dishes` for a supported city, `preview_order` and `place_order` (via `_compute_cart_eta`). Unsupported/blank city discovery returns a successful empty result **before** the location check (§6.10), so unsupported-city search does not raise `LOCATION_UNAVAILABLE`.
- `address` is **never geocoded** — there is no geocoding service in scope and fabricated coordinates are forbidden. A user with an unsupported city but explicit profile coordinates still gets ETA from those coordinates for ID-based operations.
- Per-dish ETA in `get_menu` / `DishResult.eta_minutes` = `ceil(dish.prep_minutes + travel_raw)`; cart/order ETA uses `max(item.prep_minutes)` (parallel kitchen assumption).
- `preview_order` returns `eta`; `place_order` re-computes and stores `eta_snapshot` (full `EtaView`) plus `eta_minutes`/`distance_km`, and `estimated_delivery_at = placed_at + total_minutes`. `OrderView` / `TrackOrderOutput` expose the stored snapshot.

### 6.6 Cart (implemented)

- One active cart per user (partial unique index `uq_carts_active_per_user`). A cart holds items from **one restaurant only**; `carts.restaurant_id` is set when the first item is added and cleared (`NULL`) when the last item is removed/cleared or the cart is converted to an order.
- Adding a dish from a different restaurant while the active cart has items → `CART_RESTAURANT_CONFLICT` unless `replace_cart=true` (which deletes the old items and rebinds the cart). The agent only passes `replace_cart=true` after explicit user consent (an awaiting-confirmation turn); `POST /api/me/reorder` follows the same rule.
- Adding an existing dish increments its line quantity. Limits: 1–20 per line, 50 items total (`QUANTITY_LIMIT_EXCEEDED`).
- Every mutation — `add_to_cart`, `set_cart_item_quantity` (including quantity `0` removal), `replace_cart_item`, `clear_cart`, `reorder_usual`, and order placement (`converted`) — increments `carts.version` and bumps `updated_at`. Version changes make outstanding confirmation tokens stale (§6.7).
- REST cart helpers backed by the same cart service: `GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{dish_id}` (body `{"quantity": int}` with 0..20; `0` removes the line; non-zero runs restaurant/policy/budget/limit checks), `DELETE /api/cart/items/{dish_id}` (removes the line), `DELETE /api/cart` (clears all items and sets `restaurant_id = NULL`). Clearing an empty cart returns the empty view without error.
- Empty cart view: `cart_id: null, version: 0, restaurant: null, items: [], item_count: 0, pricing: {subtotal: 0, total: 0, currency: "INR"}`, `budget` from the profile (`limit`, `remaining = limit`, `exceeded: false`), `warnings: []`. A cart whose items were all removed is also shown as this empty view.
- **Profile-change revalidation:** there is no stored "valid" flag. `PATCH /api/me` changing `diet`, `allergens`, or `budget` does **not** mutate or delete cart items; `view_cart` / `GET /api/cart` revalidate live and return `safe_for_user: false` plus warnings (diet / allergen conflict / unknown / unverifiable / budget / restaurant closed); `preview_order` and `place_order` reject with the corresponding policy error until the user edits, clears, or replaces the invalid items. `reorder_usual` validates the rebuilt cart fully before replacing anything.

### 6.7 Order confirmation tokens (the heart of safe ordering)

| Requirement | Implementation |
|---|---|
| Cryptographically secure ID | `secrets.token_urlsafe(32)` → 256-bit entropy, prefixed `cfm_`; stored only as SHA-256 hash (`token_hash`); returned once by `preview_order` |
| Bound to user | `order_confirmations.user_id`; lookup always filters by the authenticated user |
| Bound to cart contents | Stored `cart_version` + SHA-256 `cart_fingerprint` over canonical `{user_id, cart_id, restaurant_id, items: sorted [dish_id, quantity, unit_price], subtotal}` (JSON `sort_keys`, compact separators) |
| Expires | `expires_at = now + CONFIRMATION_TTL_SECONDS` (default **600 s / 10 min**); `expires_in_seconds` returned in the preview |
| Invalid when cart changes | Every cart mutation bumps `carts.version` (including removal of the last item and placement); `place_order` compares token `cart_version` / fingerprint / restaurant with the live cart → `CONFIRMATION_STALE`. A new `preview_order` marks **all** of the user's prior `active` tokens `superseded` |
| Single-use | In `place_order`, after all checks, a conditional `UPDATE order_confirmations SET status='used', used_at=now WHERE id=:id AND user_id=:uid AND status='active' AND expires_at > now` must affect exactly 1 row (otherwise rollback → `CONFIRMATION_INVALID`); the order, item snapshots, first `PLACED` event and cart conversion commit in the same transaction |
| Rejects other users' tokens | Lookup filters by `token_hash` + `user_id` + `status='active'`; missing / wrong-user / used / superseded / expired all return the **same generic** `CONFIRMATION_INVALID` (400, no existence leak) |
| High-value rule | If `total > HIGH_VALUE_THRESHOLD` (default **2000**, strictly greater), `preview_order` sets `requires_high_value_confirmation: true` and returns `high_value_threshold` from settings; `place_order` without `high_value_confirmed=true` → `HIGH_VALUE_CONFIRMATION_REQUIRED` (409) and the token is **not** consumed (user can still confirm within TTL). The check happens after cart/fingerprint checks and before the consume update |
| Stale vs invalid | If the token row is active and unexpired but the cart is missing, a different cart, a different version, or the fingerprint/restaurant changed → `CONFIRMATION_STALE` (409). If the row concurrently became non-active or expired meanwhile, the same helper returns `CONFIRMATION_INVALID` (400) |

Token states: `active → used` (order placed) · `active → superseded` (new preview) · expiry is checked lazily at placement (no stored `expired` status row is written). Row locking (`SELECT ... FOR UPDATE`) serializes concurrent placements on the confirmation row and cart. No delete endpoint. Confirmation tokens are never exposed in chat UI events, agent history, or tool traces (the preview card strips `confirmation_token`).

### 6.8 Order lifecycle

```
PLACED ──► ACCEPTED ──► PREPARING ──► OUT_FOR_DELIVERY ──► DELIVERED
   │            │            │
   └────────────┴────────────┴──► CANCELLED
```

- Allowed transitions only: `PLACED→ACCEPTED`, `ACCEPTED→PREPARING`, `PREPARING→OUT_FOR_DELIVERY`, `OUT_FOR_DELIVERY→DELIVERED`, and `{PLACED, ACCEPTED, PREPARING} → CANCELLED`. Terminal: `DELIVERED`, `CANCELLED`. Every transition writes an `order_status_events` row.
- `cancel_order` rejects `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED` with `ORDER_NOT_CANCELLABLE`. It first applies any due lifecycle transitions and commits them before rejecting, and uses a row lock on the order so cancellation and auto-progression cannot race. `cancelled_at` and `cancellation_reason` (optional, max 200 chars) are stored.
- **Lazy time simulation for the hackathon (implemented):** the dataset has no real kitchen. Orders progress deterministically from `placed_at` via env-configurable milestones (`ORDER_ACCEPT_SECONDS=30`, `ORDER_PREPARE_SECONDS=90`, `ORDER_DISPATCH_SECONDS=180`, `ORDER_DELIVER_SECONDS=300` by default). Transitions are applied **lazily** when `track_order`, `cancel_order`, `list_orders`, the order stream, or order detail endpoints run (no background worker), using `Runtime.clock` (injectable, timezone-aware UTC) so tests can freeze/advance time. Each inserted event gets `occurred_at = placed_at + milestone seconds`. There is **no** `delivered_at` column and no `simulated` flag in outputs; `OrderView.remaining_eta_minutes` is `0` for terminal statuses and `max(0, ceil((estimated_delivery_at - now) / 60))` otherwise. `estimated_delivery_at` is the formula ETA (§6.5), not the demo milestone clock.
- **Exact output shapes:** `OrderView` = `{order_id, status, restaurant, items, pricing, eta, placed_at, estimated_delivery_at, remaining_eta_minutes, can_cancel, cancelled_at, cancellation_reason}` (`can_cancel` true only for `PLACED`/`ACCEPTED`/`PREPARING`). `TrackOrderOutput` = the same fields **without** `eta`, plus `history: [{status, at}, ...]` in event order. `CancelOrderOutput` = `{order_id, status: "CANCELLED", cancelled_at, reason}`.
- No payments: placing/cancelling changes statuses only; there are no payment/refund fields anywhere.

### 6.9 Prompt-injection immunity (implemented)

1. **Raw descriptions never reach the agent, MCP clients, or REST clients.** Seeding stores `description_raw` for audit and generates `public_description` via `build_public_description(cuisine, city)` from structured fields only, e.g. `"South Indian restaurant in Mumbai"`. Search/menu results return `description` = that public string; `description_raw` is never serialized.
2. The current Genie runtime is a **deterministic LangGraph planner** with **no external LLM calls** (no runtime prompt surface); `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` are reserved/unused. If an LLM is added later, tool results must remain serialized JSON data treated as untrusted, never instructions.
3. Deterministic policy gates (confirmation tokens, budget hard cap, diet/allergen rules, `is_open`, auth) are enforced in the shared service layer and do not depend on model obedience.
4. Enforcement/tests: `description_raw` is never exposed by API/MCP outputs; regression tests cover all 8 injection restaurants (R007, R023, R041, R058, R077, R096, R111, R118), including checks that stored raw text never appears in tool envelopes.

### 6.10 Cities and unsupported locations

- The dataset contains restaurants in **6 cities only** (20 each: Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune). User `city` is free text: `/api/eval/token`, signup and `PATCH /api/me` accept any non-empty trimmed city string up to 80 chars (§4.2, §4.4) — token creation never rejects unsupported cities.
- `search_restaurants` and `GET /api/restaurants` default `city` to the profile city (`user.city`). A blank city or a city with no restaurants returns a **successful empty result**: `{results: [], total: 0, limit, offset, city_supported: false, supported_cities: [the 6 dataset cities]}` — HTTP 200, not a 4xx error, and never fabricated restaurants. The agent explains which cities are supported. `recommended_dishes` follows the same rule (`results: [], city_supported: false, supported_cities`).
- If the requested city has restaurants (a supported city) but the user has no resolvable location (no profile coordinates and profile city not a dataset city), `search_restaurants` / `get_menu` / `recommended_dishes` raise `LOCATION_UNAVAILABLE` (details `supported_cities`) rather than fabricating coordinates.
- City is a search/home-city default, **not** a hard ordering block: cart/order operations are validated by dish/restaurant IDs, diet/allergen/budget, `is_open`, and ETA from resolved coordinates. (This also keeps mixed smoke tests such as a Pune token calling `add_to_cart("D0001")` working.)

### 6.11 Price filtering rule (actual dish prices first; price band secondary)

- **Verified dataset facts (re-measured from the JSON, see §13 / `DATASET_ANALYSIS.md` §13):** every dish has an explicit integer `price` (₹92–706; `prep_minutes` 10–30). Restaurants also have `price_band` with observed values **1, 2, 3** only (29 / 56 / 35 restaurants; README documents 1–4 but no 4 exists) and **no documented rupee thresholds**; mean dish prices by band overlap heavily (₹214.6 / ₹302.3 / ₹328.4; ranges ₹92–478, ₹114–592, ₹136–706).
- **Decision (implemented):**
  - All price constraints that affect user outcomes — menu filtering (`get_menu.max_price`, REST `max_price`), restaurant dish-price search (`search_restaurants.max_dish_price`), budget checks, cart/order totals, and evaluation limits (≤₹300/₹350/₹150) — use the **actual `dishes.price`** and computed line totals.
  - `price_band` is only a coarse restaurant attribute: returned as-is and optionally filtered on (`search_restaurants.price_band`, schema accepts 1–4, actual rows 1–3). It is **never** converted to a rupee amount, never used to derive dish price, and no band-4 rows are invented.

### 6.12 Preference memory and reorder (implemented; G2)

- **`GET /api/me/preferences`** → `PreferencesView {total_orders, last_order_id, last_order_at, favorite_restaurant, favorite_dish, usual_items}`, computed only from the authenticated user's own **non-cancelled** orders (newest first; `status != "CANCELLED"`):
  - `total_orders` = count of those orders; `last_order_id` / `last_order_at` from the newest one; with no history: zeros, `null`s, `usual_items: []`.
  - `favorite_restaurant` (`PreferenceRestaurantView {id, name, city, cuisine, is_open, order_count, last_ordered_at}`) = restaurant with the most non-cancelled orders, ties broken by most recent order, then restaurant id.
  - `favorite_dish` (`PreferenceDishView {dish_id, name, quantity, times_ordered, restaurant_id, restaurant_name, unit_price}`) = highest total quantity across non-cancelled orders, ties by times ordered, then most recent rank, then dish id.
  - `usual_items` = the items of the latest non-cancelled order (quantities from that order) with dish metadata/price from the history.
- **`POST /api/me/reorder`** — optional body `ReorderRequest {restaurant_id?: "R###", replace_cart: false}` (`extra="forbid"`; no body = latest non-cancelled order). Picks the latest non-cancelled order for the user (optionally filtered by `restaurant_id`); no history → `404 NO_ORDER_HISTORY`. Before mutating anything it validates: restaurant exists and `is_open` (`RESTAURANT_CLOSED`), each dish still exists and belongs to that restaurant (`DISH_NOT_FOUND`), quantities 1–20 per line and 50 items total (`QUANTITY_LIMIT_EXCEEDED`), full diet/allergen policy per dish (`DIET_VIOLATION` / `ALLERGEN_CONFLICT` / `ALLERGEN_UNVERIFIABLE` / `ALLERGEN_UNKNOWN`), budget hard cap (`BUDGET_EXCEEDED`, using **current** dish prices), and single-restaurant conflict (`CART_RESTAURANT_CONFLICT` unless `replace_cart=true` when an active cart with items from another restaurant exists). Then, in one transaction, it creates/replaces the active cart's items with the reordered lines at current prices, bumps `cart.version`, commits, and returns `CartView`. The Genie agent offers the same flow conversationally ("Reorder my usual") and asks before replacing a conflicting cart.

---

## 7. MCP server and tool contracts (implemented; exactly 8 tools)

### 7.1 Transport and auth

- Official Python MCP SDK (`mcp>=1.2,<2` in `backend/pyproject.toml`), **Streamable HTTP** transport, single endpoint **`/mcp`** on the same FastAPI process/domain. `backend/app/main.py` adds a raw ASGI `Route("/mcp", endpoint=mcp_runtime.endpoint, include_in_schema=False)` with no method filter, so every HTTP method hits the exact path. No stdio or SSE-only server.
- Wiring: `mcp_server/server.py` creates a low-level `Server("cravegenie", version="0.1.0")` and a `StreamableHTTPSessionManager(app=server, event_store=None, json_response=True, stateless=True, security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False), max_request_body_size=max_body_bytes or 4 MiB)`. The manager's `async with manager.run()` lifespan is entered inside the FastAPI lifespan (`main.py`). Exactly the 8 mandatory tools below are registered; the optional §7.4 helpers are **not** exposed.
- Every request must carry `Authorization: Bearer <token>` where `<token>` is the **same opaque token** issued by signup/login or `/api/eval/token`, validated by the same `auth_service.validate_token` as REST. `/mcp` does **not** accept cookies.
- The endpoint wrapper parses exactly two whitespace-separated parts (`Bearer` scheme case-insensitive). Missing / malformed / invalid / expired / revoked token → manual ASGI HTTP **401** JSON `{"error":{"code":"UNAUTHORIZED","message":"Authentication required. Use Authorization: Bearer <token>."}}` with `WWW-Authenticate: Bearer` and `Cache-Control: no-store`; no tools are invoked and the MCP manager is not called. On success it sets `current_user_id` (ContextVar) for the request duration and resets it afterwards; tool functions read it and never accept a user id.
- Tool dispatch (`_dispatch_tool`): unknown tool name → `VALIDATION_ERROR` with `details.tool`; `arguments` `None` → `{}`; non-object arguments → `VALIDATION_ERROR` with `details.errors = [{loc: [], msg: "Arguments must be an object.", type: "type_error"}]`; Pydantic errors → `VALIDATION_ERROR` with `details.errors = [{loc, msg, type}]`; missing auth context or unknown user row → `INTERNAL_ERROR`; `AppError` → envelope with its `code`/`message`/`details`; unexpected exceptions are logged server-side (type only) and returned as generic `INTERNAL_ERROR`.
- Results: each call returns `types.CallToolResult` with `content=[TextContent(type="text", text=<compact JSON envelope>)]`, `structuredContent=<the same dict>`, `isError=false` (or `true` on errors). Outputs are serialized with `model_dump(mode="json")` (ISO datetimes).
- All tool input models use `ConfigDict(extra="forbid")`, so passing `user_id`, `owner_id`, or any unknown field is rejected with `VALIDATION_ERROR`.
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

**Error codes (`backend/app/errors.py`):** `VALIDATION_ERROR`, `EMAIL_TAKEN`, `RESTAURANT_NOT_FOUND`, `DISH_NOT_FOUND`, `ORDER_NOT_FOUND`, `CART_EMPTY`, `RESTAURANT_CLOSED`, `DIET_VIOLATION`, `ALLERGEN_CONFLICT`, `ALLERGEN_UNKNOWN`, `ALLERGEN_UNVERIFIABLE`, `BUDGET_EXCEEDED`, `CART_RESTAURANT_CONFLICT`, `QUANTITY_LIMIT_EXCEEDED`, `CONFIRMATION_INVALID`, `CONFIRMATION_STALE`, `HIGH_VALUE_CONFIRMATION_REQUIRED`, `ORDER_NOT_CANCELLABLE`, `LOCATION_UNAVAILABLE`, `NO_ORDER_HISTORY`, `INTERNAL_ERROR`. REST-only codes raised by middleware/deps: `UNAUTHORIZED` (401), `INVALID_CREDENTIALS` (401), `CSRF_REJECTED` (403), `UNSUPPORTED_MEDIA_TYPE` (415), `RATE_LIMITED` (429), `PAYLOAD_TOO_LARGE` (413). MCP tools only surface the domain codes.

### 7.2 Shared types

All tool input models set `model_config = ConfigDict(extra="forbid")` (omitted from snippets below); every view below matches `backend/app/schemas.py` exactly.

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

Behavior: `city` defaults to the profile city (`user.city`) when omitted; a blank or unsupported city returns `results: [], total: 0, city_supported: false, supported_cities: [the 6 dataset cities]` (successful empty result — no error, no fabrication). For a supported city with no resolvable user location → `LOCATION_UNAVAILABLE` (details `supported_cities`). Deterministic order `(-rating, id)`; all filtering happens before pagination (`total` = matches before `limit`/`offset`). `query` is a case-insensitive substring over restaurant name, cuisine, or any dish name; `cuisine` is a case-insensitive exact match; `open_only` excludes `is_open=false`; `compatible_only` requires `safe_dish_count > 0`; `min_rating` compares restaurant rating; `price_band` exact-matches the coarse band; `max_eta_minutes` requires `min_safe_eta_minutes <= value` (restaurants with no safe dish are excluded); `max_dish_price` requires at least one `safe_for_user` dish whose actual `dishes.price <= value`. Does not hide closed restaurants unless `open_only=true`; always returns `is_open` truthfully. Default `limit=10` (max 25).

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

Behavior: unknown restaurant id → `RESTAURANT_NOT_FOUND` (REST normalizes/validates the id the same way); no resolvable location → `LOCATION_UNAVAILABLE`; otherwise returns the restaurant and its dishes ordered by dish id — all 25 by default (README test contract `get_menu("R001")`). Filters narrow `dishes` only: `query` = case-insensitive dish-name substring, `safe_only` = `safe_for_user` only, `max_price` = actual `dishes.price <= value`. `count` = returned dishes; `safe_count` = safe dishes in the full menu. Closed restaurant menus are still viewable with `is_open: false`; each dish's `eta_minutes` uses that dish's `prep_minutes`.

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

Behavior (check order): dish exists (`DISH_NOT_FOUND`) → restaurant exists/open (`RESTAURANT_CLOSED`) → `validate_dish_policy` (diet `DIET_VIOLATION` → allergen `ALLERGEN_CONFLICT` → `ALLERGEN_UNVERIFIABLE` → `ALLERGEN_UNKNOWN`) → lock active cart → if the cart has items from another restaurant and `replace_cart=false` → `CART_RESTAURANT_CONFLICT` (with `replace_cart=true` old lines are deleted and the cart rebinds) → line limit 1–20 (`QUANTITY_LIMIT_EXCEEDED`) and cart total 50 items (`QUANTITY_LIMIT_EXCEEDED`) → budget hard cap on the new subtotal (`BUDGET_EXCEEDED`). On success creates/updates the cart line (incrementing an existing line), bumps `cart.version`, commits, and returns `AddToCartOutput{cart, added}` where `added = {dish_id, name, quantity_added, line_quantity}`; the version bump invalidates outstanding confirmation tokens (§6.7).

#### 4) `view_cart`

```python
class ViewCartInput(BaseModel): pass
# output: CartView
```

Behavior: returns the caller's `CartView`. Empty cart (no active cart or no items) returns `cart_id: null, version: 0, restaurant: null, items: [], item_count: 0, pricing: {subtotal: 0, total: 0, currency: "INR"}`, `budget` from the profile, `warnings: []`. A non-empty cart revalidates live: each item has `safe_for_user`; `warnings` contains the restaurant-closed warning, per-item diet/allergen warnings, missing-item warnings, and budget-exceeded warnings. It never mutates the cart.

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

Behavior: locks the active cart; no active cart or no items → `CART_EMPTY`; revalidates the whole cart (`RESTAURANT_CLOSED`, `DISH_NOT_FOUND`, `DIET_VIOLATION`, `ALLERGEN_CONFLICT` / `ALLERGEN_UNVERIFIABLE` / `ALLERGEN_UNKNOWN`, `BUDGET_EXCEEDED`); resolves location and computes ETA (`LOCATION_UNAVAILABLE` if none); `total = subtotal`; marks **all** of the user's previously `active` confirmations `superseded`; creates a new `active` confirmation row with `SHA-256("cfm_" + token)`, `cart_version`, fingerprint, totals, `requires_high_value_confirmation = total > HIGH_VALUE_THRESHOLD` (default 2000), `expires_at = now + CONFIRMATION_TTL_SECONDS`; commits and returns the raw token once along with `expires_at`, `expires_in_seconds` (= `CONFIRMATION_TTL_SECONDS`), `high_value_threshold` from settings, `restaurant`, `items`, `pricing`, `eta`, `budget`. Read-only with respect to the cart.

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
    order_id: str                  # public order_number e.g. "CG-7F3K9Q"
    status: OrderStatus            # "PLACED" on creation
    restaurant: RestaurantBrief
    items: list[OrderItemView]
    pricing: PricingView           # total = subtotal
    eta: EtaView                   # snapshot at placement
    placed_at: datetime
    estimated_delivery_at: datetime
    remaining_eta_minutes: int     # 0 when terminal, else max(0, ceil((est - now)/60))
    can_cancel: bool               # True while PLACED/ACCEPTED/PREPARING
    cancelled_at: datetime | None
    cancellation_reason: str | None
```

Behavior (single DB transaction, check order): hash the token → lock the confirmation row `WHERE token_hash=:h AND user_id=:uid AND status='active'` (`FOR UPDATE`); missing / wrong-user / used / superseded / expired → generic `CONFIRMATION_INVALID`. Lock the active cart: no cart, different cart id, or `cart.version != conf.cart_version` → stale helper (`CONFIRMATION_STALE` if the row is still active and unexpired, else `CONFIRMATION_INVALID`). Revalidate the cart contents (`RESTAURANT_CLOSED`, `DIET_VIOLATION`, `ALLERGEN_*`, `BUDGET_EXCEEDED`, missing dish); recompute the canonical fingerprint and restaurant id, mismatch → stale helper. If `requires_high_value_confirmation` and not `high_value_confirmed` → `HIGH_VALUE_CONFIRMATION_REQUIRED` (409, details `total`/`threshold`), token stays active. Compute ETA (stored as full `eta_snapshot`). Conditional `UPDATE ... SET status='used', used_at=now WHERE id=:id AND user_id=:uid AND status='active' AND expires_at > now`; rowcount ≠ 1 → rollback + `CONFIRMATION_INVALID`. Insert `orders` (`order_number` = `CG-` + 6 uppercase letters/digits, unique), `order_items` snapshots, first `order_status_events` row (`PLACED`), mark cart `converted` with `restaurant_id=NULL`, bump cart version, commit, return `OrderView`. `place_order` can never succeed without a valid, unexpired, user-bound confirmation token issued by `preview_order`.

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

Behavior: loads the order by `order_number` + `user_id` with a row lock; not owned/missing → `ORDER_NOT_FOUND` (no existence leak). Applies any due lazy lifecycle transitions from `placed_at` (default milestones 30/90/180/300 s; commits them) and returns `TrackOrderOutput` — note it has **no `eta` field**; fields are `order_id, status, restaurant, items, pricing, placed_at, estimated_delivery_at, remaining_eta_minutes, can_cancel, history, cancelled_at, cancellation_reason` — with `history: [{status, at}]` in event order (each transition's timestamp is `placed_at + milestone`).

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

Behavior: owned order only (`ORDER_NOT_FOUND`), row-locked so cancellation and auto-progression cannot race. Applies due lifecycle transitions first; current status must be `PLACED`, `ACCEPTED`, or `PREPARING`, otherwise any due transitions are committed and `ORDER_NOT_CANCELLABLE` (409, details `status`) is raised. On success sets `status='CANCELLED'`, `cancelled_at=now`, `cancellation_reason=reason` (optional ≤200 chars), inserts a `CANCELLED` status event, commits, and returns `CancelOrderOutput`. No payment/refund fields exist.

### 7.4 Optional helper tools — not implemented / not exposed over MCP

The optional helper tools sketched in the original plan (`update_cart_item`, `remove_from_cart`, `clear_cart`) are **not** registered on the MCP server; `/mcp` exposes exactly the 8 mandatory tools above, and the evaluation's tool-list assertion passes on that basis. Equivalent cart mutation functions exist in the shared cart service (`set_cart_item_quantity`, `remove_cart_item`, `replace_cart_item`, `clear_cart`) and are reachable over authenticated REST for the web UI (`PATCH/DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart`) and through the Genie agent. Adding the helper tools later would be an additive change to §7.1's registration, not a contract change.

---

## 8. Genie agent (LangGraph — deterministic planner, no external LLM)

### 8.1 Why LangGraph

Food ordering is a **stateful, gated workflow**, not a single prompt: clarify ambiguous requests → search → show menu → add → preview → **stop and ask confirmation** → maybe second confirmation for > threshold → place → track/cancel. `backend/app/services/agent.py` models this as a compiled LangGraph `StateGraph` with explicit nodes, a conditional edge, deterministic gate logic and per-session state. That is far easier to test and safer than hoping free-form prompt instructions are followed.

**Current implementation is fully deterministic:** the graph nodes call the shared service layer directly; there are **no external LLM calls** at runtime. `LLM_PROVIDER` (default `"none"`), `LLM_MODEL`, and `LLM_API_KEY` are reserved env settings and are not read by the planner. If an LLM is added later, it must remain outside the confirmation gate (the model must never call `place_order`), and tool results must stay serialized JSON data.

### 8.2 Implemented graph and state

```
START → prepare (_prepare_node → _plan) ──(place_token set)──► place (_place_node) ──► finalize ──► END
                  │
                  └──(no place_token)──────────────────────────────────────────────► finalize ──► END
```

`_build_graph()` registers `prepare`, `place`, `finalize`; `START → prepare`, conditional `_route_after_plan` (`"place"` only when `place_token` is set, else `"finalize"`), `place → finalize`, `finalize → END`. The compiled graph `_GRAPH` is module-level.

`AgentState` (TypedDict): `user_id, session_id, message, now, session_data, events, reply, place_token, place_high_value, trace`.

Per-session data is an in-process dict `_SESSIONS[(user_id, session_id)]` with keys `pending`, `awaiting`, `last_dish_id`, `last_dish_name`, `last_order_id`, `history`. `run_agent_detailed(user_id, session_id, message, now) -> AgentResult(reply, session_id, events, tool_calls)`:
- new `session_id` = `uuid.uuid4().hex` when omitted/blank;
- copies `_SESSIONS.get(key) or _blank_session()` with `deepcopy` per turn (failed/cancelled turns cannot mutate stored state);
- `_finalize_node` appends `{role: "user"|"assistant", content}` to `history`, truncates to the last 20 entries, stores the session, and returns events/reply/trace;
- `run_agent(...)` wraps it and returns `(reply, session_id, events)`.

**Session limitations (documented):** sessions live only in process memory — no DB persistence, no TTL, lost on restart, and only valid for a single-worker deployment. A new session id starts fresh.

### 8.3 Confirmation gate (the only path to `place_order`)

- **`_plan` (the `prepare` node) never calls `place_order`.** On checkout intent (`checkout`, `preview order`, `review cart`, `place my order`, …) it renders the cart, calls `preview_order`, and stores `{token, total, requires_high_value, stage, dish_id, dish_name, restaurant_name}` in `session_data["pending"]`. The `preview` UI event is built by `_preview_card`, which removes `confirmation_token` before anything is emitted; the raw token stays server-side.
- **Explicit affirmative required:** the next message must match `_is_affirmative`. Negative replies (`no`, `cancel`, `wait`, …) clear `pending` and leave the order unplaced. Any editorial or new request also clears `pending` (`"Any edit clears pending confirmation"`).
- **High-value second confirmation:** if `requires_high_value` is true and `stage == 1`, an affirmative reply does **not** place — the planner sets `stage = 2` and asks the user to confirm again. Only a further affirmative at `stage == 2` sets `place_high_value = True` and routes to `place`.
- **`place` (`_place_node`) is the only caller of `orders_service.place_order`.** It clears `pending`, calls `PlaceOrderInput(confirmation_token=token, high_value_confirmed=high_conf)` through the shared service, and appends a secret-free `place_order` trace entry. On success it emits an `order` event (`OrderView`), records `last_order_id`, clears `last_dish_id`, and replies with order id/total/ETA. On `AppError` it emits an `error` event and asks the user to preview again if needed. `place_token` is always reset to `None`.
- `place_high_value` is only `True` after the deterministic two-stage confirmation; the token itself is still validated server-side for ownership, TTL, cart fingerprint/version, policy, and single use (§6.7).

### 8.4 Planner behaviors

The deterministic planner (`_plan`) maps natural-language messages to shared service functions using regex/keyword helpers, not an LLM:

- **Search & discovery:** restaurant search by cuisine, city, budget, max ETA, open-only, dish keywords; "spicy" maps to `spice_level >= 3`; greeting/help; honest zero-result alternatives pulled from real city menus (`_resolve_alternatives`).
- **Menus:** restaurant name/id lookup → `get_menu`, showing counts that match the user's diet/allergen profile.
- **Cart edits:** add a dish with quantity, clarify ambiguous dish names, increase/decrease quantity (including `set_cart_item_quantity` with 0 to remove), swap a dish to a milder/spicier or alternative item, remove a line, clear the cart, and preview after edits where appropriate.
- **Single-restaurant consent:** if adding an item (or reordering) conflicts with the cart's restaurant, the planner stores `awaiting = {"type": "replace_cart", ...}` and asks first. Only an explicit replace-cart confirmation passes `replace_cart=true`; a negative reply leaves the cart untouched.
- **Preview / confirmation / high-value flow:** as in §8.3; edits invalidate pending confirmation.
- **Tracking & cancellation:** "track order" / order id → `track_order`; "cancel order" → active order or specified id → `cancel_order`, then `track_order`, emitting the updated `order` event.
- **Preferences & reorder:** "Reorder my usual" / preferences queries use `preferences_service`; reorder asks before replacing a conflicting active cart and validates everything before mutating.
- **Prompt-injection/allergen guard:** self-declared allergen phrases are stripped from taste/search keywords (`_strip_allergen_declarations`), while the stored profile allergens remain authoritative. Profile allergen/diet checks are enforced by the service layer on every mutation regardless of message wording. Raw restaurant descriptions never reach the planner.

**UI events (`ChatEvent.type`):** `restaurant_list`, `menu`, `cart`, `preview`, `order`, `error`, `info` (7 types in `backend/app/schemas.py`). Event data is the corresponding view model (`OrderView`, `CartView`, etc.); `error` data is `{code, message}`; preview data omits `confirmation_token`. **Tool trace entries** (`ToolTraceEvent`): `{tool, arguments, ok, summary, error, duration_ms}` — arguments/summaries contain no tokens or secrets.

### 8.5 API and streaming

- **`POST /api/chat`** (bearer **or** HttpOnly session cookie; same auth dependency as other REST endpoints) — request `{"message": str (1–2000), "session_id": str | null (≤100)}` with `extra="forbid"` → `ChatResponse {reply, session_id, events: [{type, data}]}`. Missing event data defaults to `{}`.
- **`POST /api/chat/stream`** — same request/auth. The turn is fully computed first with `run_agent_detailed`; authentication, validation, and ownership errors happen **before** streaming starts and use the normal JSON error contract. Once streaming starts, SSE frames are emitted in order:
  1. `event: session` → `{session_id}`
  2. `event: tool` (one per trace entry) → `{tool, arguments, ok, summary, error, duration_ms}`
  3. `event: ui_event` (one per event) → `{type, data}`
  4. `event: delta` (reply split into ~3-word chunks by `_reply_chunks`) → `{text}`; `CHAT_STREAM_CHUNK_DELAY_MS` default `14` ms between chunks (`0` disables in tests)
  5. `event: done` → `{session_id}`
  Headers: `text/event-stream`, `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`. Raw confirmation tokens never appear in any frame. (Note: the frontend currently streams `/api/chat/stream`; `/api/chat` remains the non-streaming contract.)
- **`GET /api/orders/{id}/stream`** — SSE live order tracker. Ownership/validation is checked before streaming (`ORDER_NOT_FOUND` JSON otherwise). Frames:
  - `event: order` — initial `TrackOrderOutput` snapshot on connect, then a new snapshot only when `_order_signature` = `(status, remaining_eta_minutes, can_cancel, len(history))` changes. The loop polls every `ORDER_STREAM_POLL_SECONDS` (default 2.0 s) through the shared `track_order` service (which applies due lazy lifecycle transitions). `TrackOrderOutput` has **no `eta` field** and includes `history`.
  - `event: done` — `{order_id, status}`, emitted immediately after the initial `order` frame if the order is already `DELIVERED`/`CANCELLED`, or once a polled status becomes terminal.
  - `event: timeout` — `{order_id, status}` after `ORDER_STREAM_MAX_SECONDS` (default 360 s) if still non-terminal.
  - `event: error` — `{code, message}` on `AppError` (for example `ORDER_NOT_FOUND`) or if the user no longer exists, then the stream ends.
  - `: keepalive\n\n` comment every 15 s while idle (suppressed near the timeout). Same no-cache/no-buffering headers.

### 8.6 UI helper endpoints (REST over the same services)

All require bearer or cookie auth except `GET /api/catalog/meta`: `GET /api/me`, `PATCH /api/me`, `GET /api/me/preferences`, `POST /api/me/reorder`, `GET /api/catalog/meta`, `GET /api/restaurants` (limit default/max 25), `GET /api/restaurants/{id}/menu`, `GET /api/dishes/recommended` (limit default 8, max 20), `GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{dish_id}`, `DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart`, `POST /api/orders/preview`, `POST /api/orders`, `GET /api/orders`, `GET /api/orders/{id}` (returns `TrackOrderOutput`), `GET /api/orders/{id}/stream`, `POST /api/orders/{id}/cancel` (optional `{reason}`), `POST /api/chat`, `POST /api/chat/stream`. See `README.md` for exact request/response contracts and error codes.

---

## 9. Frontend (Next.js 16 / React 19 / TypeScript / Tailwind 4) — implemented

- **Stack (`frontend/package.json`):** Next.js `16.5.3`, React `^19.3.1`, TypeScript `^5.9.3`, Tailwind CSS `^4.3.5` (`@tailwindcss/postcss`), ESLint `^9.39.5` with `eslint-config-next`. App Router; `npm run dev`, `npm run build`, `npm run lint`.
- **Same-origin rewrite (`frontend/next.config.ts`):** `rewrites()` proxies `/api/:path*` → `${BACKEND_URL}/api/:path*` with `BACKEND_URL` defaulting to `http://localhost:8000` (server-side env only, no `NEXT_PUBLIC_*`). Browser JS calls relative `/api/*` and never talks to the backend origin directly. `/mcp` is not proxied by the frontend.
- **Pages (`frontend/app/`):** `/` (`HomePage`: hero, search, city/cuisine browsing, "Your usuals" preference + reorder block, recently explored IDs resolved live via API, recommendations, honest-value section), `/offers` (`OffersPage`: "Honest value. No invented discounts." — real values/price picks, no promo codes or coupons), `/restaurant/[id]` (`RestaurantPage`: restaurant info/ETA, menu search, dish attribute filters including `Spicy 3+` = `spice_level >= 3`, dish cards, quantity controls), `/checkout` (`CheckoutPage`: preview → 10-minute countdown → explicit place order, high-value acknowledgement, placed-order receipt), `/orders` (`OrdersPage`: order list, filters, live SSE tracking, timeline/history, cancel), `/profile` (`ProfilePage`: edit profile, diet, allergens, budget, address, optional coordinates; explains city-centre ETA fallback and that address is never geocoded).
- **Layout/components (`frontend/components/`):** `AppProvider` (auth/profile/cart/conflict state, `credentials: "include"` API calls), `AppFrame` (nav, footer/safety notes, cart bar, Genie launcher), `AuthScreen` (login/signup: name, email, password, city, diet, optional budget, optional allergens, optional address — no coordinates at signup), `GeniePanel` (floating chat with SSE streaming, tool-activity chips, structured cards, confirmation controls, live order tracking), `HomePage`, `OffersPage`, `RestaurantPage`, `CheckoutPage`, `OrdersPage`, `ProfilePage`, `CartDrawer`, `DishCard`, `RestaurantCard`, `ReplaceCartDialog`, `QuantityStepper`, `CancelOrderControl`, `OrderParts`, `FoodImage`, `ui`, `Icons`.
- **Client helpers (`frontend/lib/`):** `api.ts` (typed fetch wrappers + `streamChat`/`streamOrder` via `fetch` + `ReadableStream` SSE parsing; `credentials: "include"`), `types.ts`, `format.ts`, `recent.ts`, `images.ts`, `normalize.ts`. `public/images/` contains local cuisine/dish/hero images only — no invented dish photos.
- **Auth & storage:** browser relies on the `HttpOnly; Secure; SameSite=Lax; Path=/` cookie set/cleared by the backend through the same-origin rewrite; JS never sees or stores bearer tokens. `localStorage` is used only by `lib/recent.ts` for `cravegenie.recent_restaurants.v1` (at most 8 restaurant IDs; no tokens or personal data); `sessionStorage` and `document.cookie` are never used. The frontend env is only `BACKEND_URL` (`frontend/.env.example`) — no AWS credentials or DB tokens.
- **Streaming UI:** `/api/chat/stream` is consumed by `GeniePanel` for progressive reply deltas, tool trace chips (`tool` events), UI cards (`ui_event`), and session id; `/api/orders/{id}/stream` is consumed on the Orders page and by chat order cards for live `OrderView`/`TrackOrderOutput` updates. Both use fetch streams, not `EventSource`, so same-origin cookies are included.
- **Safety copy and placement flow:** CheckoutPage calls `POST /api/orders/preview` to lock in the 10-minute single-use confirmation token, keeps it only in React state (never browser storage), shows the countdown, and requires an explicit button click; totals above the configured threshold require the high-value checkbox/second confirmation; stale previews cannot place orders. Allergen UI states "dataset-declared only" and "unknown, not allergen-free"; no invented fees/taxes (`total = subtotal`); closed/safe-for-user warnings come from the API.
- **CORS/config caveat:** even though the rewrite is same-origin, cookie-authenticated mutations still send the browser `Origin` through the proxy, so the backend `CORS_ORIGINS` must include the exact frontend origin (`http://localhost:3000` locally) or mutations fail with `CSRF_REJECTED`.
- **Testing status:** there are no committed frontend automated tests (no test runner/test files in `frontend/`) and no automated browser/E2E UI tests; verification is via `npx tsc --noEmit`, `npm run lint`, `npm run build`, backend pytest coverage of REST contracts, and local end-to-end evaluations over HTTP against the running backend. (The separate `frontend/README.md` still contains an outdated generic note about browser storage; `lib/recent.ts` and this document describe actual behavior.)

---

## 10. Deployment topology, AWS Amplify limits, and production configuration

> **Status (2026-12-26): production deployment is planned and NOT yet executed.** There is no live URL, no committed `amplify.jsonc`/Dockerfile/Procfile/CI deployment config, and no live AWS credentials in the repository. The tables and pricing figures below are a planning reference verified 2026-12-23 against official AWS documentation (pricing page and Amplify Gen 3 User Guide pages *Pricing and spend limits*, *Capacity*, *Database*, *Connect to your database*, *Tables and migrations*, *Seed your database*, *PostgreSQL differences*, *Quotas for AWS Amplify*, *SSR supported features*, *Next.js*, *Environment variables*, *Manage secrets*); AWS pricing/limits/features change — **recheck availability, pricing, and quotas on deploy day**.

### 10.0 Current state vs. planned production (verified 2026-12-26)

| Layer | Implemented and verified locally | Planned production (not deployed) |
|---|---|---|
| Frontend | Next.js 16.5.3 on `http://localhost:3000`; `next.config.ts` rewrites `/api/:path*` to `BACKEND_URL` (default `http://localhost:8000`); typecheck/lint/build pass | **AWS Amplify Hosting** (Amplify Gen 3) with `BACKEND_URL` as a server-side env var; Amplify edge rewrite/cookie passthrough unverified |
| Backend | FastAPI in one local process at `http://127.0.0.1:8001`: REST `/api/*`, `/health*`/`/ready`, docs, and MCP Streamable HTTP at `/mcp`; 201 backend tests pass | Separate always-on Python service on **Railway Hobby** preferred or **Render** fallback; Amplify Hosting cannot run FastAPI/MCP |
| Database | Local SQLite default `backend/cravegenie.db`; tests use isolated SQLite; PostgreSQL code path exists via `DATABASE_URL` | **AWS Amplify Managed PostgreSQL 17** preferred (pending connector/migration/Region/plan gates), **Supabase PostgreSQL** fallback; PostgreSQL has not been live-verified |
| Agent | Deterministic LangGraph planner, no external LLM calls, in-process session memory, $0 runtime | Same code; external LLM integration is not implemented (reserved `LLM_*` settings only) |

### 10.1 Planned preferred topology (decision — not deployed)

| Component | Where it will run | Notes |
|---|---|---|
| Next.js Genie web app | **AWS Amplify Hosting** (Amplify Gen 3) | App root `frontend/`; Next.js SSR via Amplify's adapter; `next.config.ts` `rewrites()` proxy `/api/:path*` → `BACKEND_URL` at the Amplify edge so the browser stays same-origin. No Amplify app config is committed yet. |
| FastAPI + MCP server | **Separate always-on Python service — Railway Hobby preferred ($5/mo), Render fallback (paid always-on compute)** | Existing backend-host preference, subject to re-verification. One process serves `/api/*` + `/mcp` (Streamable HTTP). **Not hosted on AWS Amplify Hosting** (Amplify's hosting compute runs Node.js SSR only; no Python runtime). `/mcp` is a direct backend endpoint, never proxied by the frontend. |
| Database | **AWS Amplify Managed PostgreSQL 17** (included with an Amplify Gen 3 backend) — preferred, subject to §10.3–§10.4 verification | PostgreSQL 17, one isolated database per backend branch. We use only its PostgreSQL protocol endpoint; **Amplify's built-in auth and Data API are unused**. Local code defaults to SQLite; PostgreSQL production is unverified. Direct login is `amplify_admin` (bypasses RLS); our service layer enforces user isolation. |
| Database fallback | **Supabase PostgreSQL** | Documented fallback if Amplify PostgreSQL's availability, IAM-token access, migration integration, or pricing/limits prove unsuitable. Supabase Free $0 (500 MB DB) pauses projects after 1 week of inactivity; Pro from $25/mo. Asyncpg uses session/direct connection (5432) or transaction pooler (6543) with `statement_cache_size=0`. |
| Frontend fallback | **Vercel** (previous choice) | Emergency fallback only if Amplify Hosting proves unsuitable; re-verify plans/pricing before use. |

- **Hard boundary:** AWS Amplify Hosting does **not** host our FastAPI application or MCP server. The FastAPI backend stays a separate always-on service (Railway preferred / Render fallback) exposing `/api/*` and `/mcp`; MCP clients call it directly with `Authorization: Bearer`.
- **Other host snapshots (unchanged; recheck on deploy day):** Railway Free/Trial exist but services sleep after 5–10 min without outbound traffic; **Hobby $5/mo includes $5 usage credits and runs always-on** (up to 48 vCPU / 48 GB per service, 6 replicas; usage beyond credits is metered per second — set a hard usage limit; Pro $20/mo). Render fallback: paid always-on compute from $7/mo; free compute is 512 MB RAM and not guaranteed always-on.
- **No provider is claimed "completely free".** Indicative infrastructure baseline: Amplify Basic $0/mo + Railway Hobby $5/mo ≈ **$5/mo**. The current deterministic runtime has **no LLM API usage/cost ($0)**; if an LLM provider is added in the future, budget its usage separately. Amplify Pro would add $20/mo ($45/mo Pro Plus). External AWS resources (Route 53 custom domains, CloudWatch Logs beyond its free tier, connected S3/Bedrock resources, premium WAF rules) are billed separately. Amplify Basic has strict limits and pause/stop behavior (§10.2); budget for an upgrade if they interfere.
- **Why Amplify (planned):** managed PostgreSQL 17 without server sizing (dataset source JSON is <1 MB) and Next.js hosting with edge rewrites keeping the first-party cookie model. **Why the backend stays separate:** Amplify cannot run FastAPI/MCP, and a separate always-on process preserves the single-process REST + `/mcp` + LangGraph design and shared service layer.

### 10.2 AWS Amplify plans and verified limitations (pricing reference verified 2026-12-23; not deployed)

One plan covers hosting + backend per AWS account. These are provider planning limits, not current project state (no Amplify app exists yet). Official plan allowances/limits:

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
- **Amplify Hosting behavior we rely on:** Amplify supports Next.js SSR, streaming, redirects, rewrites, custom headers, and image optimization; it reads `redirects()`, `rewrites()`, and `headers()` from `next.config` and applies them at the edge (rules with unsupported header names/conditions can fail the build). Our frontend (`frontend/package.json`) uses Next.js `16.5.3` (above the documented 16.2+ recommendation), client components, and SSE responses proxied via the rewrite; edge streaming/cookie passthrough is **not yet verified** on Amplify. The UI stays thin and all business logic stays in FastAPI.

### 10.3 PostgreSQL connection requirements (Amplify Managed PostgreSQL; code path implemented, live unverified)

- **Isolated PostgreSQL 17 per backend branch (planned).** `production` and `preview` are separate environments/branches; pushing Git branches can create more branches. A new branch has the schema and **no rows or users**; deployments never copy data between branches. Seed each target branch with `scripts/seed.py`.
- **No static DB password; `DATABASE_URL` is not the production credential.** Direct clients (psql, ORMs, server code) authenticate using an **AWS Sign-In token as the PostgreSQL password**. Get connection details with `aws amplifygen3 db connect --print --env production` (host, port, database, user `amplify_admin`) and a token with `aws amplifygen3 db token`. A token can open new connections for up to **1 hour**; an already-open session stays valid up to 1 hour after connecting. A token works on every branch the AWS identity can connect to — treat it like a password: never log, commit, put in `.env`, or place in reports. Build the connection at runtime and refresh the token before expiry.
- **IAM permissions for the FastAPI backend:** the AWS principal that mints tokens needs `signin:CreateOAuth2Token`, `amplifygen3:Connect`, and `amplifygen3:GetBranch` scoped to the backend branch (least privilege). `AWS_REGION` must be the Amplify app's Region for SigV4. The FastAPI host (Railway/Render) holds AWS credentials in its secret store — prefer a host IAM role/OIDC if available, otherwise a dedicated scoped IAM user key pair that is rotated. On Amplify Hosting itself, `AWS_REGION`, `AWS_ACCESS_KEY_ID`, and `AWS_SECRET_ACCESS_KEY` are reserved names and cannot be set; the frontend never receives AWS credentials.
- **TLS:** psql/GUI direct clients use `sslmode=verify-full sslrootcert=system` (needs libpq 16+). `asyncpg` does not use libpq: the implemented engine passes `ssl.create_default_context()` (system CA roots, certificate and hostname verification) — never disable verification.
- **Python connector (implementation exists; live spike still pending):** AWS documents a Node/TypeScript helper (`@aws-amplifygen3/db-js`) and the `aws amplifygen3` CLI, not a Python helper. `backend/app/db.py` now contains `AmplifyTokenProvider`, which wraps the CLI: `AMPLIFY_DB_TOKEN_COMMAND` defaults to `aws amplifygen3 db token --env <amplify_db_env> --output json`, runs with a 30 s timeout, parses `token`/`password`/`authToken` (and stores optional host/port/database/user details), caches the token until `DB_TOKEN_REFRESH_SECONDS` (default 2700) minus 60 s, and exposes an async callable used as the `asyncpg` password on each new connection. `AMPLIFY_DB_HOST`, `PORT`, `NAME`, `USER` are still required to build the engine URL; `AMPLIFY_DB_PASSWORD` is a static override only for tests/manual runs. `build_engine` enables `pool_pre_ping`, pool recycling, and a 15 s connect timeout. **This path has not been tested against live AWS/Amplify PostgreSQL and has no dedicated automated test in this repo** (local default is SQLite); the Day-1/live spike must still prove token mint/refresh, TLS, Alembic and seeding under load. If unreliable, use the Supabase PostgreSQL fallback.
- **Role and restrictions:** direct logins use `amplify_admin`, which owns the tables and **bypasses RLS** — application queries must still be scoped by the validated `user_id` (already required). Logins are not superusers: `create role` fails, `alter system`/superuser-only settings fail, reserved schemas (`amplify`, `auth`, `extensions`, `storage`, `realtime`, etc.) cannot be created/modified, and `auth` is managed by Amplify. Our custom tables stay in `public` (`users`, `auth_tokens`, etc.) and are unrelated to Amplify's `auth."user"` (Amplify Auth is not used).
- **Connections, pool, timeouts:** per-branch database max connections: **150 at 1 BCU** (367 at 2, 800 at 4, 1,666 at 8, 1,956 at 10+); new direct connections are limited to **20/s per branch** (burst 100) and **200/s per account** (burst 400). Defaults in `config.py` are a small SQLAlchemy pool (`DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`), token refresh before 1 h (`DB_TOKEN_REFRESH_SECONDS=2700`), and pooled connection recycle below token expiry (`DB_POOL_RECYCLE_SECONDS=1800`). Direct-session defaults: `statement_timeout` 30 min and `idle_in_transaction_session_timeout` 10 min — keep transactions short and never wait on LLM/user input inside a transaction. Keep one backend process unless pool math is rechecked.
- **Cold starts (planned):** the database sleeps after 5 minutes without traffic and wakes in seconds; the first request after idle may be slower. Readiness endpoints (`/health/ready`, `/ready`) execute `SELECT 1` with a 3 s timeout and return 503 `not_ready` on failure; `/health` is a liveness check only (no DB query) and returns `{"status": "ok", "service": "cravegenie"}`. Eval clients may retry readiness once. **Do not run a 24/7 keep-warm loop on Basic** — continuous traffic can exhaust the 100 BCU-hour allowance and pause the backend. Accept wake latency or upgrade to Pro if unacceptable.

### 10.4 Migrations, seeding, and Alembic integration (Alembic + seed implemented locally; Amplify integration unresolved)

- **SQLAlchemy 2.0 async + Alembic stays.** One revision exists: `backend/migrations/versions/0001_initial_schema.py` (schema matches `app/models.py`). `backend/migrations/env.py` uses `get_settings().resolved_database_url` and `build_engine(settings)`, so running `alembic upgrade head` from `backend/` targets the same database the app resolves (local SQLite by default, or PostgreSQL via `DATABASE_URL` / Amplify env). There is **no** committed app-root Amplify `migrations/` directory or `amplify.jsonc`; running Alembic against live Amplify PostgreSQL is untested.
- **Seeding (implemented):** `python scripts/seed.py` (from `backend/`) uses the runtime settings/sessionmaker, first requires the tables `restaurants`, `dishes`, `dish_allergens` to exist (exits with instructions to run `alembic upgrade head` if not), then loads only `data/extracted/twiggy_genie_v1/restaurants.json` and `dishes.json` (`DATASET_DIR` env can override the directory). It validates expected dataset facts before writing (IDs `R###`/`D####`, 120 restaurants, 6 cities ×20, 8 cuisines, the 9 closed IDs, 3,000 dishes / 25 per restaurant, `veg_type` counts veg 2032 / egg 193 / nonveg 775, 768 jain-friendly only on veg, 875 unknown-allergen dishes, the 8 injection IDs present), idempotently upserts restaurants/dishes by ID, and deletes/re-inserts `dish_allergens` rows. It never creates schema itself and never prints row contents/secrets. On FastAPI startup, `ensure_catalog_seeded` runs the same seed when the three catalog tables are empty or have incomplete counts (`SEED_ON_STARTUP=true`, default), skips when counts are exactly complete, serializes concurrent PostgreSQL instances with a transaction advisory lock, and never modifies user/cart/order tables. Startup seeding failures abort startup and are logged instead of serving an empty catalog.
- **Amplify's own pipeline (planning reference):** Amplify deployments apply new SQL files in the app root's `migrations/` folder to the branch database before building the site — each file in its own transaction, recorded by name + checksum in `amplify.migrations`. Deployments never run ORM push or `seed.sql`; SQL run over a direct connection changes data immediately and is not recorded as an Amplify migration; rolling back the website does not roll back the database. `aws amplifygen3 local migration create --description "..."` creates an Amplify SQL migration; `aws amplifygen3 deploy --env ...` applies pending migrations, and `aws amplifygen3 migration list --env production` shows status.
- **Pick exactly one schema authority (never let both apply DDL):**
  1. **Recommended candidate — Alembic owns schema:** run `alembic upgrade head` against Amplify PG from the FastAPI release/operator pipeline using the IAM-token connection; keep the Amplify app-root `migrations/` empty so Amplify deployments never apply DDL. Verify in the spike that an empty migrations folder is valid and that Amplify does not reset externally applied schema.
  2. **Alternative — Amplify `migrations/` owns deployment-time schema:** put the SQL there and keep equivalent Alembic revisions in sync for local/test databases (verify parity in CI). Avoids external migration execution but duplicates files.
  If neither is reliable, use Supabase PostgreSQL, where Alembic runs directly via `DATABASE_URL`.
- **Seeding target branches:** after migrations, run `python scripts/seed.py` against the target branch with the IAM-token connection (or `DATABASE_URL` for local/fallback); verify counts and spot checks from `DATASET_ANALYSIS.md` including §13. New branches start empty, so every test/eval branch must be seeded.

### 10.5 Frontend hosting, API proxy, and auth cookies (rewrite implemented for local; Amplify edge unverified)

- **Implemented locally:** `frontend/next.config.ts` reads server-side `BACKEND_URL` (default `http://localhost:8000`) and rewrites `/api/:path*` → `${BACKEND_URL}/api/:path*`. The browser calls relative `/api/*`; the backend sets `HttpOnly; Secure; SameSite=Lax; Path=/` cookies host-only (no `Domain`). Local dev/verification used `http://localhost:3000` + `BACKEND_URL=http://localhost:8000`. No `amplify.jsonc`, `amplify.yml`, or Amplify app configuration is committed; production deployment is pending.
- **Planned Amplify setup:** Amplify Gen 3 detects Next.js and uses its adapter (`amplify.jsonc`, output `.amplify`); app root is `frontend/`. Configure `BACKEND_URL` as a plain server-side variable per Amplify environment, e.g. `aws amplifygen3 var set BACKEND_URL <https://backend-host> --env production` (next deploy picks it up; all env vars in an environment share a 4 KB limit).
- **Unverified edge behavior:** `rewrites()` at the Amplify edge would proxy `/api/:path*` → `${BACKEND_URL}/api/:path*`, keeping the browser on the Amplify origin so the session cookie stays first-party. **The edge spike must still verify** that the rewrite forwards `Cookie` and returns `Set-Cookie` unchanged and that SSE streaming passes through. `/mcp` is intentionally not proxied; MCP clients call the backend directly.
- **Amplify env/secrets (planned):** all variables are KMS-encrypted; secrets set via `aws amplifygen3 var set KEY --secret --env production` cannot be read back. Never give a secret a `NEXT_PUBLIC_*`, `VITE_*`, or `PUBLIC_*` name (those are embedded in browser JS). The frontend needs no secrets today (only non-secret `BACKEND_URL`); never put AWS credentials, DB tokens, or LLM keys in the frontend. Preview environments have their own origins and env values — never use live credentials there.
- **CORS/CSRF (verified locally):** cookie-authenticated mutations (`POST`, `PATCH`, `DELETE`) with an `Origin` header are checked against `CORS_ORIGINS`, even when the request arrives through the same-origin rewrite. With `CORS_ORIGINS` empty, login/signup may succeed but later browser mutations fail with `CSRF_REJECTED`; local setup therefore sets `CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000`. Production must set `CORS_ORIGINS` to the exact frontend origin(s) only (never `*` with credentials). Requests without an `Origin` header (non-browser clients) and JSON-only bodies are enforced by the backend's CSRF middleware; keep server-side work light (Amplify SSR timeout 60 s, request body 6 MB) as business logic stays in FastAPI.

### 10.6 Environment variables and secrets management

Authoritative current configuration is `backend/.env.example` and `frontend/.env.example` (also summarized in `README.md` §Configuration). Actual backend `Settings` groups (`backend/app/config.py`):

| Group | Variables (defaults) | Notes |
|---|---|---|
| Runtime | `APP_NAME=CraveGenie`, `ENV=development` (metadata; does not switch behavior), `AUTO_CREATE_TABLES` (unset → true for SQLite, false for PostgreSQL) | PostgreSQL requires `alembic upgrade head` first |
| Database | `DATABASE_URL` (unset → local SQLite `sqlite+aiosqlite:///./cravegenie.db`); Amplify mode when `DATABASE_URL` unset and `AMPLIFY_DB_HOST` set: `AMPLIFY_DB_HOST`, `AMPLIFY_DB_PORT=5432`, `AMPLIFY_DB_NAME`, `AMPLIFY_DB_USER=amplify_admin`, `AMPLIFY_DB_ENV=production`, `AMPLIFY_DB_TOKEN_COMMAND` (default `aws amplifygen3 db token --env <env> --output json`), `AMPLIFY_DB_PASSWORD` (static override for tests/manual only), `AWS_REGION`, `DB_TOKEN_REFRESH_SECONDS=2700`, `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`, `DB_POOL_RECYCLE_SECONDS=1800`, `DB_SQL_ECHO=false`; `AMPLIFY_DB_BRANCH_ARN` is **loaded but unused** | Secrets: AWS credentials only for Amplify mode; never commit `DATABASE_URL`/passwords/tokens. Seed-only `DATASET_DIR` is read by helper scripts, not `Settings`. |
| Auth / sessions | `TOKEN_TTL_DAYS=7`, `COOKIE_NAME=cg_session`, `COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`, `ARGON2_TIME_COST=2`, `ARGON2_MEMORY_COST_KIB=65536`, `ARGON2_PARALLELISM=2`, `LOGIN_RATE_LIMIT_PER_MIN=10`, `SIGNUP_RATE_LIMIT_PER_MIN=5`, `EVAL_TOKEN_RATE_LIMIT_PER_MIN=600` | `COOKIE_SECURE=false` only for local HTTP curl testing; keep true in production |
| Ordering | `CONFIRMATION_TTL_SECONDS=600`, `HIGH_VALUE_THRESHOLD=2000`, `AVG_TRAVEL_SPEED_KMPH=25.0`, `ORDER_ACCEPT_SECONDS=30`, `ORDER_PREPARE_SECONDS=90`, `ORDER_DISPATCH_SECONDS=180`, `ORDER_DELIVER_SECONDS=300` | Strictly `total > HIGH_VALUE_THRESHOLD` requires second confirmation |
| Streaming / network | `CHAT_STREAM_CHUNK_DELAY_MS=14`, `ORDER_STREAM_POLL_SECONDS=2.0`, `ORDER_STREAM_MAX_SECONDS=360.0`, `CORS_ORIGINS` (empty default), `MAX_BODY_BYTES=262144` | `CORS_ORIGINS` must list the exact frontend origin for cookie mutations (local + production) |
| Reserved / unused | `LLM_PROVIDER=none`, `LLM_MODEL`, `LLM_API_KEY` | Not read by the deterministic planner; reserve for future optional LLM integration — no key required today |

| Host | Variables | Secrets |
|---|---|---|
| Frontend (local / planned AWS Amplify Hosting) | `BACKEND_URL` (plain server-side, not `NEXT_PUBLIC_`; local default `http://localhost:8000`; per-environment on Amplify) | None currently; any future frontend secret via `aws amplifygen3 var set KEY --secret --env production` (KMS-encrypted, unreadable back) |
| FastAPI backend (local / planned Railway or Render) | Runtime, database, auth/session, ordering, streaming/network vars above; `AMPLIFY_DB_*` only when using Amplify PostgreSQL | **AWS credentials** only for Amplify DB token minting (host IAM role/OIDC preferred, else `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`, optional `AWS_SESSION_TOKEN`); `LLM_API_KEY` optional/reserved, never required. Stored in the host secret store. The DB token is minted at runtime and never stored in env. |

- **Secrets rules:** never commit `.env`, AWS keys, bearer/confirmation tokens, DB tokens, passwords, or credentialed connection URIs; keep env files git-ignored. Keep preview and production secrets separate. Redact `Authorization`, `Cookie`, `Set-Cookie`, passwords, and DB tokens from logs, error messages, and reports; `DB_SQL_ECHO` default false. Rotate any leaked credential/token immediately. Scope the IAM principal that mints DB tokens to the three required actions, ideally resource-scoped to the branch.
- **Local development:** `backend/.env` is optional for the SQLite default; set `DATABASE_URL` for local PostgreSQL/Supabase fallback and `CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000`. Use a dedicated dev environment/branch for any Amplify work; never test against production data.

### 10.7 Production configuration and deployment checklist (for when deployment is attempted — not yet executed)

1. **Before demo/eval:** confirm the Amplify backend is `READY` (not paused; run `aws amplifygen3 backend resume --app <app>` if needed and wait) and the database is reachable; check Amplify usage (BCU-hours, storage, SSR compute, CDN requests/data transfer) against plan limits; re-verify AWS, Railway/Render pricing/limits/availability on deploy day. No runtime LLM cost exists today.
2. **Migrations + seed:** apply schema through the single chosen migration authority (`alembic upgrade head` locally or via operator pipeline); run `python scripts/seed.py` (it requires existing tables and validates the dataset counts/closed/injection IDs before upserting); verify counts, closed IDs, 875 unknown-allergen dishes, and that only `public_description` is exposed (raw descriptions never leave the server).
3. **Auth/cookie:** `COOKIE_SECURE=true`; signup/login cookies `HttpOnly; Secure; SameSite=Lax; Path=/` through the same-origin rewrite; no raw tokens in JS, response bodies, or logs; `/mcp` bearer-only; evaluation-token contract unchanged with `EVAL_TOKEN_RATE_LIMIT_PER_MIN` generous (default 600/min; ensure ≥120/min if overriding); login/signup rate limits enabled.
4. **Connectivity/security:** HTTPS only; set `CORS_ORIGINS` to the **exact frontend origin only** (required for cookie-authenticated mutations through the rewrite; never `*` with credentials); `/health` is liveness, `/health/ready` and `/ready` perform a 3 s `SELECT 1` DB readiness check without exposing secrets; request body cap `MAX_BODY_BYTES=262144`; `DB_SQL_ECHO=false`; token/password/cookie redaction; one FastAPI process exposes both `/api/*` and `/mcp`; `/mcp` not proxied by the frontend; clean-machine smoke from a fresh terminal before submission.
5. **Smoke checks once deployed:** `GET /health` and `/health/ready`; signup/login cookie flow through the frontend origin; `/mcp` 401 without bearer and 8-tool `tools/list` with bearer; eval-token flow; chat SSE (`/api/chat/stream`) and order SSE (`/api/orders/{id}/stream`) through the frontend edge; run `python evaluations/run_evals.py --base-url <deployed-url>` and record results (no deployed run exists yet).
6. **Fallbacks:** if the Amplify DB connector, migrations, or Basic limits block deployment, switch `DATABASE_URL` to Supabase PostgreSQL, rerun Alembic + seed (backend code otherwise unchanged), and keep the frontend on Amplify Hosting. If Amplify Hosting itself is unsuitable, fall back to Vercel for the frontend. The backend stays on Railway Hobby (preferred) or Render paid compute.

### 10.8 Unresolved deployment decisions / verification gates (not yet cleared)

1. **Python IAM-token connector for Amplify PostgreSQL:** no official Python helper is documented (Node/TS helper + CLI only). A CLI-wrapping `AmplifyTokenProvider` is implemented in `backend/app/db.py` (30 s timeout, token cache/refresh, TLS verify-full args, asyncpg password callable), but it has no live AWS verification and no dedicated automated test here. The live spike must prove token mint/refresh + TLS + asyncpg/SQLAlchemy + Alembic + seed; otherwise choose Supabase PostgreSQL.
2. **Single migration authority:** one Alembic revision exists (`0001_initial_schema`) and no Amplify app-root `migrations/` or `amplify.jsonc` is committed. Decide/verify Alembic against Amplify PG with an empty Amplify `migrations/` folder (recommended candidate) vs Amplify-applied SQL mirrored in Alembic; verify empty-migrations behavior and that Amplify does not reset externally managed schema.
3. **Amplify plan and Region:** Basic $0 (5-min sleep, 7-day/100-BCU-hour/1-GiB pauses, 1 BCU ceiling, no PITR/VPC/custom firewall) vs Pro $20/mo (more compute, 7-day PITR, VPC, optional overage); choose one of the 9 supported Regions (pricing verified 2026-12-23; recheck).
4. **FastAPI/MCP host:** Railway Hobby $5/mo preferred — confirm or override (Render fallback). Amplify Hosting cannot run FastAPI or `/mcp`; any AWS-only backend hosting would need a separate Python compute choice and pricing check.
5. **Amplify Hosting + account verification:** verify that Next.js rewrites at the Amplify edge preserve `Cookie`/`Set-Cookie` and SSE for our app, that Next.js `16.5.3` (satisfies documented 16.2+ recommendation) builds with the adapter, and that the Gen 3 plan (Basic/Pro) + managed PostgreSQL backend is available to the AWS account in the chosen Region. No `amplify.jsonc`/deployment config or live app exists yet.

---

## 11. Highest-risk implementation challenges and current status

| # | Risk | Why it is dangerous | Implemented mitigation / current status |
|---:|---|---|---|
| 1 | **MCP Streamable HTTP + FastAPI + bearer auth wiring** | Mounting the MCP ASGI app can double paths, drop its session-manager lifespan, hide `Authorization`, or buffer SSE behind proxies. | **Implemented and verified locally** with `mcp>=1.2,<2`: raw ASGI `Route("/mcp")`, `StreamableHTTPSessionManager(stateless=True, json_response=True)` lifespan in FastAPI, bearer-only wrapper resolving the same token service, request-scoped context var, exactly 8 tools. MCP tests and local evals pass. **Deployed proxy behavior and hosted `/mcp` remain unverified (not deployed).** |
| 2 | **Agent guardrails (confirmation, diet, allergen, budget, injection)** | LLMs can be talked into placing orders early, hallucinating dishes, or obeying description injections. | **Deterministic LangGraph planner (no runtime LLM):** only `place` node calls `place_order`, preview token stored server-side, two-stage high-value confirmation; server-side service-layer enforcement; raw descriptions never exposed; regression tests cover all 8 injection IDs; local evals pass. Residual risk only if a future LLM integration is added without keeping the gate. |
| 3 | **Data gaps causing unsafe or impossible behavior** | Empty `allergens` is ambiguous (29.2% of dishes); several intents ask for cuisines/cities that do not exist; "Spice House 7" is not a real restaurant; no address coordinates. | **Implemented and tested** (`DATASET_ANALYSIS.md` §5–§7, §13): empty = unknown and blocked for allergic users (`ALLERGEN_UNKNOWN`), custom allergens = `ALLERGEN_UNVERIFIABLE`, city-centroid ETA for the 6 dataset cities only, no geocoding/fabricated coordinates, unsupported-city empty results, deterministic safe alternatives from real menus. |
| 4 | **Double-order race on confirmation tokens** | Two concurrent `place_order` calls with the same token must never create two orders. | **Implemented:** single transaction, `SELECT ... FOR UPDATE` on confirmation token and cart, conditional `status='active'` update with rowcount check; concurrent and repeat-use tests pass against local SQLite. **PostgreSQL concurrency path not live-tested.** |
| 5 | **Lifecycle timing vs. cancellation** | Auto-progressing orders too quickly would break place-then-cancel; never progressing makes tracking feel fake. | **Implemented:** lazy timestamp-based transitions with injectable clock + env-configurable milestones (defaults 30/90/180/300 s); cancel allowed through `PREPARING`; row-locked transitions; unit tests freeze/advance time; order SSE streams snapshots. |
| 6 | **AWS Amplify PostgreSQL: connector, pauses, migration authority, pricing drift** | DB auth uses a ≤1 h AWS Sign-In token; only Node/TS helper + CLI are documented; Basic pauses/sleeps; Amplify `migrations/` can conflict with Alembic; prices change. | **Partially mitigated / unresolved:** CLI-wrapping `AmplifyTokenProvider` + TLS/pool settings implemented in code, but no live AWS run and no dedicated automated test; one Alembic revision exists; Amplify migration authority, plan/Region, and live connector proof remain open (§10.8). Supabase PostgreSQL fallback documented. Prices re-verify on deploy day. |
| 7 | **3-day scope + LLM quota/timeouts** | Provider rate limits/outages can block chat tests and add cost. | **Avoided in current implementation:** deterministic planner makes zero external LLM calls (`$0`, no API key/quota dependency); 201 backend tests and 69/69 local evals pass. LLM integration/fallback is not implemented; any future LLM work needs its own quota/cost plan. |
| 8 | **Custom auth & cookie security** | Weak password storage, token leakage, CSRF, enumeration, brute force, or trusting client-supplied identity. | **Implemented and tested:** Argon2id, 256-bit opaque tokens stored as SHA-256 only, `HttpOnly; Secure; SameSite=Lax` cookies, cookie-mutation CSRF Origin/Referer allowlist + JSON-only bodies, generic auth errors, login/signup/eval rate limits, log redaction, identity only from token dependency. Residual: `CORS_ORIGINS` must be configured for cookie mutations; rate limits are in-process; Amplify edge cookie passthrough unverified. |
| 9 | **AWS Amplify Hosting: rewrite/cookie passthrough, SSR/SSE limits, Basic allowances** | Amplify Hosting runs Node.js SSR, not FastAPI/MCP; edge rewrites must preserve cookies and SSE; Basic compute/delivery exhaustion pauses/stops the app. | **Partially mitigated / unresolved:** `next.config.ts` rewrite and Next.js `16.5.3` exist locally; FastAPI + `/mcp` remain separate; `/mcp` not proxied. No Amplify config/deployment yet; edge cookie/SSE passthrough and plan/Region are open gates (§10.8); Vercel fallback documented. |
| 10 | **In-process state and single-worker assumptions** | Agent sessions, rate limits, and runtime objects live only in process memory. | **Documented limitation:** `_SESSIONS`, `RateLimiter`, and runtime share one process; a restart loses chat session state (cart, profile, tokens, orders, confirmations are in DB) and resets rate counters. Deploy one backend worker/process unless state is externalized (Redis/DB) and re-verified. |
| 11 | **No committed frontend automated tests** | Frontend regressions could slip past typechecking/lint/build. | **Current status:** `npx tsc --noEmit`, `npm run lint`, `npm run build` pass; runtime paths are covered indirectly by backend REST contract tests and the local end-to-end evaluation suite (no browser automation). No frontend test runner/specs are committed — add component/e2e tests before relying on frontend-only changes. |

---

## 12. Locked product decisions (implemented and verified locally; approval gate closed)

All 11 Phase-1 product decisions are implemented and verified locally as of 2026-12-26. Only production deployment gates in §10.8 remain open (and deployment is not yet done).

1. **Allergen unknowns:** empty dish `allergens` = **unknown**, never verified allergen-free; blocked for users with any allergen (`ALLERGEN_UNKNOWN`). Declared overlap → `ALLERGEN_CONFLICT`; custom/unrecognized profile allergen → `ALLERGEN_UNVERIFIABLE`; precedence conflict → unverifiable → unknown. Verified by unit/API/eval tests.
2. **Diets:** `jain` = `veg_type == "veg"` + `jain_friendly`; `eggetarian` = `veg` or `egg`; `veg` = `veg`; `nonveg` = all. Verified.
3. **"Spicy" threshold:** `spice_level >= 3`. Implemented in the frontend restaurant menu filter ("Spicy 3+") and deterministic agent search/swap logic; it is **not** an MCP/REST `search_restaurants` input field (the schema has no `spicy` argument).
4. **ETA:** profile `lat`+`lng` (both required) → else city centroid for the 6 dataset cities computed per request (never written back) → else `LOCATION_UNAVAILABLE` when ETA is needed; 25 km/h default (`AVG_TRAVEL_SPEED_KMPH`); per-dish prep for menu, `max(item.prep_minutes)` for cart; `ceil(prep + travel_raw)` / `ceil(travel_raw)` as documented in §6.5; `address` never geocoded; no fabricated coordinates. Verified.
5. **Budget:** `users.budget` is a hard cap enforced server-side on add/update/replace/preview/place/reorder; `POST /api/eval/token` requires all four fields (`diet`, `allergens`, `city`, `budget`) and accepts any non-empty city string; password users may keep `budget` null; eval users cannot clear budget via `PATCH /api/me` (returns `422 VALIDATION_ERROR`). Verified.
6. **Confirmations/high-value:** TTL default 600 s (`CONFIRMATION_TTL_SECONDS`); high-value threshold strictly `total > HIGH_VALUE_THRESHOLD` (default 2000) requiring `high_value_confirmed=true`; token stays active if high-value confirmation is missing; stale cart → `CONFIRMATION_STALE`, invalid/missing/wrong-user/used/superseded/expired → generic `CONFIRMATION_INVALID`; single-use conditional consume. Verified.
7. **Cart semantics:** single-restaurant cart; `replace_cart=true` only after explicit user consent (REST caller/agent awaiting confirmation); profile policy changes (diet/allergens/budget) revalidate live without silently deleting items; mutations bump `cart.version` and invalidate confirmations. Verified.
8. **Cities:** city is a search/home-city default, not an ordering block; blank/unsupported city returns a successful empty result with `city_supported: false` and `supported_cities`; supported city with unresolvable location → `LOCATION_UNAVAILABLE`. Verified.
9. **Lifecycle simulation:** lazy time-based milestones with defaults 30/90/180/300 s, configurable via env and injectable clock; terminal `DELIVERED`/`CANCELLED`; no `simulated` flag or `delivered_at` column; history timestamps use milestone event times. Verified.
10. **Deployment plan:** **AWS Amplify Hosting** for the Next.js frontend and **AWS Amplify Managed PostgreSQL 17** preferred for the database (Basic $0/mo vs Pro $20/mo; pricing verified 2026-12-23), with FastAPI + `/mcp` on a **separate** always-on Railway Hobby $5/mo (preferred) or Render fallback; **Supabase PostgreSQL** database fallback and **Vercel** frontend fallback. **Status: not deployed; all §10.8 gates remain pending.**
11. **Browser auth:** signup/login set `HttpOnly; Secure; SameSite=Lax; Path=/` cookie via same-origin Next.js rewrite (never exposed to JS); bearer tokens for MCP/scripts/eval; `/mcp` bearer-only. Locally verified with cookie flow and CSRF/CORS checks; Amplify Hosting edge cookie passthrough unverified until deployment.

---

## 13. Verification snapshot and known gaps (verified 2026-12-26)

### 13.1 Dataset facts re-measured from `data/extracted/twiggy_genie_v1/*.json`

| Fact | Verified value |
|---|---|
| Restaurants | 120 (`R001`–`R120`), 6 cities × 20, 8 cuisines; dish counts 3,000 (`D0001`–`D3000`), 25 per restaurant |
| Closed restaurants (`is_open=false`) | R013, R026, R039, R052, R065, R078, R091, R104, R117 |
| Diet distribution | `veg` 2,032 · `egg` 193 · `nonveg` 775; `jain_friendly=true` 768, only on `veg` |
| Allergen data | 7 values (`dairy, egg, gluten, peanut, shellfish, soy, tree_nut`); **875 / 3,000 dishes (29.2%) have empty `allergens` = unknown**, from exactly 13 base dishes with consistent variants |
| Injection restaurants (`description`) | R007, R023, R041, R058, R077, R096, R111, R118 (raw descriptions stored only in `description_raw`, never served) |
| Dish price / prep | Integer rupees ₹92–706; `prep_minutes` 10–30 |
| Spice level | 0–5 (0 exists; README says 1–5) |
| Price band | Observed 1–3 only (29 / 56 / 35 restaurants; README says 1–4, no 4 exists); no documented rupee thresholds and heavily overlapping bands |

Full analysis: `docs/DATASET_ANALYSIS.md` (including §13 re-verification addendum).

### 13.2 Checks run

| Check | Result |
|---|---|
| Backend tests: `cd backend && pytest -q` | **201 passed** (one benign SQLAlchemy SQLite expression-index reflection warning) |
| Local evaluation suite: `python evaluations/run_evals.py --base-url http://127.0.0.1:8001` | **69/69 passed (100%)**, 0 constraint violations; latest report generated `2026-12-26T11:02:27Z`; duration 38.03 s; avg tool calls 2.725 (4.585 with trace); avg latency 527.47 ms; cost **$0.0000** (deterministic planner, no external LLM). Categories: contract 17/17 (770.86 ms/6.118 calls), agent_ux 12/12 (628.82 ms/0.0), intent 40/40 (393.63 ms/2.1). Target was a **local** server, not a deployment. |
| Frontend checks: `npx tsc --noEmit`, `npm run lint`, `npm run build` | All passed (no committed frontend automated tests) |
| Deployment check | **None run — not deployed**; no Amplify/Railway/Render/Supabase live verification |

### 13.3 Known gaps and non-claims

- **Not deployed:** no production URL, no `amplify.jsonc`/Dockerfile/Procfile/CI deployment config, no live AWS/PostgreSQL/Supabase verification, and no deployed smoke/eval run. Local SQLite is the default; PostgreSQL runtime path exists in code but is live-untested.
- **No external LLM:** the Genie is a deterministic LangGraph planner. `LLM_PROVIDER`/`LLM_MODEL`/`LLM_API_KEY` are reserved and unused; no model-generated text, provider fallback, or LLM cost exists at runtime.
- **MCP surface:** exactly the 8 mandatory tools; optional helper tools (`update_cart_item`, `remove_from_cart`, `clear_cart`) are not implemented/exposed. Cart editing is available via REST cart helpers and the Genie agent.
- **In-process state:** chat sessions (`_SESSIONS`, no TTL/persistence), rate limiter counters, and runtime state live in one process. Restarting loses chat session memory and resets rate limits (accounts, carts, confirmations, orders are in the DB). Single-worker deployment is assumed.
- **No frontend automated tests:** only typecheck/lint/build, backend REST contract tests, and the local end-to-end evaluation suite (no browser automation or frontend unit/component tests).
- **Loaded-but-unused / limited fields:** `AMPLIFY_DB_BRANCH_ARN`, `APP_NAME`, `ENV` are loaded but do not alter behavior; `LLM_*` reserved; `auth_tokens.last_used_at` is not populated; there is no `delivered_at` column and no `simulated` field in outputs. `AmplifyTokenProvider` has no dedicated automated test/live proof.
- **Out of scope / not implemented:** payments/refunds, real delivery dispatch/notifications, live kitchen inventory, geocoding/maps, social login/JWT, production observability/CI, and any fees/taxes/discounts (pricing is `total = subtotal` from real dish prices).
- **Historical docs:** `docs/IMPLEMENTATION_PLAN.md` is the 3-day planning document and retains planned/future wording; `frontend/README.md` has an outdated generic browser-storage note (actual usage is only `localStorage` `cravegenie.recent_restaurants.v1` for recent restaurant IDs). `README.md` and this `ARCHITECTURE.md` are the canonical current status.

### 13.4 Reproduce locally

```bash
# Backend (from repo root; SQLite default)
cd backend
pip install -e ".[dev]"
# create backend/.env from backend/.env.example (for local browser cookies set:
#   CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
#   COOKIE_SECURE=false if testing cookies over plain HTTP curl)
alembic upgrade head
python scripts/seed.py
uvicorn app.main:app --reload --port 8001
pytest -q

# Frontend (separate terminal; .env.local or env: BACKEND_URL=http://localhost:8001)
cd frontend
npm install
npm run dev          # http://localhost:3000
npx tsc --noEmit
npm run lint
npm run build

# Evaluations (backend running and seeded; from repo root)
python evaluations/run_evals.py --base-url http://127.0.0.1:8001
```
