"use client";

import type { TripMapProps } from "@/components/trip-map";
import type { Journey, JourneyTracking } from "@/lib/types";
import { useTrip } from "@/lib/use-trip";
import { useWalkPaths } from "@/lib/use-walk-paths";

type Point = [number, number];

export type Trip = { journey: Journey; startedAt: string };
export type TripData = {
  journey: Journey;
  tracking: JourneyTracking | null | undefined; // as useTrip
  stale: boolean;
  map: TripMapProps | null; // what the trip's map draws; null until there is a tracking
};

/** The trip being followed, for the stop list and for the map beside it; null without one.
 * `destination` and `origin`: where the rider is going and starts from, when the chat knows. */
export function useTripData(trip: Trip | null, destination?: Point, origin?: Point): TripData | null {
  const { tracking, shapes, stale } = useTrip(trip?.journey ?? null, trip?.startedAt);

  // The walks: between buses, from the last stop to the destination and, until the first bus
  // has left the rider's stop, from the start to it (both when known).
  const pairs: [Point, Point][] = tracking
    ? tracking.legs.slice(1).map((leg, i) => {
        const from = tracking.legs[i].stops[tracking.legs[i].stops.length - 1];
        const to = leg.stops[0];
        return [
          [from.lat, from.lon],
          [to.lat, to.lon],
        ];
      })
    : [];
  const end = tracking?.legs.at(-1)?.stops.at(-1);
  if (end && destination && (end.lat !== destination[0] || end.lon !== destination[1])) {
    pairs.push([[end.lat, end.lon], destination]);
  }
  const board = tracking?.legs[0]?.stops[0];
  const start = origin && board && !board.passed ? origin : null;
  if (start && board) pairs.unshift([start, [board.lat, board.lon]]);
  const walks = useWalkPaths(pairs);

  if (!trip) return null;
  const { journey } = trip;
  const { alight } = journey.legs[journey.legs.length - 1];
  const current = tracking && tracking.current_leg !== null ? tracking.legs[tracking.current_leg] : null;
  return {
    journey,
    tracking,
    stale,
    map: tracking
      ? {
          legs: tracking.legs,
          shapes,
          walks,
          destination: [alight.lat, alight.lon],
          origin: start,
          frame: `${journey.id}|${trip.startedAt}`,
          // The bus is drawn only once the rider is on it (the trip screen's anti-goal).
          bus: current?.state === "riding" ? current.bus : null,
        }
      : null,
  };
}
