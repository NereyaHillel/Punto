// MapLibre draws tiles in a web worker it loads by URL; Next's bundling can't serve that
// file, so it is copied into public/ before every build and dev start (map-tiles design).
import { copyFileSync, mkdirSync } from "node:fs";

mkdirSync("public/maplibre", { recursive: true });
copyFileSync("node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs", "public/maplibre/maplibre-gl-worker.mjs");
