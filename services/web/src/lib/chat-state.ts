import { strings } from "@/lib/strings";
import type { ServerEvent } from "@/lib/sse";
import type { ConfirmData, OptionsData, Place } from "@/lib/types";

export type Chosen = { origin: Place; destination: Place };

export type Item =
  | { id: number; kind: "me"; text: string }
  | { id: number; kind: "bot"; text: string }
  | { id: number; kind: "error"; text: string }
  | {
      id: number;
      kind: "confirm";
      data: ConfirmData;
      status: "open" | "confirmed" | "old";
      chosen?: Chosen;
      pending?: boolean; // confirmed in the request that is still out
    }
  | { id: number; kind: "options"; data: OptionsData; open: string } // open: the journey id
  | { id: number; kind: "walk"; walk_min: number; used: boolean; pending?: boolean }; // "by bus anyway"; pending as above

export type State = {
  conversationId: string | null;
  items: Item[];
  busy: boolean; // a request is out
  nextId: number;
  nextDestination: string | null; // where the rider goes after this trip (a stop on the way)
  replannedAt: number; // nextId when the rider last planned again from where they are; 0: never
};

export type Update =
  | { type: "sent"; text?: string }
  | { type: "event"; event: ServerEvent }
  | { type: "failed"; text?: string } // text: why, if not the connection
  | { type: "confirmed"; id: number; chosen: Chosen }
  | { type: "opened"; id: number; journey: string }
  | { type: "walked"; id: number }
  | { type: "replanned" } // "plan again from here" was answered
  | { type: "reset" }; // a fresh start: back to the opening screen

/** Where the rider is going, as last confirmed on a map card; null if never confirmed. */
export function lastDestination(state: State): [number, number] | null {
  for (let i = state.items.length - 1; i >= 0; i--) {
    const item = state.items[i];
    if (item.kind === "confirm" && item.chosen) return [item.chosen.destination.lat, item.chosen.destination.lon];
  }
  return null;
}

/** The places the trip is planned between, to keep in view: the last ones confirmed, and
 * none while a newer map waits for an answer. After planning again the start may be the
 * rider's own position, which the assistant doesn't tell: only the destination is known. */
export function shownPlaces(state: State): { origin: Place | null; destination: Place } | null {
  const maps = state.items.filter((item) => item.kind === "confirm");
  if (maps.at(-1)?.status === "open") return null;
  const last = maps.findLast((item) => item.status === "confirmed" && item.chosen);
  if (!last?.chosen) return null;
  return { origin: last.id < state.replannedAt ? null : last.chosen.origin, destination: last.chosen.destination };
}

export const initial: State = { conversationId: null, items: [], busy: false, nextId: 1, nextDestination: null, replannedAt: 0 };

function add(state: State, item: (id: number) => Item): State {
  return { ...state, items: [...state.items, item(state.nextId)], nextId: state.nextId + 1 };
}

/** What was tapped in the request that failed (a map's Confirm, "by bus anyway") can be
 * tapped again: the assistant goes back to how it was before it. */
function reopened(items: Item[]): Item[] {
  return items.map((item) => {
    if (item.kind === "confirm" && item.pending) return { ...item, status: "open", pending: false };
    if (item.kind === "walk" && item.pending) return { ...item, used: false, pending: false };
    return item;
  });
}

export function reduce(state: State, update: Update): State {
  switch (update.type) {
    case "sent": {
      const waiting = { ...state, busy: true };
      const { text } = update;
      return text === undefined ? waiting : add(waiting, (id) => ({ id, kind: "me", text }));
    }
    case "failed":
      return add(
        {
          ...state,
          busy: false,
          items: reopened(state.items),
        },
        (id) => ({
          id,
          kind: "error",
          text: update.text ?? strings.connection,
        }),
      );
    case "confirmed":
      return {
        ...state,
        items: state.items.map((item) =>
          item.id === update.id && item.kind === "confirm"
            ? { ...item, status: "confirmed", chosen: update.chosen, pending: true }
            : item,
        ),
      };
    case "replanned":
      return { ...state, replannedAt: state.nextId };
    case "reset":
      return initial;
    case "walked":
      return {
        ...state,
        items: state.items.map((item) =>
          item.id === update.id && item.kind === "walk" ? { ...item, used: true, pending: true } : item,
        ),
      };
    case "opened":
      return {
        ...state,
        items: state.items.map((item) =>
          item.id === update.id && item.kind === "options" ? { ...item, open: update.journey } : item,
        ),
      };
    case "event": {
      const { event } = update;
      switch (event.event) {
        case "conversation":
          return { ...state, conversationId: event.data.conversation_id };
        case "text":
          return add(state, (id) => ({ id, kind: "bot", text: event.data.text }));
        case "error":
          return add({ ...state, items: reopened(state.items) }, (id) => ({ id, kind: "error", text: event.data.text }));
        case "confirm_places": {
          const older = state.items.map((item) =>
            item.kind === "confirm" && item.status === "open" ? { ...item, status: "old" as const } : item,
          );
          return add({ ...state, items: older }, (id) => ({
            id,
            kind: "confirm",
            data: event.data,
            status: "open",
          }));
        }
        case "trip_started": // nothing in the conversation: the trip screen opens (useChat's onStarted)
          return state;
        case "next_destination":
          return { ...state, nextDestination: event.data.name };
        case "open_route": {
          // The rider named a route: its card opens in the newest list.
          const newest = state.items.findLast((item) => item.kind === "options");
          return {
            ...state,
            items: state.items.map((item) =>
              item === newest && item.kind === "options" ? { ...item, open: event.data.option_id } : item,
            ),
          };
        }
        case "walk_suggestion":
          return add(state, (id) => ({ id, kind: "walk", walk_min: event.data.walk_min, used: false }));
        case "options":
          return add(state, (id) => ({
            id,
            kind: "options",
            data: event.data,
            open: event.data.options[0]?.id ?? "",
          }));
        case "done":
          return {
            ...state,
            busy: false,
            items: state.items.map((item) =>
              (item.kind === "confirm" || item.kind === "walk") && item.pending ? { ...item, pending: false } : item,
            ),
          };
      }
    }
  }
}
