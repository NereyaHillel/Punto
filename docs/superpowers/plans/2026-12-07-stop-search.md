# Stop and place search Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `GET /v1/stops?q=` / `?bbox=` and `GET /v1/places?q=` find bus stops (Hebrew and English, typo-tolerant, one result per stop code, with cities) and Nominatim places.

**Architecture:** Migration 004 adds `pg_trgm`, English names and cities to `gtfs.stops`; the step 2 loader fills them from `translations.txt` and `stop_desc`. `stop_search.py` holds the SQL; `nominatim.py` the only Nominatim client (rate limit, wait cap, cache); `api.py` the `/v1` router with pydantic response models.

**Tech Stack:** FastAPI, SQLAlchemy async (`text()` queries), Postgres `pg_trgm`, httpx `AsyncClient`, respx, pytest.

**Spec:** [docs/superpowers/specs/2026-12-07-stop-search-design.md](../specs/2026-12-07-stop-search-design.md); product spec [docs/spec.md](../../spec.md); step 2 code in `services/transit/src/transit/{gtfs_feed,timetable}.py`.

## Global Constraints

- All new routes under `/v1`; errors `application/problem+json` via `transit.problems.Problem` (`VALIDATION` 422).
- `q`: trimmed, 2–100 characters. `limit`: `q` mode 1–50 (default 10); `bbox` mode 1–500 (default 200); `/v1/places` fixed 5 stops + 5 places.
- `bbox` = `west,south,east,north`; `near` = `lat,lon`; all coordinates inside lon 34–36, lat 29–34.
- Match: `greatest(word_similarity(q, name), coalesce(word_similarity(q, name_en), 0)) >= stop_search_min_similarity` (0.4); an all-digit `q` is an exact `code` match.
- One result per `code`: `lat`/`lon` = average of its platforms; names and cities from the platform with the lowest `id`; `platforms` = count.
- Order (`q` mode): `round(score * 20) / 20` desc, then distance to `near` (if given) asc, then `name_he`.
- Nominatim: ≤ 1 request/s per process; skip when the wait would exceed `nominatim_max_wait_s` (1); cache 24 h, 10,000 entries; timeout 5 s; User-Agent setting; params `format=jsonv2&countrycodes=il&limit=5&accept-language=he,en`. Failure or skip → `places_unavailable: true`, never an error.
- Tests never call the network. **Claude never runs `git`**; each task ends with a checkpoint for the user to commit.

## Review Focus

1. Queries containing SQL/LIKE special characters (`%`, `_`, `'`, `\`) are plain text: no error, no wildcard behaviour. *(Task 3)*
2. Surrounding spaces and letter case don't change results (`"  AZRIELI "` = `"azrieli"`). *(Task 3)*
3. A map box covering a whole city returns quickly and says `truncated: true`; a stop exactly on the box edge is included. *(Task 3)*
4. Nominatim answers 200 with unexpected JSON (not a list, items missing `lat`) → bad items skipped, no crash. *(Task 2)*
5. A mixed query (`"Azrieli עזריאלי"`) still finds the stop. *(Task 3)*

---

### Task 1: Migration 004, fixture and loader (English names, cities)

**Files:**
- Create: `services/transit/src/transit/migrations/004_stop_search.sql`
- Modify: `services/transit/src/transit/models.py` (`GtfsStop`: `name_en`, `city_he`, `city_en`, nullable `Text`)
- Modify: `services/transit/src/transit/gtfs_feed.py` (`translations()`, `stops()`), `services/transit/src/transit/timetable.py` (`COLUMNS["stops"]`)
- Modify: fixture `services/transit/tests/fixtures/gtfs/tiny/stops.txt`; create `.../tiny/translations.txt`
- Modify: `services/transit/tests/test_gtfs_feed.py`, `test_timetable.py`, `test_migrations.py`

**Interfaces:**
- Produces: `gtfs.stops` columns, in table order: `id, code, name, lat, lon, name_en, city_he, city_en`. `COLUMNS["stops"]` lists them in that order; `Feed.stops()` yields tuples in that order.
- `Feed.translations() -> dict[str, str]` (Hebrew text → English, `lang` matched case-insensitively against `EN`; `{}` when `translations.txt` is absent).
- City: `re.search(r"עיר:\s*(.*?)\s*(?:רציף:|קומה:|$)", stop_desc)`, group 1 stripped; empty or no match → `None`.

Migration 004:
```sql
CREATE EXTENSION IF NOT EXISTS pg_trgm;
ALTER TABLE gtfs.stops ADD COLUMN name_en TEXT, ADD COLUMN city_he TEXT, ADD COLUMN city_en TEXT;
CREATE INDEX ix_stops_name_trgm ON gtfs.stops USING gin (name gin_trgm_ops);
CREATE INDEX ix_stops_name_en_trgm ON gtfs.stops USING gin (name_en gin_trgm_ops);
CREATE INDEX ix_stops_lat_lon ON gtfs.stops (lat, lon);
```

Fixture (Hebrew names, as in the real feed; `stop_desc` = `רחוב: x עיר: <city> רציף:  קומה: `), same ids, codes and usage as now so step 2 counts stay `(2, 3, 7, 5)`:

| id | code | name | city | lat, lon |
|---|---|---|---|---|
| 10 | 21001 | מרכז | תל אביב יפו | 32.0700, 34.7900 |
| 11 | 21002 | `"קניון עזריאלי, תל אביב"` (quoted comma) | תל אביב יפו | 32.0745, 34.7920 |
| 12 | 21003 | שער צפון | תל אביב יפו | 32.0800, 34.7950 |
| 13 | 21004 | מסוף (no English) | חיפה | **32.8000, 34.9900** (moved to Haifa) |
| 14 | 21005 | שער צפון (same name, other city) | חיפה | **32.7950, 34.9850** (moved to Haifa) |
| 15 | 21006 | לא בשימוש | חיפה | 32.1100, 34.8200 |
| 16 | 29999 | רכבת בלבד | חיפה | 32.7900, 34.9800 |
| 90 | 21001 | מרכז (station) | empty `stop_desc` | 32.0701, 34.7901 |

A variant for platform tests (`c_platforms` fixture in `conftest.py`): the same feed with stop 13's code changed to `21003`.

`translations.txt` (`trans_id,lang,translation`): `מרכז`→`Central`, `קניון עזריאלי, תל אביב`→`Azrieli Mall, Tel Aviv`, `שער צפון`→`North Gate`, `לא בשימוש`→`Unused`, `רכבת בלבד`→`Train Only`, `תל אביב יפו`→`Tel Aviv Yafo`, `חיפה`→`Haifa`; plus one `AR` row (ignored).

- [ ] **Step 1: Update/add tests.** `test_gtfs_feed.py`: `stops[11] == (11, 21002, "קניון עזריאלי, תל אביב", 32.0745, 34.792, "Azrieli Mall, Tel Aviv", "תל אביב יפו", "Tel Aviv Yafo")`; `stops[13][5] is None`; `stops[90][6] is None`; `Feed(make_feed(tmp_path, drop=("translations.txt",))).stops()` gives `None` English for all. `test_migrations.py`: `ALL_VERSIONS` ends with `"004_stop_search"`; `"pg_trgm"` in `select extname from pg_extension`; the three new index names exist on `gtfs.stops`; test-made migrations renumbered `005`/`006`. `test_timetable.py`: after a load, `select name_en, city_he, city_en from gtfs.stops where id = 11` = `("Azrieli Mall, Tel Aviv", "תל אביב יפו", "Tel Aviv Yafo")`; `test_load_keeps_migration_index_names` still passes (now covers the trigram indexes).
- [ ] **Step 2: Run** `uv run --package transit pytest services/transit -q` → the new assertions FAIL.
- [ ] **Step 3: Implement** migration 004, model columns, fixture files, `translations()`, the city parse, `stops()` and `COLUMNS["stops"]`.
- [ ] **Step 4: Run** the suite → all pass; `uv run --package transit python -m transit.migrate` on the dev DB → `Applied: 004_stop_search`.
- [ ] **Step 5: Checkpoint.**

---

### Task 2: Nominatim client

**Files:**
- Create: `services/transit/src/transit/nominatim.py`
- Create: `services/transit/tests/fixtures/nominatim/search__azrieli.json` (+ `.url`)
- Create: `services/transit/tests/test_nominatim.py`
- Modify: `services/transit/src/transit/settings.py`

**Interfaces:**
- Settings: `nominatim_url = "https://nominatim.openstreetmap.org"`, `nominatim_user_agent = "Punto/0.1"`, `nominatim_timeout_s: float = 5`, `nominatim_max_wait_s: float = 1`, `nominatim_cache_hours: float = 24`, `stop_search_min_similarity: float = 0.4`.
- `@dataclass(frozen=True) class NamedPlace: name: str; category: str; lat: float; lon: float` (`category` = `f"{category}/{type}"` from Nominatim jsonv2).
- `class NominatimUnavailable(Exception)`.
- `class NominatimClient`: `__init__(self, *, base_url: str, user_agent: str, timeout_s: float, max_wait_s: float, cache_hours: float, min_interval_s: float = 1.0, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep)`; `async search(self, q: str) -> list[NamedPlace]` (raises `NominatimUnavailable` on timeout, transport error, non-200, or a wait longer than `max_wait_s`); `async aclose(self) -> None`. `NominatimClient.from_settings(settings: Settings) -> NominatimClient`.
- Rate limit by reservation: under an `asyncio.Lock`, `slot = max(now, next_allowed)`; if `slot - now > max_wait_s` → raise; else `next_allowed = slot + min_interval_s`; release the lock, then `sleep(slot - now)`. Cache key `q.strip().casefold()`; entries expire after `cache_hours`; at 10,000 entries drop the oldest. Cache hits skip the rate limit.

- [ ] **Step 0: Record the fixture** once by hand: `curl -s -A "Punto/0.1" "https://nominatim.openstreetmap.org/search?q=Azrieli&format=jsonv2&countrycodes=il&limit=5&accept-language=he,en"`; keep 2 items (a mall and an address) with `display_name, category, type, lat, lon`; write the URL to the `.url` file.
- [ ] **Step 1: Write the failing tests** (respx on `httpx.AsyncClient`; a `FakeClock` with `now` and an async `sleep` that advances it and records durations):

```python
async def test_search_parses_places(): ...  # 2 NamedPlace; category "shop/mall"; request has countrycodes=il, User-Agent
async def test_same_query_cached(): ...  # "Azrieli" then " azrieli " → 1 HTTP call
async def test_cache_expires(): ...  # clock + 25 h → 2nd call goes out
async def test_rate_limit_waits_one_second(): ...  # 2 different queries back to back → sleeps [1.0]
async def test_wait_over_max_skips(): ...  # max_wait_s=1, three queries at once → third raises NominatimUnavailable, made no HTTP call
async def test_500_and_timeout_unavailable(): ...  # respond(500); side_effect httpx.ReadTimeout → NominatimUnavailable
async def test_malformed_items_skipped(): ...  # Review Focus 4: [{"display_name": "x"}] → []; {"error": "x"} → []
```

(Use `pytest-asyncio` in auto mode, or `anyio` via `@pytest.mark.anyio`, whichever the builder adds; add it to the root dev group.)
- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_nominatim.py -q` → FAIL (import error).
- [ ] **Step 3: Implement** `nominatim.py` and the settings.
- [ ] **Step 4: Run** → pass; suite passes.
- [ ] **Step 5: Checkpoint.**

---

### Task 3: Stop search and `GET /v1/stops`

**Files:**
- Create: `services/transit/src/transit/stop_search.py`
- Create: `services/transit/src/transit/api.py`
- Modify: `services/transit/src/transit/main.py` (include `api.router`; create/close the `NominatimClient` in the lifespan as `app.state.nominatim`)
- Create: `services/transit/tests/test_stops_api.py`
- Modify: `services/transit/tests/conftest.py` (fixture `search_client`: `timetable_db` + tiny feed loaded + `make_client` entered)

**Interfaces:**
- `@dataclass(frozen=True) class StopResult: code: int; name_he: str; name_en: str | None; city_he: str | None; city_en: str | None; lat: float; lon: float; platforms: int`
- `@dataclass(frozen=True) class BBox: west: float; south: float; east: float; north: float`
- `parse_bbox(value: str) -> BBox` and `parse_near(value: str) -> tuple[float, float]` (raise `Problem("VALIDATION", 422, …)`).
- `async search_stops(engine: AsyncEngine, q: str, *, limit: int, near: tuple[float, float] | None, min_similarity: float) -> list[StopResult]`
- `async stops_in_bbox(engine: AsyncEngine, bbox: BBox, *, limit: int) -> tuple[list[StopResult], bool]` (bool = truncated; fetch `limit + 1` codes)
- `api.router = APIRouter(prefix="/v1")`; `GET /v1/stops(q: str | None, bbox: str | None, near: str | None, limit: int | None)` → `StopsOut {items: list[StopOut], truncated: bool}`; `StopOut` fields = `StopResult` fields.
- Distance for `near`: equirectangular in SQL, `(lat - :lat)^2 + ((lon - :lon) * cos(radians(:lat)))^2`.
- All user text goes in as bind parameters; no `LIKE` is used.

- [ ] **Step 1: Write the failing tests** (`search_client` loads the tiny feed once per test):

```python
def test_hebrew_partial(c):
    assert codes(c, "q=עזריאלי") == [21002]


def test_english_exact(c):
    assert codes(c, "q=Azrieli") == [21002]


def test_english_typo(c):
    assert codes(c, "q=Azrielli") == [21002]


def test_mixed_query(c):
    assert 21002 in codes(c, "q=Azrieli עזריאלי")  # Review Focus 5


def test_case_and_spaces(c):
    assert codes(c, "q=%20%20AZRIELI%20") == codes(c, "q=azrieli")  # RF 2


def test_code_exact(c):
    assert codes(c, "q=21002") == [21002]
    assert codes(c, "q=99999") == []


def test_same_name_two_cities_and_near(c):
    items = get(c, "q=North Gate&near=32.79,34.98")["items"]  # near Haifa
    assert [(i["code"], i["city_en"]) for i in items] == [
        (21005, "Haifa"),
        (21003, "Tel Aviv Yafo"),
    ]


def test_platforms_grouped(c_platforms):  # feed variant: stop 13 code → 21003
    [item] = get(c_platforms, "q=21003")["items"]
    assert item["platforms"] == 2


def test_no_english_is_null(c):
    assert get(c, "q=מסוף")["items"][0]["name_en"] is None


def test_special_chars_are_text(c):  # RF 1
    for q in ["%25%25", "__", "'x'", "a\\b"]:
        assert c.get(f"/v1/stops?q={q}").status_code == 200


def test_limit(c):
    assert len(get(c, "q=שער צפון&limit=1")["items"]) == 1


@pytest.mark.parametrize(
    "qs",
    [
        "q=a",
        "q=" + "x" * 101,
        "q=ab&bbox=34,31,35,32",
        "",
        "limit=5",
        "q=ab&limit=0",
        "q=ab&limit=51",
        "q=ab&near=1,2",
        "q=ab&near=x",
    ],
)
def test_validation(c, qs):
    assert_problem(c.get(f"/v1/stops?{qs}"), 422, "VALIDATION")


def test_bbox(c):
    assert {i["code"] for i in get(c, "bbox=34.78,32.06,34.80,32.081")["items"]} == {
        21001,
        21002,
        21003,
    }


def test_bbox_edge_inclusive(c):
    assert 21001 in codes(c, "bbox=34.79,32.07,34.80,32.08")  # stop 10 at 32.0700,34.7900; RF 3


def test_bbox_truncated(c):
    body = get(c, "bbox=34.0,29.0,36.0,34.0&limit=2")
    assert len(body["items"]) == 2 and body["truncated"]


@pytest.mark.parametrize(
    "bbox", ["35,31,34,32", "34,32,35,31", "10,31,11,32", "34,31,35", "a,b,c,d"]
)
def test_bbox_validation(c, bbox):
    assert_problem(c.get(f"/v1/stops?bbox={bbox}"), 422, "VALIDATION")
```

(`codes`/`get`/`assert_problem` are small helpers in the test file; `assert_problem` as in `test_problems.py`.)
- [ ] **Step 2: Run** `uv run --package transit pytest services/transit/tests/test_stops_api.py -q` → FAIL (404s / import error).
- [ ] **Step 3: Implement** `stop_search.py`, `api.py`, the `main.py` wiring. Set `pg_trgm.word_similarity_threshold` per query (`SET LOCAL` inside the query's transaction) so the `<%` operator can use the GIN indexes.
- [ ] **Step 4: Run** → pass; suite passes. Check the plan uses the trigram index on the dev DB: `EXPLAIN` the search for `'Azrieli'` shows a Bitmap Index Scan on `ix_stops_name_en_trgm`; time 10 searches, each < 50 ms.
- [ ] **Step 5: Checkpoint.**

---

### Task 4: `GET /v1/places`, versioning test, contract, docs

**Files:**
- Modify: `services/transit/src/transit/api.py`
- Create: `services/transit/tests/test_places_api.py`, `services/transit/tests/test_api_conventions.py`
- Modify: `contracts/openapi/transit.json` (regenerated), `docs/spec.md` (§4 transit REST list), `CLAUDE.md`, `docs/workflow.md` (step 3)

**Interfaces:**
- Consumes: `search_stops` (Task 3), `NominatimClient.search`, `NominatimUnavailable` (Task 2), `app.state.nominatim`.
- `GET /v1/places(q: str, near: str | None)` → `PlacesOut {items: list[StopPlaceOut | NamedPlaceOut], places_unavailable: bool}`; `StopPlaceOut` = `StopOut` + `kind: Literal["stop"]`; `NamedPlaceOut {kind: Literal["place"], name: str, category: str, lat: float, lon: float}`; pydantic discriminated union on `kind`. Up to 5 stops first, then up to 5 places. Stops and Nominatim are queried concurrently (`asyncio.gather`).

- [ ] **Step 1: Write the failing tests:**

```python
def test_places_stops_then_places(c, nominatim_ok):  # respx returns the recorded fixture
    kinds = [i["kind"] for i in get(c, "q=Azrieli")["items"]]
    assert (
        kinds[0] == "stop"
        and "place" in kinds
        and kinds == sorted(kinds, key=lambda k: k != "stop")
    )


def test_places_nominatim_down(c, nominatim_500):
    body = get(c, "q=Azrieli")
    assert body["places_unavailable"] and body["items"][0]["code"] == 21002


def test_places_validation(c):
    assert_problem(c.get("/v1/places?q=a"), 422, "VALIDATION")


# test_api_conventions.py
def test_every_route_is_versioned():
    paths = {r.path for r in create_app().routes}
    assert {p for p in paths if not p.startswith("/v1/")} <= {
        "/health",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
    }


def test_unknown_v1_path_is_problem(c):
    assert_problem(c.get("/v1/nope"), 404, "NOT_FOUND")
```
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `/v1/places`.
- [ ] **Step 4: Run** the suite → pass. Regenerate the contract: `uv run --package transit python -m transit.openapi contracts/openapi/transit.json`; `test_committed_contract_is_current` passes.
- [ ] **Step 5: Docs.** Spec §4 transit REST: `/v1/stops?q=` and `/v1/stops?bbox=` (replacing `/stops/in`), `/v1/places?q=`. CLAUDE.md: "Only `transit/.../nominatim.py` knows Nominatim; a Nominatim failure degrades `/v1/places` to stops only (`places_unavailable`), it is not an error"; the `add-transit-endpoint` skill row removed (replaced by `test_api_conventions.py`). Workflow step 3: endpoints as built; "done when" without `NOT_FOUND` for search; step 14 note: UTF-8 locale, DB owned by the app role.
- [ ] **Step 6: Manual check on the dev DB:** run the load (`load_timetable --force`, ~3 min), start transit, `curl "127.0.0.1:8001/v1/stops?q=Azrieli"`, `?q=עזריאלי`, `?q=21472`, and one `/v1/places?q=Azrieli` against real Nominatim; record results in the design doc.
- [ ] **Step 7: Final CI-equivalent run** (lock, ruff, coverage ≥ 80, contract) and **checkpoint**.
