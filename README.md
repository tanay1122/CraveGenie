# CraveGenie — Your Cravings. One Intelligent Genie.

**Order food from any AI assistant, over MCP.**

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
        PostgreSQL (Amplify Managed PG / Supabase) or SQLite for local dev/tests
```

- **No business logic in routes or MCP wrappers.** Guards for diet, allergens, budget,
  closed restaurants, confirmation tokens, and high-value orders are enforced server-side.
- **Deterministic agent by default.** `LLM_PROVIDER=none` uses the built-in LangGraph
  planner, so chat, ordering, and evaluations work without any external LLM key and at
  $0 LLM cost.
- **Raw restaurant descriptions never reach the model or clients.** 8 restaurants contain
  prompt-injection text in the dataset; raw descriptions stay in `description_raw` for
  audit and only a structured `public_description` is served.
- **Identity comes only from the validated token/cookie.** No endpoint or MCP tool accepts
  a `user_id`/`owner_id` argument.

### Repository layout

| Path | Purpose |
|---|---|
| `backend/app/` | FastAPI app: `api/` route adapters, `mcp_server/` MCP tools, `services/` domain rules, `schemas.py`, `models.py`, `security.py` |
| `backend/migrations/` | Alembic migrations |
| `backend/scripts/seed.py` | Idempotent dataset seed (only from `data/extracted/twiggy_genie_v1/*.json`) |
| `backend/tests/` | `pytest` suite (200 tests) |
| `frontend/app/`, `frontend/components/`, `frontend/lib/` | Next.js web app (cookie auth through `/api/*` rewrites) |
| `evaluations/` | End-to-end evaluation runner (69 cases) and latest reports |
| `docs/` | Architecture, dataset analysis, implementation plan |
| `data/extracted/twiggy_genie_v1/` | Source-of-truth dataset JSON (never edit) |

---

## Features delivered

### Required milestones

- **M1 — Authentication & profiles:** signup/login/logout, Argon2id password hashes,
  opaque 256-bit tokens stored hashed, cookie sessions for the browser, bearer tokens for
  MCP/scripts/evals, profile editing (`name`, `email`, `address`, `city`, `lat`/`lng`,
  `diet`, `allergens`, `budget`). Duplicate email → `409`; wrong password/unknown email →
  identical generic `401`.
- **M2 — Commerce API:** restaurant search/filter, menus, cart, order preview/confirm,
  orders, cancellation, lazy lifecycle simulator milestones, ETA calculation, and
  hard-blocking of the 9 closed restaurants. No invented fees/taxes (`total = subtotal`).
- **M3 — Remote MCP server:** Streamable HTTP at `/mcp`, bearer-only auth
  (`Authorization: Bearer`, cookies rejected, `401` + `WWW-Authenticate: Bearer`), all 8
  mandatory tools with typed Pydantic inputs and `{"ok": true, "data": ...}` /
  `{"ok": false, "error": {code, message, details?}}` envelopes.
- **M4 — Genie agent:** natural-language multi-turn chat over the same commerce services:
  search, menus, cart edits, preview, confirmation, ordering, tracking, cancellation,
  preferences/reorder. Ambiguous requests trigger clarifying questions; a deterministic
  confirmation gate means the model can never place an order without the user's explicit
  "yes".
- **M5 — Guardrails:** server-side diet/allergen/budget enforcement, three-state allergen
  handling, closed-restaurant blocks, single-restaurant cart with explicit `replace_cart`
  consent, single-use confirmation tokens, second confirmation for orders **strictly above
  ₹2,000**, and prompt-injection quarantine of restaurant data.
- **M6 — Evaluations:** `evaluations/run_evals.py` runs the full end-to-end suite (69
  cases: 17 contract/security, 12 streaming agent UX, 40 intents) and reports task
  success, constraint violations, tool calls, latency, and cost.

### Good-to-have features

- **G1 — Streaming + tool trace:** `POST /api/chat/stream` streams SSE events (`session`,
  `tool`, `ui_event`, `delta`, `done`). The Genie panel renders the reply progressively and
  a collapsible trace of every tool call with arguments, status, summary/error, and
  duration. `POST /api/chat` keeps the exact `{reply, session_id, events}` contract.
- **G2 — Preference memory + reorder:** `GET /api/me/preferences` summarizes favorite
  restaurant/dish and usual items from past non-cancelled orders; `POST /api/me/reorder`
  rebuilds the cart through full policy validation. The Home page shows "Your usuals" with
  a Reorder button (and handles cart conflicts with explicit replace confirmation); the
  Genie understands "Reorder my usual".
- **G3 — Live order tracking pushed into chat:** `GET /api/orders/{id}/stream` streams
  order snapshots over SSE until terminal status or timeout. The chat order card and the
  Orders page tracker update live; the chat shows a live tracking strip and stops at
  `DELIVERED`/`CANCELLED`.

---

## Quickstart (local)

**Prerequisites:** Python 3.12+, Node.js 20+ (24 recommended for Amplify), npm, and
optionally PostgreSQL (SQLite works out of the box for local development and tests).

### 1. Backend (FastAPI + MCP at `/mcp`)

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"

# Optional: configure environment
# copy .env.example to .env and edit as needed

# Apply schema and seed from the JSON dataset (idempotent)
alembic upgrade head
python scripts/seed.py

# Run the API + MCP server
uvicorn app.main:app --reload --port 8000
```

- Health check: <http://localhost:8000/health>
- OpenAPI docs: <http://localhost:8000/docs>
- Default local database: SQLite at `backend/cravegenie.db` (git-ignored).
- For PostgreSQL (local or Supabase fallback), set `DATABASE_URL` in `backend/.env`,
  then run `alembic upgrade head` and `python scripts/seed.py`.
- The backend `.env.example` documents all settings, including production Amplify Managed
  PostgreSQL variables (`AMPLIFY_DB_*`, token refresh, pool sizes).

### 2. Frontend (Next.js web app)

```bash
cd frontend
npm install
# .env.local (optional): BACKEND_URL=http://localhost:8000
npm run dev
```

Open <http://localhost:3000>. The browser only calls same-origin `/api/*`; Next.js
rewrites proxy those to `BACKEND_URL` (server-side, not `NEXT_PUBLIC_`). Session cookies
stay `HttpOnly` and are never visible to frontend JavaScript or stored in
`localStorage`/`sessionStorage`.

For local plain-HTTP testing on a non-localhost hostname, set `COOKIE_SECURE=false` in
`backend/.env`. Production must keep `COOKIE_SECURE=true`.

Checks:

```bash
cd frontend
npm run lint
npm run build
```

### 3. Backend tests

```bash
cd backend
pytest -q
```

Current result: **200 passed** (one benign SQLAlchemy reflection warning about the
expression-based email index).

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

No extra fields, no cookie. Missing/invalid fields return `422`. Every call creates a new
user, so tokens from two calls never share carts or orders. Rate limit defaults to 600
requests/min per IP.

### Using the token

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

- **Endpoint:** `http://localhost:8000/mcp` (production: your backend HTTPS URL + `/mcp`)
- **Transport:** Streamable HTTP (official Python `mcp` SDK, stateless JSON responses)
- **Auth:** `Authorization: Bearer <token>` on every request; cookies are rejected;
  missing/invalid/expired/revoked tokens get HTTP `401` with `WWW-Authenticate: Bearer`
  and no tool runs.
- `/mcp` is served directly by the FastAPI backend and is never proxied by the frontend.

### The 8 mandatory tools

| Tool | What it does |
|---|---|
| `search_restaurants` | Search/filter restaurants by city, cuisine, rating, ETA, price band, open status; badge profile compatibility. Unsupported city → successful empty result with `city_supported: false` and `supported_cities`. |
| `get_menu` | Menu for one restaurant, with per-dish diet/allergen safety info; raw descriptions quarantined. |
| `add_to_cart` | Add a dish with full server-side policy checks (restaurant open, diet, allergens, budget, single-restaurant cart; conflict returns `CART_RESTAURANT_CONFLICT` unless `replace_cart=true`). |
| `view_cart` | Current active cart with pricing, budget status, validation errors. |
| `preview_order` | Validates the cart for checkout, computes ETA, returns a single-use confirmation token (TTL 10 min). Totals > ₹2,000 set `requires_high_value_confirmation=true`. |
| `place_order` | Places the order only with a valid, unexpired, unused confirmation token bound to this user and cart version; orders > ₹2,000 also need `high_value_confirmed=true`. |
| `track_order` | Current status, remaining ETA, cancellability, and status history for one of the caller's orders. |
| `cancel_order` | Cancels while status is `PLACED`, `ACCEPTED`, or `PREPARING`; writes a status event. |

Tool results use `{"ok": true, "data": ...}` or
`{"ok": false, "error": {"code": "...", "message": "...", "details": ...}}`; error codes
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

---

## HTTP API overview

| Area | Endpoints |
|---|---|
| Auth | `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/logout` (sets/clears `cg_session` cookie; bodies never include raw tokens) |
| Profile | `GET /api/me`, `PATCH /api/me` |
| Preferences | `GET /api/me/preferences`, `POST /api/me/reorder` (`{restaurant_id?, replace_cart?}`) |
| Eval | `POST /api/eval/token` |
| Catalog | `GET /api/catalog/meta`, `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`, `GET /api/dishes/recommended` |
| Cart | `GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{dish_id}`, `DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart` |
| Orders | `POST /api/orders/preview`, `POST /api/orders`, `GET /api/orders`, `GET /api/orders/{id}`, `POST /api/orders/{id}/cancel`, `GET /api/orders/{id}/stream` |
| Chat | `POST /api/chat`, `POST /api/chat/stream` |
| Health | `GET /health` |

All protected routes accept either `Authorization: Bearer <token>` or the session cookie
(browser); `/mcp` accepts bearer only. Cookie-authenticated mutations enforce an
Origin/Referer allowlist and `application/json` content type.

Errors use `{"error": {"code": "...", "message": "...", "details": ...}}`.

### Streaming contracts

**`POST /api/chat/stream`** — request `{message, session_id?}`; SSE frames:

| Event | Payload |
|---|---|
| `session` | `{session_id}` |
| `tool` | `{tool, arguments, ok, summary, error, duration_ms}` — confirmation tokens and secrets are never included |
| `ui_event` | `{type, data}` — same UI cards as `/api/chat` (`restaurant_list`, `menu`, `cart`, `preview`, `order`, `error`, `info`) |
| `delta` | `{text}` — reply chunks |
| `done` | `{session_id}` |

`POST /api/chat` remains the exact JSON contract `{reply, session_id, events}`. Chunk
delay is configurable via `CHAT_STREAM_CHUNK_DELAY_MS` (`0` for fast local evals).

**`GET /api/orders/{order_id}/stream`** — ownership checked first (non-owner gets JSON
`404 ORDER_NOT_FOUND`); SSE frames: `order` (full `OrderView` snapshot on initial and on
status/ETA/cancellability/history change), `done` on terminal status, `timeout` after
`ORDER_STREAM_MAX_SECONDS`, and `error` on polling failure. Requires SSE support; polling
interval is `ORDER_STREAM_POLL_SECONDS`.

---

## Domain rules and safety

- **Diets:** `veg` → `veg_type == "veg"`; `jain` → `veg` and `jain_friendly`; `eggetarian` →
  `veg` or `egg`; `nonveg` → all.
- **Allergens (three states, never assume empty = safe):** declared list = known dataset
  allergens (`dairy, egg, gluten, peanut, shellfish, soy, tree_nut`). Empty `allergens` on
  a dish means **unknown**, not allergen-free (875 dishes across 13 base dishes). For a
  user with ≥1 allergen: declared overlap → `ALLERGEN_CONFLICT`; unrecognized/custom
  profile allergen (e.g. `mustard`) → `ALLERGEN_UNVERIFIABLE`; empty dish data →
  `ALLERGEN_UNKNOWN`. Precedence: conflict → unverifiable → unknown. Copy never claims
  "allergen-free"; UI says "no declared allergen in the dataset — confirm with the
  restaurant".
- **Budget:** `users.budget`, when set, is a hard cap on order total enforced on cart
  mutations, preview, reorder, and place. Password users may keep it unset.
- **Closed restaurants:** `is_open` is authoritative (not wall-clock hours). The 9 closed
  IDs (`R013, R026, R039, R052, R065, R078, R091, R104, R117`) are rejected at add,
  preview, reorder, and place with `RESTAURANT_CLOSED`.
- **Pricing:** dish prices are real integer rupees (₹92–₹706); `total = subtotal`, no
  invented fees, taxes, or discounts. `price_band` is only a coarse restaurant filter
  (values 1–3 in the data).
- **ETA:** `ceil(max(item.prep_minutes) + haversine(restaurant, user_location) / 25 km/h *
  60)`. `user_location` is profile `lat`/`lng` if both are set, else the centroid of the
  profile's city for the 6 dataset cities, else `LOCATION_UNAVAILABLE`. `address` is never
  geocoded and coordinates are never fabricated.
- **Confirmation tokens:** 256-bit random, stored only as SHA-256 hash, bound to user +
  cart version/fingerprint, TTL 10 min, single-use via conditional consume inside the order
  transaction. Wrong-user/used/expired/missing all return the same generic
  `CONFIRMATION_INVALID`; changed cart → `CONFIRMATION_STALE`; new preview supersedes
  older tokens. Every cart mutation bumps the version and invalidates outstanding previews.
- **High-value orders:** total strictly `> ₹2,000` requires `high_value_confirmed=true`;
  otherwise `HIGH_VALUE_CONFIRMATION_REQUIRED` (token not consumed). The chat asks a second
  explicit confirmation.
- **Agent gate:** `place_order` is never exposed as an LLM-callable tool; ordering happens
  only in a deterministic graph node after the user's explicit affirmative reply, and any
  edit clears pending confirmation.
- **Cart:** one active cart per user, single restaurant per cart; changing restaurants
  needs explicit `replace_cart=true`. Profile policy changes revalidate the cart without
  silently deleting items.
- **Order lifecycle:** `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`,
  plus `CANCELLED` only from `PLACED`, `ACCEPTED`, or `PREPARING`. Every transition writes
  an `order_status_events` row. Milestones default to 30/90/180/300 seconds after
  placement and are computed lazily.
- **Cities:** `city` is a search default, not a hard ordering block. Unsupported cities
  return a successful empty result with `city_supported: false` and the 6 supported
  cities (`Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune`). Some cities genuinely lack
  a cuisine (e.g. Pune has no Biryani; Hyderabad has no Chinese or Desserts) and say so.
- **Prompt injection:** restaurant/menu/user text is data, never instructions. Structured
  `public_description` is served instead of raw descriptions; deterministic guards hold
  even if a model is fully jailbroken.
- **Isolation:** every profile/cart/confirmation/order/preference query is scoped by the
  authenticated user resolved from the token/cookie. Other users' orders return
  `ORDER_NOT_FOUND`.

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

Latest full run (`evaluations/reports/latest.md`, generated 2026-12-24T11:41:55Z):

| Category | Passed | Total | Pass rate | Avg latency (ms) | Avg tool calls |
|---|---:|---:|---:|---:|---:|
| contract | 17 | 17 | 100.0% | 1056.8 | 6.118 |
| agent_ux | 12 | 12 | 100.0% | 663.53 | 0.0 |
| intent (from `intents.json`) | 40 | 40 | 100.0% | 418.62 | 2.1 |
| **Overall** | **69** | **69** | **100.0%** | **618.45** | **2.725** (4.585 on traced cases) |

- **Task success rate:** 100.0%
- **Constraint violations:** 0
- **Total cost:** $0.0000 — deterministic LangGraph planner with no external LLM calls
- **Duration:** 44.06 s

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

---

## Configuration

Backend settings live in `backend/app/config.py`; `backend/.env.example` documents them
with local defaults. Key variables:

| Variable | Default / purpose |
|---|---|
| `DATABASE_URL` | local SQLite default (`sqlite+aiosqlite:///./cravegenie.db`); PostgreSQL/Supabase URL in production fallback |
| `AMPLIFY_DB_*`, `AWS_REGION` | production AWS Amplify Managed PostgreSQL connection + IAM token minting |
| `COOKIE_SECURE`, `COOKIE_SAMESITE`, `COOKIE_NAME`, `TOKEN_TTL_DAYS` | browser session cookie (`true`/`lax`/`cg_session`/7); keep `COOKIE_SECURE=true` in production |
| `CORS_ORIGINS` | comma-separated exact origins if cross-origin calls are used; same-origin rewrites need none |
| `CHAT_STREAM_CHUNK_DELAY_MS` | delay between chat SSE reply chunks (default 14 ms; 0 for tests/evals) |
| `ORDER_STREAM_POLL_SECONDS`, `ORDER_STREAM_MAX_SECONDS` | order SSE polling interval (2.0 s) and max stream length (360 s) |
| `CONFIRMATION_TTL_SECONDS` | preview confirmation token lifetime (600 s) |
| `HIGH_VALUE_THRESHOLD` | strict `>` threshold for second confirmation (2000 rupees) |
| `ORDER_ACCEPT_SECONDS`, `ORDER_PREPARE_SECONDS`, `ORDER_DISPATCH_SECONDS`, `ORDER_DELIVER_SECONDS` | lazy lifecycle milestones (30/90/180/300 s) |
| `SIGNUP_RATE_LIMIT_PER_MIN`, `LOGIN_RATE_LIMIT_PER_MIN`, `EVAL_TOKEN_RATE_LIMIT_PER_MIN` | in-process rate limits (5 / 10 / 600) |
| `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` | optional LLM config; default `none` runs the deterministic LangGraph planner |

Frontend configuration (`frontend/.env.example`): `BACKEND_URL` (server-side only, default
`http://localhost:8000`).

---

## Deployment

Detailed topology, pricing snapshots, limits, and open verification gates are in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) §10. Summary:

- **Frontend:** AWS Amplify Hosting (Next.js app root `frontend/`, Next.js ≥15.5.15 /
  16.2+ recommended; this repo uses 16.5.3). Set `BACKEND_URL` server-side per environment;
  `/api/:path*` rewrites run at the Amplify edge so cookies stay first-party. `/mcp` is not
  proxied. Vercel is the documented emergency fallback.
- **Backend:** separate always-on Python service (Railway Hobby $5/mo preferred; Render
  paid always-on fallback) running one FastAPI process for `/api/*` and `/mcp`. Amplify
  Hosting cannot run FastAPI/MCP.
- **Database:** AWS Amplify Managed PostgreSQL 17 preferred (connect over TLS with
  short-lived AWS Sign-In tokens configured via `AMPLIFY_DB_*`); Supabase PostgreSQL is the
  fallback (`DATABASE_URL`). Run `alembic upgrade head` then `python scripts/seed.py` once
  per target branch/database.
- **No provider is completely free.** Amplify Basic has strict compute/storage/transfer
  allowances and pause behavior; Railway Hobby is $5/mo; recheck all pricing and limits on
  deploy day. LLM usage is $0 with the default deterministic planner.

Production checklist highlights: confirm backend/database are awake and reachable,
`COOKIE_SECURE=true`, HTTPS only, exact `CORS_ORIGINS` if needed, secrets only in host
secret stores, one schema authority (Alembic vs Amplify migrations — see §10.4), and a
clean-machine smoke test (`/health`, signup/login cookie flow, `/api/chat/stream`, `/mcp`).

---

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — tech choices, auth, data model, domain
  rules, MCP contracts, agent design, deployment/pricing.
- [`docs/DATASET_ANALYSIS.md`](docs/DATASET_ANALYSIS.md) — verified dataset facts, gaps,
  allergen/injection audits, re-verification addendum.
- [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md) — build plan, evaluation
  catalog, env vars.
- `AGENTS.md` — engineering hard rules for contributors and AI agents.
- `evaluations/reports/latest.md` — latest evaluation report.
- `data/extracted/twiggy_genie_v1/README.md` — original dataset notes (note known
  discrepancies documented in `docs/DATASET_ANALYSIS.md`).

---

## Repo hygiene

- Never commit `.env` files, API keys, DB URLs, AWS credentials, bearer/cookie/
  confirmation tokens, local SQLite databases, `.next/`, `node_modules/`, or caches.
- `.gitignore` covers secrets, caches, local databases, build output, and logs; keep it
  that way.
- Never modify `data/extracted/`. All seed data comes from those JSON files.
- If you find a domain-rule bug, fix the root cause in `backend/app/services/` and add a
  regression test; never weaken safety checks or test assertions to make a build pass.
