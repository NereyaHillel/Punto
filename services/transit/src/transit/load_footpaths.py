"""Real change walks: `python -m transit.load_footpaths [--force]` (walking-routes design).

For every pair of stops within transfer_walk_max_m straight line (the candidates the
planner has always used), asks our OSRM for the walking distance. A pair is kept when its
real walk is at most transfer_walk_max_real_m and dropped when longer; a pair OSRM can't
answer keeps the straight-line estimate (`real = false`). Both tables are written in one
transaction, stamped with the feed (gtfs.feed.loaded_at) and OSRM build they came from,
so the journey store never mixes them with another feed's stop_ids.

Runs after each timetable load and walking refresh (punto-footpaths.service). Skips when
the feed and build haven't changed since the last run.
Exit 0: written, skipped, or no OSRM build yet. Exit 1: OSRM unavailable or the job
failed; the previous footpaths stay.
"""

import argparse
import asyncio
import logging
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.db import make_engine
from transit.journeys.timetable import close_pairs, near_cells
from transit.planner import walk
from transit.settings import Settings, get_settings
from transit.trip_candidates import Point, WalkRule
from transit.walking import WalkingClient, WalkingUnavailable

log = logging.getLogger(__name__)


def current_build(walking_dir: Path) -> str | None:
    """The OSRM build punto-osrm serves (where `current` points), None when there's none."""
    link = walking_dir / "current"
    if not link.is_symlink() or not link.exists():
        return None
    return Path(os.readlink(link)).name


async def _stamp(engine: AsyncEngine):
    async with engine.connect() as conn:
        loaded_at = (await conn.execute(text("SELECT loaded_at FROM gtfs.feed LIMIT 1"))).scalar()
        run = (
            await conn.execute(text("SELECT feed_loaded_at, osrm_build FROM walking.footpaths_run"))
        ).one_or_none()
    return loaded_at, run


WRITE_CHUNK = 10_000  # rows per INSERT batch


async def compute_footpaths(
    engine: AsyncEngine,
    walking: WalkingClient,
    settings: Settings,
    *,
    force: bool = False,
    build: str | None,
) -> Literal["written", "skipped"]:
    loaded_at, run = await _stamp(engine)
    if loaded_at is None:
        return "skipped"  # no timetable loaded yet
    if not force and run is not None and (run.feed_loaded_at, run.osrm_build) == (loaded_at, build):
        return "skipped"
    for _ in range(3):
        await _compute(engine, walking, settings, loaded_at, build)
        # A timetable load that ended meanwhile couldn't start this job again (systemd
        # ignores a start of a running oneshot): its feed is computed here instead.
        now_loaded, _run_row = await _stamp(engine)
        if now_loaded == loaded_at:
            break
        loaded_at = now_loaded
    return "written"


async def _compute(engine, walking, settings: Settings, loaded_at: datetime, build) -> None:
    started = time.monotonic()
    async with engine.connect() as conn:
        stops = (await conn.execute(text("SELECT id, lat, lon FROM gtfs.stops ORDER BY id"))).all()
    ids = [s.id for s in stops]
    lats = np.array([s.lat for s in stops], dtype=np.float64)
    lons = np.array([s.lon for s in stops], dtype=np.float64)
    rule = WalkRule(settings.walk_detour_factor, settings.walk_speed_kmh)
    radius = settings.transfer_walk_max_m

    def point(i: int) -> Point:
        return Point(float(lats[i]), float(lons[i]))

    rows: list[dict] = []
    n_real = n_dropped = 0
    for members, others in near_cells(lats, lons, radius):
        pairs = list(close_pairs(lats, lons, members, others, radius))
        if not pairs:
            continue
        src = sorted({i for i, _, _ in pairs})
        dst = sorted({j for _, j, _ in pairs})
        table = await walking.table([point(i) for i in src], [point(j) for j in dst])
        row_of, col_of = {s: k for k, s in enumerate(src)}, {d: k for k, d in enumerate(dst)}
        for i, j, straight in pairs:
            real = table[row_of[i]][col_of[j]]
            if real is None:
                distance, is_real = walk(straight, rule).walk_m, False
            elif real <= settings.transfer_walk_max_real_m:
                distance, is_real = round(real), True
                n_real += 1
            else:
                n_dropped += 1
                continue
            rows.append({"a": ids[i], "b": ids[j], "d": distance, "r": is_real})

    async with engine.begin() as conn:
        # Hundreds of thousands of rows: past make_engine's 2 s statement limit.
        await conn.execute(text("SELECT set_config('statement_timeout', '0', true)"))
        await conn.execute(text("DELETE FROM walking.footpaths"))
        for k in range(0, len(rows), WRITE_CHUNK):
            await conn.execute(
                text(
                    "INSERT INTO walking.footpaths (from_stop, to_stop, distance_m, real)"
                    " VALUES (:a, :b, :d, :r)"
                ),
                rows[k : k + WRITE_CHUNK],
            )
        await conn.execute(text("DELETE FROM walking.footpaths_run"))
        await conn.execute(
            text(
                "INSERT INTO walking.footpaths_run (feed_loaded_at, computed_at, osrm_build)"
                " VALUES (:f, :c, :b)"
            ),
            {"f": loaded_at, "c": datetime.now(UTC), "b": build},
        )
    log.info(
        "footpaths: %d kept (%d real), %d dropped as too long, in %.0f s",
        len(rows),
        n_real,
        n_dropped,
        time.monotonic() - started,
    )


async def _run(settings: Settings, force: bool, build: str) -> str:
    engine = make_engine(settings.database_url)
    walking = WalkingClient.from_settings(settings)
    try:
        return await compute_footpaths(engine, walking, settings, force=force, build=build)
    finally:
        await walking.aclose()
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m transit.load_footpaths", description=__doc__)
    p.add_argument("--force", action="store_true", help="compute even if nothing changed")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = get_settings()
    build = current_build(Path(settings.walking_dir))
    if build is None:
        print("no walking engine built yet: footpaths stay as they are")
        return 0
    try:
        result = asyncio.run(_run(settings, args.force, build))
    except WalkingUnavailable as exc:
        print(f"walking engine unavailable ({exc}): the previous footpaths stay")
        return 1
    print(f"footpaths {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
