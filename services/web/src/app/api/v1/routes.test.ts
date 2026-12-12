import { describe, expect, it, vi } from "vitest";

import { GET as arrivals } from "@/app/api/v1/arrivals/route";
import { POST as journeyChecks } from "@/app/api/v1/journey-checks/route";
import { POST as journeyTrackings } from "@/app/api/v1/journey-trackings/route";
import { GET as reliability } from "@/app/api/v1/reliability/route";
import { GET as shapes } from "@/app/api/v1/shapes/[id]/route";
import { GET as stops } from "@/app/api/v1/stops/route";
import { GET as tracking } from "@/app/api/v1/tracking/[id]/route";
import { GET as walkPaths } from "@/app/api/v1/walk-paths/route";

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
    [
      "a shape cut to the rider's part",
      () => shapes(request("/api/v1/shapes/L6a?from=2&to=14&debug=1"), withId("L6a")),
      "/v1/trips/L6a/shape?from=2&to=14",
    ],
    [
      "a shape with a half or odd cut is whole",
      () => shapes(request("/api/v1/shapes/L6a?from=2&to=x"), withId("L6a")),
      "/v1/trips/L6a/shape",
    ],
    [
      "a walk's path",
      () => walkPaths(request("/api/v1/walk-paths?from=32.1,34.8&to=32.2,34.9&debug=1")),
      "/v1/walk-paths?from=32.1%2C34.8&to=32.2%2C34.9",
    ],
    [
      "a shape with only one end is whole",
      () => shapes(request("/api/v1/shapes/L6a?from=2"), withId("L6a")),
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

  it.each(["", "from=32.1,34.8", "from=32.1&to=32.2,34.9", "from=a,b&to=32.2,34.9", "from=32.1,34.8,1&to=32.2,34.9", "from=../x&to=32.2,34.9"])(
    "walk-paths %j",
    async (query) => {
      const fetch = transit();
      const response = await walkPaths(request(`/api/v1/walk-paths?${query}`));
      expect(response.status).toBe(422);
      expect(await response.json()).toMatchObject({ code: "VALIDATION" });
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

describe("POST /api/v1/journey-checks forwards to transit", () => {
  const post = (body: string, type = "application/json") =>
    journeyChecks(
      new Request("http://web/api/v1/journey-checks", {
        method: "POST",
        headers: { "content-type": type },
        body,
      }),
    );

  it("sends the body on, as a POST", async () => {
    const fetch = transit();
    const body = JSON.stringify({ legs: [{ trip_id: "T1" }], open: true });
    const response = await post(body);
    expect(response.status).toBe(200);
    expect(fetch.mock.calls[0][0]).toBe(`${TRANSIT}/v1/journey-checks`);
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: "POST", body });
  });

  it("refuses a body that isn't JSON, or is too large", async () => {
    const fetch = transit();
    expect((await post("legs", "text/plain")).status).toBe(422);
    expect((await post(JSON.stringify({ legs: "x".repeat(5000) }))).status).toBe(422);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("passes transit's problem on", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          { type: "about:blank", title: "Not Found", status: 404, code: "NOT_FOUND" },
          { status: 404, headers: { "content-type": "application/problem+json" } },
        ),
      ),
    );
    const response = await post(JSON.stringify({ legs: [] }));
    expect(response.status).toBe(404);
    expect(await response.json()).toMatchObject({ code: "NOT_FOUND" });
  });
});

describe("POST /api/v1/journey-trackings forwards to transit", () => {
  const post = (body: string, type = "application/json") =>
    journeyTrackings(
      new Request("http://web/api/v1/journey-trackings", {
        method: "POST",
        headers: { "content-type": type },
        body,
      }),
    );

  it("sends the body on, as a POST", async () => {
    const fetch = transit();
    const body = JSON.stringify({ legs: [{ trip_id: "T1" }], egress_walk_min: 3 });
    const response = await post(body);
    expect(response.status).toBe(200);
    expect(fetch.mock.calls[0][0]).toBe(`${TRANSIT}/v1/journey-trackings`);
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: "POST", body });
  });

  it("refuses a body that isn't JSON, or is too large", async () => {
    const fetch = transit();
    expect((await post("legs", "text/plain")).status).toBe(422);
    expect((await post(JSON.stringify({ legs: "x".repeat(5000) }))).status).toBe(422);
    expect(fetch).not.toHaveBeenCalled();
  });
});
