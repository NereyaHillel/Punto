import { describe, expect, it } from "vitest";

import { barParts } from "@/lib/trip-bar";
import { JOURNEY } from "@/lib/trip-samples";

describe("a route's bar", () => {
  it("walks, waits and buses in travel order, adding up to the whole trip", () => {
    const parts = barParts(JOURNEY);
    expect(parts).toEqual([
      { kind: "walk", minutes: 4 }, { kind: "bus", minutes: 9, line: "173" },
      { kind: "walk", minutes: 2 }, { kind: "wait", minutes: 4 },
      { kind: "bus", minutes: 8, line: "444" }, { kind: "walk", minutes: 2 },
    ]);
    expect(parts.reduce((sum, p) => sum + p.minutes, 0)).toBe(JOURNEY.total_min);
  });

  it("a wait before the first bus is its own part", () => {
    const parts = barParts({ ...JOURNEY, leave_at: "2026-12-09T12:26:00+02:00" });
    expect(parts.slice(0, 2)).toEqual([{ kind: "walk", minutes: 4 }, { kind: "wait", minutes: 5 }]);
  });

  it("a change at the same stop has no walk", () => {
    const connections = [{ ...JOURNEY.connections[0], walk_m: 0, walk_min: 0 }];
    expect(barParts({ ...JOURNEY, connections }).map((p) => p.kind)).toEqual(["walk", "bus", "wait", "bus", "walk"]);
  });

  it("over midnight", () => {
    const [first] = JOURNEY.legs;
    const legs = [{
      ...first,
      board: { ...first.board, time: "2026-12-09T23:55:00+02:00" },
      alight: { ...first.alight, time: "2026-12-10T00:10:00+02:00" },
    }];
    const late = { ...JOURNEY, legs, connections: [], leave_at: "2026-12-09T23:51:00+02:00", arrive_at: "2026-12-10T00:12:00+02:00" };
    expect(barParts(late).map((p) => p.minutes)).toEqual([4, 15, 2]);
  });

  it("never a negative or empty walk or wait", () => {
    const early = { ...JOURNEY, leave_at: "2026-12-09T12:33:00+02:00" };
    expect(barParts(early).every((p) => p.minutes > 0)).toBe(true);
  });
});
