import threading
from datetime import date

import psycopg
import pytest
from gtfs_helpers import SHAPES, make_feed, tiny_text

from transit import timetable
from transit.gtfs_feed import FeedError
from transit.migrate import plain_url
from transit.timetable import LOAD_LOCK_KEY, LoadError, current_feed, load

TODAY = date(2026, 12, 7)


def q(url: str, sql: str):
    with psycopg.connect(plain_url(url)) as conn:
        row = conn.execute(sql).fetchone()
    return row[0] if row else None


def schemas(url: str) -> set[str]:
    with psycopg.connect(plain_url(url)) as conn:
        return {r[0] for r in conn.execute("select nspname from pg_namespace")}


def counts(url: str) -> tuple[int, int, int, int]:
    return tuple(
        q(url, f"select count(*) from gtfs.{t}") for t in ("routes", "trips", "stop_times", "stops")
    )


TINY_COUNTS = (2, 3, 7, 5)


def test_load_fixture(timetable_db, tmp_path):
    info = load(timetable_db, make_feed(tmp_path), today=TODAY)
    assert (info.n_routes, info.n_trips, info.n_stop_times, info.n_stops) == TINY_COUNTS
    assert counts(timetable_db) == TINY_COUNTS
    sql = "select departure_s from gtfs.stop_times where trip_id='t3' and stop_id=14"
    assert q(timetable_db, sql) == 88200
    assert q(timetable_db, "select count(*) from gtfs.stops where id in (15, 16, 90)") == 0
    assert (info.start_date, info.end_date) == (date(2026, 12, 1), date(2027, 1, 31))
    assert current_feed(timetable_db) == info
    row = (
        "select name_en, city_he, city_en from gtfs.stops where id = 11",
        "select name_en, city_he, city_en from gtfs.stops where id = 13",
    )
    with psycopg.connect(plain_url(timetable_db)) as conn:
        assert conn.execute(row[0]).fetchone() == (
            "Azrieli Mall, Tel Aviv",
            "תל אביב יפו",
            "Tel Aviv Yafo",
        )
        assert conn.execute(row[1]).fetchone() == (None, "חיפה", "Haifa")


def test_bus_stopping_at_a_station_row_keeps_it(timetable_db, tmp_path):
    # Real feed: bus terminals are station rows (location_type 1) that buses stop at.
    st = tiny_text("stop_times.txt").replace("t2,09:20:00,09:20:00,12,", "t2,09:20:00,09:20:00,90,")
    load(timetable_db, make_feed(tmp_path, {"stop_times.txt": st}), today=TODAY)
    assert q(timetable_db, "select code from gtfs.stops where id = 90") == 21001


def test_load_notes_where_each_line_starts(timetable_db, tmp_path):
    load(timetable_db, make_feed(tmp_path), today=TODAY)
    with psycopg.connect(plain_url(timetable_db)) as conn:
        noted = conn.execute("SELECT * FROM gtfs.line_first_stops").fetchall()
        starts = conn.execute(
            """SELECT line_ref, codes[1], codes[2], count(*) FROM (
                 SELECT t.line_ref, array_agg(s.code ORDER BY st.seq) AS codes
                 FROM gtfs.trips t JOIN gtfs.stop_times st ON st.trip_id = t.id
                 JOIN gtfs.stops s ON s.id = st.stop_id GROUP BY t.id) x
               GROUP BY 1, 2, 3"""
        ).fetchall()
    assert starts and sorted(noted) == sorted(starts)


def test_no_feed_yet(timetable_db):
    assert current_feed(timetable_db) is None


def test_reload_replaces(timetable_db, tmp_path):
    first = load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    trips = tiny_text("trips.txt").replace("102,1,t3,Night,1,,1\r\n", "")
    second = load(
        timetable_db, make_feed(tmp_path, {"trips.txt": trips}, name="b.zip"), today=TODAY
    )
    assert second.n_trips == 2
    assert second.n_routes == 1  # route 102 has no trips left
    assert current_feed(timetable_db).loaded_at > first.loaded_at
    assert "gtfs_old" not in schemas(timetable_db)


def _assert_old_kept(url: str) -> None:
    assert counts(url) == TINY_COUNTS
    assert not {"gtfs_new", "gtfs_old"} & schemas(url)


def test_unknown_stop_keeps_old(timetable_db, tmp_path):
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    st = tiny_text("stop_times.txt") + "t1,08:30:00,08:30:00,999,4,0,0,1200\n"
    with pytest.raises(LoadError, match="stop"):
        load(timetable_db, make_feed(tmp_path, {"stop_times.txt": st}, name="b.zip"), today=TODAY)
    _assert_old_kept(timetable_db)


def test_unknown_service_keeps_old(timetable_db, tmp_path):
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    cal = tiny_text("calendar.txt").replace("2,0,0,0,0,0,1,1,20261201,20270131\n", "")
    with pytest.raises(LoadError, match="service"):
        load(timetable_db, make_feed(tmp_path, {"calendar.txt": cal}, name="b.zip"), today=TODAY)
    _assert_old_kept(timetable_db)


def test_platforms_sharing_a_code_load(timetable_db, tmp_path):
    # Real feed: a central station's platforms are separate stops with one sign code.
    stops = tiny_text("stops.txt").replace("13,21004,", "13,21002,")
    load(timetable_db, make_feed(tmp_path, {"stops.txt": stops}), today=TODAY)
    assert q(timetable_db, "select count(*) from gtfs.stops where code = 21002") == 2


def test_missing_file_keeps_old(timetable_db, tmp_path):
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    with pytest.raises(FeedError):
        load(timetable_db, make_feed(tmp_path, drop=("stop_times.txt",), name="b.zip"), today=TODAY)
    _assert_old_kept(timetable_db)


def test_not_covering_today(timetable_db, tmp_path):
    with pytest.raises(LoadError, match="today"):
        load(timetable_db, make_feed(tmp_path), today=date(2027, 3, 1))
    assert counts(timetable_db) == (0, 0, 0, 0)


def test_short_trips_dropped(timetable_db, tmp_path):
    st = tiny_text("stop_times.txt").replace("t2,09:20:00,09:20:00,12,2,,0,900\n", "")
    info = load(timetable_db, make_feed(tmp_path, {"stop_times.txt": st}), today=TODAY)
    assert info.n_trips == 2
    assert q(timetable_db, "select count(*) from gtfs.stop_times where trip_id = 't2'") == 0


def test_shrink_guard(timetable_db, tmp_path):
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    with psycopg.connect(plain_url(timetable_db)) as conn:
        conn.execute("update gtfs.feed set n_routes = 10")
    with pytest.raises(LoadError, match="shrink"):
        load(timetable_db, make_feed(tmp_path, name="b.zip"), today=TODAY)
    assert load(timetable_db, make_feed(tmp_path, name="c.zip"), today=TODAY, allow_shrink=True)


def test_concurrent_load_fails_fast(timetable_db, tmp_path):
    with psycopg.connect(plain_url(timetable_db), autocommit=True) as other:
        other.execute("select pg_advisory_lock(%s)", (LOAD_LOCK_KEY,))
        with pytest.raises(LoadError, match="another"):
            load(timetable_db, make_feed(tmp_path), today=TODAY)
    assert counts(timetable_db) == (0, 0, 0, 0)


def test_readers_never_blocked_or_partial(timetable_db, tmp_path):
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    trips = tiny_text("trips.txt").replace("102,1,t3,Night,1,,1\r\n", "")
    feed_b = make_feed(tmp_path, {"trips.txt": trips}, name="b.zip")
    errors: list[BaseException] = []

    def reload() -> None:
        try:
            for _ in range(5):
                load(timetable_db, feed_b, today=TODAY)
        except BaseException as exc:
            errors.append(exc)

    seen: set[int] = set()
    t = threading.Thread(target=reload)
    with psycopg.connect(plain_url(timetable_db), autocommit=True) as reader:
        reader.execute("set statement_timeout = '1s'")
        t.start()
        while t.is_alive() or not seen:
            seen.add(reader.execute("select count(*) from gtfs.stop_times").fetchone()[0])
        t.join()
    assert not errors
    assert seen <= {7, 5}  # old (7) or new (5) stop times, never empty or partial
    assert 5 in seen  # the reloads did swap in while the reader was reading


INDEX_NAMES = """
    select c.relname as tbl, i.relname as idx from pg_index x
    join pg_class i on i.oid = x.indexrelid join pg_class c on c.oid = x.indrelid
    join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'gtfs'
    union all
    select 'constraint', conname from pg_constraint
    where connamespace = 'gtfs'::regnamespace order by 1, 2"""


def test_load_keeps_migration_index_names(timetable_db, tmp_path):
    # Later migrations refer to these names; a swapped-in copy must keep them.
    with psycopg.connect(plain_url(timetable_db)) as conn:
        before = conn.execute(INDEX_NAMES).fetchall()
    load(timetable_db, make_feed(tmp_path), today=TODAY)
    with psycopg.connect(plain_url(timetable_db)) as conn:
        after = conn.execute(INDEX_NAMES).fetchall()
    assert after == before
    assert ("stops", "pk_stops") in after


def _load_in_thread(url, feed, **kw):
    result: dict = {}

    def run() -> None:
        try:
            result["info"] = load(url, feed, today=TODAY, **kw)
        except BaseException as exc:
            result["error"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, result


def test_open_reader_transaction_does_not_hang_the_load(timetable_db, tmp_path):
    # A reader idle in a transaction keeps a lock on the old tables: the swap still
    # happens, the old schema's drop gives up after its lock timeout, and the load succeeds.
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    trips = tiny_text("trips.txt").replace("102,1,t3,Night,1,,1\r\n", "")
    with psycopg.connect(plain_url(timetable_db)) as reader:
        reader.execute("select count(*) from gtfs.stop_times").fetchone()  # txn stays open
        t, result = _load_in_thread(
            timetable_db, make_feed(tmp_path, {"trips.txt": trips}, name="b.zip")
        )
        t.join(timeout=20)
        assert not t.is_alive(), "load hung behind an open reader transaction"
        reader.rollback()
    assert "error" not in result, result.get("error")
    assert result["info"].n_trips == 2
    assert q(timetable_db, "select count(*) from gtfs.trips") == 2


def test_two_indexes_on_one_column_keep_their_names(timetable_db, tmp_path):
    with psycopg.connect(plain_url(timetable_db), autocommit=True) as conn:
        conn.execute("create index ix_stops_name on gtfs.stops (name)")
        conn.execute("create index ix_stops_name_prefix on gtfs.stops (name text_pattern_ops)")
    try:
        load(timetable_db, make_feed(tmp_path), today=TODAY)
        with psycopg.connect(plain_url(timetable_db)) as conn:
            names = {r[1] for r in conn.execute(INDEX_NAMES).fetchall()}
        assert {"ix_stops_name", "ix_stops_name_prefix"} <= names
    finally:
        with psycopg.connect(plain_url(timetable_db), autocommit=True) as conn:
            conn.execute("drop index if exists gtfs.ix_stops_name, gtfs.ix_stops_name_prefix")


def test_unused_stop_without_code_is_ignored(timetable_db, tmp_path):
    stops = tiny_text("stops.txt") + "17,,Entrance,,32.07,34.79,2,90,1\n"
    info = load(timetable_db, make_feed(tmp_path, {"stops.txt": stops}), today=TODAY)
    assert info.n_stops == 5


def test_load_analyzes_tables(timetable_db, tmp_path):
    # Fresh tables have no planner statistics: searches and the planner would scan
    # instead of using indexes until autovacuum gets round to them.
    load(timetable_db, make_feed(tmp_path), today=TODAY)
    with psycopg.connect(plain_url(timetable_db)) as conn:
        rows = conn.execute(
            "select relname, last_analyze from pg_stat_user_tables where schemaname = 'gtfs'"
        ).fetchall()
    assert {name for name, analyzed in rows if analyzed is None} == set()
    assert {name for name, _ in rows} >= {"routes", "stops", "calendar", "trips", "stop_times"}


def test_load_leaves_no_pending_gin_entries(timetable_db, tmp_path):
    # Rows copied into a GIN index wait in its pending list; the planner then avoids
    # the index (stop search ~200 ms instead of ~8 ms) until autovacuum cleans it up.
    load(timetable_db, make_feed(tmp_path), today=TODAY)
    gin = """select c.oid::regclass::text from pg_class c join pg_am a on a.oid = c.relam
             where a.amname = 'gin' and c.relnamespace = 'gtfs'::regnamespace"""
    with psycopg.connect(plain_url(timetable_db), autocommit=True) as conn:
        indexes = [r[0] for r in conn.execute(gin).fetchall()]
        assert indexes, "expected the stop-search GIN indexes"
        for index in indexes:
            flushed = conn.execute("select gin_clean_pending_list(%s::regclass)", (index,))
            assert flushed.fetchone()[0] == 0, index


def test_identical_indexes_are_refused(timetable_db, tmp_path):
    with psycopg.connect(plain_url(timetable_db), autocommit=True) as conn:
        conn.execute("create index ix_twin_a on gtfs.stops (name)")
        conn.execute("create index ix_twin_b on gtfs.stops (name)")
    try:
        with pytest.raises(LoadError, match="identical indexes"):
            load(timetable_db, make_feed(tmp_path), today=TODAY)
    finally:
        with psycopg.connect(plain_url(timetable_db), autocommit=True) as conn:
            conn.execute("drop index if exists gtfs.ix_twin_a, gtfs.ix_twin_b")


def test_unpaired_index_is_refused(timetable_db, tmp_path, monkeypatch):
    monkeypatch.setattr(timetable, "_index_shape", lambda name, _, schema: f"{schema}.{name}")
    with pytest.raises(LoadError, match="no matching index"):
        load(timetable_db, make_feed(tmp_path), today=TODAY)


def test_no_bus_routes(timetable_db, tmp_path):
    header, *rows = tiny_text("routes.txt").splitlines()
    trains = [r for r in rows if r.startswith("900,")]
    feed = make_feed(tmp_path, {"routes.txt": "\r\n".join([header, *trains])})
    with pytest.raises(LoadError, match="no bus routes"):
        load(timetable_db, feed, today=TODAY)


def test_old_copy_still_read_stops_the_load(timetable_db, tmp_path, monkeypatch):
    monkeypatch.setattr(timetable, "DROP_LOCK_TIMEOUT", "200ms")
    with psycopg.connect(plain_url(timetable_db), autocommit=True) as conn:
        conn.execute("create schema gtfs_old")
        conn.execute("create table gtfs_old.t (n int)")
    with psycopg.connect(plain_url(timetable_db)) as reader:
        reader.execute("select * from gtfs_old.t")  # txn stays open
        with pytest.raises(LoadError, match="still in use"):
            load(timetable_db, make_feed(tmp_path), today=TODAY)
        reader.rollback()


def test_database_error_keeps_old(timetable_db, tmp_path, monkeypatch):
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    monkeypatch.setattr(timetable, "_PRUNE", ["select 1/0"])
    with pytest.raises(LoadError, match="database error"):
        load(timetable_db, make_feed(tmp_path, name="b.zip"), today=TODAY)
    _assert_old_kept(timetable_db)


def test_interrupted_load_cleans_up(timetable_db, tmp_path, monkeypatch):
    def interrupt(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(timetable, "_verify", interrupt)
    with pytest.raises(KeyboardInterrupt):
        load(timetable_db, make_feed(tmp_path), today=TODAY)
    assert "gtfs_new" not in schemas(timetable_db)


def test_failed_swap_keeps_old(timetable_db, tmp_path, monkeypatch):
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    build = timetable._build

    def build_then_block_the_rename(conn, *args):
        info = build(conn, *args)
        conn.execute("create schema gtfs_old")
        return info

    monkeypatch.setattr(timetable, "_build", build_then_block_the_rename)
    with pytest.raises(LoadError, match="could not swap"):
        load(timetable_db, make_feed(tmp_path, name="b.zip"), today=TODAY)
    assert "gtfs_new" not in schemas(timetable_db)
    assert counts(timetable_db) == TINY_COUNTS


def test_cleanup_failure_is_only_a_warning(monkeypatch, caplog):
    def locked(conn, schema):
        raise psycopg.OperationalError("locked")

    monkeypatch.setattr(timetable, "_drop_schema", locked)
    timetable._discard_new(None)
    assert "Could not drop gtfs_new" in caplog.text


def test_duplicate_stop_id_keeps_old(timetable_db, tmp_path):
    load(timetable_db, make_feed(tmp_path, name="a.zip"), today=TODAY)
    header, first, *rows = tiny_text("stops.txt").splitlines()
    stops = "\r\n".join([header, first, first, *rows])
    with pytest.raises(LoadError, match="duplicate key"):
        load(timetable_db, make_feed(tmp_path, {"stops.txt": stops}, name="b.zip"), today=TODAY)
    _assert_old_kept(timetable_db)


def test_load_keeps_the_shapes_of_bus_trips(timetable_db, tmp_path):
    trips = tiny_text("trips.txt").replace("t1,North,0,,", "t1,North,0,s1,")
    trips = trips.replace("t9,Haifa,0,,", "t9,Haifa,0,zz,")
    load(timetable_db, make_feed(tmp_path, {"trips.txt": trips, "shapes.txt": SHAPES}), today=TODAY)
    with psycopg.connect(plain_url(timetable_db)) as conn:
        shapes = conn.execute("select id, cardinality(lats) from gtfs.shapes").fetchall()
        rows = conn.execute("select id, shape_id from gtfs.trips order by id").fetchall()
    assert shapes == [("s1", 3)]
    assert rows == [("t1", "s1"), ("t2", None), ("t3", None)]
