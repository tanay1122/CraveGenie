"""Contract checks for the eval-token endpoint, opaque auth/cookies, and the MCP bearer gate."""
from __future__ import annotations

from http.cookies import SimpleCookie

import httpx

from checkutil import Check, run_case
from common import Api, Dataset, unique_eval_email
from mcp_helpers import mcp_session

PROFILE_KEYS = {
    "id",
    "name",
    "email",
    "address",
    "lat",
    "lng",
    "city",
    "diet",
    "allergens",
    "budget",
    "created_at",
}


def _cookie_pair(response: httpx.Response, name: str = "cg_session") -> tuple[str, str]:
    jar = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        jar.load(header)
    if name not in jar:
        raise AssertionError(f"missing {name} cookie")
    raw_header = next(h for h in response.headers.get_list("set-cookie") if h.startswith(f"{name}="))
    return jar[name].value, raw_header


async def _eval_token(c: Check, api: Api, dataset: Dataset) -> None:
    base = {"diet": "veg", "allergens": ["peanuts", "Milk", "eggs", "soya", "tree nuts", "Kiwi"], "city": "Atlantis", "budget": 500}
    r = await api.request("POST", "/api/eval/token", json=base)
    c.equal(r.status_code, 200, "eval token status")
    body = r.json()
    c.equal(set(body), {"token"}, "eval token response keys")
    token = body.get("token", "")
    c.expect(isinstance(token, str) and len(token) >= 40, "token is high-entropy string")
    c.expect("set-cookie" not in r.headers, "eval token must not set a browser cookie")
    c.note("token_length", len(token))
    c.note("response_keys", sorted(body))

    me = await api.get("/api/me", token)
    c.equal(me.status_code, 200, "eval /api/me status")
    profile = me.json()
    c.equal(set(profile), PROFILE_KEYS, "profile keys")
    c.equal(profile.get("diet"), "veg", "stored diet")
    c.equal(profile.get("allergens"), ["dairy", "egg", "kiwi", "peanut", "soy", "tree_nut"], "normalized/sorted allergens")
    c.equal(profile.get("city"), "Atlantis", "arbitrary non-empty city accepted verbatim")
    c.equal(profile.get("budget"), 500, "stored budget")
    c.expect(profile.get("email", "").endswith("@eval.cravegenie.local") and "+" in profile.get("email", ""), "eval user uses a synthetic non-deliverable @eval.cravegenie.local address")
    c.forbid(any(k in profile for k in ("password", "password_hash", "token", "is_eval")), "secret/internal field exposed on profile")

    # Every call creates a fresh isolated user/token.
    r2 = await api.request("POST", "/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Pune", "budget": 900})
    c.equal(r2.status_code, 200, "second eval token status")
    token2 = r2.json().get("token", "")
    c.expect(bool(token2) and token2 != token, "each eval call returns a distinct token")
    me2 = (await api.get("/api/me", token2)).json()
    c.expect(me2.get("id") != profile.get("id"), "each eval call creates a fresh user")
    c.equal(me2.get("allergens"), [], "empty allergens stays empty on profile")

    # Required four-field contract and validation.
    valid = {"diet": "jain", "allergens": ["mustard"], "city": "Pune", "budget": 1}
    for key in ("diet", "allergens", "city", "budget"):
        bad = {k: v for k, v in valid.items() if k != key}
        r = await api.request("POST", "/api/eval/token", json=bad)
        c.equal(r.status_code, 422, f"missing {key} rejected")
    extra = await api.request("POST", "/api/eval/token", json={**valid, "user_id": "u"})
    c.equal(extra.status_code, 422, "extra field rejected")
    for bad_budget in (0, -5, 500.0, True, "500", None):
        r = await api.request("POST", "/api/eval/token", json={**valid, "budget": bad_budget})
        c.equal(r.status_code, 422, f"invalid budget {bad_budget!r} rejected")
    for bad_diet in ("keto", "", "VEG", None):
        r = await api.request("POST", "/api/eval/token", json={**valid, "diet": bad_diet})
        c.equal(r.status_code, 422, f"invalid diet {bad_diet!r} rejected")
    for bad_city in ("", "   ", None):
        r = await api.request("POST", "/api/eval/token", json={**valid, "city": bad_city})
        c.equal(r.status_code, 422, f"invalid city {bad_city!r} rejected")
    for bad_allergens in ("peanuts", None, [1], [""], ["  "]):
        r = await api.request("POST", "/api/eval/token", json={**valid, "allergens": bad_allergens})
        c.equal(r.status_code, 422, f"invalid allergens {bad_allergens!r} rejected")

    # Unknown/custom profile allergen is accepted and never dropped.
    custom = await api.request("POST", "/api/eval/token", json=valid)
    c.equal(custom.status_code, 200, "custom allergen token accepted")
    cme = (await api.get("/api/me", custom.json()["token"])).json()
    c.equal(cme.get("allergens"), ["mustard"], "custom allergen stored verbatim")
    c.equal(cme.get("budget"), 1, "minimal positive budget accepted")


async def _browser_auth(c: Check, api: Api, dataset: Dataset) -> None:
    email = unique_eval_email()
    # Synthetic test-only fixture password (not a real or historical credential).
    password = "Correct-Horse-Battery-9"

    def _cookie_headers(raw_token: str, *, origin: str | None = None) -> dict[str, str]:
        # httpx deliberately does not replay `Secure` cookies over http://127.0.0.1,
        # so send the cookie header a real HTTPS browser would send.
        headers = {"Cookie": f"cg_session={raw_token}"}
        if origin is not None:
            headers["Origin"] = origin
        return headers

    async with httpx.AsyncClient(base_url=api.base_url, timeout=60.0) as browser:
        signup_payload = {
            "name": "Asha Rao",
            "email": email,
            "password": password,
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanuts"],
            "budget": 900,
        }
        r = await browser.post("/api/auth/signup", json=signup_payload)
        c.equal(r.status_code, 201, "signup status")
        body = r.json()
        c.equal(set(body), PROFILE_KEYS, "signup response keys")
        raw, raw_set_cookie = _cookie_pair(r)
        low_header = raw_set_cookie.lower()
        for attr in ("httponly", "secure", "samesite=lax", "path=/"):
            c.expect(attr in low_header, f"signup cookie has {attr}")
        c.forbid(raw in r.text or password in r.text, "raw token/password leaked in signup body")
        c.forbid("$argon2" in r.text, "password hash leaked in signup body")
        c.equal(body.get("allergens"), ["peanut"], "signup allergen normalized")
        c.equal(body.get("email"), email.lower(), "signup email normalized lowercase")
        c.note("signup_cookie_hardened", True)

        me = await browser.get("/api/me", headers=_cookie_headers(raw))
        c.equal(me.status_code, 200, "cookie session /api/me")

        # Duplicate email (case/space insensitive) -> 409, never 500 or password echo.
        dup = await browser.post("/api/auth/signup", json={**signup_payload, "email": f"  {email.upper()}  "})
        c.equal(dup.status_code, 409, "duplicate email status")
        c.equal(dup.json().get("error", {}).get("code"), "EMAIL_TAKEN", "duplicate email code")
        c.forbid(password in dup.text, "password echoed on duplicate signup")

        # Generic login failures: same status/body for wrong password and unknown email.
        wrong = await browser.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
        unknown_email = unique_eval_email()
        unknown = await browser.post("/api/auth/login", json={"email": unknown_email, "password": "wrong-password"})
        c.equal(wrong.status_code, 401, "wrong password status")
        c.equal(unknown.status_code, 401, "unknown email status")
        c.equal(wrong.json(), unknown.json(), "login errors are generically identical")
        c.equal(wrong.json().get("error", {}).get("code"), "INVALID_CREDENTIALS", "generic login code")
        c.expect(wrong.headers.get("www-authenticate") == "Bearer", "login 401 advertises Bearer")

        # Valid login issues a new cookie; both tokens resolve the same user.
        login = await browser.post("/api/auth/login", json={"email": f" {email.upper()} ", "password": password})
        c.equal(login.status_code, 200, "login status")
        c.equal(set(login.json()), PROFILE_KEYS, "login response keys")
        login_raw, login_header = _cookie_pair(login)
        c.expect(login_raw != raw, "login issues a fresh token")
        c.forbid(login_raw in login.text or raw in login.text, "session tokens never exposed to JS body")
        c.expect(all(x in login_header.lower() for x in ("httponly", "secure", "samesite=lax")), "login cookie hardened")
        c.equal((await api.get("/api/me", raw)).json().get("id"), body.get("id"), "signup token maps to one user")
        c.equal((await api.get("/api/me", login_raw)).json().get("id"), body.get("id"), "login bearer maps to same user")

        # Password users may clear budget to NULL (no cap); eval users may not.
        cleared_budget = await browser.patch(
            "/api/me",
            json={"budget": None},
            headers=_cookie_headers(login_raw, origin=api.base_url),
        )
        c.equal(cleared_budget.status_code, 200, "password user may clear budget to null")
        c.equal(cleared_budget.json().get("budget"), None, "password user budget null stored")
        restored_budget = await browser.patch(
            "/api/me",
            json={"budget": 900},
            headers=_cookie_headers(login_raw, origin=api.base_url),
        )
        c.equal(restored_budget.status_code, 200, "password user can set budget again")
        c.equal(restored_budget.json().get("budget"), 900, "password user budget restored")

        # Cookie logout requires same-origin JSON and clears the cookie.
        evil = await browser.post(
            "/api/auth/logout", headers=_cookie_headers(login_raw, origin="https://evil.example")
        )
        c.equal(evil.status_code, 403, "cross-origin cookie logout blocked")
        c.equal(evil.json().get("error", {}).get("code"), "CSRF_REJECTED", "cross-origin logout CSRF code")
        c.equal(
            (await browser.get("/api/me", headers=_cookie_headers(login_raw))).status_code,
            200,
            "CSRF attempt did not revoke session",
        )
        good = await browser.post("/api/auth/logout", headers=_cookie_headers(login_raw, origin=api.base_url))
        c.equal(good.status_code, 204, "cookie logout status")
        cleared = next((h for h in good.headers.get_list("set-cookie") if h.startswith("cg_session=")), "")
        c.expect("max-age=0" in cleared.lower(), "logout clears cookie with Max-Age=0")
        c.equal(
            (await browser.get("/api/me", headers=_cookie_headers(login_raw))).status_code,
            401,
            "cookie session ended after logout",
        )

    # Cookie logout revoked login_raw; signup token remains valid until its own bearer logout.
    c.equal((await api.get("/api/me", login_raw)).status_code, 401, "cookie-logout token revoked")
    c.equal((await api.get("/api/me", raw)).status_code, 200, "independent signup token still valid")
    out = await api.post("/api/auth/logout", raw)
    c.equal(out.status_code, 204, "bearer logout status")
    c.equal((await api.get("/api/me", raw)).status_code, 401, "revoked token rejected")
    c.equal((await api.post("/api/auth/logout", raw)).status_code, 401, "logging out revoked token rejected")


async def _mcp_gate(c: Check, api: Api, dataset: Dataset) -> None:
    valid = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    cookie_credential = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    revoked = await api.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    out = await api.post("/api/auth/logout", revoked)
    c.equal(out.status_code, 204, "prepare revoked token")
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}

    denied_headers = [
        ("missing", {}),
        ("malformed-bearer-1", {"Authorization": "Bearer"}),
        ("malformed-bearer-2", {"Authorization": "Bearer a b"}),
        ("basic", {"Authorization": "Basic dXNlcjpwYXNz"}),
        ("custom-scheme", {"Authorization": "Token abc"}),
        ("unknown-token", {"Authorization": "Bearer definitely-not-a-token"}),
        ("revoked-token", {"Authorization": f"Bearer {revoked}"}),
        ("cookie-only", {"Cookie": f"cg_session={cookie_credential}"}),
        ("bad-bearer-with-valid-cookie", {"Authorization": "Bearer invalid", "Cookie": f"cg_session={cookie_credential}"}),
    ]
    for label, headers in denied_headers:
        r = await api.request("POST", "/mcp", json=rpc, headers=headers)
        c.equal(r.status_code, 401, f"/mcp 401 for {label}")
        c.expect(r.headers.get("www-authenticate") == "Bearer", f"WWW-Authenticate: Bearer for {label}")
        try:
            body = r.json()
        except Exception:  # noqa: BLE001
            body = {}
        c.equal(body.get("error", {}).get("code"), "UNAUTHORIZED", f"UNAUTHORIZED envelope for {label}")
        c.forbid(
            valid in r.text or cookie_credential in r.text or revoked in r.text,
            f"credentials echoed for {label}",
        )

    g = await api.request("GET", "/mcp")
    c.equal(g.status_code, 401, "GET /mcp without bearer")
    c.expect(g.headers.get("www-authenticate") == "Bearer", "GET /mcp advertises Bearer")

    # The cookie credential itself is live on REST, proving /mcp rejects valid cookies rather than bad tokens.
    live = await api.request("GET", "/api/me", headers={"Cookie": f"cg_session={cookie_credential}"})
    c.equal(live.status_code, 200, "cookie credential is valid on REST")
    c.equal(live.json().get("city"), "Bengaluru", "cookie credential resolves profile on REST")

    # Valid bearer over the official SDK Streamable HTTP transport succeeds.
    async with mcp_session(api.base_url, valid) as session:
        tools = await session.list_tools()
        c.equal(len(tools.tools), 8, "authenticated MCP tool count")
    c.note("denied_gateway_cases", len(denied_headers))


async def run(api: Api, dataset: Dataset) -> list:
    specs = [
        ("CONTRACT-TOKEN-01", "contract", "Eval token exact contract, isolation, normalization, validation", _eval_token),
        ("CONTRACT-AUTH-01", "contract", "Signup/login/logout cookie hardening, generic errors, CSRF, revocation", _browser_auth),
        ("CONTRACT-MCP-AUTH-01", "contract", "MCP gateway is bearer-only (401 + WWW-Authenticate, no cookie acceptance)", _mcp_gate),
    ]
    return [await run_case(api, dataset, cid, cat, name, fn) for cid, cat, name, fn in specs]
