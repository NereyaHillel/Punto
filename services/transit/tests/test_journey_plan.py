"""The store and the plan (transfers design §2-§6) on the journeys fixture."""

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from conftest import QuietStride
from history_helpers import figure_days, write_history
from test_reliability_service import history_reads

from transit.journeys import plan as plan_module
from transit.journeys.choose import LegCall
from transit.journeys.plan import plan_journeys
from transit.journeys.store import JourneyStore
from transit.planner import PlanRequest, distance_m, walk
from transit.problems import Problem
from transit.reliability import UNAVAILABLE, ReliabilityService
from transit.settings import Settings
from transit.trip_candidates import TZ, Live, Point, WalkRule

pytestmark = pytest.mark.anyio

MON, SAT = date(2026, 12, 7), date(2026, 12, 12)
ORIGIN, D = Point(32.0, 34.8), Point(32.1, 34.8)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def at(day: date, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return datetime(day.year, day.month, day.day, int(h), int(m), tzinfo=TZ)


@pytest.fixture
async def store(journeys_engine, journeys_settings):
    s = JourneyStore(journeys_engine, journeys_settings)
    await s.build_now(MON)
    return s


def request(time: datetime, origin=ORIGIN, destination=D, **kw) -> PlanRequest:
    return PlanRequest(
        origin=origin,
        destination=destination,
        time=time,
        time_type=kw.get("time_type", "depart_at"),
        sort=kw.get("sort", "fastest"),
        walk_radius_m=kw.get("walk_radius_m", 500),
    )


async def plan(store, engine, settings, req, now, stride=None):
    return await plan_journeys(
        store,
        engine,
        req,
        settings=settings,
        now=now,
        stride=stride or QuietStride(),
        reliability=ReliabilityService(engine, settings),
    )


def lines(option) -> tuple[str, ...]:
    return tuple(leg.line.short_name for leg in option.journey.legs)


# --- store ---------------------------------------------------------------------------------


async def test_not_ready_is_unavailable(journeys_engine, journeys_settings):
    empty = JourneyStore(journeys_engine, journeys_settings)
    with pytest.raises(Problem) as err:
        await plan(
            empty, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
        )
    assert err.value.code == "UNAVAILABLE"


async def test_builds_yesterday_to_horizon(store):
    assert sorted(store.snapshot().runs) == [MON + timedelta(days=k) for k in range(-1, 8)]


async def test_new_day_drops_oldest(store):
    before = store.snapshot()
    store.roll(MON + timedelta(days=1))
    after = store.snapshot()
    assert MON - timedelta(days=1) not in after.runs and MON + timedelta(days=8) in after.runs
    assert after.trips is before.trips  # the same trips: only the dates moved on


async def test_reload_swaps_atomically(store, journeys_db, tmp_path):
    from gtfs_helpers import make_feed

    from transit.timetable import load

    held = store.snapshot()
    load(journeys_db, make_feed(tmp_path), today=MON, allow_shrink=True)  # the tiny feed now
    await store.refresh(MON)
    assert store.snapshot() is not held
    assert held.loaded_at != store.snapshot().loaded_at
    assert any(p.line.short_name == "21" for p in held.trips.patterns)  # the held one is intact
    assert not any(p.line.short_name == "21" for p in store.snapshot().trips.patterns)


async def test_refresh_without_change_keeps_the_snapshot(store):
    held = store.snapshot()
    await store.refresh(MON)
    assert store.snapshot() is held


# --- plan ----------------------------------------------------------------------------------


async def test_plan_offers_direct_and_changes(store, journeys_engine, journeys_settings):
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
    )
    assert {("10",), ("21", "22")} <= {lines(o) for o in got.options}
    assert len(got.options) <= journeys_settings.max_options
    assert got.empty_reason is None and not got.walk_suggested
    for o in got.options:
        assert o.trust in ("green", "orange", "red")
        assert len(o.risks) == len(o.journey.connections)
    assert all(o.journey.leave_at >= at(MON, "07:45") - timedelta(minutes=5) for o in got.options)


async def test_no_history_is_orange_with_a_reason(store, journeys_engine, journeys_settings):
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
    )
    change = next(o for o in got.options if lines(o) == ("21", "22"))
    assert change.trust == "orange"
    assert change.reason.kind in ("change_risk", "no_history")


def write_figures(db_url, *pairs, delays) -> None:
    """40 buses of each (line, stop code), planned there last Sunday at 08:20."""
    for revision, pair in enumerate(pairs, 1):
        days = figure_days(pair, MON - timedelta(days=1), 480, 1200, delays, MON - timedelta(1))
        write_history(db_url, days, imported_at=at(MON, "06:00"), revision=revision)


async def test_trust_uses_the_history(store, journeys_engine, journeys_settings, journeys_db):
    # Line 21 at X1 (40010): usually 2 min late, 10 min on a bad day; the change has 5 min.
    write_figures(journeys_db, (1021, 40010), delays=[120] * 32 + [600] * 8)
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
    )
    change = next(o for o in got.options if lines(o) == ("21", "22"))
    assert change.risks == (("tight", "history"),)
    assert change.trust == "orange"
    assert change.reason.kind == "change_risk" and change.reason.delay_min == 10


async def test_plan_can_be_green_without_opening_a_card(
    store, journeys_engine, journeys_settings, journeys_db, monkeypatch
):
    def on_the_road(candidates):
        return [
            replace(c, live=Live(0, 2)) if c.trip_id == "T10a" else c for c in candidates
        ], set()

    write_figures(journeys_db, (1010, 40002), delays=[60] * 40)  # its second stop
    monkeypatch.setattr(plan_module, "with_live", _fake_live(on_the_road))
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:55")), at(MON, "07:55")
    )
    assert next(o for o in got.options if lines(o) == ("10",)).trust == "green"


async def test_plan_reads_all_figures_in_one_query(
    store, journeys_engine, journeys_settings, journeys_db
):
    write_figures(journeys_db, (1010, 40002), delays=[60] * 40)  # its second stop
    with history_reads(journeys_engine) as reads:
        got = await plan(
            store, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
        )
    assert len(got.options) > 1 and len(reads) == 1


async def test_slower_than_walking_is_offered(store, journeys_engine, journeys_db):
    fast_walker = Settings(_env_file=None, database_url=journeys_db, walk_speed_kmh=100)
    got = await plan(
        store, journeys_engine, fast_walker, request(at(MON, "07:45")), at(MON, "07:30")
    )
    assert got.options and got.empty_reason is None
    assert all(o.journey.slower_than_walking for o in got.options)
    assert got.walk_suggested


async def test_walk_suggested(store, journeys_engine, journeys_settings):
    near = Point(32.0054, 34.8)  # 600 m: 780 m walked at 5 km/h = 10 min
    got = await plan(
        store,
        journeys_engine,
        journeys_settings,
        request(at(MON, "07:45"), destination=near),
        at(MON, "07:30"),
    )
    assert got.walk_suggested and got.walk_direct.walk_min == 10


async def test_same_point(store, journeys_engine, journeys_settings):
    got = await plan(
        store,
        journeys_engine,
        journeys_settings,
        request(at(MON, "07:45"), destination=ORIGIN),
        at(MON, "07:30"),
    )
    assert got.walk_suggested
    for o in got.options:
        assert all(leg.board.stop.code != leg.alight.stop.code for leg in o.journey.legs)


async def test_saturday_no_service_next_departure(store, journeys_engine, journeys_settings):
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(SAT, "10:00")), at(SAT, "09:30")
    )
    assert got.options == [] and got.empty_reason == "no_service"
    nxt = got.next_departure.journey
    assert nxt.leave_at.date() == SAT + timedelta(days=1) and nxt.leave_at >= at(SAT, "10:00")


async def test_no_route(store, journeys_engine, journeys_settings):
    by_z2 = Point(32.076, 34.8)  # only Z2 is near: a first stop, where no bus lets anyone off
    got = await plan(
        store,
        journeys_engine,
        journeys_settings,
        request(at(MON, "07:45"), destination=by_z2),
        at(MON, "07:30"),
    )
    assert got.empty_reason == "no_route" and got.next_departure is None


async def test_no_stops_near_destination(store, journeys_engine, journeys_settings):
    nowhere = Point(32.05, 34.9)
    got = await plan(
        store,
        journeys_engine,
        journeys_settings,
        request(at(MON, "07:45"), destination=nowhere),
        at(MON, "07:30"),
    )
    assert got.empty_reason == "no_stops_near_destination"


def _fake_live(change):
    async def fake(engine, stride, reliability, candidates, *, chosen, missed, settings, now):
        await stride.live_positions_within({c.line_ref for c in chosen}, 1)
        return change(candidates)

    return fake


async def test_routes_on_one_bus_keep_their_own_stops(
    store, journeys_engine, journeys_settings, monkeypatch
):
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
    )
    one = next(o.journey for o in got.options if lines(o) == ("10",))
    off = one.legs[0].alight
    earlier = LegCall(
        replace(off.stop, code=1),
        off.time - timedelta(minutes=7),
        off.scheduled_time - timedelta(minutes=7),
    )
    other = replace(one, legs=(replace(one.legs[0], alight=earlier),))

    def a_minute_late(candidates):
        return [
            replace(c, board_s=c.board_s + 60, alight_s=c.alight_s + 60, live=Live(60, 2))
            for c in candidates
        ], set()

    monkeypatch.setattr(plan_module, "with_live", _fake_live(a_minute_late))
    kept, _ = await plan_module._live_first_bus(
        None, QuietStride(), None, [one, other], [one], [], settings=journeys_settings, now=None
    )
    late = [x.legs[0].alight.time for x in kept]
    assert late == [off.time + timedelta(minutes=1), earlier.time + timedelta(minutes=1)]


async def test_first_bus_gone_is_replaced(store, journeys_engine, journeys_settings, monkeypatch):
    def gone(candidates):
        return [c for c in candidates if c.trip_id != "T21a"], {("T21a", MON)}

    monkeypatch.setattr(plan_module, "with_live", _fake_live(gone))
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
    )
    assert all(o.journey.legs[0].trip_id != "T21a" for o in got.options)


async def test_late_first_bus_breaks_change(store, journeys_engine, journeys_settings, monkeypatch):
    def late(candidates):
        return [
            replace(c, board_s=c.board_s + 360, alight_s=c.alight_s + 360, live=Live(360, 2))
            if c.trip_id == "T21a"
            else c
            for c in candidates
        ], set()

    monkeypatch.setattr(plan_module, "with_live", _fake_live(late))
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
    )
    assert ("21", "22") not in {lines(o) for o in got.options}  # 5 min slack - 6 min late


async def test_live_first_bus_counts(store, journeys_engine, journeys_settings, monkeypatch):
    def early(candidates):
        return [
            replace(c, live=Live(0, 2)) if c.trip_id == "T10a" else c for c in candidates
        ], set()

    monkeypatch.setattr(plan_module, "with_live", _fake_live(early))
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:45")), at(MON, "07:30")
    )
    direct = next(o for o in got.options if lines(o) == ("10",))
    assert direct.journey.legs[0].live == Live(0, 2)
    assert direct.reason is None or direct.reason.kind != "first_bus_gps"


async def test_stride_down_is_never_red(store, journeys_engine, journeys_settings):
    class Down:
        async def live_positions_within(self, line_refs, seconds):
            return {}  # no line answered

    now = at(MON, "07:30")
    got = await plan(
        store, journeys_engine, journeys_settings, request(at(MON, "07:45")), now, Down()
    )
    assert all(o.trust != "red" for o in got.options)
    direct = next(o for o in got.options if lines(o) == ("10",))
    assert (direct.trust, direct.reason.kind) == ("orange", "live_unavailable")


async def test_unasked_first_bus_is_never_missing(journeys_settings):
    from transit.journeys.choose import Journey, Leg, LegCall
    from transit.journeys.plan import judge, pairs_of
    from transit.journeys.timetable import LineInfo
    from transit.planner import Walk
    from transit.trip_candidates import StopPoint

    stop = StopPoint(40001, "", None, 32.0, 34.8)
    started = at(MON, "06:00")  # a long trip, boarded far along it
    leg = Leg(
        LineInfo(1010, 3, "10"),
        "",
        "T10a",
        MON,
        LegCall(stop, at(MON, "08:10"), at(MON, "08:10")),
        LegCall(stop, at(MON, "08:50"), at(MON, "08:50")),
        started,
    )
    x = Journey(
        (leg,), (), Walk(0, 0), Walk(0, 0), at(MON, "08:10"), at(MON, "08:50"), 40, 0, False
    )
    o = judge(
        x,
        dict.fromkeys(pairs_of(x), UNAVAILABLE),
        settings=journeys_settings,
        now=at(MON, "07:50"),
        live_available=True,
        checked=False,
    )
    assert o.trust != "red"


def test_judge_first_bus(journeys_settings):
    from transit.journeys.choose import Journey, Leg
    from transit.journeys.plan import judge
    from transit.journeys.timetable import LineInfo
    from transit.planner import Walk
    from transit.reliability import Cell, Report, Run
    from transit.trip_candidates import StopPoint

    stop = StopPoint(40001, "", None, 32.0, 34.8)
    # Always 10 minutes late: never on time, but steady.
    always_late = Cell("sun_thu", 8, 0.0, 600, 660, 25, 100.0)
    report = Report("ready", Run(at(MON, "06:00"), MON, MON), [always_late])

    seen = Live(600, 14)

    def judged(now: str, live=seen):
        board = LegCall(stop, at(MON, "08:10"), at(MON, "08:00"))
        alight = LegCall(stop, at(MON, "08:50"), at(MON, "08:40"))
        leg = Leg(LineInfo(1010, 3, "10"), "", "T10a", MON, board, alight, at(MON, "07:50"), live)
        x = Journey((leg,), (), Walk(0, 0), Walk(0, 0), board.time, alight.time, 40, 0, False)
        reports = {(1010, 40001): report}
        return judge(x, reports, settings=journeys_settings, now=at(MON, now), live_available=True)

    assert judged("08:04").trust == "green"  # GPS 14 + 6 minutes to go
    old = judged("08:03").reason  # 14 + 7
    assert (old.kind, old.gps_age_min) == ("first_bus_gps", 14)
    assert judged("07:54").reason.kind == "bus_far"  # 14 + 16
    assert judged("08:12").trust == "green"  # due 2 minutes ago: none to go
    assert judged("07:00", live=None).reason.kind == "first_bus_gps"


async def test_no_stops_near_origin(store, journeys_engine, journeys_settings):
    got = await plan(
        store,
        journeys_engine,
        journeys_settings,
        request(at(MON, "07:45"), origin=Point(32.05, 34.9)),
        at(MON, "07:30"),
    )
    assert got.empty_reason == "no_stops_near_origin"


async def test_without_stride_nothing_is_live(store, journeys_engine, journeys_settings):
    got = await plan_journeys(
        store,
        journeys_engine,
        request(at(MON, "07:45")),
        settings=journeys_settings,
        now=at(MON, "07:30"),
        stride=None,
        reliability=ReliabilityService(journeys_engine, journeys_settings),
    )
    assert got.options and all(o.journey.legs[0].live is None for o in got.options)


async def test_no_route_near_the_end_of_the_horizon(store, journeys_engine, journeys_settings):
    # Tuesday: the search for a next bus runs out of built dates after a week.
    tue = MON + timedelta(days=1)
    by_z2 = Point(32.076, 34.8)
    got = await plan(
        store,
        journeys_engine,
        journeys_settings,
        request(at(tue, "07:45"), destination=by_z2),
        at(tue, "07:30"),
    )
    assert got.empty_reason == "no_route"


async def test_search_outside_the_built_dates(store, journeys_settings):
    from transit.journeys.plan import _search

    far = MON + timedelta(days=30)
    assert _search(store.snapshot(), far, [], [], 0, 60, "depart_at", journeys_settings) == []


async def test_refresh_without_a_timetable(timetable_db):
    from transit.db import make_engine

    engine = make_engine(timetable_db)
    empty = JourneyStore(engine, Settings(_env_file=None, database_url=timetable_db))
    await empty.refresh(MON)
    assert empty.snapshot() is None
    await engine.dispose()


async def test_background_refresh_keeps_going_after_an_error(
    journeys_engine, journeys_db, monkeypatch
):
    import asyncio

    quick = Settings(_env_file=None, database_url=journeys_db, journey_reload_check_minutes=0.001)
    s = JourneyStore(journeys_engine, quick)
    real = s.refresh
    calls = []

    async def flaky(today):
        calls.append(today)
        if len(calls) == 1:
            raise RuntimeError("database hiccup")
        await real(today)

    monkeypatch.setattr(s, "refresh", flaky)
    await s.start(lambda: MON)
    for _ in range(600):
        if s.snapshot() is not None:
            break
        await asyncio.sleep(0.05)
    await s.aclose()
    await s.aclose()  # closing twice is fine
    assert s.snapshot() is not None and len(calls) >= 2


def test_the_app_builds_the_timetable_by_itself(journeys_db):
    import time

    from fastapi.testclient import TestClient

    from transit.main import create_app

    settings = Settings(_env_file=None, database_url=journeys_db, journey_store_autostart=True)
    with TestClient(create_app(settings)) as client:
        for _ in range(600):
            if client.app.state.journeys.snapshot() is not None:
                break
            time.sleep(0.05)
        assert client.app.state.journeys.snapshot() is not None


# --- closer stops ------------------------------------------------------------------------------


@pytest.fixture
async def closer_store(journeys_db, journeys_engine, journeys_settings, tmp_path):
    """The journeys feed with line 95, which passes O1 (100 m away), then O2 (200 m), on its
    way to D1, and line 96, which comes back past O2, then O1."""
    from gtfs_helpers import JOURNEYS, make_feed

    from transit.timetable import load

    def times(trip: str, *calls: tuple[int, str]) -> str:
        last = len(calls)
        return "".join(
            f"{trip},{t}:00,{t}:00,{stop},{i},{int(i == last)},{int(i == 1)},{i}000\n"
            for i, (stop, t) in enumerate(calls, 1)
        )

    more = {
        "routes.txt": "1095,3,95,line 95,1095-1-0,3,\n1096,3,96,line 96,1096-1-0,3,\n",
        "trips.txt": "1095,1,T95a,North,0,,1\n1095,1,T95b,North,0,,1\n1096,1,T96a,South,1,,1\n",
        "stop_times.txt": times("T95a", (1, "08:00"), (2, "08:02"), (3, "08:40"))
        + times("T95b", (1, "05:00"), (2, "05:02"), (3, "05:40"))
        + times("T96a", (3, "08:00"), (2, "08:38"), (1, "08:40")),
    }
    files = {name: (JOURNEYS / name).read_text().rstrip() + "\n" + t for name, t in more.items()}
    load(journeys_db, make_feed(tmp_path, files, name="closer.zip", source=JOURNEYS), today=MON)
    s = JourneyStore(journeys_engine, journeys_settings)
    await s.build_now(MON)
    return s


async def line_95(store, engine, settings, req, now):
    got = await plan(store, engine, settings, req, now)
    return next(o.journey for o in got.options if lines(o) == ("95",))


async def test_plan_boards_at_the_closer_stop(closer_store, journeys_engine, journeys_settings):
    got = await line_95(
        closer_store,
        journeys_engine,
        journeys_settings,
        request(at(MON, "07:45")),
        at(MON, "07:30"),
    )
    assert got.legs[0].board.stop.code == 40001
    rule = WalkRule(journeys_settings.walk_detour_factor, journeys_settings.walk_speed_kmh)
    assert got.access == walk(distance_m(ORIGIN, Point(32.000899, 34.8)), rule)
    assert got.leave_at == at(MON, "07:58")


async def test_arrive_by_gets_off_at_the_closer_stop(
    closer_store, journeys_engine, journeys_settings
):
    # The other way: searching backwards would get off at O2, the first that will do.
    req = request(at(MON, "08:45"), origin=D, destination=ORIGIN, time_type="arrive_by")
    got = await plan(closer_store, journeys_engine, journeys_settings, req, at(MON, "07:30"))
    x = next(o.journey for o in got.options if lines(o) == ("96",))
    assert x.legs[0].alight.stop.code == 40001 and x.arrive_at == at(MON, "08:42")


async def test_next_departure_boards_at_the_closer_stop(
    closer_store, journeys_engine, journeys_settings
):
    got = await plan(
        closer_store,
        journeys_engine,
        journeys_settings,
        request(at(SAT, "07:45")),
        at(MON, "07:30"),
    )
    leg = got.next_departure.journey.legs[0]
    assert (leg.trip_id, leg.board.stop.code) == ("T95b", 40001)


async def test_a_late_bus_is_still_offered(
    closer_store, journeys_engine, journeys_settings, monkeypatch
):
    def late(candidates):
        return [
            replace(c, board_s=c.board_s + 360, alight_s=c.alight_s + 360, live=Live(360, 2))
            if c.trip_id == "T95a"
            else c
            for c in candidates
        ], set()

    monkeypatch.setattr(plan_module, "with_live", _fake_live(late))
    now = at(MON, "08:01")  # the timetable's 08:00 has passed; the bus has not
    got = await line_95(closer_store, journeys_engine, journeys_settings, request(now), now)
    assert got.legs[0].board.time >= now + timedelta(minutes=got.access.walk_min)


# --- roomier changes -----------------------------------------------------------------------------

# Line 21 reaches the change at 08:15. Line 22 leaves it at 08:20, and next at 08:32.
OFTEN_LATE = (1021, 40010)


async def lines_21_22(store, engine, settings, req=None, now="07:30"):
    got = await plan(store, engine, settings, req or request(at(MON, "07:45")), at(MON, now))
    times = [o.journey.arrive_at for o in got.options]
    return next(o for o in got.options if lines(o) == ("21", "22")), times


def buses(option) -> list[str]:
    return [leg.trip_id for leg in option.journey.legs]


@pytest.mark.parametrize(
    ("delays", "taken", "risk"),
    [
        pytest.param([600] * 40, ["T21a", "T22b"], "safe", id="usually-missed"),
        pytest.param([600] * 32 + [1200] * 8, ["T21a", "T22b"], "tight", id="better-than-red"),
        pytest.param([1200] * 40, ["T21a", "T22a"], "likely_miss", id="no-bus-is-late-enough"),
        pytest.param([120] * 32 + [600] * 8, ["T21a", "T22a"], "tight", id="tight-stays"),
        pytest.param([120] * 40, ["T21a", "T22a"], "safe", id="safe-already"),
    ],
)
async def test_a_change_that_is_usually_missed_takes_the_next_bus(
    store, journeys_engine, journeys_settings, journeys_db, delays, taken, risk
):
    write_figures(journeys_db, OFTEN_LATE, delays=delays)
    option, arrivals = await lines_21_22(store, journeys_engine, journeys_settings)
    assert (buses(option), option.risks) == (taken, ((risk, "history"),))
    assert arrivals == sorted(arrivals)  # still in the order the rider asked for


async def test_not_when_the_next_bus_is_too_long_after(
    store, journeys_engine, journeys_settings, journeys_db
):
    write_figures(journeys_db, OFTEN_LATE, delays=[600] * 40)
    short = journeys_settings.model_copy(update={"transfer_safer_max_extra_minutes": 11})
    option, _ = await lines_21_22(store, journeys_engine, short)
    assert buses(option) == ["T21a", "T22a"] and option.trust == "red"


async def test_the_first_bus_keeps_its_live_time(
    store, journeys_engine, journeys_settings, journeys_db, monkeypatch
):
    def two_minutes_late(candidates):
        return [
            replace(c, board_s=c.board_s + 120, alight_s=c.alight_s + 120, live=Live(120, 2))
            if c.trip_id == "T21a"
            else c
            for c in candidates
        ], set()

    monkeypatch.setattr(plan_module, "with_live", _fake_live(two_minutes_late))
    write_figures(journeys_db, OFTEN_LATE, delays=[600] * 40)
    option, _ = await lines_21_22(store, journeys_engine, journeys_settings)
    assert buses(option) == ["T21a", "T22b"]
    assert option.journey.legs[0].live == Live(120, 2)
    assert option.journey.connections[0].slack_min == 15


@pytest.fixture
async def earlier_store(journeys_db, journeys_engine, journeys_settings, tmp_path):
    """The journeys feed with an earlier bus of line 21: 07:45, at the change at 08:00."""
    from gtfs_helpers import JOURNEYS, make_feed

    from transit.timetable import load

    more = {
        "trips.txt": "1021,1,T21z,North,0,,1\n",
        "stop_times.txt": "T21z,07:45:00,07:45:00,1,1,0,1,0\nT21z,08:00:00,08:00:00,4,2,1,0,1000\n",
    }
    files = {name: (JOURNEYS / name).read_text().rstrip() + "\n" + t for name, t in more.items()}
    load(journeys_db, make_feed(tmp_path, files, name="earlier.zip", source=JOURNEYS), today=MON)
    s = JourneyStore(journeys_engine, journeys_settings)
    await s.build_now(MON)
    return s


BY_0835 = request(at(MON, "08:35"), time_type="arrive_by")


@pytest.mark.parametrize(
    ("now", "first"),
    [("07:30", "T21z"), ("07:44", "T21a")],  # 07:44: too late to walk to the earlier bus
)
async def test_arrive_by_takes_an_earlier_first_bus(
    earlier_store, journeys_engine, journeys_settings, journeys_db, now, first
):
    write_figures(journeys_db, OFTEN_LATE, delays=[600] * 40)
    option, _ = await lines_21_22(earlier_store, journeys_engine, journeys_settings, BY_0835, now)
    assert buses(option) == [first, "T22a"]


async def test_arrive_by_not_with_a_bus_that_has_left(
    earlier_store, journeys_engine, journeys_settings, journeys_db, monkeypatch
):
    def left(candidates):
        return [c for c in candidates if c.trip_id != "T21z"], {("T21z", MON)}

    monkeypatch.setattr(plan_module, "with_live", _fake_live(left))
    write_figures(journeys_db, OFTEN_LATE, delays=[600] * 40)
    option, _ = await lines_21_22(earlier_store, journeys_engine, journeys_settings, BY_0835)
    assert buses(option) == ["T21a", "T22a"]
