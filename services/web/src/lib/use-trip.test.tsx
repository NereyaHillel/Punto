// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { JourneyTracking } from "@/lib/types";
import { journey } from "@/lib/use-journey.test";
import { STALE_MS, useTrip } from "@/lib/use-trip";

const T0 = new Date("2026-12-09T12:40:00+02:00").getTime();

const tracking = (over: Partial<JourneyTracking> = {}): JourneyTracking => ({
  current_leg: 0,
  legs: [],
  check: { legs: [], connections: [], trust: "green", trust_reason: null, catchable: true },
  arrive_at: "2026-12-09T12:58:00+02:00",
  as_of: new Date(Date.now()).toISOString(),
  ...over,
});

type Sent = { url: string; body: Record<string, unknown> | null };
function serve(answer: (url: string) => Response | Promise<Response>) {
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
const shape = () => Response.json({ trip: { id: "x" }, source: "road", points: [[32, 34.8], [32.1, 34.8]] });
const answer = (make: () => Response) => (url: string) => (url.includes("/shapes/") ? shape() : make());
const posts = (sent: Sent[]) => sent.filter((s) => s.url === "/api/v1/journey-trackings");

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("useTrip", () => {
  it("posts the legs and the last walk on mount", async () => {
    const sent = serve(answer(() => Response.json(tracking())));
    const { result } = renderHook(() => useTrip(journey()));
    await waitFor(() => expect(result.current.tracking?.current_leg).toBe(0));
    expect(posts(sent)[0].body).toEqual({
      legs: [
        { trip_id: "T173a", service_date: "2026-12-09", line_ref: 173, board_code: 39781,
          alight_code: 35537, board_index: 0, alight_index: 4 },
        { trip_id: "T444a", service_date: "2026-12-09", line_ref: 444, board_code: 35526,
          alight_code: 40001, board_index: 0, alight_index: 4 },
      ],
      egress_walk_min: 2,
    });
    expect(result.current.stale).toBe(false);
  });

  it("fetches each bus's shape once, cut to the rider's stops", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const sent = serve(answer(() => Response.json(tracking())));
    const { result } = renderHook(() => useTrip(journey()));
    await waitFor(() => expect(result.current.shapes).toHaveLength(2));
    await waitFor(() => expect(result.current.shapes[1]).toEqual([[32, 34.8], [32.1, 34.8]]));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    const asked = sent.filter((s) => s.url.includes("/shapes/")).map((s) => s.url);
    expect(asked).toEqual(["/api/v1/shapes/T173a?from=0&to=4", "/api/v1/shapes/T444a?from=0&to=4"]);
  });

  it("asks again every 30 s and when the tab comes back", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const sent = serve(answer(() => Response.json(tracking())));
    renderHook(() => useTrip(journey()));
    await waitFor(() => expect(posts(sent)).toHaveLength(1));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(posts(sent)).toHaveLength(2);
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => expect(posts(sent)).toHaveLength(3));
  });

  it("a failed poll keeps the last answer and says how old it is", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: T0 });
    let n = 0;
    serve(answer(() => (n++ === 0
      ? Response.json(tracking({ as_of: new Date(T0).toISOString() }))
      : new Response("down", { status: 503 }))));
    const { result } = renderHook(() => useTrip(journey()));
    await waitFor(() => expect(result.current.tracking?.current_leg).toBe(0));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(n).toBe(2);
    expect(result.current.tracking?.current_leg).toBe(0);
    expect(result.current.stale).toBe(false);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(STALE_MS);
    });
    expect(result.current.tracking?.current_leg).toBe(0);
    expect(result.current.stale).toBe(true);
  });

  it("a first poll that fails is null", async () => {
    serve(answer(() => new Response("down", { status: 503 })));
    const { result } = renderHook(() => useTrip(journey()));
    await waitFor(() => expect(result.current.tracking).toBeNull());
  });

  it("stops asking once the rider has arrived", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const sent = serve(answer(() => Response.json(tracking({ current_leg: null }))));
    const { result } = renderHook(() => useTrip(journey()));
    await waitFor(() => expect(result.current.tracking?.current_leg).toBeNull());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(95_000);
    });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(posts(sent)).toHaveLength(1);
  });
});
