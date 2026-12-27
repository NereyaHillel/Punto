import os

# The search's inner loop is compiled with numba; coverage can't see compiled code, so
# tests run it as plain Python. test_journey_kernel.py runs the compiled one once too.
os.environ.setdefault("NUMBA_DISABLE_JIT", "1")
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from transit.main import create_app
from transit.settings import ENV_FILE, Settings

DEFAULT_TEST_DB = "postgresql+psycopg://punto@127.0.0.1:5432/punto_test"


def _env_file_value(key: str) -> str | None:
    """Read KEY=value from services/transit/.env, if the file exists."""
    if not ENV_FILE.exists():
        return None
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        if sep and name.strip() == key:
            return value.strip()
    return None


def require_test_database(url: str) -> str:
    """Tests drop the whole schema: refuse any database not named *_test."""
    name = make_url(url).database or ""
    if not name.endswith("_test"):
        raise pytest.UsageError(f"TEST_DATABASE_URL must point at a *_test database, not {name!r}")
    return url


@pytest.fixture(autouse=True)
def _no_background_timetable(monkeypatch):
    """No app built in a test starts reading the timetable or the history by itself (it
    would read whichever database its settings name); tests build it when they need it."""
    from transit.settings import get_settings

    monkeypatch.setenv("JOURNEY_STORE_AUTOSTART", "false")
    monkeypatch.setenv("HISTORY_WARM_UP", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _never_the_real_stride(monkeypatch):
    """An unmocked Stride call fails to resolve instead of reaching the internet."""
    monkeypatch.setenv("STRIDE_URL", "http://stride.invalid")
    monkeypatch.setenv("LIVE_POLL", "false")  # the background job: its own tests start it


@pytest.fixture(autouse=True)
def _never_a_real_osrm(monkeypatch):
    """An unmocked OSRM call fails (and walks fall back to the estimate) instead of reaching
    whatever listens on the default 127.0.0.1:5000."""
    monkeypatch.setenv("OSRM_URL", "http://osrm.invalid")


class NoLive:
    """Stride with nothing to say, for tests about the timetable."""

    async def live_positions_within(self, line_refs, seconds):
        return {}

    async def aclose(self):
        pass


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """The test database. Never the dev database `punto`."""
    url = (
        os.environ.get("TEST_DATABASE_URL")
        or _env_file_value("TEST_DATABASE_URL")
        or DEFAULT_TEST_DB
    )
    return require_test_database(Settings(_env_file=None, database_url=url).database_url)


@pytest.fixture
def make_client() -> Callable[[str], TestClient]:
    """make_client(url) -> TestClient for an app on that database; use it in a `with`."""

    def _make(database_url: str) -> TestClient:
        settings = Settings(
            _env_file=None,
            database_url=database_url,
            journey_store_autostart=False,
        )
        app = create_app(settings)
        return TestClient(app, raise_server_exceptions=False)

    return _make


@pytest.fixture
def timetable_db(test_db_url):
    """The test DB, migrated, with an empty timetable and no leftover load schemas."""
    import psycopg

    from transit.migrate import plain_url, upgrade

    upgrade(test_db_url)
    with psycopg.connect(plain_url(test_db_url), autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS gtfs_new CASCADE")
        conn.execute("DROP SCHEMA IF EXISTS gtfs_old CASCADE")
        conn.execute(
            "TRUNCATE gtfs.routes, gtfs.stops, gtfs.calendar, gtfs.trips,"
            " gtfs.stop_times, gtfs.line_first_stops, gtfs.shapes, gtfs.feed"
        )
        for (table,) in conn.execute(
            "SELECT inhrelid::regclass::text FROM pg_inherits"
            " WHERE inhparent = 'ride_history'::regclass"
        ).fetchall():
            conn.execute(f"DROP TABLE {table}")
        conn.execute("TRUNCATE history_days")
        conn.execute("TRUNCATE walking.footpaths, walking.footpaths_run")
    return test_db_url


@pytest.fixture
def timetable_db_env(timetable_db, monkeypatch):
    """timetable_db, also set as DATABASE_URL for code that reads settings."""
    from transit.settings import get_settings

    monkeypatch.setenv("DATABASE_URL", timetable_db)
    get_settings.cache_clear()
    yield timetable_db
    get_settings.cache_clear()


def _client_with_feed(timetable_db, tmp_path, make_client, replace=None):
    from datetime import date

    from gtfs_helpers import make_feed

    from transit.timetable import load

    load(timetable_db, make_feed(tmp_path, replace), today=date(2026, 12, 7))
    return make_client(timetable_db)


@pytest.fixture
def search_client(timetable_db, tmp_path, make_client):
    """A TestClient on the test DB with the tiny feed loaded."""
    with _client_with_feed(timetable_db, tmp_path, make_client) as client:
        yield client


@pytest.fixture
def platforms_client(timetable_db, tmp_path, make_client):
    """As search_client, but stop 13 shares code 21003 with stop 12 (two platforms)."""
    from gtfs_helpers import tiny_text

    stops = tiny_text("stops.txt").replace("13,21004,", "13,21003,")
    with _client_with_feed(timetable_db, tmp_path, make_client, {"stops.txt": stops}) as client:
        yield client


PLANNER_TODAY = (2026, 12, 7)  # a Monday


@pytest.fixture
def planner_db(timetable_db, tmp_path):
    """timetable_db with the planner feed (fixtures/gtfs/planner/) loaded."""
    from datetime import date

    from gtfs_helpers import PLANNER, make_feed

    from transit.timetable import load

    load(timetable_db, make_feed(tmp_path, source=PLANNER), today=date(*PLANNER_TODAY))
    return timetable_db


PLANNER_NOW = (2026, 12, 7, 7, 30)  # Monday 07:30 local
JOURNEYS_TODAY = (2026, 12, 7)  # a Monday
JOURNEYS_NOW = (2026, 12, 7, 7, 30)


@pytest.fixture
def journeys_db(timetable_db, tmp_path):
    """timetable_db with the journeys feed (fixtures/gtfs/journeys/) loaded."""
    from datetime import date

    from gtfs_helpers import JOURNEYS, make_feed

    from transit.timetable import load

    load(timetable_db, make_feed(tmp_path, source=JOURNEYS), today=date(*JOURNEYS_TODAY))
    return timetable_db


@pytest.fixture
def journeys_client(journeys_db, make_client):
    """A TestClient on the journeys feed, clock at JOURNEYS_NOW, Stride answering with no
    buses, and the timetable in memory built."""
    from datetime import date, datetime

    from transit.api import get_now
    from transit.trip_candidates import TZ

    now = datetime(*JOURNEYS_NOW, tzinfo=TZ)
    with make_client(journeys_db) as client:
        client.app.dependency_overrides[get_now] = lambda: now
        client.app.state.now = lambda: now
        client.app.state.stride = QuietStride()
        client.portal.call(client.app.state.journeys.build_now, date(*JOURNEYS_TODAY))
        yield client


class QuietStride:
    """Stride that answers for every line, with no buses on the road."""

    async def live_positions(self, line_ref):
        return []

    async def live_positions_within(self, line_refs, seconds):
        return {line: [] for line in line_refs}

    async def aclose(self):
        pass


@pytest.fixture
def journeys_settings(journeys_db):
    return Settings(_env_file=None, database_url=journeys_db)


@pytest.fixture
async def journeys_engine(journeys_db):
    from transit.db import make_engine

    engine = make_engine(journeys_db)
    yield engine
    await engine.dispose()


@pytest.fixture
def planner_client(planner_db, make_client):
    """A TestClient on the planner feed with the clock fixed at PLANNER_NOW."""
    from datetime import datetime

    from transit.api import get_now
    from transit.trip_candidates import TZ

    now = datetime(*PLANNER_NOW, tzinfo=TZ)
    with make_client(planner_db) as client:
        client.app.dependency_overrides[get_now] = lambda: now
        client.app.state.stride = NoLive()
        yield client


@pytest.fixture
def live_db(timetable_db, tmp_path):
    """timetable_db with the live feed (fixtures/gtfs/live/) loaded."""
    from datetime import date

    from gtfs_helpers import LIVE, make_feed

    from transit.timetable import load

    load(timetable_db, make_feed(tmp_path, source=LIVE), today=date(*PLANNER_TODAY))
    return timetable_db


@pytest.fixture
def stride():
    """Stride's live-positions request, mocked: no buses unless a test says otherwise."""
    import respx

    url = Settings(_env_file=None).stride_url + "/siri_vehicle_locations/list"
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(url)
        route.respond(200, json=[])
        # No walking engine in tests (see _never_a_real_osrm): walks are estimated.
        mock.get(url__startswith="http://osrm.invalid").mock(
            side_effect=httpx.ConnectError("no OSRM in tests")
        )
        yield route


@pytest.fixture
def arrivals_client(planner_db, make_client):
    """A TestClient on the planner feed; `client.set_now(datetime)` fixes the clock for
    both the API and the Stride client (which drops points from the "future"). The
    timetable is in memory for trip plans."""
    from datetime import date, datetime

    from transit.api import get_now
    from transit.stride import StrideClient
    from transit.trip_candidates import TZ

    now = [datetime(*PLANNER_NOW, tzinfo=TZ)]
    with make_client(planner_db) as client:
        settings = client.app.state.settings
        client.app.dependency_overrides[get_now] = lambda: now[0]
        client.app.state.stride = StrideClient(
            base_url=settings.stride_url,
            user_agent="Punto/test",
            timeout_s=5,
            cache_seconds=60,
            stale_max_seconds=300,
            lookback_minutes=30,
            now=lambda: now[0],
        )
        client.set_now = lambda value: now.__setitem__(0, value)
        client.portal.call(client.app.state.journeys.build_now, date(*PLANNER_TODAY))
        yield client


@pytest.fixture
def reliability_client(planner_db, make_client):
    """A TestClient on the planner feed with ten weekday buses of line 106 at stop 30003 in
    the history (6 on time) and a fixed clock. 10 buses are enough."""
    from datetime import datetime

    from history_helpers import write_history
    from test_reliability_service import sample

    from transit.api import get_now
    from transit.reliability import ReliabilityService
    from transit.trip_candidates import TZ

    now = datetime(*PLANNER_NOW, tzinfo=TZ)
    write_history(planner_db, sample(), imported_at=now)
    with make_client(planner_db) as client:
        state = client.app.state
        state.settings = state.settings.model_copy(update={"reliability_min_buses": 10})
        state.reliability = ReliabilityService(state.engine, state.settings)
        client.app.dependency_overrides[get_now] = lambda: now
        yield client


# A road for L6a that bends east between B1 and A2, then runs straight back to A1.
L6A_SHAPE = [
    (31.9991, 34.8),
    (32.02, 34.81),
    (32.0441, 34.8),
    (32.02, 34.8),
    (32.0036, 34.8),
    (32.0, 34.8074),
]


def road_feed(tmp_path):
    """The planner feed with a road shape for L6a."""
    from gtfs_helpers import PLANNER, make_feed

    trips = (PLANNER / "trips.txt").read_text("utf-8-sig")
    assert "L6a,Loop,0,," in trips
    shapes = "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n" + "".join(
        f"s6,{lat},{lon},{seq}\n" for seq, (lat, lon) in enumerate(L6A_SHAPE)
    )
    return make_feed(
        tmp_path,
        {"trips.txt": trips.replace("L6a,Loop,0,,", "L6a,Loop,0,s6,"), "shapes.txt": shapes},
        name="road.zip",
        source=PLANNER,
    )


@pytest.fixture
def road_client(arrivals_client, timetable_db, tmp_path):
    """arrivals_client after loading the road feed over the planner feed."""
    from datetime import date

    from transit.timetable import load

    load(timetable_db, road_feed(tmp_path), today=date(*PLANNER_TODAY))
    return arrivals_client


def write_footpaths(db_url: str, pairs: dict[tuple[int, int], int], *, same_feed=True) -> None:
    """walking.footpaths as load_footpaths would leave them: pairs of stop codes -> real
    metres (each direction listed), stamped with the loaded feed (or another one)."""
    import psycopg

    from transit.migrate import plain_url

    with psycopg.connect(plain_url(db_url), autocommit=True) as conn:
        conn.execute("TRUNCATE walking.footpaths, walking.footpaths_run")
        for (a, b), d in pairs.items():
            conn.execute(
                "INSERT INTO walking.footpaths SELECT x.id, y.id, %s, true"
                " FROM gtfs.stops x, gtfs.stops y WHERE x.code = %s AND y.code = %s",
                (d, a, b),
            )
        stamp = "loaded_at" if same_feed else "loaded_at - interval '1 day'"
        conn.execute(
            "INSERT INTO walking.footpaths_run (feed_loaded_at, computed_at, osrm_build)"
            f" SELECT {stamp}, now(), 'b1' FROM gtfs.feed"
        )


def touch_footpaths(db_url: str) -> None:
    """A new footpaths run: computed_at moves on."""
    import psycopg

    from transit.migrate import plain_url

    with psycopg.connect(plain_url(db_url), autocommit=True) as conn:
        conn.execute("UPDATE walking.footpaths_run SET computed_at = computed_at + interval '1 h'")
