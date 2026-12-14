// Punto's own map files (map-tiles design): the fonts, icons and right-to-left plugin that
// deploy/map-refresh.sh puts in MAP_DIR. Nothing outside MAP_DIR, and not the tile archive:
// map-tiles.ts serves its tiles one by one.
import "server-only";

import fs from "node:fs";
import path from "node:path";

import { gzipped } from "@/server/gzipped";
import { problem } from "@/server/upstream";

const TYPES: Record<string, string> = {
  ".pbf": "application/x-protobuf",
  ".json": "application/json",
  ".png": "image/png",
  ".js": "text/javascript",
};

/** For CloudFront and the phone: a week, then the old one while a new one is fetched. */
export const MAP_CACHE = "public, max-age=604800, stale-while-revalidate=2592000";

/** Whether the asker already has this version (a proxy may have made the tag weak). */
export const sameTag = (headers: Headers, etag: string) =>
  (headers.get("if-none-match") ?? "").split(",").some((t) => t.trim().replace(/^W\//, "") === etag);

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

export async function serveMapFile(
  dir: string,
  parts: string[],
  headers: Headers,
  instance: string,
): Promise<Response> {
  const response = await answer(dir, parts, headers, instance);
  // Fonts are the biggest files here, and nobody on the way would compress their type.
  return parts[0] === "fonts" && response.body ? gzipped(response) : response;
}

async function answer(dir: string, parts: string[], headers: Headers, instance: string): Promise<Response> {
  const file = await inside(dir, parts);
  if (!file) return problem(404, "NOT_FOUND", "no such map file", instance);
  const { size, mtimeMs } = await fs.promises.stat(file);
  const etag = `"${size}-${Math.trunc(mtimeMs)}"`;
  const common = { "content-type": TYPES[path.extname(file)], etag, "cache-control": MAP_CACHE };
  if (sameTag(headers, etag)) return new Response(null, { status: 304, headers: common });
  // Read whole: the largest is about 150 KB.
  return new Response(new Uint8Array(await fs.promises.readFile(file)), { headers: common });
}
