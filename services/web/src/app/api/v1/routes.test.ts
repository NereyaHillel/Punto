import { describe, expect, it, vi } from "vitest";

import { GET as arrivals } from "@/app/api/v1/arrivals/route";
import { GET as reliability } from "@/app/api/v1/reliability/route";
import { GET as shapes } from "@/app/api/v1/shapes/[id]/route";
import { GET as stops } from "@/app/api/v1/stops/route";
import { GET as tracking } from "@/app/api/v1/tracking/[id]/route";

const request = (path: string) => new Request(`http://web${path}`);
const withId = (id: string) => ({ params: Promise.resolve({ id }) });

function transit() {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => Response.json({ ok: true }));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const TRANSIT = "http://127.0.0.1:8001";

describe("GET handlers forward to transit", () => {
  it.each([
    [
      "stops",
      () => stops(request("/api/v1/stops?q=abc&near=32,34&limit=3&debug=1")),
      "/v1/stops?q=abc&near=32%2C34&limit=3",
    ],
    [
      "stops in a map view",
      () => stops(request("/api/v1/stops?bbox=1,2,3,4")),
      "/v1/stops?bbox=1%2C2%2C3%2C4",
    ],
    [
      "reliability",
      () => reliability(request("/api/v1/reliability?line=2444&stop=21426&at=now&debug=1")),
      "/v1/reliability?line=2444&stop=21426&at=now",
    ],
    [
      "arrivals",
      () => arrivals(request("/api/v1/arrivals?stop=21426&line=2444&debug=1")),
      "/v1/stops/21426/arrivals?line=2444",
    ],
    [
      "tracking",
      () =>
        tracking(
          request("/api/v1/tracking/10696801_121226?service_date=2026-12-08&debug=1"),
          withId("10696801_121226"),
        ),
      "/v1/trips/10696801_121226/tracking?service_date=2026-12-08",
    ],
    [
      "shapes",
      () => shapes(request("/api/v1/shapes/L6a?debug=1"), withId("L6a")),
      "/v1/trips/L6a/shape",
    ],
  ])("%s", async (_name, call, path) => {
    const fetch = transit();
    const response = await call();
    expect(response.status).toBe(200);
    expect(fetch).toHaveBeenCalledOnce();
    expect(fetch.mock.calls[0][0]).toBe(TRANSIT + path);
  });
});

describe("path values that could reach elsewhere are refused", () => {
  it.each(["..", "../health", "a/b", "a%2Fb", "a?b", "", "x".repeat(65)])(
    "trip id %j",
    async (id) => {
      const fetch = transit();
      for (const handler of [tracking, shapes]) {
        const response = await handler(request("/api/v1/x"), withId(id));
        expect(response.status).toBe(422);
        expect(await response.json()).toMatchObject({ code: "VALIDATION" });
      }
      expect(fetch).not.toHaveBeenCalled();
    },
  );

  it.each(["", "stop=abc", "stop=1/2", "stop=..", "stop=12345678901"])(
    "arrivals %j",
    async (query) => {
      const fetch = transit();
      const response = await arrivals(request(`/api/v1/arrivals?${query}&line=1`));
      expect(response.status).toBe(422);
      expect(fetch).not.toHaveBeenCalled();
    },
  );
});
