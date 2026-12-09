// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Chat } from "@/components/chat";
import { Composer } from "@/components/composer";
import { ConfirmCard } from "@/components/confirm-card";
import { OptionsView } from "@/components/options-view";
import { initial, reduce, type Item } from "@/lib/chat-state";
import type { ConfirmData, Option, OptionsData } from "@/lib/types";

const here = { name: "המיקום שלי", lat: 32.07, lon: 34.79 };
const dest = { name: "עזריאלי", lat: 32.074, lon: 34.792 };
const confirmData: ConfirmData = { confirmation: "m1", origin: [here], destination: [dest] };

vi.mock("@/components/place-map-loader", () => ({ PlaceMap: () => <div data-testid="map" /> }));

const frames = (...events: [string, object][]) =>
  events.map(([name, body]) => `event: ${name}\ndata: ${JSON.stringify(body)}\n\n`).join("");
const sse = (text: string) => new Response(text, { headers: { "content-type": "text/event-stream" } });
const say = (text: string) => {
  const box = screen.getByRole("textbox", { name: "הודעה" });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.submit(box.closest("form")!);
};
const call = (code: number) => ({
  code, name_he: "ת", name_en: null, lat: 1, lon: 1,
  time: "2026-12-09T15:04:00+02:00", scheduled_time: "2026-12-09T15:04:00+02:00", walk_m: 1, walk_min: 1,
});
const option = (n: number): Option => ({
  line: { short_name: String(n), line_ref: n, agency_id: 1, headsign: "" },
  trip: { id: `t${n}`, service_date: "2026-12-09" },
  board: call(n), alight: call(n + 50),
  leave_at: "2026-12-09T15:04:00+02:00", arrive_at: "2026-12-09T15:30:00+02:00",
  total_min: 1, walk_m: 1, delay_min: null, gps_age_min: null,
});
const optionsData = (count: number): OptionsData => ({
  options: Array.from({ length: count }, (_, i) => option(i + 1)),
  walk_direct: { walk_m: 1, walk_min: 1 }, empty_reason: null, next_departure: null,
  sort: "fastest", time: null, time_type: "depart_at",
});
const optionsItem = (id: number, count: number, open = "t1"): Extract<Item, { kind: "options" }> => ({
  id, kind: "options", data: optionsData(count), open,
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("reducer", () => {
  it("a confirmation whose request failed is open again", () => {
    let s = reduce(initial, { type: "event", event: { event: "confirm_places", data: confirmData } });
    const id = s.items[0].id;
    s = reduce(s, { type: "sent" });
    s = reduce(s, { type: "confirmed", id, chosen: { origin: here, destination: dest } });
    expect((s.items[0] as { status: string }).status).toBe("confirmed");
    s = reduce(s, { type: "failed" });
    expect((s.items[0] as { status: string }).status).toBe("open");
  });

  it("a confirmation that was answered stays confirmed", () => {
    let s = reduce(initial, { type: "event", event: { event: "confirm_places", data: confirmData } });
    const id = s.items[0].id;
    s = reduce(s, { type: "confirmed", id, chosen: { origin: here, destination: dest } });
    s = reduce(s, { type: "event", event: { event: "done", data: {} } });
    s = reduce(s, { type: "failed" });
    expect((s.items[0] as { status: string }).status).toBe("confirmed");
  });
});

describe("confirm card while a request is out", () => {
  it("cannot be confirmed, and can again afterwards", () => {
    const onConfirm = vi.fn();
    const item = { id: 1, kind: "confirm" as const, data: confirmData, status: "open" as const };
    const { rerender } = render(<ConfirmCard item={item} busy onConfirm={onConfirm} onChange={vi.fn()} />);
    expect((screen.getByRole("button", { name: "אישור" }) as HTMLButtonElement).disabled).toBe(true);
    rerender(<ConfirmCard item={item} busy={false} onConfirm={onConfirm} onChange={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "אישור" }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });
});

describe("chat", () => {
  it("a failed confirmation can be confirmed again", async () => {
    const calls: string[] = [];
    let n = 0;
    vi.stubGlobal("fetch", vi.fn(async () => {
      n++;
      calls.push(String(n));
      if (n === 1)
        return sse(frames(["conversation", { conversation_id: "c1" }], ["confirm_places", confirmData], ["done", {}]));
      if (n === 2) return new Response("x", { status: 502 });
      return sse(frames(["text", { text: "מצאתי" }], ["done", {}]));
    }));
    render(<Chat />);
    say("לעזריאלי");
    fireEvent.click(await screen.findByRole("button", { name: "אישור" }));
    await screen.findByText("אין חיבור כרגע. נסו שוב.");
    fireEvent.click(await screen.findByRole("button", { name: "אישור" }));
    await screen.findByText("מצאתי");
  });

  it("starts a new conversation after the assistant forgot the old one", async () => {
    const bodies: Record<string, unknown>[] = [];
    let n = 0;
    vi.stubGlobal("fetch", vi.fn(async (_u: unknown, init?: RequestInit) => {
      bodies.push(JSON.parse(init!.body as string));
      n++;
      if (n === 1) return sse(frames(["conversation", { conversation_id: "c1" }], ["text", { text: "א" }], ["done", {}]));
      if (n === 2) return new Response("{}", { status: 404 });
      return sse(frames(["conversation", { conversation_id: "c2" }], ["text", { text: "ב" }], ["done", {}]));
    }));
    render(<Chat />);
    say("שלום");
    await screen.findByText("א");
    await waitFor(() => expect((screen.getByRole("textbox") as HTMLInputElement).disabled).toBe(false));
    say("עוד");
    await screen.findByText("אין חיבור כרגע. נסו שוב.");
    await waitFor(() => expect((screen.getByRole("textbox") as HTMLInputElement).disabled).toBe(false));
    say("שוב");
    await screen.findByText("ב");
    expect(bodies[1].conversation_id).toBe("c1");
    expect(bodies[2].conversation_id).toBeNull();
  });

  it("does not wait forever for an unanswered location prompt", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
    Object.defineProperty(navigator, "geolocation", {
      value: { getCurrentPosition: () => {} }, // the prompt is never answered
      configurable: true,
    });
    const fetch = vi.fn(async () => sse(frames(["text", { text: "הנה" }], ["done", {}])));
    vi.stubGlobal("fetch", fetch);
    render(<Chat />);
    say("שלום");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(7000);
    });
    await screen.findByText("הנה");
    expect(JSON.parse((fetch.mock.calls[0] as unknown as [string, RequestInit])[1].body as string).location).toBeUndefined();
  });

  it("a replaced options list is read-only", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("no", { status: 503 })));
    render(
      <div>
        <OptionsView item={optionsItem(1, 3)} busy={false} active={false} onOpen={vi.fn()} onSort={vi.fn()} />
      </div>,
    );
    for (const button of screen.getAllByRole("button")) expect((button as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("options", () => {
  it("refetches the minutes when the tab comes back", async () => {
    // eslint-disable-next-line @typescript-eslint/no-unused-vars -- only to type the call list
    const fetch = vi.fn(async (_input?: unknown) => new Response("no", { status: 503 }));
    vi.stubGlobal("fetch", fetch);
    render(<OptionsView item={optionsItem(1, 1)} busy={false} active onOpen={vi.fn()} onSort={vi.fn()} />);
    await waitFor(() => expect(fetch.mock.calls.filter((c) => String(c[0]).includes("/arrivals"))).toHaveLength(1));
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => expect(fetch.mock.calls.filter((c) => String(c[0]).includes("/arrivals"))).toHaveLength(2));
  });

  it("does not poll for lists that were replaced", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    // eslint-disable-next-line @typescript-eslint/no-unused-vars -- only to type the call list
    const fetch = vi.fn(async (_input?: unknown) => new Response("no", { status: 503 }));
    vi.stubGlobal("fetch", fetch);
    render(<OptionsView item={optionsItem(1, 2)} busy={false} active={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(95_000);
    });
    expect(fetch.mock.calls.filter((c) => String(c[0]).includes("/arrivals"))).toHaveLength(2); // once each
  });

  it("a bus not seen past the stop may have passed, not has passed", async () => {
    const arrivals = {
      live: "ok", buses: [],
      passed: [{ trip: { id: "t1", service_date: "2026-12-09" }, seen_past: false }],
    };
    vi.stubGlobal("fetch", vi.fn(async (u: unknown) =>
      String(u).includes("/arrivals") ? Response.json(arrivals) : new Response("no", { status: 503 })));
    render(<OptionsView item={optionsItem(1, 1)} busy={false} active onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("ייתכן שכבר עבר את התחנה");
  });

  it("a bus seen past the stop has passed", async () => {
    const arrivals = {
      live: "ok", buses: [],
      passed: [{ trip: { id: "t1", service_date: "2026-12-09" }, seen_past: true }],
    };
    vi.stubGlobal("fetch", vi.fn(async (u: unknown) =>
      String(u).includes("/arrivals") ? Response.json(arrivals) : new Response("no", { status: 503 })));
    render(<OptionsView item={optionsItem(1, 1)} busy={false} active onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("כבר עבר את התחנה");
  });
});

describe("composer", () => {
  it("keeps what was typed when the message was not sent", () => {
    render(<Composer placeholder="" disabled={false} onSend={() => false} />);
    const box = screen.getByRole("textbox") as HTMLInputElement;
    fireEvent.change(box, { target: { value: "שלום" } });
    fireEvent.submit(box.closest("form")!);
    expect(box.value).toBe("שלום");
  });
});
