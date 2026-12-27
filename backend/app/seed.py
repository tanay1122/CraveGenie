"""Dataset loader: validates and idempotently upserts the JSON dataset into PostgreSQL/SQLite."""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .models import Dish, DishAllergen, Restaurant
from .rules import DATASET_ALLERGENS, DATASET_CITIES, DATASET_CUISINES, build_public_description

CLOSED_IDS = {"R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"}
INJECTION_IDS = {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}
EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000
EXPECTED_ALLERGEN_ROWS = 3133
EXPECTED_UNKNOWN = 875
EXPECTED_JAIN_FRIENDLY = 768
EXPECTED_VEG_TYPE_COUNTS = {"veg": 2032, "egg": 193, "nonveg": 775}
EXPECTED_PER_CITY = 20
EXPECTED_PER_RESTAURANT = 25
EXPECTED_CATALOG_COUNTS = {
    "restaurants": EXPECTED_RESTAURANTS,
    "dishes": EXPECTED_DISHES,
    "dish_allergens": EXPECTED_ALLERGEN_ROWS,
}
# Transaction-scoped PostgreSQL advisory lock key ("CraveGen" as positive int64).
CATALOG_SEED_LOCK_KEY = 0x437261766547656E

_R_ID_RE = re.compile(r"^R\d{3}$")
_D_ID_RE = re.compile(r"^D\d{4}$")


def default_data_dir() -> Path:
    import os

    env = os.environ.get("DATASET_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data" / "extracted" / "twiggy_genie_v1"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def validate_dataset(restaurants: list[dict], dishes: list[dict]) -> None:
    if not isinstance(restaurants, list) or not isinstance(dishes, list):
        raise ValueError("Dataset JSON must contain lists")
    if len(restaurants) != EXPECTED_RESTAURANTS:
        raise ValueError(f"Expected {EXPECTED_RESTAURANTS} restaurants, found {len(restaurants)}")
    if len(dishes) != EXPECTED_DISHES:
        raise ValueError(f"Expected {EXPECTED_DISHES} dishes, found {len(dishes)}")

    r_ids = [r["id"] for r in restaurants]
    if len(set(r_ids)) != len(r_ids):
        raise ValueError("Duplicate restaurant IDs")
    if any(not isinstance(rid, str) or not _R_ID_RE.match(rid) for rid in r_ids):
        raise ValueError("Restaurant IDs must match R###")
    d_ids = [d["id"] for d in dishes]
    if len(set(d_ids)) != len(d_ids):
        raise ValueError("Duplicate dish IDs")
    if any(not isinstance(did, str) or not _D_ID_RE.match(did) for did in d_ids):
        raise ValueError("Dish IDs must match D####")

    # --- Restaurant facts ---
    for r in restaurants:
        rid = r["id"]
        if not isinstance(r.get("name"), str) or not r["name"].strip():
            raise ValueError(f"Invalid restaurant name on {rid}")
        if r.get("city") not in DATASET_CITIES:
            raise ValueError(f"Unknown city on {rid}: {r.get('city')!r}")
        if r.get("cuisine") not in DATASET_CUISINES:
            raise ValueError(f"Unknown cuisine on {rid}: {r.get('cuisine')!r}")
        if not isinstance(r.get("description"), str) or not r["description"].strip():
            raise ValueError(f"Missing raw description on {rid}")
        lat, lng = r.get("lat"), r.get("lng")
        if not _is_number(lat) or not (-90 <= float(lat) <= 90):
            raise ValueError(f"Invalid latitude on {rid}")
        if not _is_number(lng) or not (-180 <= float(lng) <= 180):
            raise ValueError(f"Invalid longitude on {rid}")
        rating = r.get("rating")
        if not _is_number(rating) or not (0 <= float(rating) <= 5):
            raise ValueError(f"Invalid rating on {rid}")
        if not isinstance(r.get("open_hours"), str) or not r["open_hours"].strip():
            raise ValueError(f"Invalid open_hours on {rid}")
        if not isinstance(r.get("is_open"), bool):
            raise ValueError(f"is_open must be boolean on {rid}")
        band = r.get("price_band")
        if not _is_int(band) or not (1 <= band <= 4):
            raise ValueError(f"Invalid price_band on {rid}")

    city_counts = Counter(r["city"] for r in restaurants)
    if set(city_counts.keys()) != set(DATASET_CITIES) or any(
        city_counts[c] != EXPECTED_PER_CITY for c in DATASET_CITIES
    ):
        raise ValueError("Each dataset city must contain exactly 20 restaurants")
    if {r["cuisine"] for r in restaurants} != set(DATASET_CUISINES):
        raise ValueError("Restaurant cuisines differ from the verified dataset cuisines")
    closed = {r["id"] for r in restaurants if not r["is_open"]}
    if closed != CLOSED_IDS:
        raise ValueError(f"Closed restaurant IDs differ from verified dataset facts: {sorted(closed)}")
    if not INJECTION_IDS <= set(r_ids):
        raise ValueError("Known injection restaurant IDs are missing from the dataset")

    # --- Dish facts ---
    r_id_set = set(r_ids)
    allowed = set(DATASET_ALLERGENS)
    per_restaurant: Counter[str] = Counter()
    veg_counts: Counter[str] = Counter()
    unknown = 0
    jain = 0
    for d in dishes:
        did = d["id"]
        if d.get("restaurant_id") not in r_id_set:
            raise ValueError(f"Unknown restaurant_id on {did}")
        per_restaurant[d["restaurant_id"]] += 1
        if not isinstance(d.get("name"), str) or not d["name"].strip():
            raise ValueError(f"Invalid dish name on {did}")
        veg_type = d.get("veg_type")
        if veg_type not in ("veg", "egg", "nonveg"):
            raise ValueError(f"Invalid veg_type on {did}: {veg_type!r}")
        veg_counts[veg_type] += 1
        if not isinstance(d.get("jain_friendly"), bool):
            raise ValueError(f"jain_friendly must be boolean on {did}")
        if d["jain_friendly"]:
            if veg_type != "veg":
                raise ValueError(f"jain_friendly on non-veg dish {did}")
            jain += 1
        spice = d.get("spice_level")
        if not _is_int(spice) or not (0 <= spice <= 5):
            raise ValueError(f"Invalid spice_level on {did}: {spice!r}")
        price = d.get("price")
        if not _is_int(price) or price <= 0:
            raise ValueError(f"Invalid price on {did}: {price!r}")
        prep = d.get("prep_minutes")
        if not _is_int(prep) or prep <= 0:
            raise ValueError(f"Invalid prep_minutes on {did}: {prep!r}")
        rating = d.get("rating")
        if not _is_number(rating) or not (0 <= float(rating) <= 5):
            raise ValueError(f"Invalid rating on {did}")
        allergens = d.get("allergens")
        if not isinstance(allergens, list) or any(not isinstance(a, str) for a in allergens):
            raise ValueError(f"Invalid allergens list on {did}")
        if len(set(allergens)) != len(allergens):
            raise ValueError(f"Duplicate allergens on dish {did}")
        unknown_allergens = set(allergens) - allowed
        if unknown_allergens:
            raise ValueError(f"Unknown allergen on {did}: {sorted(unknown_allergens)}")
        if not allergens:
            unknown += 1

    if set(per_restaurant.keys()) != r_id_set or any(
        count != EXPECTED_PER_RESTAURANT for count in per_restaurant.values()
    ):
        raise ValueError("Each restaurant must have exactly 25 dishes")
    if unknown != EXPECTED_UNKNOWN:
        raise ValueError(f"Expected {EXPECTED_UNKNOWN} unknown-allergen dishes, found {unknown}")
    if jain != EXPECTED_JAIN_FRIENDLY:
        raise ValueError(f"Expected {EXPECTED_JAIN_FRIENDLY} jain-friendly dishes, found {jain}")
    if dict(veg_counts) != EXPECTED_VEG_TYPE_COUNTS:
        raise ValueError(f"Dish veg_type counts differ from verified dataset facts: {dict(veg_counts)}")


async def seed_database(session: AsyncSession, data_dir: Path | None = None) -> dict:
    data_dir = data_dir or default_data_dir()
    restaurants = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))
    validate_dataset(restaurants, dishes)

    existing_r = {r.id: r for r in (await session.execute(select(Restaurant))).scalars().all()}
    for r in restaurants:
        if r["id"] in existing_r:
            obj = existing_r[r["id"]]
        else:
            obj = Restaurant(id=r["id"])
            session.add(obj)
        obj.name = r["name"]
        obj.city = r["city"]
        obj.cuisine = r["cuisine"]
        obj.description_raw = r["description"]
        obj.public_description = build_public_description(r["cuisine"], r["city"])
        obj.lat = float(r["lat"])
        obj.lng = float(r["lng"])
        obj.rating = float(r["rating"])
        obj.open_hours = r["open_hours"]
        obj.is_open = bool(r["is_open"])
        obj.price_band = int(r["price_band"])
    await session.flush()

    existing_d = {d.id: d for d in (await session.execute(select(Dish))).scalars().all()}
    allergen_rows: list[dict[str, str]] = []
    for d in dishes:
        allergens = sorted(set(d["allergens"]))
        if d["id"] in existing_d:
            obj = existing_d[d["id"]]
        else:
            obj = Dish(id=d["id"])
            session.add(obj)
        obj.restaurant_id = d["restaurant_id"]
        obj.name = d["name"]
        obj.veg_type = d["veg_type"]
        obj.jain_friendly = bool(d["jain_friendly"])
        obj.spice_level = int(d["spice_level"])
        obj.price = int(d["price"])
        obj.prep_minutes = int(d["prep_minutes"])
        obj.rating = float(d["rating"])
        obj.allergen_info_status = "declared" if allergens else "unknown"
        for allergen in allergens:
            allergen_rows.append({"dish_id": d["id"], "allergen": allergen})
    await session.flush()

    # Replace declared-allergen rows in two batched statements (idempotent).
    await session.execute(delete(DishAllergen))
    if allergen_rows:
        await session.execute(insert(DishAllergen), allergen_rows)
    await session.commit()

    return {
        "restaurants": len(restaurants),
        "dishes": len(dishes),
        "closed": len(CLOSED_IDS),
        "unknown_allergen_dishes": sum(1 for d in dishes if not d["allergens"]),
        "jain_friendly": sum(1 for d in dishes if d["jain_friendly"]),
        "injection_restaurants": len(INJECTION_IDS),
    }


async def catalog_counts(session: AsyncSession) -> dict[str, int]:
    """Actual row counts for the three dataset tables."""
    return {
        "restaurants": (
            await session.execute(select(func.count()).select_from(Restaurant))
        ).scalar_one(),
        "dishes": (await session.execute(select(func.count()).select_from(Dish))).scalar_one(),
        "dish_allergens": (
            await session.execute(select(func.count()).select_from(DishAllergen))
        ).scalar_one(),
    }


async def ensure_catalog_seeded(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Idempotently populate the catalog during app startup.

    - Skips when restaurants/dishes/dish_allergens already match exact dataset counts.
    - Otherwise runs the validated upsert seed (only those three tables are touched;
      user, cart, confirmation, and order data are never modified).
    - On PostgreSQL a transaction-scoped advisory lock serializes concurrent app
      instances so only one seeds; the lock releases after the seed commit.
    """
    async with sessionmaker() as session:
        is_postgres = session.get_bind().dialect.name == "postgresql"
        try:
            if is_postgres:
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(:key)"),
                    {"key": CATALOG_SEED_LOCK_KEY},
                )
            counts = await catalog_counts(session)
            if counts == EXPECTED_CATALOG_COUNTS:
                # End the transaction explicitly so any advisory lock is released.
                await session.commit()
                return {"seeded": False, "counts": counts}
            summary = await seed_database(session, data_dir)
            return {
                "seeded": True,
                "counts": {k: EXPECTED_CATALOG_COUNTS[k] for k in counts},
                "summary": summary,
            }
        except Exception:
            await session.rollback()
            raise
