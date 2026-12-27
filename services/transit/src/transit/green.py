"""When a live bus's time can be counted on (green), and if not, why
(docs/superpowers/specs/2026-12-27-green-means-our-time-is-right-design.md).

A stop's bus list and a route's first bus both ask here, so they agree about a bus.
"""

import math
from datetime import datetime
from typing import Literal

from transit.settings import Settings

type NotGreen = Literal["first_bus_gps", "no_history", "line_varies", "bus_far"]


def minutes_until(eta: datetime, now: datetime) -> int:
    """The minutes a rider is shown: rounded up, and none for a bus that is due."""
    return max(0, math.ceil((eta - now).total_seconds() / 60))


def why_not_green(
    gps_age_min: float | None, minutes: int, steady_pct: float | None, settings: Settings
) -> NotGreen | None:
    """None: green. The older the position and the longer the way that is left, the more
    often the time we show is wrong; both count the same."""
    if steady_pct is None:
        return "no_history"
    if steady_pct < settings.steady_pct_green:
        return "line_varies"
    if gps_age_min is None or gps_age_min > settings.gps_stale_minutes:
        return "first_bus_gps"
    if gps_age_min + minutes > settings.green_max_minutes:
        # Name the bigger cause: a bus 2 minutes away, seen 19 minutes ago, isn't far.
        return "bus_far" if minutes > gps_age_min else "first_bus_gps"
    return None
