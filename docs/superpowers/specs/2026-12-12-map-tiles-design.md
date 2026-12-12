# Our own map tiles, drawn with MapLibre (workflow step 14, PR 2): design

Branch `feat/map-tiles`. Follows the deploy (PR 1, [deploy design](2026-12-12-deploy-design.md)).

## Why

Both maps load their background from `tile.openstreetmap.org`. OpenStreetMap's tile usage policy allows only light use, and they can block an app that sends real traffic. Punto should draw its maps from its own server.

## What the user decided

- **Protomaps vector tiles for Israel, drawn with MapLibre GL JS** (decided 2026-12-11; `protomaps-leaflet` is in maintenance mode).
- **Protomaps' "light" style, as it is,** with Hebrew names (`lang: "he"`). A trial on 2026-12-12 showed Hebrew names render correctly, right to left, with Protomaps' default font and MapLibre's right-to-left text plugin.
  - The trial's screenshots and test page are in the scratch folder, not the repo.
  - Protomaps' tiles have fewer details than OpenStreetMap's own tiles: no office or company names and no building names (Check Point's office isn't on the map). **The user accepts that:** no extra labels, no extra points of interest, no custom map build.
- **The map file is served by a route in web** (approach A, below), from a folder on the server.
- **It's refreshed monthly by a timer on the server** (approach A). This replaces the workflow's "scheduled GitHub Actions job".
- **The credit:** "© OpenStreetMap" linked to openstreetmap.org/copyright, small, in a corner. It may fade after 5 s or on the first pan or zoom, leaving an (i) button that shows it again (OSMF attribution guidelines). No "Leaflet" prefix.

## Approaches

**Serving the file:**
- **A. A route in web that sends byte ranges of files in a folder (chosen).** No new service, it keeps the rule that the browser calls only web's `/api/v1/*`, and it's easy to test.
- B. Caddy in front of Next.js. Efficient and ready for HTTPS, but a new service, web moved off port 80, and changed health checks.

**The refresh:**
- **A. A systemd timer on the server, running `pmtiles extract` to disk (chosen).** No upload; a failure keeps last month's file.
- B. A scheduled GitHub Actions job that copies the file over SSH. More parts, and it fails whenever the server is off (it's turned off several times a day).

## Constraints

- **No map request leaves our server:** tiles, fonts (glyphs), icons (sprites) and the right-to-left plugin are all served from web's origin. Nothing comes from `tile.openstreetmap.org` or `protomaps.github.io` at runtime.
- **The browser calls only `/api/v1/*`;** web computes nothing (CLAUDE.md).
- **Everything the maps do today keeps working:**
  - **The confirm map:**
    - two draggable pins;
    - the bus stops in view (from `/api/v1/stops?bbox=`) shown only when zoomed in, tappable, with the name and code on hover or long press; a tap moves the nearer pin;
    - framed once, when the card opens.
  - **The trip map:**
    - each bus's line: ridden grey, current blue, later light blue, all solid;
    - walks as round grey dots;
    - the rider's stops (larger for boarding and alighting, smaller in between);
    - the bus (filled when live, a white middle when estimated) and the destination pin;
    - framed once.
  - The same tests' meaning (`trip-map.test.ts`, `place-map.test.tsx`, `stops-in-view.test.ts`, `confirm-card.test.tsx`, `trip-screen.test.tsx`).
- **The server's disk is 50 GiB** (about 10 GiB used). **Israel's file is 188 MB,** measured on 2026-12-12 with `pmtiles extract --dry-run` against that day's build (65,524 tiles, zooms 0–15). No size guard is needed.

## Design

### The files and where they live

- **One folder holds every map file:** `MAP_DIR`. On the server it's `/var/lib/punto/map`, owned by `ubuntu`. For development it's `services/web/.map/`, git-ignored.
  - `israel.pmtiles`: Israel at zooms 0–15. The bounding box is `34.2,29.45,35.95,33.35` (Israel with Judea and Samaria, Gaza's edge and the Golan Heights; anything the timetable's stops can reach).
  - `fonts/<font stack>/<start>-<end>.pbf`: the glyph files for every font stack the light style uses, all ranges.
  - `sprites/light.json`, `light.png`, `light@2x.json`, `light@2x.png`.
  - `mapbox-gl-rtl-text.js`: the right-to-left plugin, version `0.3.0`, the build MapLibre loads by URL.
  - `version.json`: `{ "build": "<YYYYMMDD of the Protomaps daily build>", "assets": "<basemaps-assets commit>", "made_at": <iso> }`, written last.

### `deploy/map-refresh.sh` (re-runnable; used on the server and for development)

- **Tile build:** it finds the newest Protomaps daily build, trying today and up to 7 days back with `HEAD https://build.protomaps.com/<YYYYMMDD>.pmtiles`.
- **Extract, safely:** it runs `pmtiles extract <url> <MAP_DIR>/israel.pmtiles.tmp --bbox=34.2,29.45,35.95,33.35 --maxzoom=15`, checks the result with `pmtiles show`, then renames it over `israel.pmtiles` (atomic). On any failure the old file stays and the script exits non-zero.
- **Fonts and icons:** downloaded only if missing or if the pinned assets commit changed, from Protomaps' `basemaps-assets` repository at a **pinned commit** written in the script (fonts) and `sprites/v4` (icons).
- **The right-to-left plugin:** copied from web's `node_modules/@mapbox/mapbox-gl-rtl-text/dist/` (pinned `0.3.0` in web's devDependencies), or downloaded from npm's registry tarball when there's no `node_modules`.
- **Knobs:** `MAP_DIR`, and `MAP_BBOX` to cut a smaller area. Development can use central Israel, `34.74,32.02,34.99,32.13`, about 11 MB, as in the trial.
- **The tool:** `pmtiles` is the CLI, **pinned at v1.31.2**, installed to `/usr/local/bin` by `setup.sh` with its release checksum verified. On a developer machine the script downloads it into `MAP_DIR/.bin/`.

### On the server (`setup.sh` and systemd)

- **New setup stage:**
  - install the `pmtiles` CLI;
  - create `/var/lib/punto/map`;
  - run the first refresh in the background, never fatal, like the first timetable load.
- **`punto-map.service` (oneshot)** runs `deploy/map-refresh.sh` with `MAP_DIR=/var/lib/punto/map`.
- **`punto-map.timer`:** `OnCalendar=*-*-01 04:00:00 Asia/Jerusalem`, `Persistent=true`. Because the machine is often off, a missed run catches up at the next boot.
- **`punto-web.service`** gains `Environment=MAP_DIR=/var/lib/punto/map`.
- **`deploy.yml`** is unchanged: map files don't come from git.

### The route: `GET /api/v1/map-files/[...path]` (web)

- **What it serves:** only files under `MAP_DIR`.
  - The path is resolved and must stay inside `MAP_DIR`; `..`, absolute paths, NUL bytes and symlinks pointing out are refused with 404.
  - Allowed extensions: `.pmtiles`, `.pbf`, `.json`, `.png`, `.js`.
- **Byte ranges:**
  - Supports `Range: bytes=a-b`, `bytes=a-` and `bytes=-n` with `206`, `Content-Range` and `Accept-Ranges: bytes`.
  - A single range only. A multi-range or unsatisfiable request gets `416` with `Content-Range: bytes */<size>`.
  - No `Range` header gets `200` with the whole file, streamed, never read into memory.
- **Headers:**
  - `Content-Type` per extension: `application/octet-stream` for `.pmtiles`, `application/x-protobuf` for `.pbf`, plus `json`, `png` and `text/javascript`.
  - `ETag` from the file's size and modification time, with `If-None-Match` giving `304`.
  - `Cache-Control: public, max-age=86400`.
  - **Cache-safe ranges:** the pmtiles reader sends `If-Match`/ETag-style checks so a refreshed file isn't mixed with cached pieces of the old one. The route serves an ETag, and the client uses it through `pmtiles`' standard source.
- **Errors:** a missing `MAP_DIR` or file gives `404`, as RFC 9457 problem+json with code `NOT_FOUND`, the same as the other routes.
- **The contract:** web's routes aren't in `contracts/openapi/`, which covers transit and assistant only. This route is documented in spec §4's web row.

### The maps (MapLibre GL JS)

- **Dependencies:**
  - remove `leaflet`, `react-leaflet` and `@types/leaflet`;
  - add `maplibre-gl`, `pmtiles`, `@protomaps/basemaps` and `@mapbox/mapbox-gl-rtl-text@0.3.0`;
  - no React wrapper library: a small `useMapLibre(container, options)` hook owns creating and removing the map.
- **`src/lib/map-style.ts`:** `mapStyle(origin)` returns the style, using:
  - the source `pmtiles://<origin>/api/v1/map-files/israel.pmtiles`;
  - the glyphs `<origin>/api/v1/map-files/fonts/{fontstack}/{range}.pbf`;
  - the sprite `<origin>/api/v1/map-files/sprites/light`;
  - `layers("protomaps", namedFlavor("light"), { lang: "he" })`;
  - and it registers the `pmtiles://` protocol once, plus the right-to-left plugin from `/api/v1/map-files/mapbox-gl-rtl-text.js`.
- **Loaded in the browser only,** as today (`dynamic(..., { ssr: false })`), so MapLibre's roughly 800 KB loads only when a map is shown.
- **Zoom numbers change by one.** MapLibre's zoom levels are one lower than Leaflet's at the same on-screen scale, because of its 512 px tiles. So:
  - `STOPS_MIN_ZOOM` becomes `14`;
  - the confirm map's starting zoom is `13`;
  - framing uses `maxZoom: 15` (Leaflet's 16).
- **The confirm map** (`place-map.tsx`):
  - two `maplibregl.Marker({ draggable: true })` with the same `punto-pin` elements (`dragend` gives `onMove`);
  - the stops as a GeoJSON source and a `circle` layer, filled by `stopsInView` on `moveend`;
  - a click on a stop gives `onStop`; hover shows a `Popup` with "name (code)";
  - `fitBounds` once on load.
- **The trip map** (`trip-map.tsx`): one GeoJSON source per kind, with `line` layers and the same colours and widths as `lineStyle`/`WALK` today:
  - walks: `line-dasharray` with a round line cap, as round grey dots;
  - stops: `circle` layers;
  - the bus and the destination: HTML markers (`.punto-bus`, `.punto-bus-estimated`, `.punto-pin-origin`);
  - `fitBounds` once, when the trip's points are first known.
- **The credit:**
  - `AttributionControl({ compact: true, customAttribution: '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap</a>' })`;
  - shown open on load, then collapsed to its (i) after 5 s or on the first `movestart`, whichever comes first;
  - no MapLibre or Protomaps logo.
- **No tile from `tile.openstreetmap.org`:** remove every reference, and add an ESLint `no-restricted-syntax` rule against the string.

### Development and tests

- **`npm run map:fetch`** runs `deploy/map-refresh.sh` with `MAP_DIR=services/web/.map` and the central Israel bounding box. `.map/` is git-ignored. Without it, the maps show an empty background, and everything else still works.
- **Vitest:**
  - **the route:**
    - full file;
    - each range form;
    - a range past the end gives 416;
    - a multi-range gives 416;
    - `If-None-Match` gives 304;
    - path escapes (`../`, an absolute path, an encoded `%2e%2e`, a symlink out) give 404;
    - a missing file gives 404 problem+json;
    - a wrong extension gives 404;
  - **`map-style.ts`:** the URLs, all under `/api/v1/map-files/`, and the Hebrew language;
  - **the maps,** with `maplibre-gl` mocked: the current tests' meaning, using the new layer and marker calls;
  - **a test that no source file contains `tile.openstreetmap.org`.**
- **Playwright:**
  - `MAP_DIR` points at `e2e/fixtures/map/`, with a tiny extract: zooms 0–12 of a small box, under 1 MB, committed;
  - "chat to trip screen" still passes;
  - a new check: no request goes to any host other than the app (`page.on("request")`), and the map's canvas is drawn.

### Spec and workflow

- **Spec §4:** the web row says the maps are MapLibre GL JS with our own Protomaps tiles from `/api/v1/map-files/`, and the edge-case table is unchanged.
- **Spec §7:** the map timer and `/var/lib/punto/map`.
- **The workflow, step 14's tiles item:** a timer on the server instead of GitHub Actions; marked done when this PR merges.

## Details settled after review

- **The running server gets the new setup like this:**
  - **Every deploy** (`deploy.yml`) now installs the units from `deploy/systemd/` (`sudo install` plus `daemon-reload`), and enables any timer that isn't enabled yet. That also closes the deploy PR's deferred minor, where unit changes didn't reach the machine.
  - **The new one-time machine pieces** (the `pmtiles` CLI and `/var/lib/punto/map`) come from **re-running `setup.sh` by hand once after merging**: `sudo bash /opt/punto/deploy/setup.sh`. The runbook says so. `setup.sh` is already safe to re-run.
- **Until the first refresh lands, or if it fails:**
  - the map's background is empty, because MapLibre shows its background colour when the tile source 404s;
  - our own layers (the pins, stops, lines and markers) still draw, because they're separate GeoJSON sources;
  - there's no notice to the rider;
  - a failed refresh shows in `journalctl -u punto-map`. web's `/health` doesn't depend on the map: a missing background mustn't fail deploys.
- **`MAP_DIR` is read on every request** (`process.env.MAP_DIR`, default `<web>/.map`), so Playwright sets it in `playwright.config.ts`'s web-server env.
- **The Playwright fixture commits only what it draws:**
  - the tiny tile extract;
  - for each font stack, only the glyph ranges `0-255`, `256-511`, `1280-1535` (Hebrew) and `8192-8447` (punctuation);
  - the light sprite;
  - the right-to-left plugin.

  Altogether well under 2 MB, and CI never calls the network.
- **The monthly refresh skips if nothing changed:** when the newest daily build's date equals `version.json`'s `build` and the assets commit is unchanged, it exits 0 without extracting.
- **The checks cover the new pieces:** `deploy/check.sh` verifies the new units, and `test-setup.sh` asserts the map stage and the units in its dry run (without downloading the map: `PUNTO_DRY=1` skips the refresh).

## Left to the builder

- The exact Protomaps `basemaps-assets` commit to pin, and the font stacks the light style uses; read them from `@protomaps/basemaps` at build time.
- The hover popup's look, within the current design (small, Hebrew).
- How `useMapLibre` cleans up in React strict mode (no double maps).

## My calls (not discussed)

- `MAP_DIR` on the server is `/var/lib/punto/map`; for development, `services/web/.map/`.
- Fonts, icons and the right-to-left plugin are served from the same route, not from `public/`, so nothing big goes in git and every map file updates together.
- The first refresh runs in the background, never fatal, and the timer catches up after the machine was off.
- MapLibre zoom numbers are one lower than Leaflet's, to keep the same on-screen scale.
- Development uses a small central-Israel cut; Playwright uses a committed tiny fixture.
- No React MapLibre wrapper library: one small hook.
