import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mapDir, serveMapFile } from "@/server/map-files";

let dir: string;
let outside: string;
const BYTES = Buffer.from(Array.from({ length: 1000 }, (_, i) => i % 256));

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), "map-"));
  outside = fs.mkdtempSync(path.join(os.tmpdir(), "outside-"));
  fs.writeFileSync(path.join(dir, "a.pmtiles"), BYTES);
  fs.mkdirSync(path.join(dir, "fonts", "Noto Sans Regular"), { recursive: true });
  fs.writeFileSync(path.join(dir, "fonts", "Noto Sans Regular", "0-255.pbf"), "glyphs");
  fs.writeFileSync(path.join(dir, "style.json"), "{}");
  fs.writeFileSync(path.join(dir, "light.png"), "png");
  fs.writeFileSync(path.join(dir, "rtl.js"), "js");
  fs.writeFileSync(path.join(dir, "bad.txt"), "no");
  fs.writeFileSync(path.join(outside, "secret.pmtiles"), "secret");
});
afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
  fs.rmSync(outside, { recursive: true, force: true });
  vi.restoreAllMocks();
});

const get = (parts: string[], headers: Record<string, string> = {}) =>
  serveMapFile(dir, parts, new Headers(headers), "/api/v1/map-files/x");
const bytes = async (r: Response) => Buffer.from(await r.arrayBuffer());

describe("serving map files", () => {
  it("serves the whole file with its type, length, ETag and cache", async () => {
    const r = await get(["a.pmtiles"]);
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toBe("application/octet-stream");
    expect(r.headers.get("content-length")).toBe("1000");
    expect(r.headers.get("accept-ranges")).toBe("bytes");
    expect(r.headers.get("etag")).toMatch(/^"1000-\d+"$/);
    expect(r.headers.get("cache-control")).toBe("public, max-age=86400");
    expect((await bytes(r)).equals(BYTES)).toBe(true);
  });

  it.each([
    ["bytes=0-99", 0, 99],
    ["bytes=900-", 900, 999],
    ["bytes=-100", 900, 999],
    ["bytes=990-5000", 990, 999], // an end past the file is cut to the file
  ])("serves the range %s", async (range, start, end) => {
    const r = await get(["a.pmtiles"], { range });
    expect(r.status).toBe(206);
    expect(r.headers.get("content-range")).toBe(`bytes ${start}-${end}/1000`);
    expect(r.headers.get("content-length")).toBe(String(end - start + 1));
    expect((await bytes(r)).equals(BYTES.subarray(start, end + 1))).toBe(true);
  });

  it.each(["bytes=5-2", "bytes=1000-", "bytes=-0", "bytes=0-1,5-6", "chars=0-1", "bytes=x-y"])(
    "refuses the range %s with 416",
    async (range) => {
      const r = await get(["a.pmtiles"], { range });
      expect(r.status).toBe(416);
      expect(r.headers.get("content-range")).toBe("bytes */1000");
    },
  );

  it("answers If-None-Match with 304", async () => {
    const etag = (await get(["a.pmtiles"])).headers.get("etag")!;
    const r = await get(["a.pmtiles"], { "if-none-match": etag });
    expect(r.status).toBe(304);
  });

  it("changes the ETag when the file changes", async () => {
    const before = (await get(["a.pmtiles"])).headers.get("etag");
    fs.writeFileSync(path.join(dir, "a.pmtiles"), Buffer.concat([BYTES, BYTES]));
    const after = (await get(["a.pmtiles"])).headers.get("etag");
    expect(after).not.toBe(before);
  });

  // OUT stands for the outside folder's name, ABS for its absolute path (made per test).
  it.each([
    [["..", "OUT", "secret.pmtiles"]],
    [["%2e%2e", "OUT", "secret.pmtiles"]],
    [["ABS"]],
    [["fonts", "..", "..", "OUT", "secret.pmtiles"]],
    [["a.pmtiles\u0000.png"]],
  ])("never leaves the folder: %j", async (parts) => {
    const real = parts.map((p) =>
      p === "OUT" ? path.basename(outside) : p === "ABS" ? path.join(outside, "secret.pmtiles") : p,
    );
    const r = await get(real);
    expect(r.status).toBe(404);
    expect(r.headers.get("content-type")).toBe("application/problem+json");
    expect((await r.json()).code).toBe("NOT_FOUND");
  });

  it("refuses a symlink pointing out", async () => {
    fs.symlinkSync(path.join(outside, "secret.pmtiles"), path.join(dir, "link.pmtiles"));
    expect((await get(["link.pmtiles"])).status).toBe(404);
  });

  it("refuses other extensions, folders and missing files with 404 problem+json", async () => {
    for (const parts of [["bad.txt"], ["fonts"], ["nope.pmtiles"], []]) {
      const r = await get(parts);
      expect(r.status).toBe(404);
      expect((await r.json()).code).toBe("NOT_FOUND");
    }
  });

  it("refuses everything when the folder doesn't exist", async () => {
    const r = await serveMapFile(path.join(dir, "missing"), ["a.pmtiles"], new Headers(), "/x");
    expect(r.status).toBe(404);
  });

  it("streams from disk instead of reading the file into memory", async () => {
    const read = vi.spyOn(fs.promises, "readFile");
    const stream = vi.spyOn(fs, "createReadStream");
    const r = await get(["a.pmtiles"], { range: "bytes=0-9" });
    expect(r.body).toBeInstanceOf(ReadableStream);
    await bytes(r);
    expect(stream).toHaveBeenCalledWith(expect.stringMatching(/a\.pmtiles$/), { start: 0, end: 9 });
    expect(read).not.toHaveBeenCalled();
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
