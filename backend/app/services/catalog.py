"""Catalog search + menu services (allergen/diet safety, ETA, price filters)."""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..errors import AppError
from ..models import Dish, DishAllergen, Restaurant, User
from ..rules import (
    DATASET_ALLERGENS,
    DATASET_CITIES,
    DATASET_CUISINES,
    build_public_description,
    compute_eta,
    dish_safety,
    evaluate_allergens,
)
from ..schemas import (
    DishResult,
    GetMenuInput,
    GetMenuOutput,
    RecommendedDish,
    RecommendedDishesOutput,
    RestaurantBrief,
    RestaurantResult,
    SearchRestaurantsInput,
    SearchRestaurantsOutput,
)


def restaurant_brief(r: Restaurant) -> RestaurantBrief:
    return RestaurantBrief(id=r.id, name=r.name, city=r.city, cuisine=r.cuisine, is_open=bool(r.is_open))


async def available_cities(session: AsyncSession) -> list[str]:
    """Cities with catalog rows, returned in canonical DATASET_CITIES order."""
    rows = (await session.execute(select(Restaurant.city).distinct())).scalars().all()
    present = {str(city).strip().lower() for city in rows if city and str(city).strip()}
    return [city for city in DATASET_CITIES if city.lower() in present]


async def available_cuisines(session: AsyncSession) -> list[str]:
    """Cuisines with catalog rows, returned in canonical DATASET_CUISINES order."""
    rows = (await session.execute(select(Restaurant.cuisine).distinct())).scalars().all()
    present = {str(cuisine).strip().lower() for cuisine in rows if cuisine and str(cuisine).strip()}
    return [cuisine for cuisine in DATASET_CUISINES if cuisine.lower() in present]


async def resolve_user_location(session: AsyncSession, user: User) -> tuple[float, float, str] | None:
    """Profile coords -> city centroid of dataset city -> None (never fabricated/geocoded)."""
    if user.lat is not None and user.lng is not None:
        return float(user.lat), float(user.lng), "profile_coordinates"
    city = (user.city or "").strip().lower()
    if not city:
        return None
    row = (
        await session.execute(
            select(
                func.avg(Restaurant.lat),
                func.avg(Restaurant.lng),
                func.count(Restaurant.id),
            ).where(func.lower(Restaurant.city) == city)
        )
    ).one()
    if row[2] and row[2] > 0 and row[0] is not None and row[1] is not None:
        return float(row[0]), float(row[1]), "city_centroid"
    return None


async def load_declared_allergens(session: AsyncSession, dish_ids: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    if not dish_ids:
        return out
    rows = (
        await session.execute(
            select(DishAllergen.dish_id, DishAllergen.allergen)
            .where(DishAllergen.dish_id.in_(dish_ids))
            .order_by(DishAllergen.dish_id, DishAllergen.allergen)
        )
    ).all()
    for dish_id, allergen in rows:
        out[dish_id].append(allergen)
    return out


def build_dish_result(
    dish: Dish,
    declared: list[str],
    *,
    user: User,
    profile_allergens: list[str],
    restaurant: Restaurant,
    location: tuple[float, float, str],
    settings: Settings,
) -> DishResult:
    safety = dish_safety(
        diet=user.diet,
        profile_allergens=profile_allergens,
        veg_type=dish.veg_type,
        jain_friendly=bool(dish.jain_friendly),
        declared_allergens=declared,
        info_status=dish.allergen_info_status,
    )
    lat, lng, loc_kind = location
    eta = compute_eta(
        dish.prep_minutes,
        float(restaurant.lat),
        float(restaurant.lng),
        lat,
        lng,
        settings.avg_travel_speed_kmph,
        loc_kind,
    )
    return DishResult(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        name=dish.name,
        veg_type=dish.veg_type,
        jain_friendly=bool(dish.jain_friendly),
        spice_level=dish.spice_level,
        allergens=list(declared),
        allergen_info_status=dish.allergen_info_status,
        price=dish.price,
        prep_minutes=dish.prep_minutes,
        rating=float(dish.rating),
        diet_ok=safety["diet_ok"],
        allergen_conflict=list(safety["allergen_conflict"]),
        allergen_unknown=bool(safety["allergen_unknown"]),
        allergen_unverifiable=bool(safety["allergen_unverifiable"]),
        safe_for_user=bool(safety["safe_for_user"]),
        eta_minutes=eta["total_minutes"],
    )


def _restaurant_result(r: Restaurant, dishes: list[DishResult]) -> RestaurantResult:
    safe = [d for d in dishes if d.safe_for_user]
    return RestaurantResult(
        id=r.id,
        name=r.name,
        city=r.city,
        cuisine=r.cuisine,
        is_open=bool(r.is_open),
        description=build_public_description(r.cuisine, r.city),
        rating=float(r.rating),
        price_band=r.price_band,
        open_hours=r.open_hours,
        lat=float(r.lat),
        lng=float(r.lng),
        total_dishes=len(dishes),
        safe_dish_count=len(safe),
        min_safe_eta_minutes=min((d.eta_minutes for d in safe), default=None),
    )


async def _load_city_menu(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    restaurants: list[Restaurant],
    location: tuple[float, float, str],
    settings: Settings,
) -> dict[str, list[DishResult]]:
    rmap = {r.id: r for r in restaurants}
    rid_list = list(rmap.keys())
    if not rid_list:
        return {}
    dishes = (await session.execute(select(Dish).where(Dish.restaurant_id.in_(rid_list)).order_by(Dish.id))).scalars().all()
    allergen_map = await load_declared_allergens(session, [d.id for d in dishes])
    out: dict[str, list[DishResult]] = {rid: [] for rid in rid_list}
    for dish in dishes:
        r = rmap[dish.restaurant_id]
        out[dish.restaurant_id].append(
            build_dish_result(
                dish,
                allergen_map.get(dish.id, []),
                user=user,
                profile_allergens=profile_allergens,
                restaurant=r,
                location=location,
                settings=settings,
            )
        )
    return out


async def search_restaurants(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    inp: SearchRestaurantsInput,
    settings: Settings,
) -> SearchRestaurantsOutput:
    city_req = (inp.city if inp.city is not None else user.city or "").strip()
    supported_cities = await available_cities(session)
    if not city_req:
        return SearchRestaurantsOutput(
            results=[], total=0, limit=inp.limit, offset=inp.offset, city_supported=False, supported_cities=supported_cities
        )
    restaurants = (
        await session.execute(select(Restaurant).where(func.lower(Restaurant.city) == city_req.lower()).order_by(Restaurant.id))
    ).scalars().all()
    if not restaurants:
        # Unsupported city -> successful empty result, never fabricated.
        return SearchRestaurantsOutput(
            results=[], total=0, limit=inp.limit, offset=inp.offset, city_supported=False, supported_cities=supported_cities
        )

    location = await resolve_user_location(session, user)
    if location is None:
        raise AppError(
            "LOCATION_UNAVAILABLE",
            "We could not resolve a delivery location for ETA. Add coordinates or choose one of the supported cities.",
            {"supported_cities": supported_cities},
        )
    menus = await _load_city_menu(session, user, profile_allergens, restaurants, location, settings)
    q = (inp.query or "").strip().lower()
    cuisine = (inp.cuisine or "").strip().lower()
    matches: list[RestaurantResult] = []
    for r in restaurants:
        dishes = menus.get(r.id, [])
        rr = _restaurant_result(r, dishes)
        if not r.is_open and inp.open_only:
            continue
        if cuisine and r.cuisine.lower() != cuisine:
            continue
        if inp.min_rating is not None and float(r.rating) < inp.min_rating:
            continue
        if inp.price_band is not None and r.price_band != inp.price_band:
            continue
        if inp.compatible_only and rr.safe_dish_count == 0:
            continue
        if inp.max_eta_minutes is not None:
            if rr.min_safe_eta_minutes is None or rr.min_safe_eta_minutes > inp.max_eta_minutes:
                continue
        if inp.max_dish_price is not None:
            if not any(d.safe_for_user and d.price <= inp.max_dish_price for d in dishes):
                continue
        if q:
            if not (
                q in r.name.lower()
                or q in r.cuisine.lower()
                or any(q in d.name.lower() for d in dishes)
            ):
                continue
        matches.append(rr)
    matches.sort(key=lambda x: (-x.rating, x.id))
    total = len(matches)
    page = matches[inp.offset : inp.offset + inp.limit]
    return SearchRestaurantsOutput(
        results=page,
        total=total,
        limit=inp.limit,
        offset=inp.offset,
        city_supported=True,
        supported_cities=supported_cities,
    )


async def get_menu(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    inp: GetMenuInput,
    settings: Settings,
) -> GetMenuOutput:
    restaurant = await session.get(Restaurant, inp.restaurant_id)
    if restaurant is None:
        raise AppError("RESTAURANT_NOT_FOUND", f"Restaurant {inp.restaurant_id} was not found.")
    location = await resolve_user_location(session, user)
    if location is None:
        raise AppError(
            "LOCATION_UNAVAILABLE",
            "We could not resolve a delivery location for ETA. Add coordinates or choose one of the supported cities.",
            {"supported_cities": await available_cities(session)},
        )
    dishes = (
        await session.execute(select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id))
    ).scalars().all()
    allergen_map = await load_declared_allergens(session, [d.id for d in dishes])
    all_results = [
        build_dish_result(
            d,
            allergen_map.get(d.id, []),
            user=user,
            profile_allergens=profile_allergens,
            restaurant=restaurant,
            location=location,
            settings=settings,
        )
        for d in dishes
    ]
    rr = _restaurant_result(restaurant, all_results)
    q = (inp.query or "").strip().lower()
    filtered = all_results
    if q:
        filtered = [d for d in filtered if q in d.name.lower()]
    if inp.safe_only:
        filtered = [d for d in filtered if d.safe_for_user]
    if inp.max_price is not None:
        filtered = [d for d in filtered if d.price <= inp.max_price]
    return GetMenuOutput(
        restaurant=rr,
        dishes=filtered,
        count=len(filtered),
        safe_count=rr.safe_dish_count,
    )


async def recommended_dishes(
    session: AsyncSession,
    user: User,
    profile_allergens: list[str],
    *,
    city: str | None,
    limit: int,
    max_price: int | None,
    settings: Settings,
) -> RecommendedDishesOutput:
    """Real, profile-safe dish picks from open restaurants in a city.

    Dishes are interleaved across restaurants (best dish from each first) so the
    list is varied instead of being dominated by a single high-rated menu.
    """
    city_req = (city if city is not None else user.city or "").strip()
    supported_cities = await available_cities(session)
    if not city_req:
        return RecommendedDishesOutput(results=[], city_supported=False, supported_cities=supported_cities)
    restaurants = (
        await session.execute(
            select(Restaurant).where(func.lower(Restaurant.city) == city_req.lower()).order_by(Restaurant.id)
        )
    ).scalars().all()
    if not restaurants:
        # Unsupported city -> honest empty result, never fabricated.
        return RecommendedDishesOutput(results=[], city_supported=False, supported_cities=supported_cities)
    location = await resolve_user_location(session, user)
    if location is None:
        raise AppError(
            "LOCATION_UNAVAILABLE",
            "We could not resolve a delivery location for ETA. Add coordinates or choose one of the supported cities.",
            {"supported_cities": supported_cities},
        )
    open_restaurants = [r for r in restaurants if r.is_open]
    menus = await _load_city_menu(session, user, profile_allergens, open_restaurants, location, settings)
    queues: list[tuple[tuple[float, int, str], list[RecommendedDish]]] = []
    for r in open_restaurants:
        picks = [
            RecommendedDish(**d.model_dump(), restaurant_name=r.name, restaurant_cuisine=r.cuisine)
            for d in menus.get(r.id, [])
            if d.safe_for_user and (max_price is None or d.price <= max_price)
        ]
        if not picks:
            continue
        picks.sort(key=lambda d: (-d.rating, d.eta_minutes, d.price, d.id))
        queues.append(((-picks[0].rating, picks[0].eta_minutes, r.id), picks))
    queues.sort(key=lambda item: item[0])
    results: list[RecommendedDish] = []
    depth = 1
    while len(results) < limit:
        progressed = False
        for _, picks in queues:
            if depth <= len(picks):
                results.append(picks[depth - 1])
                progressed = True
                if len(results) >= limit:
                    break
        if not progressed:
            break
        depth += 1
    return RecommendedDishesOutput(results=results, city_supported=True, supported_cities=supported_cities)
