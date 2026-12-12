// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TripScreen } from "@/components/trip-screen";
import { JOURNEY, RIDING, RIDING_173, WAITING_444 } from "@/lib/trip-samples";
import type { JourneyTracking } from "@/lib/types";

// The real map needs a browser; this stand-in lists what it was given.
vi.mock("@/components/trip-map-loader", () => ({
  TripMap: (props: { legs: { state: string }[]; shapes: unknown[]; walks: unknown[]; bus: unknown }) => (
    <div data-testid="map" data-legs={props.legs.map((l) => l.state).join(",")}
      data-shapes={props.shapes.length} data-walks={props.walks.length} data-bus={props.bus ? "yes" : "no"}
      data-points={(props.walks as unknown[][]).map((w) => w.length).join(",")} />
  ),
}));

let answers: (JourneyTracking | null)[] = [];
let wide = false;
beforeEach(() => {
  answers = [RIDING];
  wide = false;
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: wide && q.includes("1024"), media: q,
    addEventListener: () => {}, removeEventListener: () => {},
  }));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/shapes/")) return Response.json({ points: [[32, 34.9], [32.01, 34.9]] });
      const next = answers.length > 1 ? answers.shift()! : answers[0];
      return next ? Response.json(next) : new Response("down", { status: 503 });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const show = (props: Partial<Parameters<typeof TripScreen>[0]> = {}) =>
  render(<TripScreen journey={JOURNEY} startedAt="2026-12-09T12:34:00+02:00" onBack={vi.fn()} onReplan={vi.fn()} {...props} />);
const leg = (n: number) => screen.getAllByRole("region")[n];

describe("the trip screen", () => {
  it("lists each bus's stops with marks, the dot and the walk", async () => {
    show();
    await screen.findByText("אתם עליו");
    const first = within(leg(0));
    expect(first.getByText("ברקת · עליתם כאן")).toBeTruthy();
    expect(first.getByText("צומת חבל מודיעין · יורדים כאן")).toBeTruthy();
    // The dot after the second stop (bus_after 1).
    const items = leg(0).querySelectorAll("li");
    expect(items[2].getAttribute("data-bus")).toBe("here");
    expect(screen.getByText("הולכים 116 מ' (2 דק') לחבל מודיעין")).toBeTruthy();
    expect(screen.getByText("3 דק' לפני ה-444 · אם תפספסו: הבא בעוד 55 דק'")).toBeTruthy();
    expect(screen.getByText("הולכים 2 דק' ליעד · מגיעים 13:00")).toBeTruthy();
    expect(screen.getByText("שוהם מרכז")).toBeTruthy(); // the destination in the header
  });

  it("one solid line runs through every dot: no gaps, no dashes", async () => {
    answers = [{ ...RIDING, legs: [{ ...RIDING_173, bus: { ...RIDING_173.bus, source: "estimated", gps_age_min: null } }, WAITING_444] }];
    const { container } = show();
    await screen.findByText("אתם עליו");
    for (const n of [0, 1]) {
      const rows = [...leg(n).querySelectorAll("li")];
      const rails = rows.map((li) => li.querySelector<HTMLElement>("[data-rail]"));
      expect(rails.every(Boolean)).toBe(true); // the bus's own row too
      expect(rails[0]!.style.top).not.toBe("0px"); // starts at the first dot
      expect(rails.at(-1)!.style.height).not.toBe(""); // ends at the last dot
      for (const rail of rails.slice(1, -1)) expect([rail!.style.top, rail!.style.bottom]).toEqual(["0px", "0px"]);
    }
    expect(container.querySelector("[class*=dashed], [class*=dotted]")).toBeNull();
  });

  it("waiting and done legs look different", async () => {
    answers = [{ ...RIDING, current_leg: 1, legs: [{ ...RIDING_173, state: "done" }, { ...WAITING_444, state: "riding", bus_after: 0 }] }];
    show();
    await screen.findByText("ירדתם");
    expect(leg(0).getAttribute("data-state")).toBe("done");
    expect(leg(1).getAttribute("data-state")).toBe("riding");
  });

  it("a later bus is waiting", async () => {
    show();
    await screen.findByText("אחר כך");
    expect(leg(1).getAttribute("data-state")).toBe("waiting");
    expect(within(leg(1)).getByText("חבל מודיעין · עולים כאן")).toBeTruthy();
  });

  it("an estimated bus says so", async () => {
    answers = [{ ...RIDING, legs: [{ ...RIDING_173, bus: { ...RIDING_173.bus, source: "estimated", gps_age_min: null } }, WAITING_444] }];
    show();
    expect(await within(await screen.findByRole("region", { name: /173/ })).findByText("משוער לפי לוח הזמנים")).toBeTruthy();
  });

  it("a late start shows the banner, not a riding bus", async () => {
    const onReplan = vi.fn();
    // As transit sends it: the missed first bus is "waiting", not ridden.
    const missedFirst = { ...RIDING_173, state: "waiting" as const, bus_after: -1, stops_to_go: null };
    answers = [{ ...RIDING, legs: [missedFirst, WAITING_444], missed: { kind: "first_bus", fallback_min: null } }];
    show({ onReplan });
    const banner = await screen.findByRole("alert");
    expect(within(banner).getByText("האוטובוס כבר עבר")).toBeTruthy();
    expect(document.querySelector('[data-bus="here"]')).toBeNull();
    expect(screen.queryByText("אתם עליו")).toBeNull();
    fireEvent.click(within(banner).getByRole("button", { name: "לתכנן מחדש מכאן" }));
    expect(onReplan).toHaveBeenCalledOnce();
  });

  it("waiting for the first bus: no bus on the map, the next stop is where you board", async () => {
    const waiting = { ...RIDING_173, state: "waiting" as const, bus_after: -1, stops_to_go: 4 };
    answers = [{ ...RIDING, legs: [waiting, WAITING_444] }];
    show();
    fireEvent.click(await screen.findByRole("button", { name: "מפה" }));
    expect((await screen.findByTestId("map")).dataset.bus).toBe("no");
    expect(screen.getByText("ברקת")).toBeTruthy();
    expect(screen.queryByText(/עוד \d+ תחנות/)).toBeNull();
  });

  it("a first answer that fails says so", async () => {
    answers = [null];
    show();
    expect(await screen.findByText("אין כרגע נתונים על הנסיעה. מנסים שוב כל 30 שניות.")).toBeTruthy();
  });

  it("an arrived trip is never stale", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: new Date("2026-12-09T12:40:00+02:00") });
    answers = [{ ...RIDING, current_leg: null, legs: [{ ...RIDING_173, state: "done" }, { ...WAITING_444, state: "done" }] }];
    show();
    await screen.findByText("הגעתם");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300_000);
    });
    expect(screen.queryByText(/אין עדכון מאז/)).toBeNull();
  });

  it("a broken change says so with its next bus", async () => {
    answers = [{ ...RIDING, missed: { kind: "change", fallback_min: 55 } }];
    show();
    const banner = await screen.findByRole("alert");
    expect(within(banner).getByText("ההחלפה כבר לא תצליח")).toBeTruthy();
    expect(within(banner).getByText("הבא אחריו בעוד 55 דק'")).toBeTruthy();
  });

  it("missed the bus: the rider says so", async () => {
    const onReplan = vi.fn();
    show({ onReplan });
    fireEvent.click(await screen.findByRole("button", { name: "פספסתי את האוטובוס" }));
    expect(onReplan).toHaveBeenCalledOnce();
  });

  it("arrived", async () => {
    answers = [{ ...RIDING, current_leg: null, legs: [{ ...RIDING_173, state: "done" }, { ...WAITING_444, state: "done" }] }];
    show();
    expect(await screen.findByText("הגעתם")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "פספסתי את האוטובוס" })).toBeNull();
  });

  it("the switch shows the map with shapes, walks and the next-stop card", async () => {
    show();
    await screen.findByText("אתם עליו");
    fireEvent.click(screen.getByRole("button", { name: "מפה" }));
    const map = await screen.findByTestId("map");
    expect(map.dataset.legs).toBe("riding,waiting");
    expect(map.dataset.walks).toBe("1");
    await waitFor(() => expect(screen.getByTestId("map").dataset.shapes).toBe("2"));
    expect(screen.getByText("התחנה הבאה")).toBeTruthy();
    expect(screen.getByText("הזית")).toBeTruthy();
    expect(screen.getByText("עוד 2 תחנות עד ההחלפה")).toBeTruthy();
  });

  it("draws the walks along their real paths, and the walk to the destination", async () => {
    const asked: string[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/walk-paths")) {
        asked.push(url);
        const params = new URL(url, "http://web").searchParams;
        const [a, b] = [params.get("from")!, params.get("to")!].map((p) => p.split(",").map(Number));
        return Response.json({ source: "route", distance_m: 300, points: [a, [32.03, 34.93], b] });
      }
      return base(input, init);
    });
    show({ destination: [32.05, 34.96] });
    await screen.findByText("אתם עליו");
    fireEvent.click(screen.getByRole("button", { name: "מפה" }));
    const map = await screen.findByTestId("map");
    expect(map.dataset.walks).toBe("2"); // the change, and from the last stop to the destination
    await waitFor(() => expect(screen.getByTestId("map").dataset.points).toBe("3,3"));
    expect(asked).toHaveLength(2);
    expect(asked[1]).toContain(`to=${encodeURIComponent("32.05,34.96")}`);
  });

  it("desktop shows both without the switch", async () => {
    wide = true;
    show();
    await screen.findByText("אתם עליו");
    expect(screen.getByTestId("map")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "מפה" })).toBeNull();
  });

  it("a failed poll keeps the screen and shows the stale line", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: new Date("2026-12-09T12:40:00+02:00") });
    answers = [RIDING, null];
    show();
    await screen.findByText("אתם עליו");
    expect(screen.getByText("מתעדכן כל 30 שניות · עודכן 12:40")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(150_000);
    });
    expect(screen.getByText("אתם עליו")).toBeTruthy();
    expect(screen.getByText("אין עדכון מאז 12:40")).toBeTruthy();
  });

  it("back to the chat", async () => {
    const onBack = vi.fn();
    show({ onBack });
    fireEvent.click(screen.getByRole("button", { name: "לצ'אט" }));
    expect(onBack).toHaveBeenCalledOnce();
  });

  it("asks only for /api/v1/*", async () => {
    show();
    await screen.findByText("אתם עליו");
    const urls = (fetch as unknown as { mock: { calls: [RequestInfo][] } }).mock.calls.map((c) => String(c[0]));
    expect(urls.every((u) => u.startsWith("/api/v1/"))).toBe(true);
  });
});
