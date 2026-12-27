"""Startup catalog seeding: empty installs seed, partial catalogs repair, users survive."""
from __future__ import annotations

import sqlite3

import pytest

from app.rules import DATASET_ALLERGENS, DATASET_CITIES, DATASET_CUISINES
from app.seed import (
    EXPECTED_ALLERGEN_ROWS,
    EXPECTED_CATALOG_COUNTS,
    catalog_counts,
    ensure_catalog_seeded,
)
from tests.conftest import make_env, mcp_ok


def _sqlite_url(path) -> str:
    return f"sqlite+aiosqlite:///{path.as_posix()}"


async def test_startup_seed_empty_catalog_repairs_partial_and_preserves_user_data(tmp_path):
    db_path = tmp_path / "startup.db"
    db_url = _sqlite_url(db_path)

    async with make_env(
        db_url, run_lifespan=True, auto_create_tables=True, seed_on_startup=True
    ) as first:
        meta = (await first.client.get("/api/catalog/meta")).json()
        assert meta["cities"] == list(DATASET_CITIES)
        assert meta["cuisines"] == list(DATASET_CUISINES)
        assert meta["allergens"] == list(DATASET_ALLERGENS)

        token = await first.eval_token(
            diet="nonveg", allergens=[], city="Bengaluru", budget=100000
        )
        headers = first.bearer(token)

        search = await first.client.get(
            "/api/restaurants", params={"city": "Pune", "limit": 25}, headers=headers
        )
        assert search.status_code == 200, search.text
        assert search.json()["total"] == 20

        async with first.mcp(token) as session:
            mcp_search = await mcp_ok(
                session, "search_restaurants", {"city": "Pune", "limit": 25}
            )
            assert mcp_search["total"] == 20
            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R023"})
            assert menu["count"] == 25

        added = await first.client.post(
            "/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers
        )
        assert added.status_code == 200, added.text
        me_before = (await first.client.get("/api/me", headers=headers)).json()
        cart_before = (await first.client.get("/api/cart", headers=headers)).json()
        assert me_before["city"] == "Bengaluru"
        assert cart_before["items"] and cart_before["items"][0]["dish_id"] == "D0001"

    # Simulate an incomplete catalog (one dish missing) while keeping user/cart rows.
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM dishes WHERE id = 'D0001'")
        conn.commit()

    async with make_env(
        db_url, run_lifespan=True, auto_create_tables=False, seed_on_startup=True
    ) as second:
        async with second.db() as session:
            counts = await catalog_counts(session)
        assert counts == EXPECTED_CATALOG_COUNTS
        assert counts["restaurants"] == 120
        assert counts["dishes"] == 3000
        assert counts["dish_allergens"] == EXPECTED_ALLERGEN_ROWS == 3133

        # Existing user, bearer token, and cart state were never touched by seeding.
        me_response = await second.client.get("/api/me", headers=second.bearer(token))
        assert me_response.status_code == 200, me_response.text
        assert me_response.json() == me_before
        cart_response = await second.client.get("/api/cart", headers=second.bearer(token))
        assert cart_response.status_code == 200, cart_response.text
        assert cart_response.json() == cart_before

        menu_response = await second.client.get(
            "/api/restaurants/R001/menu", headers=second.bearer(token)
        )
        assert menu_response.status_code == 200
        menu = menu_response.json()
        assert menu["count"] == 25
        assert any(d["id"] == "D0001" for d in menu["dishes"])

        # A complete catalog is skipped on subsequent boots.
        repeated = await ensure_catalog_seeded(second.rt.sessionmaker)
        assert repeated["seeded"] is False
        assert repeated["counts"] == EXPECTED_CATALOG_COUNTS


async def test_empty_catalog_with_startup_seed_disabled_never_lies(tmp_path):
    db_url = _sqlite_url(tmp_path / "empty.db")
    async with make_env(
        db_url, run_lifespan=True, auto_create_tables=True, seed_on_startup=False
    ) as env:
        meta = (await env.client.get("/api/catalog/meta")).json()
        assert meta == {
            "cities": [],
            "cuisines": [],
            "allergens": list(DATASET_ALLERGENS),
        }

        token = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=500)
        headers = env.bearer(token)

        response = await env.client.get("/api/restaurants", headers=headers)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["total"] == 0 and data["results"] == []
        assert data["city_supported"] is False
        assert data["supported_cities"] == []

        recommended = await env.client.get("/api/dishes/recommended", headers=headers)
        assert recommended.status_code == 200
        rec = recommended.json()
        assert rec["results"] == []
        assert rec["city_supported"] is False
        assert rec["supported_cities"] == []

        chat = await env.client.post(
            "/api/chat", json={"message": "find dinner"}, headers=headers
        )
        assert chat.status_code == 200, chat.text
        assert "none available yet" in chat.json()["reply"]


async def test_startup_seed_failure_refuses_to_start(tmp_path, monkeypatch):
    db_url = _sqlite_url(tmp_path / "failure.db")
    monkeypatch.setenv("DATASET_DIR", str(tmp_path / "missing-dataset"))
    with pytest.raises(FileNotFoundError):
        async with make_env(
            db_url, run_lifespan=True, auto_create_tables=True, seed_on_startup=True
        ):
            pass
