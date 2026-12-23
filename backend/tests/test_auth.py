"""Auth (signup/login/logout, opaque tokens, cookie CSRF, rate limits) + eval tokens."""
from __future__ import annotations

import hashlib
from http.cookies import SimpleCookie

import httpx
from sqlalchemy import func, select

from app.models import AuthToken, User, UserAllergen
from tests.conftest import BASE_URL, make_env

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


def _fresh_client(env) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url=BASE_URL)


def _cookie_value(response: httpx.Response, name: str = "cg_session") -> str:
    c = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        c.load(header)
    assert name in c, response.headers.get_list("set-cookie")
    return c[name].value


def _set_cookie_header(response: httpx.Response) -> str:
    headers = [h for h in response.headers.get_list("set-cookie") if h.startswith("cg_session=")]
    assert headers, response.headers.get_list("set-cookie")
    return headers[0]


SIGNUP = {
    "name": "Asha Rao",
    "email": "Asha@Example.com",
    "password": "correct horse battery",
    "city": "Bengaluru",
    "diet": "veg",
    "allergens": ["peanuts"],
    "budget": 900,
}


# ---------------------------------------------------------------------------
# Signup / login / logout
# ---------------------------------------------------------------------------
async def test_signup_sets_hardened_cookie_and_never_exposes_secrets(env):
    async with _fresh_client(env) as client:
        r = await client.post("/api/auth/signup", json=SIGNUP)
        assert r.status_code == 201, r.text
        body = r.json()
        assert set(body) == PROFILE_KEYS
        assert body["name"] == "Asha Rao"
        assert body["email"] == "asha@example.com"
        assert body["city"] == "Bengaluru"
        assert body["diet"] == "veg"
        assert body["allergens"] == ["peanut"]
        assert body["budget"] == 900
        assert body["address"] is None and body["lat"] is None and body["lng"] is None

        raw_token = _cookie_value(r)
        header = _set_cookie_header(r)
        lowered = header.lower()
        assert "httponly" in lowered
        assert "secure" in lowered
        assert "samesite=lax" in lowered
        assert "path=/" in lowered
        assert len(raw_token) >= 40
        # No secrets in JSON body.
        assert raw_token not in r.text
        assert SIGNUP["password"] not in r.text
        assert "password" not in body and "token" not in body
        assert "$argon2" not in r.text

        # The HttpOnly cookie is stored by the browser and sent automatically.
        me = await client.get("/api/me")
        assert me.status_code == 200
        assert me.json()["email"] == "asha@example.com"

    async with env.db() as session:
        user = (await session.execute(select(User).where(User.email == "asha@example.com"))).scalar_one()
        assert user.password_hash.startswith("$argon2id$")
        assert SIGNUP["password"] not in user.password_hash
        assert user.is_eval is False
        assert user.budget == 900
        token_rows = (await session.execute(select(AuthToken).where(AuthToken.user_id == user.id))).scalars().all()
        assert len(token_rows) == 1
        assert token_rows[0].token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
        assert raw_token not in token_rows[0].token_hash
        allergens = (
            await session.execute(select(UserAllergen.allergen).where(UserAllergen.user_id == user.id))
        ).scalars().all()
        assert list(allergens) == ["peanut"]

    # Cookie-authenticated call works in the dedicated client too.
    async with _fresh_client(env) as client:
        r = await client.post("/api/auth/signup", json={**SIGNUP, "email": "second@example.com"})
        assert r.status_code == 201
        r = await client.get("/api/me")
        assert r.status_code == 200
        assert r.json()["email"] == "second@example.com"


async def test_signup_validation_and_duplicate_email_409(env):
    async with _fresh_client(env) as client:
        r = await client.post("/api/auth/signup", json=SIGNUP)
        assert r.status_code == 201

        # Same email with different case/whitespace -> 409 EMAIL_TAKEN.
        r = await client.post("/api/auth/signup", json={**SIGNUP, "email": "  ASHA@example.COM "})
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "EMAIL_TAKEN"

        # Invalid payloads -> 422 and never echo the submitted password.
        too_short_secret = "Zq7!x"
        bad = {**SIGNUP, "email": "new@example.com", "password": too_short_secret}
        r = await client.post("/api/auth/signup", json=bad)
        assert r.status_code == 422
        assert too_short_secret not in r.text
        detail = r.json()["detail"]
        assert all("input" not in d and "ctx" not in d for d in detail)

        secret_pw = "ValidLengthSecret123!"
        r = await client.post(
            "/api/auth/signup",
            json={**SIGNUP, "email": "new2@example.com", "password": secret_pw, "extra_field": "nope"},
        )
        assert r.status_code == 422
        assert secret_pw not in r.text
        assert "extra_field" in r.text

        r = await client.post(
            "/api/auth/signup",
            json={**SIGNUP, "email": "new3@example.com", "lat": 12.0},  # missing lng
        )
        assert r.status_code == 422

    async with env.db() as session:
        count = (await session.execute(select(func.count()).select_from(User))).scalar_one()
        assert count == 1


async def test_login_generic_errors_and_fresh_token(env):
    async with _fresh_client(env) as client:
        r = await client.post("/api/auth/signup", json=SIGNUP)
        assert r.status_code == 201
        signup_cookie = _cookie_value(r)

        bad_pw = await client.post(
            "/api/auth/login", json={"email": "asha@example.com", "password": "wrong password"}
        )
        unknown = await client.post(
            "/api/auth/login", json={"email": "nobody@example.com", "password": "wrong password"}
        )
        assert bad_pw.status_code == unknown.status_code == 401
        assert bad_pw.json() == unknown.json()
        assert bad_pw.json()["error"]["code"] == "INVALID_CREDENTIALS"
        assert bad_pw.headers.get("www-authenticate") == "Bearer"

        r = await client.post(
            "/api/auth/login", json={"email": " ASHA@Example.com ", "password": SIGNUP["password"]}
        )
        assert r.status_code == 200, r.text
        assert set(r.json()) == PROFILE_KEYS
        login_cookie = _cookie_value(r)
        assert login_cookie != signup_cookie
        assert login_cookie not in r.text
        header = _set_cookie_header(r).lower()
        assert "httponly" in header and "secure" in header and "samesite=lax" in header

    # Both tokens are independently valid (one token -> one user).
    for token in (signup_cookie, login_cookie):
        r = await env.client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200
        assert r.json()["email"] == "asha@example.com"


async def test_bearer_and_cookie_auth_plus_malformed_headers(env):
    raw = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=500)
    r = await env.client.get("/api/me", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 200
    assert r.json()["city"] == "Pune"

    # No auth.
    r = await env.client.get("/api/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"
    assert r.headers.get("www-authenticate") == "Bearer"

    # Cookie auth without any Origin/Referer is allowed for GET.
    r = await env.client.get("/api/me", headers={"Cookie": f"cg_session={raw}"})
    assert r.status_code == 200
    assert r.json()["city"] == "Pune"

    # Malformed Authorization headers are rejected even if a valid cookie is present.
    for header in ("Bearer", "Bearer ", "Bearer a b", "Basic dXNlcjpwYXNz", "Token abc", "bearer"):
        r = await env.client.get(
            "/api/me", headers={"Authorization": header, "Cookie": f"cg_session={raw}"}
        )
        assert r.status_code == 401, header
        assert r.json()["error"]["code"] == "UNAUTHORIZED"

    # Invalid/unknown token.
    r = await env.client.get("/api/me", headers={"Authorization": "Bearer not-a-real-token"})
    assert r.status_code == 401


async def test_cookie_csrf_protections_and_bearer_bypass(env):
    raw = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=500)
    cookie = {"Cookie": f"cg_session={raw}"}

    # Evil Origin on cookie mutation -> 403 CSRF_REJECTED, token still valid.
    r = await env.client.patch(
        "/api/me", json={"name": "Hacked"}, headers={**cookie, "Origin": "https://evil.example"}
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CSRF_REJECTED"
    assert (await env.me(raw))["name"] != "Hacked"

    # Same-origin allowed origin works.
    r = await env.client.patch(
        "/api/me", json={"name": "Asha"}, headers={**cookie, "Origin": BASE_URL}
    )
    assert r.status_code == 200
    assert r.json()["name"] == "Asha"

    # Referer allowlist also works (evil referer rejected).
    r = await env.client.patch(
        "/api/me", json={"name": "Evil"}, headers={**cookie, "Referer": "https://evil.example/x"}
    )
    assert r.status_code == 403
    r = await env.client.patch(
        "/api/me", json={"name": "Asha 2"}, headers={**cookie, "Referer": f"{BASE_URL}/profile"}
    )
    assert r.status_code == 200
    assert r.json()["name"] == "Asha 2"

    # Cookie mutation with a body must be application/json.
    r = await env.client.patch(
        "/api/me",
        content='{"name":"X"}',
        headers={**cookie, "Content-Type": "text/plain", "Origin": BASE_URL},
    )
    assert r.status_code == 415
    assert r.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"

    # Bearer requests are not subject to cookie CSRF rules.
    r = await env.client.patch(
        "/api/me",
        content='{"name":"Bearer Name"}',
        headers={
            "Authorization": f"Bearer {raw}",
            "Content-Type": "application/json",
            "Origin": "https://evil.example",
        },
    )
    assert r.status_code == 200
    assert r.json()["name"] == "Bearer Name"


async def test_logout_revokes_token_and_clears_cookie(env):
    async with _fresh_client(env) as client:
        r = await client.post("/api/auth/signup", json=SIGNUP)
        assert r.status_code == 201
        raw = _cookie_value(r)
        assert (await client.get("/api/me")).status_code == 200

        # Cookie logout with allowed origin succeeds (204) and clears the cookie.
        r = await client.post("/api/auth/logout", headers={"Origin": BASE_URL})
        assert r.status_code == 204
        cleared = _set_cookie_header(r).lower()
        assert "cg_session=" in cleared
        assert "max-age=0" in cleared
        assert cleared.startswith('cg_session=""')

    # Revoked token is rejected via both cookie and bearer.
    r = await env.client.get("/api/me", headers={"Cookie": f"cg_session={raw}"})
    assert r.status_code == 401
    r = await env.client.get("/api/me", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 401

    # Bearer logout revokes and returns 204.
    other = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=500)
    r = await env.client.post("/api/auth/logout", headers={"Authorization": f"Bearer {other}"})
    assert r.status_code == 204
    r = await env.client.post("/api/auth/logout", headers={"Authorization": f"Bearer {other}"})
    assert r.status_code == 401


async def test_token_expiry_boundary_and_revocation_in_db(env):
    raw = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=500)
    bearer = {"Authorization": f"Bearer {raw}"}
    assert (await env.client.get("/api/me", headers=bearer)).status_code == 200

    # One second before 7-day TTL: still valid.
    env.clock.advance(days=7, seconds=-1)
    assert (await env.client.get("/api/me", headers=bearer)).status_code == 200

    # Exactly at expiry: rejected.
    env.clock.advance(seconds=1)
    r = await env.client.get("/api/me", headers=bearer)
    assert r.status_code == 401

    # Expired tokens cannot be logged out (revoke requires a live token).
    r = await env.client.post("/api/auth/logout", headers=bearer)
    assert r.status_code == 401

    # Fresh token: direct DB revocation check.
    fresh = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=500)
    async with env.db() as session:
        row = (
            await session.execute(
                select(AuthToken).where(AuthToken.token_hash == hashlib.sha256(fresh.encode()).hexdigest())
            )
        ).scalar_one()
        assert row.revoked_at is None
        row.revoked_at = env.clock.now
        await session.commit()
    r = await env.client.get("/api/me", headers={"Authorization": f"Bearer {fresh}"})
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------
async def test_rate_limits_return_429_with_retry_after(seeded_db):
    async with make_env(
        seeded_db, signup_rate_limit_per_min=2, login_rate_limit_per_min=2, eval_token_rate_limit_per_min=1
    ) as limited:
        for i in range(2):
            r = await limited.client.post(
                "/api/auth/signup", json={**SIGNUP, "email": f"u{i}@example.com"}
            )
            assert r.status_code == 201
        r = await limited.client.post("/api/auth/signup", json={**SIGNUP, "email": "u2@example.com"})
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "RATE_LIMITED"
        retry_after = r.headers.get("retry-after")
        assert retry_after is not None and 1 <= int(retry_after) <= 61
        assert r.json()["error"]["details"]["retry_after_seconds"] == int(retry_after)

        for _ in range(2):
            r = await limited.client.post(
                "/api/auth/login", json={"email": "u0@example.com", "password": "wrong"}
            )
            assert r.status_code == 401
        r = await limited.client.post(
            "/api/auth/login", json={"email": "u0@example.com", "password": "wrong"}
        )
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "RATE_LIMITED"

        payload = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}
        r = await limited.client.post("/api/eval/token", json=payload)
        assert r.status_code == 200
        r = await limited.client.post("/api/eval/token", json=payload)
        assert r.status_code == 429
        assert r.headers.get("retry-after")


# ---------------------------------------------------------------------------
# Eval token contract
# ---------------------------------------------------------------------------
async def test_eval_token_exact_contract_fresh_isolated_users(env):
    payload = {"diet": "veg", "allergens": ["peanuts"], "city": "Pune", "budget": 500}
    r = await env.client.post("/api/eval/token", json=payload)
    assert r.status_code == 200, r.text
    assert r.json() == {"token": r.json()["token"]}
    assert set(r.json()) == {"token"}
    assert not r.headers.get_list("set-cookie")
    token1 = r.json()["token"]

    r2 = await env.client.post("/api/eval/token", json=payload)
    assert r2.status_code == 200
    token2 = r2.json()["token"]
    assert token1 != token2

    a = await env.me(token1)
    b = await env.me(token2)
    assert a["id"] != b["id"]
    assert a["email"] != b["email"]
    for profile in (a, b):
        assert profile["name"] == "Eval User"
        assert profile["email"].endswith("@eval.cravegenie.local")
        assert "eval+" in profile["email"]
        assert profile["address"] is None and profile["lat"] is None and profile["lng"] is None
        assert profile["diet"] == "veg"
        assert profile["allergens"] == ["peanut"]
        assert profile["city"] == "Pune"
        assert profile["budget"] == 500

    async with env.db() as session:
        users = (await session.execute(select(User).where(User.id.in_([a["id"], b["id"]])))).scalars().all()
        assert len(users) == 2
        for u in users:
            assert u.is_eval is True
            assert u.password_hash is None
            assert u.email.endswith("@eval.cravegenie.local")
        hashes = (
            await session.execute(select(AuthToken.token_hash).where(AuthToken.user_id.in_([a["id"], b["id"]])))
        ).scalars().all()
        assert set(hashes) == {
            hashlib.sha256(token1.encode()).hexdigest(),
            hashlib.sha256(token2.encode()).hexdigest(),
        }


async def test_eval_token_normalizes_allergens_and_accepts_any_city(env):
    payload = {
        "diet": "jain",
        "allergens": ["Peanuts", "milk", "eggs", "Soya", "tree nuts", "groundnut(s)", "Kiwi", "custom thing"],
        "city": "  Atlantis  ",
        "budget": 1234,
    }
    r = await env.client.post("/api/eval/token", json=payload)
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    profile = await env.me(token)
    assert profile["allergens"] == [
        "custom thing",
        "dairy",
        "egg",
        "kiwi",
        "peanut",
        "soy",
        "tree_nut",
    ]
    assert profile["city"] == "Atlantis"
    assert profile["diet"] == "jain"
    assert profile["budget"] == 1234

    # Empty allergens list is accepted (unknown/unverified, never allergen-free).
    r = await env.client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Nowhereville", "budget": 1},
    )
    assert r.status_code == 200
    profile = await env.me(r.json()["token"])
    assert profile["allergens"] == []
    assert profile["city"] == "Nowhereville"


async def test_eval_token_validation_creates_no_users(env):
    async with env.db() as session:
        before = (await session.execute(select(func.count()).select_from(User))).scalar_one()
    valid = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}

    bad_payloads = []
    for key in valid:
        missing = dict(valid)
        missing.pop(key)
        bad_payloads.append(missing)
    bad_payloads.extend(
        [
            {**valid, "diet": "vegan"},
            {**valid, "diet": None},
            {**valid, "diet": "veg", "budget": 0},
            {**valid, "budget": -5},
            {**valid, "budget": 500.0},
            {**valid, "budget": "500"},
            {**valid, "budget": True},
            {**valid, "allergens": "peanut"},
            {**valid, "allergens": [""]},
            {**valid, "allergens": ["  "]},
            {**valid, "allergens": [123]},
            {**valid, "city": ""},
            {**valid, "city": "   "},
            {**valid, "extra": "nope"},
        ]
    )
    for payload in bad_payloads:
        r = await env.client.post("/api/eval/token", json=payload)
        assert r.status_code == 422, (payload, r.text)
        assert r.json()["detail"]
        assert all("input" not in d for d in r.json()["detail"])

    # Malformed JSON.
    r = await env.client.post(
        "/api/eval/token", content="{not json", headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 422

    async with env.db() as session:
        after = (await session.execute(select(func.count()).select_from(User))).scalar_one()
        tokens = (await session.execute(select(func.count()).select_from(AuthToken))).scalar_one()
    assert after == before and tokens == 0
