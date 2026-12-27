import { parseEvents, type ServerEvent } from "@/lib/sse";
import type { Action, Arrivals, Journey, JourneyCheck, JourneyTracking, Reliability, StopItem } from "@/lib/types";

export class ChatHttpError extends Error {
  constructor(readonly status: number) {
    super(`chat answered ${status}`);
  }
}

export type Sendable = { message: string } | { action: Action };

/** One turn of the chat: the assistant's events as they arrive. Throws if the request
 * fails or is refused (the caller shows the connection error). */
export async function* chat(body: object, signal: AbortSignal): AsyncGenerator<ServerEvent> {
  const response = await fetch("/api/v1/chat", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok || !response.body) throw new ChatHttpError(response.status);
  yield* parseEvents(response.body);
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T | null> {
  try {
    const response = await fetch(path, { signal });
    return response.ok ? ((await response.json()) as T) : null;
  } catch {
    return null; // the card shows its own "unavailable" state
  }
}

export const getArrivals = (stop: number, line: number, signal?: AbortSignal) =>
  getJson<Arrivals>(`/api/v1/arrivals?${new URLSearchParams({ stop: String(stop), line: String(line) })}`, signal);

export const getReliability = (line: number, stop: number, at: string, signal?: AbortSignal) =>
  getJson<Reliability>(
    `/api/v1/reliability?${new URLSearchParams({ line: String(line), stop: String(stop), at })}`,
    signal,
  );

/** What journey checks and trackings name a route by: its buses and the rider's stops. */
const legRefs = (journey: Journey) =>
  journey.legs.map((leg) => ({
    trip_id: leg.trip.id,
    service_date: leg.trip.service_date,
    line_ref: leg.line.line_ref,
    board_code: leg.board.code,
    alight_code: leg.alight.code,
    board_index: leg.board.stop_index,
    alight_index: leg.alight.stop_index,
  }));

async function postJson<T>(path: string, body: object, signal?: AbortSignal): Promise<T | null> {
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
    return response.ok ? ((await response.json()) as T) : null;
  } catch {
    return null; // the screen keeps what it has
  }
}

/** A shown route now (transit's journey check); null if the check failed. */
export function checkJourney(
  journey: Journey,
  open: boolean,
  signal?: AbortSignal,
): Promise<JourneyCheck | null> {
  return postJson<JourneyCheck>("/api/v1/journey-checks", { legs: legRefs(journey), open }, signal);
}

/** The whole trip now, for the trip screen. `startedAt`: when the rider pressed התחלה (transit
 * tells a missed first bus by it). */
export function trackJourney(
  journey: Journey,
  startedAt?: string,
  signal?: AbortSignal,
): Promise<JourneyTracking | null> {
  const body = {
    legs: legRefs(journey),
    egress_walk_min: journey.egress_walk.walk_min,
    ...(startedAt && { started_at: startedAt }),
  };
  return postJson<JourneyTracking>("/api/v1/journey-trackings", body, signal);
}

/** A bus's line on the map, cut to the rider's stops. */
export const getShape = (trip: string, from: number, to: number, signal?: AbortSignal) =>
  getJson<{ points: [number, number][] }>(
    `/api/v1/shapes/${encodeURIComponent(trip)}?${new URLSearchParams({ from: String(from), to: String(to) })}`,
    signal,
  );

/** A point for a URL. Browsers give a location with up to 15 decimals, which our server
 * refuses; 6 are 10 cm. */
const inUrl = (point: [number, number]) => point.map((x) => Number(x.toFixed(6))).join(",");

/** A walk along real footpaths, for the map; null if it can't be had (draw it straight). */
export const getWalkPath = (from: [number, number], to: [number, number], signal?: AbortSignal) =>
  getJson<{ source: "route" | "straight"; distance_m: number; points: [number, number][] }>(
    `/api/v1/walk-paths?${new URLSearchParams({ from: inUrl(from), to: inUrl(to) })}`,
    signal,
  );

/** The bus stops in a map box [west, south, east, north]; null if they can't be loaded. */
export async function getStopsInBox(box: [number, number, number, number], signal: AbortSignal): Promise<StopItem[] | null> {
  const found = await getJson<{ items: StopItem[] }>(`/api/v1/stops?bbox=${box.join(",")}`, signal);
  return found?.items ?? null;
}
