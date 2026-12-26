"""Days of ride history for tests, put in the database the way the server does it."""

import csv
import gzip
import hashlib
import io
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from transit.history_store import DAYS, DirStore, Manifest, Store
from transit.import_history import import_days
from transit.settings import Settings

type Buses = list[tuple[int, int, int]]  # (start_min, observed_s, planned_s) of each bus
type Day = dict[tuple[int, int], Buses]  # by (line, stop code)


def put_day(store: Store, day: date, pairs: Day, *, revision: int = 1, **wrong) -> Manifest:
    """The day's file and manifest, as download_history leaves them."""
    text = io.StringIO()
    rows = csv.writer(text, lineterminator="\n")
    for (line, code), buses in sorted(pairs.items()):
        lists = ("{" + ",".join(map(str, column)) + "}" for column in zip(*buses, strict=True))
        rows.writerow([line, code, day, *lists])
    data = gzip.compress(text.getvalue().encode(), mtime=0)
    fields = {
        "day": str(day),
        "revision": revision,
        "n_rows": len(pairs),
        "trips": 1,
        "seen": 1,
        "sha256": hashlib.sha256(data).hexdigest(),
        "downloaded_at": "2026-12-22T06:30:00+02:00",
    }
    manifest = Manifest(**(fields | wrong))
    store.put(manifest.key, data)
    store.put(f"{DAYS}{day}.json", manifest.write())
    return manifest


def figure_days(
    pair: tuple[int, int], on: date, start_min: int, planned_s: int, delays: list[int], last: date
) -> dict[date, Day]:
    """A week of history that ends on `last`, with one bus per delay on the day `on`."""
    week = {last - timedelta(days=n): {(1, 1): [(0, 0, 0)]} for n in range(7)}
    return week | {on: {pair: [(start_min, planned_s + d, planned_s) for d in delays]}}


def write_history(
    db_url: str, days: dict[date, Day], *, imported_at: datetime, revision: int = 1
) -> None:
    with tempfile.TemporaryDirectory() as folder:
        store = DirStore(Path(folder))
        for day, pairs in days.items():
            put_day(store, day, pairs, revision=revision)
        settings = Settings(_env_file=None)
        import_days(db_url, store, settings, now=lambda: imported_at, free_gb=lambda: 100)
