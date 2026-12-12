// @vitest-environment jsdom
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useWalkPaths } from "@/lib/use-walk-paths";

type P = [number, number];
const A: P = [32, 34.9];
const B: P = [32.01, 34.91];
const C: P = [32.02, 34.92];
const ROUTE: P[] = [A, [32.005, 34.905], B];

function serve(answer: (url: string) => Response | Promise<Response>) {
  const asked: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      asked.push(String(input));
      return answer(String(input));
    }),
  );
  return asked;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("useWalkPaths", () => {
  it("shows the straight pair, then the route's points", async () => {
    const asked = serve(() => Response.json({ source: "route", distance_m: 300, points: ROUTE }));
    const { result } = renderHook(() => useWalkPaths([[A, B]]));
    expect(result.current).toEqual([[A, B]]);
    await waitFor(() => expect(result.current).toEqual([ROUTE]));
    expect(asked).toEqual([`/api/v1/walk-paths?from=${encodeURIComponent("32,34.9")}&to=${encodeURIComponent("32.01,34.91")}`]);
  });

  it("keeps the straight pair when the request fails", async () => {
    serve(() => new Response("down", { status: 503 }));
    const { result } = renderHook(() => useWalkPaths([[A, B]]));
    await new Promise((r) => setTimeout(r, 20));
    expect(result.current).toEqual([[A, B]]);
  });

  it("asks once per pair, again only when the pairs change", async () => {
    const asked = serve(() => Response.json({ source: "straight", distance_m: 300, points: [A, B] }));
    const { rerender } = renderHook(({ pairs }) => useWalkPaths(pairs), { initialProps: { pairs: [[A, B]] as [P, P][] } });
    await waitFor(() => expect(asked).toHaveLength(1));
    rerender({ pairs: [[A, B]] }); // a new array, the same pairs
    rerender({ pairs: [[A, B], [B, C]] });
    await waitFor(() => expect(asked).toHaveLength(3));
  });
});
