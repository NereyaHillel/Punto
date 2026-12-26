// @vitest-environment jsdom
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { JOURNEY } from "@/lib/trip-samples";
import type { Journey } from "@/lib/types";
import { useRoutePreview } from "@/lib/use-route-preview";

const FROM = { name: "בית", lat: 32.1, lon: 34.8 };
const TO = { name: "עבודה", lat: 32.2, lon: 34.95 };
const PLACES = { origin: FROM, destination: TO };
const LINE = [[32.039, 34.9], [32.037, 34.91], [32.035, 34.9]];
const OTHER: Journey = { ...JOURNEY, id: "j2", legs: [JOURNEY.legs[1]], connections: [] };

let asked: string[];
beforeEach(() => {
  asked = [];
  vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL) => {
    asked.push(String(url));
    return String(url).includes("/shapes/T173") ? Response.json({ points: LINE }) : new Response("no", { status: 503 });
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const shapes = () => asked.filter((url) => url.includes("/shapes/"));

it("no route: nothing is drawn and nothing is asked", () => {
  const { result } = renderHook(() => useRoutePreview(null, PLACES));
  expect(result.current).toBeNull();
  expect(asked).toEqual([]);
});

it("draws the route between the confirmed places, with no bus on it", async () => {
  const { result } = renderHook(() => useRoutePreview(JOURNEY, PLACES));
  const drawn = result.current!;
  expect(drawn.legs.map((leg) => leg.state)).toEqual(["riding", "waiting"]);
  expect(drawn.legs[0].stops.map((s) => [s.name_he, s.role])).toEqual([["ברקת", "board"], ["צומת חבל מודיעין", "alight"]]);
  expect(drawn).toMatchObject({ bus: null, origin: [32.1, 34.8], destination: [32.2, 34.95], frame: "j1" });
  expect(drawn.walks).toHaveLength(3); // to the first stop, at the change, from the last stop
  // A bus's line once it arrives; one that can't be had stays straight.
  await waitFor(() => expect(result.current!.shapes).toEqual([LINE, null]));
});

it("an unknown start has no first walk and no pin", () => {
  const { result } = renderHook(() => useRoutePreview(JOURNEY, { origin: null, destination: TO }));
  expect(result.current!.origin).toBeNull();
  expect(result.current!.walks).toHaveLength(2);
});

it("a card opened again asks for its lines once", async () => {
  const { result, rerender } = renderHook(({ journey }) => useRoutePreview(journey, PLACES), { initialProps: { journey: JOURNEY } });
  await waitFor(() => expect(result.current!.shapes).toHaveLength(2));
  rerender({ journey: OTHER });
  await waitFor(() => expect(result.current!.shapes).toEqual([null]));
  rerender({ journey: JOURNEY });
  expect(result.current!.shapes).toEqual([LINE, null]);
  expect(shapes()).toHaveLength(3);
});
