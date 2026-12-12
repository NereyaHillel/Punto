// Punto's own map files (map-tiles design): the Israel tiles, fonts, icons and the
// right-to-left plugin that deploy/map-refresh.sh puts in MAP_DIR, served with byte
// ranges so MapLibre can read the tile archive piece by piece. Nothing outside MAP_DIR.
import "server-only";

import fs from "node:fs";
import path from "node:path";
import { Readable } from "node:stream";

import { problem } from "@/server/upstream";

const TYPES: Record<string, string> = {
  ".pmtiles": "application/octet-stream",
  ".pbf": "application/x-protobuf",
  ".json": "application/json",
  ".png": "image/png",
  ".js": "text/javascript",
};
const RANGE = /^bytes=(\d*)-(\d*)$/;

/** The map folder: MAP_DIR, read on every request (Playwright and the server set it). */
export function mapDir(): string {
  return process.env.MAP_DIR || path.join(process.cwd(), ".map");
}

/** The real path of a file inside `dir`, or null for anything else: a path that leaves
 * the folder (`..`, absolute, a symlink out), a folder, or a type we don't serve. */
async function inside(dir: string, parts: string[]): Promise<string | null> {
  let decoded: string[];
  try {
    decoded = parts.map((p) => decodeURIComponent(p));
  } catch {
    return null;
  }
  if (decoded.length === 0 || decoded.some((p) => p.includes("\0") || path.isAbsolute(p))) return null;
  if (!(path.extname(decoded[decoded.length - 1]) in TYPES)) return null;
  try {
    const root = await fs.promises.realpath(dir);
    const file = await fs.promises.realpath(path.resolve(root, ...decoded));
    if (!file.startsWith(root + path.sep)) return null;
    return (await fs.promises.stat(file)).isFile() ? file : null;
  } catch {
    return null; // missing
  }
}

/** [start, end] (inclusive) for one `bytes=` range of a file of `size` bytes; "bad" for a
 * range we can't satisfy (several ranges, past the end, empty, malformed). */
function range(header: string, size: number): [number, number] | "bad" {
  const m = RANGE.exec(header.trim());
  if (!m || (m[1] === "" && m[2] === "")) return "bad";
  if (m[1] === "") {
    const suffix = Number(m[2]);
    return suffix === 0 ? "bad" : [Math.max(0, size - suffix), size - 1];
  }
  const start = Number(m[1]);
  const end = m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
  return start >= size || end < start ? "bad" : [start, end];
}

export async function serveMapFile(
  dir: string,
  parts: string[],
  headers: Headers,
  instance: string,
): Promise<Response> {
  const file = await inside(dir, parts);
  if (!file) return problem(404, "NOT_FOUND", "no such map file", instance);
  const { size, mtimeMs } = await fs.promises.stat(file);
  const etag = `"${size}-${Math.trunc(mtimeMs)}"`;
  const common = {
    "content-type": TYPES[path.extname(file)],
    "accept-ranges": "bytes",
    etag,
    "cache-control": "public, max-age=86400",
  };
  if (headers.get("if-none-match") === etag) return new Response(null, { status: 304, headers: common });

  const asked = headers.get("range");
  let start = 0;
  let end = size - 1;
  let status = 200;
  const extra: Record<string, string> = {};
  if (asked !== null) {
    const r = range(asked, size);
    if (r === "bad") {
      return new Response(null, { status: 416, headers: { ...common, "content-range": `bytes */${size}` } });
    }
    [start, end] = r;
    status = 206;
    extra["content-range"] = `bytes ${start}-${end}/${size}`;
  }
  if (size === 0) return new Response(null, { status: 200, headers: { ...common, "content-length": "0" } });
  const stream = Readable.toWeb(fs.createReadStream(file, { start, end })) as ReadableStream<Uint8Array>;
  return new Response(stream, {
    status,
    headers: { ...common, ...extra, "content-length": String(end - start + 1) },
  });
}
