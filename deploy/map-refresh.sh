#!/usr/bin/env bash
# Fetches Punto's own map into MAP_DIR (map-tiles design): Israel cut from Protomaps' daily
# build, the fonts and icons its light style uses, and MapLibre's right-to-left plugin.
# web serves the tiles one by one at /api/v1/map-tiles/ and the rest at /api/v1/map-files/.
# Safe to re-run: it skips when nothing
# changed, and a failure keeps the previous map whole.
#
# Knobs: MAP_DIR (required); MAP_BBOX (default: Israel); MAP_MAXZOOM (default 15). The map
# style has the same two defaults (services/web/src/lib/map-style.ts): change both together.
# PMTILES (the pmtiles CLI; default: on PATH, else v1.31.2 downloaded into MAP_DIR/.bin).
set -euo pipefail

: "${MAP_DIR:?set MAP_DIR}"
BBOX=${MAP_BBOX:-34.2,29.45,35.95,33.35}
MAXZOOM=${MAP_MAXZOOM:-15}
ASSETS_COMMIT=028c18f713baecad011301ff7a69acc39bcc2ae7 # protomaps/basemaps-assets, pinned
FONT_STACKS=("Noto Sans Regular" "Noto Sans Medium" "Noto Sans Italic")
PMTILES_VERSION=1.31.2
PMTILES_SHA256=3ed7dbf4ec2e6dfe5e25b6f70d1ffc932729f93c86db353bf514dd71010a312f
RTL_VERSION=0.3.0
WEB_DIR="$(cd "$(dirname "$0")/.." && pwd)/services/web"

mkdir -p "$MAP_DIR"
MAP_DIR=$(cd "$MAP_DIR" && pwd)
trap 'rm -rf "$MAP_DIR"/*.tmp "$MAP_DIR"/.assets.tmp' EXIT

# The CLI: PMTILES, or pmtiles on PATH, or a checked download.
if [ -z "${PMTILES:-}" ]; then
  if command -v pmtiles > /dev/null; then
    PMTILES=pmtiles
  else
    PMTILES="$MAP_DIR/.bin/pmtiles"
    if [ ! -x "$PMTILES" ]; then
      mkdir -p "$MAP_DIR/.bin"
      tgz="$MAP_DIR/.bin/pmtiles.tgz"
      curl -fsSL -o "$tgz" "https://github.com/protomaps/go-pmtiles/releases/download/v$PMTILES_VERSION/go-pmtiles_${PMTILES_VERSION}_Linux_x86_64.tar.gz"
      echo "$PMTILES_SHA256  $tgz" | sha256sum -c --quiet
      tar -xzf "$tgz" -C "$MAP_DIR/.bin" pmtiles
      rm -f "$tgz"
    fi
  fi
fi

version_of() { # $1: key in version.json, if any
  [ -f "$MAP_DIR/version.json" ] || return 0
  sed -n "s/.*\"$1\": *\"\([^\"]*\)\".*/\1/p" "$MAP_DIR/version.json"
}

# The newest daily build, today back to 7 days ago.
build=""
for days in 0 1 2 3 4 5 6 7; do
  day=$(date -u -d "-$days day" +%Y%m%d)
  if curl -fsI -m 20 "https://build.protomaps.com/$day.pmtiles" > /dev/null; then
    build=$day
    break
  fi
done
[ -n "$build" ] || { echo "no Protomaps build in the last 7 days" >&2; exit 1; }

if [ "$(version_of build)" = "$build" ] && [ "$(version_of assets)" = "$ASSETS_COMMIT" ] \
  && [ -f "$MAP_DIR/israel.pmtiles" ]; then
  echo "map up to date (build $build)"
  exit 0
fi

echo "== tiles: build $build, bbox $BBOX, zoom 0-$MAXZOOM"
if [ "$(version_of build)" != "$build" ] || [ ! -f "$MAP_DIR/israel.pmtiles" ]; then
  "$PMTILES" extract "https://build.protomaps.com/$build.pmtiles" "$MAP_DIR/israel.pmtiles.tmp" \
    --bbox="$BBOX" --maxzoom="$MAXZOOM" > /dev/null 2>&1
  "$PMTILES" show "$MAP_DIR/israel.pmtiles.tmp" > /dev/null
  mv "$MAP_DIR/israel.pmtiles.tmp" "$MAP_DIR/israel.pmtiles"
fi

if [ "$(version_of assets)" != "$ASSETS_COMMIT" ] || [ ! -d "$MAP_DIR/fonts" ]; then
  echo "== fonts and icons: basemaps-assets $ASSETS_COMMIT"
  work="$MAP_DIR/.assets.tmp"
  rm -rf "$work" && mkdir -p "$work"
  curl -fsSL "https://codeload.github.com/protomaps/basemaps-assets/tar.gz/$ASSETS_COMMIT" \
    | tar -xz -C "$work" --strip-components=1 \
      "${FONT_STACKS[@]/#/basemaps-assets-$ASSETS_COMMIT/fonts/}" \
      "basemaps-assets-$ASSETS_COMMIT/sprites/v4"
  mkdir -p "$work/new/fonts" "$work/new/sprites"
  for stack in "${FONT_STACKS[@]}"; do mv "$work/fonts/$stack" "$work/new/fonts/"; done
  cp "$work"/sprites/v4/light.json "$work"/sprites/v4/light.png \
    "$work"/sprites/v4/light@2x.json "$work"/sprites/v4/light@2x.png "$work/new/sprites/"
  rm -rf "$MAP_DIR/fonts.old" "$MAP_DIR/sprites.old"
  [ -d "$MAP_DIR/fonts" ] && mv "$MAP_DIR/fonts" "$MAP_DIR/fonts.old"
  [ -d "$MAP_DIR/sprites" ] && mv "$MAP_DIR/sprites" "$MAP_DIR/sprites.old"
  mv "$work/new/fonts" "$MAP_DIR/fonts"
  mv "$work/new/sprites" "$MAP_DIR/sprites"
  rm -rf "$MAP_DIR/fonts.old" "$MAP_DIR/sprites.old" "$work"
fi

if [ ! -s "$MAP_DIR/mapbox-gl-rtl-text.js" ]; then
  echo "== right-to-left plugin $RTL_VERSION"
  local_copy="$WEB_DIR/node_modules/@mapbox/mapbox-gl-rtl-text/dist/mapbox-gl-rtl-text.js"
  if [ -f "$local_copy" ] && grep -q "\"version\": \"$RTL_VERSION\"" \
    "$WEB_DIR/node_modules/@mapbox/mapbox-gl-rtl-text/package.json"; then
    cp "$local_copy" "$MAP_DIR/mapbox-gl-rtl-text.js.tmp"
  else
    curl -fsSL "https://registry.npmjs.org/@mapbox/mapbox-gl-rtl-text/-/mapbox-gl-rtl-text-$RTL_VERSION.tgz" \
      | tar -xzO package/dist/mapbox-gl-rtl-text.js > "$MAP_DIR/mapbox-gl-rtl-text.js.tmp"
  fi
  mv "$MAP_DIR/mapbox-gl-rtl-text.js.tmp" "$MAP_DIR/mapbox-gl-rtl-text.js"
fi

printf '{ "build": "%s", "assets": "%s", "made_at": "%s" }\n' \
  "$build" "$ASSETS_COMMIT" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$MAP_DIR/version.json.tmp"
mv "$MAP_DIR/version.json.tmp" "$MAP_DIR/version.json"
echo "map ready in $MAP_DIR (build $build)"
