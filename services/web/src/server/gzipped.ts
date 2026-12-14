import "server-only";

import { promisify } from "node:util";
import zlib from "node:zlib";

const gzip = promisify(zlib.gzip);

/** The same answer with its body gzipped. Every answer with a body under the paths that
 * next.config.ts marks `Content-Encoding: gzip` must go through here, errors too. */
export async function gzipped(response: Response): Promise<Response> {
  const body = new Uint8Array(await gzip(new Uint8Array(await response.arrayBuffer())));
  const headers = new Headers(response.headers);
  headers.set("content-encoding", "gzip");
  return new Response(body, { status: response.status, headers });
}
