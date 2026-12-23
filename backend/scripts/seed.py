"""Idempotent dataset seed CLI.

Usage (from backend/):
    alembic upgrade head      # schema must already exist
    python scripts/seed.py

Uses DATABASE_URL (local/Supabase fallback) or AWS Amplify DB env + IAM token.
Never creates schema itself and never prints row contents/secrets.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import inspect  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.runtime import init_runtime  # noqa: E402
from app.seed import default_data_dir, seed_database  # noqa: E402

REQUIRED_TABLES = {"restaurants", "dishes", "dish_allergens"}


async def _existing_tables(rt) -> set[str]:
    async with rt.engine.connect() as conn:
        return set(await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))


async def main() -> None:
    settings = get_settings()
    rt = init_runtime(settings)
    try:
        tables = await _existing_tables(rt)
        if not REQUIRED_TABLES <= tables:
            missing = ", ".join(sorted(REQUIRED_TABLES - tables))
            raise SystemExit(
                f"Database schema is missing required tables ({missing}). "
                "Run `alembic upgrade head` first, then re-run `python scripts/seed.py`."
            )
        async with rt.sessionmaker() as session:
            summary = await seed_database(session, default_data_dir())
        print("Seed complete:", summary)
    finally:
        await rt.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
