import { readLimited } from "@/server/body";
import { forward, problem } from "@/server/upstream";

// Up to 3 legs of ids and stop codes: transit checks the rest.
const MAX_BYTES = 4096;

/** A shown route, followed now (the trip screen): forwarded to transit as is. */
export async function POST(request: Request): Promise<Response> {
  const { pathname } = new URL(request.url);
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return problem(422, "VALIDATION", "the body must be JSON", pathname);
  }
  const body = await readLimited(request, MAX_BYTES);
  if (body === null) return problem(422, "VALIDATION", "the body is too large", pathname);
  return forward("transit", "/v1/journey-trackings", {
    instance: pathname,
    method: "POST",
    body,
    signal: request.signal,
  });
}
