import { describe, expect, it } from "vitest";

import { glidePath, pointAlong } from "@/lib/glide";

type Point = [number, number];
// North 1 km, then east 1 km (about): an L.
const CORNER: Point = [32.009, 34.9];
const LINE: Point[] = [[32, 34.9], CORNER, [32.009, 34.9106]];

describe("the bus's way to its new place", () => {
  it("follows the line around a corner, from and to the exact places", () => {
    const from: Point = [32.005, 34.9001];
    const to: Point = [32.0091, 34.905];
    expect(glidePath(LINE, from, to)).toEqual([from, CORNER, to]);
  });

  it("goes back along the line when the new place is behind", () => {
    const from: Point = [32.009, 34.905];
    const to: Point = [32.005, 34.9];
    expect(glidePath(LINE, from, to)).toEqual([from, CORNER, to]);
  });

  it("goes straight without a line", () => {
    expect(glidePath([], [32, 34.9], [32.001, 34.9])).toEqual([[32, 34.9], [32.001, 34.9]]);
  });

  it("goes straight when the line would be a long way round", () => {
    // Out 2 km and back on the parallel street, 20 m away.
    const loop: Point[] = [[32, 34.9], [32.018, 34.9], [32.018, 34.9002], [32, 34.9002]];
    const from: Point = [32.001, 34.9];
    const to: Point = [32.001, 34.9002];
    expect(glidePath(loop, from, to)).toEqual([from, to]);
  });

  it("jumps (null) when too far, or when it hasn't moved", () => {
    expect(glidePath([], [32, 34.9], [32.05, 34.9])).toBeNull();
    expect(glidePath(LINE, [32, 34.9], [32, 34.9])).toBeNull();
  });
});

describe("a point along the way", () => {
  it("moves at an even speed and ends exactly at the end", () => {
    const way: Point[] = [[32, 34.9], [32.003, 34.9], [32.004, 34.9]];
    expect(pointAlong(way, 0)).toEqual([32, 34.9]);
    expect(pointAlong(way, 0.5)[0]).toBeCloseTo(32.002);
    expect(pointAlong(way, 1)).toEqual([32.004, 34.9]);
    expect(pointAlong(way, 2)).toEqual([32.004, 34.9]);
  });
});
