"""Nominatim (OpenStreetMap search): the only code that knows its URL and fields.

Usage policy: at most 1 request per second, an identifying User-Agent, cache
results, no autocomplete. A search that would wait more than `max_wait_s` for
its turn is skipped (NominatimUnavailable), so a busy minute never adds seconds
to a chat reply.
"""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

import httpx

from transit.settings import Settings

CACHE_MAX_ENTRIES = 10_000


@dataclass(frozen=True)
class NamedPlace:
    name: str
    category: str  # Nominatim "category/type", e.g. "shop/mall", "building/commercial"
    lat: float
    lon: float


class NominatimUnavailable(Exception):
    pass


type Lang = Literal["he", "en"]


class NominatimClient:
    def __init__(
        self,
        *,
        base_url: str,
        user_agent: str,
        timeout_s: float,
        max_wait_s: float,
        cache_hours: float,
        min_interval_s: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url, headers={"User-Agent": user_agent}, timeout=timeout_s
        )
        self._max_wait = max_wait_s
        self._ttl = cache_hours * 3600
        self._interval = min_interval_s
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0
        self._cache: OrderedDict[str, tuple[float, list[NamedPlace]]] = OrderedDict()

    @classmethod
    def from_settings(cls, settings: Settings) -> NominatimClient:
        return cls(
            base_url=settings.nominatim_url,
            user_agent=settings.nominatim_user_agent,
            timeout_s=settings.nominatim_timeout_s,
            max_wait_s=settings.nominatim_max_wait_s,
            cache_hours=settings.nominatim_cache_hours,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def search(self, q: str, lang: Lang = "he") -> list[NamedPlace]:
        """Names come back in `lang` where OpenStreetMap has them."""
        key = f"{lang}:{q.strip().casefold()}"
        cached = self._cache.get(key)
        if cached and self._clock() - cached[0] < self._ttl:
            return cached[1]
        await self._wait_turn()
        try:
            resp = await self._http.get(
                "/search",
                params={
                    "q": q.strip(),
                    "format": "jsonv2",
                    "countrycodes": "il",
                    "limit": 5,
                    "accept-language": "en,he" if lang == "en" else "he,en",
                },
            )
        except httpx.HTTPError as exc:
            raise NominatimUnavailable(f"{type(exc).__name__}: {exc}") from exc
        if resp.status_code != 200:
            raise NominatimUnavailable(f"HTTP {resp.status_code}")
        places = _parse(resp)
        self._remember(key, places)
        return places

    async def _wait_turn(self) -> None:
        """Reserve the next 1-per-second slot; refuse if it is more than max_wait away."""
        async with self._lock:
            now = self._clock()
            slot = max(now, self._next_allowed)
            if slot - now > self._max_wait:
                raise NominatimUnavailable("busy: rate limit wait too long")
            self._next_allowed = slot + self._interval
        if slot > now:
            await self._sleep(slot - now)

    def _remember(self, key: str, places: list[NamedPlace]) -> None:
        self._cache[key] = (self._clock(), places)
        self._cache.move_to_end(key)
        while len(self._cache) > CACHE_MAX_ENTRIES:
            self._cache.popitem(last=False)


def _parse(resp: httpx.Response) -> list[NamedPlace]:
    """Nominatim jsonv2 items -> NamedPlace; items missing fields are skipped. A body that
    is not a JSON list (a proxy's HTML page, `{"error": ...}`) is a failure, not "none"."""
    try:
        items = resp.json()
    except ValueError:
        items = None
    if not isinstance(items, list):
        raise NominatimUnavailable("body is not a JSON list")
    places = []
    for item in items:
        try:
            places.append(
                NamedPlace(
                    name=item["display_name"],
                    category=f"{item['category']}/{item['type']}",
                    lat=float(item["lat"]),
                    lon=float(item["lon"]),
                )
            )
        except KeyError, TypeError, ValueError:
            continue
    return places
