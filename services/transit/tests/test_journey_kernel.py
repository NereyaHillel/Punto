"""The search on tiny hand-made timetables (no database): walks between rides and
rides that reach the destination in the same round as a walk."""

from datetime import date

import numpy as np

from transit.journeys.raptor import Access, search
from transit.journeys.timetable import (
    AllTrips,
    LineInfo,
    Network,
    Pattern,
    StopInfo,
    _flatten,
)

DAY = date(2026, 12, 7)
H8 = 8 * 3600


def tiny(n_stops: int, lines: list[tuple[list[int], list[list[int]]]], walks: dict) -> tuple:
    """`lines`: (stops, trips as times at those stops); `walks`: {(a, b): seconds}, both ways."""
    stops = [StopInfo(100 + i, f"s{i}", None, 32.0 + i * 0.001, 34.8) for i in range(n_stops)]
    paths: list[list[tuple[int, int]]] = [[] for _ in range(n_stops)]
    for (a, b), w in walks.items():
        paths[a].append((b, w))
        paths[b].append((a, w))
    fp_start = np.zeros(n_stops + 1, dtype=np.int64)
    fp_start[1:] = np.cumsum([len(p) for p in paths])
    network = Network(
        stops,
        paths,
        np.array([s.lat for s in stops]),
        np.array([s.lon for s in stops]),
        {s.code: [i] for i, s in enumerate(stops)},
        {i: i for i in range(n_stops)},
        fp_start,
        np.array([o for p in paths for o, _ in p], dtype=np.int32),
        np.array([w for p in paths for _, w in p], dtype=np.int32),
        np.array([w for p in paths for _, w in p], dtype=np.int32),  # metres: unused here
    )
    patterns, services = [], []
    for i, (on, times) in enumerate(lines):
        t = np.array(times, dtype=np.int32)
        patterns.append(
            Pattern(
                LineInfo(i, 1, f"L{i}"),
                np.array(on, dtype=np.int32),
                np.ones(len(on), dtype=bool),
                np.ones(len(on), dtype=bool),
                [f"L{i}-{k}" for k in range(len(times))],
                ["" for _ in times],
                t,
                t,
            )
        )
        services.append(np.ones(len(times), dtype=np.int32))
    flat, viewed = _flatten(patterns, services, n_stops)
    calendar = {1: ((True,) * 7, date(2026, 1, 1), date(2027, 1, 1))}
    return network, AllTrips(viewed, services, calendar, flat)


def run(network, trips, origin: int, destination: int, t0: int):
    return search(
        network,
        trips,
        [(DAY, 0)],
        access=[Access(origin, 0)],
        egress=[Access(destination, 0)],
        t0_s=t0,
        t1_s=t0 + 3600,
        time_type="depart_at",
        max_buses=3,
        min_slack_s=0,
    )


def test_one_walk_between_rides_never_two():
    # L0 reaches 1 at 08:10, L1 reaches 2 at 08:15. Walking 1 -> 2 (2 min) beats L1, and
    # 2 -> 3 (2 min) leads to L2. There is no walk 1 -> 3: L0 then L2 would need two walks.
    network, trips = tiny(
        5,
        [
            ([0, 1], [[H8, H8 + 600]]),
            ([0, 2], [[H8, H8 + 900]]),
            ([3, 4], [[H8 + 1800, H8 + 2400]]),
        ],
        {(1, 2): 120, (2, 3): 120},
    )
    found = run(network, trips, 0, 4, H8 - 60)
    assert found
    for f in found:
        for i, w in enumerate(f.walks):
            a, b = f.rides[i].alight_stop, f.rides[i + 1].board_stop
            assert w == (0 if a == b else dict(network.footpaths[a])[b])
    assert {tuple(r.line.short_name for r in f.rides) for f in found} == {("L1", "L2")}


def test_a_ride_to_the_destination_beats_a_walk_there():
    # L0 reaches 1 at 08:00 (no way off there), a walk gets to 2 at 08:05, L1 reaches 2 at
    # 08:07: the rider can't end a trip on foot between stops, so L1 is the journey.
    network, trips = tiny(
        3,
        [([0, 1], [[H8 - 600, H8]]), ([0, 2], [[H8 - 300, H8 + 420]])],
        {(1, 2): 300},
    )
    found = run(network, trips, 0, 2, H8 - 900)
    assert [tuple(r.line.short_name for r in f.rides) for f in found] == [("L1",)]


def test_a_ride_to_the_destination_after_an_earlier_round_walk():
    # Round 1: L0 to 1 at 08:00 and a walk on to 2 at 08:05. Round 2: L2 (from 1) reaches
    # 2 at 08:07. Ending at 2 needs a ride, so L0 -> L2 must still be found.
    network, trips = tiny(
        3,
        [([0, 1], [[H8 - 600, H8]]), ([1, 2], [[H8 + 60, H8 + 420]])],
        {(1, 2): 300},
    )
    found = run(network, trips, 0, 2, H8 - 900)
    assert ("L0", "L1") in {tuple(r.line.short_name for r in f.rides) for f in found}


def test_no_ends_no_search():
    network, trips = tiny(2, [([0, 1], [[H8, H8 + 60]])], {})
    assert (
        search(
            network,
            trips,
            [(DAY, 0)],
            access=[],
            egress=[Access(1, 0)],
            t0_s=H8,
            t1_s=H8 + 60,
            time_type="depart_at",
            max_buses=1,
            min_slack_s=0,
        )
        == []
    )


def test_the_window_ends_after_the_last_bus_found():
    # One bus at 08:00 in a 07:00-08:00 window: after it, the next search would start
    # after the window, so the search stops.
    network, trips = tiny(2, [([0, 1], [[H8, H8 + 600]])], {})
    found = search(
        network,
        trips,
        [(DAY, 0)],
        access=[Access(0, 0)],
        egress=[Access(1, 0)],
        t0_s=H8 - 3600,
        t1_s=H8,
        time_type="depart_at",
        max_buses=1,
        min_slack_s=0,
    )
    assert [f.leave_s for f in found] == [H8]


def test_arrive_by_gets_off_at_the_first_stop_that_will_do():
    # Both 1 and 2 are near the destination; the bus reaches 1 first. Searching backwards,
    # the same bus is "boarded" at 2, then again at 1: the rider gets off at 1.
    network, trips = tiny(3, [([0, 1, 2], [[H8, H8 + 600, H8 + 1200]])], {})
    found = search(
        network,
        trips,
        [(DAY, 0)],
        access=[Access(0, 0)],
        egress=[Access(1, 0), Access(2, 0)],
        t0_s=H8,
        t1_s=H8 + 1800,
        time_type="arrive_by",
        max_buses=1,
        min_slack_s=0,
    )
    assert found and found[0].rides[0].alight_stop == 1


def test_the_compiled_search_gives_the_same_answers():
    """Tests run the search as plain Python (conftest: coverage); here it runs compiled,
    in another process, on the same tiny timetable."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    script = (
        "from test_journey_kernel import tiny, run, H8\n"
        "network, trips = tiny(5, [([0, 1], [[H8, H8 + 600]]), ([0, 2], [[H8, H8 + 900]]),"
        " ([3, 4], [[H8 + 1800, H8 + 2400]])], {(1, 2): 120, (2, 3): 120})\n"
        "found = run(network, trips, 0, 4, H8 - 60)\n"
        "print(sorted((f.leave_s, f.arrive_s, f.walks) for f in found))\n"
    )
    env = {**os.environ, "NUMBA_DISABLE_JIT": "0"}
    here = Path(__file__).parent
    out = subprocess.run(
        [sys.executable, "-c", script],
        cwd=here,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert out.returncode == 0, out.stderr
    network, trips = tiny(
        5,
        [
            ([0, 1], [[H8, H8 + 600]]),
            ([0, 2], [[H8, H8 + 900]]),
            ([3, 4], [[H8 + 1800, H8 + 2400]]),
        ],
        {(1, 2): 120, (2, 3): 120},
    )
    expected = sorted((f.leave_s, f.arrive_s, f.walks) for f in run(network, trips, 0, 4, H8 - 60))
    assert out.stdout.strip() == str(expected)


def test_no_stops_no_walks():
    from transit.journeys.timetable import _footpaths
    from transit.settings import Settings

    assert _footpaths(np.array([]), np.array([]), Settings(_env_file=None)) == []
