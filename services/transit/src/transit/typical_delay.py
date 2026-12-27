"""How late a bus will be at a stop: its delay now, plus most of what its line usually
loses between the bus and the stop at that hour
(docs/superpowers/specs/2026-12-27-typical-delay-design.md).

Cards, plans, the live check and the trip screen all ask here, so they agree about a bus.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

from transit.reliability import WHOLE_DAY, ReliabilityService, Report, day_type_of, fresh
from transit.settings import Settings
from transit.trip_candidates import TZ, instant

if TYPE_CHECKING:  # live.py uses this module
    from transit.live import Located, TripStop


def _around(stops: list[TripStop], located: Located) -> tuple[int, int]:
    """The stops on either side of the bus."""
    return located.segment, min(located.segment + 1, len(stops) - 1)


def stops_needed(stops: list[TripStop], located: Located, targets: Iterable[int]) -> set[int]:
    """Sign codes whose figures `expected_delays` reads: the targets, and the stops on
    either side of the bus."""
    return {stops[i].code for i in (*_around(stops, located), *targets)}


def _medians(
    stops: list[TripStop],
    service_date: date,
    index: int,
    reports: dict[int, Report],
    *,
    settings: Settings,
    now: datetime,
) -> tuple[int | None, int | None]:
    """The line's median delay at a stop: (in its hour, over the whole day type)."""
    code = stops[index].code
    report = reports.get(code)
    if report is None or not fresh(report, settings=settings, now=now):
        return None, None
    if any(s.code == code for s in stops[:index]):
        return None, None  # the history holds a bus's first visit to a stop only
    planned = instant(service_date, stops[index].departure_s).astimezone(TZ)
    day_type = day_type_of(planned.date())
    found = {
        c.hour: c.median_delay_s
        for c in report.cells
        if c.day_type == day_type and c.n_buses >= settings.reliability_min_buses
    }
    return found.get(planned.hour), found.get(WHOLE_DAY)


def expected_delays(
    stops: list[TripStop],
    service_date: date,
    located: Located,
    targets: Iterable[int],
    reports: dict[int, Report],
    *,
    settings: Settings,
    now: datetime,
) -> dict[int, int]:
    """Seconds late at each target (an index in `stops`). Without usable figures, and at
    stops the bus has left, that is its delay now."""

    def medians(index: int) -> tuple[int | None, int | None]:
        return _medians(stops, service_date, index, reports, settings=settings, now=now)

    before, after = (medians(i) for i in _around(stops, located))
    found = {}
    for target in targets:
        found[target] = located.delay_s
        if target <= located.segment and not located.at_terminal:
            continue
        # By the hour if all three stops can, else all by the whole day: an hour is never
        # compared with a day.
        for a, b, there in zip(before, after, medians(target), strict=True):
            if a is None or b is None or there is None:
                continue
            here = a + located.fraction * (b - a)
            loss = settings.eta_typical_loss_share * (there - here)
            found[target] = round(located.delay_s + loss)
            if located.at_terminal:  # when it will leave isn't known: never expect it early
                found[target] = max(0, found[target])
            break
    return found


@dataclass(frozen=True)
class OnTheRoad:
    """A live bus, and the stops of its trip that are asked about."""

    line_ref: int
    stops: list[TripStop]
    service_date: date
    located: Located
    targets: Iterable[int]


async def delays_for[K](
    reliability: ReliabilityService, buses: dict[K, OnTheRoad], *, settings: Settings, now: datetime
) -> dict[K, dict[int, int]]:
    """`expected_delays` of each bus, with all their figures read in one go."""
    if not buses:
        return {}
    reports = await reliability.reports(
        sorted(
            {
                (bus.line_ref, code)
                for bus in buses.values()
                for code in stops_needed(bus.stops, bus.located, bus.targets)
            }
        )
    )
    of_line: dict[int, dict[int, Report]] = defaultdict(dict)
    for (line_ref, code), report in reports.items():
        of_line[line_ref][code] = report
    return {
        key: expected_delays(
            bus.stops,
            bus.service_date,
            bus.located,
            bus.targets,
            of_line[bus.line_ref],
            settings=settings,
            now=now,
        )
        for key, bus in buses.items()
    }


async def delays_at(
    reliability: ReliabilityService, bus: OnTheRoad, *, settings: Settings, now: datetime
) -> dict[int, int]:
    """`delays_for` of one bus."""
    return (await delays_for(reliability, {0: bus}, settings=settings, now=now))[0]
