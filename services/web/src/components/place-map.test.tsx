// @vitest-environment jsdom
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("maplibre-gl", async () => (await import("@/test/fake-maplibre")).fakeMaplibre);
vi.mock("maplibre-gl/dist/maplibre-gl.css", () => ({}));
vi.mock("pmtiles", () => ({ Protocol: class { tile = vi.fn(); } }));

import PlaceMap from "@/components/place-map";
import { FakeMap, FakeMarker, resetFakes } from "@/test/fake-maplibre";

const ORIGIN = { name: "Home", lat: 32.07, lon: 34.79 };
const DEST = { name: "Azrieli", lat: 32.074, lon: 34.792 };
const STOP = { code: 21002, name_he: "קניון עזריאלי", name_en: null, city_he: null, lat: 32.0746, lon: 34.7921 };

beforeEach(() => {
  resetFakes();
  vi.useFakeTimers();
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ items: [STOP], truncated: false })));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function show(props: Partial<Parameters<typeof PlaceMap>[0]> = {}) {
  const onMove = vi.fn();
  const onStop = vi.fn();
  const view = render(<PlaceMap origin={ORIGIN} destination={DEST} onMove={onMove} onStop={onStop} {...props} />);
  const map = FakeMap.last!;
  act(() => map.fire("style.load"));
  return { ...view, map, onMove, onStop };
}

const stopsData = (map: FakeMap) => (map.getSource("stops")!.data as { features: unknown[] }).features;

describe("the confirm map", () => {
  it("starts at MapLibre zoom 13 on the origin, lon first", () => {
    const { map } = show();
    expect(map.options.zoom).toBe(13);
    expect(map.options.center).toEqual([34.79, 32.07]);
  });

  it("shows two draggable pins, and a drag reports the new point", () => {
    const { onMove } = show();
    const pins = FakeMarker.all.filter((m) => m.options.draggable);
    expect(pins).toHaveLength(2);
    expect(pins[1].getElement().innerHTML).toContain("punto-pin-destination");
    pins[1].setLngLat([34.8, 32.1]);
    pins[1].handlers.dragend();
    expect(onMove).toHaveBeenCalledWith("destination", 32.1, 34.8);
  });

  it("frames the places once, and not again after a pin moves", () => {
    const { map, rerender, onMove, onStop } = show();
    expect(map.fitBounds).toHaveBeenCalledOnce();
    expect(map.fitBounds.mock.calls[0][1]).toMatchObject({ maxZoom: 15, animate: false });
    rerender(<PlaceMap origin={{ ...ORIGIN, lat: 32.05 }} destination={DEST} onMove={onMove} onStop={onStop} />);
    expect(map.fitBounds).toHaveBeenCalledOnce();
  });

  it("shows the stops in view only from zoom 14", async () => {
    const { map } = show();
    map.zoom = 13;
    act(() => map.fire("moveend"));
    await act(async () => vi.advanceTimersByTimeAsync(500));
    expect(stopsData(map)).toEqual([]);
    map.zoom = 14;
    act(() => map.fire("moveend"));
    await act(async () => vi.advanceTimersByTimeAsync(500));
    expect(stopsData(map)).toHaveLength(1);
  });

  it("a tap on a stop reports that stop", async () => {
    const { map, onStop } = show();
    map.zoom = 15;
    act(() => map.fire("moveend"));
    await act(async () => vi.advanceTimersByTimeAsync(500));
    act(() => map.fireLayer("click", "stops", { features: [{ properties: { code: 21002 } }] }));
    expect(onStop).toHaveBeenCalledWith(STOP);
  });

  it("without a map file, the pins and the stops still work", async () => {
    const { map, onStop } = show();
    expect(() => act(() => map.fire("error", { error: new Error("404 israel.pmtiles") }))).not.toThrow();
    expect(FakeMarker.all.filter((m) => m.options.draggable)).toHaveLength(2);
    map.zoom = 15;
    act(() => map.fire("moveend"));
    await act(async () => vi.advanceTimersByTimeAsync(500));
    act(() => map.fireLayer("click", "stops", { features: [{ properties: { code: 21002 } }] }));
    expect(onStop).toHaveBeenCalledWith(STOP);
  });

  it("without WebGL: no crash, a plain notice instead of the map", async () => {
    vi.useRealTimers(); // findByText polls with timers
    FakeMap.noWebGl = true;
    const { findByText } = render(<PlaceMap origin={ORIGIN} destination={DEST} onMove={vi.fn()} onStop={vi.fn()} />);
    expect(await findByText("המפה לא זמינה בדפדפן הזה")).toBeTruthy();
  });

  it("removes the map when it goes away", () => {
    const { map, unmount } = show();
    unmount();
    expect(map.removed).toBe(true);
  });
});
