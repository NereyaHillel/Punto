import { mapDir } from "@/server/map-files";
import { serveTile } from "@/server/map-tiles";

/** One square of Punto's own map (a gzipped vector tile), whole, so CloudFront and the phone keep it. */
export async function GET(
  request: Request,
  { params }: { params: Promise<{ z: string; x: string; y: string }> },
): Promise<Response> {
  const { z, x, y } = await params;
  return serveTile(mapDir(), [z, x, y], request.headers, new URL(request.url).pathname);
}
