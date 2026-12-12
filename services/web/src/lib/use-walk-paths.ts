"use client";

import { useEffect, useMemo, useState } from "react";

import { getWalkPath } from "@/lib/api";

type Point = [number, number];

/** Each walk along real footpaths (transit's walk-paths): the straight pair until the path
 * arrives, and if it can't be had. One request per pair, again only when the pairs change. */
export function useWalkPaths(pairs: [Point, Point][]): Point[][] {
  const key = JSON.stringify(pairs);
  const stable = useMemo(() => JSON.parse(key) as [Point, Point][], [key]);
  const [paths, setPaths] = useState<{ key: string; points: (Point[] | null)[] }>({ key, points: [] });

  useEffect(() => {
    const controller = new AbortController();
    void Promise.all(stable.map(([a, b]) => getWalkPath(a, b, controller.signal))).then((found) => {
      if (!controller.signal.aborted) setPaths({ key, points: found.map((f) => f?.points ?? null) });
    });
    return () => controller.abort();
  }, [key, stable]);

  return stable.map((pair, i) => (paths.key === key && paths.points[i]) || pair);
}
