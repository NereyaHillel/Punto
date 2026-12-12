import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";

// Spec §4 / map-tiles design: the maps load nothing from OpenStreetMap's tile servers.
it("no source file loads tiles from OpenStreetMap's tile servers", () => {
  const src = path.join(process.cwd(), "src");
  const offenders: string[] = [];
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (/\.(ts|tsx|css)$/.test(entry.name) && !full.endsWith("no-osm-tiles.test.ts")) {
        if (fs.readFileSync(full, "utf8").includes("tile.openstreetmap" + ".org")) offenders.push(full);
      }
    }
  };
  walk(src);
  expect(offenders).toEqual([]);
});
