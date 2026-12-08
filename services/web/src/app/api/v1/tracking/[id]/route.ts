import { TRIP_ID } from "@/server/ids";
import { forward, pick, problem } from "@/server/upstream";

export async function GET(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await params;
  const { pathname, searchParams } = new URL(request.url);
  if (!TRIP_ID.test(id)) return problem(422, "VALIDATION", "not a trip id", pathname);
  const query = pick(searchParams, ["service_date"]);
  return forward("transit", `/v1/trips/${id}/tracking${query}`, {
    instance: pathname,
    signal: request.signal,
  });
}
