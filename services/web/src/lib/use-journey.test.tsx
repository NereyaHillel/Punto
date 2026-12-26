// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Journey, JourneyCheck } from "@/lib/types";
import { useJourney } from "@/lib/use-journey";

const call = (code: number, index: number) => ({
  code, name_he: `תחנה ${code}`, name_en: null, lat: 32, lon: 34.8,
  time: "2026-12-09T12:35:00+02:00", scheduled_time: "2026-12-09T12:35:00+02:00", stop_index: index,
});
const leg = (line: string, trip: string, board: number, alight: number) => ({
  line: { short_name: line, line_ref: Number(line), agency_id: 3, headsign: "" },
  trip: { id: trip, service_date: "2026-12-09" },
  board: call(board, 0), alight: call(alight, 4),
  delay_min: null, gps_age_min: null, source: "timetable" as const,
});
export const journey = (id = "a"): Journey => ({
  id,
  legs: [leg("173", `T173${id}`, 39781, 35537), leg("444", `T444${id}`, 35526, 40001)],
  connections: [{ walk_m: 116, walk_min: 2, slack_min: 4, risk: "tight", basis: "default", fallback_min: 55 }],
  access_walk: { walk_m: 300, walk_min: 4 }, egress_walk: { walk_m: 130, walk_min: 2 },
  leave_at: "2026-12-09T12:31:00+02:00", arrive_at: "2026-12-09T12:56:00+02:00",
  total_min: 25, walk_m: 546, buses: 2, slower_than_walking: false, trust: "orange", trust_reason: null,
});
const CHECK: JourneyCheck = {
  legs: [], connections: [], trust: "green", trust_reason: null, catchable: true,
};

type Sent = { url: string; body: Record<string, unknown> | null };
function serve(answer: (url: string) => Response | Promise<Response> = () => Response.json(CHECK)) {
  const sent: Sent[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      sent.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      return answer(url);
    }),
  );
  return sent;
}
const checks = (sent: Sent[]) => sent.filter((s) => s.url === "/api/v1/journey-checks");

const figures = (sent: Sent[]) => sent.filter((s) => s.url.includes("/reliability")).map((s) => s.url);

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("useJourney", () => {
  it("checks the journey on mount, with its legs and whether it is open", async () => {
    const sent = serve();
    const { result } = renderHook(() => useJourney(journey(), false));
    await waitFor(() => expect(result.current.check).toEqual(CHECK));
    expect(checks(sent)).toHaveLength(1);
    expect(checks(sent)[0].body).toEqual({
      legs: [
        { trip_id: "T173a", service_date: "2026-12-09", line_ref: 173, board_code: 39781,
          alight_code: 35537, board_index: 0, alight_index: 4 },
        { trip_id: "T444a", service_date: "2026-12-09", line_ref: 444, board_code: 35526,
          alight_code: 40001, board_index: 0, alight_index: 4 },
      ],
      open: false,
    });
  });

  it("every card asks for its percentages when it appears, and for nothing new when opened", async () => {
    const sent = serve((url) => (url.includes("reliability")
      ? Response.json({ status: "ready", retry_after_s: null, selected: null })
      : Response.json(CHECK)));
    const { result, rerender } = renderHook(({ open }) => useJourney(journey(), open), {
      initialProps: { open: false },
    });
    await waitFor(() => expect(result.current.reliability).toHaveLength(2));
    const asked = figures(sent);
    expect(asked.some((u) => u.includes("line=173") && u.includes("stop=39781"))).toBe(true);
    expect(asked.some((u) => u.includes("line=444") && u.includes("stop=35526"))).toBe(true);
    rerender({ open: true });
    await waitFor(() => expect(checks(sent).at(-1)?.body?.open).toBe(true));
    expect(figures(sent)).toHaveLength(2);
    expect(result.current.reliability).toHaveLength(2);
  });

  it("checks again every 30 s and when the tab comes back", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const sent = serve();
    renderHook(() => useJourney(journey(), false));
    await waitFor(() => expect(checks(sent)).toHaveLength(1));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(checks(sent)).toHaveLength(2);
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => expect(checks(sent)).toHaveLength(3));
  });

  it("a replaced list loads once and stops", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const sent = serve();
    renderHook(() => useJourney(journey(), false, false));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(95_000);
    });
    expect(checks(sent)).toHaveLength(1);
  });

  it("test_late_check_for_a_replaced_list_is_ignored", async () => {
    let release: (r: Response) => void = () => {};
    let first = true;
    serve(() => {
      if (!first) return Response.json({ ...CHECK, trust: "red" });
      first = false;
      return new Promise<Response>((resolve) => (release = resolve));
    });
    const { result, rerender } = renderHook(({ j }) => useJourney(j, false), {
      initialProps: { j: journey("a") },
    });
    rerender({ j: journey("b") }); // the rider sorted: a new journey on this card
    await waitFor(() => expect(result.current.check?.trust).toBe("red"));
    await act(async () => release(Response.json({ ...CHECK, trust: "green" })));
    expect(result.current.check?.trust).toBe("red");
  });

  it("a failed poll keeps the last answer, never the plan's colour again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let n = 0;
    serve((url) =>
      !url.includes("journey-checks") || n++ > 0
        ? new Response("down", { status: 503 })
        : Response.json({ ...CHECK, trust: "red" }));
    const { result } = renderHook(() => useJourney(journey(), false));
    await waitFor(() => expect(result.current.check?.trust).toBe("red"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(n).toBe(2);
    expect(result.current.check?.trust).toBe("red");
  });

  it("a failed check is null, never a made-up answer", async () => {
    serve(() => new Response("down", { status: 503 }));
    const { result } = renderHook(() => useJourney(journey(), false));
    await waitFor(() => expect(result.current.check).toBeNull());
  });
});

describe("a card's percentages", () => {
  const ready = (pct: number) => Response.json({ status: "ready", retry_after_s: null, selected: { on_time_pct: pct } });

  it("are asked for once", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const sent = serve((url) => (url.includes("reliability") ? ready(80) : Response.json(CHECK)));
    const { result } = renderHook(() => useJourney(journey(), true));
    await waitFor(() => expect(result.current.reliability).toHaveLength(2));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(95_000);
    });
    expect(figures(sent)).toHaveLength(2);
  });

  it.each([
    ["failed", () => new Response("down", { status: 503 })],
    ["unavailable", () => Response.json({ status: "unavailable", retry_after_s: null, selected: null })],
  ])("are asked for again after 30 s when %s", async (_, first) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let n = 0;
    serve((url) => (!url.includes("reliability") ? Response.json(CHECK) : n++ < 2 ? first() : ready(80)));
    const { result } = renderHook(() => useJourney(journey(), true));
    await waitFor(() => expect(result.current.reliability).toHaveLength(2));
    expect(result.current.reliability[0]?.status).not.toBe("ready");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    await waitFor(() => expect(result.current.reliability[0]?.status).toBe("ready"));
  });

  it("never belong to the journey the card showed before", async () => {
    let release: () => void = () => {};
    let asked = 0;
    serve((url) => {
      if (!url.includes("reliability")) return Response.json(CHECK);
      if (asked++ < 2) return ready(80);
      return new Promise<Response>((resolve) => {
        const before = release;
        release = () => (before(), resolve(ready(40)));
      });
    });
    const { result, rerender } = renderHook(({ j }) => useJourney(j, true), {
      initialProps: { j: journey("a") },
    });
    await waitFor(() => expect(result.current.reliability).toHaveLength(2));
    rerender({ j: journey("b") });
    expect(result.current.reliability).toEqual([]);
    await waitFor(() => expect(asked).toBe(4));
    await act(async () => release());
    expect(result.current.reliability[0]?.selected?.on_time_pct).toBe(40);
  });
});
