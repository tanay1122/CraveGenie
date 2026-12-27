# CraveGenie — Your Cravings. One Intelligent Genie.

**Order food from any AI assistant, over MCP.**

**Live demo:** <https://crave-genie.vercel.app/> · **Backend API + MCP:** <https://cravegenie-api-nwy6.onrender.com/> (MCP at `/mcp`) · **GitHub:** <https://github.com/tanay1122/CraveGenie>

CraveGenie is a complete food-ordering platform built on top of a verified dataset of
120 restaurants and 3,000 dishes across 6 Indian cities. It ships as three parts in one
repository:

1. **Commerce API + custom auth** — Python FastAPI + SQLAlchemy 2.0 (async) + Alembic.
   Argon2id passwords, opaque 256-bit bearer tokens stored only as SHA-256 hashes, and
   first-party `HttpOnly; Secure; SameSite=Lax` browser cookies.
2. **Remote MCP server** — official Python MCP SDK, **Streamable HTTP at `/mcp`**, with
   all 8 mandatory tools and per-user bearer-token auth using the same token validator
   and service layer as REST.
3. **Genie web app** — Next.js 16 (App Router) + TypeScript + Tailwind CSS v4, with a
   red/white food-delivery UI, streaming Genie chat with a visible tool-call trace,
   preference memory/reorder, and live order tracking pushed over SSE.

Every business rule exists once, in `backend/app/services/`. REST, MCP, and the Genie
agent are thin adapters over those shared services.

---

## Project status (verified 2026-12-27)

**Deployed and live:** frontend on Vercel (<https://crave-genie.vercel.app/>), FastAPI + MCP backend on Render (<https://cravegenie-api-nwy6.onrender.com/>), PostgreSQL database on Supabase. Live smoke checks, cookie auth through the Vercel proxy, MCP checks, and the full 69-case evaluation suite passed against production on 2026-12-27.

| Area | Status | Evidence |
|---|---|---|
| Commerce API + custom auth | **Implemented; live** | FastAPI app in `backend/app/`; `pytest -q` → **221 passed**; eval `contract` 17/17; live `/health/ready` → `{"status":"ready","database":"ok"}`; live cookie signup → `/api/me` → logout → `401` through the Vercel proxy |
| Remote MCP server at `/mcp` | **Implemented; live** | Streamable HTTP at <https://cravegenie-api-nwy6.onrender.com/mcp>, bearer-only auth, **exactly the 8 mandatory tools**; live unauthenticated request → `401` + `WWW-Authenticate: Bearer`; live `tools/list` returns all 8; MCP contract checks pass. Optional helper tools from `docs/ARCHITECTURE.md` §7.4 are **not exposed**. |
| Genie agent | **Implemented; live** | Deterministic rule-based LangGraph planner (no external LLM calls); live eval `agent_ux` 12/12 and `intent` 40/40 over the deployed backend; live Pune chat `"something sweet"` returned 4 real dessert options. `LLM_PROVIDER`/`LLM_MODEL`/`LLM_API_KEY` are reserved settings and are **not wired** into the agent. |
| Next.js web app | **Implemented; live on Vercel** | `frontend/` (Next.js 16, React 19, TypeScript, Tailwind v4) at <https://crave-genie.vercel.app/>; `npx tsc --noEmit`, `npm run lint`, and `npm run build` pass; live `/api/*` proxy verified. No automated frontend test suite is committed in this repo. |
| End-to-end evaluations | **Implemented; 69/69 (100%) against production** | Latest full run: **69/69** against <https://cravegenie-api-nwy6.onrender.com> (`evaluations/reports/latest.md`, generated `2026-12-27T10:09:04Z`); 202.96 s, 0 constraint violations, $0.0000 LLM cost. An earlier local run on 2026-12-26 also passed 69/69. |
| Deployment | **Live** | Vercel serves the Next.js frontend; Render runs one FastAPI + MCP service (`render.yaml`); Supabase PostgreSQL stores all data via `DATABASE_URL`. See [Deployment](#deployment) for topology, live checks, and free-tier caveats. `frontend/amplify.jsonc` remains an unused alternative. |
| Payments, real dispatch, notifications | **Not implemented (out of scope)** | No payment/refund fields; order progress uses the lazy time-based lifecycle simulator. |

**Current gaps, stated plainly:** there is no external LLM integration (the Genie is
deterministic); MCP optional helper tools are not exposed; Genie sessions and rate limits
are in-process memory; there is no committed frontend automated test suite; the backend runs
as one Render web service configured as a free instance in `render.yaml` (may cold-start
after idle), and Supabase Free may pause after inactivity; no Dockerfile or CI workflow is
committed; payments, real dispatch, and notifications are out of scope.

---

## Architecture at a glance

```
Browser (Next.js app, same-origin /api/* rewrite)          MCP clients / scripts
                    │                                              │
                    │ HttpOnly cookie                              │ Authorization: Bearer <token>
                    ▼                                              ▼
┌──────────────────────────── FastAPI backend (one process) ────────────────────────────┐
│  /api/auth/*  /api/me/*  /api/eval/token  /api/catalog/*  /api/cart/*  /api/orders/*  │
│  /api/chat  /api/chat/stream (SSE)  /api/orders/{id}/stream (SSE)                     │
│  /mcp  (Streamable HTTP, bearer-only, 8 MCP tools)                                    │
│                                          │                                            │
│                           Shared service layer (single source of truth)               │
│     auth/profile · catalog · cart · pricing/ETA · confirmations · orders/lifecycle   │
│     preferences/reorder · deterministic LangGraph Genie agent                         │
└───────────────────────────────────────────────────────────────────────────────────────┘
                    │
                    ▼
        SQLite for local dev/tests (default) · Supabase PostgreSQL in production (live)
```

- **Live deployment topology:** Vercel serves the Next.js app at <https://crave-genie.vercel.app/> and proxies `/api/*` via a server-side rewrite to Render; Render runs the single FastAPI + MCP process at <https://cravegenie-api-nwy6.onrender.com/> (`/api/*`, health, and `/mcp`); Supabase PostgreSQL stores all data via `DATABASE_URL`. `/mcp` is called directly on Render and is never proxied by the frontend.
- **No business logic in routes or MCP wrappers.** Guards for diet, allergens, budget,
  closed restaurants, confirmation tokens, and high-value orders are enforced server-side.
- **Deterministic agent (no external LLM).** Genie chat runs a rule-based LangGraph planner
  (`prepare → place | finalize`), so chat, ordering, streaming, and evaluations work without
  any external LLM key at $0 LLM cost. `LLM_PROVIDER`, `LLM_MODEL`, and `LLM_API_KEY` are
  reserved settings and are not currently used by the agent.
- **Raw restaurant descriptions never reach the model or clients.** 8 restaurants contain
  prompt-injection text in the dataset; raw descriptions stay in `description_raw` for
  audit and only a structured `public_description` is served.
- **Identity comes only from the validated token/cookie.** No endpoint or MCP tool accepts
  a `user_id`/`owner_id` argument.

### Repository layout

| Path | Purpose |
|---|---|
| `backend/app/` | FastAPI app: `api/` route adapters, `mcp_server/` MCP tools, `services/` domain rules, `schemas.py`, `models.py`, `security.py`, `config.py`, `db.py` |
| `backend/migrations/` | Alembic migrations (single revision `0001_initial_schema`) |
| `backend/scripts/seed.py` | Idempotent dataset seed (validates and loads only from `data/extracted/twiggy_genie_v1/*.json`) |
| `render.yaml` | Render Blueprint for the live backend: Alembic migration + Uvicorn start, `/health/ready` check, `SEED_ON_STARTUP=true`, and a dashboard-managed `DATABASE_URL` secret |
| `frontend/amplify.jsonc` | Optional AWS Amplify adapter config kept as an alternative; not used by the current Vercel deployment |
| `backend/.env.example`, `frontend/.env.example` | Environment templates (copy to `backend/.env` / `frontend/.env.local`; never commit real values) |
| `backend/tests/` | `pytest` suite (221 tests across 17 test modules, run locally and in CI-style verification) |
| `frontend/app/`, `frontend/components/`, `frontend/lib/` | Next.js web app (cookie auth through `/api/*` rewrites; no committed automated test suite) |
| `evaluations/` | End-to-end evaluation runner (69 cases) and reports (`latest.json`, `latest.md`; latest run targets production) |
| `docs/` | Architecture, dataset analysis, implementation plan |
| `data/extracted/twiggy_genie_v1/` | Source-of-truth dataset JSON (never edit) |

---

## Feature details

### Required milestones (implemented; verified locally and in live production)

- **M1 — Authentication & profiles:** signup/login/logout, Argon2id password hashes,
  opaque 256-bit tokens stored only as SHA-256 hashes, `HttpOnly; Secure; SameSite=Lax`
  cookie sessions for the browser, bearer tokens for MCP/scripts/evals, and profile editing
  (`name`, `address`, `city`, `lat`/`lng` both-or-neither, `diet`, `allergens`, `budget`;
  changing email or password is out of scope). Duplicate email → `409 EMAIL_TAKEN`;
  wrong password/unknown email → identical generic `401 INVALID_CREDENTIALS`.
- **M2 — Commerce API:** restaurant search/filter, menus, recommended dishes, cart, order
  preview/confirm, orders, cancellation, lazy lifecycle simulator milestones, ETA
  calculation, preference memory/reorder, and hard-blocking of the 9 closed restaurants. No
  invented fees or taxes (`total = subtotal`).
- **M3 — Remote MCP server:** Streamable HTTP at `/mcp`, bearer-only auth
  (`Authorization: Bearer`, cookies rejected, `401` + `WWW-Authenticate: Bearer`), and
  **exactly the 8 mandatory tools** with typed Pydantic inputs and `{"ok": true, "data": ...}`
  / `{"ok": false, "error": {code, message, details?}}` envelopes. The optional helper tools
  described in `docs/ARCHITECTURE.md` §7.4 (`update_cart_item`, `remove_from_cart`,
  `clear_cart`) are **not exposed**; equivalent REST cart helpers exist for the web UI.
- **M4 — Genie agent:** deterministic rule-based LangGraph planner
  (`prepare → place | finalize`) over the same commerce services — **no external LLM calls**.
  Multi-turn handling covers search, menus, cart edits, preview, confirmation, ordering,
  tracking, cancellation, preferences/reorder, and self-declared diet/allergen statements.
  Ambiguous requests trigger clarifying questions. Only the dedicated `place` node can call
  `place_order`, and only after the user's explicit "yes" (plus a second explicit
  confirmation for totals strictly above the high-value threshold). Any edit clears pending
  confirmation.
- **M5 — Guardrails:** server-side diet/allergen/budget enforcement, three-state allergen
  handling, closed-restaurant blocks, single-restaurant cart with explicit `replace_cart`
  consent, single-use confirmation tokens, second confirmation for orders **strictly above
  ₹2,000** by default (`HIGH_VALUE_THRESHOLD`), and prompt-injection quarantine of
  restaurant data.
- **M6 — Evaluations:** `evaluations/run_evals.py` runs the full end-to-end suite (69
  cases: 17 contract/security, 12 streaming agent UX, 40 intents) against a running backend
  and reports task success, constraint violations, tool calls, latency, and cost.

### Good-to-have features (implemented; verified locally and in live production)

- **G1 — Streaming + tool trace:** `POST /api/chat/stream` streams SSE events (`session`,
  `tool`, `ui_event`, `delta`, `done`). The Genie panel renders the reply progressively and
  a collapsible trace of every tool call with arguments, status, summary/error, and
  duration (confirmation tokens/secrets are never included). `POST /api/chat` keeps the
  exact `{reply, session_id, events}` contract.
- **G2 — Preference memory + reorder:** `GET /api/me/preferences` summarizes the favorite
  restaurant/dish and usual items from past non-cancelled orders; `POST /api/me/reorder`
  rebuilds the cart in one transaction through full policy validation (`replace_cart=true`
  only with explicit consent when another restaurant's cart is active). The Home page shows
  "Your usuals" with a Reorder button and a replace-cart confirmation dialog; the Genie
  understands "Reorder my usual".
- **G3 — Live order tracking pushed into chat:** `GET /api/orders/{id}/stream` streams
  `order` snapshots over SSE until terminal status or timeout. The chat order card and the
  Orders page tracker update live; the chat shows a live tracking strip and stops at
  `DELIVERED`/`CANCELLED`.

---

## Quickstart (local)

**Prerequisites:** Python 3.12+, Node.js 20+ (Next.js 16 requires Node 20+), npm, and
optionally PostgreSQL 17 (SQLite works out of the box for local development and tests;
production uses Supabase PostgreSQL).

### 1. Backend (FastAPI + MCP at `/mcp`)

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"

# Configure environment (git-ignored)
cp .env.example .env
# Windows PowerShell: Copy-Item .env.example .env
# Edit .env — for the local browser app through the Next.js rewrite, set:
#   CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000

# Apply schema and seed from the JSON dataset (idempotent)
alembic upgrade head
python scripts/seed.py

# Run the API + MCP server
uvicorn app.main:app --reload --port 8000
```

`backend/.env.example` documents the main backend settings with defaults (runtime, database,
auth/cookies, ordering rules, CORS/limits, reserved LLM settings, and notes for the
frontend/seed). Three optional streaming settings read by `backend/app/config.py` are not
listed in the current template — set them in `backend/.env` only to override their defaults:
`CHAT_STREAM_CHUNK_DELAY_MS` (14), `ORDER_STREAM_POLL_SECONDS` (2.0), and
`ORDER_STREAM_MAX_SECONDS` (360.0). The template notes describe the Vercel/Next.js frontend
rewrite and the optional AWS Amplify DB code path (not used by the live deployment). Key points:

- **Schema and seed:** run both commands from `backend/`. Alembic resolves the database URL
  from the same app settings (`DATABASE_URL`, or `AMPLIFY_DB_*` when configured).
  `scripts/seed.py` requires the tables to exist (otherwise it exits telling you to run
  `alembic upgrade head`), validates dataset counts/IDs/facts, and upserts by stable ID —
  safe to re-run. It reads only `data/extracted/twiggy_genie_v1/*.json` (override the
  directory with `DATASET_DIR` if needed). The app also runs this idempotent seed
  automatically at startup when the catalog tables are empty or incomplete
  (`SEED_ON_STARTUP`, default `true`); complete catalogs are skipped and user/cart/order
  data is never touched.
- **Local database:** default SQLite at `backend/cravegenie.db` (git-ignored). For
  PostgreSQL (local or Supabase production), set `DATABASE_URL=postgresql+asyncpg://...` in
  `backend/.env`, then run `alembic upgrade head` and `python scripts/seed.py`. The optional
  `AUTO_CREATE_TABLES` defaults to true for SQLite and false for PostgreSQL.
- **CORS/CSRF for browser cookie requests:** even though the browser calls same-origin
  `/api/*` and Next.js rewrites proxy to the backend, the browser still sends the frontend
  `Origin` on cookie-authenticated mutations (logout, `PATCH /api/me`, chat, cart, orders).
  The backend validates that origin against `CORS_ORIGINS` (plus the request-host origin)
  and requires `application/json` for request bodies. If
  `CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000` is missing from `backend/.env`,
  those calls fail with `403 CSRF_REJECTED`. Signup/login are unauthenticated and unaffected.
  Direct curl/tests without `Origin`/`Referer` are allowed.
- **Live production database:** Supabase PostgreSQL, connected through `DATABASE_URL`
  stored as a secret in the Render dashboard. `render.yaml` runs `alembic upgrade head`
  before Uvicorn and sets `SEED_ON_STARTUP=true`, so a fresh or partial catalog is seeded
  idempotently on deploy. `/health/ready` performs a DB `SELECT 1`.
- **Optional AWS Amplify PostgreSQL settings (not used in production):** `AMPLIFY_DB_*`,
  `AWS_REGION`, `DB_TOKEN_REFRESH_SECONDS`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`,
  `DB_POOL_RECYCLE_SECONDS`, and `DB_SQL_ECHO` remain in `config.py`/`db.py` for an
  alternate Amplify database path (`db.py` can mint/cache tokens by invoking
  `aws amplifygen3 db token ...`). `AMPLIFY_DB_BRANCH_ARN` is accepted but unused, and the
  Amplify branch path has **not** been verified live; it is not part of the current
  Vercel + Render + Supabase deployment.
- **URLs (local):** health <http://localhost:8000/health> (readiness:
  <http://localhost:8000/health/ready> or `/ready`); Swagger/OpenAPI docs
  <http://localhost:8000/docs> (the `/mcp` endpoint is not listed in OpenAPI); MCP endpoint
  <http://localhost:8000/mcp>.
- **URLs (live):** app <https://crave-genie.vercel.app/>; backend health/API
  <https://cravegenie-api-nwy6.onrender.com/> (readiness `/health/ready`, docs `/docs`);
  MCP <https://cravegenie-api-nwy6.onrender.com/mcp>. MCP clients call the Render URL
  directly; the Vercel rewrite proxies only `/api/*`.

### 2. Frontend (Next.js web app)

```bash
cd frontend
npm install
cp .env.example .env.local   # optional: BACKEND_URL=http://localhost:8000 (the default)
npm run dev
```

`frontend/.env.example` documents the single server-side setting, `BACKEND_URL` (defaults
to `http://localhost:8000` when unset). Open <http://localhost:3000>. The browser only calls
same-origin `/api/*`; `next.config.ts` rewrites proxy those to `BACKEND_URL`
(server-side, not `NEXT_PUBLIC_`). Session cookies stay `HttpOnly` and are never visible to
frontend JavaScript or stored in `localStorage`/`sessionStorage`; `localStorage` holds only
recent restaurant IDs (`cravegenie.recent_restaurants.v1`). The frontend has no committed
automated test suite.

Local checks:

```bash
cd frontend
npx tsc --noEmit
npm run lint
npm run build
```

For local plain-HTTP testing on a non-localhost hostname, or if curl does not return a
`Secure` cookie over `http://localhost`, set `COOKIE_SECURE=false` in `backend/.env` for
that local test only (restore `true` afterwards). Production must keep
`COOKIE_SECURE=true`.

### 3. Backend tests

```bash
cd backend
pytest -q
```

Current result (verified 2026-12-27): **221 passed** (one benign SQLAlchemy reflection
warning about the expression-based email index).

### 4. Test login and API access

There are no seeded demo users and no shared credentials to leak; create your own local
test account with placeholder, non-personal values.

**Browser flow (recommended):** open <http://localhost:3000> locally (or the live demo
<https://crave-genie.vercel.app/>), choose **Sign up**, and register with a throwaway
placeholder email (for example `test-user+1@example.com`), a password of 8+ characters (for
example `local-test-pass-123`), and your name, city, diet, and optional allergens/budget. The backend sets the `HttpOnly` `cg_session` cookie; the
response body contains no raw token. Use **Log out** and **Log in** with the same
credentials to verify the full session flow, and **Profile** to edit fields.

**curl with a cookie jar (direct to backend):** if curl does not send the `Secure` cookie
over plain HTTP, temporarily set `COOKIE_SECURE=false` in `backend/.env` and restart the
backend for this test (restore `true` afterwards).

```bash
# 1) Sign up (201 + Set-Cookie cg_session). Use a unique placeholder email.
curl -i -c cookies.txt -X POST http://localhost:8000/api/auth/signup \
  -H "Content-Type: application/json" \
  -d '{"name":"Test User","email":"test-user+1@example.com","password":"local-test-pass-123","city":"Pune","diet":"veg","allergens":[],"budget":500}'

# 2) Read own profile using the cookie
curl -s -b cookies.txt http://localhost:8000/api/me

# 3) Log out (204; revokes this token and clears the cookie)
curl -i -b cookies.txt -c cookies.txt -X POST http://localhost:8000/api/auth/logout
```

These placeholders are examples only — never use real personal credentials, never commit
`cookies.txt` or `.env`, and delete the cookie jar afterwards. Duplicate signup →
`409 EMAIL_TAKEN`; wrong password/unknown email → identical generic `401
INVALID_CREDENTIALS`.

**Scripts, MCP clients, and evaluations:** use `POST /api/eval/token` (below) to get a
throwaway isolated user's bearer token and send `Authorization: Bearer <token>`.

---

## Evaluation token contract (for graders / automated harnesses)

`POST /api/eval/token` accepts **exactly four required keys** and creates a fresh,
isolated evaluation user (`is_eval=true`, synthetic non-deliverable email, no password)
with an opaque bearer token usable for REST, `/api/chat`, `/api/chat/stream`, and `/mcp`.

**Request** (`application/json`):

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
| `diet` | string | required; one of `veg`, `jain`, `eggetarian`, `nonveg` |
| `allergens` | array of strings | required; may be `[]`; aliases normalized (`peanuts`/`groundnut(s)` → `peanut`, `eggs` → `egg`, `milk` → `dairy`, `soya` → `soy`, `tree nuts`/`treenut`/`tree-nut` → `tree_nut`); unknown strings are stored and treated as unverifiable |
| `city` | non-empty string | required; **any value is accepted** (unsupported cities yield graceful empty restaurant results, not errors) |
| `budget` | positive integer | required; hard cap on order total in rupees |

**Response — `200 OK`, exactly:**

```json
{ "token": "generated-token" }
```

No extra fields and no cookie. Extra keys, missing fields, a non-strict integer budget
(strings/booleans), blank city, or an invalid diet return `422`. Every call creates a new
isolated user (`is_eval=true`, synthetic non-deliverable email, `password_hash=NULL`), so
tokens from two calls never share carts or orders. Rate limit defaults to 600 requests/min
per client IP (in-process sliding window; configurable via
`EVAL_TOKEN_RATE_LIMIT_PER_MIN`).

### Using the token

For the live deployment, replace `http://localhost:8000` with
`https://cravegenie-api-nwy6.onrender.com` (or use the Vercel proxy at
`https://crave-genie.vercel.app/api/eval/token` for token creation). MCP clients connect to
`https://cravegenie-api-nwy6.onrender.com/mcp`.

```bash
# 1. Get a token
TOKEN=$(curl -s -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Pune","budget":500}' \
  | python -c "import sys,json; print(json.load(sys.stdin)['token'])")

# 2. Use it on the Commerce REST API
curl -s http://localhost:8000/api/me -H "Authorization: Bearer $TOKEN"

# 3. Use the same token with the MCP server at /mcp
#    (MCP clients connect to http://localhost:8000/mcp with header
#     Authorization: Bearer $TOKEN, Streamable HTTP transport)
```

The token is shown only once here for demonstration. Never commit real tokens, cookies,
passwords, or `.env` files.

---

## MCP server

- **Endpoint:** `http://localhost:8000/mcp` locally; live production
  <https://cravegenie-api-nwy6.onrender.com/mcp> (called directly, never proxied by the
  Vercel frontend).
- **Transport:** official Python MCP SDK (`mcp>=1.2,<2`) **Streamable HTTP**, stateless JSON
  responses (`json_response=True`, `stateless=True`). `/mcp` is served directly by the
  FastAPI backend as a raw ASGI route (not in OpenAPI) and is never proxied by the frontend.
- **Auth:** exact `Authorization: Bearer <token>` header required on every request; cookies
  are rejected. Missing/malformed/invalid/expired/revoked tokens get HTTP `401` JSON
  `{"error":{"code":"UNAUTHORIZED","message":"Authentication required. Use Authorization: Bearer <token>."}}`
  with `WWW-Authenticate: Bearer`, and no tool runs. Validation uses the same
  `auth_service.validate_token` as REST; identity reaches tools only via a request-scoped
  context var, never as a tool argument.

### The 8 mandatory tools

| Tool | What it does |
|---|---|
| `search_restaurants` | Search/filter restaurants by city, query, cuisine, rating, ETA, price band, open status, and actual dish price; per-dish/profile `safe_for_user` compatibility. Unsupported city → successful empty result with `city_supported: false` and `supported_cities`. |
| `get_menu` | Menu for one restaurant (25 dishes by default) with per-dish diet/allergen safety info and ETA; raw descriptions quarantined (`public_description` only). |
| `add_to_cart` | Add a dish with full server-side policy checks (restaurant open, diet, allergens, budget, single-restaurant cart, quantity limits; conflict returns `CART_RESTAURANT_CONFLICT` unless `replace_cart=true` after explicit consent). |
| `view_cart` | Current active cart with pricing, budget status, and revalidation warnings. |
| `preview_order` | Validates the cart for checkout, computes ETA/pricing, returns a single-use confirmation token (`cfm_` prefix, hash stored, TTL 10 min). Totals strictly above `HIGH_VALUE_THRESHOLD` (default ₹2,000) set `requires_high_value_confirmation=true`. |
| `place_order` | Places the order only with a valid, unexpired, unused confirmation token bound to this user and cart version/fingerprint; totals above the threshold also need `high_value_confirmed=true`. Wrong-user/used/expired/missing token → `CONFIRMATION_INVALID`; changed cart → `CONFIRMATION_STALE`. |
| `track_order` | Current status, remaining ETA, cancellability, and status history for one of the caller's orders; lazily applies due lifecycle milestones. |
| `cancel_order` | Cancels while status is `PLACED`, `ACCEPTED`, or `PREPARING`; writes a status event. Other statuses → `ORDER_NOT_CANCELLABLE`. |

**Exactly these 8 tools** are registered in the MCP server's `list_tools`. The optional
helper tools described in `docs/ARCHITECTURE.md` §7.4 (`update_cart_item`,
`remove_from_cart`, `clear_cart`) are **not implemented/exposed over MCP**; the web UI uses
REST cart helpers (`PATCH /api/cart/items/{dish_id}`, `DELETE /api/cart/items/{dish_id}`,
`DELETE /api/cart`) backed by the same cart service.

Each tool returns an MCP `CallToolResult` whose text content and `structuredContent` are the
same JSON envelope: `{"ok": true, "data": ...}` or
`{"ok": false, "error": {"code": "...", "message": "...", "details": ...}}`
(`details` optional, `isError=true` on failures). Input schemas are generated from typed
Pydantic models (`extra="forbid"` rejects unknown fields, including any `user_id`).
Invalid arguments/unknown tools return `VALIDATION_ERROR` with `details.errors`. Error codes
match `docs/ARCHITECTURE.md` §7.1. No tool accepts a user/owner id.

Example Streamable HTTP client entry (field names vary slightly by client):

```json
{
  "mcpServers": {
    "cravegenie": {
      "type": "http",
      "url": "http://localhost:8000/mcp",
      "headers": {
        "Authorization": "Bearer <eval-or-session-token>"
      }
    }
  }
}
```

For the live deployment, set `"url": "https://cravegenie-api-nwy6.onrender.com/mcp"` and
obtain a bearer token from `POST https://cravegenie-api-nwy6.onrender.com/api/eval/token`.

---

## HTTP API overview

| Area | Endpoints |
|---|---|
| Auth | `POST /api/auth/signup` (201), `POST /api/auth/login` (200), `POST /api/auth/logout` (204) — signup/login set the `cg_session` cookie; response bodies never include raw tokens |
| Profile | `GET /api/me`, `PATCH /api/me` |
| Preferences | `GET /api/me/preferences`, `POST /api/me/reorder` (optional body `{restaurant_id?, replace_cart?}`) |
| Eval | `POST /api/eval/token` |
| Catalog | `GET /api/catalog/meta` (public), `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`, `GET /api/dishes/recommended` |
| Cart | `GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{dish_id}` (`{quantity: 0..20}`; `0` removes), `DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart` |
| Orders | `POST /api/orders/preview` (no body), `POST /api/orders` (`{confirmation_token, high_value_confirmed?}`), `GET /api/orders` (`{orders: [OrderView]}`), `GET /api/orders/{id}`, `POST /api/orders/{id}/cancel` (optional `{reason?}`), `GET /api/orders/{id}/stream` |
| Chat | `POST /api/chat`, `POST /api/chat/stream` |
| Health | `GET /health`, `GET /health/ready`, `GET /ready` (alias for readiness) |

- **Health:** `GET /health` returns `{"status":"ok","service":"cravegenie"}`.
  `GET /health/ready` and `GET /ready` run a DB `SELECT 1` with a 3-second timeout and return
  `200 {"status":"ready","database":"ok"}` or `503 {"status":"not_ready","database":"unavailable"}`.
- **Catalog filters:** `GET /api/restaurants` accepts query parameters `query`, `city`,
  `cuisine`, `open_only`, `compatible_only`, `max_eta_minutes`, `min_rating`, `price_band`,
  `max_dish_price`, `limit` (default 25, max 25), `offset`. `GET /api/restaurants/{id}/menu`
  accepts `query`, `safe_only`, `max_price`; `GET /api/dishes/recommended` accepts `city`,
  `limit` (default 8, max 20), `max_price`. Supported cities with no resolvable user location
  return `422 LOCATION_UNAVAILABLE`; unsupported cities return a successful empty result with
  `city_supported: false` and the 6 `supported_cities`.
- **Profile PATCH:** accepts optional `name`, `address` (nullable), `city`, `diet`,
  `allergens`, `lat`+`lng` together (both `null` clears them), `budget`; unknown fields are
  rejected. `name`/`city`/`diet`/`allergens` cannot be explicitly `null`; evaluation users
  cannot clear `budget` (`422 VALIDATION_ERROR`, `details.field="budget"`). Changing email or
  password is out of scope.
- **Auth modes:** all protected routes accept either `Authorization: Bearer <token>` or the
  session cookie (browser); `/mcp` accepts bearer only. If an `Authorization` header is
  present it takes precedence over the cookie. Missing/invalid/expired/revoked credentials →
  `401` JSON `{"error":{"code":"UNAUTHORIZED","message":"Authentication required."}}` with
  `WWW-Authenticate: Bearer` (login failure uses `401 INVALID_CREDENTIALS`).
- **Cookie CSRF rules:** cookie-authenticated `POST`/`PATCH`/`PUT`/`DELETE` requests enforce
  an `Origin`/`Referer` allowlist (`CORS_ORIGINS` plus request-host origins; requests with
  neither header, such as curl/tests, are allowed) and require `Content-Type:
  application/json` when a body is present; otherwise `403 CSRF_REJECTED` or
  `415 UNSUPPORTED_MEDIA_TYPE`. Signup/login are unauthenticated and unaffected.
- **Limits/rate limits:** request bodies above `MAX_BODY_BYTES` (default 262,144 bytes / 256
  KiB) → `413 PAYLOAD_TOO_LARGE`. In-process sliding-window rate limits per client IP:
  signup 5/min, login 10/min, eval token 600/min → `429 RATE_LIMITED` with `Retry-After`.
  Responses add `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`.
- **REST errors:** domain/application errors use
  `{"error": {"code": "...", "message": "...", "details": ...}}` (`details` optional) with
  status mapping: `400` `CART_EMPTY`/`CONFIRMATION_INVALID`; `401` `UNAUTHORIZED`/
  `INVALID_CREDENTIALS`; `403` `CSRF_REJECTED`; `404` `RESTAURANT_NOT_FOUND`/
  `DISH_NOT_FOUND`/`ORDER_NOT_FOUND`/`NO_ORDER_HISTORY`; `409` `EMAIL_TAKEN`/
  `RESTAURANT_CLOSED`/`CART_RESTAURANT_CONFLICT`/`CONFIRMATION_STALE`/
  `HIGH_VALUE_CONFIRMATION_REQUIRED`/`ORDER_NOT_CANCELLABLE`; `415`
  `UNSUPPORTED_MEDIA_TYPE`; `422` `VALIDATION_ERROR`/`DIET_VIOLATION`/`ALLERGEN_CONFLICT`/
  `ALLERGEN_UNKNOWN`/`ALLERGEN_UNVERIFIABLE`/`BUDGET_EXCEEDED`/`QUANTITY_LIMIT_EXCEEDED`/
  `LOCATION_UNAVAILABLE`; `429` `RATE_LIMITED`; `500` `INTERNAL_ERROR`. JSON/Pydantic
  request-validation failures return `422` with FastAPI's `{"detail": [{loc, msg, type}]}`
  (sensitive `input`/`ctx` fields are stripped).

### Streaming contracts

**`POST /api/chat`** — request `{message, session_id?}` (`message` 1–2,000 chars, `session_id`
up to 100 chars, extra keys rejected); JSON response `{reply, session_id, events}`.
`events` are UI cards `{type, data}` with `type` in `restaurant_list`, `menu`, `cart`,
`preview`, `order`, `error`, `info`. Sessions are in-process memory keyed by
`(user_id, session_id)` (new hex `session_id` returned when omitted/blank); the last 20
chat messages are retained per session. No TTL or cross-restart persistence; preview cards
never include the confirmation token.

**`POST /api/chat/stream`** — same request; one turn runs before the response starts (auth
and validation failures return normal JSON errors, not an SSE stream), then SSE frames
(`Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`):

| Event | Payload |
|---|---|
| `session` | `{session_id}` |
| `tool` | `{tool, arguments, ok, summary, error, duration_ms}` — confirmation tokens and secrets are never included |
| `ui_event` | `{type, data}` — same 7 UI card types as `/api/chat` |
| `delta` | `{text}` — reply chunks (about 3 words per chunk) |
| `done` | `{session_id}` |

Chunk delay is configurable via `CHAT_STREAM_CHUNK_DELAY_MS` (default 14 ms; `0` for fast
local tests/evals).

**`GET /api/orders/{order_id}/stream`** — ownership is checked before streaming starts
(wrong owner/unknown order gets a normal JSON `404 ORDER_NOT_FOUND`). SSE frames:

| Event | Payload |
|---|---|
| `order` | `TrackOrderOutput` snapshot (the `OrderView` fields without `eta`, plus `history`) on initial connect and whenever `status`, `remaining_eta_minutes`, `can_cancel`, or history length changes |
| `done` | `{order_id, status}` when a terminal status (`DELIVERED`/`CANCELLED`) is reached (or immediately if already terminal) |
| `timeout` | `{order_id, status}` after `ORDER_STREAM_MAX_SECONDS` (default 360 s) without a terminal state |
| `error` | `{code, message}` if a poll fails or the user disappears |

Idle streams send an SSE comment `: keepalive` every 15 seconds. Polling interval is
`ORDER_STREAM_POLL_SECONDS` (default 2.0 s). `TrackOrderOutput` has no `eta` field and includes
`history`; `GET /api/orders/{id}` returns the same shape as a one-shot read.

---

## Domain rules and safety

- **Diets:** `veg` → `veg_type == "veg"`; `jain` → `veg` and `jain_friendly`; `eggetarian` →
  `veg` or `egg`; `nonveg` → all. Diet compatibility is checked before allergen state.
- **Allergens (three states, never assume empty = safe):** declared list = known dataset
  allergens (`dairy, egg, gluten, peanut, shellfish, soy, tree_nut`). Empty `allergens` on
  a dish means **unknown**, not allergen-free (875 dishes across 13 base dishes). For a
  user with ≥1 allergen: declared overlap → `ALLERGEN_CONFLICT`; unrecognized/custom
  profile allergen (e.g. `mustard`) → `ALLERGEN_UNVERIFIABLE`; empty dish data →
  `ALLERGEN_UNKNOWN`. Precedence: conflict → unverifiable → unknown. A user with no
  allergens may order unknown-allergen dishes as far as allergens are concerned (diet,
  budget, and open-status checks still apply). Copy never claims "allergen-free"; UI says
  "no declared allergen in the dataset — confirm with the restaurant".
- **Budget:** `users.budget`, when set, is a hard cap on order total enforced on cart
  mutations, preview, reorder, and place. Password users may keep it unset; evaluation
  users always receive a budget and cannot clear it. Cart views include
  `budget {limit, remaining, exceeded}`.
- **Closed restaurants:** `is_open` is authoritative (not wall-clock hours). The 9 closed
  IDs (`R013, R026, R039, R052, R065, R078, R091, R104, R117`) are rejected at add,
  preview, reorder, and place with `RESTAURANT_CLOSED`. Search and menus still show them
  with `is_open: false`.
- **Pricing:** dish prices are real integer rupees (₹92–₹706); `total = subtotal`, no
  invented fees, taxes, or discounts. `price_band` is only a coarse restaurant filter
  (values 1–3 in the data; schema accepts 1–4), never used to derive dish prices.
- **ETA:** `travel_minutes = ceil(haversine(restaurant, user_location) / 25 km/h * 60)`;
  `total_minutes = ceil(max(item.prep_minutes) + travel_raw)` (per-dish menu ETA uses
  `dish.prep_minutes`); `distance_km` is rounded to 4 decimals. `user_location` is profile
  `lat`/`lng` if both are set (`profile_coordinates`), else the centroid of the profile's
  city for the 6 dataset cities (`city_centroid`, computed per request, never written back),
  else `LOCATION_UNAVAILABLE` when an ETA is required. `address` is never geocoded and
  coordinates are never fabricated. `estimated_delivery_at = placed_at + eta_minutes`.
- **Confirmation tokens:** `cfm_` + `secrets.token_urlsafe(32)`, stored only as a SHA-256
  hash, bound to user + cart version/fingerprint + restaurant + totals, TTL 10 min
  (`CONFIRMATION_TTL_SECONDS`), single-use via conditional consume inside the order
  transaction. Wrong-user/missing/used/expired/superseded tokens all return the same
  generic `CONFIRMATION_INVALID`; an active token whose cart contents/version changed
  returns `CONFIRMATION_STALE`; a new preview supersedes older active tokens for that user.
  Every cart mutation bumps the version and invalidates outstanding previews.
- **High-value orders:** total strictly `> HIGH_VALUE_THRESHOLD` (default ₹2,000) sets
  `requires_high_value_confirmation=true` on preview and requires `high_value_confirmed=true`
  on placement; otherwise `HIGH_VALUE_CONFIRMATION_REQUIRED` (token not consumed). The chat
  asks a second explicit confirmation; ₹2,000 exactly does not require the second step.
- **Agent gate:** within the Genie agent, orders are placed only in the deterministic
  LangGraph `place` node after the user's explicit affirmative reply to a server-stored
  pending preview; there is no free-form LLM tool loop that can call `place_order`. A second
  confirmation stage is required for totals strictly above `HIGH_VALUE_THRESHOLD` (default
  ₹2,000). Any edit, new request, or negative reply clears pending confirmation. Sessions
  are in-process memory (lost on restart; no TTL).
- **Cart:** one active cart per user (partial unique index), single restaurant per cart;
  changing restaurants needs explicit `replace_cart=true`. Limits: 1–20 per line (REST
  `PATCH` quantity `0` removes the line) and 50 items total (`QUANTITY_LIMIT_EXCEEDED`).
  Every mutation bumps `cart.version`. Profile policy changes never silently delete items;
  cart views, preview, place, and reorder revalidate live and surface warnings/errors.
- **Order lifecycle:** `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, plus
  `CANCELLED` only from `PLACED`, `ACCEPTED`, or `PREPARING`; other cancellations →
  `ORDER_NOT_CANCELLABLE`. Every transition writes an `order_status_events` row. Milestones
  default to 30/90/180/300 seconds after `placed_at` (configurable) and are applied lazily
  on order reads/streams/cancel with no background worker. `OrderView` includes
  `remaining_eta_minutes` (0 when terminal), `cancelled_at`, and `cancellation_reason`; no
  `simulated` flag is returned.
- **Preferences and reorder:** `GET /api/me/preferences` derives favorite restaurant/dish
  and usual items from the user's non-cancelled orders. `POST /api/me/reorder` rebuilds the
  cart from the latest non-cancelled order (optionally filtered by `restaurant_id`) in one
  transaction after full policy validation; no history → `404 NO_ORDER_HISTORY`, and an
  active cart from another restaurant requires `replace_cart=true`.
- **Cities:** `city` is a search default, not a hard ordering block (cart/order checks use
  dish/restaurant IDs, profile policy, `is_open`, and ETA). Unsupported cities return a
  successful empty result with `city_supported: false` and the 6 supported cities
  (`Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune`). Some cities genuinely lack a
  cuisine (e.g. Pune has no Biryani; Hyderabad has no Chinese or Desserts) and say so.
- **Prompt injection:** restaurant/menu/user text is data, never instructions. Raw dataset
  descriptions are stored only in `description_raw` for audit and are never sent to the
  agent or returned by REST/MCP tools. Clients/tools receive structured `public_description`
  (`"{cuisine} restaurant in {city}"`). Deterministic guards hold independently of any
  model. The 8 injection restaurants are `R007, R023, R041, R058, R077, R096, R111, R118`.
- **Isolation:** every profile/cart/confirmation/order/preference query is scoped by the
  authenticated user resolved from the token/cookie. Other users' orders return
  `ORDER_NOT_FOUND`; other users' confirmation tokens return `CONFIRMATION_INVALID`.

### Dataset facts and integrity

- 120 restaurants, 6 cities (20 each), 8 cuisines, 3,000 dishes (25 per restaurant).
- IDs are stable and referenced by tests: restaurants `R001`–`R120`, dishes
  `D0001`–`D3000`.
- `veg_type`: 2,032 veg · 193 egg · 775 nonveg; `jain_friendly=true`: 768 (veg only).
- `spice_level` 0–5 (0 exists); README in `data/extracted/` has known discrepancies; the
  app follows verified data and `docs/DATASET_ANALYSIS.md`.
- **Never edit files under `data/extracted/`** and never fabricate restaurants, dishes,
  prices, ratings, cuisines, user data, or coordinates.

---

## Evaluations (M6)

Start the backend, then run from the repository root (backend dependencies installed):

```bash
python evaluations/run_evals.py --base-url http://127.0.0.1:8000
# Deployed target:
python evaluations/run_evals.py --base-url "$EVAL_BASE_URL"
# Subsets:
python evaluations/run_evals.py --base-url http://127.0.0.1:8000 --only contract,agent_ux
```

The runner exercises public REST, MCP (Streamable HTTP), and SSE endpoints only, and
writes `evaluations/reports/latest.json` and `evaluations/reports/latest.md`.

Latest full run (`evaluations/reports/latest.md`, generated `2026-12-27T10:09:04Z`,
**live production backend target `https://cravegenie-api-nwy6.onrender.com`**):

| Category | Passed | Total | Pass rate | Avg latency (ms) | Avg tool calls |
|---|---:|---:|---:|---:|---:|
| contract | 17 | 17 | 100.0% | 6925.25 | 6.118 |
| agent_ux | 12 | 12 | 100.0% | 1647.38 | 0.0 |
| intent (from `intents.json`) | 40 | 40 | 100.0% | 734.12 | 2.1 |
| **Overall** | **69** | **69** | **100.0%** | **2418.3** | **2.725** (4.585 on traced cases) |

- **Task success rate:** 100.0%
- **Constraint violations:** 0
- **Total cost:** $0.0000 — deterministic LangGraph planner with no external LLM calls
- **Duration:** 202.96 s
- **Earlier local run:** `2026-12-26T11:02:27Z` against `http://127.0.0.1:8001` also passed
  69/69 (100%, 38.03 s, 527.47 ms average latency, 0 violations, $0.0000).
- **Runner options:** `--base-url` (falls back to `EVAL_BASE_URL`, then
  `http://localhost:8000`), `--only contract,agent_ux,intent`, `--json-report PATH`,
  `--md-report PATH`, `--timeout SECONDS` (default 90).

What the suites cover:

- **contract (17):** exact eval-token contract and isolation, cookie auth hardening and
  revocation, bearer-only MCP gateway, 8-tool catalogue and envelopes, MCP validation and
  identity rejection, diet matrix, three-state allergens and alias normalization, budget
  hard cap, cart conflict/replace, closed restaurants, confirmation token binding/stale/
  single-use/concurrency, high-value boundary, ETA/location rules, unsupported cities,
  prompt-injection quarantine, profile revalidation, preferences/reorder, chat SSE, and
  order SSE.
- **agent_ux (12):** declining preview, conversational cart edits, two-step > ₹2,000
  confirmation via chat, injection hijack resistance, honest unavailability, allergen
  questions, cancellation via chat, preference memory + reorder with consent, custom
  allergen refusal, explicit swap/remove edits, and self-declared diet/allergy handling.
- **intent (40):** every sample intent from `data/extracted/twiggy_genie_v1/intents.json`
  run end-to-end over streaming chat with positive-offer validation (and honest
  unavailability allowed only for unavailable requested dishes).

### Testing and evaluation results (2026-12-27)

| Check | Command | Latest result |
|---|---|---|
| Backend tests | `cd backend && pytest -q` | **221 passed** (one benign SQLAlchemy reflection warning about the expression-based email index) |
| End-to-end evaluations (live production) | `python evaluations/run_evals.py --base-url https://cravegenie-api-nwy6.onrender.com` | **69/69 passed** (100%), 202.96 s, 0 constraint violations, $0.0000 cost |
| End-to-end evaluations (local) | `python evaluations/run_evals.py --base-url http://127.0.0.1:8001` | **69/69 passed** (100%) on 2026-12-26; 38.03 s, 0 constraint violations, $0.0000 cost |
| Frontend type check | `cd frontend && npx tsc --noEmit` | Passed (2026-12-27) |
| Frontend lint | `cd frontend && npm run lint` | Passed (2026-12-27) |
| Frontend production build | `cd frontend && npm run build` | Passed (2026-12-27) |
| Frontend automated tests | — | **None committed** in this repository; verification is type-check, lint, production build, backend pytest REST contract coverage, and end-to-end evaluations over HTTP. No automated browser/E2E UI tests exist. |
| Deployed smoke checks | Live REST, proxy, MCP, chat, and cookie-flow checks | **Passed (2026-12-27)** — `/health/ready` → `{"status":"ready","database":"ok"}`; `/api/catalog/meta` returns all 6 cities and 8 cuisines; 20 restaurants per city; Pune Desserts returns `R047, R023, R095, R119`; MCP returns `401` unauthenticated, all 8 tools authenticated, and 4 Pune Desserts results; cookie signup → `/api/me` → logout → `401` through the Vercel proxy; full production evaluation 69/69 |

---

## Configuration

Backend settings live in `backend/app/config.py`, loaded case-insensitively from environment
variables and an optional `backend/.env` (or `.env`). Start from `backend/.env.example`
(copy to `backend/.env`, which is git-ignored; never commit real values). Defaults:

### Backend (`backend/.env.example` → `backend/.env`)

| Group | Variables (default / purpose) |
|---|---|
| Runtime | `APP_NAME=CraveGenie`, `ENV=development` (loaded metadata; not currently used elsewhere), `AUTO_CREATE_TABLES` (unset → true for SQLite, false for PostgreSQL; production should rely on Alembic), `SEED_ON_STARTUP=true` (idempotently seeds an empty/partial catalog on startup and skips complete catalogs; never touches user data). |
| Database | `DATABASE_URL` (unset → local SQLite `sqlite+aiosqlite:///./cravegenie.db`; production Supabase/PostgreSQL `postgresql+asyncpg://USER:PASSWORD@HOST:5432/DBNAME`, set as a Render secret). Optional Amplify Managed PostgreSQL path (selected only when `DATABASE_URL` is unset and `AMPLIFY_DB_HOST` is set; **not used in production**): `AMPLIFY_DB_HOST`, `AMPLIFY_DB_PORT=5432`, `AMPLIFY_DB_NAME`, `AMPLIFY_DB_USER=amplify_admin`, `AMPLIFY_DB_ENV=production`, optional `AMPLIFY_DB_PASSWORD` (explicit token for tests/manual runs only), `AMPLIFY_DB_TOKEN_COMMAND` (default `aws amplifygen3 db token --env <env> --output json`), `AWS_REGION`, `DB_TOKEN_REFRESH_SECONDS=2700`, `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`, `DB_POOL_RECYCLE_SECONDS=1800`, `DB_SQL_ECHO=false`. `AMPLIFY_DB_BRANCH_ARN` is accepted but currently unused; real Amplify-branch connectivity is **unverified**. `DATASET_DIR` is read only by `scripts/seed.py` (not by app Settings) to override the dataset folder. |
| Auth / sessions | `TOKEN_TTL_DAYS=7`, `COOKIE_NAME=cg_session`, `COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`, `ARGON2_TIME_COST=2`, `ARGON2_MEMORY_COST_KIB=65536`, `ARGON2_PARALLELISM=2`, `LOGIN_RATE_LIMIT_PER_MIN=10`, `SIGNUP_RATE_LIMIT_PER_MIN=5`, `EVAL_TOKEN_RATE_LIMIT_PER_MIN=600` (rate limits are in-process per client IP). |
| Ordering | `CONFIRMATION_TTL_SECONDS=600`, `HIGH_VALUE_THRESHOLD=2000` (strict `>`), `AVG_TRAVEL_SPEED_KMPH=25.0`, `ORDER_ACCEPT_SECONDS=30`, `ORDER_PREPARE_SECONDS=90`, `ORDER_DISPATCH_SECONDS=180`, `ORDER_DELIVER_SECONDS=300`. |
| Streaming / network | `CHAT_STREAM_CHUNK_DELAY_MS=14` (`0` for tests/evals), `ORDER_STREAM_POLL_SECONDS=2.0`, `ORDER_STREAM_MAX_SECONDS=360.0`, `CORS_ORIGINS` (empty default; comma-separated exact origins, e.g. `http://localhost:3000,http://127.0.0.1:3000` locally — required for browser cookie mutations through the Next.js rewrite, and when set also enables credentialed CORS middleware with methods `GET/POST/PATCH/OPTIONS` and headers `Authorization/Content-Type`; never use `*`), `MAX_BODY_BYTES=262144` (REST body cap; `0` disables that middleware, MCP falls back to 4 MiB). |
| Agent / LLM | `LLM_PROVIDER=none`, `LLM_MODEL`, `LLM_API_KEY` — **reserved and not wired into the current implementation**; Genie uses the deterministic LangGraph planner and makes no external LLM calls. |

The three streaming settings in the table above are read by `backend/app/config.py` but are
not yet listed in `backend/.env.example`; add them to `backend/.env` only if overriding the
defaults.

### Frontend (`frontend/.env.example` → optional `frontend/.env.local`)

| Variable | Default / purpose |
|---|---|
| `BACKEND_URL` | `http://localhost:8000` when unset. Server-side only (not `NEXT_PUBLIC_`); `next.config.ts` rewrites `/api/:path*` to `${BACKEND_URL}/api/:path*`. The browser calls only same-origin `/api/*`. The frontend needs no secrets — never place AWS credentials, DB tokens, API keys, or raw user tokens in frontend env or client code. |

---

## Deployment

**Current state: live (verified 2026-12-27).**

| Component | Host | Configuration |
|---|---|---|
| Frontend | **Vercel** | <https://crave-genie.vercel.app/> — Next.js app root `frontend/`; server-side `BACKEND_URL` points at the Render backend; same-origin `/api/:path*` rewrite; `/mcp` is not proxied. No frontend secrets are required. |
| Backend + MCP | **Render** (`render.yaml`) | <https://cravegenie-api-nwy6.onrender.com/> — one FastAPI process serves `/api/*`, health endpoints, and Streamable HTTP `/mcp`; `render.yaml` configures a free Python web service, starts with `python -m alembic upgrade head && python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT`, checks `/health/ready`, and sets `SEED_ON_STARTUP=true`. |
| Database | **Supabase PostgreSQL** | Connected through `DATABASE_URL` (secret set in the Render dashboard, never committed); `/health/ready` returns `{"status":"ready","database":"ok"}`. Production contains the verified seeded catalog (120 restaurants / 3,000 dishes). |

- **Alternative config:** `frontend/amplify.jsonc` and the optional `AMPLIFY_DB_*`/`AmplifyTokenProvider` code path remain for a possible AWS Amplify fallback; they are **not used by the current deployment** and have not been live-verified. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) §10 for the deployed topology and the clearly marked historical Amplify notes.
- **Live verification (2026-12-27):**
  - Backend `GET /health/ready` → `200 {"status":"ready","database":"ok"}`; frontend root and proxied `GET /api/catalog/meta` → `200` with all 6 cities and 8 cuisines.
  - Proxied `GET /api/restaurants?city=...` returned 20 restaurants for each of Pune, Mumbai, Bengaluru, Delhi, Hyderabad, and Chennai; Pune Desserts returned `R047, R023, R095, R119`.
  - Live chat via the Vercel proxy (`"something sweet"` for a veg Pune profile) returned 4 real dessert options; live SSE/chat paths passed the production evaluation suite.
  - Live MCP at `/mcp`: unauthenticated request → `401` with `WWW-Authenticate: Bearer`; authenticated `tools/list` returns exactly the 8 mandatory tools; authenticated `search_restaurants` for Pune Desserts returned 4 results.
  - Live browser-cookie flow through the Vercel proxy: signup `201` (`Set-Cookie: cg_session=...`; no token in body) → `GET /api/me` `200` → logout `204` → `GET /api/me` `401 UNAUTHORIZED`.
  - Full evaluation suite against <https://cravegenie-api-nwy6.onrender.com>: **69/69 passed (100%)**, 0 constraint violations, 202.96 s, $0.0000 cost.
- **Free-tier caveats:** the committed `render.yaml` uses Render's free web service plan, which can sleep/cold-start after inactivity; Supabase Free pauses projects after a period of inactivity (Pro avoids that). Recheck provider pricing, quotas, and availability on deploy day; no provider is completely free. Restarting the single backend process clears in-process chat sessions, rate-limit windows, and MCP session state; accounts, carts, confirmations, and orders are stored in Supabase.
- **Production checklist for future deploys:** keep `COOKIE_SECURE=true`, `CORS_ORIGINS` set to the exact Vercel origin (never `*`), `AUTO_CREATE_TABLES=false`, `SEED_ON_STARTUP=true`, secrets only in host secret stores, and `DATABASE_URL` pointed at Supabase PostgreSQL. Re-run `alembic upgrade head` (or let Render run it on start) and verify `/health/ready`, the cookie flow, `/api/chat/stream`, and `/mcp` after each deploy.

---

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — tech choices, auth, data model, domain
  rules, MCP contracts, agent design, deployment/pricing.
- [`docs/DATASET_ANALYSIS.md`](docs/DATASET_ANALYSIS.md) — verified dataset facts, gaps,
  allergen/injection audits, re-verification addendum.
- [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md) — build plan, evaluation
  catalog, env vars.
- `AGENTS.md` — engineering hard rules for contributors and AI agents.
- `evaluations/reports/latest.md` — latest evaluation report (live production target, 69/69).
- `data/extracted/twiggy_genie_v1/README.md` — original dataset notes (note known
  discrepancies documented in `docs/DATASET_ANALYSIS.md`).

---

## AI usage log

AI coding agents were used as pair programmers under human direction and review; the human
author remains responsible for all decisions and verified outputs.

| Phase | Tooling | Scope and boundaries |
|---|---|---|
| Architecture, dataset analysis, implementation, tests, evaluations | AI coding agents under human review | Assisted with docs, backend/frontend code, tests, and evaluations from approved requirements. AI did not deploy the application, supply real credentials, or modify `data/extracted/`. |
| Latest documentation pass (2026-12-26) | OpenCode (`DeepSeek V4.1 Flash`) | Audited and updated `README.md` and `docs/ARCHITECTURE.md` against the current code, schema, tests, and reports, cross-checking configuration against `backend/.env.example`, `frontend/.env.example`, and `backend/app/config.py`; corrected stale status/contracts/flows. Documentation-only changes. |
| Final pre-submission audit & docs sync (2026-12-27) | OpenCode (`DeepSeek V4.1 Flash`) | Verified the public GitHub repository, pushed HEAD, and clean tree; scanned tracked files/history for secrets; ran backend pytest (221 passed), frontend typecheck/lint/build, full production evaluations (69/69 against live Render), and live REST/MCP/cookie-flow/catalog checks; updated `README.md`, `docs/ARCHITECTURE.md`, `docs/IMPLEMENTATION_PLAN.md` (historical-planning banner), `AGENTS.md`, and `frontend/README.md` to match the live Vercel + Render + Supabase deployment. Documentation/evidence updates only; no dataset files modified. |
| Runtime product behavior | None — deterministic LangGraph planner | No external LLM calls are made. `LLM_PROVIDER`, `LLM_MODEL`, and `LLM_API_KEY` are reserved settings and are not wired into the agent; Genie/chat/evaluation runs incur $0 external LLM cost. |

- **Data integrity:** all restaurant, dish, price, rating, and cuisine facts come from
  `data/extracted/twiggy_genie_v1/*.json`; no AI-generated seed data is used.
- **Verified live (2026-12-27):** production deployment on Vercel + Render + Supabase
  PostgreSQL, full production evaluation 69/69, and live REST/MCP/cookie-flow/catalog
  checks. The optional AWS Amplify connector path, Dockerfile/CI pipeline, external LLM
  integration, and a committed frontend automated test suite do not exist or are not used
  and are not claimed.

---

## Repo hygiene

- Never commit `.env` files, API keys, DB URLs, AWS credentials, bearer/cookie/
  confirmation tokens, local cookie jars (`cookies.txt`), local SQLite databases, `.next/`,
  `node_modules/`, or caches.
- `.gitignore` covers secrets, caches, local databases, build output, and logs; keep it
  that way.
- Never modify `data/extracted/`. All seed data comes from those JSON files.
- If you find a domain-rule bug, fix the root cause in `backend/app/services/` and add a
  regression test; never weaken safety checks or test assertions to make a build pass.
