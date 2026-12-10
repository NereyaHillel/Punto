import { expect, type Page, test } from "@playwright/test";

// The fixtures' moment: 12:40 on 2026-12-09, as transit's answers say.
const NOW = new Date("2026-12-09T12:40:00+02:00");
const BLANK_TILE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=",
  "base64",
);

async function setUp(page: Page) {
  await page.clock.install({ time: NOW });
  await page.route("https://tile.openstreetmap.org/**", (route) =>
    route.fulfill({ contentType: "image/png", body: BLANK_TILE }),
  );
  await page.request.post("http://127.0.0.1:4010/__fail", { data: { fail: false } });
}

async function toTheCards(page: Page) {
  await page.goto("/");
  const box = page.getByRole("textbox", { name: "הודעה" });
  await box.fill("לשוהם עכשיו");
  await box.press("Enter");
  await page.getByRole("button", { name: "אישור" }).click();
  await expect(page.getByRole("button", { name: "התחלה" })).toBeVisible(); // the top card open
}

test("chat to trip screen", async ({ page }) => {
  await setUp(page);
  await toTheCards(page);
  await expect(page.getByText("כדאי לשים לב").first()).toBeVisible();

  await page.getByRole("button", { name: "התחלה" }).click();
  await expect(page.getByText("אתם עליו")).toBeVisible();
  await expect(page.getByText("צומת חבל מודיעין · יורדים כאן")).toBeVisible();
  // The chat stays underneath (hidden) with the same words in its open card: only what's shown.
  await expect(page.getByText("הולכים 116 מ' (2 דק') לחבל מודיעין").filter({ visible: true })).toBeVisible();
  await expect(page.locator('[data-bus="here"]')).toBeVisible();

  await page.getByRole("button", { name: "מפה" }).click();
  await expect(page.locator(".leaflet-container")).toBeVisible();
  // The route is drawn (the fixture's line runs straight north, so it is 0 px wide: not "visible").
  await expect(page.locator(".leaflet-overlay-pane path").first()).toBeAttached();
  await expect(page.getByText("התחנה הבאה")).toBeVisible();
  await expect(page.getByText("עוד 2 תחנות עד ההחלפה")).toBeVisible();

  await page.getByRole("button", { name: "לצ'אט" }).click();
  await expect(page.getByRole("button", { name: "התחלה" })).toBeVisible(); // the chat as it was
  await expect(page.getByRole("textbox", { name: "הודעה" })).toBeVisible();
});

test("a failed refresh keeps the screen", async ({ page }) => {
  await setUp(page);
  await toTheCards(page);
  await page.getByRole("button", { name: "התחלה" }).click();
  await expect(page.getByText("מתעדכן כל 30 שניות · עודכן 12:40")).toBeVisible();

  await page.request.post("http://127.0.0.1:4010/__fail", { data: { fail: true } });
  await page.clock.fastForward("02:30");
  await expect(page.getByText("אין עדכון מאז 12:40")).toBeVisible();
  await expect(page.getByText("אתם עליו")).toBeVisible(); // the last answer stays
});

test("missed the bus: plan again from here", async ({ page }) => {
  await setUp(page);
  await toTheCards(page);
  await page.getByRole("button", { name: "התחלה" }).click();
  await page.getByRole("button", { name: "פספסתי את האוטובוס" }).click();
  await expect(page.getByText("מתכננים מחדש מהמקום שלכם.")).toBeVisible();
});
