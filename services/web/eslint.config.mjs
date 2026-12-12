import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    // The maps draw Punto's own tiles (map-tiles design): OpenStreetMap's tile servers
    // allow only light use.
    rules: {
      "no-restricted-syntax": [
        "error",
        {
          selector: "Literal[value=/tile\\.openstreetmap\\.org/]",
          message: "Use Punto's own map files (/api/v1/map-files/), not OpenStreetMap's tile servers.",
        },
        {
          selector: "TemplateElement[value.raw=/tile\\.openstreetmap\\.org/]",
          message: "Use Punto's own map files (/api/v1/map-files/), not OpenStreetMap's tile servers.",
        },
      ],
    },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    // MapLibre's worker, copied at build (scripts/copy-maplibre-worker.mjs).
    "public/maplibre/**",
    // The committed map fixture for Playwright (third-party files from deploy/map-refresh.sh).
    "e2e/fixtures/map/**",
  ]),
]);

export default eslintConfig;
