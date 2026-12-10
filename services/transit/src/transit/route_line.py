"""The line a trip is drawn on: its stops matched to the road shape, leg by leg (step 7
design: docs/superpowers/specs/2026-12-08-trip-tracking-design.md). Pure: no database.

The feed gives the road as bare points, with no distances to the stops, so each stop is
matched by position. The matches must run forward along the road in stop order, which is
what keeps loops and streets driven both ways on the right pass."""

import asyncio
import math
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Literal

from transit.trip_candidates import EARTH_RADIUS_M

type Point2 = tuple[float, float]  # (lat, lon)
type Source = Literal["road", "mixed", "stops"]

# Israel drives on the right, so a stop left of the direction of travel is probably
# served by the other pass: it costs this much extra.
LEFT_SIDE_M = 30
# A platform may sit a little behind the previous stop's match.
BACKTRACK_M = 20
CACHE_MAX_LINES = 200
_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180


@dataclass(frozen=True)
class RouteLine:
    points: list[Point2]
    stop_m: list[float]  # metres along `points` of each stop, never decreasing
    source: Source
    cum_m: list[float]  # metres along `points` of each point

    def along(self, leg: int, fraction: float) -> Point2:
        """The point `fraction` of the way from stop `leg` to stop `leg + 1`, on the line."""
        return self._at(self.stop_m[leg] + fraction * (self.stop_m[leg + 1] - self.stop_m[leg]))

    def between(self, first: int, last: int) -> list[Point2]:
        """The line from stop `first` to stop `last` (first < last): the rider's part."""
        start, end = self.stop_m[first], self.stop_m[last]
        inner = [p for p, m in zip(self.points, self.cum_m, strict=True) if start < m < end]
        return [self._at(start), *inner, self._at(end)]

    def _at(self, m: float) -> Point2:
        i = bisect_right(self.cum_m, m) - 1
        if i >= len(self.points) - 1:
            return self.points[-1]
        span = self.cum_m[i + 1] - self.cum_m[i]
        return _between(self.points[i], self.points[i + 1], (m - self.cum_m[i]) / span)


def _between(a: Point2, b: Point2, f: float) -> Point2:
    return a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])


@dataclass(frozen=True)
class _Candidate:
    cost: float
    m: float  # metres along the shape
    point: Point2


class _Shape:
    def __init__(self, points: list[Point2]) -> None:
        self.k = math.cos(math.radians(points[0][0])) if points else 1.0
        self.points: list[Point2] = []
        self.xy: list[Point2] = []
        self.cum: list[float] = []
        for p in points:
            xy = self.to_xy(p)
            if self.xy and math.dist(self.xy[-1], xy) < 0.01:
                continue  # repeated point
            self.cum.append(self.cum[-1] + math.dist(self.xy[-1], xy) if self.xy else 0.0)
            self.points.append(p)
            self.xy.append(xy)

    def to_xy(self, p: Point2) -> Point2:
        return p[1] * self.k * _M_PER_DEG, p[0] * _M_PER_DEG

    def at(self, m: float) -> Point2:
        """The point `m` metres along the shape (0 <= m <= its length)."""
        i = bisect_right(self.cum, m) - 1
        if i >= len(self.points) - 1:
            return self.points[-1]
        span = self.cum[i + 1] - self.cum[i]
        return _between(self.points[i], self.points[i + 1], (m - self.cum[i]) / span)

    def candidates(self, stop: Point2, max_m: float) -> list[_Candidate]:
        """One per pass of the road within `max_m` of the stop: its closest point. A new
        pass starts after a gap, or when the road turns back on itself."""
        px, py = self.to_xy(stop)
        found: list[_Candidate] = []
        best: tuple[float, _Candidate] | None = None  # (distance, candidate) of the pass
        heading = (0.0, 0.0)  # of the pass's first segment

        def close() -> None:
            nonlocal best
            if best:
                found.append(best[1])
                best = None

        for i in range(len(self.xy) - 1):
            (ax, ay), (bx, by) = self.xy[i], self.xy[i + 1]
            # Cheap box test first: long routes have thousands of segments.
            if not (
                min(ax, bx) - max_m <= px <= max(ax, bx) + max_m
                and min(ay, by) - max_m <= py <= max(ay, by) + max_m
            ):
                close()
                continue
            dx, dy = bx - ax, by - ay
            length_sq = dx * dx + dy * dy
            f = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
            distance = math.hypot(px - ax - f * dx, py - ay - f * dy)
            if distance > max_m:
                close()
                continue
            if best and dx * heading[0] + dy * heading[1] < 0:
                close()
            if best is None:
                heading = (dx, dy)
            left = (dx * (py - ay) - dy * (px - ax)) / math.sqrt(length_sq) > 1
            candidate = _Candidate(
                cost=round(distance + (LEFT_SIDE_M if left else 0), 1),
                m=self.cum[i] + f * math.sqrt(length_sq),
                point=_between(self.points[i], self.points[i + 1], f),
            )
            if best is None or distance < best[0]:
                best = (distance, candidate)
        close()
        return found


@dataclass(frozen=True)
class _Chain:
    """The best matching that ends with this stop on this candidate."""

    key: tuple[int, float, float]  # (-stops matched, total cost, sum of positions): min wins
    m: float
    stop: int
    candidate: _Candidate
    previous: _Chain | None


def _match(stops: list[Point2], shape: _Shape, max_m: float) -> dict[int, _Candidate]:
    """Dynamic programme over the whole trip; a stop may stay unmatched. Returns the
    matched stops, their positions never going back along the road."""
    chains: list[_Chain] = []
    for i, stop in enumerate(stops):
        new = []
        for c in shape.candidates(stop, max_m):
            chain = _Chain((-1, c.cost, c.m), c.m, i, c, None)
            for prev in chains:
                if c.m < prev.m - BACKTRACK_M:
                    continue
                m = max(c.m, prev.m)
                matched, cost, positions = prev.key
                key = (matched - 1, round(cost + c.cost, 1), positions + m)
                if key < chain.key:
                    chain = _Chain(key, m, i, c, prev)
            new.append(chain)
        chains += new
    matches: dict[int, _Candidate] = {}
    chain = min(chains, key=lambda ch: ch.key, default=None)
    while chain:
        c = chain.candidate
        # A small step back was clamped forward: use the point at that position.
        matches[chain.stop] = (
            c if chain.m == c.m else _Candidate(c.cost, chain.m, shape.at(chain.m))
        )
        chain = chain.previous
    return matches


def build_line(stops: list[Point2], shape: list[Point2] | None, *, max_m: float) -> RouteLine:
    """Leg by leg: the road between two matched stops, else a straight segment."""
    road = _Shape(shape or [])
    matches = _match(stops, road, max_m)
    anchors = [matches[i].point if i in matches else stop for i, stop in enumerate(stops)]
    k = _Shape([stops[0]]).k
    points, cum = [anchors[0]], [0.0]
    stop_m = [0.0]

    def add(p: Point2) -> None:
        d = math.hypot((p[1] - points[-1][1]) * k, p[0] - points[-1][0]) * _M_PER_DEG
        if d >= 0.01:
            points.append(p)
            cum.append(cum[-1] + d)

    road_legs = 0
    for i in range(len(stops) - 1):
        if i in matches and i + 1 in matches:
            road_legs += 1
            start, end = matches[i].m, matches[i + 1].m
            for p, m in zip(road.points, road.cum, strict=True):
                if start < m < end:
                    add(p)
        add(anchors[i + 1])
        stop_m.append(cum[-1])
    legs = len(stops) - 1
    source: Source = "road" if road_legs == legs else "stops" if road_legs == 0 else "mixed"
    return RouteLine(points, stop_m, source, cum)


class LineCache:
    """Built lines kept in memory, least recently used dropped first, so the tracking
    screen's refresh every 30 s doesn't match the stops again."""

    def __init__(self, max_entries: int = CACHE_MAX_LINES) -> None:
        self._max = max_entries
        self._lines: OrderedDict[Hashable, RouteLine] = OrderedDict()

    async def get(self, key: Hashable, build: Callable[[], RouteLine]) -> RouteLine:
        line = self._lines.get(key)
        if line is None:
            # Matching a long route takes a while: off the event loop.
            line = await asyncio.to_thread(build)
        self._lines[key] = line
        self._lines.move_to_end(key)
        while len(self._lines) > self._max:
            self._lines.popitem(last=False)
        return line
