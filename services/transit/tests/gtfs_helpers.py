"""Build GTFS zips from the hand-made fixture in fixtures/gtfs/tiny/.

The tiny feed: bus routes 101 and 102, train route 900; stops 10-16 plus station
row 90 (same code as stop 10); trip t3 runs past midnight (24:30:00).
Step 4's planner tests reuse it.
"""

import zipfile
from pathlib import Path

TINY = Path(__file__).parent / "fixtures" / "gtfs" / "tiny"


def make_feed(
    tmp_path: Path,
    replace: dict[str, str] | None = None,
    drop: tuple[str, ...] = (),
    name: str = "feed.zip",
) -> Path:
    """Zip the tiny feed; `replace` swaps whole files' text, `drop` leaves files out."""
    replace = replace or {}
    out = tmp_path / name
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for src in sorted(TINY.glob("*.txt")):
            if src.name in drop:
                continue
            data = replace[src.name].encode() if src.name in replace else src.read_bytes()
            z.writestr(src.name, data)
    return out


def tiny_text(name: str) -> str:
    """A fixture file's text (BOM removed), for building a `replace` variant."""
    return (TINY / name).read_text(encoding="utf-8-sig", newline="")  # keep CRLF as written
