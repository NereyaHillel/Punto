import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stopsInView } from "@/lib/stops-in-view";
import type { StopItem } from "@/lib/types";

const STOP: StopItem = { code: 1, name_he: "א", name_en: null, city_he: null, lat: 32, lon: 34.8 };
const BOX: [number, number, number, number] = [34.79, 31.99, 34.81, 32.01];

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("stops in the map view", () => {
  it("loads stops only at zoom 14 or more, for the view, after a pause", async () => {
    const load = vi.fn(async () => [STOP]);
    const shown = vi.fn();
    const view = stopsInView(load, shown);
    view(BOX, 13);
    await vi.advanceTimersByTimeAsync(1000);
    expect(load).not.toHaveBeenCalled();
    expect(shown).toHaveBeenLastCalledWith([]); // zoomed out: none
    view(BOX, 14);
    await vi.advanceTimersByTimeAsync(399);
    expect(load).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(load).toHaveBeenCalledWith(BOX, expect.any(AbortSignal));
    expect(shown).toHaveBeenLastCalledWith([STOP]);
  });

  it("an older answer never replaces a newer one, and a failure leaves no stops", async () => {
    let answer!: (stops: StopItem[] | null) => void;
    const slow = new Promise<StopItem[] | null>((resolve) => (answer = resolve));
    const signals: AbortSignal[] = [];
    const load = vi
      .fn<(box: typeof BOX, signal: AbortSignal) => Promise<StopItem[] | null>>()
      .mockImplementationOnce((_b, signal) => (signals.push(signal), slow))
      .mockImplementationOnce(async (_b, signal) => (signals.push(signal), null));
    const shown = vi.fn();
    const view = stopsInView(load, shown);
    view(BOX, 16);
    await vi.advanceTimersByTimeAsync(400);
    view(BOX, 17); // the rider pans again before the first answer
    await vi.advanceTimersByTimeAsync(400);
    expect(signals[0].aborted).toBe(true);
    expect(shown).toHaveBeenLastCalledWith([]); // the second failed: no stops
    answer([STOP]); // the first answers late
    await vi.advanceTimersByTimeAsync(0);
    expect(shown).toHaveBeenLastCalledWith([]);
  });

  it("stop() cancels what is pending", async () => {
    const load = vi.fn(async () => [STOP]);
    const view = stopsInView(load, vi.fn());
    view(BOX, 16);
    view.stop();
    await vi.advanceTimersByTimeAsync(1000);
    expect(load).not.toHaveBeenCalled();
  });
});
