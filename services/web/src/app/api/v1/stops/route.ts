import { forward, pick } from "@/server/upstream";

export function GET(request: Request): Promise<Response> {
  const { pathname, searchParams } = new URL(request.url);
  const query = pick(searchParams, ["q", "bbox", "near", "limit"]);
  return forward("transit", `/v1/stops${query}`, { instance: pathname, signal: request.signal });
}
