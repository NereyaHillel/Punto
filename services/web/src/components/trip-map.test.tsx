// @vitest-environment jsdom
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("maplibre-gl", async () => (await import("@/test/fake-maplibre")).fakeMaplibre);
vi.mock("maplibre-gl/dist/maplibre-gl.css", () => ({}));

import TripMap, { lineStyle, WALK } from "@/components/trip-map";
import { FakeMap, FakeMarker, resetFakes } from "@/test/fake-maplibre";
import { RIDING_173, WAITING_444 } from "@/lib/trip-samples";

type Features = { features: { properties: Record<string, unknown>; geometry: { coordinates: unknown } }[] };

beforeEach(resetFakes);
afterEach(cleanup);

const LEGS = [RIDING_173, WAITING_444];
const BUS = { ...RIDING_173.bus, source: "estimated" as const };

function show(props: Partial<Parameters<typeof TripMap>[0]> = {}) {
  const all = { legs: LEGS, shapes: [null, null], walks: [[[32, 34.9], [32.01, 34.91]]] as [[number, number], [number, number]][], destination: [32.02, 34.95] as [number, number], bus: BUS, ...props };
  const view = render(<TripMap {...all} />);
  const map = FakeMap.last!;
  act(() => map.fire("style.load"));
  return { ...view, map, all };
}
const data = (map: FakeMap, id: string) => map.getSource(id)!.data as Features;
const layer = (map: FakeMap, id: string) => map.getLayer(id) as { paint: Record<string, unknown>; layout?: Record<string, unknown> };

describe("trip map lines", () => {
  it("buses are solid whatever their state; only walks are dotted, in grey", () => {
    for (const state of ["done", "riding", "waiting"] as const) expect(lineStyle[state]).not.toHaveProperty("dash");
    expect(lineStyle).toEqual({
      done: { color: "#9aa5b5", width: 8 },
      riding: { color: "#1b4fd1", width: 8 },
      waiting: { color: "#6f8fdc", width: 8 },
    });
    expect(WALK).toMatchObject({ color: "#9aa5b5", cap: "round" });
    expect(WALK.dash.length).toBeGreaterThan(0);
  });
});

describe("the trip map", () => {
  it("draws each bus's line with its state's colour, lon first", () => {
    const { map } = show();
    const lines = data(map, "trip-lines").features;
    expect(lines.map((f) => f.properties.state)).toEqual(["riding", "waiting"]);
    const first = (lines[0].geometry.coordinates as number[][])[0];
    expect(first).toEqual([RIDING_173.stops[0].lon, RIDING_173.stops[0].lat]);
    expect(JSON.stringify(layer(map, "trip-lines").paint)).toContain("#6f8fdc");
    expect(layer(map, "trip-lines").paint).not.toHaveProperty("line-dasharray");
  });

  it("draws each walk along its points, lon first", () => {
    const path: [number, number][] = [[32, 34.9], [32.005, 34.902], [32.01, 34.91]];
    const { map } = show({ walks: [path] });
    expect(data(map, "trip-walks").features[0].geometry.coordinates).toEqual([[34.9, 32], [34.902, 32.005], [34.91, 32.01]]);
  });

  it("draws walks as round grey dots", () => {
    const { map } = show();
    expect(data(map, "trip-walks").features).toHaveLength(1);
    expect(layer(map, "trip-walks").paint).toMatchObject({ "line-color": "#9aa5b5", "line-dasharray": WALK.dash });
    expect(layer(map, "trip-walks").layout).toMatchObject({ "line-cap": "round" });
  });

  it("draws the stops, larger where the rider boards or gets off", () => {
    const { map } = show();
    const stops = data(map, "trip-stops").features;
    const radius = (role: string) => stops.find((f) => f.properties.role === role)?.properties.radius;
    expect(radius("board")).toBe(8);
    expect(radius("between")).toBe(5);
  });

  it("shows the bus (estimated: a white middle) and the destination", () => {
    show();
    const classes = FakeMarker.all.map((m) => m.getElement().innerHTML);
    expect(classes.some((c) => c.includes("punto-bus punto-bus-estimated"))).toBe(true);
    expect(classes.some((c) => c.includes("punto-pin-origin"))).toBe(true);
  });

  describe("the bus between refreshes", () => {
    const buses = () => FakeMarker.all.filter((m) => !m.removed && m.getElement().innerHTML.includes("punto-bus"));
    const line: [number, number][] = [[32, 34.9], [32.01, 34.9]];
    const at = (lat: number) => ({ ...BUS, lat, lon: 34.9 });
    let reduced = false;
    beforeEach(() => {
      reduced = false;
      vi.stubGlobal("matchMedia", () => ({ matches: reduced }));
      vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance", "Date", "setTimeout", "clearTimeout"] });
    });
    afterEach(() => {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    });
    const pass = (ms: number) => act(() => void vi.advanceTimersByTime(ms));

    it("glides to its new place until the next refresh, as the same marker", () => {
      const { rerender, all } = show({ shapes: [line, null], bus: at(32.002) });
      const [marker] = buses();
      rerender(<TripMap {...all} bus={at(32.006)} />);
      expect(marker.lngLat[1]).toBeCloseTo(32.002);
      pass(15_000);
      expect(marker.lngLat[1]).toBeCloseTo(32.004, 4);
      rerender(<TripMap {...all} bus={at(32.006)} />); // the same place again: it doesn't start over
      pass(15_100);
      expect(marker.lngLat).toEqual([34.9, 32.006]);
      expect(buses()).toEqual([marker]);
    });

    it("a new place on the way: it goes on from where it is drawn", () => {
      const { rerender, all } = show({ shapes: [line, null], bus: at(32.002) });
      rerender(<TripMap {...all} bus={at(32.006)} />);
      pass(15_000);
      rerender(<TripMap {...all} bus={at(32.008)} />);
      pass(20);
      expect(buses()[0].lngLat[1]).toBeCloseTo(32.004, 4);
    });

    it("jumps after a long gap, and for a rider who asked for less motion", () => {
      const { rerender, all } = show({ shapes: [line, null], bus: at(32.002) });
      rerender(<TripMap {...all} bus={at(32.1)} />);
      expect(buses()[0].lngLat).toEqual([34.9, 32.1]);
      reduced = true;
      rerender(<TripMap {...all} bus={at(32.101)} />);
      expect(buses()[0].lngLat).toEqual([34.9, 32.101]);
    });

    it("another bus doesn't glide from the last one, and live looks live", () => {
      const { rerender, all } = show({ shapes: [line, null], bus: at(32.002) });
      const legs = [{ ...RIDING_173, state: "done" as const }, { ...WAITING_444, state: "riding" as const }];
      rerender(<TripMap {...all} legs={legs} bus={{ ...at(32.004), source: "live" }} />);
      expect(buses()).toHaveLength(1);
      expect(buses()[0].lngLat).toEqual([34.9, 32.004]);
      expect(buses()[0].getElement().innerHTML).not.toContain("punto-bus-estimated");
    });

    it("no bus any more: no marker", () => {
      const { rerender, all } = show({ shapes: [line, null], bus: at(32.002) });
      rerender(<TripMap {...all} bus={null} />);
      expect(buses()).toEqual([]);
    });
  });

  const plates = () => FakeMarker.all.filter((m) => !m.removed && "plate" in m.getElement().dataset);

  it("a plate halfway along each bus's line", () => {
    show({ shapes: [[[32, 34.9], [32.01, 34.9], [32.04, 34.9]], null] });
    expect(plates().map((m) => m.getElement().textContent)).toEqual(["173", "444"]);
    expect(plates()[0].lngLat[0]).toBeCloseTo(34.9);
    expect(plates()[0].lngLat[1]).toBeCloseTo(32.02);
  });

  it("a refresh adds no plate and moves none", () => {
    const { rerender, all } = show();
    const before = plates();
    rerender(<TripMap {...all} legs={[{ ...RIDING_173, stops_to_go: 1 }, WAITING_444]} />);
    expect(plates()).toEqual(before);
  });

  it("a line's name is text, never HTML", () => {
    show({ legs: [{ ...RIDING_173, line: { ...RIDING_173.line, short_name: "<b>1</b>" } }], shapes: [null] });
    expect(plates()[0].getElement().querySelector("b")).toBeNull();
  });

  it("names the stops where the rider boards or gets off, not those between", () => {
    const { map } = show();
    const names = data(map, "trip-names").features.map((f) => f.properties.name);
    expect(names).toEqual(["ברקת", "צומת חבל מודיעין", "חבל מודיעין", "שוהם מרכז"]);
    expect(layer(map, "trip-names").layout).toMatchObject({ "text-field": ["get", "name"] });
  });

  it("frames the trip once, not on every refresh", () => {
    const { map, rerender, all } = show();
    expect(map.fitBounds).toHaveBeenCalledOnce();
    rerender(<TripMap {...all} bus={{ ...BUS, lat: BUS.lat + 0.001 }} />);
    expect(map.fitBounds).toHaveBeenCalledOnce();
  });

  it("without WebGL: no crash, a plain notice instead of the map", async () => {
    FakeMap.noWebGl = true;
    const { findByText } = render(<TripMap legs={LEGS} shapes={[null, null]} walks={[]} destination={[32.02, 34.95]} bus={null} />);
    expect(await findByText("המפה לא זמינה בדפדפן הזה")).toBeTruthy();
  });

  it("refreshes in place: the same map, new data", () => {
    const { map, rerender, all } = show();
    rerender(<TripMap {...all} legs={[{ ...RIDING_173, state: "done" }, WAITING_444]} />);
    expect(FakeMap.last).toBe(map);
    expect(data(map, "trip-lines").features[0].properties.state).toBe("done");
  });
});

describe("a route drawn before it is started", () => {
  it("another route is framed again, and the start has a pin only when it is known", () => {
    const { map, all, rerender, container } = show({ frame: "a", origin: [32.1, 34.8] });
    expect(container).toBeTruthy();
    const starts = () => FakeMarker.all.filter((m) => m.getElement().querySelector(".punto-pin-start"));
    expect(starts()).toHaveLength(1);
    expect(map.fitBounds).toHaveBeenCalledTimes(1);
    rerender(<TripMap {...all} walks={[]} />); // new data for the same route
    expect(map.fitBounds).toHaveBeenCalledTimes(1);
    rerender(<TripMap {...all} frame="b" origin={null} />);
    expect(map.fitBounds).toHaveBeenCalledTimes(2);
    expect(starts().every((m) => m.removed)).toBe(true);
  });
});
