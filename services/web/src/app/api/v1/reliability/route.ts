import { forward, pick } from "@/server/upstream";

export function GET(request: Request): Promise<Response> {
  const { pathname, searchParams } = new URL(request.url);
  const query = pick(searchParams, ["line", "stop", "at"]);
  return forward("transit", `/v1/reliability${query}`, {
    instance: pathname,
    signal: request.signal,
  });
}
