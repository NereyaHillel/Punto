import { expect, test } from "@playwright/test";

import { riding, setUp, toTheCards } from "./helpers";

test("on a PC the chat and the trip sit beside the map", async ({ page }) => {
  await setUp(page);
  await page.goto("/");
  const map = page.locator("[data-map-slot] canvas.maplibregl-canvas");
  await expect(map).toHaveCount(1); // from the opening screen
  await toTheCards(page);
  await page.getByRole("button", { name: "התחלה" }).click();
  await expect(page.getByRole("heading", { name: "עוד 2 תחנות" })).toBeVisible();
  await expect(riding(page)).toBeVisible();
  await expect(map).toHaveCount(1);
  await expect(page.locator("[data-map-slot] .punto-plate")).toHaveText(["173", "444"]);
  await expect(page.getByRole("button", { name: "מפה" })).toHaveCount(0); // no switch: both are in view
  await page.getByRole("button", { name: "לצ'אט" }).click();
  await expect(page.getByRole("button", { name: "התחלה" })).toBeVisible();
});
