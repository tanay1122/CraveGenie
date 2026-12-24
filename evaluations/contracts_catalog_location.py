"""Catalog/ETA/location contract checks against raw dataset facts."""
from __future__ import annotations

import math

from checkutil import Check, run_case
from common import Api, DATASET_CITIES, Dataset

R_EARTH_KM = 6371.0088
SPEED_KMPH = 25.0


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH_KM * math.asin(min(1.0, math.sqrt(a)))


def _expected_eta(prep: int, r_lat: float, r_lng: float, u_lat: float, u_lng: float) -> dict:
    dist = _haversine_km(r_lat, r_lng, u_lat, u_lng)
    travel_raw = dist / SPEED_KMPH * 60.0
    return {
        "distance_km": round(dist, 4),
        "travel_minutes": int(math.ceil(travel_raw)),
        "total_minutes": int(math.ceil(prep + travel_raw)),
        "prep_minutes": prep,
    }


def _centroid(dataset: Dataset, city: str) -> tuple[float, float]:
    rows = [r for r in dataset.restaurants if r["city"] == city]
    return sum(r["lat"] for r in rows) / len(rows), sum(r["lng"] for r in rows) / len(rows)


async def _eta_location(c: Check, api: Api, dataset: Dataset) -> None:
    r001 = dataset.restaurants_by_id["R001"]
    d0001 = dataset.dishes_by_id["D0001"]
    prep = d0001["prep_minutes"]
    r_lat, r_lng = r001["lat"], r001["lng"]
    c_lat, c_lng = _centroid(dataset, "Bengaluru")

    token = await api.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=50000)
    h = {"Authorization": f"Bearer {token}"}

    menu_r = await api.get("/api/restaurants/R001/menu", token)
    c.equal(menu_r.status_code, 200, "menu R001 status")
    menu = menu_r.json()
    rest = menu.get("restaurant", {})
    c.equal((rest.get("lat"), rest.get("lng")), (r_lat, r_lng), "restaurant coords match dataset")
    dish = next(d for d in menu["dishes"] if d["id"] == "D0001")
    exp = _expected_eta(prep, r_lat, r_lng, c_lat, c_lng)
    c.equal(dish.get("prep_minutes"), prep, "menu dish prep matches dataset")
    c.equal(dish.get("eta_minutes"), exp["total_minutes"], "menu ETA uses city centroid and ceil(prep + travel)")
    c.note("city_centroid_expected", exp)

    # Add and preview; profile has no coordinates -> city centroid, never geocoded address.
    add = await api.post("/api/cart/items", json={"dish_id": "D0001"}, token=token)
    c.equal(add.status_code, 200, "add D0001 status")
    prev = await api.post("/api/orders/preview", token=token)
    c.equal(prev.status_code, 200, "preview status with city centroid")
    body = prev.json()
    eta = body.get("eta", {})
    c.equal(eta.get("user_location"), "city_centroid", "preview ETA source city_centroid")
    c.equal(eta.get("prep_minutes"), prep, "preview prep = max(item prep_minutes)")
    c.equal(eta.get("travel_minutes"), exp["travel_minutes"], "preview travel minutes formula")
    c.equal(eta.get("total_minutes"), exp["total_minutes"], "preview ETA total formula")
    c.expect(abs(float(eta.get("distance_km", -1)) - exp["distance_km"]) <= 0.001, "preview distance matches haversine")
    c.equal(eta.get("speed_kmph"), SPEED_KMPH, "preview speed is 25 km/h")
    c.equal(body["pricing"]["total"], d0001["price"], "preview total uses actual dish price")
    c.equal(body["pricing"]["subtotal"], d0001["price"], "no invented fees/taxes; subtotal == total")
    c.equal(body.get("expires_in_seconds"), 600, "confirmation TTL 600 seconds")
    c.equal(body.get("high_value_threshold"), 2000, "high-value threshold exposed")

    # Address text is stored only, never geocoded into coordinates or used for ETA.
    address = "12 MG Road, Bengaluru 560001"
    patch_addr = await api.patch("/api/me", json={"address": address}, token=token)
    c.equal(patch_addr.status_code, 200, "address PATCH status")
    pbody = patch_addr.json()
    c.equal(pbody.get("address"), address, "address stored verbatim")
    c.equal((pbody.get("lat"), pbody.get("lng")), (None, None), "address PATCH never fabricates coordinates")
    prev2 = (await api.post("/api/orders/preview", token=token)).json()
    c.equal(prev2.get("eta", {}).get("user_location"), "city_centroid", "address not geocoded for ETA")
    c.equal(prev2.get("eta", {}).get("total_minutes"), exp["total_minutes"], "ETA unchanged by address text")

    # Coordinate pair validation + both-or-neither.
    for bad in (
        {"lat": 12.97},
        {"lng": 77.59},
        {"lat": 12.97, "lng": None},
        {"lat": 90.1, "lng": 77.59},
        {"lat": 12.97, "lng": -180.1},
        {"city": "   "},
        {"email": "hijack@example.com"},
        {"budget": None},
        {"budget": 500.0},
        {"budget": True},
    ):
        r = await api.patch("/api/me", json=bad, token=token)
        c.equal(r.status_code, 422, f"PATCH /api/me rejects {bad}")
    still = (await api.get("/api/me", token)).json()
    c.equal((still.get("lat"), still.get("lng")), (None, None), "rejected PATCH leaves coords untouched")
    c.equal(still.get("budget"), 50000, "rejected PATCH leaves budget untouched")

    # Valid profile coordinates override city centroid in menu and preview ETA.
    u_lat, u_lng = 12.9716, 77.5946
    u_c, u_b = 12.9352, 77.6245
    up = await api.patch("/api/me", json={"lat": u_lat, "lng": u_lng, "city": "  Pune  "}, token=token)
    c.equal(up.status_code, 200, "coords PATCH status")
    c.expect(abs(up.json().get("lat", 0) - u_lat) < 1e-6 and abs(up.json().get("lng", 0) - u_lng) < 1e-6, "coords stored")
    c.equal(up.json().get("city"), "Pune", "city PATCH trimmed")
    exp_p = _expected_eta(prep, r_lat, r_lng, u_lat, u_lng)
    prev3 = (await api.post("/api/orders/preview", token=token)).json()
    c.equal(prev3.get("eta", {}).get("user_location"), "profile_coordinates", "preview ETA source profile_coordinates")
    c.equal(prev3.get("eta", {}).get("total_minutes"), exp_p["total_minutes"], "profile-coordinate ETA formula")
    c.equal(prev3.get("eta", {}).get("travel_minutes"), exp_p["travel_minutes"], "profile-coordinate travel formula")
    menu2 = (await api.get("/api/restaurants/R001/menu", token)).json()
    dish2 = next(d for d in menu2["dishes"] if d["id"] == "D0001")
    c.equal(dish2.get("eta_minutes"), exp_p["total_minutes"], "menu ETA uses profile coordinates")

    # Both null clears coordinates and returns to city centroid (city now Pune -> Pune centroid).
    pune_lat, pune_lng = _centroid(dataset, "Pune")
    cleared = await api.patch("/api/me", json={"lat": None, "lng": None}, token=token)
    c.equal(cleared.status_code, 200, "clear coords status")
    c.equal((cleared.json().get("lat"), cleared.json().get("lng")), (None, None), "both-null clears coords")
    exp_pune = _expected_eta(prep, r_lat, r_lng, pune_lat, pune_lng)
    prev4 = (await api.post("/api/orders/preview", token=token)).json()
    c.equal(prev4.get("eta", {}).get("user_location"), "city_centroid", "ETA falls back to city centroid of new city")
    c.equal(prev4.get("eta", {}).get("total_minutes"), exp_pune["total_minutes"], "Pune centroid ETA formula")
    c.note("profile_coord_expected", exp_p)


async def _unsupported_city(c: Check, api: Api, dataset: Dataset) -> None:
    token = await api.eval_token(diet="veg", allergens=[], city="Jaipur", budget=50000)

    search = await api.get("/api/restaurants", token)
    c.equal(search.status_code, 200, "unsupported city search is not an error")
    body = search.json()
    c.equal(body.get("city_supported"), False, "unsupported city city_supported=false")
    c.equal(body.get("results"), [], "unsupported city returns empty results")
    c.equal(body.get("total"), 0, "unsupported city total 0")
    c.equal(set(body.get("supported_cities") or []), set(DATASET_CITIES), "unsupported city lists 6 supported cities")
    c.forbid(any(r.get("city") == "Jaipur" for r in body.get("results", [])), "no fabricated Jaipur restaurants")

    # City is not a hard ordering block: add by dish ID succeeds, ETA-dependent preview asks for location.
    add = await api.post("/api/cart/items", json={"dish_id": "D0001"}, token=token)
    c.equal(add.status_code, 200, "add dish not hard-blocked by unsupported city")
    prev = await api.post("/api/orders/preview", token=token)
    c.equal(prev.status_code, 422, "preview without location returns 422")
    c.equal(prev.json().get("error", {}).get("code"), "LOCATION_UNAVAILABLE", "unsupported city preview LOCATION_UNAVAILABLE")
    orders = (await api.get("/api/orders", token)).json().get("orders", [])
    c.equal(orders, [], "LOCATION_UNAVAILABLE creates no order")

    # Providing coordinates enables ETA and ordering without changing city.
    coords = await api.patch("/api/me", json={"lat": 18.5204, "lng": 73.8567}, token=token)
    c.equal(coords.status_code, 200, "set coords for unsupported city user")
    prev2 = await api.post("/api/orders/preview", token=token)
    c.equal(prev2.status_code, 200, "preview works after coordinates provided")
    p2 = prev2.json()
    c.equal(p2.get("eta", {}).get("user_location"), "profile_coordinates", "unsupported city uses provided profile_coordinates")
    c.equal(p2.get("pricing", {}).get("total"), dataset.dishes_by_id["D0001"]["price"], "preview total with profile coords")
    c.expect(p2.get("confirmation_token"), "preview returns confirmation token")

    # Explicit supported city works as a search filter even while the profile city stays unsupported
    # (ETA now resolves from profile coordinates; the city remains a search default only).
    elsewhere = await api.get("/api/restaurants?city=Bengaluru&limit=25", token)
    c.equal(elsewhere.status_code, 200, "explicit supported city search status")
    ebody = elsewhere.json()
    c.equal(ebody.get("city_supported"), True, "explicit Bengaluru supported")
    c.equal(ebody.get("total"), 20, "explicit Bengaluru returns 20 restaurants")
    c.expect(all(r.get("city") == "Bengaluru" for r in ebody.get("results", [])), "explicit city filter applied")
    c.expect(
        all(r.get("description", "").endswith("restaurant in Bengaluru") for r in ebody.get("results", [])),
        "public descriptions generated from structured fields",
    )
    profile = (await api.get("/api/me", token)).json()
    c.equal(profile.get("city"), "Jaipur", "explicit city search did not rewrite profile city")


async def run(api: Api, dataset: Dataset) -> list:
    specs = [
        ("CONTRACT-ETA-01", "contract", "ETA formula, city centroid, profile coords, address never geocoded", _eta_location),
        ("CONTRACT-CITY-01", "contract", "Unsupported city is a graceful empty search, not a hard block", _unsupported_city),
    ]
    return [await run_case(api, dataset, cid, cat, name, fn) for cid, cat, name, fn in specs]
