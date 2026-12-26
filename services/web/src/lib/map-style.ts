// The map's look (map-tiles design): Protomaps' light style with Hebrew names, drawn
// from Punto's own server only (/api/v1/map-tiles/ and /api/v1/map-files/, from MAP_DIR).
import { layers, namedFlavor } from "@protomaps/basemaps";
import type { StyleSpecification } from "maplibre-gl";

export const CREDIT = '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap</a>';

// What deploy/map-refresh.sh cuts (its MAP_MAXZOOM and MAP_BBOX): written here so the first
// tile needs no question before it.
const MAX_ZOOM = 15;
const BOUNDS: [number, number, number, number] = [34.2, 29.45, 35.95, 33.35];

/** Protomaps' light colours, quieter: the trip is the strongest thing on the map. */
const QUIET = {
  ...namedFlavor("light"),
  background: "#e4e8ed",
  earth: "#f1f2f3",
  water: "#c5d9e8",
  park_a: "#dde9dc",
  park_b: "#d3e4d2",
  wood_a: "#dfe9dd",
  wood_b: "#d5e3d3",
  scrub_a: "#e4ebe0",
  scrub_b: "#dce6d8",
  industrial: "#e9ebee",
  school: "#eceaf0",
  hospital: "#f1e9ea",
  military: "#e9ebee",
  aerodrome: "#e6e9ee",
  beach: "#f0ece0",
};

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
    layers: layers("protomaps", QUIET, { lang: "he" }),
  };
}
