// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { JOURNEY, RIDING } from "@/lib/trip-samples";
import { type Trip, useTripData } from "@/lib/use-trip-data";

const FIRST: Trip = { journey: JOURNEY, startedAt: "2026-12-09T12:34:00+02:00" };
const SECOND: Trip = { journey: { ...JOURNEY, id: "j2" }, startedAt: "2026-12-09T14:00:00+02:00" };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) =>
    String(input).includes("journey-trackings") ? Response.json(RIDING) : Response.json({ points: [[32, 34.9], [32.1, 34.9]] })));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const follow = (trip: Trip | null) =>
  renderHook(({ trip }: { trip: Trip | null }) => useTripData(trip), { initialProps: { trip } });

it("no trip, no requests", () => {
  const { result } = follow(null);
  expect(result.current).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it.each([
  ["a second trip never shows the first one's stops", SECOND],
  ["the same route started again loads again", { ...FIRST, startedAt: "2026-12-09T12:50:00+02:00" }],
])("%s", async (_name, next) => {
  const { result, rerender } = follow(FIRST);
  await waitFor(() => expect(result.current?.tracking).toBeTruthy());
  rerender({ trip: next });
  expect(result.current?.tracking).toBeUndefined();
  expect(result.current?.map).toBeNull();
  await waitFor(() => expect(result.current?.tracking).toBeTruthy());
});

it("closing the trip stops the refresh", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const { result, rerender } = follow(FIRST);
  await waitFor(() => expect(result.current?.tracking).toBeTruthy());
  rerender({ trip: null });
  expect(result.current).toBeNull();
  const asked = vi.mocked(fetch).mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(90_000));
  expect(vi.mocked(fetch).mock.calls.length).toBe(asked);
});
