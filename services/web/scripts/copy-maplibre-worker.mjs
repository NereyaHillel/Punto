// MapLibre draws tiles in a web worker it loads by URL; Next's bundling can't serve that
// file, so it is copied into public/ before every build and dev start (map-tiles design),
// under MapLibre's version: browsers and CloudFront keep it for good (next.config.ts).
import { copyFileSync, mkdirSync, readFileSync, rmSync } from "node:fs";

const { version } = JSON.parse(readFileSync("node_modules/maplibre-gl/package.json", "utf-8"));
rmSync("public/maplibre", { recursive: true, force: true });
mkdirSync(`public/maplibre/${version}`, { recursive: true });
copyFileSync("node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs", `public/maplibre/${version}/maplibre-gl-worker.mjs`);
