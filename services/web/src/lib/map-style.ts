// The map's look (map-tiles design): Protomaps' light style with Hebrew names, drawn
// from Punto's own server only (/api/v1/map-tiles/ and /api/v1/map-files/, from MAP_DIR).
import { layers, namedFlavor } from "@protomaps/basemaps";
import type { StyleSpecification } from "maplibre-gl";

export const CREDIT = '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap</a>';

// What deploy/map-refresh.sh cuts (its MAP_MAXZOOM and MAP_BBOX): written here so the first
// tile needs no question before it.
const MAX_ZOOM = 15;
const BOUNDS: [number, number, number, number] = [34.2, 29.45, 35.95, 33.35];

/** Where web serves the map files, for a page at `origin`. */
export const mapFiles = (origin: string) => `${origin}/api/v1/map-files`;

export function mapStyle(origin: string): StyleSpecification {
  const files = mapFiles(origin);
  return {
    version: 8,
    glyphs: `${files}/fonts/{fontstack}/{range}.pbf`,
    sprite: `${files}/sprites/light`,
    sources: {
      protomaps: {
        type: "vector",
        tiles: [`${origin}/api/v1/map-tiles/{z}/{x}/{y}`],
        maxzoom: MAX_ZOOM,
        bounds: BOUNDS,
        attribution: CREDIT,
      },
    },
    layers: layers("protomaps", namedFlavor("light"), { lang: "he" }),
  };
}
