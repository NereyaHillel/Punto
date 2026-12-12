"""Stop search over the `gtfs` timetable: by text (Hebrew or English, typo-tolerant,
pg_trgm), by sign code, or by map bounding box.

Results are one per stop code (a boarding place; a station's platforms share a
code): position = average of its platforms, names and city from the platform
with the lowest id. All user text is passed as bind parameters.
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from transit.problems import Problem

ISRAEL_LON = (34.0, 36.0)
ISRAEL_LAT = (29.0, 34.0)


@dataclass(frozen=True)
class StopResult:
    code: int
    name_he: str
    name_en: str | None
    city_he: str | None
    city_en: str | None
    lat: float
    lon: float
    platforms: int


@dataclass(frozen=True)
class TownResult:
    name_he: str
    name_en: str | None
    lat: float  # the average of the town's stops
    lon: float
    stops: int  # its sign codes


@dataclass(frozen=True)
class BBox:
    west: float
    south: float
    east: float
    north: float


def _numbers(value: str, count: int, what: str) -> list[float]:
    parts = value.split(",")
    try:
        numbers = [float(p) for p in parts]
    except ValueError:
        numbers = []
    if len(numbers) != count:
        raise Problem("VALIDATION", 422, f"{what} must be {count} comma-separated numbers")
    return numbers


def in_israel(lat: float, lon: float) -> bool:
    return ISRAEL_LAT[0] <= lat <= ISRAEL_LAT[1] and ISRAEL_LON[0] <= lon <= ISRAEL_LON[1]


def parse_point(value: str, name: str) -> tuple[float, float]:
    """A "lat,lon" query parameter inside Israel."""
    lat, lon = _numbers(value, 2, f"{name} (lat,lon)")
    if not in_israel(lat, lon):
        raise Problem("VALIDATION", 422, f"{name} must be inside Israel")
    return lat, lon


def parse_near(value: str) -> tuple[float, float]:
    return parse_point(value, "near")


def parse_bbox(value: str) -> BBox:
    """The box clamped to Israel's rough bounds: a zoomed-out map viewport often reaches
    past them (the sea, Sinai, Jordan). Only a box with no part in Israel is refused."""
    west, south, east, north = _numbers(value, 4, "bbox (west,south,east,north)")
    if not (west < east and south < north):
        raise Problem("VALIDATION", 422, "bbox needs west < east and south < north")
    west, east = max(west, ISRAEL_LON[0]), min(east, ISRAEL_LON[1])
    south, north = max(south, ISRAEL_LAT[0]), min(north, ISRAEL_LAT[1])
    if not (west <= east and south <= north):
        raise Problem("VALIDATION", 422, "bbox must overlap Israel")
    return BBox(west, south, east, north)


def is_stop_code(q: str) -> bool:
    """ASCII digits only: "²³".isdigit() is True but is no stop code."""
    q = q.strip()
    return q.isascii() and q.isdigit()


# One row per code, from the `picked` CTE's codes (and its optional score / distance).
_GROUPED = """
    SELECT s.code,
           (array_agg(s.name ORDER BY s.id))[1] AS name_he,
           (array_agg(s.name_en ORDER BY s.id))[1] AS name_en,
           (array_agg(s.city_he ORDER BY s.id))[1] AS city_he,
           (array_agg(s.city_en ORDER BY s.id))[1] AS city_en,
           avg(s.lat) AS lat, avg(s.lon) AS lon, count(*) AS platforms
    FROM gtfs.stops s JOIN picked p ON p.code = s.code
    GROUP BY s.code
"""

_SEARCH = f"""
    WITH matched AS (
        SELECT code, greatest(word_similarity(:q, name),
                              coalesce(word_similarity(:q, name_en), 0)) AS score
        FROM gtfs.stops
        WHERE :q <% name OR :q <% name_en
    ),
    picked AS (SELECT code, max(score) AS score FROM matched GROUP BY code),
    grouped AS ({_GROUPED})
    SELECT g.*, round((p.score * 20)::numeric) AS bucket,
           CASE WHEN CAST(:lat AS float8) IS NULL THEN 0
                ELSE power(g.lat - CAST(:lat AS float8), 2)
                     + power((g.lon - CAST(:lon AS float8))
                             * cos(radians(CAST(:lat AS float8))), 2) END AS dist
    FROM grouped g JOIN picked p ON p.code = g.code
    ORDER BY bucket DESC, dist, g.name_he, g.code
    LIMIT :limit
"""

_BY_CODE = f"""
    WITH picked AS (SELECT DISTINCT code FROM gtfs.stops WHERE code = :code),
    grouped AS ({_GROUPED})
    SELECT * FROM grouped
"""

_IN_BBOX = f"""
    WITH picked AS (
        SELECT DISTINCT code FROM gtfs.stops
        WHERE lat BETWEEN :south AND :north AND lon BETWEEN :west AND :east
        ORDER BY code LIMIT :limit
    ),
    grouped AS ({_GROUPED})
    SELECT * FROM grouped ORDER BY code
"""

_TOWNS = """
    SELECT city_he AS name_he, (array_agg(city_en ORDER BY id))[1] AS name_en,
           avg(lat) AS lat, avg(lon) AS lon, count(DISTINCT code) AS stops,
           max(greatest(word_similarity(:q, city_he),
                        coalesce(word_similarity(:q, city_en), 0))) AS score
    FROM gtfs.stops
    WHERE city_he IS NOT NULL AND (:q <% city_he OR :q <% city_en)
    GROUP BY city_he
    ORDER BY score DESC, stops DESC, name_he
    LIMIT :limit
"""

# For the search's transaction only: our similarity threshold for `<%`, and no full
# table scans. Common words ("Central Station") match hundreds of stops, and the
# planner, underestimating word_similarity's cost, would compute it for all 30k stops
# (~250 ms) instead of using the trigram indexes (~20 ms).
SEARCH_SESSION = """
    SELECT set_config('pg_trgm.word_similarity_threshold', :t, true),
           set_config('enable_seqscan', 'off', true)"""

_FIELDS = ("code", "name_he", "name_en", "city_he", "city_en", "lat", "lon", "platforms")


def _results(rows) -> list[StopResult]:
    return [StopResult(**{f: getattr(r, f) for f in _FIELDS}) for r in rows]


async def search_stops(
    engine: AsyncEngine,
    q: str,
    *,
    limit: int,
    near: tuple[float, float] | None,
    min_similarity: float,
) -> list[StopResult]:
    """By sign code when `q` is all digits, otherwise fuzzy by Hebrew or English name."""
    q = q.strip()
    async with engine.connect() as conn:
        if is_stop_code(q):
            rows = await conn.execute(text(_BY_CODE), {"code": int(q)})
            return _results(rows)
        await conn.execute(text(SEARCH_SESSION), {"t": str(min_similarity)})
        lat, lon = near if near else (None, None)
        rows = await conn.execute(text(_SEARCH), {"q": q, "limit": limit, "lat": lat, "lon": lon})
        return _results(rows)


async def stops_in_bbox(
    engine: AsyncEngine, bbox: BBox, *, limit: int
) -> tuple[list[StopResult], bool]:
    """Stop codes with a platform inside the box, by code; truncated if more than `limit`."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(_IN_BBOX),
            {
                "west": bbox.west,
                "south": bbox.south,
                "east": bbox.east,
                "north": bbox.north,
                "limit": limit + 1,
            },
        )
        results = _results(rows)
    return results[:limit], len(results) > limit


async def search_towns(
    engine: AsyncEngine, q: str, *, limit: int, min_similarity: float
) -> list[TownResult]:
    """Towns whose name (Hebrew or English, as the timetable spells it) matches `q`, best
    first. A stop code names no town."""
    q = q.strip()
    if is_stop_code(q) or limit <= 0:
        return []
    async with engine.connect() as conn:
        await conn.execute(text(SEARCH_SESSION), {"t": str(min_similarity)})
        rows = await conn.execute(text(_TOWNS), {"q": q, "limit": limit})
        return [TownResult(r.name_he, r.name_en, r.lat, r.lon, r.stops) for r in rows]
