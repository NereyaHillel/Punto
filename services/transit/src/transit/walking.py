"""OSRM (our own walking-routes engine, foot profile): the only code that knows its URL
paths, parameters and answers (walking-routes design).

Distances are metres along real footpaths, including the walk from each point to where
OSRM put it on the network. A point farther than `max_snap_m` from any footpath (a
fenced platform, a stop inside a compound) gets no answer (`None`), like a point with no
route. A timeout, a connection error or an unexpected answer raises WalkingUnavailable:
the callers fall back to the straight-line estimate.
"""

import math
from dataclasses import dataclass

import httpx

from transit.planner import Walk
from transit.settings import Settings
from transit.trip_candidates import Point


class WalkingUnavailable(Exception):
    pass


@dataclass(frozen=True)
class WalkRoute:
    distance_m: float
    points: list[tuple[float, float]]  # (lat, lon)


def walk_from_distance(distance_m: float, speed_kmh: float) -> Walk:
    """A real walk: the distance as it is (no detour factor), whole minutes up."""
    return Walk(round(distance_m), math.ceil(distance_m / (speed_kmh * 1000 / 60)))


def _coords(points: list[Point]) -> str:
    return ";".join(f"{p.lon},{p.lat}" for p in points)


def _chunks(n: int, size: int) -> list[range]:
    return [range(i, min(i + size, n)) for i in range(0, n, size)]


class WalkingClient:
    def __init__(self, *, base_url: str, timeout_s: float, max_snap_m: float, max_points: int):
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout_s)
        self._max_snap = max_snap_m
        self._max_points = max(max_points, 2)

    @classmethod
    def from_settings(cls, settings: Settings) -> WalkingClient:
        return cls(
            base_url=settings.osrm_url,
            timeout_s=settings.osrm_timeout_s,
            max_snap_m=settings.osrm_max_snap_m,
            max_points=settings.osrm_max_table_points,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict[str, str]) -> dict | None:
        """OSRM's answer; None for "no route"; WalkingUnavailable for anything else."""
        try:
            r = await self._http.get(path, params=params)
            body = r.json() if r.status_code in (200, 400) else None
        except (httpx.HTTPError, ValueError) as exc:
            raise WalkingUnavailable(type(exc).__name__) from exc
        if body is None:
            raise WalkingUnavailable(f"HTTP {r.status_code}")
        code = body.get("code") if isinstance(body, dict) else None
        if r.status_code == 400 and code == "NoRoute":
            return None
        if r.status_code != 200 or code != "Ok":
            raise WalkingUnavailable(f"HTTP {r.status_code} {code}")
        return body

    def _snap(self, waypoint: dict) -> float | None:
        d = float(waypoint.get("distance") or 0.0)
        return None if d > self._max_snap else d

    async def table(
        self, sources: list[Point], destinations: list[Point]
    ) -> list[list[float | None]]:
        """Walking metres from each source to each destination; None where there is no
        usable route. Split into calls of at most max_points coordinates."""
        out: list[list[float | None]] = [[None] * len(destinations) for _ in sources]
        if not sources or not destinations:
            return out
        half = self._max_points // 2
        n_src = min(len(sources), max(half, self._max_points - len(destinations)))
        for src in _chunks(len(sources), n_src):
            for dst in _chunks(len(destinations), self._max_points - len(src)):
                await self._table_part(sources, destinations, src, dst, out)
        return out

    async def _table_part(self, sources, destinations, src, dst, out) -> None:
        points = [sources[i] for i in src] + [destinations[j] for j in dst]
        n = len(src)
        body = await self._get(
            f"/table/v1/foot/{_coords(points)}",
            {
                "sources": ";".join(str(i) for i in range(n)),
                "destinations": ";".join(str(n + j) for j in range(len(dst))),
                "annotations": "distance",
            },
        )
        if body is None:
            raise WalkingUnavailable("table without a route")  # OSRM answers NoTable instead
        try:
            src_snap = [self._snap(w) for w in body["sources"]]
            dst_snap = [self._snap(w) for w in body["destinations"]]
            rows = body["distances"]
            for a, i in enumerate(src):
                for b, j in enumerate(dst):
                    d, s1, s2 = rows[a][b], src_snap[a], dst_snap[b]
                    out[i][j] = None if d is None or s1 is None or s2 is None else d + s1 + s2
        except (KeyError, IndexError, TypeError) as exc:
            raise WalkingUnavailable("unexpected table answer") from exc

    async def route(self, a: Point, b: Point) -> WalkRoute | None:
        """The walk along footpaths from a to b, or None when there is none."""
        body = await self._get(
            f"/route/v1/foot/{_coords([a, b])}", {"overview": "full", "geometries": "geojson"}
        )
        if body is None:
            return None
        try:
            route = body["routes"][0]
            snaps = [self._snap(w) for w in body["waypoints"]]
            if None in snaps:
                return None
            points = [(lat, lon) for lon, lat in route["geometry"]["coordinates"]]
            return WalkRoute(float(route["distance"]) + sum(snaps), points)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise WalkingUnavailable("unexpected route answer") from exc
