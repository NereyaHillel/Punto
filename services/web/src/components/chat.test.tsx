// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Chat } from "@/components/chat";
import { useChat } from "@/lib/use-chat";

const EXAMPLE = "מדיזנגוף סנטר, עכשיו";

function frames(...events: [string, object][]): string {
  return events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join("");
}

const reply = (text: string, conversation = "c1") =>
  frames(
    ["conversation", { conversation_id: conversation }],
    ["text", { text }],
    ["done", {}],
  );

const sse = (body: string | ReadableStream<Uint8Array>) =>
  new Response(body, { headers: { "content-type": "text/event-stream" } });

type Sent = { conversation_id: string | null; message?: string; location?: unknown };

function stubFetch(...responses: (Response | Error)[]) {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => {
    const next = responses.shift();
    if (next instanceof Error) throw next;
    return next ?? sse(reply("…"));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const body = (fetch: ReturnType<typeof stubFetch>, call: number): Sent =>
  JSON.parse(fetch.mock.calls[call][1]!.body as string);

function position(result: "granted" | "denied" | "absent") {
  Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
  Object.defineProperty(navigator, "geolocation", {
    configurable: true,
    value:
      result === "absent"
        ? undefined
        : {
            getCurrentPosition: (ok: PositionCallback, fail: PositionErrorCallback) =>
              result === "granted"
                ? ok({ coords: { latitude: 32.07, longitude: 34.79 } } as GeolocationPosition)
                : fail({ code: 1 } as GeolocationPositionError),
          },
  });
}

beforeEach(() => position("granted"));
afterEach(cleanup);

const input = () => screen.getByRole("textbox", { name: "הודעה" }) as HTMLInputElement;
const sendButton = () => screen.getByRole("button", { name: "שליחה" }) as HTMLButtonElement;
const type = (text: string) => fireEvent.change(input(), { target: { value: text } });

describe("sending", () => {
  it("an example is sent as the rider's message and the reply shown", async () => {
    const fetch = stubFetch(sse(reply("אלו המקומות? אשרו על המפה.")));
    render(<Chat />);
    fireEvent.click(screen.getByRole("button", { name: EXAMPLE }));
    await screen.findByText("אלו המקומות? אשרו על המפה.");
    expect(fetch.mock.calls[0][0]).toBe("/api/v1/chat");
    expect(body(fetch, 0)).toMatchObject({ conversation_id: null, message: EXAMPLE });
    expect(screen.getByText(EXAMPLE, { selector: "[data-kind=me]" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "לאן נוסעים?" })).toBeNull();
  });

  it("typing and pressing send works, and the next request continues the conversation", async () => {
    const fetch = stubFetch(sse(reply("שלום")), sse(reply("שוב", "c1")));
    render(<Chat />);
    type("לעזריאלי");
    fireEvent.click(sendButton());
    await screen.findByText("שלום");
    expect(input().value).toBe("");
    await waitFor(() => expect(input().disabled).toBe(false));
    type("עכשיו");
    fireEvent.submit(input().closest("form")!);
    await screen.findByText("שוב");
    expect(body(fetch, 1)).toMatchObject({ conversation_id: "c1", message: "עכשיו" });
  });

  it("sends the position when it is given", async () => {
    const fetch = stubFetch(sse(reply("x")));
    render(<Chat />);
    fireEvent.click(screen.getByRole("button", { name: EXAMPLE }));
    await screen.findByText("x");
    expect(body(fetch, 0).location).toEqual({ lat: 32.07, lon: 34.79 });
  });

  it.each(["denied", "absent"] as const)("works with the position %s", async (result) => {
    position(result);
    const fetch = stubFetch(sse(reply("x")));
    render(<Chat />);
    fireEvent.click(screen.getByRole("button", { name: EXAMPLE }));
    await screen.findByText("x");
    expect(body(fetch, 0)).not.toHaveProperty("location");
  });

  it("does not ask for the position on a page that isn't secure", async () => {
    Object.defineProperty(window, "isSecureContext", { value: false, configurable: true });
    const getCurrentPosition = vi.fn();
    Object.defineProperty(navigator, "geolocation", { configurable: true, value: { getCurrentPosition } });
    const fetch = stubFetch(sse(reply("x")));
    render(<Chat />);
    fireEvent.click(screen.getByRole("button", { name: EXAMPLE }));
    await screen.findByText("x");
    expect(getCurrentPosition).not.toHaveBeenCalled();
    expect(body(fetch, 0)).not.toHaveProperty("location");
  });

  it("waits while a request is out", async () => {
    stubFetch(sse(new ReadableStream({ start: () => {} })));
    render(<Chat />);
    fireEvent.click(screen.getByRole("button", { name: EXAMPLE }));
    await waitFor(() => expect(input().disabled).toBe(true));
    expect(sendButton().disabled).toBe(true);
  });

  it.each([
    ["the request fails", () => new Error("offline")],
    ["a service is down", () => new Response('{"code":"UNAVAILABLE"}', { status: 503 })],
    ["the stream stops before the end", () => sse(frames(["text", { text: "חצי" }]))],
  ])("says so when %s, and lets the rider try again", async (_name, make) => {
    stubFetch(make());
    render(<Chat />);
    fireEvent.click(screen.getByRole("button", { name: EXAMPLE }));
    await screen.findByText("אין חיבור כרגע. נסו שוב.");
    await waitFor(() => expect(input().disabled).toBe(false));
  });

  it("sends nothing for a blank message", () => {
    const fetch = stubFetch();
    render(<Chat />);
    type("   ");
    fireEvent.submit(input().closest("form")!);
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("useChat", () => {
  it("two quick taps make one request", async () => {
    const fetch = stubFetch(sse(reply("x")));
    const { result } = renderHook(() => useChat());
    act(() => {
      result.current.send({ message: "a" });
      result.current.send({ message: "b" });
    });
    await waitFor(() => expect(result.current.state.busy).toBe(false));
    expect(fetch).toHaveBeenCalledOnce();
    expect(body(fetch, 0).message).toBe("a");
  });

  it("carries the open card with a question", async () => {
    const fetch = stubFetch(sse(reply("x")));
    const { result } = renderHook(() => useChat());
    act(() => result.current.send({ message: "למה כתום?" }, "T1@2026-12-09+T2@2026-12-09"));
    await waitFor(() => expect(result.current.state.busy).toBe(false));
    expect(body(fetch, 0)).toMatchObject({ selected: { option_id: "T1@2026-12-09+T2@2026-12-09" } });
  });

  it("stops the request when the page goes away", async () => {
    const fetch = stubFetch(sse(new ReadableStream({ start: () => {} })));
    const { result, unmount } = renderHook(() => useChat());
    act(() => result.current.send({ message: "a" }));
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    unmount();
    expect(fetch.mock.calls[0][1]!.signal!.aborted).toBe(true);
  });
});

describe("the walk suggestion", () => {
  it("the button sends by_bus once and is disabled while busy and after", async () => {
    const suggestion = frames(
      ["conversation", { conversation_id: "c1" }],
      ["text", { text: "הכי מהיר ללכת: בערך 8 דקות." }],
      ["walk_suggestion", { walk_min: 8 }],
      ["done", {}],
    );
    const fetch = stubFetch(sse(suggestion), sse(reply("בסדר, באוטובוס.")));
    render(<Chat />);
    type("לשרונה");
    fireEvent.submit(input().closest("form")!);
    const button = await screen.findByRole("button", { name: "באוטובוס בכל זאת" });
    fireEvent.click(button);
    fireEvent.click(button);
    await screen.findByText("בסדר, באוטובוס.");
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(body(fetch, 1)).toMatchObject({ conversation_id: "c1", action: { type: "by_bus" } });
    expect((screen.getByRole("button", { name: "באוטובוס בכל זאת" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
