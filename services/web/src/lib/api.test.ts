import { afterEach, expect, it, vi } from "vitest";

import { getWalkPath } from "@/lib/api";
import { GET } from "@/app/api/v1/walk-paths/route";

afterEach(() => vi.unstubAllGlobals());

it("asks for a walk from a browser's long location in a form our server accepts", async () => {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => Response.json({ source: "route", distance_m: 215, points: [] }));
  vi.stubGlobal("fetch", fetch);
  await getWalkPath([32.069797123456789, 34.795507999999995], [32.1, 34.8]);
  const url = String(fetch.mock.calls[0][0]);
  expect(new URL(url, "http://web").searchParams.get("from")).toBe("32.069797,34.795508");
  expect(new URL(url, "http://web").searchParams.get("to")).toBe("32.1,34.8");
  expect((await GET(new Request(new URL(url, "http://web")))).status).toBe(200);
});
