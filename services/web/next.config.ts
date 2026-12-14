import type { NextConfig } from "next";

// No `cacheComponents`: with it Next may pre-build a GET handler into a fixed answer,
// and these forward live bus data.
const nextConfig: NextConfig = {
  // MapLibre's worker sits under its version (scripts/copy-maplibre-worker.mjs): a new one
  // is a new address, so it may be kept for good.
  // Tiles and fonts are always sent gzipped (src/server/gzipped.ts), and only here can that
  // be said: Next drops a route's own Content-Encoding.
  headers: async () => [
    {
      source: "/maplibre/:path*",
      headers: [{ key: "Cache-Control", value: "public, max-age=31536000, immutable" }],
    },
    ...["/api/v1/map-tiles/:path*", "/api/v1/map-files/fonts/:path*"].map((source) => ({
      source,
      headers: [{ key: "Content-Encoding", value: "gzip" }],
    })),
  ],
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
