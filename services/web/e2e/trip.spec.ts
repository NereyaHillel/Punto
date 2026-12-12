import { expect, type Page, test } from "@playwright/test";

// The fixtures' moment: 12:40 on 2026-12-09, as transit's answers say.
const NOW = new Date("2026-12-09T12:40:00+02:00");

async function setUp(page: Page) {
  await page.clock.install({ time: NOW });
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
  // MapLibre draws the route into its canvas, from our own map files.
  await expect(page.locator("canvas.maplibregl-canvas").filter({ visible: true })).toBeVisible();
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

const APP = "http://127.0.0.1:3100";

test("maps come only from our own server", async ({ page }) => {
  const elsewhere: string[] = [];
  const tiles: number[] = [];
  page.on("request", (r) => {
    if (!r.url().startsWith(APP) && !r.url().startsWith("data:") && !r.url().startsWith("blob:")) elsewhere.push(r.url());
  });
  page.on("response", (r) => {
    if (r.url().includes("/api/v1/map-files/israel.pmtiles")) tiles.push(r.status());
  });
  await setUp(page);
  await page.goto("/");
  const box = page.getByRole("textbox", { name: "הודעה" });
  await box.fill("לשוהם עכשיו");
  await box.press("Enter");
  // The map really draws: its two pins are placed (they wait for the map to load).
  await expect(page.locator(".maplibregl-marker .punto-pin")).toHaveCount(2);
  await page.getByRole("button", { name: "אישור" }).click();
  await page.getByRole("button", { name: "התחלה" }).click();
  await page.getByRole("button", { name: "מפה" }).click();
  await expect(page.locator("canvas.maplibregl-canvas").filter({ visible: true })).toBeVisible();
  await expect(page.locator(".maplibregl-marker .punto-pin-origin").filter({ visible: true })).toHaveCount(1); // the destination
  await expect.poll(() => tiles.includes(206)).toBe(true); // byte ranges of our own tile file
  expect(elsewhere).toEqual([]);
});

test("no map file: the trip screen still works", async ({ page }) => {
  await page.route("**/api/v1/map-files/**", (route) =>
    route.fulfill({ status: 404, contentType: "application/problem+json", body: '{"code":"NOT_FOUND"}' }),
  );
  await setUp(page);
  await toTheCards(page);
  await page.getByRole("button", { name: "התחלה" }).click();
  await expect(page.getByText("אתם עליו")).toBeVisible();
  await page.getByRole("button", { name: "מפה" }).click();
  await expect(page.locator("canvas.maplibregl-canvas").filter({ visible: true })).toBeVisible();
  await expect(page.getByText("התחנה הבאה")).toBeVisible();
  await expect(page.locator(".maplibregl-marker .punto-pin-origin").filter({ visible: true })).toHaveCount(1); // still drawn
});
