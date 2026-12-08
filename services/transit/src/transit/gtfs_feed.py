"""The Ministry of Transport GTFS timetable file: the only code that knows its URL,
file names and columns (as stride.py is for Stride).

`Feed` reads the zip streaming (never extracted to disk) and yields rows as tuples
in the column order of the `gtfs.*` tables, ready for COPY. Buses only.
"""

import csv
import io
import logging
import re
import zipfile
import zlib
from array import array
from collections.abc import Iterator
from datetime import UTC, date, datetime
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from typing import Literal

import httpx

log = logging.getLogger(__name__)

REQUIRED_FILES = ("routes.txt", "stops.txt", "calendar.txt", "trips.txt", "stop_times.txt")
BUS_ROUTE_TYPE = "3"  # spec §2: buses only (no trains, light rail, ferries, on-demand)

_TIME = re.compile(r"^(\d{1,2}):([0-5]\d):([0-5]\d)$")
_CITY = re.compile(r"עיר:\s*(.*?)\s*(?:רציף:|קומה:|$)")
_WEEKDAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")


class FeedError(Exception):
    pass


class DownloadError(Exception):
    pass


def download(
    url: str, dest: Path, *, if_modified_since: datetime | None, timeout_s: float
) -> datetime | Literal["not-modified"] | None:
    """Stream the feed to `dest`. Returns its Last-Modified (or None), or "not-modified"
    when the server answers 304 to If-Modified-Since. Any failure removes `dest`."""
    headers = {}
    if if_modified_since is not None:
        # Postgres returns it in the session time zone; HTTP dates must be GMT.
        headers["If-Modified-Since"] = format_datetime(
            if_modified_since.astimezone(UTC), usegmt=True
        )
    try:
        with httpx.stream(
            "GET", url, headers=headers, timeout=timeout_s, follow_redirects=True
        ) as resp:
            if resp.status_code == 304:
                return "not-modified"
            if resp.status_code != 200:
                raise DownloadError(f"download failed: HTTP {resp.status_code} from {url}")
            with dest.open("wb") as f:
                for chunk in resp.iter_bytes():
                    f.write(chunk)
            last_modified = resp.headers.get("Last-Modified")
    except httpx.HTTPError as exc:
        dest.unlink(missing_ok=True)
        raise DownloadError(f"download failed: {type(exc).__name__}: {exc}") from exc
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return parsedate_to_datetime(last_modified) if last_modified else None


def parse_gtfs_time(value: str) -> int:
    """'H:MM:SS' or 'HH:MM:SS' (hours may exceed 24) -> seconds since service-day midnight."""
    m = _TIME.match(value)
    if not m:
        raise FeedError(f"bad GTFS time {value!r}")
    h, mi, s = (int(g) for g in m.groups())
    return h * 3600 + mi * 60 + s


def _date(value: str) -> date:
    return date(int(value[:4]), int(value[4:6]), int(value[6:8]))


def _city(stop_desc: str) -> str | None:
    """The city in stop_desc ("רחוב: ... עיר: <city> רציף: ... קומה: ..."), or None."""
    m = _CITY.search(stop_desc)
    return (m.group(1).strip() or None) if m else None


def _small(value: str) -> int:
    return int(value) if value else 0


class Feed:
    def __init__(self, path: Path) -> None:
        try:
            self._zip = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError) as exc:
            raise FeedError(f"{path.name} is not a readable zip: {exc}") from exc
        names = set(self._zip.namelist())
        missing = [f for f in REQUIRED_FILES if f not in names]
        if missing:
            raise FeedError(f"feed is missing {', '.join(missing)}")

    def _rows(self, name: str) -> Iterator[dict[str, str]]:
        with self._zip.open(name) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
            yield from csv.DictReader(text)

    def _read(self, name: str, convert) -> Iterator[tuple]:
        """Yield convert(row) for each row, naming the file and line on bad data."""
        for line, row in enumerate(self._rows(name), start=2):
            try:
                out = convert(row)
            except (FeedError, ValueError, KeyError) as exc:
                raise FeedError(f"{name} line {line}: {exc}") from exc
            if out is not None:
                yield out

    def routes(self) -> Iterator[tuple]:
        def conv(r: dict[str, str]) -> tuple | None:
            if r["route_type"] != BUS_ROUTE_TYPE:
                return None
            return (
                int(r["route_id"]),
                int(r["agency_id"]),
                r["route_short_name"],
                r["route_long_name"],
            )

        return self._read("routes.txt", conv)

    def translations(self) -> dict[str, str]:
        """Hebrew text -> English, from translations.txt (optional file)."""
        if "translations.txt" not in self._zip.namelist():
            return {}
        return {
            r["trans_id"]: r["translation"]
            for r in self._rows("translations.txt")
            if r["lang"].upper() == "EN" and r["translation"]
        }

    def stops(self) -> Iterator[tuple]:
        """All stop rows with a code, stations included (buses stop at some station rows),
        plus English name and city. The loader keeps only stops that kept stop times use."""
        english = self.translations()

        def conv(r: dict[str, str]) -> tuple | None:
            if not r["stop_code"]:
                return None  # entrances and nodes have no code; buses never stop there
            name = r["stop_name"]
            city = _city(r.get("stop_desc", ""))
            return (
                int(r["stop_id"]),
                int(r["stop_code"]),
                name,
                float(r["stop_lat"]),
                float(r["stop_lon"]),
                english.get(name),
                city,
                english.get(city) if city else None,
            )

        return self._read("stops.txt", conv)

    def calendar(self) -> Iterator[tuple]:
        def conv(r: dict[str, str]) -> tuple:
            days = tuple(r[d] == "1" for d in _WEEKDAYS)
            return (int(r["service_id"]), *days, _date(r["start_date"]), _date(r["end_date"]))

        return self._read("calendar.txt", conv)

    def trips(self, line_refs: set[int]) -> Iterator[tuple]:
        def conv(r: dict[str, str]) -> tuple | None:
            line_ref = int(r["route_id"])
            if line_ref not in line_refs:
                return None
            direction = int(r["direction_id"]) if r.get("direction_id") else None
            return (
                r["trip_id"],
                line_ref,
                int(r["service_id"]),
                r.get("trip_headsign", ""),
                direction,
                r.get("shape_id") or None,
            )

        return self._read("trips.txt", conv)

    def shapes(self, ids: set[str]) -> Iterator[tuple[str, list[float], list[float]]]:
        """(shape_id, lats, lons) in point order, from shapes.txt (optional file). The
        road line is a nicety, so a broken row is skipped rather than failing the load."""
        if "shapes.txt" not in self._zip.namelist():
            return
        # ~7 million rows: packed arrays, not Python objects (sequence, lat, lon).
        found: dict[str, tuple[array, array, array]] = {}
        try:
            for row in self._rows("shapes.txt"):
                shape_id = row.get("shape_id")
                if shape_id not in ids:
                    continue
                try:
                    seq = int(row["shape_pt_sequence"])
                    lat, lon = float(row["shape_pt_lat"]), float(row["shape_pt_lon"])
                    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                        continue
                    points = found.get(shape_id)
                    if points is None:
                        points = found[shape_id] = (array("q"), array("f"), array("f"))
                    points[0].append(seq)
                    points[1].append(lat)
                    points[2].append(lon)
                except KeyError, TypeError, ValueError, OverflowError:
                    continue
        except (UnicodeDecodeError, csv.Error, zipfile.BadZipFile, zlib.error) as exc:
            log.warning("shapes.txt is unreadable, loading without road routes: %s", exc)
            return
        for shape_id, (seqs, lats, lons) in found.items():
            if len(seqs) < 2:
                continue  # one point is not a line
            order = sorted(range(len(seqs)), key=seqs.__getitem__)
            yield shape_id, [lats[i] for i in order], [lons[i] for i in order]

    def stop_times(self, trip_ids: set[str]) -> Iterator[tuple]:
        def conv(r: dict[str, str]) -> tuple | None:
            if r["trip_id"] not in trip_ids:
                return None
            return (
                r["trip_id"],
                int(r["stop_sequence"]),
                int(r["stop_id"]),
                parse_gtfs_time(r["arrival_time"]),
                parse_gtfs_time(r["departure_time"]),
                _small(r.get("pickup_type", "")),
                _small(r.get("drop_off_type", "")),
            )

        return self._read("stop_times.txt", conv)
