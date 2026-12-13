import { expect, type Page } from "@playwright/test";

// The fixtures' moment: 12:40 on 2026-12-09, as transit's answers say.
const NOW = new Date("2026-12-09T12:40:00+02:00");

export async function setUp(page: Page) {
  await page.clock.install({ time: NOW });
  await page.request.post("http://127.0.0.1:4010/__fail", { data: { fail: false } });
}

export async function toTheCards(page: Page) {
  await page.goto("/");
  const box = page.getByRole("textbox", { name: "הודעה" });
  await box.fill("לשוהם עכשיו");
  await box.press("Enter");
  await page.getByRole("button", { name: "אישור" }).click();
  await expect(page.getByRole("button", { name: "התחלה" })).toBeVisible(); // the top card open
}

/** The first bus's part of the stop list, while the rider is on it. */
export const riding = (page: Page) => page.getByRole("region", { name: "קו 173 · אתם עליו" });
