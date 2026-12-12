#!/usr/bin/env bash
# Runs deploy/map-refresh.sh for real (it downloads ~11 MB): twice into a temp folder,
# then once with a broken extractor. Run by hand from anywhere; not in CI.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
export MAP_DIR="$dir" MAP_BBOX=34.74,32.02,34.99,32.13

bash "$here/map-refresh.sh" > "$dir/run1.log" 2>&1 || { tail -20 "$dir/run1.log"; fail "run 1 failed"; }
[ "$(stat -c %s "$dir/israel.pmtiles")" -gt 1000000 ] || fail "israel.pmtiles is too small"
ls "$dir"/fonts/*/1280-1535.pbf > /dev/null 2>&1 || fail "no Hebrew glyph range"
[ -f "$dir/sprites/light.json" ] && [ -f "$dir/sprites/light@2x.png" ] || fail "no sprites"
[ -s "$dir/mapbox-gl-rtl-text.js" ] || fail "no RTL plugin"
grep -q '"build"' "$dir/version.json" || fail "no version.json"
before=$(stat -c %Y "$dir/israel.pmtiles")

bash "$here/map-refresh.sh" > "$dir/run2.log" 2>&1 || fail "run 2 failed"
grep -q "up to date" "$dir/run2.log" || fail "run 2 did not skip"
[ "$(stat -c %Y "$dir/israel.pmtiles")" = "$before" ] || fail "run 2 changed the map"

# A failed extract (a newer build forced by an old version.json) keeps the map whole.
sed -i 's/"build": *"[0-9]*"/"build": "19700101"/' "$dir/version.json"
if PMTILES=/bin/false bash "$here/map-refresh.sh" > "$dir/run3.log" 2>&1; then fail "a failed extract exited 0"; fi
[ "$(stat -c %Y "$dir/israel.pmtiles")" = "$before" ] || fail "a failed extract touched the map"
ls "$dir"/*.tmp > /dev/null 2>&1 && fail "a .tmp file was left behind"
echo "map refresh: all checks passed"
