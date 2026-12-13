import type { Journey } from "@/lib/types";

export type BarPart =
  | { kind: "walk" | "wait"; minutes: number }
  | { kind: "bus"; minutes: number; line: string };

const between = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 60_000);

/** A route as its walks, waits and buses in travel order, to lay out its bar. The minutes
 * are the plan's own; a wait is what is left between them. */
export function barParts(journey: Journey): BarPart[] {
  const { legs, connections } = journey;
  const parts: BarPart[] = [];
  let at = journey.leave_at;
  legs.forEach((leg, i) => {
    const walk = i === 0 ? journey.access_walk.walk_min : connections[i - 1].walk_min;
    parts.push({ kind: "walk", minutes: walk }, { kind: "wait", minutes: between(at, leg.board.time) - walk });
    parts.push({ kind: "bus", minutes: between(leg.board.time, leg.alight.time), line: leg.line.short_name });
    at = leg.alight.time;
  });
  const walk = journey.egress_walk.walk_min;
  parts.push({ kind: "walk", minutes: walk }, { kind: "wait", minutes: between(at, journey.arrive_at) - walk });
  // A bus always shows, even one ridden for less than a minute.
  return parts.filter((part) => part.kind === "bus" || part.minutes > 0);
}
