"""How good are the arrival times? Replays past rides from the ride history: `python -m
transit.replay_eta --learn DAY... --test DAY... [--dir PATH] [--share 0.75]`. Run by hand;
it only reads.

For each arrival it stands some minutes before it, with a GPS point some minutes old, and
predicts the time as today's cards would (the bus's delay stays) and with the typical delay
(typical_delay.py, with figures from the learning days only). It also says how many buses
are green, by the rule before green.py and by green.py, and how good their times were. Learn
from days before the tested ones, or the result is too good
(docs/superpowers/specs/2026-12-27-typical-delay-design.md).
"""

import argparse
import csv
import gzip
import random
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import boto3

from transit.green import minutes_until, why_not_green
from transit.history_store import DAYS, DirStore, Manifest, S3Store, Store
from transit.live import Located, TripStop
from transit.reliability import UNAVAILABLE, Report, Run, aggregate, measure_at, usable_figure
from transit.settings import Settings, get_settings
from transit.trip_candidates import TZ, instant
from transit.typical_delay import expected_delays

WAITS_MIN = (5, 10, 20)
GPS_AGES_MIN = (2, 14, 17, 20)
MAX_LINES = 400  # chosen by a hash of the line, so every run takes the same ones
MAX_ARRIVALS = 12_000  # for each wait
MOMENTS = 60_000  # tried for each GPS age
SHOWN_MIN = 20  # the colours are measured on buses shown up to this many minutes away
HOURS = {
    "all hours": range(24),
    "7:00-8:59": range(7, 9),
    "15:00-18:59": range(15, 19),
    "the rest": [h for h in range(24) if h not in (7, 8, 15, 16, 17, 18)],
}


@dataclass
class Row:
    """Seconds between the predicted arrival and the real one; + is a bus that came later."""

    wait_min: int
    gps_age_min: int
    hours: list[int] = field(default_factory=list)  # of the timetable's arrival
    now_s: list[int] = field(default_factory=list)  # by the bus's delay now
    new_s: list[int] = field(default_factory=list)  # with the typical delay


@dataclass(frozen=True)
class Moment:
    """A bus as a rider sees it who looks at any moment, not a set time before it comes."""

    gps_age_min: int
    minutes: int  # shown until it comes
    late_s: int  # the real arrival after the shown one; - is a bus that came earlier
    green_before: bool  # fresh GPS, and a line on time
    green_after: bool  # by green.py


@dataclass(frozen=True)
class _Ride:
    day: date
    line: int
    stops: list[TripStop]
    seen_s: list[int]  # at each stop, seconds on the day


def _rows(store: Store, day: date):
    """(line, stop, [(start_min, seen_s, planned_s)]) of a day's file."""
    data = store.get(f"{DAYS}{day}.json")
    if data is None:
        raise SystemExit(f"no ride history for {day}")
    file = gzip.decompress(store.get(Manifest.read(data).key)).decode()
    for line, code, _, *lists in csv.reader(file.splitlines()):
        yield int(line), int(code), lists


def _buses(lists: list[str]) -> list[tuple[int, int, int]]:
    columns = ([int(v) for v in column[1:-1].split(",") if v] for column in lists)
    return list(zip(*columns, strict=True))


def _rides(store: Store, day: date, wanted) -> list[_Ride]:
    visits: dict[tuple[int, int], dict[int, tuple[int, int]]] = defaultdict(dict)
    for line, code, lists in _rows(store, day):
        if wanted(line):
            for start, seen, planned in _buses(lists):
                visits[line, start].setdefault(code, (start * 60 + planned, start * 60 + seen))
    rides = []
    for (line, _), stops in visits.items():
        calls = sorted((plan, seen, code) for code, (plan, seen) in stops.items())
        seen_s = [seen for _, seen, _ in calls]
        if len(calls) < 3 or any(b <= a for a, b in pairwise(seen_s)):
            continue  # two buses under one start, or stops seen out of order
        places = [TripStop(i, c, 0.0, 0.0, p, p, 0) for i, (p, _, c) in enumerate(calls)]
        rides.append(_Ride(day, line, places, seen_s))
    return rides


def _reports(
    store: Store, days: list[date], wanted, rides: list[_Ride], settings: Settings
) -> dict[int, dict[int, Report]]:
    """line -> stop -> its figures, as ReliabilityService works them out."""
    observed = defaultdict(list)
    most = settings.live_max_delay_minutes * 60
    for day in days:
        midnight = datetime(day.year, day.month, day.day, tzinfo=TZ)
        for line, code, lists in _rows(store, day):
            if wanted(line):
                observed[line, code] += [
                    (midnight + timedelta(seconds=start * 60 + planned), seen - planned)
                    for start, seen, planned in _buses(lists)
                    if abs(seen - planned) <= most
                ]
    run = Run(datetime.combine(max(days), datetime.min.time(), TZ), min(days), max(days))
    window = settings.on_time_window_minutes
    figures = {
        pair: Report("ready", run, aggregate(buses, on_time_window_minutes=window))
        for pair, buses in observed.items()
        if buses
    }
    firsts = Counter((r.line, r.stops[0].code, r.stops[1].code) for r in rides)
    of_line = defaultdict(list)
    for (line, first, second), n in firsts.items():
        of_line[line].append((first, second, n))
    found: dict[int, dict[int, Report]] = defaultdict(dict)
    for line, code in figures:
        measured = measure_at(of_line[line], code)
        if (line, measured) in figures:
            found[line][code] = figures[line, measured]
    return found


def _located(ride: _Ride, at_s: int) -> Located:
    """Where the bus was then, in proportion to the time between two stops."""
    seen = ride.seen_s
    i = max(k for k in range(len(seen) - 1) if seen[k] <= at_s)
    fraction = min(1.0, (at_s - seen[i]) / (seen[i + 1] - seen[i]))
    before, after = ride.stops[i].departure_s, ride.stops[i + 1].arrival_s
    return Located(i, fraction, round(at_s - (before + fraction * (after - before))))


def replay(
    store: Store, learn: list[date], test: list[date], settings: Settings
) -> tuple[list[Row], list[Moment]]:
    lines = {line for day in test for line, _, _ in _rows(store, day)}
    chosen = set(sorted(lines, key=lambda n: (zlib.crc32(str(n).encode()), n))[:MAX_LINES])
    rides = [ride for day in test for ride in _rides(store, day, chosen.__contains__)]
    reports = _reports(store, learn, chosen.__contains__, rides, settings)
    rows = []
    for wait in WAITS_MIN:
        # The same arrivals for every GPS age: the bus had left by the oldest of them.
        earliest = (wait + max(GPS_AGES_MIN)) * 60
        arrivals = [
            (ride, i)
            for ride in rides
            for i in range(1, len(ride.stops) - 1)
            if ride.seen_s[i] - earliest >= ride.seen_s[0]
        ]
        if len(arrivals) > MAX_ARRIVALS:
            arrivals = random.Random(1).sample(arrivals, MAX_ARRIVALS)
        for age in GPS_AGES_MIN:
            row = Row(wait, age)
            for ride, i in arrivals:
                located = _located(ride, ride.seen_s[i] - (wait + age) * 60)
                planned = ride.stops[i].arrival_s
                expected = expected_delays(
                    ride.stops,
                    ride.day,
                    located,
                    [i],
                    reports[ride.line],
                    settings=settings,
                    now=instant(ride.day, ride.seen_s[i] - wait * 60),
                )[i]
                late = ride.seen_s[i] - planned
                row.hours.append(planned // 3600 % 24)
                row.now_s.append(late - located.delay_s)
                row.new_s.append(late - expected)
            rows.append(row)
    return rows, _moments(rides, reports, settings)


def _moments(
    rides: list[_Ride], reports: dict[int, dict[int, Report]], settings: Settings
) -> list[Moment]:
    arrivals = [(ride, i) for ride in rides for i in range(1, len(ride.stops) - 1)]
    pick = random.Random(1)
    found = []
    for age in GPS_AGES_MIN:
        for ride, i in pick.choices(arrivals, k=MOMENTS) if arrivals else []:
            # Up to an hour before the bus came, or just after it: its last GPS was still
            # before the stop, so the app doesn't know that it has passed.
            now_s = ride.seen_s[i] + pick.randint(-3600, age * 60 - 1)
            if now_s - age * 60 < ride.seen_s[0]:
                continue  # not on the road yet
            now, stop = instant(ride.day, now_s), ride.stops[i]
            located = _located(ride, now_s - age * 60)
            of_line = reports[ride.line]
            expected = expected_delays(
                ride.stops, ride.day, located, [i], of_line, settings=settings, now=now
            )[i]
            shown_s = stop.arrival_s + expected
            minutes = minutes_until(instant(ride.day, shown_s), now)
            if shown_s < now_s or minutes > SHOWN_MIN:
                continue  # not listed any more, or not soon
            planned = instant(ride.day, stop.arrival_s)
            report = of_line.get(stop.code, UNAVAILABLE)
            figure = usable_figure(report, planned, settings=settings, now=now)
            on_time, steady = (figure.on_time_pct, figure.steady_pct) if figure else (0, None)
            fresh = age <= settings.gps_fresh_minutes
            found.append(
                Moment(
                    age,
                    minutes,
                    ride.seen_s[i] - shown_s,
                    fresh and on_time >= settings.on_time_pct_green,
                    why_not_green(age, minutes, steady, settings) is None,
                )
            )
    return found


def _shares(errors: list[int]) -> str:
    within = sum(abs(e) <= 300 for e in errors) / len(errors)
    early = sum(e < -120 for e in errors) / len(errors)
    return f"within 5 min {within:4.0%}, over 2 min early {early:4.0%}"


def _greens(moments: list[Moment], green: Callable[[Moment], bool]) -> str:
    """How many buses are green, and how good the time shown for them was."""
    late = [m.late_s for m in moments if green(m)]
    share = f"{len(late) / len(moments):4.0%} of buses"
    return f"{share}, {_shares(late)}" if late else share


def _print_colours(moments: list[Moment], settings: Settings) -> None:
    edge = settings.green_max_minutes - 5
    for age in sorted({m.gps_age_min for m in moments}):
        same = [m for m in moments if m.gps_age_min == age]
        print(f"\nBuses shown up to {SHOWN_MIN} min away, GPS {age} min old: {len(same)}")
        print("  green before:", _greens(same, lambda m: m.green_before))
        print("  green after: ", _greens(same, lambda m: m.green_after))
        weakest = _greens(same, lambda m: m.green_after and m.gps_age_min + m.minutes > edge)
        print(f"  of these, GPS age + minutes over {edge:.0f}:", weakest)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--learn", nargs="+", type=date.fromisoformat, required=True)
    parser.add_argument("--test", nargs="+", type=date.fromisoformat, required=True)
    parser.add_argument("--dir", type=Path, help="read the days from here instead of S3")
    parser.add_argument("--share", type=float, help="eta_typical_loss_share to try")
    args = parser.parse_args(argv)
    settings = get_settings()
    if args.share is not None:
        settings = settings.model_copy(update={"eta_typical_loss_share": args.share})
    if args.dir:
        store: Store = DirStore(args.dir)
    elif settings.history_bucket:
        client = boto3.client("s3", region_name=settings.history_region)
        store = S3Store(settings.history_bucket, client)
    else:
        raise SystemExit("set HISTORY_BUCKET or give --dir")
    rows, moments = replay(store, args.learn, args.test, settings)
    for row in rows:
        print(f"\nBus {row.wait_min} min away, GPS {row.gps_age_min} min old")
        for name, hours in HOURS.items():
            picked = [i for i, h in enumerate(row.hours) if h in hours]
            if picked:
                now = _shares([row.now_s[i] for i in picked])
                new = _shares([row.new_s[i] for i in picked])
                print(f"  {name:12} {len(picked):6} | now: {now} | typical delay: {new}")
    _print_colours(moments, settings)


if __name__ == "__main__":
    main()
