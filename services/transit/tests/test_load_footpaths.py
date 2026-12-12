"""Real change walks into Postgres (walking-routes design): `transit.load_footpaths` on the
journeys feed, OSRM mocked. Pairs within 400 m straight there: O1-O2 (300 m), Y1-Y2
(300 m) and the two platforms of P (60 m)."""

from datetime import datetime

import httpx
import pytest
import respx
from sqlalchemy import text

from transit.journeys.timetable import _footpaths, build_network
from transit.load_footpaths import compute_footpaths, current_build, main
from transit.planner import distance_m
from transit.trip_candidates import Point
from transit.walking import WalkingClient, WalkingUnavailable

pytestmark = pytest.mark.anyio

OSRM = "http://osrm.test"
Y = {32.05, 32.052698}  # Y1, Y2: 300 m straight, 900 m real (the railway between them)
P = {32.04, 32.04054}  # the platforms of P: OSRM can't answer


@pytest.fixture
def anyio_backend():
    return "asyncio"


def osrm_table(request: httpx.Request) -> httpx.Response:
    """Real = straight x 1.1, except Y (900 m) and P (no answer)."""
    coords = [
        Point(float(c.split(",")[1]), float(c.split(",")[0]))
        for c in request.url.path.split("/")[-1].split(";")
    ]
    sources = [int(i) for i in request.url.params["sources"].split(";")]
    dests = [int(i) for i in request.url.params["destinations"].split(";")]

    def real(a: Point, b: Point) -> float | None:
        pair = {a.lat, b.lat}
        if pair == Y:
            return 900.0
        if pair == P:
            return None
        return distance_m(a, b) * 1.1

    wp = {"location": [0, 0], "distance": 0.0}
    return httpx.Response(
        200,
        json={
            "code": "Ok",
            "distances": [[real(coords[s], coords[d]) for d in dests] for s in sources],
            "sources": [wp for _ in sources],
            "destinations": [wp for _ in dests],
        },
    )


@pytest.fixture
def walking():
    return WalkingClient(base_url=OSRM, timeout_s=2, max_snap_m=75, max_points=1000)


@pytest.fixture
def osrm():
    with respx.mock(assert_all_called=False) as mock:
        yield mock.get(url__startswith=f"{OSRM}/table/v1/foot/")


async def rows(engine) -> dict[tuple[float, float], tuple[int, bool]]:
    """(from lat, to lat) -> (distance_m, real)."""
    async with engine.connect() as conn:
        found = await conn.execute(
            text(
                "SELECT a.lat AS a, b.lat AS b, f.distance_m, f.real FROM walking.footpaths f"
                " JOIN gtfs.stops a ON a.id = f.from_stop JOIN gtfs.stops b ON b.id = f.to_stop"
            )
        )
        return {(r.a, r.b): (r.distance_m, r.real) for r in found}


async def run_row(engine):
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT * FROM walking.footpaths_run"))).one_or_none()


async def test_job_keeps_pairs_within_600_real(journeys_engine, journeys_settings, walking, osrm):
    osrm.mock(side_effect=osrm_table)
    got = await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    assert got == "written"
    found = await rows(journeys_engine)
    o = found[(32.000899, 31.998201)]
    assert o == (pytest.approx(330, abs=2), True)
    assert (31.998201, 32.000899) in found
    assert all(d <= 600 for d, real in found.values() if real)


async def test_job_drops_pair_300_straight_900_real(
    journeys_engine, journeys_settings, walking, osrm
):
    osrm.mock(side_effect=osrm_table)
    await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    found = await rows(journeys_engine)
    assert (32.05, 32.052698) not in found
    assert (32.052698, 32.05) not in found


async def test_job_keeps_estimate_for_unanswered_pair(
    journeys_engine, journeys_settings, walking, osrm
):
    osrm.mock(side_effect=osrm_table)
    await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    straight = distance_m(Point(32.04, 34.8), Point(32.04054, 34.8))
    assert (await rows(journeys_engine))[(32.04, 32.04054)] == (round(straight * 1.3), False)


async def test_job_stamps_the_feed(journeys_engine, journeys_settings, walking, osrm):
    osrm.mock(side_effect=osrm_table)
    await compute_footpaths(journeys_engine, walking, journeys_settings, build="build-2026-12-02")
    async with journeys_engine.connect() as conn:
        loaded_at = (await conn.execute(text("SELECT loaded_at FROM gtfs.feed"))).scalar()
    run = await run_row(journeys_engine)
    assert run.feed_loaded_at == loaded_at
    assert run.osrm_build == "build-2026-12-02"
    assert isinstance(run.computed_at, datetime)


async def test_job_skips_when_feed_and_build_unchanged(
    journeys_engine, journeys_settings, walking, osrm
):
    osrm.mock(side_effect=osrm_table)
    await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    calls = osrm.call_count
    got = await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    assert got == "skipped"
    assert osrm.call_count == calls
    forced = await compute_footpaths(
        journeys_engine, walking, journeys_settings, build="b1", force=True
    )
    assert forced == "written"


async def test_job_runs_again_for_a_new_build(journeys_engine, journeys_settings, walking, osrm):
    osrm.mock(side_effect=osrm_table)
    await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    got = await compute_footpaths(journeys_engine, walking, journeys_settings, build="b2")
    assert got == "written"
    assert (await run_row(journeys_engine)).osrm_build == "b2"


async def test_osrm_down_writes_nothing(journeys_engine, journeys_settings, walking, osrm):
    osrm.mock(side_effect=osrm_table)
    await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    before, run = await rows(journeys_engine), await run_row(journeys_engine)
    osrm.mock(return_value=httpx.Response(503))
    with pytest.raises(WalkingUnavailable):
        await compute_footpaths(journeys_engine, walking, journeys_settings, build="b2")
    assert await rows(journeys_engine) == before
    assert await run_row(journeys_engine) == run


def test_current_build(tmp_path):
    assert current_build(tmp_path) is None
    (tmp_path / "build-2026-12-02").mkdir()
    (tmp_path / "current").symlink_to("build-2026-12-02")
    assert current_build(tmp_path) == "build-2026-12-02"
    assert current_build(tmp_path / "missing") is None


def test_main_exit_codes(journeys_db, tmp_path, monkeypatch, capsys):
    from transit.settings import get_settings

    monkeypatch.setenv("DATABASE_URL", journeys_db)
    monkeypatch.setenv("OSRM_URL", OSRM)
    monkeypatch.setenv("WALKING_DIR", str(tmp_path))
    get_settings.cache_clear()
    assert main([]) == 0  # no walking engine built yet
    assert "no walking engine" in capsys.readouterr().out

    (tmp_path / "build-1").mkdir()
    (tmp_path / "current").symlink_to("build-1")
    with respx.mock:
        respx.get(url__startswith=f"{OSRM}/table/v1/foot/").mock(side_effect=osrm_table)
        assert main([]) == 0
        assert "written" in capsys.readouterr().out
        assert main([]) == 0
        assert "skipped" in capsys.readouterr().out
    with respx.mock:
        respx.get(url__startswith=f"{OSRM}/table/v1/foot/").respond(503)
        assert main(["--force"]) == 1
        assert "unavailable" in capsys.readouterr().out


async def test_near_cells_same_footpaths_as_before(journeys_engine, journeys_settings):
    net = await build_network(journeys_engine, journeys_settings)
    paths = _footpaths(net.lats, net.lons, journeys_settings)
    pairs = {(i, j) for i, f in enumerate(paths) for j, _ in f}
    o1, o2 = net.index_of_code(40001)[0], net.index_of_code(40003)[0]
    y1, y2 = net.index_of_code(40011)[0], net.index_of_code(40012)[0]
    p1, p2 = net.index_of_code(40020)
    assert pairs == {(o1, o2), (o2, o1), (y1, y2), (y2, y1), (p1, p2), (p2, p1)}


async def test_no_timetable_yet_skips(timetable_db, walking, osrm):
    from transit.db import make_engine
    from transit.settings import Settings

    engine = make_engine(timetable_db)
    try:
        settings = Settings(_env_file=None, database_url=timetable_db)
        assert await compute_footpaths(engine, walking, settings, build="b1") == "skipped"
        assert not osrm.called
    finally:
        await engine.dispose()


def _statements(engine) -> list[str]:
    """Every SQL statement the engine sends, in order."""
    from sqlalchemy import event

    seen: list[str] = []
    event.listen(
        engine.sync_engine, "before_cursor_execute", lambda *a: seen.append(a[2]), retval=False
    )
    return seen


async def test_the_write_has_no_statement_timeout(
    journeys_engine, journeys_settings, walking, osrm
):
    """make_engine cancels any statement after 2 s; ~500k rows take longer."""
    seen = _statements(journeys_engine)
    osrm.mock(side_effect=osrm_table)
    await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    off = next(i for i, s in enumerate(seen) if "statement_timeout" in s)
    assert off < next(
        i for i, s in enumerate(seen) if s.startswith("DELETE FROM walking.footpaths")
    )


async def test_a_feed_loaded_during_the_run_is_computed_too(
    journeys_engine, journeys_settings, journeys_db, walking, osrm
):
    """A timetable load that ends while the job runs can't start it again (systemd)."""
    import psycopg

    from transit.migrate import plain_url

    first = True

    def new_feed_midway(request):
        nonlocal first
        if first:
            first = False
            with psycopg.connect(plain_url(journeys_db), autocommit=True) as conn:
                conn.execute("UPDATE gtfs.feed SET loaded_at = loaded_at + interval '1 day'")
        return osrm_table(request)

    osrm.mock(side_effect=new_feed_midway)
    await compute_footpaths(journeys_engine, walking, journeys_settings, build="b1")
    async with journeys_engine.connect() as conn:
        loaded_at = (await conn.execute(text("SELECT loaded_at FROM gtfs.feed"))).scalar()
    assert (await run_row(journeys_engine)).feed_loaded_at == loaded_at
