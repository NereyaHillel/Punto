import { describe, expect, it } from "vitest";

import { mapStyle } from "@/lib/map-style";

describe("the map style", () => {
  const style = mapStyle("http://web.test");

  it("takes everything from our own map files", () => {
    const source = style.sources.protomaps as { type: string };
    expect(source).toMatchObject({
      type: "vector",
      tiles: ["http://web.test/api/v1/map-tiles/{z}/{x}/{y}"],
      maxzoom: 15, // deploy/map-refresh.sh's: deeper zooms stretch these tiles
      bounds: [34.2, 29.45, 35.95, 33.35], // and its box: nothing is asked for outside it
    });
    expect(style.glyphs).toBe("http://web.test/api/v1/map-files/fonts/{fontstack}/{range}.pbf");
    expect(style.sprite).toBe("http://web.test/api/v1/map-files/sprites/light");
  });

  it("is Protomaps' light style, with Hebrew names", () => {
    expect(style.layers.length).toBeGreaterThan(20);
    expect(JSON.stringify(style.layers)).toContain("name:he");
  });

  it("credits OpenStreetMap, linked to its copyright page", () => {
    const source = style.sources.protomaps as { attribution: string };
    expect(source.attribution).toBe('<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap</a>');
  });
});
