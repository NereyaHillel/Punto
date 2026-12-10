import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  // Vite's own transform handles JSX; the React plugin isn't needed for tests.
  oxc: { jsx: { runtime: "automatic" } },
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
      // `server-only` throws outside a Next server build; tests import server code directly.
      "server-only": fileURLToPath(new URL("./vitest.server-only.ts", import.meta.url)),
    },
  },
  test: {
    environment: "node",
    unstubGlobals: true,
    unstubEnvs: true,
    include: ["src/**/*.test.{ts,tsx}"], // e2e/ is Playwright's
  },
});
