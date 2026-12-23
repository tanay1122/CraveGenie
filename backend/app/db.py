"""Database engine/session management.

Supports:
- `DATABASE_URL` (local sqlite/Postgres, tests, or Supabase fallback)
- AWS Amplify Managed PostgreSQL 17 when `AMPLIFY_DB_*` is configured and
  `DATABASE_URL` is unset: the PostgreSQL password is a short-lived (<=1 h)
  AWS Sign-In token minted at runtime and refreshed before expiry. No static
  DB password is stored in env.
"""
from __future__ import annotations

import asyncio
import json
import logging
import ssl
import time
import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .config import Settings

logger = logging.getLogger("cravegenie.db")


class Base(DeclarativeBase):
    pass


class AmplifyTokenProvider:
    """Mints and caches short-lived Amplify PostgreSQL tokens.

    Primary path: `aws amplifygen3 db token --env <env> --output json`.
    The CLI returns connection details plus a short-lived token; we only use the
    token as the PostgreSQL password (host/port/db/user come from env or CLI).
    Tokens are never logged.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = asyncio.Lock()
        self._token: str | None = settings.amplify_db_password
        self._expires_at: float = 0.0 if settings.amplify_db_password else 0.0
        self._details: dict[str, str] = {}

    def _cmd(self) -> list[str]:
        raw = self.settings.amplify_db_token_command or (
            f"aws amplifygen3 db token --env {self.settings.amplify_db_env} --output json"
        )
        import shlex

        return shlex.split(raw, posix=False)

    @staticmethod
    def _pick(data: dict, *keys: str) -> str | None:
        for k in keys:
            for actual in (k, k.lower(), k.upper()):
                if actual in data and data[actual]:
                    return str(data[actual])
        return None

    async def refresh(self) -> str:
        async with self._lock:
            if self._token and time.time() < self._expires_at - 60:
                return self._token
            if self.settings.amplify_db_password:
                # Static test token: no expiry known; caller must rotate externally.
                self._token = self.settings.amplify_db_password
                self._expires_at = time.time() + self.settings.db_token_refresh_seconds
                return self._token
            try:
                proc = await asyncio.create_subprocess_exec(
                    *self._cmd(),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            except Exception as exc:  # pragma: no cover - depends on AWS CLI
                raise RuntimeError(
                    "Could not mint AWS Amplify database token via CLI. "
                    "Install/configure the AWS CLI and Amplify Gen 3 plugin, or set DATABASE_URL."
                ) from exc
            if proc.returncode != 0:
                raise RuntimeError("aws amplifygen3 db token failed; check AWS credentials/permissions")
            try:
                data = json.loads(stdout.decode("utf-8"))
            except Exception as exc:
                raise RuntimeError("Unexpected JSON from aws amplifygen3 db token") from exc
            token = self._pick(data, "token", "password", "authToken")
            if not token:
                raise RuntimeError("Amplify token response did not include a token")
            self._details = {
                "host": self._pick(data, "host", "hostname") or "",
                "port": self._pick(data, "port") or "",
                "name": self._pick(data, "database", "dbname", "databaseName") or "",
                "user": self._pick(data, "user", "username") or "",
            }
            self._token = token
            self._expires_at = time.time() + self.settings.db_token_refresh_seconds
            return token

    async def get_password(self) -> str:
        """asyncpg password callable: invoked for each new connection."""
        if self._token and time.time() < self._expires_at - 60:
            return self._token
        return await self.refresh()

    def connection_details(self) -> dict[str, str]:
        s = self.settings
        return {
            "host": s.amplify_db_host or self._details.get("host", ""),
            "port": str(s.amplify_db_port or self._details.get("port", "")),
            "name": s.amplify_db_name or self._details.get("name", ""),
            "user": s.amplify_db_user or self._details.get("user", ""),
        }


def build_engine(settings: Settings) -> AsyncEngine:
    if settings.use_amplify_db:
        provider = AmplifyTokenProvider(settings)
        details = provider.connection_details()
        ctx = ssl.create_default_context()  # verify-full (cert + hostname)
        url = (
            f"postgresql+asyncpg://{details['user']}@{details['host']}:{details['port'] or 5432}/"
            f"{details['name']}"
        )
        return create_async_engine(
            url,
            echo=settings.db_sql_echo,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_recycle=settings.db_pool_recycle_seconds,
            pool_pre_ping=True,
            connect_args={"password": provider.get_password, "ssl": ctx, "timeout": 15},
        )
    url = settings.resolved_database_url
    kwargs: dict = {"echo": settings.db_sql_echo, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs.update(
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_recycle=settings.db_pool_recycle_seconds,
        )
    engine = create_async_engine(url, **kwargs)
    if url.startswith("sqlite"):
        # Integrity + concurrency pragmas for local/test SQLite.
        from sqlalchemy import event

        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:  # pragma: no cover - driver hook
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=5000")
                if ":memory:" not in url:
                    cursor.execute("PRAGMA journal_mode=WAL")
            finally:
                cursor.close()

    return engine


def build_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_models(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def new_uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite drops tzinfo; normalize all datetimes to timezone-aware UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
