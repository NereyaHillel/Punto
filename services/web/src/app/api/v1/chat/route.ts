import { forward, problem } from "@/server/upstream";

// A turn is a short sentence or a button; transit and assistant check the rest.
const MAX_BYTES = 16_384;

/** The body, or null as soon as it is known to be too large: it is never read whole
 * into memory first. */
async function readLimited(request: Request): Promise<string | null> {
  if (Number(request.headers.get("content-length")) > MAX_BYTES) return null;
  const reader = request.body?.getReader();
  const decoder = new TextDecoder();
  let text = "";
  let size = 0;
  while (reader) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.length;
    if (size > MAX_BYTES) {
      await reader.cancel();
      return null;
    }
    text += decoder.decode(value, { stream: true });
  }
  return text + decoder.decode();
}

export async function POST(request: Request): Promise<Response> {
  const { pathname } = new URL(request.url);
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return problem(422, "VALIDATION", "the body must be JSON", pathname);
  }
  const body = await readLimited(request);
  if (body === null) {
    return problem(422, "VALIDATION", "the body is too large", pathname);
  }
  const response = await forward("assistant", "/v1/chat", {
    instance: pathname,
    method: "POST",
    body,
    expects: "text/event-stream",
    signal: request.signal, // the rider closing the page ends the assistant's work
  });
  if (!response.ok) return response;
  // `no-transform` stops compression, which would hold events back until the end.
  response.headers.set("cache-control", "no-cache, no-transform");
  response.headers.set("x-accel-buffering", "no");
  return response;
}
