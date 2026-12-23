"""Process-wide runtime (settings, DB engine, sessionmaker, clock).

Single-process by design (modular monolith). Tests build isolated runtimes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from .config import Settings
from .db import build_engine, build_sessionmaker


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Runtime:
    settings: Settings
    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]
    clock: Callable[[], datetime] = field(default=_utcnow)

    def now(self) -> datetime:
        dt = self.clock()
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def set_clock(self, fn: Callable[[], datetime] | None) -> None:
        self.clock = fn or _utcnow


_runtime: Runtime | None = None


def init_runtime(settings: Settings) -> Runtime:
    global _runtime
    engine = build_engine(settings)
    _runtime = Runtime(settings=settings, engine=engine, sessionmaker=build_sessionmaker(engine))
    return _runtime


def get_runtime() -> Runtime:
    if _runtime is None:
        raise RuntimeError("Runtime not initialized")
    return _runtime


def set_runtime(rt: Runtime) -> None:
    global _runtime
    _runtime = rt
