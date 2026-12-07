"""Load the bus timetable: `python -m transit.load_timetable [--file PATH] [--force]
[--allow-shrink]`. Run nightly at 05:30 Asia/Jerusalem (step 14 systemd timer).

Downloads the Ministry of Transport GTFS file only if it changed since the last
load (If-Modified-Since), then loads it atomically (see timetable.py).
Exit 0: loaded, or not modified. Exit 1: download, file or load failed; the
previous timetable stays in place.
"""

import argparse
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from transit.gtfs_feed import DownloadError, FeedError, download
from transit.settings import get_settings
from transit.timetable import FeedInfo, LoadError, current_feed, load

ISRAEL = ZoneInfo("Asia/Jerusalem")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m transit.load_timetable", description=__doc__)
    p.add_argument("--file", type=Path, help="load this GTFS zip instead of downloading")
    p.add_argument("--force", action="store_true", help="download even if not modified")
    p.add_argument(
        "--allow-shrink",
        action="store_true",
        help="accept a feed with fewer than half the previous bus routes",
    )
    return p


def _summary(info: FeedInfo) -> str:
    return (
        f"Loaded {info.n_routes} routes, {info.n_stops} stops, {info.n_trips} trips, "
        f"{info.n_stop_times} stop times; service {info.start_date}..{info.end_date}"
    )


def main(argv: list[str] | None = None, *, today: date | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = get_settings()
    db = settings.database_url
    today = today or datetime.now(ISRAEL).date()
    try:
        if args.file:
            info = load(db, args.file, today=today, allow_shrink=args.allow_shrink)
        else:
            previous = current_feed(db)
            since = None if args.force or previous is None else previous.last_modified
            with tempfile.TemporaryDirectory(prefix="punto-gtfs-") as tmp:
                dest = Path(tmp) / "gtfs.zip"
                result = download(
                    settings.gtfs_url,
                    dest,
                    if_modified_since=since,
                    timeout_s=settings.gtfs_timeout_s,
                )
                if result == "not-modified":
                    print("Timetable not modified since the last load")
                    return 0
                info = load(
                    db, dest, today=today, last_modified=result, allow_shrink=args.allow_shrink
                )
    except (DownloadError, FeedError, LoadError, psycopg.OperationalError) as exc:
        print(f"Timetable load failed, previous timetable kept: {exc}", file=sys.stderr)
        return 1
    print(_summary(info))
    return 0


if __name__ == "__main__":
    sys.exit(main())
