// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Chat } from "@/components/chat";
import { OptionsView } from "@/components/options-view";
import type { Item } from "@/lib/chat-state";
import type { Arrivals, Bus, Option, OptionsData, Reliability } from "@/lib/types";

const call = (code: number, time: string) => ({
  code,
  name_he: `תחנה ${code}`,
  name_en: null,
  lat: 32,
  lon: 34.8,
  time,
  scheduled_time: time,
  walk_m: 200,
  walk_min: 3,
});
const option = (n: number, leave = "2026-12-09T15:04:00+02:00"): Option => ({
  line: { short_name: String(n * 10), line_ref: 1000 + n, agency_id: 3, headsign: "אל" },
  trip: { id: `t${n}`, service_date: "2026-12-09" },
  board: call(100 + n, leave),
  alight: call(200 + n, "2026-12-09T15:30:00+02:00"),
  leave_at: leave,
  arrive_at: "2026-12-09T15:30:00+02:00",
  total_min: 26,
  walk_m: 200,
  delay_min: null,
  gps_age_min: null,
});
const data = (count: number, sort: OptionsData["sort"] = "fastest"): OptionsData => ({
  options: Array.from({ length: count }, (_, i) => option(i + 1)),
  walk_direct: { walk_m: 900, walk_min: 12 },
  empty_reason: null,
  next_departure: null,
  sort,
  time: null,
  time_type: "depart_at",
});
const bus = (trip: string, colour: Bus["colour"], minutes: number, age: number | null = null): Bus => ({
  trip: { id: trip, service_date: "2026-12-09" },
  scheduled_at: "2026-12-09T15:04:00+02:00",
  eta: "2026-12-09T15:06:00+02:00",
  minutes,
  delay_min: 2,
  gps_age_min: age,
  on_time_pct: 80,
  colour,
});
const arrivals = (buses: Bus[], extra: Partial<Arrivals> = {}): Arrivals => ({
  live: "ok",
  buses,
  passed: [],
  ...extra,
});
const ready = (pct: number | null, median: number | null): Reliability => ({
  status: "ready",
  retry_after_s: null,
  selected: pct === null ? null : { on_time_pct: pct, median_delay_min: median, p90_delay_min: 5, n_buses: 40 },
});

const item = (count: number, sort: OptionsData["sort"] = "fastest", open = "t1"): Extract<Item, { kind: "options" }> => ({
  id: 7,
  kind: "options",
  data: data(count, sort),
  open,
});

type Routes = { arrivals?: (line: string) => Arrivals | null; reliability?: () => Reliability | null };
let urls: string[];
function serve(routes: Routes) {
  urls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      urls.push(url);
      const q = new URL(url, "http://x").searchParams;
      const body = url.includes("/arrivals")
        ? routes.arrivals?.(q.get("line")!)
        : url.includes("/reliability")
          ? routes.reliability?.()
          : undefined;
      return body ? Response.json(body) : new Response("nope", { status: 503 });
    }),
  );
}
const arrivalsFor = (colours: Record<string, Bus>) => (line: string) =>
  arrivals([colours[line]].filter(Boolean));

beforeEach(() => serve({}));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("OptionsView", () => {
  it("opens the first card; every card asks for arrivals, only the open one for reliability", async () => {
    serve({
      arrivals: arrivalsFor({ "1001": bus("t1", "green", 4), "1002": bus("t2", "green", 9) }),
      reliability: () => ready(83, 1),
    });
    render(<OptionsView item={item(5)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("בזמן ב-83%");
    expect(urls.filter((u) => u.includes("/arrivals"))).toHaveLength(5);
    expect(urls.filter((u) => u.includes("/reliability"))).toHaveLength(1);
    expect(urls.every((u) => u.startsWith("/api/v1/"))).toBe(true);
    expect(screen.getAllByRole("button", { expanded: true })).toHaveLength(1);
  });

  it("opening another card asks for its reliability and closes the first", async () => {
    serve({ arrivals: arrivalsFor({}), reliability: () => ready(70, 0) });
    const onOpen = vi.fn();
    const { rerender } = render(<OptionsView item={item(3)} busy={false} onOpen={onOpen} onSort={vi.fn()} />);
    await screen.findByText("בזמן ב-70%");
    fireEvent.click(screen.getAllByRole("button", { expanded: false })[0]);
    expect(onOpen).toHaveBeenCalledWith("t2");
    rerender(<OptionsView item={item(3, "fastest", "t2")} busy={false} onOpen={onOpen} onSort={vi.fn()} />);
    await waitFor(() => expect(urls.filter((u) => u.includes("/reliability"))).toHaveLength(2));
    expect(urls.filter((u) => u.includes("/reliability"))[1]).toContain("line=1002");
    expect(screen.getAllByRole("button", { expanded: true })).toHaveLength(1);
  });

  it("shows minutes and the confidence in words as well as shape", async () => {
    serve({
      arrivals: arrivalsFor({
        "1001": bus("t1", "green", 4),
        "1002": bus("t2", "orange", 9, 12),
        "1003": bus("t3", "red", 15),
      }),
      reliability: () => ready(80, 0),
    });
    render(<OptionsView item={item(3)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("בדרך");
    expect(screen.getByText("GPS מלפני 12 דק'")).toBeTruthy();
    expect(screen.getByText("4")).toBeTruthy();
    expect(screen.getByText("9")).toBeTruthy();
    expect(screen.getAllByText("לוח זמנים").length).toBeGreaterThan(0);
    expect(document.querySelector('[data-confidence="green"]')).toBeTruthy();
    expect(document.querySelector('[data-confidence="orange"]')).toBeTruthy();
    expect(document.querySelector('[data-confidence="red"]')).toBeTruthy();
  });

  it("a bus missing from the arrivals falls back to the schedule", async () => {
    serve({ arrivals: () => arrivals([]), reliability: () => ready(80, 0) });
    render(<OptionsView item={item(1)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("לוח זמנים");
    expect(screen.getByText("15:04")).toBeTruthy();
  });

  it("a bus that has passed says so and shows no minutes", async () => {
    serve({
      arrivals: () => arrivals([], { passed: [{ trip: { id: "t1", service_date: "2026-12-09" }, seen_past: true }] }),
      reliability: () => ready(80, 0),
    });
    render(<OptionsView item={item(1)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("כבר עבר את התחנה");
    expect(screen.queryByText("דק'")).toBeNull();
  });

  it("live data unavailable is the red schedule mark", async () => {
    serve({ arrivals: () => arrivals([bus("t1", "green", 4)], { live: "unavailable" }), reliability: () => ready(80, 0) });
    render(<OptionsView item={item(1)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("לוח זמנים");
    expect(screen.queryByText("בדרך")).toBeNull();
  });

  it("failed arrivals are also the schedule, never a wrong number", async () => {
    serve({ reliability: () => ready(80, 0) });
    render(<OptionsView item={item(1)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("לוח זמנים");
  });

  it("reliability calculating shows a placeholder, then the figures after retry_after_s", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let n = 0;
    serve({
      arrivals: arrivalsFor({}),
      reliability: () => (n++ === 0 ? { status: "calculating", retry_after_s: 5, selected: null } : ready(91, -1)),
    });
    render(<OptionsView item={item(1)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await waitFor(() => expect(n).toBe(1));
    expect(screen.queryByText("בזמן ב-91%")).toBeNull();
    expect(screen.queryByText("אין עדיין נתוני דיוק.")).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    await screen.findByText("בזמן ב-91%");
    expect(screen.getByText("בדרך כלל מקדים 1 דקות.")).toBeTruthy();
  });

  it("no figures says so", async () => {
    serve({ arrivals: arrivalsFor({}), reliability: () => ready(null, null) });
    render(<OptionsView item={item(1)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("אין עדיין נתוני דיוק.");
  });

  it("reliability unavailable says so", async () => {
    serve({ arrivals: arrivalsFor({}), reliability: () => ({ status: "unavailable", retry_after_s: null, selected: null }) });
    render(<OptionsView item={item(1)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    await screen.findByText("אין עדיין נתוני דיוק.");
  });

  it("shows times as written, whatever the timezone of the browser", async () => {
    serve({ arrivals: arrivalsFor({}), reliability: () => ready(80, 0) });
    render(<OptionsView item={item(1)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    expect(screen.getByText("15:04")).toBeTruthy();
    expect(screen.getByText("15:30")).toBeTruthy();
  });

  it("the sort switch reports the choice and is disabled while busy", async () => {
    serve({ arrivals: arrivalsFor({}), reliability: () => ready(80, 0) });
    const onSort = vi.fn();
    const { rerender } = render(<OptionsView item={item(2)} busy={false} onOpen={vi.fn()} onSort={onSort} />);
    expect(screen.getByRole("button", { name: "הכי מהר" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "פחות הליכה" }));
    expect(onSort).toHaveBeenCalledWith("least_walking");
    rerender(<OptionsView item={item(2)} busy={true} onOpen={vi.fn()} onSort={onSort} />);
    expect((screen.getByRole("button", { name: "פחות הליכה" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("empty results render nothing", () => {
    const { container } = render(<OptionsView item={item(0)} busy={false} onOpen={vi.fn()} onSort={vi.fn()} />);
    expect(container.textContent).toBe("");
    expect(urls).toEqual([]);
  });
});

describe("options in the chat", () => {
  const frames = (...events: [string, object][]) =>
    events.map(([name, body]) => `event: ${name}\ndata: ${JSON.stringify(body)}\n\n`).join("");
  const sse = (text: string) => new Response(text, { headers: { "content-type": "text/event-stream" } });

  function chatWith(...responses: Response[]) {
    const bodies: Record<string, unknown>[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/v1/chat") {
          bodies.push(JSON.parse(init!.body as string));
          return responses.shift() ?? sse(frames(["done", {}]));
        }
        return new Response("nope", { status: 503 });
      }),
    );
    Object.defineProperty(window, "isSecureContext", { value: false, configurable: true });
    return bodies;
  }
  const say = (text: string) => {
    const box = screen.getByRole("textbox", { name: "הודעה" });
    fireEvent.change(box, { target: { value: text } });
    fireEvent.submit(box.closest("form")!);
  };
  const options = () =>
    sse(frames(["conversation", { conversation_id: "c1" }], ["options", data(3)], ["done", {}]));

  it("the next question carries the open card as selected", async () => {
    const bodies = chatWith(options(), sse(frames(["text", { text: "כי" }], ["done", {}])));
    render(<Chat />);
    say("לעזריאלי");
    await screen.findByRole("button", { name: "הכי מהר" });
    await waitFor(() => expect((screen.getByRole("textbox") as HTMLInputElement).disabled).toBe(false));
    fireEvent.click(screen.getAllByRole("button", { expanded: false })[0]); // opens t2
    say("למה זה כתום?");
    await screen.findByText("כי");
    expect(bodies[1]).toMatchObject({ message: "למה זה כתום?", selected: { trip_id: "t2" } });
  });

  it("the sort switch posts set_sort", async () => {
    const bodies = chatWith(options(), sse(frames(["done", {}])));
    render(<Chat />);
    say("לעזריאלי");
    fireEvent.click(await screen.findByRole("button", { name: "פחות הליכה" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toMatchObject({ action: { type: "set_sort", sort: "least_walking" } });
  });
});
