import { forward, pick, problem } from "@/server/upstream";

/** "lat,lon": digits only, so nothing else reaches transit. */
const POINT = /^-?\d{1,3}(\.\d{1,9})?,-?\d{1,3}(\.\d{1,9})?$/;

export function GET(request: Request): Promise<Response> {
  const { pathname, searchParams } = new URL(request.url);
  const from = searchParams.get("from") ?? "";
  const to = searchParams.get("to") ?? "";
  if (!POINT.test(from) || !POINT.test(to)) {
    return Promise.resolve(problem(422, "VALIDATION", "from and to must be lat,lon", pathname));
  }
  return forward("transit", `/v1/walk-paths${pick(searchParams, ["from", "to"])}`, {
    instance: pathname,
    signal: request.signal,
  });
}
