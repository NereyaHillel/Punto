import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { serveTile } from "@/server/map-tiles";

// The committed Playwright map: zoom 0-12 around Shoham.
const FIXTURE = path.join(process.cwd(), "e2e/fixtures/map/israel.pmtiles");
const tileAt = (z: number, lon: number, lat: number): [string, string, string] => {
  const n = 2 ** z;
  const r = (lat * Math.PI) / 180;
  const y = ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n;
  return [String(z), String(Math.floor(((lon + 180) / 360) * n)), String(Math.floor(y))];
};
const SHOHAM = tileAt(12, 34.93, 32.0);

let dir: string;
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), "tiles-"));
  fs.copyFileSync(FIXTURE, path.join(dir, "israel.pmtiles"));
});
afterEach(() => fs.rmSync(dir, { recursive: true, force: true }));

const get = (tile: [string, string, string], headers: Record<string, string> = {}) =>
  serveTile(dir, tile, new Headers(headers), "/api/v1/map-tiles/x");

describe("serving map tiles", () => {
  it("serves a whole tile, gzipped as it is stored, to be kept for a week", async () => {
    const r = await get(SHOHAM);
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toBe("application/vnd.mapbox-vector-tile");
    expect(r.headers.get("content-encoding")).toBe("gzip");
    expect(r.headers.get("cache-control")).toBe("public, max-age=604800, stale-while-revalidate=2592000");
    const body = Buffer.from(await r.arrayBuffer());
    expect(zlib.gunzipSync(body).length).toBeGreaterThan(body.length);
  });

  it("answers If-None-Match with 304", async () => {
    const etag = (await get(SHOHAM)).headers.get("etag")!;
    expect((await get(SHOHAM, { "if-none-match": etag })).status).toBe(304);
    expect((await get(SHOHAM, { "if-none-match": `W/${etag}` })).status).toBe(304); // a proxy may weaken it
  });

  it("an empty place is 204, not an error", async () => {
    expect((await get(tileAt(12, 10, 50))).status).toBe(204);
    expect((await get(["15", "0", "0"])).status).toBe(204); // deeper than this map goes
  });

  it.each([
    [["12", "4096", "0"]],
    [["12", "0", "-1"]],
    [["1.5", "0", "0"]],
    [["99", "0", "0"]],
    [["a", "b", "c"]],
    [["", "0", "0"]],
  ] as [[string, string, string]][])("refuses %j with 404 problem+json", async (tile) => {
    const r = await get(tile);
    expect(r.status).toBe(404);
    expect(r.headers.get("content-type")).toBe("application/problem+json");
    expect(r.headers.get("cache-control")).toBe("no-store");
    expect(r.headers.get("content-encoding")).toBe("gzip"); // as everything under this path
    expect(JSON.parse(zlib.gunzipSync(await r.arrayBuffer()).toString()).code).toBe("NOT_FOUND");
  });

  it("without a map file: 404, and the tiles come once it lands", async () => {
    fs.rmSync(path.join(dir, "israel.pmtiles"));
    expect((await get(SHOHAM)).status).toBe(404);
    fs.copyFileSync(FIXTURE, path.join(dir, "israel.pmtiles"));
    expect((await get(SHOHAM)).status).toBe(200);
  });

  it("the monthly refresh is picked up without a restart", async () => {
    expect((await get(SHOHAM)).status).toBe(200);
    const next = path.join(dir, "israel.pmtiles.tmp");
    fs.writeFileSync(next, "broken"); // a different file: proof that it is the one being read
    fs.renameSync(next, path.join(dir, "israel.pmtiles"));
    expect((await get(SHOHAM)).status).toBe(503);
    fs.copyFileSync(FIXTURE, next);
    fs.renameSync(next, path.join(dir, "israel.pmtiles"));
    expect((await get(SHOHAM)).status).toBe(200);
  });
});
