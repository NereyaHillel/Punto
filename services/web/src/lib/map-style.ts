// The map's look (map-tiles design): Protomaps' light style with Hebrew names, drawn
// from Punto's own map files only (/api/v1/map-files/, served by web from MAP_DIR).
import { layers, namedFlavor } from "@protomaps/basemaps";
import type { StyleSpecification } from "maplibre-gl";

export const CREDIT = '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap</a>';

/** Where web serves the map files, for a page at `origin`. */
export const mapFiles = (origin: string) => `${origin}/api/v1/map-files`;

export function mapStyle(origin: string): StyleSpecification {
  const files = mapFiles(origin);
  return {
    version: 8,
    glyphs: `${files}/fonts/{fontstack}/{range}.pbf`,
    sprite: `${files}/sprites/light`,
    sources: {
      protomaps: { type: "vector", url: `pmtiles://${files}/israel.pmtiles`, attribution: CREDIT },
    },
    layers: layers("protomaps", namedFlavor("light"), { lang: "he" }),
  };
}
