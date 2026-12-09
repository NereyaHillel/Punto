import { readLimited } from "@/server/body";
import { forward, problem } from "@/server/upstream";

// A turn is a short sentence or a button; transit and assistant check the rest.
const MAX_BYTES = 16_384;

export async function POST(request: Request): Promise<Response> {
  const { pathname } = new URL(request.url);
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return problem(422, "VALIDATION", "the body must be JSON", pathname);
  }
  const body = await readLimited(request, MAX_BYTES);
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
