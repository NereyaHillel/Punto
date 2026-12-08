import { STOP_CODE } from "@/server/ids";
import { forward, pick, problem } from "@/server/upstream";

export async function GET(request: Request): Promise<Response> {
  const { pathname, searchParams } = new URL(request.url);
  const stop = searchParams.get("stop") ?? "";
  if (!STOP_CODE.test(stop)) {
    return problem(422, "VALIDATION", "stop must be a stop code", pathname);
  }
  const query = pick(searchParams, ["line"]);
  return forward("transit", `/v1/stops/${stop}/arrivals${query}`, {
    instance: pathname,
    signal: request.signal,
  });
}
