"""Regression coverage for production catalog discovery across all six cities.

Guards the incident where production catalog tables were empty and every city
returned zero restaurants. Assertions derive expected values from the real JSON
dataset (never fabricated).
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict

import pytest

from app.rules import (
    DATASET_ALLERGENS,
    DATASET_CITIES,
    DATASET_CUISINES,
    build_public_description,
    dish_safety,
)
from tests.conftest import DATASET_DIR, TestEnv, mcp_ok

SUPPORTED_CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]


def _dataset() -> tuple[list[dict], list[dict]]:
    restaurants = json.loads((DATASET_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DATASET_DIR / "dishes.json").read_text(encoding="utf-8"))
    return restaurants, dishes


async def test_all_six_cities_discover_restaurants_and_real_menus(seeded_db):
    restaurants, dishes = _dataset()
    by_restaurant: dict[str, list[dict]] = defaultdict(list)
    for dish in dishes:
        by_restaurant[dish["restaurant_id"]].append(dish)
    rest_by_id = {r["id"]: r for r in restaurants}
    dish_by_id = {d["id"]: d for d in dishes}
    expected_city_types = {
        city: Counter(
            d["veg_type"]
            for d in dishes
            if rest_by_id[d["restaurant_id"]]["city"] == city
        )
        for city in DATASET_CITIES
    }

    from tests.conftest import make_env

    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        headers = env.bearer(token)

        meta = (await env.client.get("/api/catalog/meta")).json()
        assert meta["cities"] == SUPPORTED_CITIES == list(DATASET_CITIES)
        assert meta["cuisines"] == list(DATASET_CUISINES)
        assert meta["allergens"] == list(DATASET_ALLERGENS)

        async with env.mcp(token) as session:
            for city in DATASET_CITIES:
                city_rows = [r for r in restaurants if r["city"] == city]
                expected_ids = {r["id"] for r in city_rows}
                expected_order = [
                    r["id"] for r in sorted(city_rows, key=lambda r: (-r["rating"], r["id"]))
                ]

                response = await env.client.get(
                    "/api/restaurants", params={"city": city, "limit": 25}, headers=headers
                )
                assert response.status_code == 200, response.text
                data = response.json()
                assert data["total"] == 20
                assert data["city_supported"] is True
                assert data["supported_cities"] == SUPPORTED_CITIES
                assert [row["id"] for row in data["results"]] == expected_order
                assert {row["id"] for row in data["results"]} == expected_ids

                seen_types: Counter[str] = Counter()
                for row in data["results"]:
                    src = rest_by_id[row["id"]]
                    assert row["city"] == city
                    assert row["cuisine"] == src["cuisine"]
                    assert row["rating"] == pytest.approx(src["rating"])
                    assert row["price_band"] == src["price_band"]
                    assert row["is_open"] == src["is_open"]
                    assert row["description"] == build_public_description(src["cuisine"], city)
                    assert row["total_dishes"] == 25
                    assert row["min_safe_eta_minutes"] is not None

                    menu_response = await env.client.get(
                        f"/api/restaurants/{row['id']}/menu", headers=headers
                    )
                    assert menu_response.status_code == 200, menu_response.text
                    menu = menu_response.json()
                    assert menu["count"] == 25 and len(menu["dishes"]) == 25
                    expected_dish_ids = {d["id"] for d in by_restaurant[row["id"]]}
                    assert {d["id"] for d in menu["dishes"]} == expected_dish_ids

                    for dish in menu["dishes"]:
                        raw = dish_by_id[dish["id"]]
                        seen_types[raw["veg_type"]] += 1
                        assert dish["restaurant_id"] == row["id"]
                        assert dish["name"] == raw["name"]
                        assert dish["veg_type"] == raw["veg_type"]
                        assert dish["price"] == raw["price"] and isinstance(dish["price"], int)
                        assert dish["price"] > 0
                        assert dish["rating"] == pytest.approx(raw["rating"])
                        assert dish["allergens"] == sorted(raw["allergens"])
                        assert dish["allergen_info_status"] == (
                            "declared" if raw["allergens"] else "unknown"
                        )
                        assert dish["safe_for_user"] is True

                assert seen_types == expected_city_types[city]
                assert set(seen_types) == {"veg", "egg", "nonveg"}

                mcp = await mcp_ok(
                    session, "search_restaurants", {"city": city, "limit": 25}
                )
                assert mcp["total"] == 20
                assert mcp["city_supported"] is True
                assert mcp["supported_cities"] == SUPPORTED_CITIES
                assert {row["id"] for row in mcp["results"]} == expected_ids

            unsupported = await mcp_ok(
                session, "search_restaurants", {"city": "Atlantis"}
            )
            assert unsupported["results"] == [] and unsupported["total"] == 0
            assert unsupported["city_supported"] is False
            assert unsupported["supported_cities"] == SUPPORTED_CITIES

            # Hyderabad has no Desserts restaurants in the real dataset.
            absent = await mcp_ok(
                session,
                "search_restaurants",
                {"city": "Hyderabad", "cuisine": "Desserts"},
            )
            assert absent["results"] == [] and absent["total"] == 0
            assert absent["city_supported"] is True
            assert absent["supported_cities"] == SUPPORTED_CITIES


async def test_pune_dessert_search_and_vegetarian_filtering(seeded_db):
    restaurants, dishes = _dataset()
    rest_by_id = {r["id"]: r for r in restaurants}
    dish_by_id = {d["id"]: d for d in dishes}
    pune_dessert_ids = {
        r["id"]
        for r in restaurants
        if r["city"] == "Pune" and r["cuisine"] == "Desserts"
    }
    assert pune_dessert_ids == {"R023", "R047", "R095", "R119"}

    from tests.conftest import make_env

    async with make_env(seeded_db, run_lifespan=True) as env:
        veg_token = await env.eval_token(
            diet="veg", allergens=[], city="Pune", budget=100000
        )
        headers = env.bearer(veg_token)

        response = await env.client.get(
            "/api/restaurants",
            params={"city": "Pune", "cuisine": "Desserts", "limit": 25},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["total"] == 4
        assert data["city_supported"] is True
        assert data["supported_cities"] == SUPPORTED_CITIES
        assert {row["id"] for row in data["results"]} == pune_dessert_ids
        assert all(
            row["cuisine"] == "Desserts" and row["city"] == "Pune"
            for row in data["results"]
        )
        assert all(row["is_open"] is True for row in data["results"])

        async with env.mcp(veg_token) as session:
            mcp = await mcp_ok(
                session,
                "search_restaurants",
                {"city": "Pune", "cuisine": "Desserts", "limit": 25},
            )
            assert mcp["total"] == 4
            assert {row["id"] for row in mcp["results"]} == pune_dessert_ids

            for row in mcp["results"]:
                restaurant_dishes = [
                    d for d in dishes if d["restaurant_id"] == row["id"]
                ]
                expected_safe = sum(
                    1
                    for d in restaurant_dishes
                    if dish_safety(
                        diet="veg",
                        profile_allergens=[],
                        veg_type=d["veg_type"],
                        jain_friendly=d["jain_friendly"],
                        declared_allergens=list(d["allergens"]),
                        info_status="declared" if d["allergens"] else "unknown",
                    )["safe_for_user"]
                )
                assert row["total_dishes"] == 25
                assert row["safe_dish_count"] == expected_safe
                assert row["safe_dish_count"] < row["total_dishes"]

            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R023"})
            assert menu["count"] == 25
            egg_dishes = 0
            for dish in menu["dishes"]:
                raw = dish_by_id[dish["id"]]
                expected_ok = raw["veg_type"] == "veg"
                assert dish["diet_ok"] is expected_ok
                assert dish["safe_for_user"] is expected_ok
                if raw["veg_type"] == "egg":
                    egg_dishes += 1
                    assert dish["diet_ok"] is False
                    assert dish["safe_for_user"] is False
            assert egg_dishes > 0
            assert menu["safe_count"] == sum(
                1 for d in dishes if d["restaurant_id"] == "R023" and d["veg_type"] == "veg"
            )

        recommended = await env.client.get(
            "/api/dishes/recommended",
            params={"city": "Pune", "limit": 10, "max_price": 150},
            headers=headers,
        )
        assert recommended.status_code == 200, recommended.text
        rec_data = recommended.json()
        assert rec_data["city_supported"] is True
        assert rec_data["results"]
        for item in rec_data["results"]:
            raw = dish_by_id[item["id"]]
            assert raw["veg_type"] == "veg"
            assert item["veg_type"] == "veg"
            assert item["diet_ok"] is True
            assert item["safe_for_user"] is True
            assert item["price"] <= 150
            assert item["price"] == raw["price"]
            assert rest_by_id[item["restaurant_id"]]["is_open"] is True


async def test_absent_cuisine_and_unknown_city_return_honest_empty_results(env: TestEnv):
    token = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=50000)
    headers = env.bearer(token)

    for params in (
        {"city": "Bengaluru", "cuisine": "Biryani"},
        {"city": "Hyderabad", "cuisine": "Desserts"},
        {"city": "Pune", "cuisine": "Seafood"},
    ):
        response = await env.client.get("/api/restaurants", params=params, headers=headers)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["results"] == [] and data["total"] == 0
        assert data["city_supported"] is True
        assert data["supported_cities"] == SUPPORTED_CITIES

    unknown = await env.client.get(
        "/api/restaurants", params={"city": "Atlantis"}, headers=headers
    )
    assert unknown.status_code == 200
    data = unknown.json()
    assert data["results"] == [] and data["total"] == 0
    assert data["city_supported"] is False
    assert data["supported_cities"] == SUPPORTED_CITIES


async def test_pune_sweet_chat_request_returns_real_dessert_options(env: TestEnv):
    restaurants, dishes = _dataset()
    dish_by_id = {d["id"]: d for d in dishes}
    pune_dessert_ids = {
        r["id"]
        for r in restaurants
        if r["city"] == "Pune" and r["cuisine"] == "Desserts"
    }

    token = await env.eval_token(diet="veg", allergens=[], city="Pune", budget=1000)
    response = await env.client.post(
        "/api/chat", json={"message": "something sweet"}, headers=env.bearer(token)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    events = [event for event in body["events"] if event["type"] == "recommended_dishes"]
    assert events, body
    data = events[0]["data"]
    assert data["city_supported"] is True
    assert data["supported_cities"] == SUPPORTED_CITIES
    assert data["results"]
    for item in data["results"]:
        raw = dish_by_id[item["id"]]
        assert raw["restaurant_id"] in pune_dessert_ids
        assert raw["veg_type"] == "veg"
        assert item["veg_type"] == "veg"
        assert item["safe_for_user"] is True
        assert item["price"] == raw["price"]
        assert item["price"] <= 1000
