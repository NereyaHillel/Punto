import shutil

import psycopg
import pytest
from sqlalchemy import create_engine, inspect

from transit.migrate import MIGRATIONS_DIR, SCHEMA_LOCK_KEY, MigrationError, plain_url, upgrade
from transit.models import Base

PUBLIC = {"ride_history", "history_days"}
GTFS = {
    "routes",
    "stops",
    "calendar",
    "trips",
    "stop_times",
    "line_first_stops",
    "shapes",
    "feed",
}
ALL_VERSIONS = [
    "001_initial",
    "002_gtfs_timetable",
    "003_stop_code_not_unique",
    "004_stop_search",
    "005_reliability",
    "006_trip_shapes",
    "007_city_search",
    "008_walking",
    "009_ride_history",
    "010_line_first_stops",
]


def _reset(url: str) -> None:
    with psycopg.connect(plain_url(url), autocommit=True) as conn:
        for schema in ("gtfs", "gtfs_new", "gtfs_old", "walking"):
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")


def _inspect(url: str, fn):
    engine = create_engine(url)
    try:
        return fn(inspect(engine))
    finally:
        engine.dispose()


def _tables(url: str, schema: str | None = None) -> set[str]:
    return _inspect(url, lambda i: set(i.get_table_names(schema=schema)))


@pytest.fixture(autouse=True)
def _fresh_db(test_db_url):
    _reset(test_db_url)
    yield
    _reset(test_db_url)
    upgrade(test_db_url)  # leave the real schema in place for other tests


@pytest.fixture
def mig_dir(tmp_path):
    """A copy of the real migrations folder that a test can add files to."""
    d = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, d)
    return d


def test_upgrade_creates_public_tables(test_db_url):
    upgrade(test_db_url)
    assert _tables(test_db_url) >= PUBLIC
    assert not {"stops", "routes", "trips", "stop_times"} & _tables(test_db_url)


def test_upgrade_creates_gtfs_schema(test_db_url):
    upgrade(test_db_url)
    assert _tables(test_db_url, "gtfs") == GTFS
    indexes = _inspect(test_db_url, lambda i: i.get_indexes("stop_times", schema="gtfs"))
    assert ["stop_id", "departure_s"] in [ix["column_names"] for ix in indexes]
    stop_indexes = _inspect(test_db_url, lambda i: i.get_indexes("stops", schema="gtfs"))
    assert ["code"] in [ix["column_names"] for ix in stop_indexes]  # indexed, not unique
    uniques = _inspect(test_db_url, lambda i: i.get_unique_constraints("stops", schema="gtfs"))
    assert ["code"] not in [u["column_names"] for u in uniques]


def test_upgrade_twice_is_noop(test_db_url):
    assert upgrade(test_db_url) == ALL_VERSIONS
    assert upgrade(test_db_url) == []


def test_applies_only_pending_files(test_db_url, mig_dir):
    upgrade(test_db_url, mig_dir)
    (mig_dir / "010_extra.sql").write_text("CREATE TABLE extra (id int);\n")
    assert upgrade(test_db_url, mig_dir) == ["010_extra"]
    assert "extra" in _tables(test_db_url)


def test_edited_applied_migration_is_refused(test_db_url, mig_dir):
    upgrade(test_db_url, mig_dir)
    with (mig_dir / "001_initial.sql").open("a") as f:
        f.write("\n-- edited after it was applied\n")
    with pytest.raises(MigrationError, match="001_initial"):
        upgrade(test_db_url, mig_dir)


def test_failed_migration_rolls_back(test_db_url, mig_dir):
    upgrade(test_db_url, mig_dir)
    (mig_dir / "010_bad_one.sql").write_text("CREATE TABLE half_done (id int);\nSELECT 1/0;\n")
    with pytest.raises(MigrationError, match="010_bad_one"):
        upgrade(test_db_url, mig_dir)
    assert "half_done" not in _tables(test_db_url)
    assert upgrade(test_db_url, MIGRATIONS_DIR) == []  # 010_bad_one was not recorded


def test_earlier_files_in_the_same_run_survive_a_later_failure(test_db_url, mig_dir):
    (mig_dir / "010_good.sql").write_text("CREATE TABLE good (id int);\n")
    (mig_dir / "011_bad.sql").write_text("SELECT 1/0;\n")
    with pytest.raises(MigrationError, match="011_bad"):
        upgrade(test_db_url, mig_dir)
    assert "good" in _tables(test_db_url)
    (mig_dir / "011_bad.sql").unlink()
    assert upgrade(test_db_url, mig_dir) == []  # 001-010 were recorded


def test_models_match_schema(test_db_url):
    upgrade(test_db_url)
    for table in Base.metadata.sorted_tables:
        db_cols = _inspect(
            test_db_url,
            lambda i, t=table: {c["name"]: c["nullable"] for c in i.get_columns(t.name, t.schema)},
        )
        assert db_cols == {c.name: c.nullable for c in table.columns}, table.fullname


def test_stop_search_schema(test_db_url):
    upgrade(test_db_url)
    with psycopg.connect(plain_url(test_db_url)) as conn:
        assert conn.execute("select 1 from pg_extension where extname = 'pg_trgm'").fetchone()
    indexes = _inspect(test_db_url, lambda i: i.get_indexes("stops", schema="gtfs"))
    names = {ix["name"] for ix in indexes}
    assert {"ix_stops_name_trgm", "ix_stops_name_en_trgm", "ix_stops_lat_lon"} <= names


def test_history_schema(test_db_url):
    upgrade(test_db_url)
    pk = _inspect(test_db_url, lambda i: i.get_pk_constraint("ride_history"))
    assert pk["constrained_columns"] == ["line_ref", "stop_code", "day"]
    # The version that is being replaced reads the old results until the restart.
    assert {"stop_stats", "stop_stats_runs"} <= _tables(test_db_url)


def test_main_reports_what_it_did(test_db_url, monkeypatch, capsys):
    from transit.migrate import main
    from transit.settings import get_settings

    monkeypatch.setenv("DATABASE_URL", test_db_url)
    get_settings.cache_clear()
    try:
        main()
        assert capsys.readouterr().out == f"Applied: {', '.join(ALL_VERSIONS)}\n"
        main()
        assert capsys.readouterr().out == "Database is up to date\n"
    finally:
        get_settings.cache_clear()


def test_walking_schema(test_db_url):
    upgrade(test_db_url)
    assert _tables(test_db_url, "walking") == {"footpaths", "footpaths_run"}
    pk = _inspect(test_db_url, lambda i: i.get_pk_constraint("footpaths", schema="walking"))
    assert pk["constrained_columns"] == ["from_stop", "to_stop"]


@pytest.fixture
def timetable_load(test_db_url):
    """A timetable load is running: it holds the schema lock."""
    with psycopg.connect(plain_url(test_db_url), autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (SCHEMA_LOCK_KEY,))
        yield conn


@pytest.fixture
def impatient_url(test_db_url):
    """Waiting for a lock for longer than a moment is an error."""
    return test_db_url + "?options=-clock_timeout%3D300ms"


def test_nothing_pending_does_not_wait_for_a_load(test_db_url, impatient_url, request):
    upgrade(test_db_url)
    request.getfixturevalue("timetable_load")
    assert upgrade(impatient_url) == []


def test_pending_migration_waits_for_a_load(test_db_url, impatient_url, mig_dir, request):
    upgrade(test_db_url, mig_dir)
    (mig_dir / "010_extra.sql").write_text("CREATE TABLE extra (id int);\n")
    load = request.getfixturevalue("timetable_load")
    with pytest.raises(psycopg.errors.LockNotAvailable):
        upgrade(impatient_url, mig_dir)
    assert "extra" not in _tables(test_db_url)
    load.execute("SELECT pg_advisory_unlock(%s)", (SCHEMA_LOCK_KEY,))
    assert upgrade(impatient_url, mig_dir) == ["010_extra"]


def test_edited_migration_is_refused_during_a_load(test_db_url, impatient_url, mig_dir, request):
    upgrade(test_db_url, mig_dir)
    request.getfixturevalue("timetable_load")
    with (mig_dir / "001_initial.sql").open("a") as f:
        f.write("\n-- edited after it was applied\n")
    with pytest.raises(MigrationError, match="001_initial"):
        upgrade(impatient_url, mig_dir)


def test_first_stops_of_the_loaded_timetable(test_db_url, tmp_path):
    _reset(test_db_url)
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.stem < "010":
            (tmp_path / path.name).write_text(path.read_text())
    upgrade(test_db_url, tmp_path)
    with psycopg.connect(plain_url(test_db_url), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO gtfs.stops (id, code, name, lat, lon)"
            " VALUES (1, 11, 'a', 32, 34), (2, 12, 'b', 32, 34), (3, 13, 'c', 32, 34)"
        )
        conn.execute(
            "INSERT INTO gtfs.trips (id, line_ref, service_id, headsign)"
            " VALUES ('x', 7, 1, ''), ('y', 7, 1, '')"
        )
        conn.execute(
            "INSERT INTO gtfs.stop_times VALUES ('x', 1, 1, 0, 0, 0, 0), ('x', 2, 2, 9, 9, 0, 0),"
            " ('x', 3, 3, 9, 9, 0, 0), ('y', 4, 1, 0, 0, 0, 0), ('y', 6, 2, 9, 9, 0, 0)"
        )
    assert upgrade(test_db_url) == ["010_line_first_stops"]
    with psycopg.connect(plain_url(test_db_url)) as conn:
        rows = conn.execute("SELECT * FROM gtfs.line_first_stops").fetchall()
    assert rows == [(7, 11, 12, 2)]
