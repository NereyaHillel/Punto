#!/usr/bin/env bash
# By hand (needs Docker and the internet; a few minutes): builds walking-routes data for
# central Israel the way deploy/walking-refresh.sh does, starts OSRM on it, and asks one
# route and one table. With --save, writes those answers over
# services/transit/tests/fixtures/osrm/{route__ok,table__three_stops}.json.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck disable=SC2016 # the pattern matches a literal ${OSRM_IMAGE:-…}
IMAGE=$(sed -n 's/^OSRM_IMAGE=\${OSRM_IMAGE:-\(.*\)}$/\1/p' "$repo/deploy/walking-refresh.sh")
PBF_URL=https://download.geofabrik.de/asia/israel-and-palestine/israel-and-palestine-latest.osm.pbf
BBOX=34.75,32.05,34.82,32.11 # central Tel Aviv
PORT=5055
work=$(mktemp -d)
trap 'docker rm -f punto-osrm-test > /dev/null 2>&1 || true; rm -rf "$work"' EXIT

echo "== image $IMAGE"
curl -fsSL -o "$work/israel.osm.pbf" "$PBF_URL"
docker run --rm -v "$work:/data" stefda/osmium-tool:latest \
  osmium extract -b "$BBOX" /data/israel.osm.pbf -o /data/region.osm.pbf
docker run --rm -v "$work:/data" "$IMAGE" osrm-extract -p /opt/foot.lua /data/region.osm.pbf
docker run --rm -v "$work:/data" "$IMAGE" osrm-partition /data/region.osrm
docker run --rm -v "$work:/data" "$IMAGE" osrm-customize /data/region.osrm
docker run -d --name punto-osrm-test -p "127.0.0.1:$PORT:5000" -v "$work:/data:ro" "$IMAGE" \
  osrm-routed --algorithm mld --max-table-size 1000 /data/region.osrm > /dev/null
for _ in $(seq 30); do
  curl -fs "http://127.0.0.1:$PORT/nearest/v1/foot/34.7818,32.0853" > /dev/null 2>&1 && break
  sleep 1
done

base="http://127.0.0.1:$PORT"
route=$(curl -fs "$base/route/v1/foot/34.7818,32.0853;34.785,32.087?overview=full&geometries=geojson")
table=$(curl -fs "$base/table/v1/foot/34.7818,32.0853;34.7818,32.0853;34.785,32.087;34.79,32.09?sources=0&destinations=1;2;3&annotations=distance")
echo "$route" | grep -q '"code":"Ok"' || { echo "route failed: $route" >&2; exit 1; }
echo "$table" | grep -q '"code":"Ok"' || { echo "table failed: $table" >&2; exit 1; }
echo "route: $(echo "$route" | head -c 300)…"
echo "table: $table"
if [ "${1:-}" = --save ]; then
  fixtures="$repo/services/transit/tests/fixtures/osrm"
  echo "$route" > "$fixtures/route__ok.json"
  echo "$table" > "$fixtures/table__three_stops.json"
  echo "saved over $fixtures (check the tests still match their numbers)"
fi
echo "walking refresh test: OK"
