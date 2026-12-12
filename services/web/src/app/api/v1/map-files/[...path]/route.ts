import { mapDir, serveMapFile } from "@/server/map-files";

/** Punto's own map files (tiles, fonts, icons, the RTL plugin), with byte ranges. */
export async function GET(
  request: Request,
  { params }: { params: Promise<{ path: string[] }> },
): Promise<Response> {
  const { path } = await params;
  return serveMapFile(mapDir(), path, request.headers, new URL(request.url).pathname);
}
