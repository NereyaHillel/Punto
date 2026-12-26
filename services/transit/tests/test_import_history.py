"""The days in S3 (here: a folder) copied into Postgres."""

from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from history_helpers import put_day

from transit import import_history
from transit.history_store import DAYS, DirStore
from transit.import_history import IMPORT_LOCK_KEY, ImportFailed, import_days, main
from transit.migrate import plain_url
from transit.settings import Settings

NOW = datetime(2026, 12, 22, 5, 0, tzinfo=UTC)
D21 = date(2026, 12, 21)
DAY = {(101, 21001): [(480, 30, 0), (510, 95, 60)], (102, 21002): [(1430, 2460, 2400)]}
OTHER = {(101, 21001): [(480, 40, 0)]}


def back(n: int) -> date:
    return D21 - timedelta(days=n)


class Watched(DirStore):
    def __init__(self, root):
        super().__init__(root)
        self.files: list[str] = []  # day files read

    def get(self, key):
        if key.endswith(".csv.gz"):
            self.files.append(key)
        return super().get(key)


@pytest.fixture
def store(tmp_path):
    return Watched(tmp_path)


@pytest.fixture
def run(timetable_db, store):
    def _run(free=100.0, url=timetable_db, **settings):
        return import_days(
            url, store, Settings(_env_file=None, **settings), now=lambda: NOW, free_gb=lambda: free
        )

    return _run


@pytest.fixture
def query(timetable_db):
    def _query(sql: str) -> list[tuple]:
        with psycopg.connect(plain_url(timetable_db)) as conn:
            return conn.execute(sql).fetchall()

    return _query


def tables(query) -> set[str]:
    return {t for (t,) in query("SELECT relname FROM pg_class WHERE relname ~ '^ride_history_'")}


def test_missing_days_are_imported_newest_first(run, store, query):
    for n in (2, 0, 1):
        put_day(store, back(n), DAY)
    assert run() == [back(0), back(1), back(2)]
    assert query("SELECT * FROM history_days ORDER BY day DESC LIMIT 1") == [(D21, 1, 2, NOW)]


def test_imported_rows_equal_the_file(run, store, query):
    put_day(store, D21, DAY)
    run()
    assert query("SELECT * FROM ride_history ORDER BY line_ref") == [
        (101, 21001, D21, [480, 510], [30, 95], [0, 60]),
        (102, 21002, D21, [1430], [2460], [2400]),
    ]


def test_nothing_new_reads_no_day_file(run, store):
    put_day(store, D21, DAY)
    run()
    store.files.clear()
    assert run() == [] and store.files == []


def test_higher_revision_replaces_the_day(run, store, query):
    put_day(store, D21, DAY)
    run()
    put_day(store, D21, OTHER, revision=2)
    assert run() == [D21]
    assert query("SELECT line_ref, observed_s FROM ride_history") == [(101, [40])]
    assert query("SELECT revision, n_rows FROM history_days") == [(2, 1)]
    assert len({t for t in tables(query) if "pkey" not in t}) == 1


def test_same_revision_is_left_alone(run, store, query):
    put_day(store, D21, DAY)
    run()
    put_day(store, D21, OTHER)
    assert run() == []
    assert query("SELECT count(*) FROM ride_history") == [(2,)]


def test_day_without_a_manifest_is_ignored(run, store):
    manifest = put_day(store, D21, DAY)
    store.delete(f"{DAYS}{D21}.json")
    assert run() == [] and store.get(manifest.key)


@pytest.mark.parametrize("wrong", [{"sha256": "0" * 64}, {"n_rows": 3}])
def test_a_broken_file_changes_nothing(run, store, query, wrong):
    put_day(store, D21, DAY)
    run()
    before = tables(query)
    put_day(store, D21, OTHER, revision=2, **wrong)
    with pytest.raises(ImportFailed, match="2026-12-21"):
        run()
    assert query("SELECT count(*) FROM ride_history") == [(2,)]
    assert tables(query) == before


def test_a_file_that_is_gone_fails(run, store):
    store.delete(put_day(store, D21, DAY).key)
    with pytest.raises(ImportFailed, match="gone"):
        run()


def test_a_bad_day_does_not_stop_the_others(run, store, query):
    put_day(store, back(0), DAY)
    put_day(store, back(1), DAY, sha256="0" * 64)
    put_day(store, back(2), DAY)
    with pytest.raises(ImportFailed, match=str(back(1))):
        run()
    assert query("SELECT day FROM history_days ORDER BY 1") == [(back(2),), (back(0),)]


def test_old_day_goes_only_when_replaced(run, store, query):
    for n in range(10, 13):
        put_day(store, back(n), DAY)
    run(reliability_window_days=3)
    assert run(reliability_window_days=3) == []
    assert query("SELECT count(*) FROM history_days") == [(3,)]  # old, but nothing newer
    for n in range(10, 13):
        store.delete(f"{DAYS}{back(n)}.json")  # S3 dropped them already
    put_day(store, D21, DAY)
    assert run(reliability_window_days=3) == [D21]
    kept = [(back(11),), (back(10),), (D21,)]
    assert query("SELECT day FROM history_days ORDER BY 1") == kept
    assert query("SELECT DISTINCT day FROM ride_history ORDER BY 1") == kept


def test_days_older_than_the_window_are_not_imported(run, store):
    for n in range(4):
        put_day(store, back(n), DAY)
    assert run(reliability_window_days=2) == [back(0), back(1)]


def test_low_disk_stops_before_downloading(run, store):
    put_day(store, D21, DAY)
    with pytest.raises(ImportFailed, match="free"):
        run(free=7.9)
    assert store.files == []


def test_readers_are_not_blocked_during_the_copy(run, store, timetable_db, monkeypatch):
    real, seen = import_history._copy, []

    def copy_then_read(conn, table, data):
        n = real(conn, table, data)
        with psycopg.connect(plain_url(timetable_db), options="-c statement_timeout=500") as reader:
            seen.append(reader.execute("SELECT count(*) FROM ride_history").fetchone())
        return n

    monkeypatch.setattr(import_history, "_copy", copy_then_read)
    put_day(store, back(1), DAY)
    put_day(store, D21, DAY)
    run()
    assert seen == [(0,), (2,)]  # and a half-imported day isn't visible


def test_second_run_waits_for_the_first(run, store, timetable_db, query):
    put_day(store, D21, DAY)
    with psycopg.connect(plain_url(timetable_db), autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(%s)", (IMPORT_LOCK_KEY,))
        with pytest.raises(psycopg.errors.LockNotAvailable):
            run(url=plain_url(timetable_db) + "?options=-clock_timeout%3D200ms")
    assert query("SELECT count(*) FROM history_days") == [(0,)]


def test_main_without_a_bucket_does_nothing(timetable_db_env, monkeypatch, capsys):
    from transit.settings import get_settings

    monkeypatch.setenv("HISTORY_BUCKET", "")
    get_settings.cache_clear()
    assert main([]) == 0
    assert "HISTORY_BUCKET isn't set" in capsys.readouterr().out


def test_main_from_a_folder(timetable_db_env, store, tmp_path, monkeypatch, query):
    monkeypatch.setenv("HISTORY_MIN_FREE_GB", "0")
    put_day(store, D21, DAY)
    assert main(["--dir", str(tmp_path)]) == 0
    assert query("SELECT day FROM history_days") == [(D21,)]


def test_main_reports_failure(timetable_db_env, store, tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("HISTORY_MIN_FREE_GB", "0")
    put_day(store, D21, DAY, sha256="0" * 64)
    assert main(["--dir", str(tmp_path)]) == 1
    assert "2026-12-21" in caplog.text


def test_main_uses_the_bucket(timetable_db_env, monkeypatch):
    from transit.settings import get_settings

    asked = []

    class Empty:
        def get_paginator(self, name):
            return self

        def paginate(self, **where):
            asked.append(where["Bucket"])
            return [{}]

    monkeypatch.setenv("HISTORY_BUCKET", "days-here")
    get_settings.cache_clear()
    monkeypatch.setattr(import_history.boto3, "client", lambda *a, **k: Empty())
    assert main([]) == 0
    assert asked == ["days-here"]
