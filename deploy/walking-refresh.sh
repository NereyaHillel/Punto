#!/usr/bin/env bash
# Builds Punto's walking-routes data (walking-routes design): Geofabrik's Israel extract of
# OpenStreetMap, through OSRM's own foot profile (footways, streets and crossings; no
# motorways), into WALKING_DIR/build-<date>, then points WALKING_DIR/current at it and
# restarts punto-osrm. Safe to re-run: it skips when Geofabrik has nothing newer, and if the
# new build doesn't answer, the old one goes back. Keeps the two newest builds.
#
# Runs as root (Docker, systemctl). Knobs: WALKING_DIR (default /var/lib/punto/walking);
# PBF_URL (default: Geofabrik's israel-and-palestine); OSRM_URL (default
# http://127.0.0.1:5000); OSRM_IMAGE (the same pin as punto-osrm.service).
set -euo pipefail

WALKING_DIR=${WALKING_DIR:-/var/lib/punto/walking}
PBF_URL=${PBF_URL:-https://download.geofabrik.de/asia/israel-and-palestine/israel-and-palestine-latest.osm.pbf}
OSRM_URL=${OSRM_URL:-http://127.0.0.1:5000}
OSRM_IMAGE=${OSRM_IMAGE:-ghcr.io/project-osrm/osrm-backend:v26.4.0}
PROBE="foot/34.7818,32.0853" # Dizengoff Center, Tel Aviv: any build of Israel knows it

mkdir -p "$WALKING_DIR"
cd "$WALKING_DIR"

modified=$(curl -fsSIL -m 30 "$PBF_URL" | tr -d '\r' | sed -n 's/^[Ll]ast-[Mm]odified: *//p' | tail -n 1)
if [ -n "$modified" ] && [ -e current ] && [ "$(cat last-modified 2> /dev/null)" = "$modified" ]; then
  echo "walking data up to date ($modified)"
  exit 0
fi

build="build-$(date -u +%Y-%m-%dT%H%M%S)" # never the live build's name
rm -rf "$build.tmp" && mkdir "$build.tmp"
trap 'rm -rf "$WALKING_DIR/$build.tmp"' EXIT

echo "== download $PBF_URL"
curl -fsSL -o "$build.tmp/region.osm.pbf" "$PBF_URL"

echo "== build with $OSRM_IMAGE"
osrm() { docker run --rm -v "$WALKING_DIR/$build.tmp:/data" "$OSRM_IMAGE" nice "$@"; }
osrm osrm-extract -p /opt/foot.lua /data/region.osm.pbf
osrm osrm-partition /data/region.osrm
osrm osrm-customize /data/region.osrm
rm -f "$build.tmp/region.osm.pbf"
rm -rf "$build" && mv "$build.tmp" "$build"

answers() { # punto-osrm answers on the build it was started on, within 60 s
  for _ in $(seq 30); do
    curl -fs -m 5 "$OSRM_URL/nearest/v1/$PROBE" 2> /dev/null | grep -q '"code":"Ok"' && return 0
    sleep 2
  done
  return 1
}

previous=$(readlink current 2> /dev/null || true)
echo "== swap to $build"
ln -sfn "$build" current
systemctl restart punto-osrm
if ! answers; then
  echo "the new build doesn't answer: back to ${previous:-nothing}" >&2
  if [ -n "$previous" ]; then
    ln -sfn "$previous" current
    systemctl restart punto-osrm
  else
    rm -f current
    systemctl stop punto-osrm || true
  fi
  rm -rf "${WALKING_DIR:?}/$build" # each failed boot would otherwise leave hundreds of MB
  exit 1
fi
[ -n "$modified" ] && printf '%s\n' "$modified" > last-modified

# Keep the two newest builds (the live one among them).
mapfile -t old < <(find . -maxdepth 1 -name 'build-*' -type d ! -name '*.tmp' | sort -r | tail -n +3)
for dir in "${old[@]}"; do
  [ "$dir" = "./$(readlink current)" ] || rm -rf "$dir"
done
echo "walking data ready: $build"
