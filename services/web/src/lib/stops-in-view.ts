import type { StopItem } from "@/lib/types";

export type Box = [number, number, number, number]; // west, south, east, north

/** Below this zoom a view holds too many stops to draw. */
export const STOPS_MIN_ZOOM = 14; // MapLibre zoom (one lower than Leaflet's at the same scale)
/** Wait this long after the map stops moving before loading. */
export const STOPS_DELAY_MS = 400;

/** Keeps `show` fed with the stops of the latest map view: nothing when zoomed out, one
 * request at a time (a newer view cancels the older), and no stops when loading fails.
 * Call the result with each view; call `.stop()` when the map goes away. */
export function stopsInView(
  load: (box: Box, signal: AbortSignal) => Promise<StopItem[] | null>,
  show: (stops: StopItem[]) => void,
) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let request: AbortController | undefined;
  const cancel = () => {
    clearTimeout(timer);
    request?.abort();
  };
  const view = (box: Box, zoom: number) => {
    cancel();
    if (zoom < STOPS_MIN_ZOOM) {
      show([]);
      return;
    }
    timer = setTimeout(async () => {
      const mine = new AbortController();
      request = mine;
      const stops = await load(box, mine.signal);
      if (!mine.signal.aborted) show(stops ?? []);
    }, STOPS_DELAY_MS);
  };
  return Object.assign(view, { stop: cancel });
}
