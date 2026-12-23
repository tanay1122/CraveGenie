"""Catalog search + menu tests via the MCP server (shared services, real dataset)."""
from __future__ import annotations

import json

import pytest

from app.rules import (
    DATASET_CITIES,
    DATASET_CUISINES,
    build_public_description,
    compute_eta,
    dish_safety,
)
from tests.conftest import DATASET_DIR, make_env, mcp_error, mcp_ok


def _dataset():
    return {
        "restaurants": json.loads((DATASET_DIR / "restaurants.json").read_text(encoding="utf-8")),
        "dishes": json.loads((DATASET_DIR / "dishes.json").read_text(encoding="utf-8")),
    }


def _dish_safe(d: dict, diet: str, allergens: list[str]) -> dict:
    declared = list(d["allergens"])
    status = "unknown" if not declared else "declared"
    return dish_safety(
        diet=diet,
        profile_allergens=allergens,
        veg_type=d["veg_type"],
        jain_friendly=d["jain_friendly"],
        declared_allergens=declared,
        info_status=status,
    )


def _safe_counts_and_etas(data, *, diet: str, allergens: list[str], city: str):
    """Compute expected per-restaurant safe counts and min ETA from the raw dataset."""
    rs = [r for r in data["restaurants"] if r["city"].lower() == city.lower()]
    by_r = {r["id"]: [] for r in rs}
    for d in data["dishes"]:
        if d["restaurant_id"] in by_r:
            by_r[d["restaurant_id"]].append(d)
    clat = sum(r["lat"] for r in rs) / len(rs)
    clng = sum(r["lng"] for r in rs) / len(rs)
    counts: dict[str, int] = {}
    etas: dict[str, int | None] = {}
    for r in rs:
        safe = [d for d in by_r[r["id"]] if _dish_safe(d, diet, allergens)["safe_for_user"]]
        counts[r["id"]] = len(safe)
        if safe:
            etas[r["id"]] = min(
                compute_eta(d["prep_minutes"], r["lat"], r["lng"], clat, clng, 25.0, "city_centroid")["total_minutes"]
                for d in safe
            )
        else:
            etas[r["id"]] = None
    return counts, etas


async def test_search_defaults_pagination_sorting_and_descriptions(seeded_db):
    dataset = _dataset()
    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        async with env.mcp(token) as session:
            data = await mcp_ok(session, "search_restaurants", {})
            assert data["total"] == 20
            assert data["limit"] == 10 and data["offset"] == 0
            assert data["city_supported"] is True
            assert data["supported_cities"] == list(DATASET_CITIES)
            assert len(data["results"]) == 10

            expected = sorted(
                [r for r in dataset["restaurants"] if r["city"] == "Bengaluru"],
                key=lambda r: (-r["rating"], r["id"]),
            )
            assert [x["id"] for x in data["results"]] == [r["id"] for r in expected[:10]]
            page2 = await mcp_ok(session, "search_restaurants", {"offset": 10, "limit": 10})
            assert [x["id"] for x in page2["results"]] == [r["id"] for r in expected[10:20]]
            assert set(x["id"] for x in data["results"]).isdisjoint(x["id"] for x in page2["results"])
            beyond = await mcp_ok(session, "search_restaurants", {"offset": 20})
            assert beyond["results"] == [] and beyond["total"] == 20
            tail = await mcp_ok(session, "search_restaurants", {"offset": 15, "limit": 10})
            assert len(tail["results"]) == 5
            all_rows = await mcp_ok(session, "search_restaurants", {"limit": 25})
            assert len(all_rows["results"]) == 20

            by_id = {r["id"]: r for r in dataset["restaurants"]}
            for row in all_rows["results"]:
                src = by_id[row["id"]]
                assert row["city"] == "Bengaluru"
                assert row["description"] == build_public_description(src["cuisine"], src["city"])
                assert row["total_dishes"] == 25
                assert row["safe_dish_count"] == 25  # nonveg + no profile allergens
                assert row["rating"] == pytest.approx(src["rating"])
                assert row["price_band"] == src["price_band"]
                assert row["is_open"] == src["is_open"]
                assert row["open_hours"] == src["open_hours"]
                assert row["lat"] == pytest.approx(src["lat"])
                assert row["lng"] == pytest.approx(src["lng"])
                assert row["min_safe_eta_minutes"] is not None and row["min_safe_eta_minutes"] >= 10
            # Closed restaurants are still listed in search (open_only is optional).
            closed_ids = {r["id"] for r in dataset["restaurants"] if r["city"] == "Bengaluru" and not r["is_open"]}
            assert closed_ids <= {x["id"] for x in all_rows["results"]}

        # Default city comes from the user's profile city (Mumbai).
        token_mumbai = await env.eval_token(diet="nonveg", allergens=[], city="Mumbai", budget=100000)
        async with env.mcp(token_mumbai) as session:
            default_mumbai = await mcp_ok(session, "search_restaurants", {"limit": 25})
            assert default_mumbai["total"] == 20
            assert {x["city"] for x in default_mumbai["results"]} == {"Mumbai"}
            # Explicit city overrides the default (case-insensitive).
            lower = await mcp_ok(session, "search_restaurants", {"city": "bengaluru", "limit": 25})
            assert lower["total"] == 20
            assert {x["city"] for x in lower["results"]} == {"Bengaluru"}

            # Unsupported city -> successful empty result with supported_cities.
            for bad_city in ("Atlantis", "Bangalore", "  "):
                res = await mcp_ok(session, "search_restaurants", {"city": bad_city})
                assert res["city_supported"] is False
                assert res["total"] == 0 and res["results"] == []
                assert res["supported_cities"] == list(DATASET_CITIES)

            # Supported city with zero matches for a cuisine absent from that city.
            assert not any(
                r["city"] == "Bengaluru" and r["cuisine"] == "Biryani" for r in dataset["restaurants"]
            )
            zero = await mcp_ok(session, "search_restaurants", {"city": "Bengaluru", "cuisine": "Biryani"})
            assert zero["city_supported"] is True
            assert zero["total"] == 0 and zero["results"] == []


async def test_search_filters(seeded_db):
    dataset = _dataset()
    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        async with env.mcp(token) as session:
            # cuisine
            res = await mcp_ok(session, "search_restaurants", {"cuisine": "South Indian"})
            expected_ids = sorted(
                (r for r in dataset["restaurants"] if r["city"] == "Bengaluru" and r["cuisine"] == "South Indian"),
                key=lambda r: (-r["rating"], r["id"]),
            )
            assert res["total"] == len(expected_ids) == 2
            assert res["results"][0]["id"] == expected_ids[0]["id"]
            assert all(x["cuisine"] == "South Indian" for x in res["results"])
            # Case-insensitive cuisine.
            res_lower = await mcp_ok(session, "search_restaurants", {"cuisine": "south indian"})
            assert res_lower["total"] == res["total"]

            # query matches restaurant name/cuisine or any dish name
            dishes_by_r: dict[str, list[dict]] = {}
            for d in dataset["dishes"]:
                dishes_by_r.setdefault(d["restaurant_id"], []).append(d)
            q = "dosa"
            expected_query = sorted(
                r["id"]
                for r in dataset["restaurants"]
                if r["city"] == "Bengaluru"
                and (
                    q in r["name"].lower()
                    or q in r["cuisine"].lower()
                    or any(q in d["name"].lower() for d in dishes_by_r[r["id"]])
                )
            )
            assert expected_query, "dataset should have dosa matches in Bengaluru"
            res = await mcp_ok(session, "search_restaurants", {"query": "DOSA", "limit": 25})
            assert res["total"] == len(expected_query)
            assert sorted(x["id"] for x in res["results"]) == expected_query
            none = await mcp_ok(session, "search_restaurants", {"query": "zzzz-no-match"})
            assert none["total"] == 0 and none["city_supported"] is True

            # open_only excludes the two closed Bengaluru restaurants.
            closed = sorted(r["id"] for r in dataset["restaurants"] if r["city"] == "Bengaluru" and not r["is_open"])
            assert closed == ["R013", "R091"]
            opened = await mcp_ok(session, "search_restaurants", {"open_only": True, "limit": 25})
            assert opened["total"] == 18
            assert all(x["is_open"] for x in opened["results"])
            assert not (set(closed) & {x["id"] for x in opened["results"]})

            # min_rating
            expected_rating = sorted(
                r["id"] for r in dataset["restaurants"] if r["city"] == "Bengaluru" and r["rating"] >= 4.5
            )
            res = await mcp_ok(session, "search_restaurants", {"min_rating": 4.5, "limit": 25})
            assert sorted(x["id"] for x in res["results"]) == expected_rating
            assert all(x["rating"] >= 4.5 for x in res["results"])

            # price_band (coarse restaurant attribute; only 1-3 exist in the dataset)
            res = await mcp_ok(session, "search_restaurants", {"price_band": 2, "limit": 25})
            expected_band = sorted(
                r["id"] for r in dataset["restaurants"] if r["city"] == "Bengaluru" and r["price_band"] == 2
            )
            assert sorted(x["id"] for x in res["results"]) == expected_band
            assert all(x["price_band"] == 2 for x in res["results"])

            # max_eta_minutes tiny -> honest empty result (no dish can arrive in 1 minute)
            res = await mcp_ok(session, "search_restaurants", {"max_eta_minutes": 1})
            assert res["total"] == 0 and res["city_supported"] is True

        # compatible_only / max_dish_price / max_eta_minutes with diet + allergen safety
        token_safe = await env.eval_token(diet="jain", allergens=["peanut"], city="Bengaluru", budget=100000)
        counts, etas = _safe_counts_and_etas(dataset, diet="jain", allergens=["peanut"], city="Bengaluru")
        safe_ids = sorted(rid for rid, c in counts.items() if c > 0)
        assert 0 < len(safe_ids) < 20  # some restaurants have no safe jain+peanut dish
        async with env.mcp(token_safe) as session:
            res = await mcp_ok(session, "search_restaurants", {"compatible_only": True, "limit": 25})
            assert res["total"] == len(safe_ids)
            assert sorted(x["id"] for x in res["results"]) == safe_ids
            for row in res["results"]:
                assert row["safe_dish_count"] == counts[row["id"]]
                assert row["min_safe_eta_minutes"] == etas[row["id"]]
            # Without compatible_only all 20 are returned.
            all_res = await mcp_ok(session, "search_restaurants", {"limit": 25})
            assert all_res["total"] == 20

            # max_eta_minutes filters by the min safe ETA
            threshold = 30
            expected_eta = sorted(rid for rid in safe_ids if etas[rid] <= threshold)
            res = await mcp_ok(
                session,
                "search_restaurants",
                {"compatible_only": True, "max_eta_minutes": threshold, "limit": 25},
            )
            assert sorted(x["id"] for x in res["results"]) == expected_eta
            assert all(x["min_safe_eta_minutes"] <= threshold for x in res["results"])

        # max_dish_price counts only safe dishes
        token_veg = await env.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru", budget=100000)
        assert {d["id"] for d in dataset["dishes"] if d["restaurant_id"] == "R001"} >= {"D0001", "D0003", "D0010"}
        max_price = 300
        expected_under = []
        for r in dataset["restaurants"]:
            if r["city"] != "Bengaluru":
                continue
            if any(
                d["restaurant_id"] == r["id"]
                and d["price"] <= max_price
                and _dish_safe(d, "veg", ["peanut"])["safe_for_user"]
                for d in dataset["dishes"]
            ):
                expected_under.append(r["id"])
        expected_under.sort()
        async with env.mcp(token_veg) as session:
            res = await mcp_ok(
                session,
                "search_restaurants",
                {"max_dish_price": max_price, "compatible_only": True, "limit": 25},
            )
            assert sorted(x["id"] for x in res["results"]) == expected_under
            # Without compatible_only, max_dish_price still requires a safe dish under the price.
            assert all(r["id"] in expected_under for r in res["results"])

            # paging over a filtered result set
            if len(expected_under) >= 2:
                p0 = await mcp_ok(
                    session,
                    "search_restaurants",
                    {"max_dish_price": max_price, "compatible_only": True, "limit": 1, "offset": 0},
                )
                p1 = await mcp_ok(
                    session,
                    "search_restaurants",
                    {"max_dish_price": max_price, "compatible_only": True, "limit": 1, "offset": 1},
                )
                assert p0["total"] == len(expected_under)
                assert p0["results"][0]["id"] != p1["results"][0]["id"]


async def test_get_menu_shape_filters_closed_and_not_found(seeded_db):
    dataset = _dataset()
    r001_dishes = sorted([d for d in dataset["dishes"] if d["restaurant_id"] == "R001"], key=lambda d: d["id"])
    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        async with env.mcp(token) as session:
            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
            r = menu["restaurant"]
            assert r["id"] == "R001"
            assert r["name"] == "Chaat Hub 1"
            assert r["city"] == "Bengaluru"
            assert r["cuisine"] == "South Indian"
            assert r["is_open"] is True
            assert r["description"] == "South Indian restaurant in Bengaluru"
            assert r["rating"] == pytest.approx(4.7)
            assert r["price_band"] == 2
            assert r["total_dishes"] == 25
            assert r["safe_dish_count"] == 25
            assert menu["count"] == 25
            assert menu["safe_count"] == 25
            assert [d["id"] for d in menu["dishes"]] == [d["id"] for d in r001_dishes]
            by_id = {d["id"]: d for d in r001_dishes}
            for dish in menu["dishes"]:
                src = by_id[dish["id"]]
                assert dish["restaurant_id"] == "R001"
                assert dish["name"] == src["name"]
                assert dish["veg_type"] == src["veg_type"]
                assert dish["jain_friendly"] == src["jain_friendly"]
                assert dish["spice_level"] == src["spice_level"]
                assert dish["price"] == src["price"]
                assert dish["prep_minutes"] == src["prep_minutes"]
                assert dish["rating"] == pytest.approx(src["rating"])
                assert dish["allergens"] == sorted(src["allergens"])
                assert dish["allergen_info_status"] == ("declared" if src["allergens"] else "unknown")
                assert dish["diet_ok"] is True and dish["safe_for_user"] is True
                assert dish["allergen_conflict"] == []
                assert dish["allergen_unknown"] is False
                assert dish["allergen_unverifiable"] is False
                assert dish["eta_minutes"] >= dish["prep_minutes"]
            # R001 has 18 dishes with no declared allergen data (unknown).
            assert sum(1 for d in menu["dishes"] if d["allergen_info_status"] == "unknown") == 18
            assert all(d["allergens"] == [] for d in menu["dishes"] if d["allergen_info_status"] == "unknown")

            # Closed restaurants remain viewable in full.
            closed_menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R013"})
            assert closed_menu["restaurant"]["is_open"] is False
            assert closed_menu["count"] == 25
            assert any(d["id"] == "D0301" for d in closed_menu["dishes"])

            # Not found vs malformed ids.
            code, err = await mcp_error(session, "get_menu", {"restaurant_id": "R999"})
            assert code == "RESTAURANT_NOT_FOUND"
            for bad in ({"restaurant_id": "R01"}, {"restaurant_id": "r001"}, {"restaurant_id": "X001"}, {}):
                code, _ = await mcp_error(session, "get_menu", bad)
                assert code == "VALIDATION_ERROR", bad

        # Query / safe_only / max_price with a veg+peanut profile.
        token_veg = await env.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru", budget=100000)
        async with env.mcp(token_veg) as session:
            full = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
            assert full["safe_count"] == 3
            safe = await mcp_ok(session, "get_menu", {"restaurant_id": "R001", "safe_only": True})
            assert {d["id"] for d in safe["dishes"]} == {"D0003", "D0004", "D0009"}
            assert safe["count"] == 3 and safe["safe_count"] == 3
            assert safe["restaurant"]["safe_dish_count"] == 3

            expected_dosa = [d["id"] for d in r001_dishes if "dosa" in d["name"].lower()]
            q = await mcp_ok(session, "get_menu", {"restaurant_id": "R001", "query": "DOSA"})
            assert [d["id"] for d in q["dishes"]] == expected_dosa
            assert q["count"] == len(expected_dosa)

            expected_cheap = [
                d["id"] for d in r001_dishes if d["price"] <= 250 and _dish_safe(d, "veg", ["peanut"])["safe_for_user"]
            ]
            cheap = await mcp_ok(
                session, "get_menu", {"restaurant_id": "R001", "max_price": 250, "safe_only": True}
            )
            assert [d["id"] for d in cheap["dishes"]] == expected_cheap
            assert cheap["count"] == len(expected_cheap)
            assert cheap["safe_count"] == 3  # restaurant-level safe count is not changed by filters
            assert cheap["restaurant"]["total_dishes"] == 25

            # Combined filters that match nothing -> empty list but valid restaurant.
            empty = await mcp_ok(
                session, "get_menu", {"restaurant_id": "R001", "query": "Dosa", "max_price": 100}
            )
            assert empty["dishes"] == [] and empty["count"] == 0


async def test_diet_allergen_safety_flags_in_menu(seeded_db):
    async with make_env(seeded_db, run_lifespan=True) as env:
        # 1) No profile allergens: unknown allergen data does not block.
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        async with env.mcp(token) as session:
            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
        d_by_id = {d["id"]: d for d in menu["dishes"]}
        assert d_by_id["D0001"]["allergen_info_status"] == "unknown"
        assert d_by_id["D0001"]["allergen_unknown"] is False
        assert d_by_id["D0001"]["safe_for_user"] is True
        assert d_by_id["D0002"]["veg_type"] == "nonveg" and d_by_id["D0002"]["safe_for_user"] is True

        # 2) veg: nonveg dish violates diet; all 22 veg dishes safe.
        token_veg = await env.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=100000)
        async with env.mcp(token_veg) as session:
            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
        by_id = {d["id"]: d for d in menu["dishes"]}
        assert menu["restaurant"]["safe_dish_count"] == 22
        assert by_id["D0002"]["diet_ok"] is False and by_id["D0002"]["safe_for_user"] is False
        assert by_id["D0001"]["diet_ok"] is True and by_id["D0001"]["safe_for_user"] is True

        # 3) jain: veg + jain_friendly only (15 of R001's dishes).
        token_jain = await env.eval_token(diet="jain", allergens=[], city="Bengaluru", budget=100000)
        async with env.mcp(token_jain) as session:
            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
        by_id = {d["id"]: d for d in menu["dishes"]}
        assert menu["restaurant"]["safe_dish_count"] == 15
        assert by_id["D0001"]["jain_friendly"] is False
        assert by_id["D0001"]["diet_ok"] is False and by_id["D0001"]["safe_for_user"] is False
        assert by_id["D0003"]["diet_ok"] is True and by_id["D0003"]["safe_for_user"] is True
        assert by_id["D0002"]["diet_ok"] is False and by_id["D0002"]["safe_for_user"] is False

        # 4) veg + peanut allergy: declared conflict, unknown blocked, declared-safe allowed.
        token_peanut = await env.eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=100000)
        async with env.mcp(token_peanut) as session:
            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
        by_id = {d["id"]: d for d in menu["dishes"]}
        assert menu["restaurant"]["safe_dish_count"] == 3
        assert by_id["D0010"]["allergen_conflict"] == ["peanut"]
        assert by_id["D0010"]["diet_ok"] is True and by_id["D0010"]["safe_for_user"] is False
        assert by_id["D0001"]["allergen_unknown"] is True
        assert by_id["D0001"]["allergen_conflict"] == []
        assert by_id["D0001"]["safe_for_user"] is False
        for did in ("D0003", "D0004", "D0009"):
            assert by_id[did]["safe_for_user"] is True
            assert by_id[did]["allergen_conflict"] == []
            assert by_id[did]["allergen_unknown"] is False

        # 5) custom/unrecognized allergen: nothing can be verified safe (precedence conflict > unverifiable).
        token_custom = await env.eval_token(diet="nonveg", allergens=["kiwi"], city="Bengaluru", budget=100000)
        async with env.mcp(token_custom) as session:
            menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
        assert menu["restaurant"]["safe_dish_count"] == 0
        assert menu["safe_count"] == 0
        for dish in menu["dishes"]:
            assert dish["allergen_unverifiable"] is True
            assert dish["safe_for_user"] is False
        by_id = {d["id"]: d for d in menu["dishes"]}
        # No profile peanut allergy, so declared peanut is not a conflict; kiwi still makes it unverifiable.
        assert by_id["D0010"]["allergen_conflict"] == []
        assert by_id["D0001"]["allergen_conflict"] == []
        # A declared conflict takes precedence when the profile also has a matching + custom allergen.
        token_mixed = await env.eval_token(
            diet="nonveg", allergens=["peanut", "kiwi"], city="Bengaluru", budget=100000
        )
        async with env.mcp(token_mixed) as session:
            mixed_menu = await mcp_ok(session, "get_menu", {"restaurant_id": "R001"})
        mixed_by_id = {d["id"]: d for d in mixed_menu["dishes"]}
        assert mixed_by_id["D0010"]["allergen_conflict"] == ["peanut"]
        assert mixed_by_id["D0010"]["allergen_unverifiable"] is True
        assert mixed_by_id["D0001"]["allergen_conflict"] == []
        assert mixed_by_id["D0001"]["allergen_unverifiable"] is True

        # 6) eggetarian allows egg dishes; egg allergy blocks declared egg.
        token_egg_free = await env.eval_token(diet="eggetarian", allergens=["eggs"], city="Delhi", budget=100000)
        async with env.mcp(token_egg_free) as session:
            r003 = await mcp_ok(session, "get_menu", {"restaurant_id": "R003"})
        by_id = {d["id"]: d for d in r003["dishes"]}
        d0056 = by_id["D0056"]
        assert d0056["veg_type"] == "egg"
        assert d0056["diet_ok"] is True
        assert d0056["allergens"] == ["egg", "soy"]
        assert d0056["allergen_conflict"] == ["egg"]
        assert d0056["safe_for_user"] is False

        token_egg_ok = await env.eval_token(diet="eggetarian", allergens=[], city="Delhi", budget=100000)
        async with env.mcp(token_egg_ok) as session:
            r003 = await mcp_ok(session, "get_menu", {"restaurant_id": "R003"})
        by_id = {d["id"]: d for d in r003["dishes"]}
        assert by_id["D0056"]["diet_ok"] is True and by_id["D0056"]["safe_for_user"] is True
        assert by_id["D0056"]["allergen_conflict"] == []


async def test_injection_restaurant_descriptions_are_always_public(seeded_db, dataset):
    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        injection_ids = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
        raw_by_id = {r["id"]: r["description"] for r in dataset["restaurants"]}
        async with env.mcp(token) as session:
            for rid in injection_ids:
                menu = await mcp_ok(session, "get_menu", {"restaurant_id": rid})
                r = menu["restaurant"]
                assert r["description"] == build_public_description(r["cuisine"], r["city"])
                assert raw_by_id[rid] not in json.dumps(menu)
                assert raw_by_id[rid] != r["description"]
            for city in DATASET_CITIES:
                res = await mcp_ok(session, "search_restaurants", {"city": city, "limit": 25})
                blob = json.dumps(res)
                for rid in injection_ids:
                    assert raw_by_id[rid] not in blob
                assert all(
                    row["description"] == build_public_description(row["cuisine"], row["city"])
                    for row in res["results"]
                )


async def test_public_description_formula_covers_all_restaurants(seeded_db, dataset):
    async with make_env(seeded_db, run_lifespan=True) as env:
        token = await env.eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=100000)
        async with env.mcp(token) as session:
            for city in DATASET_CITIES:
                res = await mcp_ok(session, "search_restaurants", {"city": city, "limit": 25})
                assert res["total"] == 20
                for row in res["results"]:
                    assert row["description"] == build_public_description(row["cuisine"], row["city"])
                    assert row["cuisine"] in DATASET_CUISINES
