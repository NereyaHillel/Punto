import { expect, test } from "@playwright/test";

import { riding, setUp, toTheCards } from "./helpers";

test("on a PC the chat and the trip sit beside the map", async ({ page }) => {
  await setUp(page);
  await page.goto("/");
  const map = page.locator("[data-map-slot] canvas.maplibregl-canvas");
  await expect(map).toHaveCount(1); // from the opening screen
  await toTheCards(page);
  await expect(page.locator("[data-map-slot] .punto-plate")).toHaveText(["173", "444"]); // the open card's route
  await page.getByRole("button", { name: "התחלה" }).click();
  await expect(page.getByRole("heading", { name: "עוד 2 תחנות" })).toBeVisible();
  await expect(riding(page)).toBeVisible();
  await expect(map).toHaveCount(1);
  await expect(page.locator("[data-map-slot] .punto-plate")).toHaveText(["173", "444"]);
  await expect(page.getByRole("button", { name: "מפה" })).toHaveCount(0); // no switch: both are in view
  await page.getByRole("button", { name: "לצ'אט" }).click();
  await expect(page.getByRole("button", { name: "התחלה" })).toBeVisible();
});

test("the map is really drawn from our tiles, gzipped and kept by caches", async ({ page }) => {
  const tile = page.waitForResponse((r) => r.url().includes("/api/v1/map-tiles/") && r.status() === 200);
  // Fonts are asked for only once a tile was read and has names to write.
  const font = page.waitForResponse((r) => r.url().includes("/api/v1/map-files/fonts/"));
  await setUp(page);
  await page.goto("/");
  for (const response of [await tile, await font]) {
    expect(response.status()).toBe(200);
    expect(response.headers()["content-encoding"]).toBe("gzip");
    expect(response.headers()["cache-control"]).toContain("max-age=604800");
  }
});
