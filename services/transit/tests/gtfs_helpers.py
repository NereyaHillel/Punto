"""Build GTFS zips from the hand-made fixture in fixtures/gtfs/tiny/.

The tiny feed: bus routes 101 and 102, train route 900; stops 10-16 plus station
row 90 (same code as stop 10); trip t3 runs past midnight (24:30:00).

The planner feed (fixtures/gtfs/planner/, step 4): stops, lines and times with
known trip-planning answers; see docs/superpowers/plans/2026-12-07-trip-planner.md.
"""

import zipfile
from pathlib import Path

TINY = Path(__file__).parent / "fixtures" / "gtfs" / "tiny"
PLANNER = Path(__file__).parent / "fixtures" / "gtfs" / "planner"
# One real trip of line 40 (2026-12-07), copied from the Ministry feed for live matching.
LIVE = Path(__file__).parent / "fixtures" / "gtfs" / "live"
# Trips with changes (transfers design): known journeys between O (32.0, 34.8) and D (32.1, 34.8).
JOURNEYS = Path(__file__).parent / "fixtures" / "gtfs" / "journeys"


def make_feed(
    tmp_path: Path,
    replace: dict[str, str] | None = None,
    drop: tuple[str, ...] = (),
    name: str = "feed.zip",
    source: Path = TINY,
) -> Path:
    """Zip a fixture feed (default: tiny); `replace` swaps whole files' text (or adds a
    file the fixture lacks), `drop` leaves files out."""
    replace = replace or {}
    out = tmp_path / name
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for src in sorted(source.glob("*.txt")):
            if src.name in drop:
                continue
            data = replace[src.name].encode() if src.name in replace else src.read_bytes()
            z.writestr(src.name, data)
        for name_, text in replace.items():
            if not (source / name_).exists():
                z.writestr(name_, text)
    return out


SHAPES = (
    "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
    "s1,32.08,34.795,3\n"
    "s1,32.07,34.79,1\n"  # out of order
    "s1,32.0745,34.792,2\n"
    "s1,oops,34.79,4\n"  # broken row
    "s1,999,34.79,5\n"  # not a latitude
    "s2,32.0,34.8,1\n"  # one point is not a line
    "zz,32.0,34.8,1\nzz,32.1,34.9,2\n"  # a train's shape
)


def tiny_text(name: str) -> str:
    """A fixture file's text (BOM removed), for building a `replace` variant."""
    return (TINY / name).read_text(encoding="utf-8-sig", newline="")  # keep CRLF as written
