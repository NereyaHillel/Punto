"""The store and the plan (transfers design §2-§6) on the journeys fixture."""

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from conftest import QuietStride

from transit.journeys import plan as plan_module
from transit.journeys.plan import plan_journeys
from transit.journeys.store import JourneyStore
from transit.planner import PlanRequest
from transit.problems import Problem
from transit.reliability import Cell, Run, _store
from transit.settings import Settings
from transit.trip_candidates import TZ, Live, Point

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
        store, engine, req, settings=settings, now=now, stride=stride or QuietStride()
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


async def test_trust_uses_stored_figures(store, journeys_engine, journeys_settings):
    now = at(MON, "07:30")
    # Line 21 at X1 (40010): usually 2 min late, 10 min on a bad day; the change has 5 min.
    await _store(
        journeys_engine,
        1021,
        40010,
        Run(now - timedelta(hours=1), MON - timedelta(days=30), MON - timedelta(days=1)),
        [Cell("sun_thu", 8, 80.0, 120, 600, 40)],
    )
    got = await plan(store, journeys_engine, journeys_settings, request(at(MON, "07:45")), now)
    change = next(o for o in got.options if lines(o) == ("21", "22"))
    assert change.risks == (("tight", "history"),)
    assert change.trust == "orange"
    assert change.reason.kind == "change_risk" and change.reason.delay_min == 10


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
    async def fake(engine, stride, candidates, *, chosen, missed, settings, now):
        await stride.live_positions_within({c.line_ref for c in chosen}, 1)
        return change(candidates)

    return fake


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


async def test_unasked_first_bus_is_never_missing(journeys_engine, journeys_settings):
    from transit.journeys.choose import Journey, Leg, LegCall
    from transit.journeys.plan import judge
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
    async with journeys_engine.connect() as conn:
        o = await judge(
            conn,
            x,
            settings=journeys_settings,
            now=at(MON, "07:50"),
            live_available=True,
            checked=False,
        )
    assert o.trust != "red"
