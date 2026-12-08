import { describe, expect, it, vi } from "vitest";

import { GET as health } from "@/app/health/route";
import { forward, pick, problem } from "@/server/upstream";

const at = { instance: "/api/v1/stops" };

function answers(response: Response | Promise<Response>) {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => response);
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

/** A fetch that never answers; it rejects when its signal aborts, as fetch does. */
function hangs() {
  const fetch = vi.fn<typeof globalThis.fetch>(
    (_url, init) =>
      new Promise((_resolve, reject) => {
        init!.signal!.addEventListener("abort", () => reject(init!.signal!.reason));
      }),
  );
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

async function expectUnavailable(response: Response) {
  expect(response.status).toBe(503);
  expect(response.headers.get("content-type")).toBe("application/problem+json");
  const text = await response.text();
  expect(JSON.parse(text)).toMatchObject({ code: "UNAVAILABLE", instance: at.instance });
  return text;
}

describe("forward", () => {
  it("passes a good answer through", async () => {
    const fetch = answers(Response.json({ items: [] }));
    const response = await forward("transit", "/v1/stops?q=x", at);
    expect(fetch.mock.calls[0][0]).toBe("http://127.0.0.1:8001/v1/stops?q=x");
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: "GET", cache: "no-store" });
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toContain("application/json");
    expect(await response.json()).toEqual({ items: [] });
  });

  it("uses the addresses from the environment", async () => {
    vi.stubEnv("TRANSIT_URL", "http://transit.internal:9000");
    vi.stubEnv("ASSISTANT_URL", "http://assistant.internal:9001");
    const fetch = answers(Response.json({}));
    await forward("transit", "/v1/stops", at);
    answers(Response.json({}));
    const post = { ...at, method: "POST" as const, body: "{}" };
    await forward("assistant", "/v1/chat", post);
    expect(fetch.mock.calls[0][0]).toBe("http://transit.internal:9000/v1/stops");
    expect(vi.mocked(globalThis.fetch).mock.calls[0][0]).toBe(
      "http://assistant.internal:9001/v1/chat",
    );
  });

  it("passes the service's own problem through", async () => {
    answers(
      new Response('{"code":"NOT_FOUND","detail":"no such stop"}', {
        status: 404,
        headers: { "content-type": "application/problem+json" },
      }),
    );
    const response = await forward("transit", "/v1/stops", at);
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ code: "NOT_FOUND", detail: "no such stop" });
  });

  it("hides an error page that is not a problem", async () => {
    answers(
      new Response("<html>nginx 502</html>", {
        status: 502,
        headers: { "content-type": "text/html" },
      }),
    );
    const text = await expectUnavailable(await forward("transit", "/v1/stops", at));
    expect(text).not.toContain("nginx");
  });

  it("answers UNAVAILABLE without internals when the service is down", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("ECONNREFUSED 127.0.0.1:8001")));
    const text = await expectUnavailable(await forward("transit", "/v1/stops", at));
    expect(text).not.toContain("127.0.0.1");
  });

  it("gives up when the service does not answer in time", async () => {
    vi.stubEnv("UPSTREAM_TIMEOUT_MS", "50");
    hangs();
    await expectUnavailable(await forward("transit", "/v1/stops", at));
  });

  it("does not cut off a stream that started in time", async () => {
    vi.stubEnv("UPSTREAM_TIMEOUT_MS", "30");
    const fetch = answers(new Response("ok", { headers: { "content-type": "text/event-stream" } }));
    await forward("assistant", "/v1/chat", { ...at, expects: "text/event-stream" });
    await new Promise((resolve) => setTimeout(resolve, 80));
    expect(fetch.mock.calls[0][1]!.signal!.aborted).toBe(false);
  });

  it("cancels the request when the caller goes away", async () => {
    const fetch = hangs();
    const caller = new AbortController();
    const pending = forward("transit", "/v1/stops", { ...at, signal: caller.signal });
    caller.abort();
    await pending;
    expect(fetch.mock.calls[0][1]!.signal!.aborted).toBe(true);
  });
});

describe("pick", () => {
  it("keeps only the named parameters that have a value, encoded", () => {
    const from = new URLSearchParams("q=אלנבי&near=&debug=1&limit=5");
    expect(pick(from, ["q", "near", "limit"])).toBe(
      "?q=%D7%90%D7%9C%D7%A0%D7%91%D7%99&limit=5",
    );
    expect(pick(new URLSearchParams("debug=1"), ["q"])).toBe("");
  });
});

describe("problem and health", () => {
  it("builds problem+json", async () => {
    const response = problem(422, "VALIDATION", "bad id", "/api/v1/shapes/x");
    expect(response.status).toBe(422);
    expect(await response.json()).toEqual({
      type: "about:blank",
      title: "Unprocessable Content",
      status: 422,
      detail: "bad id",
      instance: "/api/v1/shapes/x",
      code: "VALIDATION",
    });
  });

  it("answers the deploy check", async () => {
    const response = health();
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ status: "ok" });
  });
});

/** An answer whose body sends `first` and then nothing, failing if the request is
 * aborted, as a real fetch body does. */
function stalls(first: string, type: string) {
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof globalThis.fetch>(async (_url, init) => {
      const body = new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode(first));
          init!.signal!.addEventListener("abort", () => controller.error(init!.signal!.reason));
        },
      });
      return new Response(body, { headers: { "content-type": type } });
    }),
  );
}

describe("what a service may answer", () => {
  it.each([
    ["a 200 web page", new Response("<h1>login</h1>", { headers: { "content-type": "text/html" } })],
    ["an empty 200", new Response(null, { status: 200 })],
    ["a stream where data was expected", new Response("x", { headers: { "content-type": "text/event-stream" } })],
  ])("is not passed on: %s", async (_name, upstream) => {
    answers(upstream);
    const text = await expectUnavailable(await forward("transit", "/v1/stops", at));
    expect(text).not.toContain("login");
  });

  it("is never followed elsewhere or cached", async () => {
    const fetch = answers(Response.json({}, { headers: { "cache-control": "max-age=600" } }));
    const response = await forward("transit", "/v1/stops", at);
    expect(fetch.mock.calls[0][1]).toMatchObject({ redirect: "error" });
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(problem(503, "UNAVAILABLE", "x", "/y").headers.get("cache-control")).toBe("no-store");
  });

  it("cannot stall half way through data", async () => {
    vi.stubEnv("UPSTREAM_TIMEOUT_MS", "50");
    stalls("[1,", "application/json");
    await expectUnavailable(await forward("transit", "/v1/stops", at));
  });

  it("cannot leave a stream silent for ever", async () => {
    vi.stubEnv("CHAT_IDLE_TIMEOUT_MS", "50");
    stalls("event: text\n\n", "text/event-stream");
    const response = await forward("assistant", "/v1/chat", { ...at, expects: "text/event-stream" });
    const reader = response.body!.getReader();
    expect((await reader.read()).done).toBe(false);
    await expect(reader.read()).rejects.toThrow();
  });
});
