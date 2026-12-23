"""Security helper tests: Argon2id passwords, opaque tokens, hashing."""
from __future__ import annotations

import hashlib
import re

from app.config import Settings
from app.security import (
    generate_confirmation_token,
    generate_order_number,
    generate_token,
    hash_password,
    hash_token,
    normalize_email,
    verify_password,
)


def _settings(**overrides):
    defaults = dict(
        _env_file=None,
        argon2_time_cost=1,
        argon2_memory_cost_kib=8192,
        argon2_parallelism=1,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def test_password_hash_is_argon2id_phc_and_verifies():
    settings = _settings()
    hashed = hash_password("s3cret-pass!", settings)
    assert hashed.startswith("$argon2id$")
    assert hashed != "s3cret-pass!"
    assert "s3cret-pass!" not in hashed
    assert verify_password(hashed, "s3cret-pass!", settings) is True
    assert verify_password(hashed, "wrong-pass", settings) is False
    assert verify_password(None, "s3cret-pass!", settings) is False
    assert verify_password("not-a-hash", "s3cret-pass!", settings) is False


def test_password_hashes_are_salted():
    settings = _settings()
    h1 = hash_password("same-password", settings)
    h2 = hash_password("same-password", settings)
    assert h1 != h2
    assert verify_password(h1, "same-password", settings)
    assert verify_password(h2, "same-password", settings)


def test_tokens_are_opaque_and_strong():
    tokens = {generate_token() for _ in range(20)}
    assert len(tokens) == 20
    for token in tokens:
        assert len(token) >= 40  # 32 random bytes -> ~43 URL-safe chars
        assert "$" not in token
        assert token == token.strip()
        assert len(hash_token(token)) == 64
        int(hash_token(token), 16)


def test_hash_token_matches_sha256():
    raw = "example-opaque-token"
    assert hash_token(raw) == hashlib.sha256(raw.encode("utf-8")).hexdigest()


def test_confirmation_token_and_order_number_formats():
    cfm = generate_confirmation_token()
    assert cfm.startswith("cfm_")
    assert len(cfm) > 40
    assert generate_confirmation_token() != cfm
    for _ in range(20):
        number = generate_order_number()
        assert re.fullmatch(r"CG-[A-Z0-9]{6}", number)
    assert generate_order_number() != generate_order_number()


def test_normalize_email():
    assert normalize_email("  User@Example.COM ") == "user@example.com"
