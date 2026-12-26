import { expect, test } from "@playwright/test";

import { riding, setUp, toTheCards } from "./helpers";

test("chat to trip screen", async ({ page }) => {
  await setUp(page);
  await toTheCards(page);
  await expect(page.getByText("כדאי לשים לב").first()).toBeVisible();

  await page.getByRole("button", { name: "התחלה" }).click();
  await expect(riding(page)).toBeVisible();
  await expect(riding(page).getByRole("listitem").filter({ hasText: "צומת חבל מודיעין" })).toContainText("יורדים כאן");
  // The chat stays underneath (hidden) with the same words in its open card: only what's shown.
  await expect(page.getByText("הולכים 116 מ' (2 דק') לחבל מודיעין").filter({ visible: true })).toBeVisible();
  await expect(page.locator('[data-bus="here"]')).toBeVisible();

  await page.getByRole("button", { name: "מפה" }).click();
  // MapLibre draws the route into its canvas, from our own map files.
  await expect(page.locator("canvas.maplibregl-canvas").filter({ visible: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "עוד 2 תחנות" })).toBeVisible();
  await expect(page.getByText("עד ההחלפה בצומת חבל מודיעין")).toBeVisible();

  await page.getByRole("button", { name: "לצ'אט" }).click();
  await expect(page.getByRole("button", { name: "התחלה" })).toBeVisible(); // the chat as it was
  await expect(page.getByRole("textbox", { name: "הודעה" })).toBeVisible();
});

test("a failed refresh keeps the screen", async ({ page }) => {
  await setUp(page);
  await toTheCards(page);
  await page.getByRole("button", { name: "התחלה" }).click();
  await expect(page.getByText("מתעדכן כל 30 שניות · עודכן 12:40")).toBeVisible();

  // Only this page's: the mock services are shared with the tests running beside this one.
  await page.route("**/api/v1/journey-trackings", (route) =>
    route.fulfill({ status: 503, contentType: "application/problem+json", body: '{"code":"UNAVAILABLE"}' }),
  );
  await page.clock.fastForward("02:30");
  await expect(page.getByText("אין עדכון מאז 12:40")).toBeVisible();
  await expect(riding(page)).toBeVisible(); // the last answer stays
});

test("missed the bus: plan again from here", async ({ page }) => {
  await setUp(page);
  await toTheCards(page);
  await page.getByRole("button", { name: "התחלה" }).click();
  await page.getByRole("button", { name: "פספסתי את האוטובוס" }).click();
  await expect(page.getByText("מתכננים מחדש מהמקום שלכם.")).toBeVisible();
});

test("a computer in dark mode: the message box stays white while waiting", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await setUp(page);
  await page.route("**/api/v1/chat", () => {}); // no answer yet
  await page.goto("/");
  const box = page.getByRole("textbox", { name: "הודעה" });
  await expect(box).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  await box.fill("לשוהם עכשיו");
  await box.press("Enter");
  await expect(box).toBeDisabled();
  await expect(box).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
});

const APP = "http://127.0.0.1:3100";

test("maps come only from our own server", async ({ page }) => {
  const elsewhere: string[] = [];
  const tiles: number[] = [];
  page.on("request", (r) => {
    if (!r.url().startsWith(APP) && !r.url().startsWith("data:") && !r.url().startsWith("blob:")) elsewhere.push(r.url());
  });
  page.on("response", (r) => {
    if (r.url().includes("/api/v1/map-tiles/")) tiles.push(r.status());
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
  await expect.poll(() => tiles.length).toBeGreaterThan(0); // our own (204 here: the test map stops at zoom 12)
  expect(tiles.filter((status) => status !== 200 && status !== 204)).toEqual([]);
  expect(elsewhere).toEqual([]);
});

test("no map file: the trip screen still works", async ({ page }) => {
  await page.route(/\/api\/v1\/map-(files|tiles)\//, (route) =>
    route.fulfill({ status: 404, contentType: "application/problem+json", body: '{"code":"NOT_FOUND"}' }),
  );
  await setUp(page);
  await toTheCards(page);
  await page.getByRole("button", { name: "התחלה" }).click();
  await expect(riding(page)).toBeVisible();
  await page.getByRole("button", { name: "מפה" }).click();
  await expect(page.locator("canvas.maplibregl-canvas").filter({ visible: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "עוד 2 תחנות" })).toBeVisible();
  await expect(page.locator(".maplibregl-marker .punto-pin-origin").filter({ visible: true })).toHaveCount(1); // still drawn
});

test("three buses fit a narrow phone", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  // The same answer, with a third bus on its first option.
  await page.route("**/api/v1/chat", async (route) => {
    const response = await route.fetch();
    const body = (await response.text()).split("\n").map((line) => {
      if (!line.startsWith("data: ") || !line.includes('"options"')) return line;
      const data = JSON.parse(line.slice(6));
      const [first] = data.options ?? [];
      if (!first?.legs) return line;
      data.options.push({ ...structuredClone(first), id: "another" }); // to open instead
      const last = first.legs.at(-1);
      first.legs.push({ ...last, line: { ...last.line, short_name: "480א" }, trip: { ...last.trip, id: "T480" } });
      first.connections.push({ ...first.connections[0] });
      return `data: ${JSON.stringify(data)}`;
    });
    await route.fulfill({ response, body: body.join("\n") });
  });
  await setUp(page);
  await toTheCards(page);
  const first = page.locator("article").first();
  const plates = first.locator("[data-plate]");
  const fits = async () => {
    await expect(plates).toHaveText(["173", "444", "480א"]);
    const card = (await first.boundingBox())!;
    for (const plate of await plates.all()) {
      const box = (await plate.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(card.x);
      expect(box.x + box.width).toBeLessThanOrEqual(card.x + card.width);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  };
  await fits(); // open: beside each bus's stop
  await page.locator("article").last().locator("button[aria-expanded]").click();
  await expect(first.locator('[data-part="bus"]')).toHaveCount(3); // closed: on the bar
  await fits();
});

test("the message box stays at the bottom, however long the chat", async ({ page }) => {
  await setUp(page);
  await toTheCards(page);
  // Sorting shows a new list of cards each time: the chat grows far past the screen.
  for (let lists = 2; lists <= 4; lists++) {
    await page.getByRole("button", { name: "פחות הליכה" }).last().click();
    await expect(page.getByRole("button", { name: "פחות הליכה" })).toHaveCount(lists);
  }
  const layout = await page.evaluate(() => ({
    tooTall: document.documentElement.scrollHeight - window.innerHeight,
    scrolled: window.scrollY,
    box: window.innerHeight - document.querySelector("form")!.getBoundingClientRect().bottom,
  }));
  expect(layout.tooTall).toBe(0); // only the chat scrolls, never the page
  expect(layout.scrolled).toBe(0);
  expect(layout.box).toBeLessThan(30);
});
