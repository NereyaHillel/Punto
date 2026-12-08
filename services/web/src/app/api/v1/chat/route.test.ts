import { describe, expect, it, vi } from "vitest";

import { POST } from "@/app/api/v1/chat/route";

const BODY = JSON.stringify({ message: "לעזריאלי עכשיו", conversation_id: null });

function request(body: string = BODY, type = "application/json", signal?: AbortSignal) {
  return new Request("http://web/api/v1/chat", {
    method: "POST",
    headers: { "content-type": type },
    body,
    signal,
  });
}

function answers(response: Response) {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => response);
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const stream = (body: BodyInit) =>
  new Response(body, { headers: { "content-type": "text/event-stream; charset=utf-8" } });

describe("POST /api/v1/chat", () => {
  it("forwards the body to the assistant", async () => {
    const fetch = answers(stream("event: done\ndata: {}\n\n"));
    await POST(request());
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("http://127.0.0.1:8002/v1/chat");
    expect(init).toMatchObject({ method: "POST", body: BODY });
    expect(new Headers(init!.headers).get("content-type")).toBe("application/json");
  });

  it("passes each event on as it arrives", async () => {
    const encoder = new TextEncoder();
    let upstream!: ReadableStreamDefaultController<Uint8Array>;
    answers(
      stream(
        new ReadableStream({
          start(controller) {
            upstream = controller;
            controller.enqueue(encoder.encode("event: text\n\n"));
          },
        }),
      ),
    );
    const response = await POST(request());
    const reader = response.body!.getReader();
    const first = await reader.read(); // before the second event exists
    expect(new TextDecoder().decode(first.value)).toBe("event: text\n\n");
    upstream.enqueue(encoder.encode("event: done\n\n"));
    upstream.close();
    expect(new TextDecoder().decode((await reader.read()).value)).toBe("event: done\n\n");
    expect((await reader.read()).done).toBe(true);
  });

  it("keeps the stream from being compressed or buffered", async () => {
    answers(stream("x"));
    const response = await POST(request());
    expect(response.headers.get("content-type")).toContain("text/event-stream");
    expect(response.headers.get("cache-control")).toBe("no-cache, no-transform");
    expect(response.headers.get("x-accel-buffering")).toBe("no");
  });

  it("cancels the assistant request when the rider leaves", async () => {
    const fetch = answers(stream("x"));
    const rider = new AbortController();
    await POST(request(BODY, "application/json", rider.signal));
    rider.abort();
    expect(fetch.mock.calls[0][1]!.signal!.aborted).toBe(true);
  });

  it.each([
    ["a body that is too large", request(JSON.stringify({ message: "א".repeat(9000) }))],
    ["a body that is not JSON", request("hi", "text/plain")],
  ])("refuses %s", async (_name, bad) => {
    const fetch = answers(stream("x"));
    const response = await POST(bad);
    expect(response.status).toBe(422);
    expect(await response.json()).toMatchObject({ code: "VALIDATION" });
    expect(fetch).not.toHaveBeenCalled();
  });

  it("answers UNAVAILABLE when the assistant is down", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("refused")));
    const response = await POST(request());
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ code: "UNAVAILABLE" });
  });

  it("passes the assistant's own refusal through", async () => {
    answers(
      new Response('{"code":"NOT_FOUND"}', {
        status: 404,
        headers: { "content-type": "application/problem+json" },
      }),
    );
    const response = await POST(request());
    expect(response.status).toBe(404);
    expect(response.headers.get("content-type")).toBe("application/problem+json");
  });
});

describe("POST /v1/chat size limit", () => {
  function endless(headers: Record<string, string> = {}) {
    const seen = { pulls: 0, cancelled: false };
    const body = new ReadableStream({
      pull(controller) {
        seen.pulls += 1;
        controller.enqueue(new Uint8Array(4096).fill(97));
      },
      cancel() {
        seen.cancelled = true;
      },
    });
    const request = new Request("http://web/api/v1/chat", {
      method: "POST",
      headers: { "content-type": "application/json", ...headers },
      body,
      duplex: "half",
    } as RequestInit);
    return { request, seen };
  }

  it("stops reading as soon as the body is too large", async () => {
    const fetch = answers(stream("x"));
    const { request, seen } = endless();
    expect((await POST(request)).status).toBe(422);
    expect(seen.cancelled).toBe(true);
    expect(seen.pulls).toBeLessThan(10);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("refuses a declared large body without reading it", async () => {
    answers(stream("x"));
    const { request, seen } = endless({ "content-length": "300000000" });
    expect((await POST(request)).status).toBe(422);
    expect(seen.pulls).toBeLessThan(2);
  });
});
