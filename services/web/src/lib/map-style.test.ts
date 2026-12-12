import { describe, expect, it } from "vitest";

import { mapStyle } from "@/lib/map-style";

describe("the map style", () => {
  const style = mapStyle("http://web.test");

  it("takes everything from our own map files", () => {
    const source = style.sources.protomaps as { type: string; url: string };
    expect(source).toMatchObject({ type: "vector", url: "pmtiles://http://web.test/api/v1/map-files/israel.pmtiles" });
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
