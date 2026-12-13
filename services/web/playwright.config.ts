import { defineConfig, devices } from "@playwright/test";

// End to end with transit and the assistant mocked (e2e/mock-services.mjs): no real service,
// no network. The maps draw a tiny committed map (e2e/fixtures/map, from deploy/map-refresh.sh).
const MOCK = "http://127.0.0.1:4010";
const WEB_PORT = 3100;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    ...devices["Desktop Chrome"],
    locale: "he-IL",
    timezoneId: "Asia/Jerusalem",
    geolocation: { latitude: 32.0168, longitude: 34.9457 },
    permissions: ["geolocation"],
    trace: "retain-on-failure",
  },
  projects: [
    { name: "phone", testMatch: "trip.spec.ts", use: { viewport: { width: 390, height: 844 } } },
    { name: "pc", testMatch: "wide.spec.ts", use: { viewport: { width: 1440, height: 900 } } },
  ],
  webServer: [
    {
      command: "node e2e/mock-services.mjs",
      url: `${MOCK}/v1/reliability`,
      reuseExistingServer: !process.env.CI,
    },
    {
      command: `npm run build && npx next start -p ${WEB_PORT}`, // one port flag (npm start sets 3000)
      url: `http://127.0.0.1:${WEB_PORT}/health`,
      timeout: 240_000,
      reuseExistingServer: !process.env.CI,
      env: { TRANSIT_URL: MOCK, ASSISTANT_URL: MOCK, MAP_DIR: `${process.cwd()}/e2e/fixtures/map` },
    },
  ],
});
