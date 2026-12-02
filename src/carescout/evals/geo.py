"""Town centre lookup (postcodes.io, free, no key) and straight-line distance."""

import math
from functools import lru_cache

import httpx

EARTH_RADIUS_MILES = 3958.8


@lru_cache(maxsize=128)
def town_centre(town: str) -> tuple[float, float]:
    resp = httpx.get("https://api.postcodes.io/places", params={"q": town, "limit": 10}, timeout=20)
    resp.raise_for_status()
    places = resp.json().get("result") or []
    if not places:
        raise ValueError(f"No place found for {town!r}")
    # Prefer an exact-name town or city over villages and suburbs with similar names.
    exact = [p for p in places if p.get("name_1", "").lower() == town.lower()]
    towns = [p for p in exact if p.get("local_type") in ("Town", "City")]
    best = (towns or exact or places)[0]
    return float(best["latitude"]), float(best["longitude"])


def haversine_miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(h))
