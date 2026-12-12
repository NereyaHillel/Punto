import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const controls: { options: unknown; container: HTMLElement }[] = [];
vi.mock("maplibre-gl", () => ({
  AttributionControl: class {
      container = { classList: { add: vi.fn(), remove: vi.fn() } } as unknown as HTMLElement;
      constructor(public options: unknown) {
        controls.push(this as never);
      }
      onAdd() {
        return this.container;
      }
    },
}));

import { addCredit } from "@/lib/map-credit";

function fakeMap() {
  const handlers: Record<string, () => void> = {};
  return {
    handlers,
    addControl: vi.fn(),
    getContainer: () => ({ querySelector: () => null }),
    once: vi.fn((event: string, fn: () => void) => (handlers[event] = fn)),
  };
}

beforeEach(() => {
  controls.length = 0;
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

describe("the map credit", () => {
  it("is a compact control, open at first, closed after 5 s", () => {
    const map = fakeMap();
    const credit = addCredit(map as never);
    expect(map.addControl).toHaveBeenCalledWith(controls[0], "bottom-right");
    expect(controls[0].options).toEqual({ compact: true });
    expect(credit.open).toBe(true);
    vi.advanceTimersByTime(4999);
    expect(credit.open).toBe(true);
    vi.advanceTimersByTime(1);
    expect(credit.open).toBe(false);
  });

  it("closes on the first move, whichever comes first", () => {
    const map = fakeMap();
    const credit = addCredit(map as never);
    map.handlers.movestart();
    expect(credit.open).toBe(false);
    vi.advanceTimersByTime(5000);
    expect(credit.open).toBe(false);
  });
});
