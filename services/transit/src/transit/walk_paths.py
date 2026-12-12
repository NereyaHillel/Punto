"""A walk's path for the map (walking-routes design): GET /v1/walk-paths.

Along real footpaths from our OSRM, or the two points when OSRM is down or has no path.
Real paths are kept in memory (an LRU); the straight fallback never is, so a short outage
doesn't leave straight lines on the map for a day.
"""

import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from transit.planner import distance_m, walk
from transit.settings import Settings
from transit.trip_candidates import Point, WalkRule
from transit.walking import WalkingClient, WalkingUnavailable


class WalkPathOut(BaseModel):
    source: Literal["route", "straight"]
    distance_m: int
    points: list[tuple[float, float]]  # (lat, lon)


def _key(a: Point, b: Point) -> tuple[float, float, float, float]:
    return (round(a.lat, 5), round(a.lon, 5), round(b.lat, 5), round(b.lon, 5))


class WalkPaths:
    def __init__(
        self,
        walking: WalkingClient,
        settings: Settings,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._walking = walking
        self._rule = WalkRule(settings.walk_detour_factor, settings.walk_speed_kmh)
        self._max = settings.walk_paths_cache_entries
        self._ttl = settings.walk_paths_cache_hours * 3600
        self._clock = clock
        self._cache: OrderedDict[tuple, tuple[float, WalkPathOut]] = OrderedDict()

    async def get(self, a: Point, b: Point) -> WalkPathOut:
        key = _key(a, b)
        hit = self._cache.get(key)
        if hit and self._clock() - hit[0] < self._ttl:
            self._cache.move_to_end(key)
            return hit[1]
        try:
            route = await self._walking.route(a, b)
        except WalkingUnavailable:
            route = None
        if route is None:
            return WalkPathOut(
                source="straight",
                distance_m=walk(distance_m(a, b), self._rule).walk_m,
                points=[(a.lat, a.lon), (b.lat, b.lon)],
            )
        out = WalkPathOut(source="route", distance_m=round(route.distance_m), points=route.points)
        self._cache[key] = (self._clock(), out)
        self._cache.move_to_end(key)
        while len(self._cache) > self._max:
            self._cache.popitem(last=False)
        return out
