"""transit's search results as the model sees them. It picks one by its id, so made-up
coordinates never reach the map. No I/O here."""

import math
from dataclasses import dataclass
from typing import Any

EARTH_KM = 6371.0


@dataclass(frozen=True)
class Result:
    """One search result, named as the confirm card names it."""

    kind: str  # "town" | "stop" | "place"
    name: str
    town: str | None  # a stop's town
    category: str | None  # a place's Nominatim category
    lat: float
    lon: float
    stop_code: int | None  # stops only


def _result(item: dict, lang: str) -> Result:
    en = lang == "en"
    if item["kind"] == "town":
        name = (item.get("name_en") if en else None) or item["name_he"]
        return Result("town", name, None, None, item["lat"], item["lon"], None)
    if item["kind"] == "stop":
        name = (item.get("name_en") if en else None) or item["name_he"]
        town = (item.get("city_en") if en else None) or item.get("city_he")
        if town and town not in name:
            name = f"{name}, {town}"
        return Result("stop", name, town, None, item["lat"], item["lon"], item.get("code"))
    # Nominatim's display name runs down to the district and country: keep the first two.
    name = ", ".join(part.strip() for part in item["name"].split(",")[:2])
    return Result("place", name, None, item.get("category"), item["lat"], item["lon"], None)


def results_of(items: list[dict], lang: str) -> list[Result]:
    """transit's items in its order; one entry per name and position (two sides of a road
    with one name and one point, or a result found twice)."""
    unique: dict[tuple, Result] = {}
    for item in items:
        r = _result(item, lang)
        unique.setdefault((r.name, round(r.lat, 5), round(r.lon, 5)), r)
    return list(unique.values())


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance (haversine)."""
    (lat1, lon1), (lat2, lon2) = (tuple(map(math.radians, p)) for p in (a, b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_KM * math.asin(math.sqrt(h))


def shown(place_id: str, r: Result, rider: tuple[float, float] | None) -> dict:
    """One result for the model: never its coordinates."""
    out: dict[str, Any] = {"place": place_id, "kind": r.kind, "name": r.name}
    if r.town:
        out["town"] = r.town
    if r.category:
        out["category"] = r.category
    if rider:
        out["km_from_rider"] = round(km(rider, (r.lat, r.lon)), 1)
    return out
