// Single map tiles out of the Israel archive that deploy/map-refresh.sh puts in MAP_DIR.
// Each tile is whole on its own, so caches may hold old and new ones side by side after a
// monthly refresh without breaking the map.
import "server-only";

import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import zlib from "node:zlib";

import { Compression, PMTiles, SharedPromiseCache, type Source } from "pmtiles";

import { gzipped } from "@/server/gzipped";
import { MAP_CACHE, sameTag } from "@/server/map-files";
import { problem } from "@/server/upstream";

const gunzip = promisify(zlib.gunzip);
const MAX_ZOOM = 22; // of any web map; the archive itself stops earlier
/** How long a replaced archive stays open, for the reads already on it. */
const CLOSE_AFTER_MS = 60_000;

const exactly = (b: Uint8Array) => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) as ArrayBuffer;

/** The archive's index is unpacked here; the tiles go out gzipped, as they are stored. */
async function unpackIndex(data: ArrayBuffer, compression: Compression): Promise<ArrayBuffer> {
  if (compression === Compression.None || compression === Compression.Unknown) return data;
  if (compression !== Compression.Gzip) throw new Error("the map's index isn't gzipped");
  return exactly(await gunzip(Buffer.from(data)));
}
const asStored = async (data: ArrayBuffer) => data;

type Archive = { file: string; version: string; handle: fs.promises.FileHandle; tiles: PMTiles };
let current: Promise<Archive> | null = null;

async function open(file: string): Promise<Archive> {
  const handle = await fs.promises.open(file, "r");
  const { ino, size, mtimeMs } = await handle.stat();
  const source: Source = {
    getKey: () => file,
    getBytes: async (offset, length) => {
      const { buffer, bytesRead } = await handle.read(Buffer.alloc(length), 0, length, offset);
      return { data: exactly(buffer.subarray(0, bytesRead)) };
    },
  };
  return {
    file,
    version: `${ino}-${size}-${mtimeMs}`,
    handle,
    tiles: new PMTiles(source, new SharedPromiseCache(200, undefined, unpackIndex), asStored),
  };
}

/** The archive as it is on disk now: opened once, and again after a refresh replaces it. */
async function archive(file: string): Promise<Archive> {
  const { ino, size, mtimeMs } = await fs.promises.stat(file);
  const before = current;
  const held = await before?.catch(() => null);
  if (held && held.file === file && held.version === `${ino}-${size}-${mtimeMs}`) return held;
  if (current === before) {
    current = open(file);
    if (held) setTimeout(() => void held.handle.close().catch(() => {}), CLOSE_AFTER_MS).unref();
  }
  return current!;
}

/** [z, x, y] when they name a square of the world, else null. */
function square(parts: [string, string, string]): [number, number, number] | null {
  if (!parts.every((p) => /^\d{1,7}$/.test(p))) return null;
  const [z, x, y] = parts.map(Number);
  return z <= MAX_ZOOM && x < 2 ** z && y < 2 ** z ? [z, x, y] : null;
}

export async function serveTile(
  dir: string,
  parts: [string, string, string],
  headers: Headers,
  instance: string,
): Promise<Response> {
  const at = square(parts);
  if (!at) return gzipped(problem(404, "NOT_FOUND", "no such map tile", instance));
  let data: ArrayBuffer | undefined;
  try {
    data = (await (await archive(path.join(dir, "israel.pmtiles"))).tiles.getZxy(...at))?.data;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") {
      return gzipped(problem(404, "NOT_FOUND", "the map isn't here yet", instance));
    }
    console.warn(`map tile ${at.join("/")}: ${(error as Error).message}`);
    return gzipped(problem(503, "UNAVAILABLE", "the map can't be read", instance));
  }
  if (!data) return new Response(null, { status: 204, headers: { "cache-control": MAP_CACHE } });
  const bytes = new Uint8Array(data);
  const etag = `"${createHash("sha1").update(bytes).digest("base64url")}"`;
  const common = { etag, "cache-control": MAP_CACHE };
  if (sameTag(headers, etag)) return new Response(null, { status: 304, headers: common });
  return new Response(bytes, {
    headers: {
      ...common,
      "content-type": "application/vnd.mapbox-vector-tile",
      "content-encoding": "gzip", // next.config.ts says it again: Next drops this one
    },
  });
}
