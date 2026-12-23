"""Password hashing (Argon2id) and opaque token helpers. Never log raw secrets."""
from __future__ import annotations

import hashlib
import secrets
import string

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .config import Settings


def _hasher(settings: Settings) -> PasswordHasher:
    return PasswordHasher(
        time_cost=settings.argon2_time_cost,
        memory_cost=settings.argon2_memory_cost_kib,
        parallelism=settings.argon2_parallelism,
    )


def hash_password(password: str, settings: Settings) -> str:
    return _hasher(settings).hash(password)


def verify_password(password_hash: str | None, password: str, settings: Settings) -> bool:
    if not password_hash:
        return False
    try:
        return _hasher(settings).verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def generate_token() -> str:
    """256-bit URL-safe opaque bearer token."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_confirmation_token() -> str:
    return "cfm_" + secrets.token_urlsafe(32)


def generate_order_number() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "CG-" + "".join(secrets.choice(alphabet) for _ in range(6))


def normalize_email(email: str) -> str:
    return email.strip().lower()
