"""The same buses with less walking (closer-stops design). Pure: no database, no clock.

The search boards a bus at the last stop the rider can reach ("less riding") and never
compares the walks. Here each route it found keeps its buses and gets the stops with the
least walking: where the rider starts and ends, then at each change.
"""

from dataclasses import dataclass, replace

import numpy as np

from transit.journeys.raptor import Access, Found, Ride
from transit.journeys.timetable import Network, change_walk
from transit.planner import Walk
from transit.settings import Settings


@dataclass(frozen=True)
class Reach:
    """What the rider can still make, in seconds after the request date's midnight."""

    leave_from_s: int
    arrive_by_s: int | None = None


def closer_stops(
    founds: list[Found],
    network: Network,
    *,
    access: dict[int, Walk],
    egress: dict[int, Walk],
    reach: Reach,
    settings: Settings,
) -> list[Found]:
    """The routes in the same order, each on its own buses. `access` / `egress`: the walk
    to every first stop, and from every last one, that the planner allows."""
    changes = _Changes(network, settings)
    return [changes.closer(_closer_ends(x, access, egress, reach, settings)) for x in founds]


def _where(stops: np.ndarray, allowed: np.ndarray, walks: dict[int, Walk]) -> list[int]:
    """Positions where the bus lets people on (or off) at a stop the rider may walk to."""
    return [i for i, s in enumerate(stops.tolist()) if s in walks and allowed[i]]


def _closer_ends(
    x: Found, access: dict[int, Walk], egress: dict[int, Walk], reach: Reach, settings: Settings
) -> Found:
    """The first and the last stop, together: both share the extra minutes."""
    first, last = x.rides[0], x.rides[-1]
    longest = x.arrive_s - x.leave_s + settings.closer_stop_max_extra_minutes * 60
    leave_from = min(reach.leave_from_s, x.leave_s)
    arrive_by = None if reach.arrive_by_s is None else max(reach.arrive_by_s, x.arrive_s)
    saving = settings.closer_stop_min_saving_m
    here, there = access[first.board_stop].walk_m, egress[last.alight_stop].walk_m

    # (position, metres, when the rider leaves or arrives); the current stop comes first,
    # so it stays when nothing is better.
    boards = [(first.board_pos, here, x.leave_s)]
    for i in _where(first.route.stops, first.route.pickup, access):
        w = access[int(first.route.stops[i])]
        leave = int(first.route.dep[first.trip, i]) + first.offset_s - w.walk_min * 60
        if here - w.walk_m >= saving and leave >= leave_from:
            boards.append((i, w.walk_m, leave))
    alights = [(last.alight_pos, there, x.arrive_s)]
    for i in _where(last.route.stops, last.route.dropoff, egress):
        w = egress[int(last.route.stops[i])]
        arrive = int(last.route.arr[last.trip, i]) + last.offset_s + w.walk_min * 60
        if there - w.walk_m >= saving and (arrive_by is None or arrive <= arrive_by):
            alights.append((i, w.walk_m, arrive))

    one_bus = len(x.rides) == 1
    fits = [
        (b, a)
        for b in boards
        for a in alights
        if (b[0] < a[0] if one_bus else b[0] < first.alight_pos and last.board_pos < a[0])
        and a[2] - b[2] <= longest
    ]
    b, a = min(fits, key=lambda f: (f[0][1] + f[1][1], f[1][2] - f[0][2]))
    if (b[0], a[0]) == (first.board_pos, last.alight_pos):
        return x
    rides = list(x.rides)
    rides[0] = replace(rides[0], board_pos=b[0])
    rides[-1] = replace(rides[-1], alight_pos=a[0])
    start, end = rides[0].board_stop, rides[-1].alight_stop
    return Found(
        Access(start, access[start].walk_min * 60),
        tuple(rides),
        x.walks,
        Access(end, egress[end].walk_min * 60),
        b[2],
        a[2],
    )


class _Changes:
    """The stops of each change, for all the routes of one plan."""

    def __init__(self, network: Network, settings: Settings) -> None:
        self._network = network
        self._settings = settings
        # Many routes change between the same two lines: their pairs of stops, once.
        self._pairs: dict[tuple[int, int], list[tuple[int, int, int, int]]] = {}

    def closer(self, x: Found) -> Found:
        rides, walks = list(x.rides), list(x.walks)
        for i in range(len(walks)):
            better = self._best(rides[i], rides[i + 1], walks[i])
            if better:
                alight, board, walks[i] = better
                rides[i] = replace(rides[i], alight_pos=alight)
                rides[i + 1] = replace(rides[i + 1], board_pos=board)
        if tuple(rides) == x.rides:
            return x
        return replace(x, rides=tuple(rides), walks=tuple(walks))

    def _best(self, off: Ride, on: Ride, walk_s: int) -> tuple[int, int, int] | None:
        """(where to get off, where to board, walk seconds) with the least walking and never
        less time to spare; None when the change is best as it is."""
        now = change_walk(self._network, off.alight_stop, on.board_stop, self._settings).walk_m
        most = now - self._settings.closer_stop_min_saving_m
        if most < 0:
            return None
        spare = on.board_s - off.alight_s - walk_s
        arr, dep = off.route.arr[off.trip], on.route.dep[on.trip]
        between = on.offset_s - off.offset_s
        best, chosen = None, None
        for alight, board, metres, seconds in self._between(off, on):
            if metres > most or alight <= off.board_pos or board >= on.alight_pos:
                continue
            left = int(dep[board]) - int(arr[alight]) + between - seconds
            if left >= spare and (best is None or (metres, -left) < best):
                best, chosen = (metres, -left), (alight, board, seconds)
        return chosen

    def _between(self, off: Ride, on: Ride) -> list[tuple[int, int, int, int]]:
        """Every (position off, position on, metres, seconds) at one stop, or at two that the
        planner lets the rider walk between."""
        key = (off.pattern, on.pattern)
        if key not in self._pairs:
            self._pairs[key] = self._find(off, on)
        return self._pairs[key]

    def _find(self, off: Ride, on: Ride) -> list[tuple[int, int, int, int]]:
        net = self._network
        boards: dict[int, list[int]] = {}
        for i, s in enumerate(on.route.stops.tolist()):
            if on.route.pickup[i]:
                boards.setdefault(s, []).append(i)
        pairs = []
        for i, s in enumerate(off.route.stops.tolist()):
            if not off.route.dropoff[i]:
                continue
            pairs += [(i, j, 0, 0) for j in boards.get(s, ())]
            a, b = int(net.fp_start[s]), int(net.fp_start[s + 1])
            for e, other in enumerate(net.fp_to[a:b].tolist(), a):
                for j in boards.get(other, ()):
                    pairs.append((i, j, int(net.fp_dist[e]), int(net.fp_walk[e])))
        return pairs
