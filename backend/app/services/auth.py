"""User authentication, opaque bearer tokens, profile management."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..db import as_utc, utcnow
from ..errors import AppError
from ..models import AuthToken, User, UserAllergen
from ..rules import normalize_allergens
from ..schemas import EvalTokenRequest, ProfileUpdate, ProfileView, SignupRequest
from ..security import (
    generate_token,
    hash_password,
    hash_token,
    normalize_email,
    verify_password,
)


def profile_view(user: User, allergens: list[str]) -> ProfileView:
    return ProfileView(
        id=user.id,
        name=user.name,
        email=user.email,
        address=user.address,
        lat=float(user.lat) if user.lat is not None else None,
        lng=float(user.lng) if user.lng is not None else None,
        city=user.city,
        diet=user.diet,
        allergens=sorted(allergens),
        budget=user.budget,
        created_at=as_utc(user.created_at),
    )


async def get_user_allergens(session: AsyncSession, user_id: str) -> list[str]:
    rows = (await session.execute(select(UserAllergen.allergen).where(UserAllergen.user_id == user_id))).scalars().all()
    return sorted(rows)


async def _set_allergens(session: AsyncSession, user_id: str, values: list[str]) -> list[str]:
    normalized = normalize_allergens(values)
    await session.execute(delete(UserAllergen).where(UserAllergen.user_id == user_id))
    for a in normalized:
        session.add(UserAllergen(user_id=user_id, allergen=a))
    return normalized


async def create_token_row(
    session: AsyncSession, user_id: str, settings: Settings, now: datetime | None = None
) -> tuple[str, datetime]:
    now = now or utcnow()
    raw = generate_token()
    expires_at = now + timedelta(days=settings.token_ttl_days)
    session.add(
        AuthToken(
            id=str(uuid.uuid4()),
            user_id=user_id,
            token_hash=hash_token(raw),
            created_at=now,
            expires_at=expires_at,
        )
    )
    await session.flush()
    return raw, expires_at


async def find_user_by_email(session: AsyncSession, email: str) -> User | None:
    normalized = normalize_email(email)
    return (await session.execute(select(User).where(func.lower(User.email) == normalized))).scalar_one_or_none()


async def signup(session: AsyncSession, settings: Settings, data: SignupRequest, now: datetime | None = None) -> tuple[User, str]:
    now = now or utcnow()
    if await find_user_by_email(session, data.email):
        raise AppError("EMAIL_TAKEN", "An account with this email already exists.", status_code=409)
    user = User(
        id=str(uuid.uuid4()),
        name=data.name.strip(),
        email=normalize_email(data.email),
        password_hash=hash_password(data.password, settings),
        is_eval=False,
        address=data.address,
        lat=data.lat,
        lng=data.lng,
        city=data.city.strip(),
        diet=data.diet,
        budget=data.budget,
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise AppError("EMAIL_TAKEN", "An account with this email already exists.", status_code=409)
    await _set_allergens(session, user.id, data.allergens)
    raw, _ = await create_token_row(session, user.id, settings, now)
    await session.commit()
    return user, raw


async def login(session: AsyncSession, settings: Settings, email: str, password: str, now: datetime | None = None) -> tuple[User, str]:
    now = now or utcnow()
    user = await find_user_by_email(session, email)
    if user is None or not verify_password(user.password_hash, password, settings):
        # Identical generic error for wrong password and unknown email (no enumeration).
        raise AppError("INVALID_CREDENTIALS", "Invalid email or password", status_code=401)
    raw, _ = await create_token_row(session, user.id, settings, now)
    await session.commit()
    return user, raw


async def create_eval_user(session: AsyncSession, settings: Settings, req: EvalTokenRequest, now: datetime | None = None) -> str:
    now = now or utcnow()
    user = User(
        id=str(uuid.uuid4()),
        name="Eval User",
        email=f"eval+{uuid.uuid4().hex}@eval.cravegenie.local",
        password_hash=None,
        is_eval=True,
        address=None,
        lat=None,
        lng=None,
        city=req.city.strip(),
        diet=req.diet,
        budget=req.budget,
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    await session.flush()
    await _set_allergens(session, user.id, req.allergens)
    raw, _ = await create_token_row(session, user.id, settings, now)
    await session.commit()
    return raw


async def validate_token(session: AsyncSession, raw_token: str | None, now: datetime | None = None) -> User | None:
    if not raw_token:
        return None
    now = now or utcnow()
    token_hash = hash_token(raw_token)
    row = (await session.execute(select(AuthToken).where(AuthToken.token_hash == token_hash))).scalar_one_or_none()
    if row is None:
        return None
    if row.revoked_at is not None:
        return None
    if as_utc(row.expires_at) <= now:
        return None
    user = await session.get(User, row.user_id)
    if user is None:
        return None
    return user


async def get_token_row(session: AsyncSession, raw_token: str | None) -> AuthToken | None:
    if not raw_token:
        return None
    return (await session.execute(select(AuthToken).where(AuthToken.token_hash == hash_token(raw_token)))).scalar_one_or_none()


async def revoke_token(session: AsyncSession, raw_token: str | None, now: datetime | None = None) -> bool:
    if not raw_token:
        return False
    now = now or utcnow()
    row = await get_token_row(session, raw_token)
    if row is None or row.revoked_at is not None:
        return False
    if as_utc(row.expires_at) <= now:
        return False
    row.revoked_at = now
    await session.commit()
    return True


async def update_profile(
    session: AsyncSession, user: User, data: ProfileUpdate, now: datetime | None = None
) -> ProfileView:
    now = now or utcnow()
    fields = data.model_fields_set
    if user.is_eval and "budget" in fields and data.budget is None:
        raise AppError(
            "VALIDATION_ERROR",
            "Evaluation users must keep a positive budget; it cannot be cleared.",
            {"field": "budget"},
            status_code=422,
        )
    if "name" in fields and data.name is not None:
        user.name = data.name.strip()
    if "address" in fields:
        user.address = data.address
    if "lat" in fields and "lng" in fields:
        # Validated by schema: both null (clear) or both set.
        user.lat = data.lat
        user.lng = data.lng
    if "city" in fields and data.city is not None:
        user.city = data.city.strip()
    if "diet" in fields and data.diet is not None:
        user.diet = data.diet
    if "budget" in fields:
        user.budget = data.budget
    user.updated_at = now
    if "allergens" in fields:
        allergens = await _set_allergens(session, user.id, data.allergens or [])
    else:
        allergens = await get_user_allergens(session, user.id)
    await session.commit()
    return profile_view(user, allergens)
