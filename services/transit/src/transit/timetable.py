"""Load a GTFS feed into the `gtfs` schema atomically.

The new timetable is built in schema `gtfs_new` (tables cloned from `gtfs` with
LIKE ... INCLUDING ALL, so migration 002 stays the only definition of their
shape), pruned and checked, then swapped in by renaming schemas. Readers see the
old timetable until the swap and the new one after it, never a partial one; any
failure before the swap leaves `gtfs` untouched.
"""

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import psycopg

from transit.gtfs_feed import Feed
from transit.migrate import SCHEMA_LOCK_KEY, plain_url

log = logging.getLogger(__name__)

LOAD_LOCK_KEY = SCHEMA_LOCK_KEY  # one load at a time, and no migration during a load
DROP_LOCK_TIMEOUT = "5s"  # never wait on readers of an old schema for longer
TABLES = (
    "routes",
    "stops",
    "calendar",
    "trips",
    "stop_times",
    "line_first_stops",
    "shapes",
    "feed",
)
COLUMNS = {
    "routes": "line_ref, agency_id, short_name, long_name",
    "stops": "id, code, name, lat, lon, name_en, city_he, city_en",
    "calendar": "service_id, sun, mon, tue, wed, thu, fri, sat, start_date, end_date",
    "trips": "id, line_ref, service_id, headsign, direction_id, shape_id",
    "shapes": "id, lats, lons",
    "stop_times": "trip_id, seq, stop_id, arrival_s, departure_s, pickup_type, drop_off_type",
}
_FEED_COLS = (
    "last_modified, loaded_at, start_date, end_date, n_routes, n_stops, n_trips, n_stop_times"
)

_FLUSH_GIN_PENDING = """
    SELECT gin_clean_pending_list(c.oid::regclass)
    FROM pg_class c JOIN pg_am a ON a.oid = c.relam
    WHERE a.amname = 'gin' AND c.relnamespace = 'gtfs_new'::regnamespace"""

_PRUNE = (
    # A trip needs a boarding and an alighting stop; one odd trip must not block the load.
    """DELETE FROM gtfs_new.stop_times WHERE trip_id IN (
         SELECT trip_id FROM gtfs_new.stop_times GROUP BY trip_id HAVING count(*) < 2)""",
    """DELETE FROM gtfs_new.trips t
       WHERE NOT EXISTS (SELECT 1 FROM gtfs_new.stop_times st WHERE st.trip_id = t.id)""",
    """DELETE FROM gtfs_new.routes r
       WHERE NOT EXISTS (SELECT 1 FROM gtfs_new.trips t WHERE t.line_ref = r.line_ref)""",
    """DELETE FROM gtfs_new.stops s
       WHERE NOT EXISTS (SELECT 1 FROM gtfs_new.stop_times st WHERE st.stop_id = s.id)""",
    """DELETE FROM gtfs_new.shapes s
       WHERE NOT EXISTS (SELECT 1 FROM gtfs_new.trips t WHERE t.shape_id = s.id)""",
)

# Migration 010 has the same query for the timetable that was loaded before it.
_FIRST_STOPS = """
    INSERT INTO gtfs_new.line_first_stops
    SELECT t.line_ref, a.code, b.code, count(*)
    FROM gtfs_new.trips t
    CROSS JOIN LATERAL (
        SELECT array_agg(c.stop_id ORDER BY c.seq) AS stops
        FROM (SELECT stop_id, seq FROM gtfs_new.stop_times
              WHERE trip_id = t.id ORDER BY seq LIMIT 2) c
    ) f
    JOIN gtfs_new.stops a ON a.id = f.stops[1]
    JOIN gtfs_new.stops b ON b.id = f.stops[2]
    GROUP BY 1, 2, 3"""


class LoadError(Exception):
    pass


@dataclass(frozen=True)
class FeedInfo:
    last_modified: datetime | None
    loaded_at: datetime
    start_date: date
    end_date: date
    n_routes: int
    n_stops: int
    n_trips: int
    n_stop_times: int


def current_feed(db_url: str) -> FeedInfo | None:
    with psycopg.connect(plain_url(db_url)) as conn:
        row = conn.execute(f"SELECT {_FEED_COLS} FROM gtfs.feed LIMIT 1").fetchone()
    return FeedInfo(*row) if row else None


_INDEXES = """
    SELECT i.relname, pg_get_indexdef(x.indexrelid)
    FROM pg_index x
    JOIN pg_class i ON i.oid = x.indexrelid
    JOIN pg_class c ON c.oid = x.indrelid
    WHERE c.relnamespace = %s::regnamespace"""


def _index_shape(name: str, definition: str, schema: str) -> str:
    """The index definition without its name and schema, to pair an index with its copy."""
    shape = definition.replace(f" INDEX {name} ON ", " INDEX ON ", 1)
    return re.sub(rf"\b{schema}\.", "SCHEMA.", shape)


def _copy_index_names(cur: psycopg.Cursor) -> None:
    """LIKE ... INCLUDING ALL gives copied indexes generated names (stops_pkey); rename
    them to the migration's names (pk_stops) so later migrations can refer to them.
    Renaming an index also renames the constraint it backs."""
    original: dict[str, str] = {}
    for name, definition in cur.execute(_INDEXES, ("gtfs",)).fetchall():
        shape = _index_shape(name, definition, "gtfs")
        if shape in original:
            raise LoadError(f"gtfs has two identical indexes: {original[shape]} and {name}")
        original[shape] = name
    for name, definition in cur.execute(_INDEXES, ("gtfs_new",)).fetchall():
        wanted = original.get(_index_shape(name, definition, "gtfs_new"))
        if wanted is None:
            raise LoadError(f"no matching index in gtfs for gtfs_new.{name}")
        if wanted != name:
            cur.execute(f'ALTER INDEX gtfs_new."{name}" RENAME TO "{wanted}"')


def _copy(cur: psycopg.Cursor, table: str, rows: Iterable[tuple]) -> None:
    with cur.copy(f"COPY gtfs_new.{table} ({COLUMNS[table]}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)


def _scalar(cur: psycopg.Cursor, sql: str):
    return cur.execute(sql).fetchone()[0]


def _verify(cur: psycopg.Cursor, today: date, previous: FeedInfo | None, allow_shrink: bool):
    unknown_stops = _scalar(
        cur,
        """SELECT count(DISTINCT st.stop_id) FROM gtfs_new.stop_times st
           WHERE NOT EXISTS (SELECT 1 FROM gtfs_new.stops s WHERE s.id = st.stop_id)""",
    )
    if unknown_stops:
        raise LoadError(f"stop times refer to {unknown_stops} unknown stop(s)")
    unknown_services = _scalar(
        cur,
        """SELECT count(DISTINCT t.service_id) FROM gtfs_new.trips t
           WHERE NOT EXISTS (SELECT 1 FROM gtfs_new.calendar c
                             WHERE c.service_id = t.service_id)""",
    )
    if unknown_services:
        raise LoadError(f"trips refer to {unknown_services} unknown service(s) in calendar")
    start, end = cur.execute(
        "SELECT min(start_date), max(end_date) FROM gtfs_new.calendar"
    ).fetchone()
    if start is None or not start <= today <= end:
        raise LoadError(f"feed covers {start}..{end}, not today ({today})")
    n_routes = _scalar(cur, "SELECT count(*) FROM gtfs_new.routes")
    if n_routes == 0:
        raise LoadError("feed has no bus routes")
    if previous and n_routes < previous.n_routes / 2 and not allow_shrink:
        raise LoadError(
            f"feed would shrink bus routes from {previous.n_routes} to {n_routes}; "
            "use --allow-shrink if this is a real cut in service"
        )
    return start, end


def load(
    db_url: str,
    feed_path: Path,
    *,
    today: date,
    last_modified: datetime | None = None,
    allow_shrink: bool = False,
) -> FeedInfo:
    """Load `feed_path` and swap it in. Raises FeedError (bad file) or LoadError."""
    feed = Feed(feed_path)  # fails early on a bad zip or missing files
    with psycopg.connect(plain_url(db_url), autocommit=True) as conn:
        if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOAD_LOCK_KEY,)).fetchone()[0]:
            raise LoadError("another timetable load is running")
        try:
            previous = current_feed(db_url)
            info = _build(conn, feed, today, last_modified, previous, allow_shrink)
            _swap(conn)
            return info
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOAD_LOCK_KEY,))


def _drop_schema(conn: psycopg.Connection, schema: str) -> None:
    """DROP SCHEMA, giving up after DROP_LOCK_TIMEOUT if readers still use its tables."""
    with conn.transaction():
        conn.execute(f"SET LOCAL lock_timeout = '{DROP_LOCK_TIMEOUT}'")
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


def _discard_new(conn: psycopg.Connection) -> None:
    try:
        _drop_schema(conn, "gtfs_new")
    except psycopg.Error as exc:  # the next load drops it first
        log.warning("Could not drop gtfs_new after a failed load: %s", exc)


def _build(conn, feed, today, last_modified, previous, allow_shrink) -> FeedInfo:
    try:
        _drop_schema(conn, "gtfs_old")  # left by a swap whose drop timed out
        _drop_schema(conn, "gtfs_new")  # left by an interrupted load
    except psycopg.errors.LockNotAvailable as exc:
        raise LoadError(f"an old timetable copy is still in use, try again later: {exc}") from exc
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("CREATE SCHEMA gtfs_new")
            for t in TABLES:
                cur.execute(f"CREATE TABLE gtfs_new.{t} (LIKE gtfs.{t} INCLUDING ALL)")
            _copy_index_names(cur)
            line_refs: set[int] = set()
            trip_ids: set[str] = set()
            _copy(cur, "routes", (r for r in feed.routes() if not line_refs.add(r[0])))
            _copy(cur, "stops", feed.stops())
            _copy(cur, "calendar", feed.calendar())
            shape_ids: set[str] = set()

            def trips():
                for trip in feed.trips(line_refs):
                    trip_ids.add(trip[0])
                    if trip[5]:
                        shape_ids.add(trip[5])
                    yield trip

            _copy(cur, "trips", trips())
            _copy(cur, "stop_times", feed.stop_times(trip_ids))
            _copy(cur, "shapes", feed.shapes(shape_ids))
            for sql in _PRUNE:
                cur.execute(sql)
            start, end = _verify(cur, today, previous, allow_shrink)
            # Make the new copy query-ready before the swap instead of waiting for
            # autovacuum: GIN indexes (stop search) hold copied rows in a pending list the
            # planner avoids (~200 ms vs ~8 ms per search), and fresh tables have no stats.
            cur.execute(_FLUSH_GIN_PENDING)
            for t in TABLES:
                cur.execute(f"ANALYZE gtfs_new.{t}")
            cur.execute(_FIRST_STOPS)
            cur.execute("ANALYZE gtfs_new.line_first_stops")
            row = cur.execute(
                f"""INSERT INTO gtfs_new.feed ({_FEED_COLS})
                    SELECT %s, now(), %s, %s,
                      (SELECT count(*) FROM gtfs_new.routes),
                      (SELECT count(*) FROM gtfs_new.stops),
                      (SELECT count(*) FROM gtfs_new.trips),
                      (SELECT count(*) FROM gtfs_new.stop_times)
                    RETURNING {_FEED_COLS}""",
                (last_modified, start, end),
            ).fetchone()
            return FeedInfo(*row)
    except psycopg.errors.UniqueViolation as exc:
        _discard_new(conn)
        detail = exc.diag.message_detail or str(exc)
        raise LoadError(f"duplicate key in the feed: {detail}") from exc
    except psycopg.Error as exc:
        _discard_new(conn)
        raise LoadError(f"database error while loading: {exc}") from exc
    except BaseException:
        _discard_new(conn)
        raise


def _swap(conn: psycopg.Connection) -> None:
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout = '5s'")
            conn.execute("ALTER SCHEMA gtfs RENAME TO gtfs_old")
            conn.execute("ALTER SCHEMA gtfs_new RENAME TO gtfs")
    except psycopg.Error as exc:
        _discard_new(conn)
        raise LoadError(f"could not swap in the new timetable: {exc}") from exc
    # The new timetable is live. Dropping the old copy waits for its readers; if they
    # hold on past DROP_LOCK_TIMEOUT, leave it for the next load to drop.
    try:
        _drop_schema(conn, "gtfs_old")
    except psycopg.Error as exc:
        log.warning("Old timetable still in use, left as gtfs_old for the next load: %s", exc)
