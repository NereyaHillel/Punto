import { TRIP_ID } from "@/server/ids";
import { forward, problem } from "@/server/upstream";

const INDEX = /^\d{1,4}$/;

export async function GET(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await params;
  const { pathname, searchParams } = new URL(request.url);
  if (!TRIP_ID.test(id)) return problem(422, "VALIDATION", "not a trip id", pathname);
  // Cut to the rider's stops only when both ends are given as stop positions.
  const from = searchParams.get("from") ?? "";
  const to = searchParams.get("to") ?? "";
  const cut = INDEX.test(from) && INDEX.test(to) ? `?from=${from}&to=${to}` : "";
  return forward("transit", `/v1/trips/${id}/shape${cut}`, {
    instance: pathname,
    signal: request.signal,
  });
}
