import shutil

import psycopg
import pytest
from sqlalchemy import create_engine, inspect

from transit.migrate import MIGRATIONS_DIR, MigrationError, plain_url, upgrade
from transit.models import Base

TABLES = {"stops", "routes", "trips", "stop_times", "stop_stats"}


def _reset(url: str) -> None:
    with psycopg.connect(plain_url(url), autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")


def _tables(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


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


def test_upgrade_creates_schema(test_db_url):
    upgrade(test_db_url)
    assert _tables(test_db_url) >= TABLES
    engine = create_engine(test_db_url)
    try:
        indexes = {i["name"]: i["column_names"] for i in inspect(engine).get_indexes("stop_times")}
    finally:
        engine.dispose()
    assert indexes["ix_stop_times_stop_id_scheduled_time"] == ["stop_id", "scheduled_time"]


def test_upgrade_twice_is_noop(test_db_url):
    assert upgrade(test_db_url) == ["001_initial"]
    assert upgrade(test_db_url) == []


def test_applies_only_pending_files(test_db_url, mig_dir):
    upgrade(test_db_url, mig_dir)
    (mig_dir / "002_extra.sql").write_text("CREATE TABLE extra (id int);\n")
    assert upgrade(test_db_url, mig_dir) == ["002_extra"]
    assert "extra" in _tables(test_db_url)


def test_edited_applied_migration_is_refused(test_db_url, mig_dir):
    upgrade(test_db_url, mig_dir)
    with (mig_dir / "001_initial.sql").open("a") as f:
        f.write("\n-- edited after it was applied\n")
    with pytest.raises(MigrationError, match="001_initial"):
        upgrade(test_db_url, mig_dir)


def test_failed_migration_rolls_back(test_db_url, mig_dir):
    upgrade(test_db_url, mig_dir)
    (mig_dir / "002_bad.sql").write_text("CREATE TABLE half_done (id int);\nSELECT 1/0;\n")
    with pytest.raises(MigrationError, match="002_bad"):
        upgrade(test_db_url, mig_dir)
    assert "half_done" not in _tables(test_db_url)
    assert upgrade(test_db_url, MIGRATIONS_DIR) == []  # 002_bad was not recorded


def test_models_match_schema(test_db_url):
    upgrade(test_db_url)
    engine = create_engine(test_db_url)
    try:
        insp = inspect(engine)
        for table in Base.metadata.sorted_tables:
            db_cols = {c["name"]: c["nullable"] for c in insp.get_columns(table.name)}
            model_cols = {c.name: c.nullable for c in table.columns}
            assert db_cols == model_cols, table.name
    finally:
        engine.dispose()


def test_earlier_files_in_the_same_run_survive_a_later_failure(test_db_url, mig_dir):
    (mig_dir / "002_good.sql").write_text("CREATE TABLE good (id int);\n")
    (mig_dir / "003_bad.sql").write_text("SELECT 1/0;\n")
    with pytest.raises(MigrationError, match="003_bad"):
        upgrade(test_db_url, mig_dir)
    assert "good" in _tables(test_db_url)
    (mig_dir / "003_bad.sql").unlink()
    assert upgrade(test_db_url, mig_dir) == []  # 001 and 002 were recorded
