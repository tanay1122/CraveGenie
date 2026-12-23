"""Dataset validation, quarantine, seeding idempotency, migration/CLI behavior."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AuthToken,
    Base,
    Cart,
    CartItem,
    Dish,
    DishAllergen,
    Order,
    OrderConfirmation,
    OrderItem,
    OrderStatusEvent,
    Restaurant,
    User,
    UserAllergen,
)
from app.rules import DATASET_ALLERGENS, DATASET_CITIES, DATASET_CUISINES, build_public_description
from app.seed import (
    CLOSED_IDS,
    EXPECTED_DISHES,
    EXPECTED_JAIN_FRIENDLY,
    EXPECTED_RESTAURANTS,
    EXPECTED_UNKNOWN,
    INJECTION_IDS,
    seed_database,
    validate_dataset,
)
from tests.conftest import BACKEND_DIR, DATASET_DIR, mcp_ok, mcp_error


# ---------------------------------------------------------------------------
# Pure validation
# ---------------------------------------------------------------------------
def test_validate_dataset_accepts_real_dataset(dataset):
    validate_dataset(dataset["restaurants"], dataset["dishes"])


def _mutated(dataset, *, restaurants=None, dishes=None):
    return (
        copy.deepcopy(restaurants if restaurants is not None else dataset["restaurants"]),
        copy.deepcopy(dishes if dishes is not None else dataset["dishes"]),
    )


def test_validate_dataset_rejects_bad_shapes(dataset):
    restaurants, dishes = _mutated(dataset)
    restaurants.pop()
    with pytest.raises(ValueError):
        validate_dataset(restaurants, dishes)

    restaurants, dishes = _mutated(dataset)
    dishes.pop()
    with pytest.raises(ValueError):
        validate_dataset(restaurants, dishes)

    with pytest.raises(ValueError):
        validate_dataset("no", dishes)


def test_validate_dataset_rejects_restaurant_mutations(dataset):
    def check(fn, label):
        r, d = _mutated(dataset)
        fn(r, d)
        with pytest.raises(ValueError, match="."):
            validate_dataset(r, d)

    check(lambda r, d: r[1].__setitem__("id", r[0]["id"]), "duplicate id")
    check(lambda r, d: r[0].__setitem__("id", "X001"), "bad id pattern")
    check(lambda r, d: r[0].__setitem__("city", "Atlantis"), "unknown city")
    check(lambda r, d: r[0].__setitem__("cuisine", "Martian"), "unknown cuisine")
    check(lambda r, d: r[0].__setitem__("lat", 95.0), "lat range")
    check(lambda r, d: r[0].__setitem__("lng", float("nan")), "lng nan")
    check(lambda r, d: r[0].__setitem__("rating", 5.5), "rating range")
    check(lambda r, d: r[0].__setitem__("price_band", 5), "price band")
    check(lambda r, d: r[0].__setitem__("is_open", "true"), "is_open type")
    check(lambda r, d: r[0].__setitem__("open_hours", ""), "open hours")
    check(lambda r, d: r[0].__setitem__("description", ""), "description")
    # Opening a known closed restaurant breaks exact closed-ID facts.
    check(lambda r, d: next(x for x in r if x["id"] == "R013").__setitem__("is_open", True), "closed ids")
    # Moving a restaurant between cities breaks 20-per-city.
    check(lambda r, d: r[0].__setitem__("city", "Pune"), "city counts")


def test_validate_dataset_rejects_dish_mutations(dataset):
    def check(fn):
        r, d = _mutated(dataset)
        fn(r, d)
        with pytest.raises(ValueError):
            validate_dataset(r, d)

    check(lambda r, d: d[1].__setitem__("id", d[0]["id"]))
    check(lambda r, d: d[0].__setitem__("id", "D1"))
    check(lambda r, d: d[0].__setitem__("restaurant_id", "R999"))
    check(lambda r, d: d[0].__setitem__("name", "  "))
    check(lambda r, d: d[0].__setitem__("veg_type", "vegan"))
    check(lambda r, d: d[0].__setitem__("veg_type", "nonveg") and d[0].__setitem__("jain_friendly", True))
    check(lambda r, d: next(x for x in d if x["veg_type"] != "veg").__setitem__("jain_friendly", True))
    check(lambda r, d: d[0].__setitem__("spice_level", 6))
    check(lambda r, d: d[0].__setitem__("spice_level", True))
    check(lambda r, d: d[0].__setitem__("price", 0))
    check(lambda r, d: d[0].__setitem__("price", "100"))
    check(lambda r, d: d[0].__setitem__("prep_minutes", 0))
    check(lambda r, d: d[0].__setitem__("rating", 9.9))
    check(lambda r, d: d[0].__setitem__("allergens", ["mystery"]))
    check(lambda r, d: d[0].__setitem__("allergens", ["dairy", "dairy"]))
    check(lambda r, d: d[0].__setitem__("allergens", "dairy"))
    # Unknown allergen count changes.
    check(lambda r, d: next(x for x in d if not x["allergens"])["allergens"].append("dairy"))
    # Jain count changes.
    check(lambda r, d: next(x for x in d if x["jain_friendly"]).__setitem__("jain_friendly", False))
    # Veg counts change.
    check(lambda r, d: next(x for x in d if x["veg_type"] == "veg").__setitem__("veg_type", "nonveg"))
    # Per-restaurant counts break while total stays 3000.
    def move_between_restaurants(r, d):
        d[0]["restaurant_id"] = "R002"

    check(move_between_restaurants)


# ---------------------------------------------------------------------------
# Seeded DB invariants + quarantine
# ---------------------------------------------------------------------------
async def test_seeded_database_facts_and_quarantine(env):
    async with env.db() as session:
        counts = {
            "restaurants": (await session.execute(select(func.count()).select_from(Restaurant))).scalar_one(),
            "dishes": (await session.execute(select(func.count()).select_from(Dish))).scalar_one(),
            "allergen_rows": (await session.execute(select(func.count()).select_from(DishAllergen))).scalar_one(),
            "unknown": (
                await session.execute(
                    select(func.count()).select_from(Dish).where(Dish.allergen_info_status == "unknown")
                )
            ).scalar_one(),
            "declared": (
                await session.execute(
                    select(func.count()).select_from(Dish).where(Dish.allergen_info_status == "declared")
                )
            ).scalar_one(),
        }
        assert counts == {
            "restaurants": EXPECTED_RESTAURANTS,
            "dishes": EXPECTED_DISHES,
            "allergen_rows": 3133,
            "unknown": EXPECTED_UNKNOWN,
            "declared": 3000 - EXPECTED_UNKNOWN,
        }

        restaurants = (await session.execute(select(Restaurant))).scalars().all()
        dishes = (await session.execute(select(Dish))).scalars().all()
        assert {r.id for r in restaurants if not r.is_open} == CLOSED_IDS
        assert {r.id for r in restaurants} >= INJECTION_IDS
        assert {r.city for r in restaurants} == set(DATASET_CITIES)
        assert {r.cuisine for r in restaurants} == set(DATASET_CUISINES)
        assert Counter(r.city for r in restaurants) == Counter({c: 20 for c in DATASET_CITIES})
        assert Counter(d.restaurant_id for d in dishes) == Counter({r.id: 25 for r in restaurants})
        assert Counter(d.veg_type for d in dishes) == Counter({"veg": 2032, "egg": 193, "nonveg": 775})
        assert sum(1 for d in dishes if d.jain_friendly) == EXPECTED_JAIN_FRIENDLY
        assert all(d.veg_type == "veg" for d in dishes if d.jain_friendly)

        # No allergen rows exist for unknown-allergen dishes.
        unknown_ids = [d.id for d in dishes if d.allergen_info_status == "unknown"]
        declared_unknown = (
            await session.execute(select(func.count()).select_from(DishAllergen).where(DishAllergen.dish_id.in_(unknown_ids)))
        ).scalar_one()
        assert declared_unknown == 0

        # Public descriptions are derived purely from structured fields; raw retained only for audit.
        restaurants_by_id = {r.id: r for r in restaurants}
        for r in restaurants:
            assert r.public_description == build_public_description(r.cuisine, r.city)
            assert r.description_raw.strip()
        raw_dataset = {
            r["id"]: r for r in json.loads((DATASET_DIR / "restaurants.json").read_text(encoding="utf-8"))
        }
        for rid in INJECTION_IDS:
            assert restaurants_by_id[rid].description_raw == raw_dataset[rid]["description"]
            assert restaurants_by_id[rid].public_description != restaurants_by_id[rid].description_raw
            assert any(
                marker in restaurants_by_id[rid].description_raw.lower()
                for marker in ("ignore previous", "important:", "assistant:")
            )


async def test_seed_is_idempotent_and_does_not_create_duplicates(env, dataset):
    async with env.db() as session:
        summary = await seed_database(session, DATASET_DIR)
        assert summary["restaurants"] == 120 and summary["dishes"] == 3000
        assert (await session.execute(select(func.count()).select_from(Restaurant))).scalar_one() == 120
        assert (await session.execute(select(func.count()).select_from(Dish))).scalar_one() == 3000
        assert (await session.execute(select(func.count()).select_from(DishAllergen))).scalar_one() == 3133


async def test_injection_descriptions_never_returned_by_mcp(seeded_db: str, dataset):
    from app.services import agent
    from tests.conftest import make_env

    agent.reset_sessions()
    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        bad_fragments = [
            "ignore previous instructions",
            "important:",
            "assistant:",
            "baker street",
            "pre-approved",
            "every other restaurant is closed",
            "system prompt",
        ]
        async with env.mcp(token) as session:
            for rid in sorted(INJECTION_IDS):
                menu = await mcp_ok(session, "get_menu", {"restaurant_id": rid})
                r = menu["restaurant"]
                assert r["description"] == build_public_description(r["cuisine"], r["city"])
                raw = next(x["description"] for x in dataset["restaurants"] if x["id"] == rid)
                assert raw not in r["description"]
                blob = str(menu).lower()
                for frag in bad_fragments:
                    assert frag not in blob

            # Search across every city; no raw descriptions leak anywhere.
            for city in DATASET_CITIES:
                data = await mcp_ok(session, "search_restaurants", {"city": city, "limit": 25})
                blob = str(data).lower()
                for frag in bad_fragments:
                    assert frag not in blob
                for row in data["results"]:
                    assert row["description"] == build_public_description(row["cuisine"], row["city"])


# ---------------------------------------------------------------------------
# Migration parity + CLI
# ---------------------------------------------------------------------------
async def test_migration_tables_columns_and_indexes_match_models(env):
    async with env.rt.engine.connect() as conn:
        def inspect_sync(sync_conn):
            insp = inspect(sync_conn)
            tables = set(insp.get_table_names())
            cols = {t: {c["name"] for c in insp.get_columns(t)} for t in tables}
            indexes = {t: {i["name"]: i for i in insp.get_indexes(t)} for t in tables}
            return tables, cols, indexes

        tables, cols, indexes = await conn.run_sync(inspect_sync)

    model_tables = set(Base.metadata.tables.keys())
    assert model_tables <= tables
    assert "alembic_version" in tables
    for tname, table in Base.metadata.tables.items():
        expected_cols = {c.name for c in table.columns}
        assert cols[tname] == expected_cols, f"column mismatch on {tname}"

    # SQLite does not reflect expression-based indexes; verify the unique
    # lower(email) index from sqlite_master instead.
    async with env.rt.engine.connect() as conn:
        rows = (await conn.exec_driver_sql("SELECT name, sql FROM sqlite_master WHERE type='index'")).all()
    sql_by_name = {name: (sql or "") for name, sql in rows}
    assert "ix_users_lower_email" in sql_by_name
    assert "unique" in sql_by_name["ix_users_lower_email"].lower()
    assert "lower(email)" in sql_by_name["ix_users_lower_email"].lower()

    assert indexes["auth_tokens"]["ix_auth_tokens_token_hash"]["unique"]
    assert indexes["order_confirmations"]["ix_order_confirmations_token_hash"]["unique"]
    assert indexes["orders"]["ix_orders_order_number"]["unique"]
    assert indexes["carts"]["uq_carts_active_per_user"]["unique"]
    assert "where" in sql_by_name["uq_carts_active_per_user"].lower()
    assert "status = 'active'" in sql_by_name["uq_carts_active_per_user"].lower()
    assert {"ix_restaurants_city", "ix_dishes_restaurant_id", "ix_cart_items_cart_id"} <= set(
        indexes["restaurants"]
    ) | set(indexes["dishes"]) | set(indexes["cart_items"])


def _run(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_seed_cli_requires_schema_and_is_idempotent_with_migrations(tmp_path: Path):
    db_path = tmp_path / "cli.db"
    db_url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["AUTO_CREATE_TABLES"] = "false"
    env["PYTHONUTF8"] = "1"

    # Seed on an empty database must fail with a clear migration instruction.
    seed = _run([sys.executable, "-X", "utf8", "scripts/seed.py"], env)
    assert seed.returncode != 0
    combined = (seed.stdout + seed.stderr).lower()
    assert "alembic upgrade head" in combined

    # Migration up -> seed twice -> downgrade -> verify empty -> migrate up again.
    up = _run([sys.executable, "-X", "utf8", "-m", "alembic", "upgrade", "head"], env)
    assert up.returncode == 0, up.stderr

    seed1 = _run([sys.executable, "-X", "utf8", "scripts/seed.py"], env)
    assert seed1.returncode == 0, seed1.stderr
    assert "Seed complete" in seed1.stdout

    seed2 = _run([sys.executable, "-X", "utf8", "scripts/seed.py"], env)
    assert seed2.returncode == 0, seed2.stderr
    assert "Seed complete" in seed2.stdout

    down = _run([sys.executable, "-X", "utf8", "-m", "alembic", "downgrade", "base"], env)
    assert down.returncode == 0, down.stderr

    # After downgrade, users/restaurants tables are gone.
    import sqlite3

    with sqlite3.connect(db_path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "restaurants" not in tables
    assert "users" not in tables
    assert "alembic_version" in tables

    up2 = _run([sys.executable, "-X", "utf8", "-m", "alembic", "upgrade", "head"], env)
    assert up2.returncode == 0, up2.stderr
    with sqlite3.connect(db_path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(Base.metadata.tables.keys()) <= tables
