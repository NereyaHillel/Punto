"""Copy the ride history's days from S3 into our own database: `python -m
transit.import_history [--dir PATH]`. punto-history.timer runs it at every boot and then
every half hour, and every deploy runs it before the restart
(docs/superpowers/specs/2026-12-22-ride-history-design.md).

The newest `reliability_window_days` days are kept. An old day goes only when a newer one
has come, so a week without downloads doesn't empty the cards.

Exit 0: everything there is has been imported. Exit 1: a day failed, or the disk is nearly
full; the days that were here stay.
"""

import argparse
import gzip
import hashlib
import logging
import shutil
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import boto3
import psycopg
from botocore.exceptions import BotoCoreError, ClientError

from transit.history_store import DAYS, DirStore, Manifest, S3Store, Store
from transit.migrate import plain_url
from transit.settings import Settings, get_settings

log = logging.getLogger(__name__)

IMPORT_LOCK_KEY = 7203002  # one import at a time (a deploy and the timer may meet)
SWAP_LOCK_TIMEOUT = "5s"  # never keep riders waiting for longer; the next run tries again


class ImportFailed(Exception):
    pass


def _free_gb() -> float:
    return shutil.disk_usage("/").free / 1e9


def import_days(
    db_url: str,
    store: Store,
    settings: Settings,
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    free_gb: Callable[[], float] = _free_gb,
) -> list[date]:
    """Bring in the days that are missing here or have a newer file, newest first."""
    window = settings.reliability_window_days
    done, failed = [], []
    with psycopg.connect(plain_url(db_url), autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (IMPORT_LOCK_KEY,))
        here = dict(conn.execute("SELECT day, revision FROM history_days").fetchall())
        there = {
            date.fromisoformat(key.removeprefix(DAYS).removesuffix(".json"))
            for key in store.keys(DAYS)
            if key.endswith(".json")
        }
        for day in sorted(there | set(here), reverse=True)[:window]:
            manifest = _manifest(store, day) if day in there else None
            if manifest is None or here.get(day, 0) >= manifest.revision:
                continue
            if (free := free_gb()) < settings.history_min_free_gb:
                failed.append(f"{day}: only {free:.1f} GB free on the disk")
                break
            try:
                _import(conn, store, day, manifest, window=window, now=now())
            except (ImportFailed, psycopg.Error) as exc:
                log.error("%s: not imported: %s", day, exc)
                failed.append(f"{day}: {exc}")
            else:
                done.append(day)
    if failed:
        raise ImportFailed("; ".join(failed))
    return done


def _manifest(store: Store, day: date) -> Manifest | None:
    data = store.get(f"{DAYS}{day}.json")
    return Manifest.read(data) if data else None


def _table(day: date, revision: int) -> str:
    return f"ride_history_{day:%Y%m%d}_r{revision}"


def _copy(conn: psycopg.Connection, table: str, data: bytes) -> int:
    with conn.cursor() as cursor:
        with cursor.copy(f"COPY {table} FROM STDIN (FORMAT csv)") as copy:
            copy.write(data)
        return cursor.rowcount


def _import(
    conn: psycopg.Connection,
    store: Store,
    day: date,
    manifest: Manifest,
    *,
    window: int,
    now: datetime,
) -> None:
    started = time.monotonic()
    data = store.get(manifest.key)
    if data is None:
        raise ImportFailed(f"{manifest.key} is gone")
    if hashlib.sha256(data).hexdigest() != manifest.sha256:
        raise ImportFailed(f"{manifest.key} isn't the file its manifest describes")
    table = _table(day, manifest.revision)
    with conn.transaction():
        # A table of its own until it is full: a partition made first would lock every
        # reader out until the copy is done.
        conn.execute(f"CREATE TABLE {table} (LIKE ride_history INCLUDING ALL)")
        conn.execute(f"ALTER TABLE {table} ADD CHECK (day = '{day}')")  # so attaching is instant
        rows = _copy(conn, table, gzip.decompress(data))
        if rows != manifest.n_rows:
            raise ImportFailed(f"{rows} rows instead of {manifest.n_rows}")
        conn.execute(f"ANALYZE {table}")
        conn.execute(f"SET LOCAL lock_timeout = '{SWAP_LOCK_TIMEOUT}'")
        conn.execute(
            """INSERT INTO history_days VALUES (%s, %s, %s, %s) ON CONFLICT (day) DO UPDATE
               SET revision = excluded.revision, n_rows = excluded.n_rows,
                   imported_at = excluded.imported_at""",
            (day, manifest.revision, rows, now),
        )
        conn.execute(
            """DELETE FROM history_days WHERE day NOT IN
               (SELECT day FROM history_days ORDER BY day DESC LIMIT %s)""",
            (window,),
        )
        # Whatever else is attached is this day's old revision or a day that has gone.
        kept = {_table(*row) for row in conn.execute("SELECT day, revision FROM history_days")}
        for (old,) in conn.execute(
            """SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
               WHERE i.inhparent = 'ride_history'::regclass"""
        ).fetchall():
            if old not in kept:
                conn.execute(f"DROP TABLE {old}")
        conn.execute(
            f"ALTER TABLE ride_history ATTACH PARTITION {table}"
            f" FOR VALUES FROM ('{day}') TO ('{day + timedelta(days=1)}')"
        )
    held = conn.execute("SELECT count(*) FROM history_days").fetchone()[0]
    log.info("%s: %d rows in %.0f s; %d days here", day, rows, time.monotonic() - started, held)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m transit.import_history", description=__doc__)
    parser.add_argument("--dir", type=Path, help="read the days from this folder instead of S3")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    settings = get_settings()
    if args.dir:
        store: Store = DirStore(args.dir)
    elif settings.history_bucket:
        s3 = boto3.client("s3", region_name=settings.history_region)
        store = S3Store(settings.history_bucket, s3)
    else:
        print("HISTORY_BUCKET isn't set: no ride history to import")
        return 0
    try:
        days = import_days(settings.database_url, store, settings)
    except (ImportFailed, psycopg.Error, BotoCoreError, ClientError) as exc:
        log.error("Ride history import failed, the days here stay: %s", exc)
        return 1
    log.info("Imported %d days", len(days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
