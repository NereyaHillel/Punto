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

describe("the trip screen from the chat", () => {
  const journeyOption = {
    id: "T85@2026-12-09",
    legs: [{
      line: { short_name: "85", line_ref: 85, agency_id: 3, headsign: "" },
      trip: { id: "T85", service_date: "2026-12-09" },
      board: { code: 1, name_he: "ברקת", name_en: null, lat: 32, lon: 34.9, time: "2026-12-09T12:40:00+02:00", scheduled_time: "2026-12-09T12:40:00+02:00", stop_index: 0 },
      alight: { code: 2, name_he: "שוהם מרכז", name_en: null, lat: 32.01, lon: 34.95, time: "2026-12-09T13:05:00+02:00", scheduled_time: "2026-12-09T13:05:00+02:00", stop_index: 5 },
      delay_min: null, gps_age_min: null, source: "timetable",
    }],
    connections: [], access_walk: { walk_m: 100, walk_min: 2 }, egress_walk: { walk_m: 100, walk_min: 2 },
    leave_at: "2026-12-09T12:38:00+02:00", arrive_at: "2026-12-09T13:07:00+02:00", total_min: 29, walk_m: 200,
    buses: 1, slower_than_walking: false, trust: "green", trust_reason: null,
  };
  const options = frames(
    ["conversation", { conversation_id: "c1" }],
    ["options", { options: [journeyOption], walk_direct: { walk_m: 2600, walk_min: 32 }, walk_suggested: false,
      walk_line: 32, empty_reason: null, next_departure: null, sort: "fastest", time: null, time_type: "depart_at" }],
    ["text", { text: "מצאתי אפשרות אחת" }],
    ["done", {}],
  );

  const tracking = {
    current_leg: 0,
    legs: [{
      line: journeyOption.legs[0].line, trip: journeyOption.legs[0].trip, state: "waiting",
      stops: [
        { code: 1, name_he: "ברקת", name_en: null, lat: 32, lon: 34.9, scheduled_at: "2026-12-09T12:40:00+02:00", expected_at: "2026-12-09T12:40:00+02:00", passed: false, role: "board" },
        { code: 2, name_he: "שוהם מרכז", name_en: null, lat: 32.01, lon: 34.95, scheduled_at: "2026-12-09T13:05:00+02:00", expected_at: "2026-12-09T13:05:00+02:00", passed: false, role: "alight" },
      ],
      bus: { source: "estimated", state: "not_started", lat: 32, lon: 34.9, delay_min: null, gps_age_min: null, last_seen: null },
      bus_after: -1, stops_to_go: 1,
    }],
    check: { legs: [], connections: [], trust: "green", trust_reason: null, catchable: true },
    missed: null, arrive_at: "2026-12-09T13:07:00+02:00", as_of: "2026-12-09T12:35:00+02:00",
  };

  async function shown(...more: Response[]) {
    const fetch = vi.fn<typeof globalThis.fetch>(async (input) => {
      const url = String(input);
      if (url === "/api/v1/chat") return chats.shift() ?? sse(reply("…"));
      if (url.includes("/shapes/")) return Response.json({ points: [] });
      if (url === "/api/v1/journey-trackings") return Response.json(tracking);
      return new Response("down", { status: 503 }); // the card's live check: not needed here
    });
    const chats = [sse(options), ...more];
    vi.stubGlobal("fetch", fetch);
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }));
    render(<Chat />);
    type("לשוהם");
    fireEvent.submit(input().closest("form")!);
    await screen.findByText("מצאתי אפשרות אחת");
    return fetch;
  }

  it("start opens the trip screen from the open card", async () => {
    await shown();
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    expect(await screen.findByRole("button", { name: "לצ'אט" })).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "הודעה" })).toBeNull(); // the chat is out of view
  });

  it("back returns to the chat as it was", async () => {
    await shown();
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    await screen.findByRole("button", { name: "לצ'אט" });
    await act(async () => {
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(screen.getByText("מצאתי אפשרות אחת")).toBeTruthy();
    expect(screen.getAllByRole("button", { expanded: true })).toHaveLength(1); // the card still open
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    fireEvent.click(await screen.findByRole("button", { name: "לצ'אט" }));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "הודעה" })).toBeTruthy());
  });

  it("replan goes to the chat and sends the action", async () => {
    const fetch = await shown(sse(reply("מתכננים מחדש מהמקום שלכם.")));
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    fireEvent.click(await screen.findByRole("button", { name: "פספסתי את האוטובוס" }));
    await screen.findByText("מתכננים מחדש מהמקום שלכם.");
    const sent = fetch.mock.calls.filter((c) => String(c[0]) === "/api/v1/chat").map((c) => JSON.parse(String(c[1]!.body)));
    expect(sent.at(-1)).toMatchObject({ conversation_id: "c1", action: { type: "replan" } });
  });
});
