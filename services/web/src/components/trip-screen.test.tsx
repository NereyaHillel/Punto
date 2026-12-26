// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppFrame } from "@/components/app-frame";
import { TripMap } from "@/components/trip-map-loader";
import { TripScreen } from "@/components/trip-screen";
import { JOURNEY, RIDING, RIDING_173, WAITING_444 } from "@/lib/trip-samples";
import type { JourneyTracking } from "@/lib/types";
import { useTripData } from "@/lib/use-trip-data";
import { stubWidth } from "@/test/width";

// The real map needs a browser; this stand-in lists what it was given.
vi.mock("@/components/trip-map-loader", () => ({
  TripMap: (props: { legs: { state: string }[]; shapes: unknown[]; walks: unknown[]; bus: unknown }) => (
    <div data-testid="map" data-legs={props.legs.map((l) => l.state).join(",")}
      data-shapes={props.shapes.length} data-walks={props.walks.length} data-bus={props.bus ? "yes" : "no"}
      data-points={(props.walks as unknown[][]).map((w) => w.length).join(",")} />
  ),
}));

let answers: (JourneyTracking | null)[] = [];
let resizeTo: (wide: boolean) => void;
beforeEach(() => {
  answers = [RIDING];
  resizeTo = stubWidth(false);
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

const TRIP = { journey: JOURNEY, startedAt: "2026-12-09T12:34:00+02:00" };
type Shown = Partial<Omit<Parameters<typeof TripScreen>[0], "data">> & { destination?: [number, number] };

/** The trip as the chat shows it: in the sidebar, with its map beside it when there is room. */
function Trip({ destination, ...props }: Shown) {
  const data = useTripData(TRIP, destination)!;
  return (
    <AppFrame
      sidebar={<TripScreen data={data} onBack={vi.fn()} onReplan={vi.fn()} {...props} />}
      map={data.map && <TripMap {...data.map} />}
    />
  );
}
const show = (props: Shown = {}) => render(<Trip {...props} />);
const riding = () => screen.findByRole("region", { name: "קו 173 · אתם עליו" });
/** A stop's row, by its name. */
const row = (region: HTMLElement, name: string) => within(region).getByText(name).closest("li")!;
const leg = (n: number) => screen.getAllByRole("region")[n];

describe("the trip screen", () => {
  it("lists each bus's stops with marks, the dot and the walk", async () => {
    show();
    await riding();
    const first = within(leg(0));
    expect(first.getByText("האוטובוס כאן")).toBeTruthy();
    expect(row(leg(0), "ברקת").textContent).toContain("עליתם כאן");
    expect(row(leg(0), "ברקת").textContent).toMatch(/12:35.*12:36/); // the timetable's, then expected
    expect(row(leg(0), "צומת חבל מודיעין").textContent).toContain("יורדים כאן");
    // The dot after the second stop (bus_after 1).
    const items = leg(0).querySelectorAll("li");
    expect(items[2].getAttribute("data-bus")).toBe("here");
    expect(screen.getByText("הולכים 116 מ' (2 דק') לחבל מודיעין")).toBeTruthy();
    expect(screen.getByText("3 דק' לפני ה-444 · אם תפספסו: הבא בעוד 55 דק'")).toBeTruthy();
    expect(screen.getByText("הולכים 2 דק' ליעד · מגיעים 13:00")).toBeTruthy();
    expect(within(screen.getByRole("banner")).getByText("שוהם מרכז")).toBeTruthy(); // the destination
  });

  it("one line runs through the whole trip: buses, the change and the last walk", async () => {
    show();
    await riding();
    const rows = [...document.querySelectorAll<HTMLElement>("[data-row]")];
    expect(rows.map((el) => el.dataset.row)).toEqual(["stop", "stop", "bus", "stop", "stop", "walk", "stop", "stop", "stop", "end"]);
    const halves = rows.map((el) => [...el.querySelectorAll<HTMLElement>("[data-stretch]")].map((h) => h.dataset.stretch));
    expect(halves).toEqual([
      ["passed"], ["passed", "passed"], ["passed", "ahead"], ["ahead", "ahead"], ["ahead", "walk"],
      ["walk", "walk"],
      ["walk", "later"], ["later", "later"], ["later", "walk"], ["walk"],
    ]);
  });

  it("the walk to the first stop is there until the rider has boarded", async () => {
    show();
    await riding();
    expect(screen.queryByText("הולכים 300 מ' (4 דק') לברקת")).toBeNull();
    cleanup();
    const stops = RIDING_173.stops.map((stop) => ({ ...stop, passed: false }));
    answers = [{ ...RIDING, legs: [{ ...RIDING_173, bus_after: -1, stops }, WAITING_444] }];
    show();
    await riding();
    expect(screen.getByText("הולכים 300 מ' (4 דק') לברקת")).toBeTruthy();
    const rows = [...document.querySelectorAll<HTMLElement>("[data-row]")];
    const halves = rows.slice(0, 2).map((el) => [...el.querySelectorAll<HTMLElement>("[data-stretch]")].map((h) => h.dataset.stretch));
    expect(rows[0].dataset.row).toBe("walk");
    expect(halves).toEqual([["walk"], ["walk", "ahead"]]);
  });

  it("each bus's plate is where it is boarded", async () => {
    show();
    await riding();
    const plates = [...document.querySelectorAll("[data-row=stop] [data-plate]")];
    expect(plates.map((p) => p.textContent)).toEqual(["173", "444"]);
    expect(plates.map((p) => /ברקת|חבל מודיעין/.test(p.closest("li")!.textContent!))).toEqual([true, true]);
  });

  it("the trust and its reason are under the header, until the rider arrives", async () => {
    show();
    await riding();
    expect(screen.getByText("כדאי לשים לב")).toBeTruthy();
    expect(screen.getByText("חיבור צפוף בצומת חבל מודיעין: יש לכם 4 דק'.")).toBeTruthy();
    cleanup();
    answers = [{ ...RIDING, current_leg: null }];
    show();
    await screen.findByRole("heading", { name: "הגעתם" });
    expect(document.querySelector("[data-trust]")).toBeNull();
  });

  it("long names in the header wrap, they are never cut", async () => {
    show();
    const header = (await screen.findByRole("heading", { name: "עוד 2 תחנות" })).closest("header")!;
    expect(header.innerHTML).not.toMatch(/truncate|line-clamp|whitespace-nowrap/);
  });

  it("crossing 1024 px keeps one map and doesn't load the trip again", async () => {
    show();
    await riding();
    const loads = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes("journey-trackings")).length;
    const before = loads();
    act(() => resizeTo(true));
    expect(screen.getAllByTestId("map")).toHaveLength(1);
    expect(loads()).toBe(before);
    expect(await riding()).toBeTruthy();
  });

  it("waiting and done legs look different", async () => {
    answers = [{ ...RIDING, current_leg: 1, legs: [{ ...RIDING_173, state: "done" }, { ...WAITING_444, state: "riding", bus_after: 0 }] }];
    show();
    await screen.findByRole("region", { name: "קו 173 · ירדתם" });
    expect(leg(0).getAttribute("data-state")).toBe("done");
    expect(leg(1).getAttribute("data-state")).toBe("riding");
  });

  it("a later bus is waiting", async () => {
    show();
    await screen.findByRole("region", { name: "קו 444 · אחר כך" });
    expect(leg(1).getAttribute("data-state")).toBe("waiting");
    expect(row(leg(1), "חבל מודיעין").textContent).toContain("עולים כאן");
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
    expect(screen.queryByRole("region", { name: /אתם עליו/ })).toBeNull();
    expect(screen.queryByText("עולים בברקת")).toBeNull();
    fireEvent.click(within(banner).getByRole("button", { name: "לתכנן מחדש מכאן" }));
    expect(onReplan).toHaveBeenCalledOnce();
  });

  it("waiting for the first bus: no bus on the map, the header says where you board", async () => {
    const waiting = { ...RIDING_173, state: "waiting" as const, bus_after: -1, stops_to_go: 4 };
    answers = [{ ...RIDING, legs: [waiting, WAITING_444] }];
    show();
    fireEvent.click(await screen.findByRole("button", { name: "מפה" }));
    expect((await screen.findByTestId("map")).dataset.bus).toBe("no");
    expect(screen.getByRole("heading", { name: "קו 173" })).toBeTruthy();
    expect(screen.getByText("עולים בברקת")).toBeTruthy();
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

  it("the switch shows the map with shapes and walks, under the same header", async () => {
    show();
    await riding();
    fireEvent.click(screen.getByRole("button", { name: "מפה" }));
    const map = await screen.findByTestId("map");
    expect(map.dataset.legs).toBe("riding,waiting");
    expect(map.dataset.walks).toBe("1");
    await waitFor(() => expect(screen.getByTestId("map").dataset.shapes).toBe("2"));
    expect(screen.getByRole("heading", { name: "עוד 2 תחנות" })).toBeTruthy();
    expect(screen.getByText("עד ההחלפה בצומת חבל מודיעין")).toBeTruthy();
    expect(screen.getByText(/12:40$/)).toBeTruthy(); // how fresh it is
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
    await riding();
    fireEvent.click(screen.getByRole("button", { name: "מפה" }));
    const map = await screen.findByTestId("map");
    expect(map.dataset.walks).toBe("2"); // the change, and from the last stop to the destination
    await waitFor(() => expect(screen.getByTestId("map").dataset.points).toBe("3,3"));
    expect(asked).toHaveLength(2);
    expect(asked[1]).toContain(`to=${encodeURIComponent("32.05,34.96")}`);
  });

  it("desktop shows both without the switch", async () => {
    stubWidth(true);
    show();
    await riding();
    expect(screen.getByTestId("map")).toBeTruthy();
    expect(screen.getAllByTestId("map")).toHaveLength(1);
  });

  it("a failed poll keeps the screen and shows the stale line", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: new Date("2026-12-09T12:40:00+02:00") });
    answers = [RIDING, null];
    show();
    await riding();
    expect(screen.getByText("מתעדכן כל 30 שניות · עודכן 12:40")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(150_000);
    });
    expect(screen.getByRole("region", { name: "קו 173 · אתם עליו" })).toBeTruthy();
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
    await riding();
    const urls = (fetch as unknown as { mock: { calls: [RequestInfo][] } }).mock.calls.map((c) => String(c[0]));
    expect(urls.every((u) => u.startsWith("/api/v1/"))).toBe(true);
  });
});
