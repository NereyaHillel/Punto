// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Chat } from "@/components/chat";
import { strings } from "@/lib/strings";
import { JOURNEY } from "@/lib/trip-samples";
import { useChat } from "@/lib/use-chat";

const EXAMPLE = "מדיזנגוף סנטר, עכשיו";

/** The rider writes a message and sends it. */
const ask = (text: string) => {
  fireEvent.change(screen.getByRole("textbox", { name: "הודעה" }), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "שליחה" }));
};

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

describe("the examples", () => {
  it("a tapped example is written in the box, not sent", () => {
    const fetch = stubFetch();
    render(<Chat />);
    fireEvent.click(screen.getByRole("button", { name: strings.opening.examples[1] }));
    expect(input().value).toBe(strings.opening.examples[1]);
    expect(document.activeElement).toBe(input());
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: strings.opening.examples[0] }));
    expect(input().value).toBe(strings.opening.examples[0]);
  });
});

describe("what is in view after an answer", () => {
  const scrolled: [string | undefined, unknown][] = [];
  beforeEach(() => {
    scrolled.length = 0;
    Element.prototype.scrollIntoView = function (this: HTMLElement, how) {
      scrolled.push([this.dataset.list, how]);
    };
  });
  afterEach(() => {
    delete (Element.prototype as Partial<Element>).scrollIntoView;
  });
  const options = { options: [JOURNEY], walk_direct: { walk_m: 0, walk_min: 0 }, walk_suggested: false, walk_line: null,
    empty_reason: null, next_departure: null, sort: "fastest", time: null, time_type: "depart_at" };

  it("a new list of routes shows from its top: the best one is first", async () => {
    stubFetch(sse(frames(["conversation", { conversation_id: "c1" }], ["options", options], ["text", { text: "מצאתי אחת" }], ["done", {}])));
    render(<Chat />);
    ask(EXAMPLE);
    await screen.findByText("מצאתי אחת");
    await waitFor(() => expect(scrolled.at(-1)).toEqual(["newest", { block: "start" }]));
  });

  it("anything else shows its end", async () => {
    stubFetch(sse(reply("מאיפה?")));
    render(<Chat />);
    ask(EXAMPLE);
    await screen.findByText("מאיפה?");
    await waitFor(() => expect(sendButton().disabled).toBe(false));
    expect(scrolled.at(-1)).toEqual([undefined, { block: "end" }]);
  });
});

describe("sending", () => {
  it("a message is sent as the rider's and the reply shown", async () => {
    const fetch = stubFetch(sse(reply("אלו המקומות? אשרו על המפה.")));
    render(<Chat />);
    ask(EXAMPLE);
    await screen.findByText("אלו המקומות? אשרו על המפה.");
    expect(fetch.mock.calls[0][0]).toBe("/api/v1/chat");
    expect(body(fetch, 0)).toMatchObject({ conversation_id: null, message: EXAMPLE });
    expect(screen.getByText(EXAMPLE, { selector: "[data-kind=me]" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "לאן נוסעים?" })).toBeNull();
  });

  it("the hint shows only before the first message", async () => {
    stubFetch(sse(reply("שלום")));
    render(<Chat />);
    expect(input().placeholder).toBe("מאיפה, לאן ומתי");
    ask(EXAMPLE);
    await screen.findByText("שלום");
    expect(input().placeholder).toBe("");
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

  describe("the cursor after an answer", () => {
    const pointer = (kind: "fine" | "coarse") =>
      vi.stubGlobal("matchMedia", (media: string) => ({
        matches: media === `(pointer: ${kind})`,
        addEventListener: () => {},
        removeEventListener: () => {},
      }));
    const answered = async () => {
      stubFetch(sse(reply("שלום")));
      render(<Chat />);
      input().focus();
      ask(EXAMPLE);
      await screen.findByText("שלום");
      await waitFor(() => expect(input().disabled).toBe(false));
    };

    it("on a phone it stays out of the box: the keyboard would cover the answer", async () => {
      pointer("coarse");
      await answered();
      expect(document.activeElement).not.toBe(input());
    });

    it("with a mouse it is back in the box, to type at once", async () => {
      pointer("fine");
      await answered();
      expect(document.activeElement).toBe(input());
    });
  });

  it("sends the position when it is given", async () => {
    const fetch = stubFetch(sse(reply("x")));
    render(<Chat />);
    ask(EXAMPLE);
    await screen.findByText("x");
    expect(body(fetch, 0).location).toEqual({ lat: 32.07, lon: 34.79 });
  });

  it.each(["denied", "absent"] as const)("works with the position %s", async (result) => {
    position(result);
    const fetch = stubFetch(sse(reply("x")));
    render(<Chat />);
    ask(EXAMPLE);
    await screen.findByText("x");
    expect(body(fetch, 0)).not.toHaveProperty("location");
  });

  it("does not ask for the position on a page that isn't secure", async () => {
    Object.defineProperty(window, "isSecureContext", { value: false, configurable: true });
    const getCurrentPosition = vi.fn();
    Object.defineProperty(navigator, "geolocation", { configurable: true, value: { getCurrentPosition } });
    const fetch = stubFetch(sse(reply("x")));
    render(<Chat />);
    ask(EXAMPLE);
    await screen.findByText("x");
    expect(getCurrentPosition).not.toHaveBeenCalled();
    expect(body(fetch, 0)).not.toHaveProperty("location");
  });

  it("waits while a request is out", async () => {
    stubFetch(sse(new ReadableStream({ start: () => {} })));
    render(<Chat />);
    ask(EXAMPLE);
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
    ask(EXAMPLE);
    await screen.findByText("אין חיבור כרגע. נסו שוב.");
    await waitFor(() => expect(input().disabled).toBe(false));
  });

  it("shows that an answer is on its way, until it is here", async () => {
    let end = () => {};
    const stream = new ReadableStream<Uint8Array>({
      start: (c) => {
        end = () => {
          c.enqueue(new TextEncoder().encode(reply("שלום")));
          c.close();
        };
      },
    });
    stubFetch(sse(stream));
    render(<Chat />);
    ask(EXAMPLE);
    expect(await screen.findByRole("status", { name: "טוען" })).toBeTruthy();
    end();
    await screen.findByText("שלום");
    await waitFor(() => expect(screen.queryByRole("status", { name: "טוען" })).toBeNull());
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

  const started = () =>
    sse(frames(["conversation", { conversation_id: "c1" }], ["trip_started", { option_id: journeyOption.id }], ["done", {}]));
  const sentChats = (fetch: ReturnType<typeof vi.fn>) =>
    fetch.mock.calls.filter((c) => String(c[0]) === "/api/v1/chat").map((c) => JSON.parse(String(c[1]!.body)));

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

  it("start asks the assistant, and opens the trip screen only on trip_started", async () => {
    const fetch = await shown(started());
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    expect(await screen.findByRole("button", { name: "לצ'אט" })).toBeTruthy();
    expect(sentChats(fetch).at(-1)).toMatchObject({
      conversation_id: "c1",
      action: { type: "start_trip", option_id: journeyOption.id },
    });
    expect(screen.queryByRole("textbox", { name: "הודעה" })).toBeNull(); // the chat is out of view
  });

  it("back returns to the chat as it was", async () => {
    await shown(started(), started());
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
    const fetch = await shown(started(), sse(reply("מתכננים מחדש מהמקום שלכם.")));
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    fireEvent.click(await screen.findByRole("button", { name: "פספסתי את האוטובוס" }));
    await screen.findByText("מתכננים מחדש מהמקום שלכם.");
    expect(sentChats(fetch).at(-1)).toMatchObject({ conversation_id: "c1", action: { type: "replan" } });
  });

  it("fresh options instead of trip_started: no trip screen, the new cards show", async () => {
    const gone = sse(frames(["conversation", { conversation_id: "c1" }], ["text", { text: "האוטובוס הזה כבר יצא" }],
      ["options", { options: [journeyOption], walk_direct: { walk_m: 2600, walk_min: 32 }, walk_suggested: false,
        walk_line: 32, empty_reason: null, next_departure: null, sort: "fastest", time: null, time_type: "depart_at" }],
      ["done", {}]));
    await shown(gone);
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    await screen.findByText("האוטובוס הזה כבר יצא");
    expect(screen.queryByRole("button", { name: "לצ'אט" })).toBeNull();
  });

  it("a failed start request: no trip screen, the connection error shows", async () => {
    await shown(new Response("down", { status: 503 }));
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    await screen.findByText("אין חיבור כרגע. נסו שוב.");
    expect(screen.queryByRole("button", { name: "לצ'אט" })).toBeNull();
  });

  it("replan after the conversation expired (404): the trip screen stays, says so, and old buttons send nothing", async () => {
    const fetch = await shown(started(), new Response("gone", { status: 404 }));
    fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
    fireEvent.click(await screen.findByRole("button", { name: "פספסתי את האוטובוס" }));
    expect(await screen.findByText("לא הצלחנו לתכנן מחדש. כתבו בצ'אט לאן נוסעים.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "לצ'אט" })).toBeTruthy(); // still on the trip screen
    fireEvent.click(screen.getByRole("button", { name: "לצ'אט" }));
    await screen.findByText("השיחה הקודמת הסתיימה. כתבו לאן נוסעים.");
    const sent = sentChats(fetch).length;
    fireEvent.click(screen.getByRole("button", { name: "התחלה" })); // a leftover card's button
    expect(sentChats(fetch)).toHaveLength(sent);
    expect(screen.getAllByText("השיחה הקודמת הסתיימה. כתבו לאן נוסעים.")).toHaveLength(2);
  });

  it("arriving sends end arrived once, and the next message starts a new conversation", async () => {
    tracking.current_leg = null as unknown as number;
    try {
      const fetch = await shown(started(), sse(frames(["conversation", { conversation_id: "c1" }], ["done", {}])));
      fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
      await waitFor(() => expect(sentChats(fetch).some((b) => b.action?.type === "end")).toBe(true));
      await new Promise((r) => setTimeout(r, 50));
      const ends = sentChats(fetch).filter((b) => b.action?.type === "end");
      expect(ends).toEqual([{ conversation_id: "c1", action: { type: "end", reason: "arrived" } }]);
      fireEvent.click(screen.getByRole("button", { name: "לצ'אט" }));
      await waitFor(() => expect(screen.getByRole("textbox", { name: "הודעה" })).toBeTruthy());
      type("שוב");
      fireEvent.submit(input().closest("form")!);
      await waitFor(() => expect(sentChats(fetch).at(-1)).toMatchObject({ conversation_id: null, message: "שוב" }));
    } finally {
      tracking.current_leg = 0;
    }
  });

  it("arriving at a stop on the way keeps the conversation and offers to continue", async () => {
    tracking.current_leg = null as unknown as number;
    try {
      const next = sse(frames(["conversation", { conversation_id: "c1" }], ["next_destination", { name: "עזריאלי" }],
        ["trip_started", { option_id: journeyOption.id }], ["done", {}]));
      const fetch = await shown(next, sse(reply("אלו המקומות? אשרו על המפה.")));
      fireEvent.click(screen.getByRole("button", { name: "התחלה" }));
      fireEvent.click(await screen.findByRole("button", { name: "להמשיך אל עזריאלי" }));
      await waitFor(() => expect(screen.getByRole("textbox", { name: "הודעה" })).toBeTruthy()); // back in the chat
      expect(screen.getByText("אלו המקומות? אשרו על המפה.")).toBeTruthy();
      expect(sentChats(fetch).at(-1)).toMatchObject({ conversation_id: "c1", action: { type: "continue_trip" } });
      expect(sentChats(fetch).some((b) => b.action?.type === "end")).toBe(false);
    } finally {
      tracking.current_leg = 0;
    }
  });

  it("שיחה חדשה ends the conversation and clears the chat to the opening screen", async () => {
    const fetch = await shown(sse(frames(["conversation", { conversation_id: "c1" }], ["done", {}])));
    fireEvent.click(screen.getByRole("button", { name: "שיחה חדשה" }));
    expect(screen.getByRole("heading", { name: "לאן נוסעים?" })).toBeTruthy();
    expect(screen.queryByText("מצאתי אפשרות אחת")).toBeNull();
    await waitFor(() =>
      expect(sentChats(fetch).at(-1)).toEqual({ conversation_id: "c1", action: { type: "end", reason: "fresh_start" } }),
    );
    type("שוב");
    fireEvent.submit(input().closest("form")!);
    await waitFor(() => expect(sentChats(fetch).at(-1)).toMatchObject({ conversation_id: null, message: "שוב" }));
  });
});
