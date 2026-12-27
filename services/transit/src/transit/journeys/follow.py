"""Following a whole trip with changes (trip screen design §1): step 7's tracking for
each bus, cut to the rider's stops, which bus is current, and the journey check for the
colour, judged by what is still ahead of the rider. No new matching or rules: tracking
alone moves the buses, the check's rules alone colour."""

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncEngine

from transit.journeys.check import JourneyState, LegRef, check_journey, judge_ahead
from transit.reliability import ReliabilityService
from transit.route_line import LineCache
from transit.settings import Settings
from transit.stride import StrideClient
from transit.tracking import Tracking, TrackStop, tracking

type LegState = Literal["done", "riding", "waiting"]
type Role = Literal["board", "alight", "between"]


@dataclass(frozen=True)
class FollowedLeg:
    ref: LegRef
    tracking: Tracking
    stops: list[TrackStop]  # board_index .. alight_index of the trip
    state: LegState
    bus_after: int  # index in `stops` the bus has just passed; -1 before boarding
    stops_to_go: int | None  # the current leg only: stops left until getting off


@dataclass(frozen=True)
class Missed:
    """Why the trip as planned can't be made any more: the first bus left before the
    rider started, or a change still ahead has no time left."""

    kind: Literal["first_bus", "change"]
    fallback_min: int | None  # the change's next bus of the next line, minutes after


@dataclass(frozen=True)
class Followed:
    current_leg: int | None  # None: arrived
    legs: list[FollowedLeg]
    check: JourneyState
    missed: Missed | None


def role(i: int, count: int) -> Role:
    return "board" if i == 0 else "alight" if i == count - 1 else "between"


async def follow_journey(
    store,
    engine: AsyncEngine,
    stride: StrideClient,
    reliability: ReliabilityService,
    lines: LineCache,
    refs: list[LegRef],
    *,
    started_at: datetime | None,
    now: datetime,
    settings: Settings,
) -> Followed:
    """The check validates the legs (404 / 422) and resolves each stop's index on its
    trip; the buses are tracked at the same time."""
    check, *tracked = await asyncio.gather(
        check_journey(store, engine, stride, reliability, refs, now=now, settings=settings),
        *(
            tracking(
                engine,
                stride,
                lines,
                reliability,
                trip_id=ref.trip_id,
                service_date=ref.service_date,
                now=now,
                settings=settings,
            )
            for ref in refs
        ),
    )
    cut: list[list[TrackStop]] = [
        t.stops[leg.board_index : leg.alight_index + 1]
        for t, leg in zip(tracked, check.option.journey.legs, strict=True)
    ]
    current = next((i for i, stops in enumerate(cut) if not stops[-1].passed), None)
    legs = []
    for i, (ref, t, stops) in enumerate(zip(refs, tracked, cut, strict=True)):
        bus_after = max((j for j, s in enumerate(stops) if s.passed), default=-1)
        if current is None or i < current:
            state: LegState = "done"
        elif i == current and bus_after >= 0:
            state = "riding"
        else:
            state = "waiting"
        to_go = len(stops) - 1 - bus_after if i == current else None
        legs.append(FollowedLeg(ref, t, stops, state, bus_after, to_go))
    missed = _missed(check, current, legs, started_at or now, settings)
    if missed and missed.kind == "first_bus":
        # The rider isn't on the first bus: never draw them on it.
        legs[0] = replace(legs[0], state="waiting", bus_after=-1, stops_to_go=None)
    if current is not None and not (missed and missed.kind == "first_bus"):
        riding = legs[current].state == "riding"
        option = judge_ahead(check, current, riding=riding, settings=settings, now=now)
        check = replace(check, option=option)
    return Followed(current, legs, check, missed)


def _missed(
    check: JourneyState,
    current: int | None,
    legs: list[FollowedLeg],
    started: datetime,
    settings: Settings,
) -> Missed | None:
    """The check's `catchable` turns false once the first bus passes its stop, which is
    also what happens when the rider is on it: only a bus that left before the rider
    started (by GPS) was missed. Changes already made don't count."""
    if current is None:
        return None
    first = check.legs[0]
    grace = timedelta(minutes=settings.follow_start_grace_minutes)
    if current == 0 and first.passed == "yes" and first.passed_at < started - grace:
        return Missed("first_bus", None)
    # No GPS for it: the timetable (shifted by any known delay) says it left before the start.
    board = legs[0].stops[0]
    if (
        current == 0
        and first.passed != "yes"
        and board.passed
        and board.expected_at < started - grace
    ):
        return Missed("first_bus", None)
    connections = check.option.journey.connections
    broken = next((c for c in connections[current:] if c.slack_min < 0), None)
    return Missed("change", broken.fallback_min) if broken else None
