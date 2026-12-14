import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mapDir, serveMapFile } from "@/server/map-files";

let dir: string;
let outside: string;
const BYTES = Buffer.from(Array.from({ length: 1000 }, (_, i) => i % 256));

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), "map-"));
  outside = fs.mkdtempSync(path.join(os.tmpdir(), "outside-"));
  fs.writeFileSync(path.join(dir, "a.png"), BYTES);
  fs.mkdirSync(path.join(dir, "fonts", "Noto Sans Regular"), { recursive: true });
  fs.writeFileSync(path.join(dir, "fonts", "Noto Sans Regular", "0-255.pbf"), "glyphs");
  fs.writeFileSync(path.join(dir, "style.json"), "{}");
  fs.writeFileSync(path.join(dir, "light.png"), "png");
  fs.writeFileSync(path.join(dir, "rtl.js"), "js");
  fs.writeFileSync(path.join(dir, "bad.txt"), "no");
  fs.writeFileSync(path.join(outside, "secret.png"), "secret");
});
afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
  fs.rmSync(outside, { recursive: true, force: true });
  vi.restoreAllMocks();
});

const get = (parts: string[], headers: Record<string, string> = {}) =>
  serveMapFile(dir, parts, new Headers(headers), "/api/v1/map-files/x");
const json = async (r: Response) => {
  const body = await bytes(r);
  return JSON.parse((r.headers.get("content-encoding") === "gzip" ? zlib.gunzipSync(body) : body).toString());
};
const bytes = async (r: Response) => Buffer.from(await r.arrayBuffer());

describe("serving map files", () => {
  it("serves the whole file with its type, length, ETag and cache", async () => {
    const r = await get(["a.png"]);
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toBe("image/png");
    expect(r.headers.get("etag")).toMatch(/^"1000-\d+"$/);
    expect(r.headers.get("cache-control")).toBe("public, max-age=604800, stale-while-revalidate=2592000");
    expect((await bytes(r)).equals(BYTES)).toBe(true);
  });

  it("sends everything under fonts/ gzipped, errors too, as next.config.ts says", async () => {
    for (const [name, status, text] of [["0-255.pbf", 200, "glyphs"], ["9-9.pbf", 404, "NOT_FOUND"]] as const) {
      const r = await get(["fonts", "Noto Sans Regular", name]);
      expect(r.status).toBe(status);
      expect(r.headers.get("content-encoding")).toBe("gzip");
      expect(zlib.gunzipSync(await bytes(r)).toString()).toContain(text);
    }
    expect((await get(["light.png"])).headers.get("content-encoding")).toBeNull();
  });

  it("never hands out the tile archive: tiles have their own route", async () => {
    fs.writeFileSync(path.join(dir, "israel.pmtiles"), "tiles");
    expect((await get(["israel.pmtiles"])).status).toBe(404);
  });

  it("answers If-None-Match with 304", async () => {
    const etag = (await get(["a.png"])).headers.get("etag")!;
    const r = await get(["a.png"], { "if-none-match": etag });
    expect(r.status).toBe(304);
  });

  it("changes the ETag when the file changes", async () => {
    const before = (await get(["a.png"])).headers.get("etag");
    fs.writeFileSync(path.join(dir, "a.png"), Buffer.concat([BYTES, BYTES]));
    const after = (await get(["a.png"])).headers.get("etag");
    expect(after).not.toBe(before);
  });

  // OUT stands for the outside folder's name, ABS for its absolute path (made per test).
  it.each([
    [["..", "OUT", "secret.png"]],
    [["%2e%2e", "OUT", "secret.png"]],
    [["ABS"]],
    [["fonts", "..", "..", "OUT", "secret.png"]],
    [["a.png\u0000.png"]],
  ])("never leaves the folder: %j", async (parts) => {
    const real = parts.map((p) =>
      p === "OUT" ? path.basename(outside) : p === "ABS" ? path.join(outside, "secret.png") : p,
    );
    const r = await get(real);
    expect(r.status).toBe(404);
    expect(r.headers.get("content-type")).toBe("application/problem+json");
    expect((await json(r)).code).toBe("NOT_FOUND");
  });

  it("refuses a symlink pointing out", async () => {
    fs.symlinkSync(path.join(outside, "secret.png"), path.join(dir, "link.png"));
    expect((await get(["link.png"])).status).toBe(404);
  });

  it("refuses other extensions, folders and missing files with 404 problem+json", async () => {
    for (const parts of [["bad.txt"], ["fonts"], ["nope.png"], []]) {
      const r = await get(parts);
      expect(r.status).toBe(404);
      expect((await json(r)).code).toBe("NOT_FOUND");
    }
  });

  it("refuses everything when the folder doesn't exist", async () => {
    const r = await serveMapFile(path.join(dir, "missing"), ["a.png"], new Headers(), "/x");
    expect(r.status).toBe(404);
  });

  it.each([
    [["fonts", "Noto Sans Regular", "0-255.pbf"], "application/x-protobuf"],
    [["style.json"], "application/json"],
    [["light.png"], "image/png"],
    [["rtl.js"], "text/javascript"],
  ])("serves %j as %s", async (parts, type) => {
    const r = await get(parts);
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toBe(type);
  });

  it("reads MAP_DIR on each call, defaulting to .map", () => {
    vi.stubEnv("MAP_DIR", "/srv/map");
    expect(mapDir()).toBe("/srv/map");
    vi.stubEnv("MAP_DIR", "");
    expect(mapDir()).toBe(path.join(process.cwd(), ".map"));
    vi.unstubAllEnvs();
  });
});
