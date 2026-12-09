"""The walking rule and the plan request shared by the journey planner (journeys/).

The one-bus planner of step 4 was replaced by trips with changes (transfers designs:
docs/superpowers/specs/2026-12-09-transfers-design.md, 2026-12-09-transfers-chat-design.md).
"""

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from transit.trip_candidates import EARTH_RADIUS_M, Point, TimeType, WalkRule

type Sort = Literal["fastest", "least_walking"]


@dataclass(frozen=True)
class Walk:
    walk_m: int
    walk_min: int


def distance_m(a: Point, b: Point) -> float:
    """Equirectangular distance; the SQL in trip_candidates.py uses the same formula."""
    dlat = math.radians(b.lat - a.lat)
    dlon = math.radians(b.lon - a.lon) * math.cos(math.radians(a.lat))
    return EARTH_RADIUS_M * math.hypot(dlat, dlon)


def walk(distance: float, rule: WalkRule) -> Walk:
    walked = distance * rule.detour_factor
    return Walk(round(walked), math.ceil(walked / (rule.speed_kmh * 1000 / 60)))


@dataclass(frozen=True)
class PlanRequest:
    origin: Point
    destination: Point
    time: datetime  # aware
    time_type: TimeType
    sort: Sort
    walk_radius_m: int
