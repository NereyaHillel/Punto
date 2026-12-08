import { TRIP_ID } from "@/server/ids";
import { forward, problem } from "@/server/upstream";

export async function GET(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await params;
  const { pathname } = new URL(request.url);
  if (!TRIP_ID.test(id)) return problem(422, "VALIDATION", "not a trip id", pathname);
  return forward("transit", `/v1/trips/${id}/shape`, {
    instance: pathname,
    signal: request.signal,
  });
}
