import { parseEvents, type ServerEvent } from "@/lib/sse";
import type { Action, Arrivals, Reliability } from "@/lib/types";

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
