import { clock } from "@/components/journey-legs";
import { strings } from "@/lib/strings";
import type { Journey, JourneyTracking } from "@/lib/types";

const t = strings.trip;

export type Headline = { title: string; time: string | null; detail: string | null };

/** What the rider does next, for the trip's header: how many stops to go and where to get
 * off, or which bus to board. Every number is transit's. */
export function tripHeadline(journey: Journey, tracking: JourneyTracking | null | undefined): Headline {
  const destination = journey.legs[journey.legs.length - 1].alight.name_he;
  if (!tracking) return { title: destination, time: clock(journey.arrive_at), detail: null };
  if (tracking.current_leg === null) return { title: t.arrived, time: null, detail: destination };
  // The alert under the header says the bus has left: don't say to board it.
  if (tracking.missed?.kind === "first_bus") return { title: destination, time: null, detail: null };

  const leg = tracking.legs[tracking.current_leg];
  if (leg.state !== "riding") {
    const board = leg.stops[0];
    return { title: t.line(leg.line.short_name), time: clock(board.expected_at), detail: t.boardAt(board.name_he) };
  }
  const off = leg.stops[leg.stops.length - 1];
  const time = clock(off.expected_at);
  if (!leg.stops_to_go) return { title: off.name_he, time, detail: t.getOffHere };
  const last = tracking.current_leg === tracking.legs.length - 1;
  return { title: t.stopsLeft(leg.stops_to_go), time, detail: last ? t.untilGetOff(off.name_he) : t.untilChange(off.name_he) };
}
