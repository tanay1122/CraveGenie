# CraveGenie — Web App

Next.js 16 (App Router) + TypeScript + Tailwind CSS v4 frontend for **CraveGenie — Your Cravings. One Intelligent Genie.**

**Live deployment (Vercel):** <https://crave-genie.vercel.app/> · **Backend + MCP (Render):** <https://cravegenie-api-nwy6.onrender.com/> (MCP at `/mcp`)

## How it talks to the backend

The browser only calls same-origin `/api/*` routes. `next.config.ts` rewrites them to the FastAPI backend:

```
/api/:path*  ->  ${BACKEND_URL}/api/:path*
```

`BACKEND_URL` is a server-side environment variable (not `NEXT_PUBLIC_`) and trailing slashes are stripped. It defaults to `http://localhost:8000` when unset. Copy `.env.example` to `.env.local` for local overrides. `/mcp` is **not** proxied: MCP clients call the backend's `/mcp` endpoint directly with `Authorization: Bearer`.

On Vercel, `BACKEND_URL` is set server-side to `https://cravegenie-api-nwy6.onrender.com`. No frontend secrets are required.

## Authentication and browser storage

Authentication uses the backend's `HttpOnly; Secure; SameSite=Lax` session cookie (`cg_session` by default), passed through the same-origin rewrite so it stays first-party. Frontend JavaScript never receives or stores bearer tokens, never reads `document.cookie`, and never uses `sessionStorage`. Order-confirmation tokens returned by preview live only in React state, never in browser storage.

`localStorage` is used only by `lib/recent.ts`, under the key `cravegenie.recent_restaurants.v1`, to remember up to 8 recently explored restaurant IDs (validated `R###` IDs only — no tokens or personal data) for the home page's recently explored section. If `localStorage` is unavailable (for example private browsing), browsing still works normally.

Cookie-authenticated mutations still send the browser `Origin` header through the proxy, so the backend's `CORS_ORIGINS` must include the exact frontend origin:

- Local: `CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000` (in the backend `.env`)
- Production: the Vercel origin (`https://crave-genie.vercel.app`), configured on Render

Without the matching origin, cookie mutations fail with `403 CSRF_REJECTED`.

## Local development

Start the backend on `http://localhost:8000` (or set `BACKEND_URL` in `.env.local`), then:

```bash
cp .env.example .env.local   # Windows PowerShell: Copy-Item .env.example .env.local
npm install
npm run dev
```

Open <http://localhost:3000>.

## Checks and production build

```bash
npx tsc --noEmit
npm run lint
npm run build
npm run start
```

All three checks (typecheck, lint, production build) passed on 2026-12-27. There is no committed frontend automated test suite; API behavior is covered by the backend `pytest` suite (221 tests), the 69-case end-to-end evaluation suite (69/69 against live production), and live smoke checks through the Vercel proxy. See `../README.md` and `../docs/ARCHITECTURE.md` §9 and §13.

## Deployment (Vercel, live)

- **Live URL:** <https://crave-genie.vercel.app/>
- **Framework:** Next.js 16 App Router, project root `frontend/`
- **Environment:** `BACKEND_URL=https://cravegenie-api-nwy6.onrender.com` (plain server-side variable; no `NEXT_PUBLIC_*` needed; no frontend secrets)
- **Routing:** same-origin `/api/*` rewrite to Render; `/mcp` called directly on Render and not proxied
- **Database:** Supabase PostgreSQL, reached only by the Render backend via a secret `DATABASE_URL`

`amplify.jsonc` is an unused historical AWS Amplify alternative config — the active deployment is Vercel. See `../docs/ARCHITECTURE.md` §10 for the deployed topology, production verification, and free-tier caveats (Render cold starts, Supabase Free inactivity pause), and §10.4 for historical Amplify notes.
