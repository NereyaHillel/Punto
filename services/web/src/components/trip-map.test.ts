import { describe, expect, it, vi } from "vitest";

vi.mock("leaflet", () => ({ default: { divIcon: () => ({}) } }));
vi.mock("react-leaflet", () => ({}));
vi.mock("leaflet/dist/leaflet.css", () => ({}));

import { lineStyle, WALK } from "@/components/trip-map";

describe("trip map lines", () => {
  it("buses are solid whatever their state; only walks are dotted, in grey", () => {
    for (const state of ["done", "riding", "waiting"] as const) expect(lineStyle[state]).not.toHaveProperty("dashArray");
    expect(WALK.dashArray).toBeTruthy();
    expect(WALK.lineCap).toBe("round");
    expect(WALK.color).toBe("#9aa5b5");
  });
});
