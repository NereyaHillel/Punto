import type { NextConfig } from "next";

// No `cacheComponents`: with it Next may pre-build a GET handler into a fixed answer,
// and these forward live bus data.
const nextConfig: NextConfig = {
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
