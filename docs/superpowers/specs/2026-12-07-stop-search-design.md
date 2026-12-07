# Step 3: stop and place search (design)

Workflow step 3 in [docs/workflow.md](../../workflow.md). Spec: FR1, FR2, [§4](../../spec.md#4-service-architecture) (`/stops?q=`, `/stops/in?bbox=`, `/places?q=`), §9 ("transit APIs"). Builds on step 2's `gtfs` schema ([design](2026-12-07-timetable-load-design.md)).

## Intent

Turn what a rider types ("Azrieli", "עזריאלי", "21472", "Dizengoff 50") into stops and addresses, and list the stops in a map view. The assistant uses it to resolve places before planning (FR1); the map uses it to show stops and to let the rider pick between several matches (FR2, "Azrieli Tel Aviv or Jerusalem?").

## Facts (2026-12-07)

- Stop names in `stops.txt` are Hebrew. `translations.txt` (102,873 rows: `trans_id, lang, translation`, langs `HE`/`EN`/`AR`) is keyed by the Hebrew text; **23,568 of 25,589 distinct stop names (92%) have English**. Example: `קניון עזריאלי/דרך מנחם בגין` → `Azrieli Mall/Menahem Begin Road`.
- Loaded today: 30,507 stops, **29,933 distinct codes** (a station's platforms share a code; step 2).
- Local Postgres 16.15; `pg_trgm` 1.6 available; `punto` owns the database, so it can create the (trusted) extension. Database locale `C.UTF-8`: Hebrew trigram matching verified (`word_similarity('עזריאלי', 'קניון עזריאלי/דרך מנחם בגין')` = 1.0; unrelated = 0).
- **City is in `stop_desc`** (`רחוב: … עיר: כפר סבא רציף: … קומה: …`) for 35,316 of 35,392 stops; 1,204 cities, **1,201 with English** in `translations.txt` (`תל אביב יפו` → `Tel Aviv Yafo`).
- The 11 stops named עזריאלי are in Tel Aviv, Hod HaSharon, Ramla and Modi'in, none in Jerusalem: the spec's "Azrieli Tel Aviv or Jerusalem?" is about the malls, which only Nominatim knows as named places.
- Trigram scores on real names: "Azrielli" 0.70, "Azriely" 0.75, "Central station" vs "Tel Aviv Central Bus Station/Platforms" 0.80, unrelated 0.00.
- Nominatim usage policy: max 1 request/s, an identifying User-Agent, **no autocomplete** (no request per keystroke), cache results.

## Goals

- Search in **Hebrew and English** (user decision), tolerant of typos and word order, ranked by closeness.
- One result per **boarding place (stop code)**, with both names; platforms grouped under it.
- Stops in a map bounding box, fast enough for map panning.
- Places = matching stops + street addresses (Nominatim), for the assistant's `find_place` (step 8) and FR2.
- The first `/v1/` endpoints, with a test that keeps every route versioned and every error problem+json (replaces the planned `add-transit-endpoint` skill).

## Non-goals

Arabic; autocomplete on addresses; geocoding without a text query (reverse geocoding); route or line search ("line 5"); the MCP tool itself (step 8); web UI (steps 11–12).

## Anti-goals

- "No results" for a common misspelling of a well-known stop ("Azrielli", "Azriely").
- Calling Nominatim per keystroke, more than once a second, or for a query answered in the last 24 h.
- Sixteen identical results for one station.
- A Nominatim outage taking stop search down with it.

## Approaches (picked: A)

| | A. Fuzzy (`pg_trgm`) | B. Substring (`ILIKE`) | C. Search engine (Meilisearch) |
|---|---|---|---|
| Typos | Yes, ranked | No | Yes |
| Hebrew + English | Yes, no dictionary needed | Yes | Yes |
| Ranking | Similarity | None | Good |
| Cost | One extension, GIN indexes | None | Another service to run and sync |

Picked **A** (user).

## Design

### Data: migration `004_stop_search.sql`

- `CREATE EXTENSION IF NOT EXISTS pg_trgm;` (in `public`; the DB owner may create it: on the EC2 the database must be owned by the app role, noted for step 14).
- `ALTER TABLE gtfs.stops ADD COLUMN name_en TEXT, ADD COLUMN city_he TEXT, ADD COLUMN city_en TEXT;` (nullable: 8% of names and 0.2% of stops lack them). *(City: my call, from the builder check: needed to tell same-named stops apart.)*
- `CREATE INDEX ix_stops_name_trgm ON gtfs.stops USING gin (name gin_trgm_ops);` and the same on `name_en` (`ix_stops_name_en_trgm`).
- `CREATE INDEX ix_stops_lat_lon ON gtfs.stops (lat, lon);` for the bounding box.
- The loader's clone (`LIKE … INCLUDING ALL`) copies these, and step 2's index renaming already pairs indexes by full definition, so the trigram and btree indexes keep their names.

### Loader change (`gtfs_feed.py`, `timetable.py`)

- `Feed.translations() -> dict[str, str]`: Hebrew text → English, from rows with `lang` = `EN` (case-insensitive).
- `Feed.stops()` adds `name_en`, `city_he` (parsed from `stop_desc` after `עיר:`, up to `רציף:`/`קומה:`/end, trimmed; empty → `None`) and `city_en` (translation of `city_he`) to each tuple; `COLUMNS["stops"]` lists them. `translations.txt` is optional: missing → English columns NULL.

### API (all `/v1/`, async, read-only, errors problem+json)

**`GET /v1/stops?q=…&limit=10[&near=lat,lon]`** — search by text or code.
- `q`: 2–100 characters after trimming, else `VALIDATION`. `limit`: 1–50, default 10.
- All digits → exact `code` match (one result or empty list).
- Otherwise: `word_similarity(q, name)` and `word_similarity(q, name_en)`; keep stops where the better of the two ≥ `stop_search_min_similarity` (setting, default **0.4**); group by `code`; score = best of the group. Order by score (rounded to 0.05, so near-ties count as ties), then **distance to `near`** when given (the rider's GPS or the map centre), then name. *(My call: `near` lets the assistant and map prefer the rider's area without hiding other cities.)*
- `near`: two numbers `lat,lon` inside Israel's bounds, else `VALIDATION`.
- Response `200 {"items": [Stop…]}`, possibly empty.

**`GET /v1/stops?bbox=west,south,east,north&limit=200`** — stops in a map view. *(My call: a filter on the same collection instead of the spec's `/stops/in`, which is a preposition, not a resource. Spec §4 updated.)*
- Exactly one of `q` and `bbox`; both or neither → `VALIDATION`.
- `bbox`: four numbers, `west < east`, `south < north`, all inside Israel's rough bounds (lon 34–36, lat 29–34), else `VALIDATION`. `limit`: 1–500, default 200.
- Stops grouped by code whose position falls in the box; if more than `limit`, return the first `limit` by code and `"truncated": true`.
- Response `200 {"items": [Stop…], "truncated": bool}`.

**`Stop`**: `{"code": int, "name_he": str, "name_en": str | null, "city_he": str | null, "city_en": str | null, "lat": float, "lon": float, "platforms": int}`. For a code with several platforms: `lat`/`lon` = their average, names from the lowest stop id.

**`GET /v1/places?q=…`** — stops and addresses.
- Same `q` and `near` rules. Returns up to 5 stops (as above) and up to 5 **Nominatim places: named places (malls, hospitals, universities: "Azrieli") and street addresses alike** *(my call: the spec's own example is a mall)*.
- Response `200 {"items": [Place…], "places_unavailable": bool}`; `Place` = `{"kind": "stop", …Stop}` or `{"kind": "place", "name": str, "category": str, "lat": float, "lon": float}` (`name` = Nominatim `display_name`; `category` = Nominatim `category`/`type`, e.g. `shop/mall`, `place/house`). Stops first, then places.
- If Nominatim fails or is skipped (see the wait limit below), return the stops with `"places_unavailable": true` (not an error). *(My call: degrade, not fail; CLAUDE.md's "Nominatim failure → UNAVAILABLE" applies when addresses are the whole answer, which none of these endpoints is. CLAUDE.md wording updated.)*

### Nominatim (`nominatim.py`, the only code that knows its URL and fields)

- `GET {nominatim_url}/search?q=…&format=jsonv2&countrycodes=il&limit=5&accept-language=he,en`, User-Agent from setting `nominatim_user_agent` (default `"Punto/0.1"`; set a contact in `.env` before launch).
- At most 1 request/s across the process (async lock + last-call time). **A request that would wait more than `nominatim_max_wait_s` (default 1) for its turn skips Nominatim** and reports `places_unavailable` *(my call: keeps a busy minute from adding seconds to every chat reply; spec §10 target is a reply starting < 3 s)*. In-memory cache of query → results for `nominatim_cache_hours` (default 24), max 10,000 entries.
- Timeout `nominatim_timeout_s` (default 5); timeout, transport error or non-200 → `NominatimUnavailable`.
- Returns our type `NamedPlace(name: str, category: str, lat: float, lon: float)` from `display_name`, `category`/`type`, `lat`, `lon`.

### Settings added

`stop_search_min_similarity = 0.4`, `nominatim_max_wait_s = 1`, `nominatim_url = "https://nominatim.openstreetmap.org"`, `nominatim_user_agent = "Punto/0.1"`, `nominatim_timeout_s = 5`, `nominatim_cache_hours = 24`.

### Docs

Spec §4 transit REST list (`/v1/stops?q=` / `?bbox=`); CLAUDE.md: `nominatim.py` boundary line, Nominatim degrade rule; workflow step 3 body, whose "done when" drops `NOT_FOUND` for search: **a search with no match returns an empty list, not 404** *(my call: REST convention for collection filters)*. Step 14 note: the EC2 database must use a UTF-8 locale (`C.UTF-8` or `*.UTF-8`) and be owned by the app role.

## Tests (done when these pass)

Fixture: the tiny feed gains `translations.txt` (English for most stops and cities; one stop without), `stop_desc` with cities in two cities (a same-named stop in each), and a stop pair sharing a code (two platforms).

- Loader: `name_en`, `city_he`, `city_en` filled; a stop without a translation has NULL English; an empty `stop_desc` gives NULL city; feed without `translations.txt` loads.
- Migration: extension present; the three new indexes exist and survive a load with their names.
- `/v1/stops?q=`: Hebrew exact and partial; English exact; English typo ("Azrielli" finds "Azrieli Mall…"); code (`21002`); platforms grouped into one result with `platforms: 2`; ranking (closer name first); `limit`; no match → empty list; `q` too short / too long / both `q` and `bbox` / neither → 422 `VALIDATION`.
- `/v1/stops?bbox=`: stops inside; a stop on the edge; outside Israel / inverted / malformed → 422; more than `limit` → `truncated: true`.
- `/v1/stops?q=&near=`: two same-named stops in different cities, both returned with their cities; the one nearer `near` first; bad `near` → 422. A Hebrew query finds a Hebrew name (guards the database locale).
- `/v1/places?q=` (Nominatim mocked with a saved response including a mall and an address): stops then places with `category`; Nominatim 500 / timeout → stops with `places_unavailable: true`; same query twice → one Nominatim call (cache); two different queries in quick succession → second waits ≥ 1 s (rate limit, fake clock); a query whose turn is more than `nominatim_max_wait_s` away → no Nominatim call, `places_unavailable: true`.
- Every route in the app (except `/health`, `/docs`, `/openapi.json`) starts with `/v1/`; an unknown `/v1/` path and a bad parameter return `application/problem+json`.
- OpenAPI contract regenerated and committed.

## Left to the builder

SQL shape (CTE vs subquery) for grouping; pydantic model names; how the fake clock is injected; exact Nominatim fixture trimming.

## Measured and changed during the build (2026-12-07)

- **Real data:** 28,150 of 30,507 stops have an English name, all have a city. Search times on the real feed: names 5–29 ms ("Central Station" 29 ms), code 2 ms, a central Tel Aviv map box (200 stops, truncated) 5 ms.
- **The loader makes a new timetable query-ready before the swap.** Right after a load, searches took ~220 ms: rows copied into a GIN index wait in its pending list (623 pages after a real load), and the planner avoids such an index until autovacuum cleans it. The loader now flushes GIN pending lists (`gin_clean_pending_list`) and runs `ANALYZE` on the new tables before swapping them in.
- **Text search turns off full table scans for its own transaction** (`enable_seqscan = off`, transaction-local). Queries made of common words match hundreds of stops ("Central Station": 719); the planner, underestimating `word_similarity`'s cost, then computed it for all 30k stops (~250 ms) instead of using the trigram indexes (~25 ms).
- **Known limitation:** a query naming a place and a city ("Azrieli Jerusalem") matches stops on either word, so stops on "Jerusalem Avenue" rank alongside real matches. The assistant should send the place and use `near` for the city; revisit if riders type such queries directly.
