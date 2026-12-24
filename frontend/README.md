# CraveGenie — Web App

Next.js 16 (App Router) + TypeScript + Tailwind CSS v4 frontend for **CraveGenie — Your Cravings. One Intelligent Genie.**

This directory (`frontend/`) is the application root for AWS Amplify Hosting.

## How it talks to the backend

The browser only calls same-origin `/api/*` routes. `next.config.ts` rewrites them to the FastAPI backend:

```
/api/:path*  ->  ${BACKEND_URL}/api/:path*
```

`BACKEND_URL` is a server-side environment variable (not `NEXT_PUBLIC_`). It defaults to `http://localhost:8000` when unset. Copy `.env.example` to `.env.local` for local overrides.

Authentication uses the backend's `HttpOnly; Secure; SameSite=Lax` session cookie, passed through the same-origin rewrite. The frontend never receives or stores tokens, and never uses `localStorage` or `sessionStorage`.

## Local development

Start the backend on `http://localhost:8000`, then:

```bash
npm install
npm run dev
```

Open `http://localhost:3000`.

## Production build

```bash
npm run build
npm run start
```

On AWS Amplify Hosting set `BACKEND_URL` to the public HTTPS URL of the backend service (without a trailing slash), e.g. `https://api.example.com`.
