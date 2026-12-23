"""Shared pytest fixtures for CraveGenie backend tests.

The session fixture creates a fresh SQLite database once by running the real
Alembic migration + seed CLI in subprocesses. Each test gets an isolated
Runtime (own async engine/clock) and FastAPI app on that seeded database.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
import pytest
import pytest_asyncio
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
DATASET_DIR = REPO_DIR / "data" / "extracted" / "twiggy_genie_v1"
BASE_URL = "https://testserver"
START = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)


class Clock:
    """Controllable UTC clock injected into Runtime."""

    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: Any) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


def make_settings(db_url: str, **overrides: Any):
    from app.config import Settings

    defaults: dict[str, Any] = dict(
        _env_file=None,
        env="test",
        database_url=db_url,
        auto_create_tables=False,
        cookie_secure=True,
        argon2_time_cost=1,
        argon2_memory_cost_kib=8192,
        argon2_parallelism=1,
        signup_rate_limit_per_min=10000,
        login_rate_limit_per_min=10000,
        eval_token_rate_limit_per_min=10000,
        db_sql_echo=False,
    )
    defaults.update(overrides)
    return Settings(**defaults)


@dataclass
class TestEnv:
    __test__ = False  # not a pytest test class despite the name

    settings: Any
    rt: Any
    app: Any
    client: httpx.AsyncClient
    clock: Clock
    db_url: str

    def bearer(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    async def eval_token(
        self,
        *,
        diet: str = "veg",
        allergens: list[str] | None = None,
        city: str = "Bengaluru",
        budget: int = 100000,
    ) -> str:
        r = await self.client.post(
            "/api/eval/token",
            json={
                "diet": diet,
                "allergens": list(allergens or []),
                "city": city,
                "budget": budget,
            },
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert set(data) == {"token"}
        return data["token"]

    async def me(self, token: str) -> dict:
        r = await self.client.get("/api/me", headers=self.bearer(token))
        assert r.status_code == 200, r.text
        return r.json()

    @asynccontextmanager
    async def mcp(self, token: str) -> AsyncIterator[ClientSession]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url=BASE_URL,
            headers={"Authorization": f"Bearer {token}"},
            timeout=30.0,
        ) as http:
            async with streamable_http_client(f"{BASE_URL}/mcp", http_client=http) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session

    @asynccontextmanager
    async def db(self) -> AsyncIterator[Any]:
        async with self.rt.sessionmaker() as session:
            yield session


@asynccontextmanager
async def make_env(
    db_url: str, *, clock: Clock | None = None, run_lifespan: bool = False, **overrides: Any
) -> AsyncIterator[TestEnv]:
    """Build an isolated app/runtime/client stack.

    `run_lifespan=True` starts the FastAPI lifespan (which runs the MCP session
    manager). It must be entered and exited within the same asyncio task, so
    MCP tests use it inline with `async with make_env(...)` rather than via an
    async pytest fixture (pytest-asyncio runs fixture setup/teardown in
    different tasks, which anyio task groups forbid).
    """
    from app.main import build_runtime, create_app

    settings = make_settings(db_url, **overrides)
    rt = build_runtime(settings)
    clock = clock or Clock()
    rt.set_clock(clock)
    app = create_app(settings=settings, runtime=rt)
    try:
        if run_lifespan:
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE_URL, timeout=30.0
                ) as client:
                    yield TestEnv(settings=settings, rt=rt, app=app, client=client, clock=clock, db_url=db_url)
        else:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=BASE_URL, timeout=30.0
            ) as client:
                yield TestEnv(settings=settings, rt=rt, app=app, client=client, clock=clock, db_url=db_url)
    finally:
        await rt.engine.dispose()


def parse_envelope(result: Any) -> dict:
    """MCP results carry the same JSON envelope in structuredContent and text content."""
    payload = result.structuredContent
    assert payload is not None, f"missing structuredContent: {result!r}"
    assert result.content, "missing content"
    text_payload = json.loads(result.content[0].text)
    assert text_payload == payload
    return payload


async def mcp_call(session: ClientSession, name: str, arguments: dict | None = None) -> tuple[Any, dict]:
    result = await session.call_tool(name, arguments or {})
    return result, parse_envelope(result)


async def mcp_ok(session: ClientSession, name: str, arguments: dict | None = None) -> dict:
    result, payload = await mcp_call(session, name, arguments)
    assert result.isError is False, payload
    assert payload["ok"] is True, payload
    return payload["data"]


async def mcp_error(session: ClientSession, name: str, arguments: dict | None = None) -> tuple[str, dict]:
    result, payload = await mcp_call(session, name, arguments)
    assert result.isError is True, payload
    assert payload["ok"] is False, payload
    assert set(payload["error"]) >= {"code", "message"}
    return payload["error"]["code"], payload["error"]


@pytest.fixture(scope="session")
def seeded_db(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Run real Alembic migration + seed CLI once on a fresh SQLite file."""
    db_path = tmp_path_factory.mktemp("cravegenie_db") / "test.db"
    db_url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["AUTO_CREATE_TABLES"] = "false"
    env["PYTHONUTF8"] = "1"

    migrate = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert migrate.returncode == 0, migrate.stderr or migrate.stdout

    seed = subprocess.run(
        [sys.executable, "-X", "utf8", "scripts/seed.py"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert seed.returncode == 0, seed.stderr or seed.stdout
    assert "Seed complete" in seed.stdout
    return db_url


@pytest.fixture(scope="session")
def dataset_snapshot(seeded_db: str) -> dict[str, tuple[list[str], list[tuple]]]:
    """Snapshot seeded dataset rows so tests that mutate rows are rolled back."""
    db_path = seeded_db.split("///", 1)[1]
    snap: dict[str, tuple[list[str], list[tuple]]] = {}
    with sqlite3.connect(db_path) as conn:
        for table in ("restaurants", "dishes"):
            cur = conn.execute(f"SELECT * FROM {table}")
            cols = [d[0] for d in cur.description]
            snap[table] = (cols, [tuple(r) for r in cur.fetchall()])
    return snap


@pytest.fixture(autouse=True)
def clean_mutable_state(seeded_db: str, dataset_snapshot):
    """Empty user/order tables and restore dataset rows mutated by a test."""
    from app.services import agent

    agent.reset_sessions()
    db_path = seeded_db.split("///", 1)[1]
    with sqlite3.connect(db_path) as conn:
        for table in (
            "order_status_events",
            "order_items",
            "orders",
            "order_confirmations",
            "cart_items",
            "carts",
            "auth_tokens",
            "user_allergens",
            "users",
        ):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()
    yield
    with sqlite3.connect(db_path) as conn:
        for table, (cols, rows) in dataset_snapshot.items():
            key = "id"
            key_idx = cols.index(key)
            cur = conn.execute(f"SELECT * FROM {table}")
            current = {tuple(r)[key_idx]: tuple(r) for r in cur.fetchall()}
            for orig in rows:
                row_id = orig[key_idx]
                if current.get(row_id) == orig:
                    continue
                set_cols = [c for c in cols if c != key]
                assignments = ", ".join(f"{c} = ?" for c in set_cols)
                values = [orig[cols.index(c)] for c in set_cols] + [row_id]
                conn.execute(f"UPDATE {table} SET {assignments} WHERE {key} = ?", values)
        conn.commit()


@pytest.fixture(scope="session")
def dataset() -> dict[str, list[dict]]:
    return {
        "restaurants": json.loads((DATASET_DIR / "restaurants.json").read_text(encoding="utf-8")),
        "dishes": json.loads((DATASET_DIR / "dishes.json").read_text(encoding="utf-8")),
    }


@pytest_asyncio.fixture
async def env(seeded_db: str):
    from app.services import agent

    agent.reset_sessions()
    async with make_env(seeded_db) as e:
        yield e
