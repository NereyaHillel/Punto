"""The same lines with more time to change (roomier-changes design). Pure: no database, no
clock.

The search takes the first bus that a change can catch, so its changes are as tight as the
timetable allows. Here a route keeps its lines and stops and takes a later bus after each
change, or, for a trip that must arrive by a time, an earlier bus before it.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import date

import numpy as np

from transit.journeys.raptor import Found, Ride

type Room = Callable[[Ride], int]  # seconds a change needs after this bus, besides the walk


def roomier(
    x: Found, runs: dict[date, np.ndarray], room: Room, *, arrive_by: bool, late_s: int = 0
) -> Found | None:
    """The route with at least `room` at every change; None when no bus gives it, or when it
    already has it. `late_s`: how late the first bus is now."""
    rides = _earlier(x, runs, room) if arrive_by else _later(x, runs, room, late_s)
    if rides is None or all(a.trip == b.trip for a, b in zip(rides, x.rides, strict=True)):
        return None
    return replace(
        x,
        rides=rides,
        leave_s=rides[0].board_s - x.access.walk_s,
        arrive_s=rides[-1].alight_s + x.egress.walk_s,
    )


def _running(ride: Ride, runs: dict[date, np.ndarray]) -> list[Ride]:
    """The buses of the ride's line on its date, between the same stops."""
    start = int(ride.trips.flat.p_trip_start[ride.pattern])
    active = runs[ride.service_date][start : start + len(ride.route.trip_ids)]
    return [replace(ride, trip=int(t)) for t in np.flatnonzero(active)]


def _later(x: Found, runs, room: Room, late_s: int) -> tuple[Ride, ...] | None:
    rides, late = [x.rides[0]], late_s
    for walk, ride in zip(x.walks, x.rides[1:], strict=True):
        ready = rides[-1].alight_s + late + walk + room(rides[-1])
        fits = [r for r in _running(ride, runs) if r.board_s >= ready]
        if not fits:
            return None
        rides.append(min(fits, key=lambda r: r.board_s))
        late = 0
    return tuple(rides)


def _earlier(x: Found, runs, room: Room) -> tuple[Ride, ...] | None:
    rides = [x.rides[-1]]
    for walk, ride in zip(reversed(x.walks), reversed(x.rides[:-1]), strict=True):
        board = rides[0].board_s
        fits = [r for r in _running(ride, runs) if r.alight_s + walk + room(r) <= board]
        if not fits:
            return None
        rides.insert(0, max(fits, key=lambda r: r.board_s))
    return tuple(rides)
